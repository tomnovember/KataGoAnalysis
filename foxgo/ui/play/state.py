"""对局状态机：单局棋的所有可变状态。无 Qt 依赖。

负责：
  - 盘面 + move history
  - 合法性校验（自杀 + SIMPLE ko）
  - 悔棋（重建历史）
  - 下一手颜色推导

不负责：GTP 通讯 / UI（PlayController 协调）。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foxgo.core.coords import rowcol_to_katago
from foxgo.core.rules import apply_move_with_captures
from foxgo.ui.play.settings import PlaySettings


# 合法性结果
LEGAL = "legal"
ILLEGAL_OCCUPIED = "occupied"
ILLEGAL_SUICIDE = "suicide"
ILLEGAL_KO = "ko"


@dataclass
class _MoveRecord:
    color: str
    move_str: str       # KataGo 字母 / "pass"
    pos: Optional[tuple[int, int]]   # None for pass
    captured: list[tuple[int, int]] = field(default_factory=list)


class GameState:
    """对局状态。从 PlaySettings 创建，由 PlayController 操作。"""

    def __init__(self, settings: PlaySettings) -> None:
        self._settings = settings
        self._board: np.ndarray = settings.initial_board.copy()
        self._history: list[_MoveRecord] = []
        self._next_color: str = settings.next_color
        # SIMPLE ko 检测元信息（来自最后一手）
        self._last_move_pos: Optional[tuple[int, int]] = None
        self._last_captured: list[tuple[int, int]] = []
        self._game_over: bool = False
        self._game_over_reason: Optional[str] = None

    # ------------------------------------------------------------------
    # 只读
    # ------------------------------------------------------------------

    @property
    def settings(self) -> PlaySettings:
        return self._settings

    @property
    def board(self) -> np.ndarray:
        return self._board.copy()

    @property
    def next_color(self) -> str:
        return self._next_color

    @property
    def move_count(self) -> int:
        return len(self._history)

    @property
    def last_move_pos(self) -> Optional[tuple[int, int]]:
        return self._last_move_pos

    @property
    def is_game_over(self) -> bool:
        return self._game_over

    @property
    def game_over_reason(self) -> Optional[str]:
        return self._game_over_reason

    @property
    def total_captures(self) -> tuple[int, int]:
        """(黑方累计提子, 白方累计提子)，从 history 实时求和。"""
        b = sum(len(r.captured) for r in self._history if r.color == "B")
        w = sum(len(r.captured) for r in self._history if r.color == "W")
        return b, w

    def history_for_sgf(self) -> list[tuple[str, str]]:
        return [(rec.color, rec.move_str) for rec in self._history]

    # ------------------------------------------------------------------
    # 合法性
    # ------------------------------------------------------------------

    def check_legality(
        self, row: int, col: int, color_val: int,
    ) -> tuple[str, list[tuple[int, int]]]:
        """试算合法性。captured 仅 LEGAL 时有意义。"""
        if self._board[row, col] != 0:
            return ILLEGAL_OCCUPIED, []
        trial = self._board.copy()
        legal, captured = apply_move_with_captures(trial, row, col, color_val)
        if not legal:
            return ILLEGAL_SUICIDE, []
        if self._violates_simple_ko((row, col), captured):
            return ILLEGAL_KO, []
        return LEGAL, captured

    def _violates_simple_ko(
        self, click_pos: tuple[int, int],
        trial_captured: list[tuple[int, int]],
    ) -> bool:
        """SIMPLE ko 判定（5 条全满足）：

        1. 上一手是真实落子
        2. 上一手刚好提走 1 子
        3. 本手刚好提走 1 子
        4. 本手位置 == 上一手被提子的位置
        5. 本手提走的子位置 == 上一手落子的位置
        """
        if self._last_move_pos is None:
            return False
        if len(self._last_captured) != 1:
            return False
        if len(trial_captured) != 1:
            return False
        if click_pos != self._last_captured[0]:
            return False
        if trial_captured[0] != self._last_move_pos:
            return False
        return True

    # ------------------------------------------------------------------
    # 状态变更
    # ------------------------------------------------------------------

    def apply_move(
        self, color: str, row: int, col: int,
    ) -> tuple[bool, list[tuple[int, int]]]:
        """应用一手（应先 check_legality 校验）。"""
        color_val = 1 if color == "B" else 2
        ok, captured = apply_move_with_captures(
            self._board, row, col, color_val,
        )
        if not ok:
            return False, []
        self._history.append(_MoveRecord(
            color=color,
            move_str=rowcol_to_katago(row, col),
            pos=(row, col),
            captured=list(captured),
        ))
        self._last_move_pos = (row, col)
        self._last_captured = list(captured)
        self._next_color = "W" if color == "B" else "B"
        return True, captured

    def apply_pass(self, color: str) -> None:
        """记 pass（盘面不变，next_color 翻转）。"""
        self._history.append(_MoveRecord(
            color=color, move_str="pass", pos=None, captured=[],
        ))
        self._last_move_pos = None
        self._last_captured = []
        self._next_color = "W" if color == "B" else "B"

    def undo(self, n: int = 2) -> int:
        """悔 n 手，返回实际撤的数。"""
        actual = min(n, len(self._history))
        if actual == 0:
            return 0
        self._history = self._history[:-actual]
        self._rebuild_board()
        return actual

    def revert_last_move(self) -> bool:
        """撤最后一手（GTP play 失败兜底回滚）。"""
        return self.undo(1) == 1

    def end_game(self, reason: str) -> None:
        self._game_over = True
        self._game_over_reason = reason

    def is_double_pass(self) -> bool:
        if len(self._history) < 2:
            return False
        return (self._history[-1].move_str == "pass"
                and self._history[-2].move_str == "pass")

    def board_at(
        self, idx: int,
    ) -> tuple[np.ndarray, Optional[tuple[int, int]], str]:
        """重建 history[:idx] 应用后的盘面（导航用，不动 self）。"""
        idx = max(0, min(idx, len(self._history)))
        board = self._settings.initial_board.copy()
        last_pos: Optional[tuple[int, int]] = None
        for rec in self._history[:idx]:
            if rec.move_str == "pass":
                last_pos = None
                continue
            if rec.pos is None:
                continue
            r, c = rec.pos
            color_val = 1 if rec.color == "B" else 2
            apply_move_with_captures(board, r, c, color_val)
            last_pos = (r, c)
        next_color = (
            self._settings.next_color if idx == 0
            else ("W" if self._history[idx - 1].color == "B" else "B")
        )
        return board, last_pos, next_color

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _rebuild_board(self) -> None:
        """从初始盘 + history 重建当前盘 + ko 元信息。"""
        self._board = self._settings.initial_board.copy()
        last_rc: Optional[tuple[int, int]] = None
        last_captured: list[tuple[int, int]] = []
        for rec in self._history:
            if rec.move_str == "pass":
                last_rc = None
                last_captured = []
                continue
            if rec.pos is None:
                continue
            r, c = rec.pos
            color_val = 1 if rec.color == "B" else 2
            _ok, captured = apply_move_with_captures(
                self._board, r, c, color_val,
            )
            last_rc = (r, c)
            last_captured = captured
        self._last_move_pos = last_rc
        self._last_captured = last_captured
        self._next_color = (
            self._settings.next_color if not self._history
            else ("W" if self._history[-1].color == "B" else "B")
        )
