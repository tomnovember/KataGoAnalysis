"""对弈全流程 LIVE 集成：真 PlayController + 真 PlayEngine + 活 KataGo。

覆盖只能在真引擎上验证的对弈路径：让子摆位(play 命令) → 白先自动出招 →
人类落子 → 普通 genmove → 激进档(PDA) genmove → 悔棋 2 手。

run: python tests/integration/live_play.py
"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication
from foxgo.config.user_settings import load_settings, KatagoPaths
from foxgo.core.constants import PLAY_OVERRIDE_TEMPLATE
from foxgo.engine.play import PlayEngine
from foxgo.ui.play.controller import PlayController
from foxgo.ui.play.settings import HUMAN, KATAGO, MODE_AGGRESSIVE, MODE_DEFAULT, PlaySettings

app = QApplication(sys.argv)
s = load_settings(); p = KatagoPaths.from_settings(s)
override = PLAY_OVERRIDE_TEMPLATE.format(threads=s.katago_num_threads)
eng = PlayEngine(exe=p.exe, model=p.model, config=p.config, override=override)
ctl = PlayController(eng)

def wait_until(pred, timeout_s, what):
    loop = QEventLoop(); t = QTimer(); t.setSingleShot(True); t.timeout.connect(loop.quit)
    poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if pred() else None)
    t.start(int(timeout_s*1000)); poll.start(50); loop.exec(); t.stop(); poll.stop()
    if not pred():
        print("!! 超时:", what); eng.kill_immediately(); sys.exit(1)

moves, ended = [], []
ctl.katago_moved.connect(lambda m, e: moves.append(m))
ctl.game_ended.connect(lambda r, msg: ended.append((r, msg)))

eng.start(); wait_until(eng.is_ready, 180, "ready")
print(">> ready", flush=True)

def settings(**kw):
    return PlaySettings.from_ui(handicap_key="h2", komi=0.0, rules="chinese",
        black_player=HUMAN, white_player=KATAGO, think_time_s=2.0, **kw)

assert ctl.new_game(settings()), "new_game 失败"
assert ctl._state.next_color == "W", "让子局应白先"
wait_until(lambda: len(moves) >= 1, 60, "白先手出招")
print("   白首手:", moves[-1], "| 轮人类?", ctl.is_user_turn())
assert ctl.is_user_turn()

assert ctl.user_play(1, 1) == "legal"
n1 = len(moves); wait_until(lambda: len(moves) > n1, 60, "白普通genmove")
print("   白普通:", moves[-1])

# 切白为激进 3 档，人类再落子 → 触发激进 PDA genmove
ctl.update_modes(black_mode=MODE_DEFAULT, white_mode=MODE_AGGRESSIVE,
                 black_pda_level=2, white_pda_level=3)
assert ctl.user_play(1, 17) == "legal"
n2 = len(moves); wait_until(lambda: len(moves) > n2, 60, "白激进genmove")
print("   白激进(PDA3):", moves[-1])
mc = ctl._state.move_count
assert ctl.undo() is True and ctl._state.move_count == mc - 2
assert not ended, "异常终局: %r" % ended

eng.kill_immediately()
print("===== 对弈 LIVE 通过：让子/白先/普通genmove/激进genmove/悔棋2手 =====")
