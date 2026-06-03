"""硬常量集中点。

所有跨模块共享的具体数字。本文件零依赖、零 IO，导入即得。
任何模块都可以 import。用户可配置的部分（KataGo 路径 / 线程数等）放在
config.user_settings，启动时按需读取，不污染本文件。
"""

# ---------------------------------------------------------------------------
# 棋盘 / KataGo 坐标
# ---------------------------------------------------------------------------

BOARD_SIZE = 19
TOP_N_MOVES = 5

# KataGo 字母列（跳过 I）
KATAGO_COLS = "ABCDEFGHJKLMNOPQRST"

# 19 路 fixed handicap 标准让子点 (row, col)
HANDICAP_STONES: dict[str, list[tuple[int, int]]] = {
    "h2": [(3, 15), (15, 3)],
    "h3": [(3, 15), (15, 3), (15, 15)],
    "h4": [(3, 15), (15, 3), (15, 15), (3, 3)],
    "h5": [(3, 15), (15, 3), (15, 15), (3, 3), (9, 9)],
    "h6": [(3, 15), (15, 3), (15, 15), (3, 3), (9, 3), (9, 15)],
    "h7": [(3, 15), (15, 3), (15, 15), (3, 3), (9, 3), (9, 15), (9, 9)],
    "h8": [(3, 15), (15, 3), (15, 15), (3, 3), (9, 3), (9, 15), (3, 9), (15, 9)],
    "h9": [(3, 15), (15, 3), (15, 15), (3, 3), (9, 3), (9, 15), (3, 9), (15, 9), (9, 9)],
}

# 9 个星位
STAR_POINTS: list[tuple[int, int]] = [
    (3, 3),  (3, 9),  (3, 15),
    (9, 3),  (9, 9),  (9, 15),
    (15, 3), (15, 9), (15, 15),
]

# ---------------------------------------------------------------------------
# 时间常量（毫秒）
# ---------------------------------------------------------------------------

CAPTURE_INTERVAL_MS = 50          # PipelineWorker 主循环 tick 间隔（~20fps）
DEBOUNCE_MS = 0                   # AnalysisScheduler 触发延迟（0 = 同帧合并）
ELAPSED_TICK_MS = 100             # 已用时间累加间隔
PIPELINE_WAIT_MS = 200            # 退出时等 pipeline 退出的上限
KATAGO_STABLE_TIMER_MS = 60_000   # KataGo 重启后稳定多久重置 restart_count

# ---------------------------------------------------------------------------
# KataGo
# ---------------------------------------------------------------------------

KATAGO_RESTART_MAX = 2            # RECOVERING 阶段最多自动重启次数
STARTUP_TIMEOUT_S = 60            # KataGo 启动等 ready 超时（秒）
KATAGO_REPORT_INTERVAL_CS = 20    # kata-analyze 流式输出间隔（centiseconds），200ms
KEEPALIVE_INTERVAL_S = 20         # 防 idle pipe EOF 的 keepalive 间隔

# 分析进程 override（rules 由 SGF 内 RU 字段动态覆盖）
ANALYSIS_OVERRIDE_TEMPLATE = (
    "maxVisits=10000000,numSearchThreads={threads},rules=chinese"
)

# 对弈进程 override
PLAY_OVERRIDE_TEMPLATE = (
    "rules=chinese,"
    "numSearchThreads={threads},"
    "maxVisits=10000000,"
    "ponderingEnabled=true,"
    "maxTimePondering=60.0,"
    "searchFactorWhenWinning=1.0,"
    "searchFactorAfterOnePass=1.0,"
    "searchFactorAfterTwoPass=1.0,"
    "resignThreshold=-0.90,"
    "resignConsecTurns=3,"
    "resignMinMovesPerBoardArea=0.20"
)

