"""对弈开局设置数据模型。

无 Qt 依赖。PlaySettings 是创建新对局的不可变参数集。

设计：黑白棋手各自独立配置（human / katago）。统一支持：
  双 human    = 纯打谱
  一 human + 一 katago = 标准对弈
  双 katago   = 自对弈
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from foxgo.core.constants import (
    AGGRESSIVE_PDA_DEFAULT_LEVEL, AGGRESSIVE_PDA_LEVELS, HANDICAP_KOMI_TABLE,
)
from foxgo.core.coords import handicap_to_initial_board


# 棋手类型常量
HUMAN = "human"
KATAGO = "katago"

# 棋手下拉
PLAYER_OPTIONS: list[tuple[str, str]] = [
    (HUMAN,  "人"),
    (KATAGO, "KataGo"),
]

# KataGo 出招模式（每方独立；仅该方为 KataGo 时有意义）
MODE_DEFAULT = "default"        # 客观最强：PDA=0
MODE_AGGRESSIVE = "aggressive"  # 激进搏杀：PDA 1/2/3 档
MODE_OPTIONS: list[tuple[str, str]] = [
    (MODE_DEFAULT,    "默认（客观最强）"),
    (MODE_AGGRESSIVE, "激进（搏杀）"),
]


def default_komi_for_handicap(rules: str, handicap_key: str) -> float:
    """规则 + 棋份 → 默认贴目。"""
    # 对弈窗 free = 分先（HANDICAP_KOMI_TABLE 用 "even" 键）
    lookup_key = "even" if handicap_key == "free" else handicap_key
    return HANDICAP_KOMI_TABLE.get((rules, lookup_key), 7.5)


@dataclass(frozen=True)
class PlaySettings:
    """单局对弈设置。"""
    handicap_key: str
    komi: float
    rules: str                # "chinese" / "japanese" / "ing"
    black_player: str
    white_player: str
    next_color: str           # "B" / "W"，开局第一手颜色（让子局=W，其他=B）
    handicap_n: int           # 0 = 无让子，>= 2 = 真让子
    initial_board: np.ndarray
    handicap_stones: list[tuple[int, int]]
    think_time_s: float
    move_delay_s: float = 3.0
    adaptive_time: bool = True

    # 每方出招模式 + 激进档位（仅该方为 KataGo 且 aggressive 模式时用）
    # 运行时态由 PlayController 维护（可经 update_modes 改），这里只是开局快照。
    black_mode: str = MODE_DEFAULT
    white_mode: str = MODE_DEFAULT
    black_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL
    white_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL

    # ------------------------------------------------------------------
    # 工厂
    # ------------------------------------------------------------------

    @classmethod
    def from_ui(
        cls,
        handicap_key: str,
        komi: float,
        rules: str,
        black_player: str,
        white_player: str,
        think_time_s: float,
        move_delay_s: float = 3.0,
        black_mode: str = MODE_DEFAULT,
        white_mode: str = MODE_DEFAULT,
        black_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL,
        white_pda_level: int = AGGRESSIVE_PDA_DEFAULT_LEVEL,
    ) -> "PlaySettings":
        """从 UI 选项构造。

        让子局：黑先摆 N 子然后白先行，与谁是 human 谁是 katago 无关。
        """
        if rules not in ("chinese", "japanese", "ing"):
            raise ValueError(f"非法 rules: {rules!r}")
        for label, m in (("black_mode", black_mode), ("white_mode", white_mode)):
            if m not in (MODE_DEFAULT, MODE_AGGRESSIVE):
                raise ValueError(f"非法 {label}: {m!r}")
        for label, lv in (
            ("black_pda_level", black_pda_level),
            ("white_pda_level", white_pda_level),
        ):
            if lv not in AGGRESSIVE_PDA_LEVELS:
                raise ValueError(f"非法 {label}: {lv!r}")
        if handicap_key in ("free", "rangxian"):
            handicap_n = 0
            initial_board = np.zeros((19, 19), dtype=np.int8)
            handicap_stones: list[tuple[int, int]] = []
            next_color = "B"
        else:
            try:
                handicap_n = int(handicap_key[1:])
            except (ValueError, IndexError):
                raise ValueError(f"非法 handicap_key: {handicap_key!r}") from None
            initial_board, _ = handicap_to_initial_board(handicap_key)
            handicap_stones = [
                (r, c) for r in range(19) for c in range(19)
                if initial_board[r, c] == 1
            ]
            next_color = "W"   # 让子局白先

        for label, p in (
            ("black_player", black_player), ("white_player", white_player),
        ):
            if p not in (HUMAN, KATAGO):
                raise ValueError(
                    f"非法 {label}: {p!r}（只能是 human/katago）",
                )

        return cls(
            handicap_key=handicap_key,
            komi=komi,
            rules=rules,
            black_player=black_player,
            white_player=white_player,
            next_color=next_color,
            handicap_n=handicap_n,
            initial_board=initial_board,
            handicap_stones=handicap_stones,
            think_time_s=think_time_s,
            move_delay_s=move_delay_s,
            black_mode=black_mode,
            white_mode=white_mode,
            black_pda_level=black_pda_level,
            white_pda_level=white_pda_level,
        )
