"""对弈 LIVE：自对弈推进若干手 + 数子(final_score)。"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication
from foxgo.config.user_settings import load_settings, KatagoPaths
from foxgo.core.constants import PLAY_OVERRIDE_TEMPLATE
from foxgo.engine.play import PlayEngine
from foxgo.ui.play.controller import PlayController
from foxgo.ui.play.settings import KATAGO, PlaySettings

app = QApplication(sys.argv)
s = load_settings(); p = KatagoPaths.from_settings(s)
override = PLAY_OVERRIDE_TEMPLATE.format(threads=s.katago_num_threads)
eng = PlayEngine(exe=p.exe, model=p.model, config=p.config, override=override)
ctl = PlayController(eng)

def pump(cond, timeout_s, what):
    loop = QEventLoop(); t = QTimer(); t.setSingleShot(True)
    t.timeout.connect(loop.quit)
    poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if cond() else None)
    t.start(int(timeout_s*1000)); poll.start(50); loop.exec(); t.stop(); poll.stop()
    if not cond():
        print("!! 超时:", what); eng.kill_immediately(); sys.exit(1)

moves = []; ended = []; scores = []
ctl.katago_moved.connect(lambda m, e: moves.append(m))
ctl.game_ended.connect(lambda r, msg: ended.append(r))
ctl.score_calculated.connect(lambda ok, body: scores.append((ok, body)))

eng.start(); pump(eng.is_ready, 180, "ready")
print(">> ready", flush=True)

# 自对弈：双 KataGo，短思考短延迟
settings = PlaySettings.from_ui(
    handicap_key="free", komi=7.5, rules="chinese",
    black_player=KATAGO, white_player=KATAGO, think_time_s=1.0, move_delay_s=0.1)
print(">> new_game 自对弈…", flush=True)
assert ctl.new_game(settings)
assert ctl.is_self_play()

# 等推进到 ≥6 手
pump(lambda: len(moves) >= 6 or bool(ended), 120, "自对弈推进6手")
assert not ended, "自对弈中途异常: %r" % ended
print(">> 自对弈已下 %d 手: %s" % (len(moves), moves[:6]), flush=True)
assert ctl._state.move_count >= 6

# 数子（final_score）
print(">> calculate_score…", flush=True)
assert ctl.calculate_score()
pump(lambda: bool(scores), 30, "final_score 返回")
ok, body = scores[-1]
print(">> 数子结果: ok=%s '%s'" % (ok, body))
assert ok and (body.startswith(("B+", "W+")) or body == "0"), "数子串非法: %r" % body

eng.kill_immediately()
print("===== 对弈 LIVE 通过：自对弈推进 + 数子 =====")