# 对弈思考时间档位
PLAY_THINK_TIME_OPTIONS: list[tuple[str, float]] = [
    ("5s",  5.0),
    ("10s", 10.0),
    ("15s", 15.0),
    ("30s", 30.0),
]
PLAY_THINK_TIME_DEFAULT_IDX = 1   # 10s

# 自适应思考时间表：top1 policy → maxTime 倍率
PLAY_ADAPTIVE_TIME_TABLE: list[tuple[float, float]] = [
    (0.50, 0.05),
    (0.25, 0.50),
    (0.10, 1.00),
    (0.00, 1.50),
]

# ---------------------------------------------------------------------------
# 识别管线
# ---------------------------------------------------------------------------

LOCATE_FAIL_THRESHOLD = 20        # 连续定位失败帧数 → board_absent
MIN_BOARD_SPAN_PX = 400           # 棋盘最小跨度（绝对像素）
MIN_BOARD_SPAN_RATIO = 0.15       # 棋盘最小跨度 / 图像长边
IS_NEW_GAME_THRESHOLD = 30        # 盘面差异 ≥ 此值视为新对局
OCR_RETRY_FRAMES = 10             # 盘面变化后跑 OCR 的帧数（~500ms 窗口）

# ---------------------------------------------------------------------------
# 强度档位
# ---------------------------------------------------------------------------

INTENSITY_THRESHOLD_MS: dict[str, int] = {
    "关闭": 0,
    "5s":   5_000,
    "15s":  15_000,
    "30s":  30_000,
    "60s":  60_000,
    "long": 180_000,
}
INTENSITY_INT_TO_STR: list[str] = ["关闭", "5s", "15s", "30s", "60s", "long"]
INTENSITY_DEFAULT_IDX = 3          # 默认 30s

# live 分析宽根噪声档（棋力档；GTP analysisWideRootNoise，仅影响分析不影响对弈）
WIDE_ROOT_NOISE_STRONGEST = 0.0    # 最强棋力：top move 看得最深最准
WIDE_ROOT_NOISE_REVIEW = 0.04      # 复盘：铺更多候选手
WIDE_ROOT_NOISE_DEFAULT = WIDE_ROOT_NOISE_STRONGEST   # 默认最强

# ---------------------------------------------------------------------------
# 推荐排序（纯前端：KataGo 始终最强计算，只重排候选手的呈现顺序，不动引擎）
# ---------------------------------------------------------------------------
# 多目排序模式：只在「LCB ≥ 最高LCB − 此阈值」的安全候选里按目数(scoreLead)降序，
# 防止把 visits 低、目数虚高的手排到前面（实测这种手深算后胜率多大跌 4~5%，
# 而它们 LCB 天然偏低、正好被此阈值挡在安全候选之外）。
# 0.03 = 对人类世界第一安全垫巨大，让出 3% 胜率下界换更多目数，人类也抓不住。
MULTIGOAL_LCB_THRESHOLD = 0.03

# ---------------------------------------------------------------------------
# 激进模式（PDA = playoutDoublingAdvantage）
# ---------------------------------------------------------------------------
# 默认模式 PDA=0（客观最强）。激进让 KataGo 假设自己多搏一倍 playout、偏向搏杀，
# 利于落后/让子方主动出击——但会扭曲胜率/目数评估（数字偏向激进方），非客观分析。
# 档位 1/2/3 → playoutDoublingAdvantage 1.0/2.0/3.0。直播与对弈共用此口径。
AGGRESSIVE_PDA_DEFAULT = 0.0          # 默认模式：客观
AGGRESSIVE_PDA_LEVELS: list[int] = [1, 2, 3]   # 激进可选档（值即 PDA 浮点）
AGGRESSIVE_PDA_DEFAULT_LEVEL = 2      # 切到激进时默认 2 档（= 旧激进 PDA 2.0）

assert AGGRESSIVE_PDA_DEFAULT_LEVEL in AGGRESSIVE_PDA_LEVELS

# ---------------------------------------------------------------------------
# 围棋规则
# ---------------------------------------------------------------------------

