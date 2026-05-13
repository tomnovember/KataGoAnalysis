"""PipelineWorker：后台 QThread，50ms 一次 tick。

截图 → 检查野狐进程 → 棋盘定位 → 识别盘面 → 4 条信号 emit。
其他模块订阅 board_recognized / board_changed / board_located / board_lost / board_absent。

线程安全（A3 修复）：跨线程方法 relocate_requested / trigger_relocate /
override_next_color 加 _state_lock 保护对 _location / _last_emitted_state /
_prev_* 等字段的并发访问。tick 主循环写同一组字段也持锁。
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from foxgo.core.constants import (
    CAPTURE_INTERVAL_MS, LOCATE_FAIL_THRESHOLD, OCR_RETRY_FRAMES,
)
from foxgo.core.types import BoardParams
from foxgo.diagnostics.process_diag import ProcessSampler
from foxgo.platform.win32_window import (
    capture_window_content, find_foxwq_pid, find_foxwq_window,
    get_foreground_pid, get_window_pid, get_window_rect, is_window_alive,
)
from foxgo.recognition.debug_capture import save_capture
from foxgo.recognition.locator import locate_board
from foxgo.recognition.ocr_captures import extract_capture_counts
from foxgo.recognition.recognizer import recognize_board

log = logging.getLogger(__name__)

# 周期诊断 / debug 截图频率
_DIAG_INTERVAL_FRAMES = 1000      # ~50 秒
_DEBUG_RECOG_FRAMES = 500          # 识别正常时每 ~25 秒存一张


class PipelineWorker(QThread):
    """后台识别管线。

    所有信号必须显式 QueuedConnection 连到主线程槽（emitter 是后台线程）。
    """

    # 高频 ~20Hz：sidebar 棋盘 + 提子数显示
    board_recognized = pyqtSignal(
        np.ndarray, str, object, int, int, int,
    )   # (board, next_color, last_move, elapsed_ms, b_caps, w_caps)

    # 仅状态变化时 emit：scheduler 触发分析用
    board_changed = pyqtSignal(np.ndarray, str, object, int, int)
    # (board, next_color, last_move, b_caps, w_caps)

    # 首次定位成功（无参；旧版的 origin/cell/size 没人用）
    board_located = pyqtSignal()

    # 野狐进程消失
    board_lost = pyqtSignal()

    # 野狐活着但当前没棋盘（大厅 / 复盘菜单 / 房间载入）
    board_absent = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)

        # 跨线程方法访问下面这些字段时持 _state_lock；
        # tick 主循环（run 线程）写这些也持锁。
        self._state_lock = threading.Lock()

        self._location: BoardParams | None = None
        self._last_emitted_state: tuple[bytes, str] | None = None
        self._locate_fail_count: int = 0
        # 棋盘连续不在的帧数：达阈值清 _location 触发重定位
        self._board_absent_count: int = 0
        # 帧差法 last_move 推断
        self._prev_board: np.ndarray | None = None
        self._prev_last_move: tuple[int, int] | None = None
        self._prev_next_color: str | None = None
        # 用户手动校正：一旦设置强制覆盖 next_color，F5/F6 才清
        self._next_color_override: str | None = None
        # OCR 提子数缓存
        self._black_captures: int = 0
        self._white_captures: int = 0
        # 盘面变化后 N 帧都跑 OCR 让缓存收敛
        self._ocr_retry_remaining: int = 0

        # foxwq 窗口信息（无需锁，只由 tick 主循环改）
        self._foxwq_hwnd: int = 0
        self._foxwq_img_left: int = 0
        self._foxwq_img_top: int = 0
        self._foxwq_img_width: int = 0
        self._foxwq_img_height: int = 0
        self._foxwq_alive: bool = False
        self._last_proc_check_time: float = 0.0

        # 控制
        self._stop_flag: bool = False
        # frame_count 单线程访问（仅 tick）
        self._frame_count: int = 0

        # 资源诊断
        self._sampler = ProcessSampler()

    # ------------------------------------------------------------------
    # 公共接口（由主线程调用，跨线程持锁）
    # ------------------------------------------------------------------

    def stop(self) -> None:
        """run 主循环下个 tick 后退出。bool 写读 GIL 原子，无需锁。"""
        self._stop_flag = True

    def relocate_requested(self) -> None:
        """硬重置：清所有识别状态。模式切换（PLAY→LIVE）/ 失联后用。

        跨线程调用，加锁保护。
        """
        with self._state_lock:
            self._reset_recognition_state_locked()
        log.info("[pipeline] 硬重置：清所有识别状态")

    def trigger_relocate(self) -> None:
        """软重置：F5/F6 用，保留 _location / _prev_*，只清 _last_emitted_state
        和 _next_color_override 让下一帧强制 emit board_changed 重启分析。

        跨线程调用，加锁保护。
        """
        with self._state_lock:
            self._last_emitted_state = None
            self._next_color_override = None
        log.info("[pipeline] F5/F6 软重置：清 _last_emitted_state + override")

    def override_next_color(self, color: str) -> None:
        """用户手动校正 next_color（轮黑/轮白按钮）。

        失效条件只有 F5/F6 重定位。
        跨线程调用，加锁保护。
        """
        if color not in ("B", "W"):
            log.warning("[pipeline] override_next_color 非法 color=%r", color)
            return
        with self._state_lock:
            self._next_color_override = color
        log.info("[pipeline] next_color 手动校正 → %s（强制至下次 F5/F6）", color)

    # ------------------------------------------------------------------
    # QThread 主循环
    # ------------------------------------------------------------------

    def run(self) -> None:
        log.info("[pipeline] 后台线程启动，%dms tick", CAPTURE_INTERVAL_MS)
        while not self._stop_flag:
            try:
                self._tick()
            except Exception as e:
                log.error("[pipeline] tick 异常: %s", e, exc_info=True)
            self.msleep(CAPTURE_INTERVAL_MS)
        log.info("[pipeline] 后台线程退出")

    # ------------------------------------------------------------------
    # 主 tick
    # ------------------------------------------------------------------

    def _tick(self) -> None:
        tick_start = time.perf_counter()

        self._frame_count += 1
        if self._frame_count % _DIAG_INTERVAL_FRAMES == 0:
            self._sampler.sample_and_log()

        # D1.2 + D1.3 — 窗口存活
        self._update_foxwq_alive()
        if not self._foxwq_alive:
            self._on_foxwq_disappeared()
            return

        # D1.4 — 首次定位
        with self._state_lock:
            need_locate = self._location is None
        if need_locate and not self._do_locate():
            return

        # D1.6 capture
        foxwq_img = self._capture_foxwq()
        if foxwq_img is None:
            return

        recog_params = self._location_to_local()

        # D1.5.5 — 棋盘存在性验证
        if not self._is_board_present(foxwq_img, recog_params):
            self._handle_board_absent(tick_start)
            return
        with self._state_lock:
            self._board_absent_count = 0

        # D1.6 recognize → D1.7 lastmove → D1.9/D1.10 emit
        self._recognize_and_emit(foxwq_img, recog_params, tick_start)

    # ------------------------------------------------------------------
    # 子步骤
    # ------------------------------------------------------------------

    def _update_foxwq_alive(self) -> None:
        """D1.2：检查窗口存活 + 检测尺寸变化触发重定位。

        快路径：缓存 hwnd 有效 → IsWindow 单 syscall。
        慢路径：无 hwnd 时 EnumWindows 找窗口，≥1 秒一次。
        """
        if self._foxwq_hwnd:
            self._foxwq_alive = is_window_alive(self._foxwq_hwnd)
            if self._foxwq_alive:
                with self._state_lock:
                    has_location = self._location is not None
                if has_location:
                    self._check_window_resize()
            return
        now = time.monotonic()
        if now - self._last_proc_check_time < 1.0:
            return
        try:
            self._foxwq_alive = find_foxwq_pid() is not None
        except Exception as e:
            log.warning("[pipeline] 进程检查异常: %s", e)
            self._foxwq_alive = True
        self._last_proc_check_time = now

    def _check_window_resize(self) -> None:
        """检测窗口拖动 / 缩放。尺寸变了清 _location 触发重定位。

        移动（不缩放）：识别坐标用 origin 减 left/top 算本地坐标，互相抵消，OK 不需要重新定位。
        缩放：cell 几何变化，必须重新定位。
        """
        rect = get_window_rect(self._foxwq_hwnd)
        if rect is None:
            return
        _new_left, _new_top, new_w, new_h = rect
        if (new_w != self._foxwq_img_width
                or new_h != self._foxwq_img_height):
            log.info(
                "[pipeline] 窗口尺寸 %dx%d → %dx%d，触发重定位",
                self._foxwq_img_width, self._foxwq_img_height, new_w, new_h,
            )
            with self._state_lock:
                self._location = None

    def _do_locate(self) -> bool:
        """D1.4 首次定位。"""
        wi = find_foxwq_window()
        if wi is None:
            self._on_locate_failed()
            return False

        self._foxwq_hwnd = wi.hwnd
        self._foxwq_img_left = max(wi.left, 0)
        self._foxwq_img_top = max(wi.top, 0)
        self._foxwq_img_width = wi.width
        self._foxwq_img_height = wi.height

        pw_img = capture_window_content(wi.hwnd, wi.width, wi.height)
        if pw_img is None:
            log.debug("[pipeline] PrintWindow 失败（locate 阶段）")
            return False

        params = locate_board(pw_img)
        save_capture(pw_img, params, "locate")

        if params is None:
            self._on_locate_failed()
            return False

        # 局部坐标 → 全屏物理坐标
        with self._state_lock:
            self._location = BoardParams(
                origin_x=params.origin_x + self._foxwq_img_left,
                origin_y=params.origin_y + self._foxwq_img_top,
                cell_size=params.cell_size,
            )
            self._locate_fail_count = 0
        self.board_located.emit()
        return True

    def _capture_foxwq(self) -> np.ndarray | None:
        """PrintWindow 抓野狐当前画面。"""
        if (not self._foxwq_hwnd
                or self._foxwq_img_width <= 0
                or self._foxwq_img_height <= 0):
            log.debug("[pipeline] foxwq 窗口信息无效")
            return None
        img = capture_window_content(
            self._foxwq_hwnd, self._foxwq_img_width, self._foxwq_img_height,
        )
        if img is None:
            log.debug("[pipeline] PrintWindow 失败（recognize 阶段）")
        return img

    def _location_to_local(self) -> BoardParams:
        """全屏物理坐标 → foxwq 窗口局部坐标。"""
        with self._state_lock:
            loc = self._location
        return BoardParams(
            origin_x=loc.origin_x - self._foxwq_img_left,
            origin_y=loc.origin_y - self._foxwq_img_top,
            cell_size=loc.cell_size,
        )

    def _handle_board_absent(self, tick_start: float) -> None:
        """棋盘不在路径：累计 1 秒不在则清 _location + emit board_absent。"""
        with self._state_lock:
            self._board_absent_count += 1
            do_emit_absent = self._board_absent_count >= LOCATE_FAIL_THRESHOLD
            if do_emit_absent:
                log.info(
                    "[pipeline] 棋盘连续 %d 帧不在，清 _location 触发重定位",
                    LOCATE_FAIL_THRESHOLD,
                )
                self._location = None
                self._board_absent_count = 0
                # 顶 locate_fail_count 到阈值，去重 _on_locate_failed 路径
                self._locate_fail_count = LOCATE_FAIL_THRESHOLD
                # 清 last_emitted 让下次 board 恢复时能强制 emit board_changed
                self._last_emitted_state = None
            self._black_captures = 0
            self._white_captures = 0

        if do_emit_absent:
            self.board_absent.emit()

        empty = np.zeros((19, 19), dtype=np.int8)
        elapsed_ms = int((time.perf_counter() - tick_start) * 1000)
        self.board_recognized.emit(empty, "B", None, elapsed_ms, 0, 0)
        # 不 emit board_changed（避免触发 KataGo 分析空盘）

    def _recognize_and_emit(
        self, foxwq_img: np.ndarray, recog_params: BoardParams,
        tick_start: float,
    ) -> None:
        """D1.6 + D1.7 + D1.9/10：识别 + 派生 + 双信号 emit。"""
        if self._frame_count % _DEBUG_RECOG_FRAMES == 0:
            with self._state_lock:
                loc = self._location
            save_capture(foxwq_img, loc, "recog")

        board, marker_last_move = recognize_board(foxwq_img, recog_params)

        # 盘面大变 → 自动清识别状态当冷启动
        self._maybe_reset_on_big_change(board)
        self._diag_dropped_stones(board)

        last_move, next_color = self._derive_last_move_and_color(
            board, marker_last_move,
        )

        with self._state_lock:
            self._prev_board = board.copy()
            self._prev_last_move = last_move
            self._prev_next_color = next_color

            state_key = (board.tobytes(), next_color)
            board_did_change = self._last_emitted_state != state_key
            if board_did_change:
                self._ocr_retry_remaining = OCR_RETRY_FRAMES

            prev_b_caps = self._black_captures
            prev_w_caps = self._white_captures
            should_ocr = self._ocr_retry_remaining > 0
            if should_ocr:
                self._ocr_retry_remaining -= 1

        if should_ocr:
            try:
                caps = extract_capture_counts(foxwq_img, recog_params)
                if caps is not None:
                    with self._state_lock:
                        self._black_captures, self._white_captures = caps
            except Exception as e:
                log.debug("[ocr] 异常: %s", e)

        with self._state_lock:
            b_caps = self._black_captures
            w_caps = self._white_captures
        captures_did_change = (b_caps, w_caps) != (prev_b_caps, prev_w_caps)

        # emit board_recognized — 每帧（高频通道）
        elapsed_ms = int((time.perf_counter() - tick_start) * 1000)
        self.board_recognized.emit(
            board, next_color, last_move, elapsed_ms, b_caps, w_caps,
        )

        # emit board_changed — 盘面真变或提子收敛到新值
        if board_did_change or captures_did_change:
            log.debug(
                "[pipeline] board_changed: B=%d W=%d next=%s last=%s "
                "提子=黑%d 白%d 原因=%s",
                int((board == 1).sum()), int((board == 2).sum()),
                next_color, last_move, b_caps, w_caps,
                "盘面变" if board_did_change else "提子值收敛",
            )
            self.board_changed.emit(
                board, next_color, last_move, b_caps, w_caps,
            )
            with self._state_lock:
                self._last_emitted_state = state_key

    def _derive_last_move_and_color(
        self, board: np.ndarray, marker_last_move: tuple[int, int] | None,
    ) -> tuple[tuple[int, int] | None, str]:
        """D1.7：帧差法 last_move + override 覆盖。

        决策树：
          prev_board 不存在            → marker 检测结果（冷启动）
          唯一空→有子 + 无翻转          → 那格 = last_move（正常落子）
          其他：粘性（避免读秒 / 光标污染）

        next_color 默认从 last_move 反色推；若有 override 强制覆盖。
        """
        with self._state_lock:
            prev_board = self._prev_board
            prev_last_move = self._prev_last_move
            prev_next_color = self._prev_next_color
            override = self._next_color_override

        last_move = _infer_last_move_from_diff(
            board, prev_board, prev_last_move, marker_last_move,
        )

        if last_move is not None:
            played_color_int = int(board[last_move])
            next_color = "W" if played_color_int == 1 else "B"
        elif prev_last_move is not None and prev_next_color is not None:
            last_move = prev_last_move
            next_color = prev_next_color
        else:
            last_move = None
            next_color = "B"   # 占位，等真识别出来

        if override is not None:
            next_color = override
        return last_move, next_color

    def _maybe_reset_on_big_change(self, board: np.ndarray) -> None:
        """盘面变化时分级处理：

        - 完全静态：什么都不清
        - 唯一新增（正常落子）：清 next_color_override
        - 大变（含翻转 / 多新增）：清 _prev_* 当冷启动
        """
        with self._state_lock:
            prev = self._prev_board
        if prev is None:
            return
        if np.array_equal(prev, board):
            return

        with self._state_lock:
            self._next_color_override = None

        flips = (((prev == 1) & (board == 2))
                 | ((prev == 2) & (board == 1)))
        new_stones = np.argwhere((prev == 0) & (board != 0))
        n_new = int(len(new_stones))
        if not flips.any() and n_new == 1:
            return

        log.info(
            "[lastmove] 盘面大变 (新增 %d, 翻转 %d, prev=%d→cur=%d) → 重置",
            n_new, int(flips.sum()),
            int((prev != 0).sum()), int((board != 0).sum()),
        )
        with self._state_lock:
            self._prev_board = None
            self._prev_last_move = None
            self._prev_next_color = None

    def _diag_dropped_stones(self, board: np.ndarray) -> None:
        """诊断：盘上突然丢子（>5 颗）日志记录。"""
        with self._state_lock:
            prev = self._prev_board
        if prev is None:
            return
        prev_stones = int((prev != 0).sum())
        curr_stones = int((board != 0).sum())
        if prev_stones - curr_stones <= 5:
            return
        disappeared = np.argwhere((prev != 0) & (board == 0))
        sample = [
            f"({int(p[0])},{int(p[1])})"
            f"={'B' if prev[p[0], p[1]] == 1 else 'W'}"
            for p in disappeared[:15]
        ]
        log.warning(
            "[pipeline] 盘上突然丢子 %d→%d (-%d)。消失格 (前 15): %s",
            prev_stones, curr_stones, prev_stones - curr_stones,
            ", ".join(sample),
        )

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _reset_recognition_state_locked(self) -> None:
        """清所有识别相关字段。调用方必须已持 _state_lock。"""
        self._location = None
        self._last_emitted_state = None
        self._locate_fail_count = 0
        self._board_absent_count = 0
        self._prev_board = None
        self._prev_last_move = None
        self._prev_next_color = None
        self._next_color_override = None
        self._black_captures = 0
        self._white_captures = 0

    def _on_foxwq_disappeared(self) -> None:
        """野狐窗口消失：清缓存 + emit board_lost（幂等）。"""
        if not self._foxwq_hwnd:
            return
        self._foxwq_hwnd = 0
        with self._state_lock:
            self._reset_recognition_state_locked()
        self.board_lost.emit()
        log.info("[pipeline] 野狐窗口消失，emit board_lost")

    def _is_board_present(
        self, img: np.ndarray, params: BoardParams,
    ) -> bool:
        """检测 cached 区域里是否真有棋盘（木色覆盖率）。

        正常对局：木色 50-70%。野狐大厅 UI：木色 < 5%。
        阈值 30% 留余量。
        """
        cs = params.cell_size
        ox = params.origin_x
        oy = params.origin_y
        h, w = img.shape[:2]
        span = 18 * cs
        x0 = max(0, int(round(ox - 0.5 * cs)))
        y0 = max(0, int(round(oy - 0.5 * cs)))
        x1 = min(w, int(round(ox + span + 0.5 * cs)))
        y1 = min(h, int(round(oy + span + 0.5 * cs)))
        if x1 - x0 < 50 or y1 - y0 < 50:
            return False

        area = img[y0:y1, x0:x1]
        B = area[:, :, 0].astype(np.int16)
        R = area[:, :, 2].astype(np.int16)
        wood = (R > 140) & (B < 200) & ((R - B) > 30)
        wood_pct = float(wood.mean())
        if wood_pct < 0.30:
            log.debug("[pipeline] 木色覆盖率 %.1f%% < 30%%，判无对局",
                      wood_pct * 100)
            return False
        return True

    def _on_locate_failed(self) -> None:
        """定位失败累计；前台是 foxwq 且达阈值 → 一次性 emit board_absent。"""
        with self._state_lock:
            if self._locate_fail_count >= LOCATE_FAIL_THRESHOLD:
                return
            self._locate_fail_count += 1
            if self._locate_fail_count < LOCATE_FAIL_THRESHOLD:
                return
            do_check_foreground = True

        if do_check_foreground and self._is_foxwq_foreground():
            with self._state_lock:
                self._location = None
                self._last_emitted_state = None
            self.board_absent.emit()
            log.info(
                "[pipeline] 连续 %d 帧定位失败 + 前台 foxwq，emit board_absent",
                LOCATE_FAIL_THRESHOLD,
            )
        else:
            # 前台不是 foxwq → reset 计数等下次（^P6）
            with self._state_lock:
                self._locate_fail_count = 0

    def _is_foxwq_foreground(self) -> bool:
        """检查前台窗口是否是 foxwq 进程。"""
        try:
            foxwq_pid = (
                get_window_pid(self._foxwq_hwnd)
                if self._foxwq_hwnd else find_foxwq_pid()
            )
            if not foxwq_pid:
                return False
            return get_foreground_pid() == foxwq_pid
        except Exception:
            return False


# ---------------------------------------------------------------------------
# 模块级辅助
# ---------------------------------------------------------------------------

def _infer_last_move_from_diff(
    board: np.ndarray,
    prev_board: Optional[np.ndarray],
    prev_last_move: Optional[tuple[int, int]],
    marker_hint: Optional[tuple[int, int]],
) -> Optional[tuple[int, int]]:
    """帧差法核心：返回 last_move 或 None。

    被 _maybe_reset_on_big_change 预处理后只面对两种状态：
      - prev_board 不存在（冷启动 / 刚重置）→ 用 marker
      - prev_board 存在且当前是"完全静态"或"唯一新增"

    粘性策略：
      - 已锁过 last_move 时静态帧严格走粘性（避光标/读秒污染）
      - 未锁过时静态帧也给 marker 一次机会（解决"冷启动赶上读秒"）
    """
    if prev_board is None:
        return marker_hint
    new_stones = np.argwhere((prev_board == 0) & (board != 0))
    if len(new_stones) == 1:
        r, c = new_stones[0]
        return (int(r), int(c))
    return prev_last_move if prev_last_move is not None else marker_hint
