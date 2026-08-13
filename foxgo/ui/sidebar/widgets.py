"""Sidebar 10 个区域 widget。

每个 widget 独立 QWidget 子类，由 Sidebar 主类组装。
"""
from __future__ import annotations

import logging

from PyQt6.QtCore import Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QHBoxLayout, QLabel, QPushButton, QToolTip,
    QVBoxLayout, QWidget,
)

from foxgo.core.constants import (
    AGGRESSIVE_PDA_DEFAULT_LEVEL, AGGRESSIVE_PDA_LEVELS,
    DEFAULT_KOMI, DEFAULT_RULES, HANDICAP_KOMI_TABLE,
    HANDICAP_OPTIONS_SIDEBAR, INTENSITY_DEFAULT_IDX, INTENSITY_INT_TO_STR,
    RULES_OPTIONS, SIDEBAR_INNER_PAD,
    WIDE_ROOT_NOISE_DEFAULT, WIDE_ROOT_NOISE_REVIEW, WIDE_ROOT_NOISE_STRONGEST,
)
from foxgo.core.types import AppMode, GameSettings, MoveInfo
from foxgo.ui.sidebar.style import (
    action_btn_style, btn_style, combo_style, fmt_visits, make_vsep,
    spinbox_style,
)
from foxgo.ui.theme import (
    ACCENT_COLOR, BG_COLOR, BTN_NORMAL_BG, BTN_SEP_COLOR, C_MUTED, FG_COLOR,
    FONT_SMALL, LIGHT_ERROR_COLOR, current_theme,
)

log = logging.getLogger(__name__)


# ===========================================================================
# 区域 0 — StatusBar
# ===========================================================================

