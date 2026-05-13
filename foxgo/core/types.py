"""跨模块共享的数据结构。

所有 dataclass / Enum 只在本文件定义，禁止散落他处。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

import numpy as np


# ---------------------------------------------------------------------------
# 分析数据
# ---------------------------------------------------------------------------

@dataclass
class MoveInfo:
    """KataGo 一手推荐的完整评估。"""
    move: str            # KataGo 字母坐标，如 "D4" / "Q16" / "pass"
    winrate: float       # 0.0-1.0，SIDETOMOVE 视角
    lcb: float           # Lower Confidence Bound
    prior: float         # 神经网络先验
    score_lead: float    # 目差，SIDETOMOVE，正数 = 当前下棋方领先
    visits: int          # MCTS 访问次数
    pv: list[str] = field(default_factory=list)


@dataclass
class AnalysisUpdate:
    """kata-analyze 一波流式输出（约 100-200ms 间隔）的解析结果。"""
    # 元数据（sidebar 校验用）
    board_snapshot: np.ndarray   # analyze() 时的盘面副本，(19,19) int8
    next_color: str              # 'B' / 'W'
    visits: int
    elapsed_ms: int

    # 顶层
    root_winrate: float
    root_score_lead: float
    root_lcb: float
    root_score_stdev: float

    # 推荐表
    moves: list[MoveInfo]

    # 覆盖层数据（始终返回，按 board_painter._display_mode 决定显示哪一种）
    ownership: list[float] | None = None
    ownership_stdev: list[float] | None = None
    policy: list[float] | None = None


# ---------------------------------------------------------------------------
# 生命周期 Enum
# ---------------------------------------------------------------------------

class Phase(Enum):
    """AppController 5 阶段生命周期。"""
    STARTING = "starting"
    RUNNING = "running"
    RECOVERING = "recovering"
    DEGRADED = "degraded"
    SHUTTING_DOWN = "shutting_down"


class KatagoState(Enum):
    """KataGo 子进程状态。与 Phase 独立。"""
    STARTING = "starting"
    READY = "ready"
    FAILED = "failed"
    KILLED = "killed"
    DIED = "died"


class AppMode(Enum):
    """工具运行模式。"""
    LIVE = "live"     # 直播读屏
    PLAY = "play"     # 对弈 / 打谱（独立窗口）


# ---------------------------------------------------------------------------
# 配置 / 几何
# ---------------------------------------------------------------------------

@dataclass
class BoardParams:
    """棋盘定位参数。

    origin = 棋盘左上角第一个交叉点（A19 = row 0, col 0）的像素坐标。
    cell_size = 每格大小（像素，可能为浮点）。
    """
    origin_x: int
    origin_y: int
    cell_size: float


@dataclass
class GameSettings:
    """当前对局规则、棋份、贴目。"""
    rules: str       # "chinese" / "japanese" / "korean" / "ing"
    handicap: str    # "even" / "rangxian" / "h2".."h9"
    komi: float      # 实际生效贴目（可负）
