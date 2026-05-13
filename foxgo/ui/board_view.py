"""棋盘绘制基类：grid / stones / coords / hit-test。

供 sidebar 小棋盘（BoardPainter）和对弈大棋盘（PlayBoard）继承。
基类只画基础结构；子类按需叠加推荐圈 / 变化图 / overlay / 鬼影等。
"""
from __future__ import annotations

from typing import Optional

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen
from PyQt6.QtWidgets import QWidget

from foxgo.core.constants import KATAGO_COLS, STAR_POINTS
from foxgo.ui.theme import (
    COLOR_BLACK_STONE, COLOR_BOARD_BG, COLOR_COORD_TEXT, COLOR_GRID,
    COLOR_STAR, COLOR_WHITE_EDGE, COLOR_WHITE_STONE,
)


class BoardView(QWidget):
    """棋盘共用基类：grid + stones + last_move + hit-test。

    子类钩子：
      _layout()       返回 (offset_x, offset_y, cell_size)
      _draw_overlay(painter)  在棋子上叠加自定义内容
    """

    stone_placed = pyqtSignal(int, int)
    hover_changed = pyqtSignal(object)

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._board: np.ndarray = np.zeros((19, 19), dtype=np.int8)
        self._last_move: Optional[tuple[int, int]] = None
        self._hover_cell: Optional[tuple[int, int]] = None

        self.setMouseTracking(True)
        # 完全自绘，禁止 Qt 擦背景
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent, True)

    # ------------------------------------------------------------------
    # 公开 setter
    # ------------------------------------------------------------------

    def set_board(self, board: np.ndarray) -> None:
        self._board = np.array(board, dtype=np.int8)
        self.update()

    def set_last_move(self, last_move: Optional[tuple[int, int]]) -> None:
        self._last_move = last_move
        self.update()

    # ------------------------------------------------------------------
    # 几何（子类 override _layout）
    # ------------------------------------------------------------------

    def _layout(self) -> tuple[float, float, float]:
        """返回 (offset_x, offset_y, cell_size)。

        默认实现：widget 是正方形，6% margin。
        """
        s = min(self.width(), self.height())
        offset_x = (self.width() - s) / 2.0
        offset_y = (self.height() - s) / 2.0
        margin = s * 0.06
        cell = (s - 2 * margin) / 18.0
        return offset_x + margin, offset_y + margin, cell

    def _cell_center(self, row: int, col: int) -> tuple[float, float]:
        ox, oy, cell = self._layout()
        return ox + col * cell, oy + row * cell

    def _hit_test(self, px: int, py: int) -> Optional[tuple[int, int]]:
        ox, oy, cell = self._layout()
        if cell <= 0:
            return None
        col = round((px - ox) / cell)
        row = round((py - oy) / cell)
        if 0 <= row < 19 and 0 <= col < 19:
            return (row, col)
        return None

    # ------------------------------------------------------------------
    # 子类钩子
    # ------------------------------------------------------------------

    def _draw_overlay(self, painter: QPainter) -> None:
        """子类叠加自定义绘制（推荐圈 / 变化图 / 鬼影 / heatmap）。默认空。"""

    # ------------------------------------------------------------------
    # paintEvent
    # ------------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 窗口外灰背景（仅对弈大棋盘可见，sidebar 小棋盘 widget 就是正方形）
        painter.fillRect(self.rect(), QColor(50, 50, 50))

        self._draw_board(painter)
        self._draw_stones(painter)
        self._draw_last_move_marker(painter)
        self._draw_overlay(painter)

    def _draw_board(self, p: QPainter) -> None:
        ox, oy, cell = self._layout()
        s = min(self.width(), self.height())
        bg_x = (self.width() - s) / 2.0
        bg_y = (self.height() - s) / 2.0
        p.fillRect(int(bg_x), int(bg_y), s, s, COLOR_BOARD_BG)

        # 网格
        pen = QPen(COLOR_GRID, max(1.0, cell * 0.04))
        p.setPen(pen)
        for i in range(19):
            x = ox + i * cell
            y = oy + i * cell
            p.drawLine(int(ox), int(y), int(ox + 18 * cell), int(y))
            p.drawLine(int(x), int(oy), int(x), int(oy + 18 * cell))

        # 星位
        star_r = max(2.0, cell * 0.12)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(COLOR_STAR))
        for row, col in STAR_POINTS:
            cx, cy = self._cell_center(row, col)
            p.drawEllipse(
                int(cx - star_r), int(cy - star_r),
                int(star_r * 2), int(star_r * 2),
            )

        # 坐标（A-T 顶/底 + 1-19 左/右）
        font_size = max(7, int(cell * 0.32))
        font = QFont("Consolas", font_size)
        p.setFont(font)
        p.setPen(QPen(COLOR_COORD_TEXT))
        for col in range(19):
            cx = ox + col * cell
            label = KATAGO_COLS[col]
            p.drawText(
                int(cx - cell / 2), int(oy - cell * 0.95),
                int(cell), int(cell * 0.8),
                Qt.AlignmentFlag.AlignCenter, label,
            )
            p.drawText(
                int(cx - cell / 2), int(oy + 18 * cell + cell * 0.15),
                int(cell), int(cell * 0.8),
                Qt.AlignmentFlag.AlignCenter, label,
            )
        for row in range(19):
            cy = oy + row * cell
            num = str(19 - row)
            p.drawText(
                int(ox - cell * 0.95), int(cy - cell / 2),
                int(cell * 0.8), int(cell),
                Qt.AlignmentFlag.AlignCenter, num,
            )
            p.drawText(
                int(ox + 18 * cell + cell * 0.15), int(cy - cell / 2),
                int(cell * 0.8), int(cell),
                Qt.AlignmentFlag.AlignCenter, num,
            )

    def _draw_stones(self, p: QPainter) -> None:
        _, _, cell = self._layout()
        stone_r = cell * 0.46
        for row in range(19):
            for col in range(19):
                v = int(self._board[row, col])
                if v == 0:
                    continue
                cx, cy = self._cell_center(row, col)
                if v == 1:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(QBrush(COLOR_BLACK_STONE))
                else:
                    p.setPen(QPen(COLOR_WHITE_EDGE, max(1.0, cell * 0.06)))
                    p.setBrush(QBrush(COLOR_WHITE_STONE))
                p.drawEllipse(
                    int(cx - stone_r), int(cy - stone_r),
                    int(stone_r * 2), int(stone_r * 2),
                )

    def _draw_last_move_marker(self, p: QPainter) -> None:
        """最近一手小标记。黑子上画白色，白子上画黑色。"""
        if self._last_move is None:
            return
        row, col = self._last_move
        if not (0 <= row < 19 and 0 <= col < 19):
            return
        cx, cy = self._cell_center(row, col)
        _, _, cell = self._layout()
        r = cell * 0.18

        stone = int(self._board[row, col])
        if stone == 1:
            color = QColor(255, 255, 255, 220)
        elif stone == 2:
            color = QColor(0, 0, 0, 220)
        else:
            color = QColor(0, 200, 83, 200)

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(color))
        p.drawEllipse(
            int(cx - r), int(cy - r),
            int(r * 2), int(r * 2),
        )

    # ------------------------------------------------------------------
    # 鼠标
    # ------------------------------------------------------------------

    def mouseMoveEvent(self, event) -> None:
        rc = self._hit_test(int(event.position().x()), int(event.position().y()))
        if rc != self._hover_cell:
            self._hover_cell = rc
            self.hover_changed.emit(rc)
            self.update()

    def leaveEvent(self, _event) -> None:
        if self._hover_cell is not None:
            self._hover_cell = None
            self.hover_changed.emit(None)
            self.update()