class StatusBar(QWidget):
    """双段状态栏（左/右）或全宽单段。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text_left = "○ 野狐未运行"
        self._text_right = ""
        self._dual = False

    def set_text(self, text: str) -> None:
        self._text_left = text
        self._text_right = ""
        self._dual = False
        self.update()

    def set_dual(self, left: str, right: str) -> None:
        self._text_left = left
        self._text_right = right
        self._dual = True
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)
        p.setFont(QFont("Consolas", FONT_SMALL))
        p.setPen(QPen(FG_COLOR))
        if self._dual:
            half = self.width() // 2
            p.drawText(
                SIDEBAR_INNER_PAD, 0,
                half - SIDEBAR_INNER_PAD, self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self._text_left,
            )
            p.drawText(
                half, 0,
                half - SIDEBAR_INNER_PAD, self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                self._text_right,
            )
        else:
            p.drawText(
                SIDEBAR_INNER_PAD, 0,
                self.width() - 2 * SIDEBAR_INNER_PAD, self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self._text_left,
            )


# ===========================================================================
# 区域 0b — GameSettingsRow
# ===========================================================================

class GameSettingsRow(QWidget):
    """规则 / 棋份 / 贴目 + 应用/重置 + 轮黑轮白校正按钮，单行 28px。"""

    settings_applied = pyqtSignal(object)               # GameSettings
    next_color_override_requested = pyqtSignal(str)     # 'B' / 'W'

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._committed = GameSettings(
            rules=DEFAULT_RULES, handicap="even", komi=DEFAULT_KOMI,
        )
        self._next_color: str = "B"

        layout = QHBoxLayout(self)
        layout.setContentsMargins(SIDEBAR_INNER_PAD, 2, SIDEBAR_INNER_PAD, 2)
        layout.setSpacing(4)

        self._rules_combo = QComboBox(self)
        for key, label in RULES_OPTIONS:
            self._rules_combo.addItem(label, key)
        self._rules_combo.setFixedHeight(22)
        self._rules_combo.currentIndexChanged.connect(self._on_dropdown_changed)

        self._handicap_combo = QComboBox(self)
        for key, label in HANDICAP_OPTIONS_SIDEBAR:
            self._handicap_combo.addItem(label, key)
        self._handicap_combo.setFixedHeight(22)
        self._handicap_combo.currentIndexChanged.connect(
            self._on_dropdown_changed,
        )

        self._komi_spin = QDoubleSpinBox(self)
        self._komi_spin.setRange(-150.0, 150.0)   # KataGo 硬上限 ±150（Rules::MAX_USER_KOMI）
        self._komi_spin.setSingleStep(0.5)
        self._komi_spin.setDecimals(1)
        self._komi_spin.setFixedHeight(22)
        self._komi_spin.setFixedWidth(72)

        self._apply_btn = QPushButton("应用", self)
        self._apply_btn.setFixedHeight(22)
        self._apply_btn.clicked.connect(self._on_apply)

        self._reset_btn = QPushButton("重置", self)
        self._reset_btn.setFixedHeight(22)
        self._reset_btn.clicked.connect(self._on_reset)

        self._next_color_btn = QPushButton("轮黑", self)
        self._next_color_btn.setFixedHeight(22)
        self._next_color_btn.clicked.connect(self._on_toggle_next_color)

        layout.addWidget(self._rules_combo)
        layout.addWidget(self._handicap_combo)
        layout.addWidget(self._komi_spin)
        layout.addWidget(self._apply_btn)
        layout.addWidget(self._reset_btn)
        layout.addStretch(1)
        layout.addWidget(self._next_color_btn)

        self.apply_theme()
        self._sync_inputs_from_committed()

    def apply_theme(self) -> None:
        """主题切换：重设下拉 / 数字框 / 按钮样式。"""
        combo_qss = combo_style()
        for c in (self._rules_combo, self._handicap_combo):
            c.setStyleSheet(combo_qss)
        self._komi_spin.setStyleSheet(spinbox_style())
        for b in (self._apply_btn, self._reset_btn, self._next_color_btn):
            b.setStyleSheet(action_btn_style())

    def set_next_color(self, color: str) -> None:
        """外部驱动按钮显示。"""
        if color not in ("B", "W") or color == self._next_color:
            return
        self._next_color = color
        self._next_color_btn.setText("轮黑" if color == "B" else "轮白")

    def _on_dropdown_changed(self, _idx: int) -> None:
        rules = self._rules_combo.currentData()
        handicap = self._handicap_combo.currentData()
        default_komi = HANDICAP_KOMI_TABLE.get((rules, handicap))
        if default_komi is not None:
            self._komi_spin.blockSignals(True)
            self._komi_spin.setValue(default_komi)
            self._komi_spin.blockSignals(False)

    def _on_apply(self) -> None:
        settings = GameSettings(
            rules=self._rules_combo.currentData(),
            handicap=self._handicap_combo.currentData(),
            komi=float(self._komi_spin.value()),
        )
        self._committed = settings
        self.settings_applied.emit(settings)

    def _on_reset(self) -> None:
        self._sync_inputs_from_committed()

    def _on_toggle_next_color(self) -> None:
        new_color = "W" if self._next_color == "B" else "B"
        self.set_next_color(new_color)
        self.next_color_override_requested.emit(new_color)

    def _sync_inputs_from_committed(self) -> None:
        for combo, key in (
            (self._rules_combo, self._committed.rules),
            (self._handicap_combo, self._committed.handicap),
        ):
            for i in range(combo.count()):
                if combo.itemData(i) == key:
                    combo.blockSignals(True)
                    combo.setCurrentIndex(i)
                    combo.blockSignals(False)
                    break
        self._komi_spin.blockSignals(True)
        self._komi_spin.setValue(self._committed.komi)
        self._komi_spin.blockSignals(False)


# ===========================================================================
# 区域 1 — AdvantageBar
# ===========================================================================

class AdvantageBar(QWidget):
    """胜率进度条（紧凑 32px）。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._winrate: float = 0.5

    def update_data(self, winrate: float) -> None:
        self._winrate = max(0.0, min(1.0, winrate))
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)

        bar_h = 24
        bar_y = 4
        bar_w = self.width() - 2 * SIDEBAR_INNER_PAD
        bar_x = SIDEBAR_INNER_PAD

        p.fillRect(bar_x, bar_y, bar_w, bar_h, QColor(60, 60, 60))
        black_w = int(bar_w * self._winrate)
        p.fillRect(bar_x, bar_y, black_w, bar_h, QColor(26, 26, 26))
        p.fillRect(
            bar_x + black_w, bar_y, bar_w - black_w, bar_h,
            QColor(220, 220, 220),
        )

        p.setFont(QFont("Consolas", FONT_SMALL))
        black_pct = int(self._winrate * 100)
        white_pct = 100 - black_pct
        p.setPen(QPen(QColor(220, 220, 220)))
        p.drawText(
            bar_x + 4, bar_y, 60, bar_h,
            Qt.AlignmentFlag.AlignVCenter, f"黑 {black_pct}%",
        )
        p.setPen(QPen(QColor(26, 26, 26)))
        p.drawText(
            bar_x + bar_w - 64, bar_y, 60, bar_h,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f"白 {white_pct}%",
        )

        # 跟主题的边框：黑块在深背景、白块在浅背景下会融边，靠边框保证
        # 胜率条轮廓在深 / 浅主题下都清晰（黑白块本身保持棋子语义色）。
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(BTN_SEP_COLOR))
        p.drawRect(bar_x, bar_y, bar_w - 1, bar_h - 1)


