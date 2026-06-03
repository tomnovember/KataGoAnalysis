"""对弈全流程逻辑测试（假引擎，确定性，无需 KataGo）。

把 PlayController + GameState 的关键逻辑钉死：悔棋 1/2 手选择、让子摆位 + 白先、
每方模式分派(default vs aggressive PDA)、自对弈调度、双 pass 终局、过期 token 丢弃、
SGF 往返。这些是「只读代码看着对」的部分——这里改成「真跑确认」。

run: pytest tests/test_play_flow.py
"""
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from foxgo.core.types import KatagoState
from foxgo.ui.play.settings import HUMAN, KATAGO, MODE_AGGRESSIVE, PlaySettings

app = QApplication.instance() or QApplication([])


class FakeEngine(QObject):
    """记录调用 + 可手动回放 move_generated 的假对弈引擎。"""
    state_changed = pyqtSignal(object)
    move_generated = pyqtSignal(str, int)
    command_failed = pyqtSignal(str, str)
    process_died = pyqtSignal()

    def __init__(self, human=False):
        super().__init__()
        self.calls = []
        self.undo_calls = []
        self.last_token = None
        self.last_pda = None
        self._human = human

    def is_ready(self): return True
    def kill_immediately(self): pass

    def new_game(self, handicap_stones, komi, rules):
        self.calls.append(("new_game", list(handicap_stones), komi, rules))

    def play_user_move(self, color, move_str):
        self.calls.append(("play_user_move", color, move_str))

    def request_genmove(self, color, max_time_s, gen_token,
                        adaptive=True, pda=0.0):
        self.last_token, self.last_pda = gen_token, pda
        self.calls.append(("genmove", color, gen_token, pda))

    def request_undo(self, n=2):
        self.undo_calls.append(n)

    def request_final_score(self, callback=None):
        if callback:
            callback(True, "B+5.5")

    def reply(self, move):
        """模拟 KataGo 回应上一次出招请求（用最近的 token）。"""
        self.move_generated.emit(move, self.last_token)


def _settings(handicap_key, black, white, **kw):
    return PlaySettings.from_ui(
        handicap_key=handicap_key, komi=7.5, rules="chinese",
        black_player=black, white_player=white, think_time_s=1.0, **kw,
    )


def _make(black, white, handicap_key="free", human=False, **kw):
    from foxgo.ui.play.controller import PlayController
    eng = FakeEngine(human=human)
    ctl = PlayController(eng)
    eng.state_changed.emit(KatagoState.READY)
    assert ctl.new_game(_settings(handicap_key, black, white, **kw))
    return ctl, eng


# --------------------------------------------------------------------------

def test_pure_record_undo_is_1_hand():
    ctl, eng = _make(HUMAN, HUMAN)
    assert ctl.user_play(3, 3) == "legal"      # B
    assert ctl.user_play(15, 15) == "legal"    # W
    assert ctl.undo() is True
    assert eng.undo_calls[-1] == 1             # 纯打谱撤 1 手


def test_human_vs_katago_undo_is_2_hands():
    ctl, eng = _make(HUMAN, KATAGO)            # B=human, W=katago
    assert ctl.user_play(3, 3) == "legal"      # B 落子 → 触发 W genmove
    assert eng.calls[-1][0] == "genmove"
    eng.reply("Q16")                           # W 回 Q16 → 轮回 B
    assert ctl.is_user_turn()
    assert ctl.undo() is True
    assert eng.undo_calls[-1] == 2             # 撤"我+KataGo"共 2 手


def test_handicap_white_moves_first():
    ctl, eng = _make(HUMAN, KATAGO, handicap_key="h2")
    ng = next(c for c in eng.calls if c[0] == "new_game")
    assert len(ng[1]) == 2                      # 摆了 2 颗让子
    # 让子局白先：new_game 末尾应自动请 W 出招
    assert eng.calls[-1][0] == "genmove" and eng.calls[-1][1] == "W"


def test_default_mode_pda_is_zero():
    ctl, eng = _make(HUMAN, KATAGO)            # W 默认模式
    ctl.user_play(3, 3)                         # B 落子 → 触发 W genmove
    assert eng.last_pda == 0.0                  # 默认 = 客观 PDA 0


def test_aggressive_mode_passes_pda():
    # W=KataGo 且 white_mode=aggressive(3 档) → genmove pda=3.0
    ctl, eng = _make(HUMAN, KATAGO, white_mode=MODE_AGGRESSIVE,
                     white_pda_level=3)
    ctl.user_play(3, 3)                         # B 落子 → 轮 W(激进)
    assert eng.calls[-1][0] == "genmove"
    assert eng.last_pda == 3.0


def test_self_play_schedules_next():
    ctl, eng = _make(KATAGO, KATAGO)           # 自对弈：B 先
    assert eng.calls[-1][0] == "genmove"       # new_game 已请 B
    eng.reply("Q16")                           # B 落子 → 轮 W(也是 KataGo)
    assert ctl._self_play_timer.isActive()     # 应调度下一手


def test_stale_token_is_discarded():
    ctl, eng = _make(HUMAN, KATAGO)
    ctl.user_play(3, 3)                         # 触发 W genmove, token=t1
    stale = eng.last_token
    ctl.new_game(_settings("free", HUMAN, KATAGO))  # 重开 → invalidate
    moved = []
    ctl.katago_moved.connect(lambda m, e: moved.append(m))
    eng.move_generated.emit("Q16", stale)      # 用旧 token 回放
    assert moved == []                          # 过期出招被丢弃，不落子


def test_double_pass_ends_game():
    ctl, eng = _make(HUMAN, HUMAN)
    ended = []
    ctl.game_ended.connect(lambda reason, msg: ended.append(reason))
    assert ctl.user_pass() is True             # B pass
    assert ctl.user_pass() is True             # W pass → 双 pass 终局
    assert ended and not ctl.has_active_game()


def test_sgf_round_trip_preserves_rules_and_moves():
    from foxgo.core.sgf import build_game_sgf, parse_sgf
    ctl, eng = _make(HUMAN, HUMAN)
    ctl.user_play(3, 3); ctl.user_play(15, 15)
    sgf = build_game_sgf(
        move_history=ctl._state.history_for_sgf(), handicap_n=0,
        handicap_stones=[], komi=7.5, rules="chinese",
        player_black="A", player_white="B", result="",
    )
    parsed = parse_sgf(sgf)
    assert parsed.rules == "chinese"
    assert len(parsed.moves) == 2
