"""坐标转换：KataGo 字母 ↔ (row, col) ↔ 屏幕像素 + 让子位。

KataGo 字母列跳过 I（避免 1/l 混淆），合法字母 A-H J-T 共 19 个。
坐标系：row=0 最上一行（KataGo 行号 19），col=0 是 A 列。
  "A1"  → (18, 0)
  "T19" → (0, 18)
  "Q16" → (3, 15)
"""
from __future__ import annotations

from typing import Optional

import numpy as np

from foxgo.core.constants import BOARD_SIZE, HANDICAP_STONES, KATAGO_COLS

_COL_TO_IDX: dict[str, int] = {c: i for i, c in enumerate(KATAGO_COLS)}


def katago_to_rowcol(move: str) -> Optional[tuple[int, int]]:
    """KataGo 坐标字符串 → (row, col)。

    pass / resign → None。含字母 I 或格式非法 → None。
    """
    if not move:
        return None
    normalized = move.upper().strip()
    if normalized in ("PASS", "RESIGN"):
        return None
    if len(normalized) < 2:
        return None

    col_char = normalized[0]
    row_str = normalized[1:]
    if col_char not in _COL_TO_IDX:
        return None
    try:
        row_num = int(row_str)
    except ValueError:
        return None
    if not (1 <= row_num <= BOARD_SIZE):
        return None
    return (BOARD_SIZE - row_num, _COL_TO_IDX[col_char])


def rowcol_to_katago(row: int, col: int) -> str:
    """(row, col) → KataGo 坐标。越界 raise ValueError。"""
    if not (0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE):
        raise ValueError(f"坐标越界：row={row}, col={col}")
    return f"{KATAGO_COLS[col]}{BOARD_SIZE - row}"


def rowcol_to_pixel(
    row: int, col: int,
    board_origin_x: float, board_origin_y: float, cell_size: float,
) -> tuple[float, float]:
    """(row, col) → 屏幕像素（交叉点中心）。"""
    return (board_origin_x + col * cell_size, board_origin_y + row * cell_size)


def pixel_to_rowcol(
    px: float, py: float,
    board_origin_x: float, board_origin_y: float, cell_size: float,
) -> Optional[tuple[int, int]]:
    """屏幕像素 → 最近交叉点。越界 / cell_size <= 0 返回 None。"""
    if cell_size <= 0:
        return None
    col = round((px - board_origin_x) / cell_size)
    row = round((py - board_origin_y) / cell_size)
    if 0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE:
        return (row, col)
    return None


def handicap_to_initial_board(handicap: str) -> tuple[np.ndarray, str]:
    """棋份键 → (初始盘, 先下方)。

    - "even" / "free"：空盘黑先
    - "rangxian"：空盘白先
    - "h2".."h9"：标准让子位摆黑子，白先
    - 未知键：当 even 处理（空盘黑先）
    """
    board = np.zeros((BOARD_SIZE, BOARD_SIZE), dtype=np.int8)
    if handicap == "rangxian":
        return board, "W"
    stones = HANDICAP_STONES.get(handicap)
    if stones is None:
        return board, "B"
    for row, col in stones:
        board[row, col] = 1
    return board, "W"


def board_to_initial_stones(board: np.ndarray) -> list[tuple[str, str]]:
    """numpy 盘面 → KataGo GTP play 命令的 (color, move_str) 列表。

    用于把任意盘面 setup 给 KataGo（按行优先顺序）。
    """
    stones: list[tuple[str, str]] = []
    for row in range(BOARD_SIZE):
        for col in range(BOARD_SIZE):
            v = int(board[row, col])
            if v == 1:
                stones.append(("B", rowcol_to_katago(row, col)))
            elif v == 2:
                stones.append(("W", rowcol_to_katago(row, col)))
    return stones
