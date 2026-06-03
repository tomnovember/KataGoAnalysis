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
    AGGRESSIVE_PDA_DEFAULT_LEVEL, AGGRESSIVE_PDA_LEVELS,
    HANDICAP_OPTIONS_PLAY,
    PLAY_THINK_TIME_DEFAULT_IDX, PLAY_THINK_TIME_OPTIONS,
    RULES_OPTIONS,
)
from foxgo.ui.theme import FONT_SMALL, theme_hex
from foxgo.ui.play.board_widget import PlayBoard
from foxgo.ui.play.controller import (
    END_INTERNAL_ERROR, END_KATAGO_RESIGN, END_USER_RESIGN, PlayController,
)
from foxgo.ui.play.settings import (
    HUMAN, KATAGO, MODE_AGGRESSIVE, MODE_DEFAULT, MODE_OPTIONS,
    PLAYER_OPTIONS, PlaySettings, default_komi_for_handicap,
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
    play_theme_changed = pyqtSignal(str)   # 对弈窗切深 / 浅 → controller 持久化

    def __init__(
        self, controller: PlayController, initial_theme: str = "light",
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("FoxGo 对弈窗口")
        self.resize(1280, 880)
        self.setMinimumSize(820, 620)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self._play_theme = "dark" if initial_theme == "dark" else "light"
        self.setStyleSheet(_play_qss(self._play_theme))   # 对弈窗独立主题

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
        """新对局设置（规则 / 棋份 / 贴目 + 开始）。仅新对局时生效。"""
        gb = QGroupBox("新对局设置", self)
        v = QVBoxLayout(gb)
        v.setSpacing(6)

        self._rules_combo = QComboBox(self)
        for key, label in RULES_OPTIONS:
            self._rules_combo.addItem(label, key)
        v.addLayout(_labeled_row("规则", self._rules_combo))

        self._handicap_combo = QComboBox(self)
        for key, label in HANDICAP_OPTIONS_PLAY:
            self._handicap_combo.addItem(label, key)
        v.addLayout(_labeled_row("棋份", self._handicap_combo))

        self._komi_spin = QDoubleSpinBox(self)
        self._komi_spin.setRange(-150.0, 150.0)   # KataGo 硬上限 ±150（Rules::MAX_USER_KOMI）
        self._komi_spin.setToolTip(
            "贴目范围 ±150（KataGo 引擎硬上限）\n负值=倒贴，让先最多倒贴 150 目"
        )
        self._komi_spin.setSingleStep(0.5)
        self._komi_spin.setDecimals(1)
        self._komi_spin.setValue(7.5)
        self._komi_spin.setSuffix(" 目")
        v.addLayout(_labeled_row("贴目", self._komi_spin))

        self._new_game_btn = QPushButton("开始新对局", self)
        self._new_game_btn.setObjectName("primary")
        self._new_game_btn.setFixedHeight(32)
        self._new_game_btn.setEnabled(False)
        v.addWidget(self._new_game_btn)
        return gb

    def _build_runtime_box(self) -> QGroupBox:
        """对局中可改：黑/白棋手 + 黑/白风格 / 思考时间 / 出招延迟 + 应用。"""
        gb = QGroupBox("对局中（点[应用]生效）", self)
        v = QVBoxLayout(gb)
        v.setSpacing(6)

        self._black_combo = QComboBox(self)
        for key, label in PLAYER_OPTIONS:
            self._black_combo.addItem(label, key)
        v.addLayout(_labeled_row("黑棋手", self._black_combo))
        (self._black_mode_combo, self._black_mode_row,
         self._black_pda_combo, self._black_pda_row) = \
            self._build_color_mode_controls(v, "黑")

        self._white_combo = QComboBox(self)
        for key, label in PLAYER_OPTIONS:
            self._white_combo.addItem(label, key)
        v.addLayout(_labeled_row("白棋手", self._white_combo))
        (self._white_mode_combo, self._white_mode_row,
         self._white_pda_combo, self._white_pda_row) = \
            self._build_color_mode_controls(v, "白")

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

        self._apply_btn = QPushButton("应用上面各项", self)
        self._apply_btn.setFixedHeight(28)
        v.addWidget(self._apply_btn)

        v.addSpacing(4)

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
        self._resign_btn.setObjectName("danger")
        for b in (self._undo_btn, self._pass_btn, self._resign_btn):
            b.setFixedHeight(28)
            row.addWidget(b)
        v.addLayout(row)

        self._score_btn = QPushButton("算目（KataGo final_score）", self)
        self._score_btn.setFixedHeight(28)
        v.addWidget(self._score_btn)
        return gb

    def _build_color_mode_controls(self, v: QVBoxLayout, color_label: str):
        """造某方的 [模式 / 激进档] 两行，加入 v，返回控件+行。

        模式块仅该方为 KataGo 时可见；激进档仅 KataGo 且 aggressive 时可见
        （由 _update_mode_rows 动态控制）。
        """
        mode_combo = QComboBox(self)
        for key, label in MODE_OPTIONS:
            mode_combo.addItem(label, key)
        mode_row = _labeled_row_widget(f"{color_label}·模式", mode_combo)
        v.addWidget(mode_row)

        pda_combo = QComboBox(self)
        for level in AGGRESSIVE_PDA_LEVELS:
            pda_combo.addItem(f"{level} 档", level)
        idx = pda_combo.findData(AGGRESSIVE_PDA_DEFAULT_LEVEL)
        if idx >= 0:
            pda_combo.setCurrentIndex(idx)
        pda_combo.setToolTip("激进强度（PDA）：档位越高越偏向搏杀，1=温和 3=最凶")
        pda_row = _labeled_row_widget(f"{color_label}·激进档", pda_combo)
        v.addWidget(pda_row)

        return (mode_combo, mode_row, pda_combo, pda_row)

    def _update_mode_rows(self) -> None:
        """按棋手 / 模式 combo 动态显隐每方的模式块。"""
        for combo, mode_combo, mode_row, pda_row in (
            (self._black_combo, self._black_mode_combo,
             self._black_mode_row, self._black_pda_row),
            (self._white_combo, self._white_mode_combo,
             self._white_mode_row, self._white_pda_row),
        ):
            is_katago = combo.currentData() == KATAGO
            mode_row.setVisible(is_katago)
            is_aggr = is_katago and mode_combo.currentData() == MODE_AGGRESSIVE
            pda_row.setVisible(is_aggr)

    def _sync_mode_ui(
        self, bmode: str, wmode: str, b_lv: int, w_lv: int,
    ) -> None:
        """把每方模式 / 激进档同步到 UI（开局 / SGF 加载后）。"""
        for combo, key in (
            (self._black_mode_combo, bmode), (self._white_mode_combo, wmode),
            (self._black_pda_combo, b_lv), (self._white_pda_combo, w_lv),
        ):
            idx = combo.findData(key)
            if idx >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)
        self._update_mode_rows()

    def _collect_mode_args(self) -> dict:
        """从 UI 收集每方模式参数（new_game / apply 共用）。"""
        return dict(
            black_mode=self._black_mode_combo.currentData() or MODE_DEFAULT,
            white_mode=self._white_mode_combo.currentData() or MODE_DEFAULT,
            black_pda_level=self._black_pda_combo.currentData()
            or AGGRESSIVE_PDA_DEFAULT_LEVEL,
            white_pda_level=self._white_pda_combo.currentData()
            or AGGRESSIVE_PDA_DEFAULT_LEVEL,
        )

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
        self._theme_btn = QPushButton(self._theme_btn_label(), self)
        self._theme_btn.setToolTip("切换对弈窗深 / 浅主题（独立于侧栏）")
        self._theme_btn.clicked.connect(self._on_toggle_theme)
        self._close_btn = QPushButton("关闭", self)
        self._close_btn.setObjectName("danger")
        for btn in (self._fullscreen_btn, self._load_sgf_btn,
                    self._save_sgf_btn, self._theme_btn, self._close_btn):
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
        self._fullscreen_btn.clicked.connect(self._toggle_fullscreen)
        self._load_sgf_btn.clicked.connect(self._on_load_sgf)
        self._save_sgf_btn.clicked.connect(self._on_save_sgf)
        self._close_btn.clicked.connect(self.close)

        self._handicap_combo.currentIndexChanged.connect(self._on_handicap_changed)
        self._rules_combo.currentIndexChanged.connect(self._on_handicap_changed)
        self._on_handicap_changed()   # 初始化触发

        for c in (self._black_combo, self._white_combo,
                  self._black_mode_combo, self._white_mode_combo):
            c.currentIndexChanged.connect(self._update_mode_rows)
        self._update_mode_rows()   # 初始按当前棋手/模式显隐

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
        rules = self._rules_combo.currentData()
        key = self._handicap_combo.currentData()
        self._komi_spin.setValue(default_komi_for_handicap(rules, key))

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
                rules=self._rules_combo.currentData(),
                black_player=self._black_combo.currentData(),
                white_player=self._white_combo.currentData(),
                think_time_s=float(self._think_combo.currentData()),
                move_delay_s=float(self._delay_spin.value()),
                **self._collect_mode_args(),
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
            self._controller.update_modes(**self._collect_mode_args())
            self._controller.set_think_time(float(self._think_combo.currentData()))
            self._controller.set_move_delay(float(self._delay_spin.value()))
            self._lbl_thinking.setText("已应用：黑白棋手/模式/思考/延迟")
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

    @pyqtSlot(object, str, str, str, int, str, str)
    def _on_game_started(
        self, board: np.ndarray, next_color: str,
        black_player: str, white_player: str, handicap_n: int,
        rules: str, handicap_key: str,
    ) -> None:
        self._has_active_game = True
        for combo, player in (
            (self._black_combo, black_player),
            (self._white_combo, white_player),
        ):
            combo.blockSignals(True)
            combo.setCurrentIndex(0 if player == HUMAN else 1)
            combo.blockSignals(False)

        # 每方模式 / 激进档同步（新对局取 UI 值、SGF 加载回默认）
        self._sync_mode_ui(*self._controller.get_modes())

        # 把 setup 区 combo 同步到当前对局（让 SGF 加载后 UI 与对局一致）
        for combo, key in (
            (self._rules_combo, rules),
            (self._handicap_combo, handicap_key),
        ):
            idx = combo.findData(key)
            if idx >= 0:
                combo.blockSignals(True)
                combo.setCurrentIndex(idx)
                combo.blockSignals(False)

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

    def _theme_btn_label(self) -> str:
        return "深色" if self._play_theme == "dark" else "浅色"

    def _on_toggle_theme(self) -> None:
        """对弈窗自己的深 / 浅切换（独立于 sidebar，互不影响）。"""
        self._play_theme = "light" if self._play_theme == "dark" else "dark"
        self.setStyleSheet(_play_qss(self._play_theme))
        self._board_widget.update()
        self._theme_btn.setText(self._theme_btn_label())
        self.play_theme_changed.emit(self._play_theme)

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

def _play_qss(theme_name: str) -> str:
    """对弈窗 QSS（独立主题：用自己这套色，不碰 sidebar 的全局主题）。

    挂在 PlayWindow 自身。objectName: primary = 主操作（蓝高亮）/
    danger = 破坏性（红警示）。
    """
    c = theme_hex(theme_name)
    bg = c["bg"]
    fg = c["fg"]
    btn = c["btn_normal"]
    hover = c["btn_hover"]
    pressed = c["btn_pressed"]
    border = c["btn_sep"]
    accent = c["accent"]
    accent_fg = c["btn_active_fg"]
    muted = c["muted"]
    err = c["error"]
    return f"""
QMainWindow {{ background: {bg}; }}
QWidget {{ background: {bg}; color: {fg}; font-size: {FONT_SMALL}pt; }}
QGroupBox {{ border: 1px solid {border}; border-radius: 4px;
    margin-top: 10px; padding: 8px 6px 6px 6px; }}
QGroupBox::title {{ subcontrol-origin: margin; subcontrol-position: top left;
    left: 8px; padding: 0 4px; color: {muted}; }}
QLabel {{ background: transparent; color: {fg}; }}
QPushButton {{ background: {btn}; color: {fg}; border: none;
    border-radius: 3px; padding: 5px 8px; }}
QPushButton:hover {{ background: {hover}; }}
QPushButton:pressed {{ background: {pressed}; }}
QPushButton:disabled {{ background: {bg}; color: {muted}; }}
QPushButton:checked {{ background: {accent}; color: {accent_fg}; }}
QPushButton#primary {{ background: {accent}; color: {accent_fg}; font-weight: bold; }}
QPushButton#primary:hover {{ background: {accent}; }}
QPushButton#primary:disabled {{ background: {btn}; color: {muted}; }}
QPushButton#danger {{ background: {err}; color: white; }}
QPushButton#danger:hover {{ background: {err}; }}
QComboBox {{ background: {btn}; color: {fg}; border: 1px solid {border};
    border-radius: 3px; padding: 2px 4px; }}
QComboBox:hover {{ background: {hover}; }}
QComboBox:disabled {{ color: {muted}; background: {bg}; }}
QComboBox::drop-down {{ border: none; width: 14px; }}
QComboBox::down-arrow {{ width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid {fg}; }}
QComboBox QAbstractItemView {{ background: {btn}; color: {fg};
    selection-background-color: {hover}; border: 1px solid {border}; }}
QDoubleSpinBox {{ background: {btn}; color: {fg}; border: 1px solid {border};
    border-radius: 3px; padding: 2px 4px; }}
QDoubleSpinBox::up-button, QDoubleSpinBox::down-button {{
    background: {btn}; border: none; width: 14px; }}
QDoubleSpinBox::up-arrow {{ width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-bottom: 5px solid {fg}; }}
QDoubleSpinBox::down-arrow {{ width: 0; height: 0;
    border-left: 4px solid transparent; border-right: 4px solid transparent;
    border-top: 5px solid {fg}; }}
QMessageBox {{ background: {bg}; }}
QToolTip {{ background: {btn}; color: {fg};
    border: 1px solid {border}; padding: 4px; }}
"""


def _labeled_row(label_text: str, widget: QWidget) -> QHBoxLayout:
    h = QHBoxLayout()
    lbl = QLabel(label_text)
    lbl.setFixedWidth(72)
    h.addWidget(lbl)
    h.addWidget(widget, stretch=1)
    return h


def _labeled_row_widget(label_text: str, widget: QWidget) -> QWidget:
    """同 _labeled_row，但包成 QWidget 便于整行 show/hide。"""
    w = QWidget()
    h = QHBoxLayout(w)
    h.setContentsMargins(0, 0, 0, 0)
    lbl = QLabel(label_text)
    lbl.setFixedWidth(72)
    h.addWidget(lbl)
    h.addWidget(widget, stretch=1)
    return w
