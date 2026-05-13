"""PlayWindow：对弈 / 打谱独立窗口。

布局：左 PlayBoard（可缩放正方形）+ 右 320px 控制面板（新对局设置 / 对局中
设置 / 状态 / 底部 SGF 按钮）。

不含业务逻辑——用户操作翻译成 PlayController 调用，UI 更新由 controller 信号驱动。
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Optional

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFileDialog, QGroupBox, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QVBoxLayout, QWidget,
)

from foxgo.core.constants import (
    HANDICAP_OPTIONS_PLAY,
    PLAY_THINK_TIME_DEFAULT_IDX, PLAY_THINK_TIME_OPTIONS,
)
from foxgo.ui.play.board_widget import PlayBoard
from foxgo.ui.play.controller import (
    END_ENGINE_DIED, END_INTERNAL_ERROR, END_KATAGO_RESIGN, END_USER_RESIGN,
    PlayController,
)
from foxgo.ui.play.settings import (
    HUMAN, KATAGO, PLAYER_OPTIONS, PlaySettings, default_komi_for_handicap,
)
from foxgo.ui.play.state import (
    ILLEGAL_KO, ILLEGAL_OCCUPIED, ILLEGAL_SUICIDE, LEGAL,
)

log = logging.getLogger(__name__)


_MOVE_DELAY_MIN = 0.5
_MOVE_DELAY_MAX = 30.0
_MOVE_DELAY_DEFAULT = 3.0


class PlayWindow(QMainWindow):
    """对弈窗口。"""

    closed = pyqtSignal()

    def __init__(
        self, controller: PlayController, parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("FoxGo 对弈窗口")
        self.resize(1280, 880)
        self.setMinimumSize(820, 620)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

        self._controller = controller
        self._has_active_game: bool = False

        self._build_ui()
        self._wire_signals()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------

    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(8)

        self._board_widget = PlayBoard(self)
        root.addWidget(self._board_widget, stretch=1)

        right = QWidget(self)
        right.setFixedWidth(320)
        v = QVBoxLayout(right)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(8)
        v.addWidget(self._build_setup_box())
        v.addWidget(self._build_runtime_box())
        v.addWidget(self._build_status_box())
        v.addStretch(1)
        v.addWidget(self._build_bottom_box())
        root.addWidget(right)

    def _build_setup_box(self) -> QGroupBox:
        """新对局设置（棋份 / 贴目 + 开始）。仅新对局时生效。"""
        gb = QGroupBox("新对局设置", self)
        v = QVBoxLayout(gb)
        v.setSpacing(6)

        self._handicap_combo = QComboBox(self)
        for key, label in HANDICAP_OPTIONS_PLAY:
            self._handicap_combo.addItem(label, key)
        v.addLayout(_labeled_row("棋份", self._handicap_combo))

        self._komi_spin = QDoubleSpinBox(self)
        self._komi_spin.setRange(-100.0, 100.0)
        self._komi_spin.setSingleStep(0.5)
        self._komi_spin.setDecimals(1)
        self._komi_spin.setValue(7.5)
        self._komi_spin.setSuffix(" 目")
        v.addLayout(_labeled_row("贴目", self._komi_spin))

        self._new_game_btn = QPushButton("开始新对局", self)
        self._new_game_btn.setFixedHeight(32)
        self._new_game_btn.setEnabled(False)
        v.addWidget(self._new_game_btn)
        return gb

    def _build_runtime_box(self) -> QGroupBox:
        """对局中可改：黑/白棋手 / 思考时间 / 出招延迟 + 应用。"""
        gb = QGroupBox("对局中（点[应用]生效）", self)
        v = QVBoxLayout(gb)
        v.setSpacing(6)

        self._black_combo = QComboBox(self)
        for key, label in PLAYER_OPTIONS:
            self._black_combo.addItem(label, key)
        v.addLayout(_labeled_row("黑棋手", self._black_combo))

        self._white_combo = QComboBox(self)
        for key, label in PLAYER_OPTIONS:
            self._white_combo.addItem(label, key)
        v.addLayout(_labeled_row("白棋手", self._white_combo))

        self._think_combo = QComboBox(self)
        for label, sec in PLAY_THINK_TIME_OPTIONS:
            self._think_combo.addItem(label, sec)
        self._think_combo.setCurrentIndex(PLAY_THINK_TIME_DEFAULT_IDX)
        v.addLayout(_labeled_row("思考时间", self._think_combo))

        self._delay_spin = QDoubleSpinBox(self)
        self._delay_spin.setRange(_MOVE_DELAY_MIN, _MOVE_DELAY_MAX)
        self._delay_spin.setSingleStep(0.5)
        self._delay_spin.setDecimals(1)
        self._delay_spin.setValue(_MOVE_DELAY_DEFAULT)
        self._delay_spin.setSuffix(" 秒")
        v.addLayout(_labeled_row("出招延迟", self._delay_spin))

        self._apply_btn = QPushButton("应用 上面 4 项", self)
        self._apply_btn.setFixedHeight(28)
        v.addWidget(self._apply_btn)

        v.addSpacing(4)

        self._pda_btn = QPushButton("激进模式：关（标准）", self)
        self._pda_btn.setCheckable(True)
        self._pda_btn.setFixedHeight(28)
        v.addWidget(self._pda_btn)

        nav_row = QHBoxLayout()
        self._nav_back_btn = QPushButton("◀ 上一手", self)
        self._nav_forward_btn = QPushButton("下一手 ▶", self)
        for b in (self._nav_back_btn, self._nav_forward_btn):
            b.setFixedHeight(28)
            nav_row.addWidget(b)
        v.addLayout(nav_row)

        row = QHBoxLayout()
        self._undo_btn = QPushButton("悔棋", self)
        self._pass_btn = QPushButton("停一手", self)
        self._resign_btn = QPushButton("认输", self)
        for b in (self._undo_btn, self._pass_btn, self._resign_btn):
            b.setFixedHeight(28)
            row.addWidget(b)
        v.addLayout(row)

        self._score_btn = QPushButton("算目（KataGo final_score）", self)
        self._score_btn.setFixedHeight(28)
        v.addWidget(self._score_btn)
        return gb

    def _build_status_box(self) -> QGroupBox:
        gb = QGroupBox("状态", self)
        v = QVBoxLayout(gb)
        v.setSpacing(4)
        big_font = QFont()
        big_font.setPointSize(11)
        self._lbl_turn = QLabel("回合：—", self)
        self._lbl_move_count = QLabel("手数：0", self)
        self._lbl_thinking = QLabel("对弈引擎启动中...（约 30 秒）", self)
        self._lbl_thinking.setWordWrap(True)
        for lbl in (self._lbl_turn, self._lbl_move_count, self._lbl_thinking):
            lbl.setFont(big_font)
            v.addWidget(lbl)
        return gb

    def _build_bottom_box(self) -> QWidget:
        w = QWidget(self)
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(4)
        self._fullscreen_btn = QPushButton("全屏", self)
        self._load_sgf_btn = QPushButton("加载 SGF", self)
        self._save_sgf_btn = QPushButton("保存 SGF", self)
        self._close_btn = QPushButton("关闭", self)
        self._close_btn.setStyleSheet("background:#a83232;color:white;")
        for btn in (self._fullscreen_btn, self._load_sgf_btn,
                    self._save_sgf_btn, self._close_btn):
            btn.setFixedHeight(28)
            h.addWidget(btn)
        return w

    # ------------------------------------------------------------------
    # 信号连接
    # ------------------------------------------------------------------

    def _wire_signals(self) -> None:
        self._board_widget.stone_placed.connect(self._on_board_click)
        self._new_game_btn.clicked.connect(self._on_new_game_clicked)
        self._apply_btn.clicked.connect(self._on_apply_clicked)
        self._undo_btn.clicked.connect(self._on_undo_clicked)
        self._pass_btn.clicked.connect(self._on_pass_clicked)
        self._resign_btn.clicked.connect(self._on_resign_clicked)
        self._score_btn.clicked.connect(self._on_score_clicked)
        self._nav_back_btn.clicked.connect(lambda: self._controller.nav_back())
        self._nav_forward_btn.clicked.connect(
            lambda: self._controller.nav_forward(),
        )
        self._pda_btn.toggled.connect(self._on_pda_toggled)
        self._fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        self._load_sgf_btn.clicked.connect(self._on_load_sgf)
        self._save_sgf_btn.clicked.connect(self._on_save_sgf)
        self._close_btn.clicked.connect(self.close)

        self._handicap_combo.currentIndexChanged.connect(self._on_handicap_changed)
        self._on_handicap_changed()   # 初始化触发

        self._controller.engine_state_changed.connect(self._on_engine_state)
        self._controller.game_started.connect(self._on_game_started)
        self._controller.board_updated.connect(self._on_board_updated)
        self._controller.katago_thinking.connect(self._on_katago_thinking)
        self._controller.katago_moved.connect(self._on_katago_moved)
        self._controller.game_ended.connect(self._on_game_ended)
        self._controller.move_reverted.connect(self._on_move_reverted)
        self._controller.score_calculated.connect(self._on_score_calculated)

    # ------------------------------------------------------------------
    # UI 事件
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_handicap_changed(self) -> None:
        key = self._handicap_combo.currentData()
        self._komi_spin.setValue(default_komi_for_handicap(key))

    @pyqtSlot()
    def _on_new_game_clicked(self) -> None:
        if not self._controller.is_engine_ready():
            QMessageBox.warning(
                self, "KataGo 未就绪", "对弈引擎尚未启动完成，请稍候。",
            )
            return
        try:
            settings = PlaySettings.from_ui(
                handicap_key=self._handicap_combo.currentData(),
                komi=float(self._komi_spin.value()),
                black_player=self._black_combo.currentData(),
                white_player=self._white_combo.currentData(),
                think_time_s=float(self._think_combo.currentData()),
                move_delay_s=float(self._delay_spin.value()),
            )
        except ValueError as e:
            QMessageBox.warning(self, "设置错误", str(e))
            return
        if not self._controller.new_game(settings):
            QMessageBox.warning(
                self, "无法开局", "KataGo 引擎未就绪，请稍后再试。",
            )

    @pyqtSlot()
    def _on_apply_clicked(self) -> None:
        if not self._has_active_game:
            self._lbl_thinking.setText("尚未开局，请先点[开始新对局]")
            return
        try:
            self._controller.update_players(
                black_player=self._black_combo.currentData(),
                white_player=self._white_combo.currentData(),
            )
            self._controller.set_think_time(float(self._think_combo.currentData()))
            self._controller.set_move_delay(float(self._delay_spin.value()))
            self._lbl_thinking.setText("已应用：黑/白/思考/延迟")
        except ValueError as e:
            QMessageBox.warning(self, "设置错误", str(e))

    @pyqtSlot(int, int)
    def _on_board_click(self, row: int, col: int) -> None:
        legality = self._controller.user_play(row, col)
        if legality not in (LEGAL, ILLEGAL_KO, ILLEGAL_SUICIDE, ILLEGAL_OCCUPIED):
            log.warning("[play_window] 未知 legality: %r", legality)

    @pyqtSlot()
    def _on_undo_clicked(self) -> None:
        if not self._controller.undo():
            if (self._controller.has_active_game()
                    and self._controller.is_katago_turn()
                    and not self._controller.is_self_play()):
                self._lbl_thinking.setText("悔棋请等 KataGo 出完手")

    @pyqtSlot()
    def _on_pass_clicked(self) -> None:
        if not self._controller.user_pass():
            self._lbl_thinking.setText("现在不是您的回合，无法停一手")

    @pyqtSlot()
    def _on_resign_clicked(self) -> None:
        if self._controller.has_active_game():
            self._controller.resign()

    @pyqtSlot()
    def _on_score_clicked(self) -> None:
        if not self._controller.calculate_score():
            self._lbl_thinking.setText("无对局或引擎未就绪，无法算目")
        else:
            self._lbl_thinking.setText("算目中...")

    @pyqtSlot(bool, str)
    def _on_score_calculated(self, ok: bool, result: str) -> None:
        if not ok:
            self._lbl_thinking.setText(f"算目失败：{result}")
            QMessageBox.warning(
                self, "算目失败", f"KataGo 算目失败：\n{result}",
            )
            return
        if result == "0":
            msg = "和棋（双方目数相同）"
        elif result.startswith("B+"):
            msg = f"黑方胜 {result[2:]} 目"
        elif result.startswith("W+"):
            msg = f"白方胜 {result[2:]} 目"
        else:
            msg = f"结果：{result}"
        self._lbl_thinking.setText(f"算目结果：{msg}")
        QMessageBox.information(self, "算目结果", msg)

    @pyqtSlot(bool)
    def _on_pda_toggled(self, on: bool) -> None:
        self._controller.set_aggressive(on)
        self._pda_btn.setText(
            "激进模式：开（让子专精，下凶招）" if on
            else "激进模式：关（标准）"
        )

    @pyqtSlot()
    def _toggle_fullscreen(self) -> None:
        if self.isFullScreen():
            self.showNormal()
        else:
            self.showFullScreen()

    @pyqtSlot()
    def _on_load_sgf(self) -> None:
        if not self._controller.is_engine_ready():
            QMessageBox.warning(
                self, "KataGo 未就绪", "对弈引擎尚未启动完成，请稍候。",
            )
            return
        path, _ = QFileDialog.getOpenFileName(
            self, "加载 SGF", "", "SGF (*.sgf);;所有文件 (*)",
        )
        if not path:
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                sgf_text = f.read()
        except Exception as e:
            QMessageBox.warning(self, "读取失败", str(e))
            return
        ok = self._controller.load_sgf(sgf_text)
        if ok:
            QMessageBox.information(
                self, "加载成功",
                f"已加载：\n{path}\n\n默认双 human（打谱模式）。"
                f"如需让 KataGo 接管某方，改棋手 combo 后点[应用]。",
            )
        else:
            QMessageBox.warning(self, "加载失败", "SGF 解析失败或引擎未就绪。")

    @pyqtSlot()
    def _on_save_sgf(self) -> None:
        sgf = self._controller.export_sgf()
        if sgf is None:
            QMessageBox.information(self, "无对局", "尚未开始对局，无可保存内容。")
            return
        default = f"foxgo_{datetime.now().strftime('%Y%m%d_%H%M%S')}.sgf"
        path, _ = QFileDialog.getSaveFileName(
            self, "保存 SGF", default, "SGF (*.sgf)",
        )
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(sgf)
            QMessageBox.information(self, "保存成功", f"已保存：\n{path}")
        except Exception as e:
            QMessageBox.warning(self, "保存失败", str(e))

    # ------------------------------------------------------------------
    # Controller 信号 → UI
    # ------------------------------------------------------------------

    @pyqtSlot(str)
    def _on_engine_state(self, state_str: str) -> None:
        if state_str == "ready":
            self._new_game_btn.setEnabled(True)
            if not self._has_active_game:
                self._lbl_thinking.setText("对弈引擎就绪，可开始新对局")
        elif state_str == "failed":
            self._new_game_btn.setEnabled(False)
            self._lbl_thinking.setText("对弈引擎启动失败")
            self._board_widget.set_input_enabled(False)
            QMessageBox.critical(
                self, "KataGo 启动失败",
                "对弈引擎启动失败。请检查 KataGo 路径配置 + GPU 驱动。",
            )
        elif state_str == "died":
            self._new_game_btn.setEnabled(False)
            self._lbl_thinking.setText("对弈引擎进程已退出")
            self._board_widget.set_input_enabled(False)
            QMessageBox.critical(
                self, "对弈引擎崩溃",
                "对弈用 KataGo 进程意外退出。请关闭对弈窗口后重新进入。",
            )

    @pyqtSlot(object, str, str, str, int)
    def _on_game_started(
        self, board: np.ndarray, next_color: str,
        black_player: str, white_player: str, handicap_n: int,
    ) -> None:
        self._has_active_game = True
        for combo, player in (
            (self._black_combo, black_player),
            (self._white_combo, white_player),
        ):
            combo.blockSignals(True)
            combo.setCurrentIndex(0 if player == HUMAN else 1)
            combo.blockSignals(False)

        # 让 5+ 子局自动激进
        want_aggressive = handicap_n >= 5
        if self._pda_btn.isChecked() != want_aggressive:
            self._pda_btn.blockSignals(True)
            self._pda_btn.setChecked(want_aggressive)
            self._pda_btn.blockSignals(False)
            self._controller.set_aggressive(want_aggressive)

        next_player = black_player if next_color == "B" else white_player
        if next_player == HUMAN:
            text = (
                "您先下"
                if (black_player != HUMAN or white_player != HUMAN)
                else "黑方先下"
            )
            self._lbl_thinking.setText(text)
        else:
            self._lbl_thinking.setText("KataGo 先手...")

    @pyqtSlot(object, object, int, str)
    def _on_board_updated(
        self, board: np.ndarray, last_move: Optional[tuple[int, int]],
        move_count: int, next_color: str,
    ) -> None:
        self._board_widget.set_board(board)
        self._board_widget.set_last_move(last_move)
        is_human_turn = (
            self._has_active_game and self._controller.is_user_turn()
        )
        self._board_widget.set_input_enabled(is_human_turn)

        turn_str = "黑 ●" if next_color == "B" else "白 ○"
        next_player = (
            self._controller.get_players()[0 if next_color == "B" else 1]
            if self._has_active_game else "—"
        )
        who = "人" if next_player == HUMAN else "KataGo"
        self._lbl_turn.setText(f"回合：{turn_str}（{who}）")
        self._lbl_move_count.setText(f"手数：{move_count}")

    @pyqtSlot(float)
    def _on_katago_thinking(self, max_time: float) -> None:
        self._lbl_thinking.setText(
            f"KataGo 思考中…（最长 {max_time:.0f}s，自适应）",
        )

    @pyqtSlot(str, float)
    def _on_katago_moved(self, move: str, elapsed: float) -> None:
        if move == "pass":
            self._lbl_thinking.setText(f"KataGo 选择停一手（{elapsed:.1f}s）")
        else:
            self._lbl_thinking.setText(f"KataGo 已下：{move}（{elapsed:.1f}s）")

    @pyqtSlot(str, str)
    def _on_game_ended(self, reason: str, message: str) -> None:
        self._has_active_game = False
        self._board_widget.set_input_enabled(False)
        self._lbl_thinking.setText(message)
        if reason == END_KATAGO_RESIGN:
            QMessageBox.information(self, "KataGo 认输", message)
        elif reason == END_USER_RESIGN:
            QMessageBox.information(self, "已认输", message)
        elif reason == END_INTERNAL_ERROR:
            QMessageBox.critical(self, "内部错误", message)
        # END_ENGINE_DIED 不弹窗（state="died" 已弹）

    @pyqtSlot(str)
    def _on_move_reverted(self, reason: str) -> None:
        self._lbl_thinking.setText(f"已撤销最后一手：{reason}")

    # ------------------------------------------------------------------
    # 关闭
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        log.info("[play_window] closing")
        try:
            self._controller.disconnect_engine_signals()
        except Exception:
            pass
        for sig, slot in (
            (self._controller.engine_state_changed, self._on_engine_state),
            (self._controller.game_started, self._on_game_started),
            (self._controller.board_updated, self._on_board_updated),
            (self._controller.katago_thinking, self._on_katago_thinking),
            (self._controller.katago_moved, self._on_katago_moved),
            (self._controller.game_ended, self._on_game_ended),
            (self._controller.move_reverted, self._on_move_reverted),
            (self._controller.score_calculated, self._on_score_calculated),
        ):
            try:
                sig.disconnect(slot)
            except (TypeError, RuntimeError):
                pass
        try:
            self.closed.emit()
        except Exception as e:
            log.warning("[play_window] closed emit failed: %s", e)
        event.accept()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_F11:
            self._toggle_fullscreen()
            return
        if event.key() == Qt.Key.Key_Escape and self.isFullScreen():
            self.showNormal()
            return
        super().keyPressEvent(event)


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _labeled_row(label_text: str, widget: QWidget) -> QHBoxLayout:
    h = QHBoxLayout()
    lbl = QLabel(label_text)
    lbl.setFixedWidth(72)
    h.addWidget(lbl)
    h.addWidget(widget, stretch=1)
    return h
