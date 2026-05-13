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

from foxgo.core.coords import handicap_to_initial_board


# 棋手类型常量
HUMAN = "human"
KATAGO = "katago"

# 棋手下拉
PLAYER_OPTIONS: list[tuple[str, str]] = [
    (HUMAN,  "人"),
    (KATAGO, "KataGo"),
]


def default_komi_for_handicap(handicap_key: str) -> float:
    """棋份对应的标准贴目（中国规则还棋头公式）。"""
    if handicap_key == "free":
        return 7.5
    if handicap_key == "rangxian":
        return 0.0
    if handicap_key.startswith("h"):
        try:
            return float(handicap_key[1:])
        except ValueError:
            return 0.0
    return 7.5


@dataclass(frozen=True)
class PlaySettings:
    """单局对弈设置。"""
    handicap_key: str
    komi: float
    black_player: str
    white_player: str
    next_color: str           # "B" / "W"，开局第一手颜色（让子局=W，其他=B）
    handicap_n: int           # 0 = 无让子，>= 2 = 真让子
    initial_board: np.ndarray
    handicap_stones: list[tuple[int, int]]
    think_time_s: float
    move_delay_s: float = 3.0
    adaptive_time: bool = True

    # ------------------------------------------------------------------
    # 棋手查询
    # ------------------------------------------------------------------

    def player_of(self, color: str) -> str:
        return self.black_player if color == "B" else self.white_player

    def is_human(self, color: str) -> bool:
        return self.player_of(color) == HUMAN

    def is_katago(self, color: str) -> bool:
        return self.player_of(color) == KATAGO

    def is_self_play(self) -> bool:
        return self.black_player == KATAGO and self.white_player == KATAGO

    def is_pure_record(self) -> bool:
        return self.black_player == HUMAN and self.white_player == HUMAN

    def is_handicap(self) -> bool:
        return self.handicap_n >= 2

    # ------------------------------------------------------------------
    # 工厂
    # ------------------------------------------------------------------

    @classmethod
    def from_ui(
        cls,
        handicap_key: str,
        komi: float,
        black_player: str,
        white_player: str,
        think_time_s: float,
        move_delay_s: float = 3.0,
    ) -> "PlaySettings":
        """从 UI 选项构造。

        让子局：黑先摆 N 子然后白先行，与谁是 human 谁是 katago 无关。
        """
        if handicap_key in ("free", "rangxian"):
            handicap_n = 0
            initial_board = np.zeros((19, 19), dtype=np.int8)
            handicap_stones: list[tuple[int, int]] = []
            next_color = "W" if handicap_key == "rangxian" else "B"
        else:
            try:
                handicap_n = int(handicap_key[1:])
            except (ValueError, IndexError):
                raise ValueError(f"非法 handicap_key: {handicap_key!r}")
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
            black_player=black_player,
            white_player=white_player,
            next_color=next_color,
            handicap_n=handicap_n,
            initial_board=initial_board,
            handicap_stones=handicap_stones,
            think_time_s=think_time_s,
            move_delay_s=move_delay_s,
        )
