"""SGF 序列化 + 解析 + KM 折算。

纯函数，无 Qt。

公开 API：
  build_setup_sgf            setup-only SGF
  build_setup_with_move_sgf  setup pre-move + 一手真走子（KataGo 打劫识别用）
  build_game_sgf             完整对局 SGF（导出用）
  parse_sgf                  最小 SGF parser
  compute_effective_komi     日韩规则下补偿历史俘虏
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

import numpy as np

from foxgo.core.constants import BOARD_SIZE, TERRITORY_RULES
from foxgo.core.coords import katago_to_rowcol, rowcol_to_katago
from foxgo.core.rules import apply_move_with_captures


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

def _rowcol_to_sgf(row: int, col: int) -> str:
    """(row, col) → SGF 二字母坐标 'aa'..'ss'。"""
    return chr(ord("a") + col) + chr(ord("a") + row)


def _sgf_to_rowcol(sgf_pos: str) -> Optional[tuple[int, int]]:
    """SGF 二字母坐标 → (row, col)。空 / 越界 → None。"""
    if not sgf_pos or len(sgf_pos) != 2:
        return None
    col = ord(sgf_pos[0]) - ord("a")
    row = ord(sgf_pos[1]) - ord("a")
    if not (0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE):
        return None
    return (row, col)


def _board_to_setup(board: np.ndarray) -> tuple[str, str]:
    """盘面 → (AB[...], AW[...]) 两段 SGF property 字符串。"""
    ab_parts: list[str] = []
    aw_parts: list[str] = []
    for r in range(BOARD_SIZE):
        for c in range(BOARD_SIZE):
            v = int(board[r, c])
            if v == 1:
                ab_parts.append(f"[{_rowcol_to_sgf(r, c)}]")
            elif v == 2:
                aw_parts.append(f"[{_rowcol_to_sgf(r, c)}]")
    ab = "AB" + "".join(ab_parts) if ab_parts else ""
    aw = "AW" + "".join(aw_parts) if aw_parts else ""
    return ab, aw


# ---------------------------------------------------------------------------
# KM 折算
# ---------------------------------------------------------------------------

def compute_effective_komi(
    komi: float, rules: str, black_captures: int, white_captures: int,
) -> float:
    """日韩数目法下，让 KataGo 在 setup-only SGF 中也能算出含历史俘虏的真实局面。

    数目法：目数 = 围空 + 提子数 + 死子数 + 贴目。
    setup-only SGF 没有走子历史 → KataGo 假设提子数 = 0。
    用 effective_komi = komi - (B提子 - W提子) 补偿，等价于完整 history。

    数子法（中国/应氏/tromp-taylor）：目数 = 活子 + 围空 + 贴目，不依赖提子历史。
    """
    if rules in TERRITORY_RULES:
        return komi - (black_captures - white_captures)
    return komi


# ---------------------------------------------------------------------------
# 写 SGF
# ---------------------------------------------------------------------------

def build_setup_sgf(
    board: np.ndarray, next_color: str, komi: float, rules: str,
    black_captures: int = 0, white_captures: int = 0,
) -> str:
    """setup-only SGF（无走子节点），日韩规则下 KM 已折算。"""
    ab, aw = _board_to_setup(board)
    effective_komi = compute_effective_komi(
        komi, rules, black_captures, white_captures,
    )
    return (
        f"(;FF[4]GM[1]SZ[{BOARD_SIZE}]"
        f"KM[{effective_komi:g}]RU[{rules}]"
        f"PL[{next_color}]"
        f"{ab}{aw})"
    )


def build_setup_with_move_sgf(
    pre_move_board: np.ndarray,
    last_move: tuple[int, int],
    last_color: str,
    komi: float,
    rules: str,
    black_captures: int = 0,
    white_captures: int = 0,
) -> str:
    """setup pre-move 盘面 + 一手真走子节点（KataGo 据此识别打劫）。

    KM 折算扣除"这一手 captured"：KataGo replay 这一手会自己算它的提子，
    folding 用整局累计会算两遍。改用 (整局 - 这一手) 保证等价。
    """
    r, c = last_move
    trial = pre_move_board.copy()
    color_val = 1 if last_color == "B" else 2
    _ok, this_move_captured = apply_move_with_captures(trial, r, c, color_val)
    n_cap = len(this_move_captured)
    if last_color == "B":
        folding_b, folding_w = black_captures - n_cap, white_captures
    else:
        folding_b, folding_w = black_captures, white_captures - n_cap

    ab, aw = _board_to_setup(pre_move_board)
    effective_komi = compute_effective_komi(komi, rules, folding_b, folding_w)
    return (
        f"(;FF[4]GM[1]SZ[{BOARD_SIZE}]"
        f"KM[{effective_komi:g}]RU[{rules}]"
        f"{ab}{aw}"
        f";{last_color}[{_rowcol_to_sgf(r, c)}])"
    )


def build_game_sgf(
    move_history: Iterable[tuple[str, str]],
    handicap_n: int,
    handicap_stones: list[tuple[int, int]],
    komi: float,
    rules: str = "chinese",
    player_black: str = "Black",
    player_white: str = "White",
    result: Optional[str] = None,
) -> str:
    """完整对局 SGF（让子 setup + 走子序列），导出用。"""
    parts: list[str] = [
        f"(;FF[4]GM[1]SZ[{BOARD_SIZE}]",
        f"KM[{komi:g}]",
        f"RU[{rules}]",
        f"PB[{player_black}]",
        f"PW[{player_white}]",
    ]
    if result:
        parts.append(f"RE[{result}]")
    if handicap_n >= 2 and handicap_stones:
        parts.append(f"HA[{handicap_n}]")
        ab = "AB" + "".join(
            f"[{_rowcol_to_sgf(r, c)}]" for r, c in handicap_stones
        )
        parts.append(ab)
    for color, move_str in move_history:
        if move_str == "pass":
            parts.append(f";{color}[]")
            continue
        rc = katago_to_rowcol(move_str)
        if rc is None:
            continue
        r, c = rc
        parts.append(f";{color}[{_rowcol_to_sgf(r, c)}]")
    parts.append(")")
    return "".join(parts)


# ---------------------------------------------------------------------------
# 读 SGF
# ---------------------------------------------------------------------------

@dataclass
class ParsedSgf:
    """SGF 解析结果。"""
    handicap_n: int = 0
    handicap_stones: list[tuple[int, int]] = field(default_factory=list)
    setup_white: list[tuple[int, int]] = field(default_factory=list)
    komi: float = 7.5
    rules: str = "chinese"
    player_black: str = ""
    player_white: str = ""
    result: str = ""
    moves: list[tuple[str, str]] = field(default_factory=list)
    # moves: [(color, move_str)]，move_str = KataGo 字母坐标 / "pass"


_PROP_RE = re.compile(r"([A-Z]+)((?:\[[^\]]*\])+)")
_VALUES_RE = re.compile(r"\[([^\]]*)\]")


def parse_sgf(text: str) -> ParsedSgf:
    """最小 SGF parser：根节点属性 + 走子序列。

    支持 HA / KM / RU / PB / PW / RE / AB / AW / SZ / B / W。
    不支持变化分支（只顺序读）/ 注释 / 标记。
    """
    result = ParsedSgf()
    text = re.sub(r"\s+", " ", text)
    text = re.sub(r"C\[[^\]]*\]", "", text)   # 去注释（不处理 \] 转义，够用）

    nodes = text.split(";")
    if not nodes:
        return result

    # 根节点：第一个非空且非 "(" 起头
    root_idx = 0
    for i, n in enumerate(nodes):
        if n.strip().startswith("(") or i == 0:
            continue
        root_idx = i
        break
    if root_idx == 0 and len(nodes) > 1:
        root_idx = 1
    root = nodes[root_idx] if root_idx < len(nodes) else ""

    for prop, vals in _PROP_RE.findall(root):
        values = _VALUES_RE.findall(vals)
        if prop == "HA":
            try:
                result.handicap_n = int(values[0])
            except (ValueError, IndexError):
                pass
        elif prop == "KM":
            try:
                result.komi = float(values[0])
            except (ValueError, IndexError):
                pass
        elif prop == "RU" and values:
            result.rules = values[0].lower()
        elif prop == "PB" and values:
            result.player_black = values[0]
        elif prop == "PW" and values:
            result.player_white = values[0]
        elif prop == "RE" and values:
            result.result = values[0]
        elif prop == "AB":
            for v in values:
                rc = _sgf_to_rowcol(v)
                if rc is not None:
                    result.handicap_stones.append(rc)
        elif prop == "AW":
            for v in values:
                rc = _sgf_to_rowcol(v)
                if rc is not None:
                    result.setup_white.append(rc)

    # 走子节点
    for node in nodes[root_idx + 1:]:
        for prop, vals in _PROP_RE.findall(node):
            if prop in ("B", "W"):
                values = _VALUES_RE.findall(vals)
                if not values:
                    continue
                pos = values[0].strip()
                if pos == "" or pos == "tt":
                    result.moves.append((prop, "pass"))
                else:
                    rc = _sgf_to_rowcol(pos)
                    if rc is not None:
                        r, c = rc
                        result.moves.append((prop, rowcol_to_katago(r, c)))
                break   # 一个节点只取第一个走子
    return result
