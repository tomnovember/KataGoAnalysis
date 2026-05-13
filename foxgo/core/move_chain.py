"""MoveChain：维护"对局内 last_move 链"，用于打劫识别和识别 gap 容错。

为什么需要：
  KataGo 只接 setup-only SGF 时不知道上一手，会推荐打劫立即提回。
  把"上一手"作为真·走子节点写进 SGF，KataGo 应用打劫禁手后推荐就正确。

每次盘面变化 observe(board, last_move, next_color)：
  case A: 与上一节点恰好新增 1 子（位置 == last_move），无消失 → append
  case B: 新增 1 + 若干对方子消失（提子）→ append 含 captures
  case C: 完全相同 → no-op
  case D: diff ≥ IS_NEW_GAME_THRESHOLD → 新对局，reset
  case E: 其他不一致 → 进 WAITING，等下次重连
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import numpy as np

from foxgo.core.constants import IS_NEW_GAME_THRESHOLD

log = logging.getLogger(__name__)

# WAITING 状态持续未重连的超时（秒），到期放弃旧链
_WAIT_TIMEOUT_S = 10.0


@dataclass
class ChainNode:
    board: np.ndarray
    last_move: tuple[int, int] | None        # 导致到达本节点的那一手；初始节点 None
    last_color: str | None                   # 'B' / 'W'；初始节点 None
    next_color: str


class MoveChain:
    def __init__(self) -> None:
        self._nodes: list[ChainNode] = []
        self._tail_idx: int = -1
        self._waiting: bool = False
        self._waiting_since: float = 0.0

    # ---- 状态查询 ----------------------------------------------------------

    def is_waiting(self) -> bool:
        return self._waiting

    def is_empty(self) -> bool:
        return self._tail_idx < 0

    def get_ko_setup(self) -> tuple[np.ndarray, tuple[int, int], str] | None:
        """返回 (pre_move_board, last_move, last_color)。无可用上一手 → None。"""
        if self._waiting or self._tail_idx < 1:
            return None
        cur = self._nodes[self._tail_idx]
        if cur.last_move is None or cur.last_color is None:
            return None
        prev = self._nodes[self._tail_idx - 1]
        return prev.board, cur.last_move, cur.last_color

    # ---- 主入口 ------------------------------------------------------------

    def observe(
        self,
        board: np.ndarray,
        last_move: tuple[int, int] | None,
        next_color: str,
    ) -> None:
        # WAITING 长期静态会让旧链卡死 → 优先检查超时
        if (self._waiting
                and time.monotonic() - self._waiting_since > _WAIT_TIMEOUT_S):
            log.info("[chain] WAITING 超时，放弃旧链从当前盘重启")
            self._reset_to(board, last_move, next_color)
            return

        # 首次观察
        if self._tail_idx < 0:
            self._init_with(board, last_move, next_color)
            return

        cur = self._nodes[self._tail_idx]
        diff_count = int((cur.board != board).sum())

        # case C：完全相同
        if diff_count == 0:
            return

        # case D：新对局
        if diff_count >= IS_NEW_GAME_THRESHOLD:
            log.info("[chain] 新对局检测（diff=%d），reset", diff_count)
            self._reset_to(board, last_move, next_color)
            return

        # case A/B：单手前进（含提子）
        if _is_single_move(cur.board, board, last_move):
            played_color = cur.next_color
            self._append(board, last_move, played_color, next_color)
            self._exit_waiting()
            return

        # 不一致 → 尝试链上其他节点（用户回退 / 快进）
        match_idx = self._find_matching_node(board)
        if match_idx >= 0:
            log.info("[chain] 重连到节点 #%d", match_idx)
            self._tail_idx = match_idx
            self._exit_waiting()
            return

        # 进 WAITING
        self._enter_waiting()

    def clear(self) -> None:
        """完全清空（board_lost / F5 / 退出时调）。"""
        self._nodes = []
        self._tail_idx = -1
        self._waiting = False

    # ---- 内部 -------------------------------------------------------------

    def _init_with(
        self, board: np.ndarray,
        last_move: tuple[int, int] | None, next_color: str,
    ) -> None:
        self._nodes = [ChainNode(
            board=board.copy(),
            last_move=None, last_color=None,
            next_color=next_color,
        )]
        self._tail_idx = 0
        self._waiting = False

    def _reset_to(
        self, board: np.ndarray,
        last_move: tuple[int, int] | None, next_color: str,
    ) -> None:
        self._init_with(board, last_move, next_color)

    def _append(
        self, board: np.ndarray,
        last_move: tuple[int, int] | None, last_color: str | None,
        next_color: str,
    ) -> None:
        # 如果当前不在末尾（用户回退过），裁掉之后部分
        if self._tail_idx < len(self._nodes) - 1:
            self._nodes = self._nodes[:self._tail_idx + 1]
        self._nodes.append(ChainNode(
            board=board.copy(),
            last_move=last_move, last_color=last_color,
            next_color=next_color,
        ))
        self._tail_idx = len(self._nodes) - 1

    def _find_matching_node(self, board: np.ndarray) -> int:
        """链上找盘面相等的节点。从 tail 向 root 倒序找（更近的更可能）。"""
        for i in range(len(self._nodes) - 1, -1, -1):
            if np.array_equal(self._nodes[i].board, board):
                return i
        return -1

    def _enter_waiting(self) -> None:
        if not self._waiting:
            self._waiting = True
            self._waiting_since = time.monotonic()
            log.info("[chain] 进入 WAITING")

    def _exit_waiting(self) -> None:
        if self._waiting:
            self._waiting = False
            log.info("[chain] 退出 WAITING")


# ---------------------------------------------------------------------------
# 单步判定（纯函数）
# ---------------------------------------------------------------------------

def _is_single_move(
    board_a: np.ndarray,
    board_b: np.ndarray,
    last_move_hint: tuple[int, int] | None,
) -> bool:
    """判 board_b 是否由 board_a 走一手得来。

    条件：
      1) 恰好 1 格从空变为有子，位置 == last_move_hint（如有 hint）
      2) 其余被改动的格子全部由"对方颜色"变空（提子）；
         没有同色变对方色 / 同色变空等异常
    """
    placed_mask = (board_a == 0) & (board_b != 0)
    flipped_mask = (board_a != 0) & (board_b != 0) & (board_a != board_b)

    if int(flipped_mask.sum()) > 0:
        return False
    if int(placed_mask.sum()) != 1:
        return False

    placed_pos = tuple(np.argwhere(placed_mask)[0].tolist())
    if last_move_hint is not None and tuple(last_move_hint) != placed_pos:
        return False

    placed_color_int = int(board_b[placed_pos[0], placed_pos[1]])
    opposite_int = 2 if placed_color_int == 1 else 1

    removed_mask = (board_a != 0) & (board_b == 0)
    if int(removed_mask.sum()) > 0:
        removed_colors = board_a[removed_mask]
        if not np.all(removed_colors == opposite_int):
            return False
    return True
