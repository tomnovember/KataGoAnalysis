"""Sidebar 主类：UI 容器 + 信号路由（瘦）。

接收识别 / 分析 / Phase 信号 → 更新各区域 widget。
转发用户操作 → 通过 ManualMode 状态机处理摆变化，其他直接发对外信号给 controller。

closeEvent 是退出旅程入口。
"""
from __future__ import annotations

import collections
import logging
import time
from enum import Enum
from typing import Optional

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import (
    QHBoxLayout, QVBoxLayout, QWidget,
)

from foxgo.core.constants import (
    ADVANTAGE_BAR_H, CONTROL_ROW_H, GAME_SETTINGS_ROW_H,
    INTENSITY_DEFAULT_IDX, INTENSITY_OVERLAY_ROW_H,
    KATAGO_REPORT_INTERVAL_CS,
    MINI_BOARD_W, MOVE_EVAL_H, MOVE_TABLE_H, NAV_ROW_H,
    SIDEBAR_BOTTOM_PAD, SIDEBAR_INNER_PAD, SIDEBAR_TOP_PAD,
    SIDEBAR_VSPACING, SIDEBAR_W, STATUSBAR_H, THREE_METRICS_H, VISITS_ELO_H,
)
from foxgo.core.coords import rowcol_to_katago
from foxgo.core.types import (
    AnalysisUpdate, AppMode, GameSettings, KatagoState, Phase,
)
from foxgo.ui.board_painter import BoardPainter
from foxgo.ui.sidebar.manual_mode import ManualMode
from foxgo.ui.sidebar.widgets import (
    AdvantageBar, ControlRow, GameSettingsRow, IntensityOverlayRow,
    MoveEvalLabel, MoveTable, NavRow, StatusBar, ThreeMetricsPanel,
    VisitsEloPanel,
)
from foxgo.ui.theme import BG_COLOR

log = logging.getLogger(__name__)


class NoBoardReason(Enum):
    """状态栏"无棋盘"原因。"""
    LOST = "lost"        # 野狐进程消失
    ABSENT = "absent"    # 野狐活着但当前没棋盘