# ===========================================================================
# 区域 2 — ThreeMetricsPanel
# ===========================================================================

class ThreeMetricsPanel(QWidget):
    """目差 / LCB / 先验 / 提子 四列指标，单行 24px。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._score_lead: float = 0.0
        self._lcb: float = 0.5
        self._prior: float = 0.0
        self._black_captures: int = 0
        self._white_captures: int = 0

    def set_captures(self, b: int, w: int) -> None:
        self._black_captures = b
        self._white_captures = w
        self.update()

    def update_data(
        self, score_lead: float, lcb: float, prior: float,
    ) -> None:
        self._score_lead = score_lead
        self._lcb = lcb
        self._prior = prior
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)
        p.setFont(QFont("Consolas", FONT_SMALL))

        sign = "+" if self._score_lead >= 0 else ""
        items = [
            f"目差: {sign}{self._score_lead:.1f}",
            f"LCB: {self._lcb:.1%}",
            f"先验: {self._prior:.1%}",
            f"提子 黑{self._black_captures} 白{self._white_captures}",
        ]
        col_w = (self.width() - 2 * SIDEBAR_INNER_PAD) // len(items)
        for i, text in enumerate(items):
            x = SIDEBAR_INNER_PAD + i * col_w
            p.setPen(QPen(ACCENT_COLOR if i == 0 else FG_COLOR))
            p.drawText(
                x, 0, col_w, self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                text,
            )


# ===========================================================================
# 区域 4 — MoveTable
# ===========================================================================

class MoveTable(QWidget):
    """top 5 推荐手表格。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._moves: list[MoveInfo] = []

    def set_moves(self, moves: list[MoveInfo]) -> None:
        self._moves = moves[:5]
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)
        if not self._moves:
            return

        p.setFont(QFont("Consolas", FONT_SMALL))
        avail_w = self.width() - 2 * SIDEBAR_INNER_PAD
        row_h = self.height() // 6   # header + 5 数据行

        # 列宽比例：# 落点 胜率 目差 visits LCB 先验
        fracs = [0.05, 0.10, 0.15, 0.15, 0.17, 0.17, 0.21]
        headers = ["#", "落点", "胜率", "目差", "visits", "LCB", "先验"]
        col_widths = [int(avail_w * f) for f in fracs]
        col_x = [SIDEBAR_INNER_PAD]
        for w in col_widths[:-1]:
            col_x.append(col_x[-1] + w)

        p.setPen(QPen(C_MUTED))
        for i, h in enumerate(headers):
            p.drawText(
                col_x[i], 0, col_widths[i], row_h,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                h,
            )

        for ri, mv in enumerate(self._moves):
            y = (ri + 1) * row_h
            p.setPen(QPen(ACCENT_COLOR if ri == 0 else FG_COLOR))
            row_data = [
                str(ri + 1),
                mv.move,
                f"{mv.winrate:.1%}",
                f"{mv.score_lead:+.1f}",
                fmt_visits(mv.visits),
                f"{mv.lcb:.1%}",
                f"{mv.prior:.1%}",
            ]
            for ci, val in enumerate(row_data):
                p.drawText(
                    col_x[ci], y, col_widths[ci], row_h,
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                    val,
                )


