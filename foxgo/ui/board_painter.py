"""sidebar 小棋盘：继承 BoardView，加推荐圈 / 变化图 / overlay heatmap。

支持：
  set_recommendations(moves)   top 5 推荐手列表
  set_variation(pv)            变化图（PV 序列）
  set_overlay_data(...)        领地 / 不确定性 / 策略热图（三选一）
  set_display_mode(mode)       切换 overlay 显示种类
  set_next_color(color)        告知变化图第一手颜色
  set_num_visible(n)           推荐圈显示数量（0/1/3/5）
"""
from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import QRect, Qt, QTimer
from PyQt6.QtGui import QBrush, QColor, QFont, QPainter, QPen

from foxgo.core.coords import katago_to_rowcol
from foxgo.core.types import MoveInfo
from foxgo.ui.board_view import BoardView
from foxgo.ui.theme import (
    RANK_COLORS, VAR_BLACK_BG, VAR_TEXT, VAR_TEXT_ON_WHITE, VAR_WHITE_BG,
)


class BoardPainter(BoardView):
    """sidebar 小棋盘：固定正方形 + 推荐圈 + 变化图 + overlay。"""

    def __init__(self, size: int = 250, parent=None) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)

        self._recommendations: list[MoveInfo] = []
        self._num_visible: int = 5
        self._recommendations_hover_only: bool = False
        self._recommendations_visible: bool = True
        self._recommendations_hide_timer = QTimer(self)
        self._recommendations_hide_timer.setSingleShot(True)
        self._recommendations_hide_timer.setInterval(1000)
        self._recommendations_hide_timer.timeout.connect(
            self._hide_hover_recommendations,
        )

        self._variation_pv: list[str] = []
        self._next_color: str = "B"
        self._variation_enabled: bool = True

        self._ownership: Optional[list[float]] = None
        self._ownership_stdev: Optional[list[float]] = None
        self._policy: Optional[list[float]] = None
        self._policy_max: float = 1.0
        self._display_mode: str = "none"   # none / territory / stdev / policy

    # ------------------------------------------------------------------
    # 几何（固定正方形，无 letterbox）
    # ------------------------------------------------------------------

    def _layout(self) -> tuple[float, float, float]:
        s = self.width()
        margin = s * 0.06
        cell = (s - 2 * margin) / 18.0
        return margin, margin, cell

    # ------------------------------------------------------------------
    # 公开 setter
    # ------------------------------------------------------------------

    def set_recommendations(self, moves: list[MoveInfo]) -> None:
        self._recommendations = moves[:5]
        self.update()

    def set_num_visible(self, n: int) -> None:
        self._num_visible = n
        self.update()

    def set_recommendations_hover_only(self, enabled: bool) -> None:
        """切换推荐圈常显 / 棋盘悬浮显示；只影响绘制，不影响分析。"""
        self._recommendations_hover_only = enabled
        self._recommendations_hide_timer.stop()
        self._recommendations_visible = not enabled or self.underMouse()
        self.update()

    def set_overlay_data(
        self,
        ownership: Optional[list[float]],
        ownership_stdev: Optional[list[float]],
        policy: Optional[list[float]],
    ) -> None:
        self._ownership = ownership
        self._ownership_stdev = ownership_stdev
        self._policy = policy
        if policy:
            self._policy_max = max(policy) or 1.0
        else:
            self._policy_max = 1.0
        self.update()

    def set_display_mode(self, mode: str) -> None:
        self._display_mode = mode
        self.update()

    def set_variation(self, pv: list[str]) -> None:
        if not self._variation_enabled:
            return
        self._variation_pv = pv[:10]
        self.update()

    def clear_variation(self) -> None:
        self._variation_pv = []
        self.update()

    def set_variation_enabled(self, enabled: bool) -> None:
        if self._variation_enabled == enabled:
            return
        self._variation_enabled = enabled
        if not enabled and self._variation_pv:
            self._variation_pv = []
            self.update()

    def set_next_color(self, color: str) -> None:
        self._next_color = color

    # ------------------------------------------------------------------
    # paint 顺序：先 board，再 overlay heatmap，再 stones，最后 marker + 推荐/变化
    # ------------------------------------------------------------------

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        self._draw_board(painter)

        # heatmap 在棋子之下
        if self._display_mode == "territory" and self._ownership is not None:
            self._draw_ownership(painter)
        elif (self._display_mode == "stdev"
                and self._ownership_stdev is not None):
            self._draw_ownership_stdev(painter)
        elif self._display_mode == "policy" and self._policy is not None:
            self._draw_policy(painter)

        self._draw_stones(painter)
        self._draw_last_move_marker(painter)

        # 推荐 / 变化图（变化图覆盖推荐）
        if self._variation_pv:
            self._draw_variation(painter)
        elif (self._num_visible > 0
              and self._recommendations_visible):
            self._draw_recommendations(painter)

    # ------------------------------------------------------------------
    # 鼠标点击
    # ------------------------------------------------------------------

    def enterEvent(self, event) -> None:
        self._recommendations_hide_timer.stop()
        if self._recommendations_hover_only:
            self._recommendations_visible = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        if self._recommendations_hover_only:
            self._recommendations_hide_timer.start()
        super().leaveEvent(event)

    def _hide_hover_recommendations(self) -> None:
        if self._recommendations_hover_only and not self.underMouse():
            self._recommendations_visible = False
            self.update()

    def mousePressEvent(self, event) -> None:
        rc = self._hit_test(
            int(event.position().x()), int(event.position().y()),
        )
        if rc is not None:
            self.stone_placed.emit(rc[0], rc[1])

    # ------------------------------------------------------------------
    # heatmap
    # ------------------------------------------------------------------

    def _draw_ownership(self, p: QPainter) -> None:
        """领地：黑方归属黑圆，白方归属白圆，透明度 ∝ |ownership|。"""
        assert self._ownership is not None
        _, _, cell = self._layout()
        r = cell * 0.38
        p.setPen(Qt.PenStyle.NoPen)
        for row in range(19):
            for col in range(19):
                idx = row * 19 + col
                if idx >= len(self._ownership):
                    continue
                v = float(self._ownership[idx])
                if abs(v) < 0.1:
                    continue
                cx, cy = self._cell_center(row, col)
                alpha = int(abs(v) * 160)
                color = (QColor(0, 0, 0, alpha) if v > 0
                         else QColor(255, 255, 255, alpha))
                p.setBrush(QBrush(color))
                p.drawEllipse(
                    int(cx - r), int(cy - r), int(r * 2), int(r * 2),
                )

    def _draw_ownership_stdev(self, p: QPainter) -> None:
        """争夺激烈度：stdev 越大越橙。"""
        assert self._ownership_stdev is not None
        _, _, cell = self._layout()
        r = cell * 0.38
        p.setPen(Qt.PenStyle.NoPen)
        for row in range(19):
            for col in range(19):
                idx = row * 19 + col
                if idx >= len(self._ownership_stdev):
                    continue
                v = float(self._ownership_stdev[idx])
                if v < 0.05:
                    continue
                cx, cy = self._cell_center(row, col)
                alpha = int(min(v / 0.5, 1.0) * 200)
                p.setBrush(QBrush(QColor(255, 152, 0, alpha)))
                p.drawEllipse(
                    int(cx - r), int(cy - r), int(r * 2), int(r * 2),
                )

    def _draw_policy(self, p: QPainter) -> None:
        """策略概率：越大越蓝。"""
        assert self._policy is not None
        _, _, cell = self._layout()
        r = cell * 0.38
        p.setPen(Qt.PenStyle.NoPen)
        max_v = self._policy_max
        for row in range(19):
            for col in range(19):
                idx = row * 19 + col
                if idx >= len(self._policy):
                    continue
                v = float(self._policy[idx])
                if v <= 0.002:
                    continue
                cx, cy = self._cell_center(row, col)
                alpha = int(min(v / max_v, 1.0) * 210)
                p.setBrush(QBrush(QColor(33, 150, 243, alpha)))
                p.drawEllipse(
                    int(cx - r), int(cy - r), int(r * 2), int(r * 2),
                )

    # ------------------------------------------------------------------
    # 推荐 / 变化
    # ------------------------------------------------------------------

    def _draw_recommendations(self, p: QPainter) -> None:
        if not self._recommendations:
            return
        _, _, cell = self._layout()
        circle_r = cell * 0.42
        font = QFont("Arial", max(5, int(cell * 0.22)), int(QFont.Weight.Bold))
        p.setFont(font)

        for i, mv in enumerate(self._recommendations[:self._num_visible]):
            rc = katago_to_rowcol(mv.move)
            if rc is None:
                continue
            row, col = rc
            cx, cy = self._cell_center(row, col)
            base = RANK_COLORS[i] if i < len(RANK_COLORS) else RANK_COLORS[-1]

            fill = QColor(base)
            fill.setAlpha(200)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(fill))
            p.drawEllipse(
                int(cx - circle_r), int(cy - circle_r),
                int(circle_r * 2), int(circle_r * 2),
            )

            p.setPen(QPen(QColor(255, 255, 255)))
            rect = QRect(
                int(cx - circle_r), int(cy - circle_r),
                int(circle_r * 2), int(circle_r * 2),
            )
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter,
                       f"{mv.winrate:.0%}")

    def _draw_variation(self, p: QPainter) -> None:
        if not self._variation_pv:
            return
        _, _, cell = self._layout()
        circle_r = cell * 0.40
        font = QFont("Arial", max(6, int(cell * 0.32)), int(QFont.Weight.Bold))
        p.setFont(font)

        first_idx = 0 if self._next_color == "B" else 1

        for step, move_str in enumerate(self._variation_pv):
            rc = katago_to_rowcol(move_str)
            if rc is None:
                continue
            row, col = rc
            cx, cy = self._cell_center(row, col)

            color_idx = (first_idx + step) % 2   # 0=黑 1=白
            is_black = color_idx == 0
            bg = VAR_BLACK_BG if is_black else VAR_WHITE_BG
            text = VAR_TEXT if is_black else VAR_TEXT_ON_WHITE

            p.setPen(
                QPen(QColor(100, 100, 100), max(1.0, circle_r * 0.08))
                if not is_black else Qt.PenStyle.NoPen
            )
            p.setBrush(QBrush(bg))
            p.drawEllipse(
                int(cx - circle_r), int(cy - circle_r),
                int(circle_r * 2), int(circle_r * 2),
            )

            p.setPen(QPen(text))
            rect = QRect(
                int(cx - circle_r), int(cy - circle_r),
                int(circle_r * 2), int(circle_r * 2),
            )
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, str(step + 1))
