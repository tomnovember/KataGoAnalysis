"""对弈棋盘 widget：继承 BoardView 加 hover 鬼影。"""
from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QBrush, QColor, QPainter, QPen

from foxgo.ui.board_view import BoardView


class PlayBoard(BoardView):
    """对弈大棋盘：BoardView + 输入开关 + hover 鬼影。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._enabled_for_input: bool = False
        self.setMinimumSize(400, 400)

    def set_input_enabled(self, enabled: bool) -> None:
        if self._enabled_for_input == enabled:
            return
        self._enabled_for_input = enabled
        self.update()   # 重绘清/显 hover 鬼影

    # 在 BoardView 之上叠加 hover 鬼影
    def _draw_overlay(self, p: QPainter) -> None:
        if (not self._enabled_for_input or self._hover_cell is None):
            return
        r, c = self._hover_cell
        if self._board[r, c] != 0:
            return
        cx, cy = self._cell_center(r, c)
        _, _, cell = self._layout()
        stone_r = cell * 0.46

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(0, 0, 0, 80)))
        p.drawEllipse(
            int(cx - stone_r * 0.7), int(cy - stone_r * 0.7),
            int(stone_r * 1.4), int(stone_r * 1.4),
        )

    # 红色最近一手标记（覆盖基类的灰色小点，让对弈中更显眼）
    def _draw_last_move_marker(self, p: QPainter) -> None:
        if self._last_move is None:
            return
        r, c = self._last_move
        if not (0 <= r < 19 and 0 <= c < 19):
            return
        cx, cy = self._cell_center(r, c)
        _, _, cell = self._layout()
        mark_r = cell * 0.18
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(QColor(255, 80, 80)))
        p.drawEllipse(
            int(cx - mark_r), int(cy - mark_r),
            int(mark_r * 2), int(mark_r * 2),
        )

    # ------------------------------------------------------------------
    # 鼠标
    # ------------------------------------------------------------------

    def mousePressEvent(self, event) -> None:
        if not self._enabled_for_input:
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        rc = self._hit_test(
            int(event.position().x()), int(event.position().y()),
        )
        if rc is not None:
            self.stone_placed.emit(rc[0], rc[1])