# ===========================================================================
# 区域 5 — MoveEvalLabel
# ===========================================================================

class MoveEvalLabel(QWidget):
    """本手评价一行。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._text = ""

    def update_eval(
        self,
        best_move: MoveInfo | None,
        last_move: tuple[int, int] | None,
    ) -> None:
        if best_move is None or last_move is None:
            self._text = ""
        else:
            self._text = (
                f"最优: {best_move.move}  胜率 {best_move.winrate:.1%}"
                f"  目差 {best_move.score_lead:+.1f}"
            )
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)
        p.setFont(QFont("Consolas", FONT_SMALL))
        p.setPen(QPen(C_MUTED))
        p.drawText(
            SIDEBAR_INNER_PAD, 0,
            self.width() - 2 * SIDEBAR_INNER_PAD, self.height(),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            self._text,
        )


# ===========================================================================
# 区域 6 — VisitsEloPanel
# ===========================================================================

class VisitsEloPanel(QWidget):
    """节点数 / 已算时间，单行 24px。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._visits: int = 0
        self._elapsed_ms: int = 0

    def update_data(self, visits: int, elapsed_ms: int) -> None:
        self._visits = visits
        self._elapsed_ms = elapsed_ms
        self.update()

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.fillRect(self.rect(), BG_COLOR)
        p.setFont(QFont("Consolas", FONT_SMALL))
        p.setPen(QPen(FG_COLOR))

        col_w = (self.width() - 2 * SIDEBAR_INNER_PAD) // 2
        items = [
            f"节点: {fmt_visits(self._visits)}",
            f"已算: {self._elapsed_ms / 1000.0:.1f}s",
        ]
        for i, text in enumerate(items):
            x = SIDEBAR_INNER_PAD + i * col_w
            p.drawText(
                x, 0, col_w, self.height(),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignHCenter,
                text,
            )


# ===========================================================================
# 区域 7 — IntensityOverlayRow
# ===========================================================================

class _HelpLabel(QLabel):
    """圆圈「?」提示：悬浮 0.5s 才显示、离开 0.5s 才隐藏（避免鼠标滑过即弹出）。"""

    def __init__(self, tip: str, parent=None) -> None:
        super().__init__("?", parent)
        self._tip = tip
        self.setFixedSize(16, 16)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.apply_theme()
        self._show_timer = QTimer(self)
        self._show_timer.setSingleShot(True)
        self._show_timer.timeout.connect(self._show_tip)
        self._hide_timer = QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(QToolTip.hideText)

    def enterEvent(self, event) -> None:
        self._hide_timer.stop()
        self._show_timer.start(500)
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._show_timer.stop()
        self._hide_timer.start(500)
        super().leaveEvent(event)

    def _show_tip(self) -> None:
        QToolTip.showText(self.mapToGlobal(self.rect().bottomLeft()), self._tip)

    def apply_theme(self) -> None:
        self.setStyleSheet(
            f"color: {FG_COLOR.name()}; background: {BTN_NORMAL_BG.name()};"
            f" border: 1px solid {BTN_SEP_COLOR.name()}; border-radius: 8px;"
            f" font-size: {FONT_SMALL}pt;"
        )


