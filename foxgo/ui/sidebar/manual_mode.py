"""手动摆子状态机：独立于 Sidebar 主类，可单测。

负责：
  - 维护历史栈（_ManualMove）
  - 用户落子（合法性 + 提子）
  - 停一手
  - 导航（first/back5/back1/fwd1/fwd5/last）
  - 累计提子计算

不负责：UI 绘制（结果通过返回值给调用方）。
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

from foxgo.core.rules import apply_move_with_captures

log = logging.getLogger(__name__)


@dataclass
class _ManualMove:
    """历史栈中的一条记录。

    base 节点（栈第 0 个）= 进入 manual mode 时的盘面，played_color=None。
    后续每条 = 用户摆的一手或一次 pass。
    """
    board: np.ndarray
    next_color: str
    last_move: Optional[tuple[int, int]]
    played_color: Optional[str]              # base 节点为 None
    captured: list[tuple[int, int]] = field(default_factory=list)


@dataclass
class ManualSnapshot:
    """ManualMode.place / pass / nav 的返回值。"""
    board: np.ndarray
    next_color: str
    last_move: Optional[tuple[int, int]]
    history_idx: int
    history_total: int
    b_captures: int
    w_captures: int


class ManualMode:
    """手动摆子状态机。

    生命周期：
      未激活：is_active() = False，所有方法 no-op。
      激活：enter() → 操作 → exit()。
    """

    def __init__(self) -> None:
        self._active: bool = False
        self._history: list[_ManualMove] = []
        self._idx: int = 0
        # 进入时的提子起点（base captures）
        self._base_b_caps: int = 0
        self._base_w_caps: int = 0

    # ------------------------------------------------------------------
    # 状态查询
    # ------------------------------------------------------------------

    def is_active(self) -> bool:
        return self._active

    def current_idx(self) -> int:
        return self._idx

    def total(self) -> int:
        return len(self._history)

    def current_snapshot(self) -> Optional[ManualSnapshot]:
        if not self._active or not self._history:
            return None
        return self._snapshot_at(self._idx)

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------

    def enter(
        self,
        board: np.ndarray,
        next_color: str,
        last_move: Optional[tuple[int, int]],
        base_b_captures: int,
        base_w_captures: int,
    ) -> ManualSnapshot:
        """进入手动模式，以当前盘面为 base。"""
        self._active = True
        self._history = [_ManualMove(
            board=board.copy(),
            next_color=next_color,
            last_move=last_move,
            played_color=None,
        )]
        self._idx = 0
        self._base_b_caps = base_b_captures
        self._base_w_caps = base_w_captures
        log.debug(
            "[manual] enter，提子起点 黑%d 白%d",
            base_b_captures, base_w_captures,
        )
        return self._snapshot_at(0)

    def exit(self) -> None:
        """退出，清状态。"""
        self._active = False
        self._history = []
        self._idx = 0

    # ------------------------------------------------------------------
    # 操作
    # ------------------------------------------------------------------

    def place(self, row: int, col: int) -> Optional[ManualSnapshot]:
        """用户落子。非法（自杀 / 占用）→ None。

        nav 中落子自动截断"未来"历史。
        """
        if not self._active:
            return None
        cur = self._history[self._idx]
        if cur.board[row, col] != 0:
            return None

        played_color = cur.next_color
        color_val = 1 if played_color == "B" else 2
        new_board = cur.board.copy()
        legal, captured = apply_move_with_captures(
            new_board, row, col, color_val,
        )
        if not legal:
            return None

        next_color = "W" if played_color == "B" else "B"
        last_move = (row, col)

        # 截断未来 + append
        self._history = self._history[:self._idx + 1]
        self._history.append(_ManualMove(
            board=new_board,
            next_color=next_color,
            last_move=last_move,
            played_color=played_color,
            captured=list(captured),
        ))
        self._idx += 1
        return self._snapshot_at(self._idx)

    def pass_move(self) -> Optional[ManualSnapshot]:
        """停一手。盘面不变，next_color 翻转。"""
        if not self._active:
            return None
        cur = self._history[self._idx]
        played_color = cur.next_color
        next_color = "W" if played_color == "B" else "B"

        self._history = self._history[:self._idx + 1]
        self._history.append(_ManualMove(
            board=cur.board.copy(),
            next_color=next_color,
            last_move=None,
            played_color=played_color,
        ))
        self._idx += 1
        return self._snapshot_at(self._idx)

    def nav(self, action: str) -> Optional[ManualSnapshot]:
        """导航：first / back5 / back1 / fwd1 / fwd5 / last。"""
        if not self._active or not self._history:
            return None
        new_idx = self._idx
        total = len(self._history)
        if action == "first":
            new_idx = 0
        elif action == "back5":
            new_idx -= 5
        elif action == "back1":
            new_idx -= 1
        elif action == "fwd1":
            new_idx += 1
        elif action == "fwd5":
            new_idx += 5
        elif action == "last":
            new_idx = total - 1
        else:
            return None
        new_idx = max(0, min(new_idx, total - 1))
        if new_idx == self._idx:
            return None
        self._idx = new_idx
        return self._snapshot_at(self._idx)

    # ------------------------------------------------------------------
    # 内部
    # ------------------------------------------------------------------

    def _snapshot_at(self, idx: int) -> ManualSnapshot:
        """生成 idx 处的快照（包含累计提子）。"""
        rec = self._history[idx]
        b_caps = self._base_b_caps
        w_caps = self._base_w_caps
        for i in range(1, idx + 1):
            r = self._history[i]
            if r.played_color == "B":
                b_caps += len(r.captured)
            elif r.played_color == "W":
                w_caps += len(r.captured)
        return ManualSnapshot(
            board=rec.board,
            next_color=rec.next_color,
            last_move=rec.last_move,
            history_idx=idx,
            history_total=len(self._history),
            b_captures=b_caps,
            w_captures=w_caps,
        )
