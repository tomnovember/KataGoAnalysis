"""AnalysisScheduler：触发分析 + 时间档位。

在 PipelineWorker（数据源）和 AnalysisEngine（计算引擎）之间：
  1. 按 DEBOUNCE_MS 合并同帧多次 board_changed，触发 engine.analyze
  2. 管理 6 档时间阈值（关闭/5s/15s/30s/60s/long）
     「关闭」(threshold=0) 视为哨兵 → 跳过 analyze
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal, pyqtSlot

from foxgo.core.constants import (
    DEBOUNCE_MS,
    ELAPSED_TICK_MS,
    INTENSITY_DEFAULT_IDX,
    INTENSITY_INT_TO_STR,
    INTENSITY_THRESHOLD_MS,
)
from foxgo.core.move_chain import MoveChain

if TYPE_CHECKING:
    from foxgo.engine.analysis import AnalysisEngine

log = logging.getLogger(__name__)


class AnalysisScheduler(QObject):
    """主线程对象。所有方法在主线程执行，无需锁。"""

    # 分析暂停：reason ∈ {"natural", "interrupted"}
    analysis_paused = pyqtSignal(str)

    def __init__(
        self, katago_engine: "AnalysisEngine", parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._engine = katago_engine

        self._intensity: str = INTENSITY_INT_TO_STR[INTENSITY_DEFAULT_IDX]
        self._is_analyzing: bool = False
        self._elapsed_ms: int = 0
        self._current_board: np.ndarray | None = None
        self._current_next_color: str | None = None
        self._pending_board: np.ndarray | None = None
        self._pending_next_color: str | None = None
        # 提子数累计（来自 pipeline）：日韩规则下传给 engine 折算 KM
        self._black_captures: int = 0
        self._white_captures: int = 0

        self._manual_mode: bool = False   # True 时忽略 pipeline 信号

        # 打劫识别用：维护 last_move 链给 engine 提供 pre-move 盘面
        self._chain = MoveChain()

        # 触发计时器（interval=0 同帧合并）
        self._debounce_timer = QTimer(self)
        self._debounce_timer.setSingleShot(True)
        self._debounce_timer.setInterval(DEBOUNCE_MS)
        self._debounce_timer.timeout.connect(self._on_debounce_fired)

        # 已算时间累加（100ms）
        self._elapsed_timer = QTimer(self)
        self._elapsed_timer.setInterval(ELAPSED_TICK_MS)
        self._elapsed_timer.timeout.connect(self._on_elapsed_tick)

    # ------------------------------------------------------------------
    # 槽：来自 PipelineWorker / Sidebar
    # ------------------------------------------------------------------

    def set_manual_mode(self, enabled: bool) -> None:
        """手动模式开关：True 时忽略 pipeline 的 board_changed / no_board。"""
        self._manual_mode = enabled

    @pyqtSlot(object, str, object, int, int)
    def on_board_changed(
        self, board: np.ndarray, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """pipeline board_changed 主路径。手动模式时忽略。"""
        if self._manual_mode:
            return
        self._apply_board_change(
            board, next_color, last_move, black_captures, white_captures,
        )

    @pyqtSlot(object, str, object, int, int)
    def on_manual_board_changed(
        self, board: np.ndarray, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """手动落子（sidebar 摆变化 / 对弈 controller 出招）始终执行。"""
        self._apply_board_change(
            board, next_color, last_move, black_captures, white_captures,
        )

    def _apply_board_change(
        self, board: np.ndarray, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """两个槽的公共实现：记下提子 + 更新链 + 触发分析。"""
        self._black_captures = black_captures
        self._white_captures = white_captures
        self._chain.observe(board, last_move, next_color)
        self._trigger_analysis(board, next_color)

    def force_reanalyze(self) -> None:
        """游戏设置（rules/komi）变更触发，用当前盘面立即重算。

        chain 状态可能跟 pending 不一致 → reset 避免 ko_setup 错。
        代价：丢一次打劫识别。
        """
        board = self._pending_board if self._pending_board is not None else self._current_board
        next_color = (
            self._pending_next_color if self._pending_next_color is not None
            else self._current_next_color
        )
        if board is None or next_color is None:
            log.debug("[scheduler] force_reanalyze 跳过：尚无盘面")
            return
        self._chain.clear()
        self._trigger_analysis(board, next_color)

    def reset_chain(self) -> None:
        """F5 / F6 重定位时清打劫识别链。"""
        self._chain.clear()

    @pyqtSlot()
    def on_no_board(self) -> None:
        """board_lost / board_absent 共用槽：清缓存停分析。手动模式忽略。"""
        if self._manual_mode:
            return
        self._debounce_timer.stop()
        if self._is_analyzing:
            self._engine.pause()
            self._is_analyzing = False
            self._elapsed_timer.stop()
            self.analysis_paused.emit("interrupted")
        self._current_board = None
        self._current_next_color = None
        self._pending_board = None
        self._pending_next_color = None
        self._black_captures = 0
        self._white_captures = 0
        self._elapsed_ms = 0
        self._chain.clear()

    @pyqtSlot()
    def on_katago_ready(self) -> None:
        """KataGo READY（首次 / 重启后）。pending_board 非空就立刻触发。"""
        if self._pending_board is None:
            return
        if INTENSITY_THRESHOLD_MS[self._intensity] == 0:
            return
        log.info("[scheduler] KataGo ready，触发分析")
        self._debounce_timer.start()

    @pyqtSlot(int)
    def on_intensity_changed(self, idx: int) -> None:
        """sidebar 切档位。

        切到关闭：立即停分析。
        从关闭切回正常：用 pending 立即触发。
        升档：继续算到新阈值。
        降档：已算 >= 新阈值则立即暂停，否则继续。
        """
        new_intensity = INTENSITY_INT_TO_STR[idx]
        if new_intensity == self._intensity:
            return
        old_threshold = INTENSITY_THRESHOLD_MS[self._intensity]
        new_threshold = INTENSITY_THRESHOLD_MS[new_intensity]
        was_off = old_threshold == 0
        self._intensity = new_intensity

        if new_threshold == 0:
            self._debounce_timer.stop()
            if self._is_analyzing:
                self._engine.pause()
                self._is_analyzing = False
                self._elapsed_timer.stop()
                self.analysis_paused.emit("interrupted")
            return

        if was_off:
            board = (
                self._pending_board if self._pending_board is not None
                else self._current_board
            )
            next_color = (
                self._pending_next_color if self._pending_next_color is not None
                else self._current_next_color
            )
            if board is not None and next_color is not None:
                self._trigger_analysis(board, next_color)
            return

        if not self._is_analyzing:
            return

        if new_threshold > old_threshold:
            return   # 升档：继续算

        # 降档
        if self._elapsed_ms >= new_threshold:
            self._engine.pause()
            self._is_analyzing = False
            self._elapsed_timer.stop()
            self.analysis_paused.emit("interrupted")

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _trigger_analysis(self, board: np.ndarray, next_color: str) -> None:
        """立即中断旧分析，重置触发计时器。

        「关闭」档位下仍记 pending（供切回正常档位时用），但不启动 timer。
        """
        self._pending_board = board
        self._pending_next_color = next_color
        if self._is_analyzing:
            self._engine.pause()
            self._is_analyzing = False
            self._elapsed_timer.stop()
            # 注意：这里**不** emit analysis_paused
            # 因为马上就会启动新分析，sidebar 不需要感知到"中间空窗"
        if INTENSITY_THRESHOLD_MS[self._intensity] == 0:
            return
        self._debounce_timer.start()

    def _on_debounce_fired(self) -> None:
        """触发计时器到期：pending → current，调 engine.analyze。"""
        if self._pending_board is None:
            return
        self._current_board = self._pending_board
        self._current_next_color = self._pending_next_color
        self._elapsed_ms = 0
        self._is_analyzing = True

        max_time_s = INTENSITY_THRESHOLD_MS[self._intensity] / 1000.0
        ko_setup = self._chain.get_ko_setup()
        self._engine.analyze(
            self._current_board,
            self._current_next_color,
            max_time_s,
            ko_setup=ko_setup,
            black_captures=self._black_captures,
            white_captures=self._white_captures,
        )
        self._elapsed_timer.start()

    def _on_elapsed_tick(self) -> None:
        """100ms 累加，到档位上限时自然暂停。"""
        if not self._is_analyzing:
            return
        self._elapsed_ms += ELAPSED_TICK_MS
        if self._elapsed_ms >= INTENSITY_THRESHOLD_MS[self._intensity]:
            self._engine.pause()
            self._is_analyzing = False
            self._elapsed_timer.stop()
            self.analysis_paused.emit("natural")