class IntensityOverlayRow(QWidget):
    """分析控制行（两行 56px）。所有选项平铺为按钮、点击高亮：
    行1「计算」= 6 档搜索时长；行2 = 模式(默认/激进[+档]) ｜ 排序(稳健/多目)
    ｜ 棋力(最强/复盘) ｜ 推荐 变化图。"""

    intensity_changed = pyqtSignal(int)
    variation_toggled = pyqtSignal(bool)
    recommendation_hover_only_toggled = pyqtSignal(bool)
    f2_count_changed = pyqtSignal(int)
    wide_root_noise_changed = pyqtSignal(float)
    sort_mode_changed = pyqtSignal(int)   # 0=稳健(胜率优先) / 1=多目
    pda_changed = pyqtSignal(float)        # 0=默认(客观) / 1.0-3.0=激进档

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._active_intensity = INTENSITY_DEFAULT_IDX
        self._variation_on = True
        self._recommendation_hover_only = False
        self._f2_counts = [0, 1, 3, 5]
        self._f2_idx = 3   # 默认 5
        # 棋力档：False=最强(0.0) / True=复盘(0.04)
        self._wrn_review = (WIDE_ROOT_NOISE_DEFAULT == WIDE_ROOT_NOISE_REVIEW)
        self._sort_mode = 0   # 0=稳健(胜率优先) / 1=多目(安全垫内目数最大)
        self._aggressive = False         # False=默认(客观) / True=激进(PDA)
        self._pda_level = AGGRESSIVE_PDA_DEFAULT_LEVEL

        _sort_tip = (
            "推荐排序（KataGo 始终最强计算，只改候选手的呈现顺序，不动引擎）\n"
            "稳健＝胜率优先（现状） ／ 多目＝稳赢前提下目数最大"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(SIDEBAR_INNER_PAD, 2, SIDEBAR_INNER_PAD, 2)
        outer.setSpacing(3)

        # —— 行1 计算：搜索时长档 ——
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self._intensity_btns: list[QPushButton] = []
        for idx, label in enumerate(INTENSITY_INT_TO_STR):
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.clicked.connect(lambda _c, i=idx: self._on_intensity_click(i))
            self._intensity_btns.append(btn)
            row1.addWidget(btn)
        row1.addStretch(1)
        outer.addLayout(row1)

        # —— 行2 模式 ｜ 排序 ｜ 棋力 ｜ 显示 ——
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        # 模式：默认 / 激进
        self._mode_btns: dict[bool, QPushButton] = {}
        for _aggr, _label in ((False, "默认"), (True, "激进")):
            b = QPushButton(_label, self)
            b.setFixedHeight(22)
            b.setToolTip(
                "默认＝客观最强分析\n"
                "激进＝PDA 搏杀（偏向落后/让子方主动出击；胜率/目数会被扭曲）"
            )
            b.clicked.connect(lambda _c, a=_aggr: self._on_mode_click(a))
            self._mode_btns[_aggr] = b
            row2.addWidget(b)
        # 激进档 1/2/3（仅激进模式显示）
        self._pda_widgets: list[QWidget] = []
        self._pda_btns: dict[int, QPushButton] = {}
        for level in AGGRESSIVE_PDA_LEVELS:
            b = QPushButton(str(level), self)
            b.setFixedHeight(22)
            b.setFixedWidth(28)
            b.setToolTip(f"激进强度 PDA={level}.0（越高越凶）")
            b.clicked.connect(lambda _c, lv=level: self._on_pda_level_click(lv))
            self._pda_btns[level] = b
            row2.addWidget(b)
            self._pda_widgets.append(b)
        self._mode_sep = make_vsep(self)
        row2.addWidget(self._mode_sep)
        # 排序：稳健 / 多目
        self._sort_btns: list[QPushButton] = []
        for mode, label in enumerate(("稳健", "多目")):
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.setToolTip(_sort_tip)
            btn.clicked.connect(lambda _c, m=mode: self._on_sort_click(m))
            self._sort_btns.append(btn)
            row2.addWidget(btn)
        self._sep1 = make_vsep(self)
        row2.addWidget(self._sep1)
        # 棋力：最强 / 复盘
        self._strength_btns: dict[bool, QPushButton] = {}
        for review, label, tip in (
            (False, "最强", "wideRootNoise=0，主推手算得最深最准"),
            (True, "复盘", "wideRootNoise=0.04，铺开更多候选手"),
        ):
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.setToolTip("棋力档（仅影响分析）· " + tip)
            btn.clicked.connect(lambda _c, r=review: self._on_strength_click(r))
            self._strength_btns[review] = btn
            row2.addWidget(btn)
        self._sep2 = make_vsep(self)
        row2.addWidget(self._sep2)
        # 显示：推荐 + 变化图
        self._f2_btn = QPushButton(self._f2_label(), self)
        self._f2_btn.setFixedHeight(22)
        self._f2_btn.clicked.connect(self._on_f2)
        row2.addWidget(self._f2_btn)
        self._recommendation_display_btns: dict[bool, QPushButton] = {}
        for hover_only, label in ((False, "常显"), (True, "悬浮")):
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.setToolTip(
                "推荐点显示方式：常显＝始终显示；"
                "悬浮＝鼠标进入棋盘时显示，离开 1 秒后隐藏"
            )
            btn.clicked.connect(
                lambda _c, h=hover_only: self._on_recommendation_display_click(h)
            )
            self._recommendation_display_btns[hover_only] = btn
            row2.addWidget(btn)
        self._variation_btn = QPushButton(self._variation_label(), self)
        self._variation_btn.setFixedHeight(22)
        self._variation_btn.setFixedWidth(64)
        self._variation_btn.clicked.connect(self._on_variation_click)
        row2.addWidget(self._variation_btn)
        row2.addStretch(1)
        row2.addWidget(self._help_label(
            "模式：默认=客观最强 ｜ 激进=PDA 搏杀（1-3 档，扭曲评估、利于落后方）\n"
            "排序：稳健=胜率优先 ｜ 多目=稳赢前提下目数最大（只改呈现，不动引擎）\n"
            "棋力：最强=主推手最深最准 ｜ 复盘=铺更多候选 ｜ 推荐×N ｜ 变化图开关"
        ))
        outer.addLayout(row2)

        self._apply_aggr_visibility()
        self._refresh_styles()

    def click_f2(self) -> None:
        """F2 热键 / 编程入口。"""
        self._on_f2()

    def set_variation_on(self, on: bool) -> None:
        """外部强制同步开关（不触发信号）。"""
        if self._variation_on == on:
            return
        self._variation_on = on
        self._variation_btn.setText(self._variation_label())
        self._refresh_styles()

    def _help_label(self, tip: str) -> QLabel:
        """一排右侧的圆圈「?」提示（延迟 0.5s 悬浮显示该排解释）。"""
        return _HelpLabel(tip, self)

    def _f2_label(self) -> str:
        n = self._f2_counts[self._f2_idx]
        return f"推荐×{n}" if n > 0 else "推荐×关"

    def _variation_label(self) -> str:
        return "变化图开" if self._variation_on else "变化图关"


    def _on_intensity_click(self, idx: int) -> None:
        self._active_intensity = idx
        self._refresh_styles()
        self.intensity_changed.emit(idx)

    def _on_f2(self) -> None:
        self._f2_idx = (self._f2_idx + 1) % len(self._f2_counts)
        n = self._f2_counts[self._f2_idx]
        self._f2_btn.setText(self._f2_label())
        self._refresh_styles()
        self.f2_count_changed.emit(n)

    def _on_variation_click(self) -> None:
        self._variation_on = not self._variation_on
        self._variation_btn.setText(self._variation_label())
        self._refresh_styles()
        self.variation_toggled.emit(self._variation_on)

    def _on_recommendation_display_click(self, hover_only: bool) -> None:
        if self._recommendation_hover_only == hover_only:
            return
        self._recommendation_hover_only = hover_only
        self._refresh_styles()
        self.recommendation_hover_only_toggled.emit(hover_only)

    def _on_strength_click(self, review: bool) -> None:
        self._wrn_review = review
        self._refresh_styles()
        value = (WIDE_ROOT_NOISE_REVIEW if review
                 else WIDE_ROOT_NOISE_STRONGEST)
        self.wide_root_noise_changed.emit(value)

    def _on_sort_click(self, mode: int) -> None:
        self._sort_mode = mode
        self._refresh_styles()
        self.sort_mode_changed.emit(mode)

    # —— 模式 默认 / 激进 ——

    def _current_pda(self) -> float:
        return float(self._pda_level) if self._aggressive else 0.0

    def _emit_pda(self) -> None:
        self.pda_changed.emit(self._current_pda())

    def _on_mode_click(self, aggressive: bool) -> None:
        if self._aggressive == aggressive:
            return
        self._aggressive = aggressive
        self._apply_aggr_visibility()
        self._refresh_styles()
        self._emit_pda()

    def _on_pda_level_click(self, level: int) -> None:
        if self._pda_level == level and self._aggressive:
            return
        self._pda_level = level
        self._refresh_styles()
        if self._aggressive:
            self._emit_pda()

    def _apply_aggr_visibility(self) -> None:
        """激进档按钮仅在激进模式显示。"""
        for w in self._pda_widgets:
            w.setVisible(self._aggressive)

    def apply_theme(self) -> None:
        """主题切换：重设所有按钮样式（含激活态高亮）。"""
        self._refresh_styles()

    def _refresh_styles(self) -> None:
        for i, btn in enumerate(self._intensity_btns):
            btn.setStyleSheet(btn_style(i == self._active_intensity))
        for mode, btn in enumerate(self._sort_btns):
            btn.setStyleSheet(btn_style(mode == self._sort_mode))
        for review, btn in self._strength_btns.items():
            btn.setStyleSheet(btn_style(review == self._wrn_review))
        self._variation_btn.setStyleSheet(btn_style(self._variation_on))
        for hover_only, btn in self._recommendation_display_btns.items():
            btn.setStyleSheet(
                btn_style(hover_only == self._recommendation_hover_only),
            )
        active_f2 = self._f2_counts[self._f2_idx] > 0
        self._f2_btn.setStyleSheet(btn_style(active_f2))
        for aggr, btn in self._mode_btns.items():
            btn.setStyleSheet(btn_style(aggr == self._aggressive))
        for level, btn in self._pda_btns.items():
            btn.setStyleSheet(btn_style(level == self._pda_level))


# ===========================================================================
# NavRow（手动模式历史导航）
# ===========================================================================

class NavRow(QWidget):
    """手动摆子模式的历史导航 + 停一手，单行 28px。"""

    nav_requested = pyqtSignal(str)   # "first"/"back5"/"back1"/"fwd1"/"fwd5"/"last"
    pass_requested = pyqtSignal()

    _ACTIONS = [
        ("first", "|←"), ("back5", "←5"), ("back1", "←"),
        ("fwd1",  "→"),  ("fwd5",  "5→"), ("last",  "→|"),
    ]
    _BACK = {"first", "back5", "back1"}

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SIDEBAR_INNER_PAD, 0, SIDEBAR_INNER_PAD, 0)
        layout.setSpacing(4)

        self._btns: dict[str, QPushButton] = {}
        for key, label in self._ACTIONS:
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.clicked.connect(lambda _c, k=key: self.nav_requested.emit(k))
            layout.addWidget(btn)
            self._btns[key] = btn

        layout.addSpacing(4)
        layout.addWidget(make_vsep(self))
        layout.addSpacing(4)

        self._pass_btn = QPushButton("停一手", self)
        self._pass_btn.setFixedHeight(22)
        self._pass_btn.clicked.connect(self.pass_requested)
        layout.addWidget(self._pass_btn)
        self.apply_theme()
        self.update_state(0, 0)   # 初始：未在手动模式，全禁用

    def apply_theme(self) -> None:
        """主题切换：只重设按钮样式（不动导航可用状态）。"""
        style = action_btn_style()
        for btn in self._btns.values():
            btn.setStyleSheet(style)
        self._pass_btn.setStyleSheet(style)

    def update_state(self, idx: int, total: int) -> None:
        """total=0 → 未在手动模式，全部禁用。"""
        in_manual = total > 0
        at_start = idx <= 0
        at_end = idx >= total - 1

        for key, btn in self._btns.items():
            if not in_manual:
                btn.setEnabled(False)
            elif key in self._BACK:
                btn.setEnabled(not at_start)
            else:
                btn.setEnabled(not at_end)
        self._pass_btn.setEnabled(in_manual)


