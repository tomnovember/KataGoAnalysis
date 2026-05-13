"""对弈引擎：GTP 请求-响应模式。

与分析引擎独立第二个 katago.exe 子进程（~3GB GPU 同时占）。

API：
  start()                               异步启动
  new_game(handicap_n, komi)            重置棋盘 + komi
  play_user_move(color, move_str)       发 play 命令
  request_genmove(color, max_time_s, adaptive=True)  请 KataGo 出招
  request_undo(n=2)                     悔棋
  request_final_score(callback)         算最终目数差
  set_pda_aggressive(on)                切激进模式
  kill_immediately()                    幂等同步 taskkill

emit：state_changed / move_generated / process_died / command_failed
"""
from __future__ import annotations

import logging
import queue
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from PyQt6.QtCore import pyqtSignal

from foxgo.core.constants import PLAY_ADAPTIVE_TIME_TABLE
from foxgo.core.types import KatagoState
from foxgo.engine.base import KatagoEngineBase

log = logging.getLogger(__name__)


@dataclass
class _GtpRequest:
    cmd: str
    callback: Optional[Callable[[bool, str], None]]
    label: str = ""


class PlayEngine(KatagoEngineBase):
    """对弈用 KataGo 子进程。请求-响应模式（串行命令队列）。"""

    # (move_str, gen_token) — token 由调用方在 request_genmove 里传入，原样回传，
    # 让 controller 据此识别过期请求（用户重开对局期间旧 in-flight 响应必须丢弃）
    move_generated = pyqtSignal(str, int)
    command_failed = pyqtSignal(str, str)          # (cmd, error)

    def __init__(
        self, exe: str, model: str, config: str, override: str,
        parent=None,
    ) -> None:
        super().__init__(
            exe=exe, model=model, config=config, override=override,
            thread_prefix="katago-play", parent=parent,
        )
        self._gtp_queue: queue.Queue[Optional[_GtpRequest]] = queue.Queue()
        self._gtp_thread: Optional[threading.Thread] = None
        self._pda_aggressive: bool = False

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def new_game(self, handicap_n: int, komi: float) -> None:
        """重置棋盘 + komi + 让子。"""
        log.info("[play_engine] new_game: handicap=%d komi=%g", handicap_n, komi)
        self._enqueue("boardsize 19", label="new_game.boardsize")
        self._enqueue("clear_board", label="new_game.clear_board")
        self._enqueue(f"komi {komi:g}", label="new_game.komi")
        if handicap_n >= 2:
            self._enqueue(f"fixed_handicap {handicap_n}", label="new_game.handicap")

    def play_user_move(self, color: str, move_str: str) -> None:
        """play <color> <move>。失败 emit command_failed。"""
        cmd = f"play {color.upper()} {move_str.upper()}"

        def cb(ok: bool, body: str) -> None:
            if not ok:
                log.warning("[play_engine] play 失败: %s → %s", cmd, body)
                self.command_failed.emit(cmd, body)

        self._enqueue(cmd, callback=cb, label="play_user_move")

    def request_genmove(
        self,
        color: str,
        max_time_s: float,
        gen_token: int,
        adaptive: bool = True,
    ) -> None:
        """请 KataGo 出招。最终 emit move_generated(move_str, gen_token)。

        gen_token：调用方提供的请求标识，原样透传到 emit。让 controller 区分
        新旧 in-flight 响应（用户连续重开对局时旧响应必须被丢弃）。

        adaptive=True：先 kata-raw-nn 取 top1 policy 缩放 maxTime。
        """
        c = color.upper()
        if adaptive:
            self._enqueue(
                "kata-raw-nn 0",
                callback=lambda ok, body: self._after_raw_nn(
                    ok=ok, body=body, color=c,
                    base_time=max_time_s, gen_token=gen_token,
                ),
                label="genmove.raw_nn",
            )
        else:
            self._do_genmove(c, max_time_s, gen_token)

    def request_undo(self, n: int = 2) -> None:
        """悔 n 手（默认 2 = 双方各撤一手）。"""
        for i in range(n):
            self._enqueue("undo", label=f"undo[{i + 1}/{n}]")

    def request_final_score(
        self, callback: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        """GTP final_score 算最终目数差。

        响应字符串："B+5.5" / "W+12.5" / "0"。
        callback 在 worker 线程跑，需要自行翻主线程。
        """
        self._enqueue("final_score", callback=callback, label="final_score")

    def set_pda_aggressive(self, on: bool) -> None:
        """切激进模式（playoutDoublingAdvantage 实时变更）。"""
        self._pda_aggressive = on
        val = 2.0 if on else 0.0
        self._enqueue(
            f"kata-set-param playoutDoublingAdvantage {val}",
            label=f"set_pda({on})",
        )

    def is_pda_aggressive(self) -> bool:
        return self._pda_aggressive

    def kill_immediately(self) -> None:
        """同步幂等 taskkill + join 后台线程。"""
        super().kill_immediately()
        # 给 worker 发哨兵唤醒 queue.get
        try:
            self._gtp_queue.put_nowait(None)
        except Exception:
            pass

        for thread, name in (
            (self._startup_thread, "startup"),
            (self._gtp_thread, "gtp_worker"),
            (self._stderr_thread, "stderr_drain"),
        ):
            if thread is not None and thread.is_alive():
                thread.join(timeout=2.0)
                if thread.is_alive():
                    log.warning("[play_engine] %s 线程 join 超时", name)

    # ------------------------------------------------------------------
    # Base 钩子
    # ------------------------------------------------------------------

    def _on_ready(self) -> None:
        """READY 后启动 gtp worker。"""
        self._gtp_thread = threading.Thread(
            target=self._gtp_worker, daemon=True, name="play-gtp-worker",
        )
        self._gtp_thread.start()

    # ------------------------------------------------------------------
    # Internal: 队列 + worker
    # ------------------------------------------------------------------

    def _enqueue(
        self,
        cmd: str,
        callback: Optional[Callable[[bool, str], None]] = None,
        label: str = "",
    ) -> None:
        """入队 GTP 命令。

        DIED/KILLED/FAILED 拒绝入队，立刻 callback(False) 让调用方失败回报，
        避免命令永久滞留。STARTING 允许入队（READY 后 worker FIFO 处理）。
        """
        with self._lock:
            state = self._state
        if state in (KatagoState.KILLED, KatagoState.DIED, KatagoState.FAILED):
            log.warning("[play_engine] enqueue 拒绝 state=%s: %s", state, cmd)
            if callback:
                try:
                    callback(False, f"engine not alive: {state.value}")
                except Exception:
                    pass
            return
        self._gtp_queue.put(_GtpRequest(cmd=cmd, callback=callback, label=label))

    def _gtp_worker(self) -> None:
        """串行执行命令队列：每条命令阻塞读响应。"""
        log.info("[play_engine] gtp_worker 启动")
        try:
            while not self._stop_flag:
                item = self._gtp_queue.get()
                if item is None:
                    break
                self._execute(item)
        except Exception as e:
            log.error("[play_engine] gtp_worker 异常: %s", e)
        finally:
            self._on_proc_died()

    def _execute(self, req: _GtpRequest) -> None:
        if not self._send_gtp_line(req.cmd):
            if req.callback:
                req.callback(False, "proc not available")
            return
        log.info("[play_engine] >> %s   [%s]", req.cmd, req.label or "")

        with self._lock:
            proc = self._proc
        if proc is None:
            if req.callback:
                req.callback(False, "proc disappeared")
            return

        ok, body = self._read_response(proc)
        log.info("[play_engine] << ok=%s body[:80]=%r", ok, body[:80])
        if req.callback:
            try:
                req.callback(ok, body)
            except Exception as e:
                log.error("[play_engine] callback 异常 (%s): %s", req.label, e)

    def _read_response(self, proc) -> tuple[bool, str]:
        """阻塞读 GTP 响应。'=' / '?' 开头，空行结束。"""
        first_line: Optional[str] = None
        body_lines: list[str] = []

        while not self._stop_flag:
            raw = proc.stdout.readline()
            if not raw:
                return False, "EOF"
            line = raw.decode("utf-8", errors="replace").rstrip("\r\n")

            if first_line is None:
                if line == "":
                    continue
                if not (line.startswith("=") or line.startswith("?")):
                    log.debug("[play_engine] 跳过非响应行: %r", line[:80])
                    continue
                first_line = line
                stripped = (
                    line[2:] if len(line) >= 2 and line[1] == " " else line[1:]
                )
                if stripped:
                    body_lines.append(stripped)
                continue

            if line == "":
                return first_line.startswith("="), "\n".join(body_lines)
            body_lines.append(line)

        return False, "stop_flag set"

    # ------------------------------------------------------------------
    # Internal: 自适应 genmove
    # ------------------------------------------------------------------

    def _after_raw_nn(
        self,
        ok: bool, body: str, color: str, base_time: float, gen_token: int,
    ) -> None:
        """kata-raw-nn 回调：按 top1 policy 缩放 maxTime。token 透传。"""
        if not ok:
            log.warning("[play_engine] kata-raw-nn 失败，回退固定 maxTime=%.1f",
                        base_time)
            self._do_genmove(color, base_time, gen_token)
            return

        top1_p = _parse_top1_policy(body)
        if top1_p is None:
            log.warning("[play_engine] policy 解析失败，回退固定 maxTime")
            self._do_genmove(color, base_time, gen_token)
            return

        multiplier = 1.0
        for threshold, mult in PLAY_ADAPTIVE_TIME_TABLE:
            if top1_p >= threshold:
                multiplier = mult
                break
        adaptive_time = max(0.3, base_time * multiplier)
        log.info(
            "[play_engine] adaptive: top1=%.3f mult=%.2f base=%.1fs → %.2fs",
            top1_p, multiplier, base_time, adaptive_time,
        )
        self._do_genmove(color, adaptive_time, gen_token)

    def _do_genmove(
        self, color: str, max_time_s: float, gen_token: int,
    ) -> None:
        self._enqueue(
            f"kata-set-param maxTime {max_time_s:.2f}",
            label=f"genmove.set_max_time({max_time_s:.2f}s)",
        )
        self._enqueue(
            f"genmove {color.upper()}",
            callback=lambda ok, body: self._after_genmove(ok, body, gen_token),
            label=f"genmove.gen(token={gen_token})",
        )

    def _after_genmove(
        self, ok: bool, body: str, gen_token: int,
    ) -> None:
        if not ok:
            log.error("[play_engine] genmove 失败: %s", body)
            self.command_failed.emit("genmove", body)
            return
        move = body.strip()
        m_lower = move.lower()
        move = m_lower if m_lower in ("pass", "resign") else move.upper()
        log.info("[play_engine] KataGo 出招: %s (token=%d)", move, gen_token)
        self.move_generated.emit(move, gen_token)


# ---------------------------------------------------------------------------
# 模块级辅助
# ---------------------------------------------------------------------------

def _parse_top1_policy(body: str) -> Optional[float]:
    """解析 kata-raw-nn 输出取最大 policy 概率。"""
    in_policy = False
    values: list[float] = []
    for line in body.splitlines():
        s = line.strip()
        if not in_policy:
            if s == "policy" or s.startswith("policy "):
                in_policy = True
                rest = s[len("policy"):].strip()
                if rest:
                    for tok in rest.split():
                        try:
                            values.append(float(tok))
                        except ValueError:
                            pass
            continue
        if s.startswith("policyPass") or s.startswith("ownership"):
            break
        for tok in s.split():
            try:
                values.append(float(tok))
            except ValueError:
                break
    if not values:
        return None
    valid = [v for v in values if v >= 0.0]
    return max(valid) if valid else None