DEFAULT_RULES = "japanese"
DEFAULT_KOMI = 6.5

RULES_OPTIONS: list[tuple[str, str]] = [
    ("chinese",  "中国"),
    ("japanese", "日韩"),
    ("ing",      "应氏"),
]

# 棋份下拉（sidebar 用，含 even）
HANDICAP_OPTIONS_SIDEBAR: list[tuple[str, str]] = [
    ("even",     "分先"),
    ("rangxian", "让先"),
    ("h2", "让2子"), ("h3", "让3子"), ("h4", "让4子"), ("h5", "让5子"),
    ("h6", "让6子"), ("h7", "让7子"), ("h8", "让8子"), ("h9", "让9子"),
]

# 棋份下拉（对弈窗口用，free 替代 even，标签更详细）
HANDICAP_OPTIONS_PLAY: list[tuple[str, str]] = [
    ("free",     "自由对弈"),
    ("rangxian", "让先（黑无贴目）"),
    ("h2",  "让 2 子"), ("h3",  "让 3 子"), ("h4",  "让 4 子"),
    ("h5",  "让 5 子"), ("h6",  "让 6 子"), ("h7",  "让 7 子"),
    ("h8",  "让 8 子"), ("h9",  "让 9 子"),
]

# 让子贴目默认表 (rules, handicap) → komi
HANDICAP_KOMI_TABLE: dict[tuple[str, str], float] = {
    ("chinese",  "even"):     7.5, ("chinese",  "rangxian"): 0.0,
    ("chinese",  "h2"):       2.0, ("chinese",  "h3"):       3.0,
    ("chinese",  "h4"):       4.0, ("chinese",  "h5"):       5.0,
    ("chinese",  "h6"):       6.0, ("chinese",  "h7"):       7.0,
    ("chinese",  "h8"):       8.0, ("chinese",  "h9"):       9.0,
    ("japanese", "even"):     6.5, ("japanese", "rangxian"): 0.0,
    ("japanese", "h2"):       0.5, ("japanese", "h3"):       0.5,
    ("japanese", "h4"):       0.5, ("japanese", "h5"):       0.5,
    ("japanese", "h6"):       0.5, ("japanese", "h7"):       0.5,
    ("japanese", "h8"):       0.5, ("japanese", "h9"):       0.5,
    ("ing",      "even"):     8.0, ("ing",      "rangxian"): 0.0,
    ("ing",      "h2"):       0.5, ("ing",      "h3"):       0.5,
    ("ing",      "h4"):       0.5, ("ing",      "h5"):       0.5,
    ("ing",      "h6"):       0.5, ("ing",      "h7"):       0.5,
    ("ing",      "h8"):       0.5, ("ing",      "h9"):       0.5,
}

# 数目法规则集（日韩用，需要 KM 折算补偿历史俘虏）
TERRITORY_RULES = frozenset({"japanese", "korean"})

# ---------------------------------------------------------------------------
# Sidebar 几何（Qt 像素）
# ---------------------------------------------------------------------------

SIDEBAR_W = 720
SIDEBAR_INNER_PAD = 8
MINI_BOARD_W = SIDEBAR_W - 2 * SIDEBAR_INNER_PAD   # 704
SIDEBAR_VSPACING = 4
SIDEBAR_TOP_PAD = 3
SIDEBAR_BOTTOM_PAD = 0

# 各区域高度
STATUSBAR_H = 28
GAME_SETTINGS_ROW_H = 28
ADVANTAGE_BAR_H = 32
THREE_METRICS_H = 24
MOVE_TABLE_H = 130
MOVE_EVAL_H = 20
VISITS_ELO_H = 24
NAV_ROW_H = 28
INTENSITY_OVERLAY_ROW_H = 56   # 两行：计算 / 风格 ｜ 棋力 ｜ 显示（全按钮平铺）
CONTROL_ROW_H = 28