# ===========================================================================
# 区域 8 — ControlRow
# ===========================================================================

class ControlRow(QWidget):
    """模式 | 启动野狐/F5/系统 | 关闭，单行 28px。"""

    mode_changed = pyqtSignal(object)         # AppMode
    relayout_clicked = pyqtSignal()
    system_clicked = pyqtSignal()
    foxwq_start_requested = pyqtSignal()
    theme_toggle_requested = pyqtSignal()
    close_requested = pyqtSignal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(SIDEBAR_INNER_PAD, 2, SIDEBAR_INNER_PAD, 2)
        layout.setSpacing(4)

        self._mode = AppMode.LIVE
        self._mode_btns: dict[AppMode, QPushButton] = {}
        for m, label in (
            (AppMode.LIVE, "直播"), (AppMode.PLAY, "对弈"),
        ):
            btn = QPushButton(label, self)
            btn.setFixedHeight(22)
            btn.setFixedWidth(56)
            btn.clicked.connect(
                lambda _c, mode=m: self._on_mode_clicked(mode),
            )
            self._mode_btns[m] = btn
            layout.addWidget(btn)

        layout.addSpacing(4)
        layout.addWidget(make_vsep(self))
        layout.addSpacing(4)

        self._foxwq_btn = QPushButton("启动野狐", self)
        self._foxwq_btn.setFixedHeight(22)
        self._foxwq_btn.clicked.connect(self.foxwq_start_requested)
        layout.addWidget(self._foxwq_btn, stretch=1)

        self._relayout_btn = QPushButton("重布局 F5", self)
        self._relayout_btn.setFixedHeight(22)
        self._relayout_btn.clicked.connect(self.relayout_clicked)
        layout.addWidget(self._relayout_btn, stretch=1)

        self._system_btn = QPushButton("设置", self)
        self._system_btn.setFixedHeight(22)
        self._system_btn.clicked.connect(self.system_clicked)
        layout.addWidget(self._system_btn, stretch=1)

        self._theme_btn = QPushButton(self._theme_label(), self)
        self._theme_btn.setFixedHeight(22)
        self._theme_btn.setToolTip("切换深色 / 浅色主题")
        self._theme_btn.clicked.connect(self.theme_toggle_requested)
        layout.addWidget(self._theme_btn)

        layout.addSpacing(4)
        layout.addWidget(make_vsep(self))
        layout.addSpacing(4)

        self._close_btn = QPushButton("关闭", self)
        self._close_btn.setFixedHeight(22)
        self._close_btn.clicked.connect(self.close_requested)
        layout.addWidget(self._close_btn)

        self._refresh_styles()

    def set_mode(self, mode: AppMode) -> None:
        """外部强制同步（不触发 mode_changed）。"""
        if self._mode == mode:
            return
        self._mode = mode
        self._refresh_styles()

    def _on_mode_clicked(self, mode: AppMode) -> None:
        if mode == self._mode:
            return
        self._mode = mode
        self._refresh_styles()
        self.mode_changed.emit(mode)

    def apply_theme(self) -> None:
        """主题切换：重设所有按钮样式。"""
        self._refresh_styles()

    def _theme_label(self) -> str:
        return "深色" if current_theme() == "dark" else "浅色"

    def _refresh_styles(self) -> None:
        for m, btn in self._mode_btns.items():
            btn.setStyleSheet(btn_style(m == self._mode))
        self._foxwq_btn.setStyleSheet(action_btn_style())
        self._relayout_btn.setStyleSheet(action_btn_style())
        self._system_btn.setStyleSheet(action_btn_style())
        self._theme_btn.setText(self._theme_label())
        self._theme_btn.setStyleSheet(action_btn_style())
        self._close_btn.setStyleSheet(
            f"QPushButton {{ background: {LIGHT_ERROR_COLOR.name()};"
            f" color: white; border: none; border-radius: 3px;"
            f" font-size: {FONT_SMALL}pt; }}"
            f"QPushButton:hover {{ background: {LIGHT_ERROR_COLOR.name()}; }}"
            f"QPushButton:pressed {{ background: #8b1a1a; }}"
        )
