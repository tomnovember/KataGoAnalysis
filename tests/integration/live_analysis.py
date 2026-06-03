"""分析引擎 LIVE：普通流式分析 + 棋力档(wideRootNoise) + 激进档(PDA)。"""
import os, sys
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))
import numpy as np
from PyQt6.QtCore import QEventLoop, QTimer
from PyQt6.QtWidgets import QApplication
from foxgo.config.user_settings import load_settings, KatagoPaths
from foxgo.core.constants import ANALYSIS_OVERRIDE_TEMPLATE
from foxgo.engine.analysis import AnalysisEngine

app = QApplication(sys.argv)
s = load_settings(); p = KatagoPaths.from_settings(s)
override = ANALYSIS_OVERRIDE_TEMPLATE.format(threads=s.katago_num_threads)
eng = AnalysisEngine(exe=p.exe, model=p.model, config=p.config, override=override)
updates = []
eng.analysis_update.connect(lambda u: updates.append(u))

def pump(cond, timeout_s, what):
    loop = QEventLoop(); t = QTimer(); t.setSingleShot(True); t.timeout.connect(loop.quit)
    poll = QTimer(); poll.timeout.connect(lambda: loop.quit() if cond() else None)
    t.start(int(timeout_s*1000)); poll.start(50); loop.exec(); t.stop(); poll.stop()
    if not cond():
        print("!! 超时:", what); eng.kill_immediately(); sys.exit(1)

eng.start(); pump(eng.is_ready, 180, "ready"); print(">> ready", flush=True)
board = np.zeros((19, 19), dtype=np.int8)
for (r, c, v) in [(3, 3, 1), (15, 15, 1), (3, 15, 2), (15, 3, 2)]:
    board[r, c] = v

def wait_n(timeout, what):
    n = len(updates)
    pump(lambda: len(updates) > n, timeout, what)
    return updates[-1]

# ---- 1. 普通流式分析 ----
print(">> 默认 analyze…", flush=True)
eng.analyze(board, "B", 3.0)
u = wait_n(40, "默认分析")
print("   候选=%d 胜率=%.3f 目差=%.2f" % (len(u.moves), u.root_winrate, u.root_score_lead))
assert u.moves, "默认分析无候选"

# ---- 2. 复盘棋力档（wideRootNoise=0.04）----
print(">> 复盘棋力档…", flush=True)
eng.set_wide_root_noise(0.04)
eng.analyze(board, "B", 3.0)
u = wait_n(40, "复盘档分析")
print("   候选=%d" % len(u.moves)); assert u.moves
eng.set_wide_root_noise(0.0)

# ---- 3. 激进档（PDA=2）----
print(">> 激进档 PDA=2…", flush=True)
eng.set_pda(2.0)
eng.analyze(board, "B", 3.0)
u = wait_n(40, "激进档分析")
print("   候选=%d 胜率=%.3f (PDA 扭曲)" % (len(u.moves), u.root_winrate)); assert u.moves

# ---- 4. 切回客观 ----
eng.set_pda(0.0)
eng.analyze(board, "B", 3.0)
u = wait_n(40, "切回客观")
print("   切回客观候选=%d" % len(u.moves)); assert u.moves

eng.kill_immediately()
print("===== 分析引擎 LIVE 通过：默认 / 复盘档 / 激进档 / 切回 =====")
