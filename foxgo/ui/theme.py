"""UI 颜色 + 字号常量。

支持深 / 浅主题运行时切换：颜色是 QColor 对象（import 的引用稳定不变），
切换时原地 setRgb 改值 + 发 changed 信号；自绘组件订阅信号重绘、QSS 组件
重新生成样式表即可，无需改各处 import。

棋盘 / 推荐圈 / 变化图配色是木色 + 鲜艳标识色，深浅主题下保持不变。
"""
from __future__ import annotations

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QWidget

# ---------------------------------------------------------------------------
# 两套配色（RGB）
# ---------------------------------------------------------------------------

_DARK = {
    "bg": (28, 28, 32), "fg": (220, 220, 220), "accent": (100, 200, 255),
    "error": (220, 60, 60), "muted": (136, 136, 136),
    "btn_normal": (50, 50, 60), "btn_hover": (75, 75, 92),
    "btn_pressed": (32, 32, 40), "btn_active": (100, 200, 255),
    "btn_active_fg": (20, 20, 30), "btn_sep": (72, 72, 88),
}
_LIGHT = {
    "bg": (246, 247, 249), "fg": (28, 30, 34), "accent": (0, 114, 206),
    "error": (200, 45, 45), "muted": (118, 120, 126),
    "btn_normal": (221, 224, 231), "btn_hover": (206, 210, 219),
    "btn_pressed": (190, 194, 204), "btn_active": (0, 114, 206),
    "btn_active_fg": (255, 255, 255), "btn_sep": (196, 200, 208),
}

# ---------------------------------------------------------------------------
# 通用配色（QColor 对象：引用稳定，值随主题切换变化）
# ---------------------------------------------------------------------------

BG_COLOR = QColor()
FG_COLOR = QColor()
ACCENT_COLOR = QColor()
LIGHT_ERROR_COLOR = QColor()
C_MUTED = QColor()

# 按钮四态
BTN_NORMAL_BG = QColor()
BTN_HOVER_BG = QColor()
BTN_PRESSED_BG = QColor()
BTN_ACTIVE_BG = QColor()
BTN_ACTIVE_FG = QColor()
BTN_SEP_COLOR = QColor()

_COLOR_MAP = {
    "bg": BG_COLOR, "fg": FG_COLOR, "accent": ACCENT_COLOR,
    "error": LIGHT_ERROR_COLOR, "muted": C_MUTED,
    "btn_normal": BTN_NORMAL_BG, "btn_hover": BTN_HOVER_BG,
    "btn_pressed": BTN_PRESSED_BG, "btn_active": BTN_ACTIVE_BG,
    "btn_active_fg": BTN_ACTIVE_FG, "btn_sep": BTN_SEP_COLOR,
}

_current_theme = "dark"


class _ThemeNotifier(QObject):
    """主题变更信号源。订阅 changed 的组件在收到后重绘 / 重设样式表。"""
    changed = pyqtSignal()


_notifier = _ThemeNotifier()


def theme_notifier() -> _ThemeNotifier:
    return _notifier


def current_theme() -> str:
    return _current_theme


def apply_theme(name: str) -> None:
    """切换主题：原地改所有 QColor 的值 + 发 changed 信号。"""
    global _current_theme
    _current_theme = "light" if name == "light" else "dark"
    palette = _LIGHT if _current_theme == "light" else _DARK
    for key, color in _COLOR_MAP.items():
        color.setRgb(*palette[key])
    _notifier.changed.emit()


# 模块加载时填入默认深色；main.py 启动时会按用户设置重新 apply_theme
apply_theme("dark")


def refresh_theme_tree(root: QWidget) -> None:
    """主题切换后刷新一棵 widget 树（递归）。

    实现了 apply_theme() 的组件重设样式表（QSS 字符串需按新色重新生成）；
    所有组件 update() 触发重绘（自绘组件读的 QColor 已原地变值）。
    新增组件只要实现 apply_theme() 就会被自动刷新，无需改这里。
    """
    for w in root.findChildren(QWidget):
        fn = getattr(w, "apply_theme", None)
        if callable(fn):
            fn()
        w.update()
    root.update()


def theme_hex(name: str) -> dict[str, str]:
    """某主题各色的 hex 字符串。供独立窗口（如对弈窗）自建 QSS——
    走自己这套色、不碰全局 QColor 单例，从而与 sidebar 主题互不影响。
    """
    palette = _LIGHT if name == "light" else _DARK
    return {k: QColor(*v).name() for k, v in palette.items()}

# ---------------------------------------------------------------------------
# 字号（pt）
# ---------------------------------------------------------------------------

FONT_SMALL = 10
FONT_NORMAL = 12

# ---------------------------------------------------------------------------
# 棋盘（木色，深浅主题不变）
# ---------------------------------------------------------------------------

COLOR_BOARD_BG = QColor(220, 179, 92)
COLOR_GRID = QColor(93, 64, 55)
COLOR_STAR = QColor(93, 64, 55)
COLOR_BLACK_STONE = QColor(26, 26, 26)
COLOR_WHITE_STONE = QColor(245, 245, 245)
COLOR_WHITE_EDGE = QColor(158, 158, 158)
COLOR_COORD_TEXT = QColor(80, 50, 20)

# ---------------------------------------------------------------------------
# 推荐圈（rank1 绿，rank2-3 蓝，rank4-5 灰）—— 鲜艳标识色，主题无关
# ---------------------------------------------------------------------------

RANK_COLORS: list[QColor] = [
    QColor(0, 200, 83),     # rank1
    QColor(33, 150, 243),   # rank2
    QColor(33, 150, 243),   # rank3
    QColor(158, 158, 158),  # rank4
    QColor(158, 158, 158),  # rank5
]

# ---------------------------------------------------------------------------
# 变化图（黑白棋子底色，主题无关）
# ---------------------------------------------------------------------------

VAR_BLACK_BG = QColor(26, 26, 26)
VAR_WHITE_BG = QColor(245, 245, 245)
VAR_TEXT = QColor(255, 255, 255)
VAR_TEXT_ON_WHITE = QColor(26, 26, 26)
