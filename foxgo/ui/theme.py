"""UI 颜色 + 字号常量。"""
from __future__ import annotations

from PyQt6.QtGui import QColor

# ---------------------------------------------------------------------------
# 通用配色
# ---------------------------------------------------------------------------

BG_COLOR = QColor(28, 28, 32)
FG_COLOR = QColor(220, 220, 220)
ACCENT_COLOR = QColor(100, 200, 255)

LIGHT_ERROR_COLOR = QColor(220, 60, 60)

# 按钮四态
BTN_NORMAL_BG = QColor(50, 50, 60)
BTN_HOVER_BG = QColor(75, 75, 92)
BTN_PRESSED_BG = QColor(32, 32, 40)
BTN_ACTIVE_BG = QColor(100, 200, 255)
BTN_ACTIVE_FG = QColor(20, 20, 30)
BTN_SEP_COLOR = QColor(72, 72, 88)

C_MUTED = QColor(136, 136, 136)

# ---------------------------------------------------------------------------
# 字号（pt）
# ---------------------------------------------------------------------------

FONT_SMALL = 10
FONT_NORMAL = 12

# ---------------------------------------------------------------------------
# 棋盘
# ---------------------------------------------------------------------------

COLOR_BOARD_BG = QColor(220, 179, 92)
COLOR_GRID = QColor(93, 64, 55)
COLOR_STAR = QColor(93, 64, 55)
COLOR_BLACK_STONE = QColor(26, 26, 26)
COLOR_WHITE_STONE = QColor(245, 245, 245)
COLOR_WHITE_EDGE = QColor(158, 158, 158)
COLOR_COORD_TEXT = QColor(80, 50, 20)

# ---------------------------------------------------------------------------
# 推荐圈（rank1 绿，rank2-3 蓝，rank4-5 灰）
# ---------------------------------------------------------------------------

RANK_COLORS: list[QColor] = [
    QColor(0, 200, 83),     # rank1
    QColor(33, 150, 243),   # rank2
    QColor(33, 150, 243),   # rank3
    QColor(158, 158, 158),  # rank4
    QColor(158, 158, 158),  # rank5
]

# ---------------------------------------------------------------------------
# 变化图
# ---------------------------------------------------------------------------

VAR_BLACK_BG = QColor(26, 26, 26)
VAR_WHITE_BG = QColor(245, 245, 245)
VAR_TEXT = QColor(255, 255, 255)
VAR_TEXT_ON_WHITE = QColor(26, 26, 26)
