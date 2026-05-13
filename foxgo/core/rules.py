"""围棋落子规则：连通块、气、提子、合法性。

纯函数。盘面表示：(BOARD_SIZE, BOARD_SIZE) int8 ndarray，0=空 / 1=黑 / 2=白。
"""
from __future__ import annotations

import numpy as np

from foxgo.core.constants import BOARD_SIZE

_NEIGHBORS = ((-1, 0), (1, 0), (0, -1), (0, 1))


def _group(board: np.ndarray, row: int, col: int) -> set[tuple[int, int]]:
    """返回 (row, col) 所在同色连通块的全部坐标。空位返回空集。"""
    color = int(board[row, col])
    if color == 0:
        return set()
    visited: set[tuple[int, int]] = set()
    stack = [(row, col)]
    while stack:
        r, c = stack.pop()
        if (r, c) in visited:
            continue
        if not (0 <= r < BOARD_SIZE and 0 <= c < BOARD_SIZE):
            continue
        if int(board[r, c]) != color:
            continue
        visited.add((r, c))
        for dr, dc in _NEIGHBORS:
            stack.append((r + dr, c + dc))
    return visited


def _has_liberty(board: np.ndarray, group: set[tuple[int, int]]) -> bool:
    """判断棋块是否还有气。"""
    for r, c in group:
        for dr, dc in _NEIGHBORS:
            nr, nc = r + dr, c + dc
            if (0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE
                    and int(board[nr, nc]) == 0):
                return True
    return False


def apply_move_with_captures(
    board: np.ndarray, row: int, col: int, color_val: int,
) -> tuple[bool, list[tuple[int, int]]]:
    """落子 + 提对方无气棋块。在原地修改 board。

    Returns:
        (legal, captured)
        legal=False 表示自杀；board 已撤销到调用前。
    """
    if board[row, col] != 0:
        return False, []
    if color_val not in (1, 2):
        raise ValueError(f"color_val 必须是 1 或 2，got {color_val}")

    board[row, col] = color_val
    opponent = 2 if color_val == 1 else 1
    captured: list[tuple[int, int]] = []

    for dr, dc in _NEIGHBORS:
        nr, nc = row + dr, col + dc
        if (0 <= nr < BOARD_SIZE and 0 <= nc < BOARD_SIZE
                and int(board[nr, nc]) == opponent):
            grp = _group(board, nr, nc)
            if not _has_liberty(board, grp):
                for gr, gc in grp:
                    board[gr, gc] = 0
                    captured.append((gr, gc))

    if not _has_liberty(board, _group(board, row, col)):
        # 自杀：撤销
        board[row, col] = 0
        for gr, gc in captured:
            board[gr, gc] = opponent
        return False, []

    return True, captured


def is_legal_move(
    board: np.ndarray, row: int, col: int, color_val: int,
) -> bool:
    """试算合法性，不修改 board。不含 ko 检测（ko 需要历史）。"""
    if board[row, col] != 0:
        return False
    trial = board.copy()
    legal, _ = apply_move_with_captures(trial, row, col, color_val)
    return legal