class Sidebar(QWidget):
    """工具主 UI 容器。"""

    # ------ 对外信号 ------
    intensity_changed = pyqtSignal(int)
    relocate_requested = pyqtSignal()
    layout_relayout_requested = pyqtSignal()
    manual_board_changed = pyqtSignal(object, str, object, int, int)
    game_settings_applied = pyqtSignal(object)
    next_color_override_requested = pyqtSignal(str)
    foxwq_start_requested = pyqtSignal()

    def __init__(self, katago_engine, controller, parent=None) -> None:
        super().__init__(parent)
        self._katago_engine = katago_engine
        self._controller = controller

        # ------ 数据快照 ------
        self._current_board: np.ndarray | None = None
        self._current_next_color: str | None = None
        self._current_last_move: tuple[int, int] | None = None
        self._current_captures: tuple[int, int] = (0, 0)
        self._latest_analysis: AnalysisUpdate | None = None
        self._current_phase: Phase = Phase.STARTING
        self._katago_state: KatagoState = KatagoState.STARTING
        self._fps_timestamps: collections.deque = collections.deque(maxlen=60)
        self._intensity_idx: int = INTENSITY_DEFAULT_IDX
        self._is_analyzing: bool = False
        self._analysis_paused_reason: str | None = None
        self._hover_rc: tuple[int, int] | None = None

        # 手动模式状态机（独立组件）
        self._manual = ManualMode()
        # play_mode_active：True 时 sidebar 忽略 pipeline 信号
        self._play_mode_active: bool = False

        self._app_mode: AppMode = AppMode.LIVE
        self._no_board_state: NoBoardReason | None = None

        self._build_ui()
        self._wire_internal_signals()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        self.setFixedWidth(SIDEBAR_W)
        self.setStyleSheet(f"background-color: {BG_COLOR.name()};")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, SIDEBAR_TOP_PAD, 0, SIDEBAR_BOTTOM_PAD)
        layout.setSpacing(SIDEBAR_VSPACING)

        self._status_bar = StatusBar(self)
        self._status_bar.setFixedHeight(STATUSBAR_H)
        layout.addWidget(self._status_bar)

        self._advantage_bar = AdvantageBar(self)
        self._advantage_bar.setFixedHeight(ADVANTAGE_BAR_H)
        layout.addWidget(self._advantage_bar)

        self._three_metrics_panel = ThreeMetricsPanel(self)
        self._three_metrics_panel.setFixedHeight(THREE_METRICS_H)
        layout.addWidget(self._three_metrics_panel)

        # 棋盘 container
        self._board_painter = BoardPainter(size=MINI_BOARD_W, parent=self)
        self._board_painter.setFixedSize(MINI_BOARD_W, MINI_BOARD_W)
        bp_container = QWidget(self)
        bp_layout = QHBoxLayout(bp_container)
        bp_layout.setContentsMargins(SIDEBAR_INNER_PAD, 8, SIDEBAR_INNER_PAD, 8)
        bp_layout.addWidget(
            self._board_painter, 0, Qt.AlignmentFlag.AlignCenter,
        )
        layout.addWidget(bp_container)

        self._game_settings_row = GameSettingsRow(self)
        self._game_settings_row.setFixedHeight(GAME_SETTINGS_ROW_H)
        layout.addWidget(self._game_settings_row)

        # NavRow：默认隐藏，进手动 / 打谱模式时 show
        self._nav_row = NavRow(self)
        self._nav_row.setFixedHeight(NAV_ROW_H)
        self._nav_row.setVisible(False)
        layout.addWidget(self._nav_row)

        self._move_table = MoveTable(self)
        self._move_table.setFixedHeight(MOVE_TABLE_H)
        layout.addWidget(self._move_table)

        self._move_eval_label = MoveEvalLabel(self)
        self._move_eval_label.setFixedHeight(MOVE_EVAL_H)
        layout.addWidget(self._move_eval_label)

        self._visits_elo_panel = VisitsEloPanel(self)
        self._visits_elo_panel.setFixedHeight(VISITS_ELO_H)
        layout.addWidget(self._visits_elo_panel)

        layout.addStretch(1)

        self._intensity_overlay_row = IntensityOverlayRow(self)
        self._intensity_overlay_row.setFixedHeight(INTENSITY_OVERLAY_ROW_H)
        layout.addWidget(self._intensity_overlay_row)

        self._control_row = ControlRow(self)
        self._control_row.setFixedHeight(CONTROL_ROW_H)
        layout.addWidget(self._control_row)

    def _wire_internal_signals(self) -> None:
        """sidebar 内部信号 → 转发到对外信号 / 内部槽。"""
        self._intensity_overlay_row.intensity_changed.connect(
            self._on_intensity_btn_clicked,
        )
        self._intensity_overlay_row.variation_toggled.connect(
            self._board_painter.set_variation_enabled,
        )
        self._intensity_overlay_row.f2_count_changed.connect(
            self._board_painter.set_num_visible,
        )

        self._control_row.relayout_clicked.connect(self._on_relayout_clicked)
        self._control_row.system_clicked.connect(self._on_system_clicked)
        self._control_row.foxwq_start_requested.connect(
            self.foxwq_start_requested,
        )
        self._control_row.close_requested.connect(self.close)
        self._control_row.mode_changed.connect(self._on_mode_changed)

        self._game_settings_row.settings_applied.connect(
            self.game_settings_applied,
        )
        self._game_settings_row.next_color_override_requested.connect(
            self.next_color_override_requested,
        )

        self._board_painter.hover_changed.connect(
            self._on_board_painter_hover,
        )
        self._board_painter.stone_placed.connect(self._on_stone_placed)

        self._nav_row.nav_requested.connect(self._on_nav_requested)
        self._nav_row.pass_requested.connect(self._on_pass_requested)

    # ------------------------------------------------------------------
    # 槽：来自 pipeline（高频）
    # ------------------------------------------------------------------

    @pyqtSlot(object, str, object, int, int, int)
    def on_board_recognized(
        self,
        board: np.ndarray,
        next_color: str,
        last_move,
        elapsed_ms: int,
        black_captures: int,
        white_captures: int,
    ) -> None:
        """高频通道：fps + 棋盘 + 提子数显示。"""
        now = time.monotonic()
        self._fps_timestamps.append(now)

        # PLAY 模式 / manual 模式 → 只更新 fps，忽略 pipeline 盘面
        if self._play_mode_active or self._manual.is_active():
            self._update_status_bar()
            return

        self._current_board = board
        self._current_next_color = next_color

        if last_move is not None:
            self._current_last_move = last_move
        elif self._is_empty_board(board):
            self._current_last_move = None

        self._board_painter.set_board(board)
        self._board_painter.set_next_color(next_color)
        self._board_painter.set_last_move(self._current_last_move)
        self._game_settings_row.set_next_color(next_color)

        self._current_captures = (black_captures, white_captures)
        self._three_metrics_panel.set_captures(
            black_captures, white_captures,
        )
        self._update_status_bar()

    @pyqtSlot(object, str, object, int, int)
    def on_new_move(
        self, board: np.ndarray, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """board_changed：新落子立即清旧推荐。"""
        if self._play_mode_active or self._manual.is_active():
            return
        # 先更新快照让 stale 校验能用新盘面拒绝旧分析
        self._current_board = board
        self._current_next_color = next_color
        if last_move is not None:
            self._current_last_move = last_move

        self._board_painter.set_recommendations([])
        self._board_painter.clear_variation()
        self._latest_analysis = None

    @pyqtSlot()
    def on_board_located(self) -> None:
        """定位成功 → 清"无棋盘"状态。"""
        if self._no_board_state is not None:
            self._no_board_state = None
            self._update_status_bar()

    @pyqtSlot()
    def on_board_lost(self) -> None:
        """野狐进程消失。不清 _current_board（^P6 防误清）。"""
        if self._play_mode_active or self._manual.is_active():
            return
        self._no_board_state = NoBoardReason.LOST
        self._update_status_bar()

    @pyqtSlot()
    def on_board_absent(self) -> None:
        """野狐活着但当前没棋盘。"""
        if self._play_mode_active or self._manual.is_active():
            return
        self._no_board_state = NoBoardReason.ABSENT
        self._current_board = None
        self._current_next_color = None
        self._current_last_move = None
        self._latest_analysis = None
        self._board_painter.set_board(np.zeros((19, 19), dtype=np.int8))
        self._board_painter.set_last_move(None)
        self._board_painter.set_recommendations([])
        self._board_painter.clear_variation()
        self._board_painter.set_overlay_data(None, None, None)
        self._current_captures = (0, 0)
        self._three_metrics_panel.set_captures(0, 0)
        self._update_status_bar()

    # ------------------------------------------------------------------
    # 槽：来自 PLAY 模式 PlayController
    # ------------------------------------------------------------------

    @pyqtSlot(object, str, object, int, int)
    def on_play_board_changed(
        self, board: np.ndarray, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """对弈模式下的盘面更新通道。无视 _play_mode_active 标志。

        提子数：PlayController 真实累计值。
        """
        self._current_board = board
        self._current_next_color = next_color
        self._current_last_move = last_move

        self._board_painter.set_recommendations([])
        self._board_painter.clear_variation()
        self._board_painter.set_board(board)
        self._board_painter.set_next_color(next_color)
        self._board_painter.set_last_move(last_move)
        self._game_settings_row.set_next_color(next_color)

        self._current_captures = (black_captures, white_captures)
        self._three_metrics_panel.set_captures(black_captures, white_captures)
        self._latest_analysis = None

        # 同步 manual 状态机回到这个真实盘面，让用户在 sidebar 摆变化时
        # 以真实盘面为 base
        self._manual.exit()   # 清掉旧探索栈

    # ------------------------------------------------------------------
    # 槽：来自 KataGo / scheduler / controller
    # ------------------------------------------------------------------

    @pyqtSlot(object)
    def on_katago_state_changed(self, state: KatagoState) -> None:
        self._katago_state = state
        self._update_status_bar()

    @pyqtSlot(object)
    def on_analysis_update(self, update: AnalysisUpdate) -> None:
        """KataGo 分析结果。^P3 校验：board_snapshot + elapsed_ms。"""
        # elapsed_ms 接近 0：跨轮次污染，丢弃
        stale_threshold_ms = KATAGO_REPORT_INTERVAL_CS * 5
        if update.elapsed_ms < stale_threshold_ms:
            log.debug(
                "[sidebar] early update discarded: elapsed_ms=%d",
                update.elapsed_ms,
            )
            return
        if not _board_equals(update.board_snapshot, self._current_board):
            log.warning("[sidebar] stale rejected: snapshot 不匹配当前盘面")
            return

        log.info(
            "[sidebar] analysis_update OK: moves=%d visits=%d winrate=%.1f%%",
            len(update.moves), update.visits, update.root_winrate * 100,
        )
        self._latest_analysis = update
        self._is_analyzing = True

        # 转换为黑方视角
        nc = update.next_color or self._current_next_color
        black_winrate = (
            update.root_winrate if nc == "B" else 1.0 - update.root_winrate
        )
        self._advantage_bar.update_data(black_winrate)
        self._three_metrics_panel.update_data(
            update.root_score_lead,
            update.root_lcb,
            update.moves[0].prior if update.moves else 0.0,
        )
        self._board_painter.set_overlay_data(
            update.ownership, update.ownership_stdev, update.policy,
        )
        self._board_painter.set_recommendations(update.moves[:5])
        self._move_table.set_moves(update.moves)
        self._move_eval_label.update_eval(
            update.moves[0] if update.moves else None,
            self._current_last_move,
        )
        self._visits_elo_panel.update_data(update.visits, update.elapsed_ms)

        if self._hover_rc is not None:
            self._refresh_variation(self._hover_rc)

    @pyqtSlot(object)
    def on_phase_changed(self, phase: Phase) -> None:
        self._current_phase = phase
        self._update_status_bar()

    @pyqtSlot(str)
    def on_analysis_paused(self, reason: str) -> None:
        self._is_analyzing = False
        self._analysis_paused_reason = reason
        self._update_status_bar()

    # ------------------------------------------------------------------
    # 公开 API（外部调用）
    # ------------------------------------------------------------------

    def cycle_f2(self) -> None:
        """F2 热键入口。"""
        self._intensity_overlay_row.click_f2()

    def set_play_mode_active(self, active: bool) -> None:
        """PLAY 模式开关。True 时 sidebar 忽略 pipeline 信号。"""
        self._play_mode_active = bool(active)
        log.debug("[sidebar] set_play_mode_active(%s)", active)

    def force_mode(self, mode: AppMode) -> None:
        """外部强制同步模式（GameWindow 用户关闭时）。"""
        if self._app_mode == mode:
            return
        self._app_mode = mode
        self._control_row.set_mode(mode)
        if mode == AppMode.LIVE:
            self._enter_live_mode()
        variation_default = (mode != AppMode.PLAY)
        self._intensity_overlay_row.set_variation_on(variation_default)
        self._board_painter.set_variation_enabled(variation_default)
        self._update_status_bar()

    # ------------------------------------------------------------------
    # closeEvent — 退出旅程入口
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        """第一行 kill_immediately（^P5 ^S5）。"""
        try:
            self._katago_engine.kill_immediately()
        except Exception:
            pass
        try:
            self._controller.shutdown()
        except Exception:
            pass
        event.accept()

    # ------------------------------------------------------------------
    # 内部：模式切换
    # ------------------------------------------------------------------

    @pyqtSlot(object)
    def _on_mode_changed(self, new_mode: AppMode) -> None:
        if new_mode == self._app_mode:
            return

        if self._app_mode == AppMode.PLAY:
            self._exit_play_mode()

        self._app_mode = new_mode
        log.info("[sidebar] 模式切换 → %s", new_mode.value)

        if new_mode == AppMode.PLAY:
            self._enter_play_mode()
        else:
            self._enter_live_mode()

        variation_default = (self._app_mode != AppMode.PLAY)
        self._intensity_overlay_row.set_variation_on(variation_default)
        self._board_painter.set_variation_enabled(variation_default)
        self._update_status_bar()

    def _enter_play_mode(self) -> None:
        try:
            self._controller.enter_play_mode()
        except Exception as e:
            log.error("[sidebar] enter_play_mode failed: %s", e)
            self._app_mode = AppMode.LIVE
            self._control_row.set_mode(AppMode.LIVE)
            self._enter_live_mode()

    def _exit_play_mode(self) -> None:
        try:
            self._controller.exit_play_mode()
        except Exception as e:
            log.error("[sidebar] exit_play_mode failed: %s", e)

    def _enter_live_mode(self) -> None:
        """从对弈回到直播：清手动状态 + relocate。"""
        self._manual.exit()
        self._nav_row.update_state(0, 0)
        self._nav_row.setVisible(False)

        self._board_painter.set_recommendations([])
        self._board_painter.clear_variation()
        self._latest_analysis = None

        if self._controller.analysis_scheduler is not None:
            self._controller.analysis_scheduler.set_manual_mode(False)
        self.relocate_requested.emit()

    # ------------------------------------------------------------------
    # 内部：手动摆变化
    # ------------------------------------------------------------------

    def _on_stone_placed(self, row: int, col: int) -> None:
        """用户点击小棋盘落子 → 进入 / 继续手动模式。

        PLAY 模式 + 机器思考中：拒绝（污染分析）。
        PLAY 模式 + 人回合 / 自对弈旁观：允许（探索）。
        LIVE 模式：摆变化探索。
        """
        if self._app_mode == AppMode.PLAY:
            try:
                pc = self._controller.play_controller
                if (pc is not None
                        and pc.is_katago_turn()
                        and not pc.is_self_play()):
                    return
                if pc is not None:
                    pc.set_sidebar_exploring(True)
            except Exception:
                pass

        if self._current_board is None:
            return

        # 首次落子 → 进入 manual 模式
        if not self._manual.is_active():
            snap = self._manual.enter(
                self._current_board,
                self._current_next_color,
                self._current_last_move,
                self._current_captures[0],
                self._current_captures[1],
            )
            self._nav_row.setVisible(True)
            if self._controller.analysis_scheduler is not None:
                self._controller.analysis_scheduler.set_manual_mode(True)

        snap = self._manual.place(row, col)
        if snap is None:
            return   # 非法（自杀 / 占用）
        self._apply_manual_snapshot(snap)
        self.manual_board_changed.emit(
            snap.board, snap.next_color, snap.last_move,
            snap.b_captures, snap.w_captures,
        )

    def _on_nav_requested(self, action: str) -> None:
        snap = self._manual.nav(action)
        if snap is None:
            return
        self._apply_manual_snapshot(snap)
        self.manual_board_changed.emit(
            snap.board, snap.next_color, snap.last_move,
            snap.b_captures, snap.w_captures,
        )

    def _on_pass_requested(self) -> None:
        snap = self._manual.pass_move()
        if snap is None:
            return
        self._apply_manual_snapshot(snap)
        # pass 需要重置打劫链（chain 否则会把"同盘面"当 case C 不前进）
        if self._controller.analysis_scheduler is not None:
            self._controller.analysis_scheduler.reset_chain()
        self.manual_board_changed.emit(
            snap.board, snap.next_color, snap.last_move,
            snap.b_captures, snap.w_captures,
        )

    def _apply_manual_snapshot(self, snap) -> None:
        """把 ManualSnapshot 应用到 UI + 内部快照。"""
        self._current_board = snap.board
        self._current_next_color = snap.next_color
        self._current_last_move = snap.last_move
        self._current_captures = (snap.b_captures, snap.w_captures)

        self._board_painter.set_board(snap.board)
        self._board_painter.set_next_color(snap.next_color)
        self._board_painter.set_last_move(snap.last_move)
        self._board_painter.set_recommendations([])
        self._board_painter.clear_variation()
        self._game_settings_row.set_next_color(snap.next_color)
        self._three_metrics_panel.set_captures(
            snap.b_captures, snap.w_captures,
        )
        self._latest_analysis = None
        self._nav_row.update_state(
            snap.history_idx, snap.history_total,
        )

    # ------------------------------------------------------------------
    # 内部：按钮 / 槽
    # ------------------------------------------------------------------

    def _on_intensity_btn_clicked(self, idx: int) -> None:
        self._intensity_idx = idx
        self.intensity_changed.emit(idx)

    @pyqtSlot()
    def _on_system_clicked(self) -> None:
        """系统配置 + GPU 测速对话框。"""
        from foxgo.ui.settings_dialog import SettingsDialog
        dlg = SettingsDialog(self)
        dlg.exec()

    def _on_relayout_clicked(self) -> None:
        """F5 = F6 重定位 / 重布局。

        PLAY 模式：让 sidebar 与 GameWindow 真实盘面对齐。
        LIVE 模式：退出手动模式 + emit layout_relayout_requested。
        """
        if self._app_mode == AppMode.PLAY:
            try:
                pc = self._controller.play_controller
                if pc is not None:
                    pc.refresh_sidebar_to_real_board()
                    log.info("[sidebar] F5 PLAY 模式：同步真实盘面")
                    return
            except Exception as e:
                log.error("[sidebar] PLAY 模式 F5 失败: %s", e)

        # LIVE 模式：清手动 + 让 controller 处理
        self._manual.exit()
        self._nav_row.update_state(0, 0)
        self._nav_row.setVisible(False)
        if self._controller.analysis_scheduler is not None:
            self._controller.analysis_scheduler.set_manual_mode(False)
        self.layout_relayout_requested.emit()

    def _on_board_painter_hover(self, rc) -> None:
        self._hover_rc = rc
        if rc is None:
            self._board_painter.clear_variation()
        else:
            self._refresh_variation(rc)

    def _refresh_variation(self, rc: tuple[int, int]) -> None:
        if self._latest_analysis is None:
            self._board_painter.clear_variation()
            return
        row, col = rc
        move_str = rowcol_to_katago(row, col)
        for mv in self._latest_analysis.moves:
            if mv.move == move_str and mv.pv:
                self._board_painter.set_variation(mv.pv)
                return
        self._board_painter.clear_variation()

    # ------------------------------------------------------------------
    # 状态栏
    # ------------------------------------------------------------------

    def _update_status_bar(self) -> None:
        """phase 优先级覆盖 katago_state。"""
        if self._current_phase == Phase.STARTING:
            self._status_bar.set_text("启动中...")
            return
        if self._current_phase == Phase.RECOVERING:
            self._status_bar.set_text("引擎重启中...")
            return
        if self._current_phase == Phase.DEGRADED:
            self._status_bar.set_text("引擎不可用，识别仍可看")
            return
        if self._current_phase == Phase.SHUTTING_DOWN:
            self._status_bar.set_text("正在关闭...")
            return

        # RUNNING
        if self._app_mode == AppMode.PLAY:
            left_text = "对弈模式"
        elif self._no_board_state == NoBoardReason.LOST:
            left_text = "○ 野狐未运行"
        elif self._no_board_state == NoBoardReason.ABSENT:
            left_text = "○ 等待棋盘"
        else:
            left_text = f"识别 {self._compute_fps()}fps"
        right_text = self._katago_state_text(self._katago_state)
        self._status_bar.set_dual(left_text, right_text)

    def _compute_fps(self) -> int:
        now = time.monotonic()
        while self._fps_timestamps and now - self._fps_timestamps[0] > 1.0:
            self._fps_timestamps.popleft()
        return len(self._fps_timestamps)

    def _katago_state_text(self, state: KatagoState) -> str:
        return {
            KatagoState.STARTING: "引擎启动中",
            KatagoState.READY: (
                "引擎就绪" if not self._is_analyzing else "分析中"
            ),
            KatagoState.FAILED: "引擎启动失败",
            KatagoState.KILLED: "引擎已停止",
            KatagoState.DIED: "引擎意外退出",
        }.get(state, str(state))

    @staticmethod
    def _is_empty_board(board: np.ndarray) -> bool:
        return int(np.count_nonzero(board)) == 0


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _board_equals(
    a: Optional[np.ndarray], b: Optional[np.ndarray],
) -> bool:
    if a is None or b is None:
        return False
    return np.array_equal(a, b)
