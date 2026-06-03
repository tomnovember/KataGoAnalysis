"""sidebar widgets 共享 QSS / 样式 helper。"""
from __future__ import annotations

from PyQt6.QtWidgets import QFrame, QWidget

from foxgo.ui.theme import (
    BTN_ACTIVE_BG, BTN_ACTIVE_FG, BTN_HOVER_BG, BTN_NORMAL_BG,
    BTN_PRESSED_BG, BTN_SEP_COLOR, FG_COLOR, FONT_SMALL,
)


class _VSep(QFrame):
    """竖向分隔线，自带 apply_theme：切主题时由 refresh_theme_tree 自动刷新颜色。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFrameShape(QFrame.Shape.VLine)
        self.setFixedWidth(1)
        self.apply_theme()

    def apply_theme(self) -> None:
        self.setStyleSheet(f"background: {BTN_SEP_COLOR.name()}; border: none;")


def make_vsep(parent: QWidget) -> QFrame:
    """按钮组之间的竖向分隔线（随主题切换自动重设颜色）。"""
    return _VSep(parent)


def btn_style(active: bool) -> str:
    """按钮 QSS。

    active=True 激活态（高亮色，hover/press 不变避免视觉抖动）。
    active=False 普通态（hover 变亮 press 变暗，有点击手感）。
    """
    if active:
        return (
            f"QPushButton {{"
            f" background: {BTN_ACTIVE_BG.name()};"
            f" color: {BTN_ACTIVE_FG.name()};"
            f" border: none; border-radius: 3px; font-size: {FONT_SMALL}pt; }}"
            f"QPushButton:hover {{ background: {BTN_ACTIVE_BG.name()}; }}"
            f"QPushButton:pressed {{ background: {BTN_ACTIVE_BG.name()}; }}"
        )
    return (
        f"QPushButton {{"
        f" background: {BTN_NORMAL_BG.name()};"
        f" color: {FG_COLOR.name()};"
        f" border: none; border-radius: 3px; font-size: {FONT_SMALL}pt; }}"
        f"QPushButton:hover {{ background: {BTN_HOVER_BG.name()}; }}"
        f"QPushButton:pressed {{ background: {BTN_PRESSED_BG.name()}; }}"
    )


def action_btn_style() -> str:
    """动作按钮（F5 等，无激活态）。"""
    return btn_style(False)


def combo_style() -> str:
    """下拉框：与按钮同色系，CSS 三角箭头（Windows 暗主题下默认箭头不可见）。"""
    bg = BTN_NORMAL_BG.name()
    hover = BTN_HOVER_BG.name()
    border = BTN_SEP_COLOR.name()
    fg = FG_COLOR.name()
    return (
        f"QComboBox {{ background: {bg}; color: {fg};"
        f" border: 1px solid {border}; border-radius: 3px;"
        f" padding: 1px 4px; font-size: {FONT_SMALL}pt; }}"
        f"QComboBox:hover {{ background: {hover}; }}"
        f"QComboBox::drop-down {{ background: {bg};"
        f" border: none; width: 14px; subcontrol-position: top right; }}"
        f"QComboBox::down-arrow {{ width: 0; height: 0;"
        f" border-left: 4px solid transparent;"
        f" border-right: 4px solid transparent;"
        f" border-top: 5px solid {fg}; }}"
        f"QComboBox QAbstractItemView {{ background: {bg}; color: {fg};"
        f" selection-background-color: {hover}; border: 1px solid {border}; }}"
    )


def spinbox_style() -> str:
    """数字框：与按钮同色系，CSS 三角上下箭头。"""
    bg = BTN_NORMAL_BG.name()
    hover = BTN_HOVER_BG.name()
    border = BTN_SEP_COLOR.name()
    fg = FG_COLOR.name()
    return (
        f"QDoubleSpinBox {{ background: {bg}; color: {fg};"
        f" border: 1px solid {border}; border-radius: 3px;"
        f" padding: 1px 4px; font-size: {FONT_SMALL}pt; }}"
        f"QDoubleSpinBox::up-button {{ background: {bg}; border: none;"
        f" width: 14px; subcontrol-position: top right; }}"
        f"QDoubleSpinBox::down-button {{ background: {bg}; border: none;"
        f" width: 14px; subcontrol-position: bottom right; }}"
        f"QDoubleSpinBox::up-button:hover, QDoubleSpinBox::down-button:hover "
        f"{{ background: {hover}; }}"
        f"QDoubleSpinBox::up-arrow {{ width: 0; height: 0;"
        f" border-left: 4px solid transparent;"
        f" border-right: 4px solid transparent;"
        f" border-bottom: 5px solid {fg}; }}"
        f"QDoubleSpinBox::down-arrow {{ width: 0; height: 0;"
        f" border-left: 4px solid transparent;"
        f" border-right: 4px solid transparent;"
        f" border-top: 5px solid {fg}; }}"
    )


def fmt_visits(n: int) -> str:
    """格式化 visits 数（1234567 → 1.2M）。"""
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.0f}K"
    return str(n)
