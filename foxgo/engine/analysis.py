"""分析引擎：流式 kata-analyze。

API：
  start()                       异步启动
  analyze(board, next_color, max_time_s, ko_setup=None, b_caps=0, w_caps=0)
                                fire-and-forget；非 READY 静默忽略
  pause()                       发裸换行打断当前 kata-analyze
  set_game_settings(settings)   更新 rules / komi（下次 analyze SGF 用）
  kill_immediately()            幂等同步 taskkill

emit：state_changed / analysis_update / process_died
"""
from __future__ import annotations

import logging
import os
import tempfile
import threading
import time
from typing import Optional

import numpy as np
from PyQt6.QtCore import pyqtSignal

from foxgo.core.constants import (
    BOARD_SIZE,
    DEFAULT_KOMI,
    DEFAULT_RULES,
    KATAGO_REPORT_INTERVAL_CS,
    KEEPALIVE_INTERVAL_S,
    TOP_N_MOVES,
)
from foxgo.core.sgf import build_setup_sgf, build_setup_with_move_sgf
from foxgo.core.types import (
    AnalysisUpdate, GameSettings, KatagoState, MoveInfo,
)
from foxgo.engine.base import KatagoEngineBase

log = logging.getLogger(__name__)


class AnalysisEngine(KatagoEngineBase):
    """KataGo 分析引擎：流式 kata-analyze。"""

    analysis_update = pyqtSignal(AnalysisUpdate)

    def __init__(
        self, exe: str, model: str, config: str, override: str,
        parent=None,
    ) -> None:
        super().__init__(
            exe=exe, model=model, config=config, override=override,
            thread_prefix="katago-analysis", parent=parent,
        )

        # analyze() 时记录的元数据，_parse_batch 填到 AnalysisUpdate 里
        self._current_board_snapshot: Optional[np.ndarray] = None
        self._current_next_color: str = "B"
        self._analyze_start_time: float = 0.0

        # 上次 analyze 写的 tmp SGF（下次 analyze 时删）
        self._last_tmpfile: Optional[str] = None

        # 当前对局设置（主线程独占；analyze 在主线程，set_game_settings 也在主线程）
        self._game_settings: GameSettings = GameSettings(
            rules=DEFAULT_RULES, handicap="even", komi=DEFAULT_KOMI,
        )

        # _is_analyzing 标志，keepalive 据此跳过
        self._is_analyzing: bool = False

        self._read_loop_thread: Optional[threading.Thread] = None
        self._keepalive_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def analyze(
        self,
        board: np.ndarray,
        next_color: str,
        max_time_seconds: float,
        ko_setup: Optional[tuple[np.ndarray, tuple[int, int], str]] = None,
        black_captures: int = 0,
        white_captures: int = 0,
    ) -> None:
        """Fire-and-forget：发局面 + 启动分析。非 READY 静默忽略。"""
        with self._lock:
            if self._state != KatagoState.READY:
                log.warning("analyze() 忽略: state=%s", self._state)
                return
            self._current_board_snapshot = board.copy()
            self._current_next_color = next_color
            self._analyze_start_time = time.perf_counter()
            self._is_analyzing = True

        # 删上次 tmp 文件
        if self._last_tmpfile:
            try:
                os.unlink(self._last_tmpfile)
            except OSError:
                pass
            self._last_tmpfile = None

        try:
            if ko_setup is not None:
                pre_board, last_move, last_color = ko_setup
                sgf_content = build_setup_with_move_sgf(
                    pre_board, last_move, last_color,
                    self._game_settings.komi, self._game_settings.rules,
                    black_captures, white_captures,
                )
            else:
                sgf_content = build_setup_sgf(
                    board, next_color,
                    self._game_settings.komi, self._game_settings.rules,
                    black_captures, white_captures,
                )
            with tempfile.NamedTemporaryFile(
                mode="w", suffix=".sgf", delete=False, encoding="utf-8",
            ) as f:
                f.write(sgf_content)
                tmpfile = f.name
            self._last_tmpfile = tmpfile

            self._send_gtp_line(f"loadsgf {tmpfile}")
            self._send_gtp_line(f"kata-set-param maxTime {max_time_seconds:.1f}")
            # minmoves/maxmoves：每批次恰好 TOP_N_MOVES 个候选手
            # rootInfo true：每批次末尾出现 rootInfo，供 _read_loop 做 flush
            cmd = (
                f"kata-analyze {next_color}"
                f" interval {KATAGO_REPORT_INTERVAL_CS}"
                f" minmoves {TOP_N_MOVES} maxmoves {TOP_N_MOVES}"
                f" rootInfo true"
            )
            self._send_gtp_line(cmd)
        except Exception as e:
            log.error("analyze() 发送失败: %s", e)

    def set_game_settings(self, settings: GameSettings) -> None:
        """更新当前规则 / 贴目。下次 analyze 写 SGF 时生效。"""
        self._game_settings = settings
        log.info(
            "[katago-analysis] game_settings: rules=%s handicap=%s komi=%s",
            settings.rules, settings.handicap, settings.komi,
        )

    def pause(self) -> None:
        """向 stdin 发裸换行打断当前 kata-analyze。"""
        with self._lock:
            if self._state != KatagoState.READY:
                return
            self._is_analyzing = False
        # _send_gtp_line 内部加 stdin 锁；这里送一个空命令等价裸换行
        with self._stdin_lock:
            with self._lock:
                proc = self._proc
            if proc is None or proc.poll() is not None:
                return
            try:
                proc.stdin.write(b"\n")
                proc.stdin.flush()
                log.debug("[katago-analysis] pause: sent newline")
            except (BrokenPipeError, OSError) as e:
                log.error("[katago-analysis] pause 失败: %s", e)

    # ------------------------------------------------------------------
    # Base 钩子
    # ------------------------------------------------------------------

    def _on_ready(self) -> None:
        """READY 后启动读循环 + keepalive。"""
        self._read_loop_thread = threading.Thread(
            target=self._read_loop, daemon=True,
            name="katago-analysis-read-loop",
        )
        self._read_loop_thread.start()
        self._keepalive_thread = threading.Thread(
            target=self._keepalive_worker, daemon=True,
            name="katago-analysis-keepalive",
        )
        self._keepalive_thread.start()

    # ------------------------------------------------------------------
    # Internal: 读循环
    # ------------------------------------------------------------------

    def _read_loop(self) -> None:
        """持续读 stdout，按批次解析 → emit analysis_update。

        批次结构：
          info move M visits N winrate W ... pv ...   每个候选一行
          rootInfo visits N winrate W ...             根节点汇总（批次结束）
          ownership / ownershipStdev / policy         按需
          （空行）                                    批次结束
        """
        with self._lock:
            proc_stdout = self._proc.stdout if self._proc else None
        if proc_stdout is None:
            self._on_proc_died()
            return

        log.debug("[katago-analysis] read_loop 启动")
        batch: list[str] = []
        try:
            while not self._stop_flag:
                line = proc_stdout.readline()
                if not line:
                    log.info("[katago-analysis] stdout EOF")
                    break
                decoded = line.decode("utf-8", errors="replace").rstrip("\r\n")

                if decoded.startswith("rootInfo"):
                    batch.append(decoded)
                    self._flush_batch(batch)
                    batch = []

                elif (decoded.startswith("info")
                        or decoded.startswith("ownership")
                        or decoded.startswith("ownershipStdev")
                        or decoded.startswith("policy")):
                    # 新批次起点：info ... order 0 ...
                    if (decoded.startswith("info")
                            and " order 0 " in decoded and batch):
                        self._flush_batch(batch)
                        batch = []
                    batch.append(decoded)

                elif (decoded == ""
                        or decoded.startswith("=")
                        or decoded.startswith("?")):
                    if batch:
                        self._flush_batch(batch)
                        batch = []
                # 其他行静默忽略
        except (BrokenPipeError, OSError):
            pass
        except Exception as e:
            log.error("[katago-analysis] read_loop 异常: %s", e)
        finally:
            self._on_proc_died()

    def _flush_batch(self, lines: list[str]) -> None:
        """解析一批 + emit。空批次跳过。"""
        update = self._parse_batch(lines)
        if update is None:
            return
        log.debug(
            "[katago-analysis] emit moves=%d visits=%d elapsed=%d",
            len(update.moves), update.visits, update.elapsed_ms,
        )
        self.analysis_update.emit(update)

    # ------------------------------------------------------------------
    # Internal: 解析
    # ------------------------------------------------------------------

    def _parse_batch(self, lines: list[str]) -> Optional[AnalysisUpdate]:
        """把一批输出解析成 AnalysisUpdate。空批次 None。"""
        with self._lock:
            board_snapshot = (
                self._current_board_snapshot.copy()
                if self._current_board_snapshot is not None
                else np.zeros((BOARD_SIZE, BOARD_SIZE), dtype=np.int8)
            )
            next_color = self._current_next_color
            start_time = self._analyze_start_time

        elapsed_ms = int((time.perf_counter() - start_time) * 1000)

        moves_raw: dict[str, dict] = {}
        root_visits = 0
        root_winrate = 0.5
        root_score_lead = 0.0
        root_lcb = 0.5
        root_score_stdev = 0.0
        ownership: list[float] | None = None
        ownership_stdev: list[float] | None = None
        policy: list[float] | None = None

        for line in lines:
            if line.startswith("rootInfo"):
                kv = _parse_kv(line.split()[1:])
                root_visits = int(float(kv.get("visits", 0)))
                root_winrate = float(kv.get("winrate", 0.5))
                root_score_lead = float(kv.get("scoreLead", 0.0))
                root_lcb = float(kv.get("lcb", 0.5))
                root_score_stdev = float(kv.get("scoreStdev", 0.0))

            elif line.startswith("info"):
                # kata-analyze 一行里可能有多个候选手：
                #   info move M1 ... order 0 pv ... info move M2 ... order 1 pv ...
                tokens = line.split()
                info_starts = [
                    i for i, t in enumerate(tokens)
                    if t == "info" and i + 1 < len(tokens)
                       and tokens[i + 1] == "move"
                ]
                for idx, start in enumerate(info_starts):
                    end = (info_starts[idx + 1]
                           if idx + 1 < len(info_starts) else len(tokens))
                    block = tokens[start:end]   # ["info","move",coord,...]
                    try:
                        move_coord = block[2]
                    except IndexError:
                        continue

                    pv_block: list[str] = []
                    try:
                        pv_pos = block.index("pv")
                        pv_block = block[pv_pos + 1:]
                        kv_tokens = block[1:pv_pos]
                    except ValueError:
                        kv_tokens = block[1:]

                    kv = _parse_kv(kv_tokens)
                    moves_raw[move_coord] = {
                        "move":       move_coord,
                        "visits":     int(float(kv.get("visits", 0))),
                        "winrate":    float(kv.get("winrate", 0.5)),
                        "scoreLead":  float(kv.get("scoreLead", 0.0)),
                        "prior":      float(kv.get("prior", 0.0)),
                        "lcb":        float(kv.get("lcb", 0.5)),
                        "order":      int(float(kv.get("order", 999))),
                        "pv":         pv_block,
                    }

            elif (line.startswith("ownership ")
                    and not line.startswith("ownershipStdev")):
                ownership = _parse_floats(line, BOARD_SIZE * BOARD_SIZE)

            elif line.startswith("ownershipStdev "):
                ownership_stdev = _parse_floats(line, BOARD_SIZE * BOARD_SIZE)

            elif line.startswith("policy "):
                # 截去末尾 pass 概率（保留 361 个落子点）
                policy = _parse_floats(line, BOARD_SIZE * BOARD_SIZE, truncate=True)

        if not moves_raw and root_visits == 0:
            return None

        sorted_raw = sorted(moves_raw.values(), key=lambda m: m["order"])
        move_infos = [
            MoveInfo(
                move       = m["move"],
                winrate    = m["winrate"],
                lcb        = m["lcb"],
                prior      = m["prior"],
                score_lead = m["scoreLead"],
                visits     = m["visits"],
                pv         = m["pv"],
            )
            for m in sorted_raw[:TOP_N_MOVES]
        ]

        # rootInfo fallback：批次没 rootInfo 时用第一手补
        if root_visits == 0 and move_infos:
            top = move_infos[0]
            root_visits = sum(m.visits for m in move_infos)
            root_winrate = top.winrate
            root_score_lead = top.score_lead
            root_lcb = top.lcb

        return AnalysisUpdate(
            board_snapshot   = board_snapshot,
            next_color       = next_color,
            visits           = root_visits,
            elapsed_ms       = elapsed_ms,
            root_winrate     = root_winrate,
            root_score_lead  = root_score_lead,
            root_lcb         = root_lcb,
            root_score_stdev = root_score_stdev,
            moves            = move_infos,
            ownership        = ownership,
            ownership_stdev  = ownership_stdev,
            policy           = policy,
        )

    # ------------------------------------------------------------------
    # Internal: keepalive
    # ------------------------------------------------------------------

    def _keepalive_worker(self) -> None:
        """每 KEEPALIVE_INTERVAL_S 秒发 'name' 命令防 idle pipe EOF。

        分析中或非 READY 时跳过，避免打断 kata-analyze。
        """
        terminal = (KatagoState.KILLED, KatagoState.DIED, KatagoState.FAILED)
        while not self._stop_flag:
            time.sleep(KEEPALIVE_INTERVAL_S)
            if self._stop_flag:
                break
            with self._lock:
                state = self._state
                proc = self._proc
                analyzing = self._is_analyzing
            if state in terminal:
                break
            if state != KatagoState.READY or analyzing:
                continue
            if proc is None or proc.poll() is not None:
                continue
            self._send_gtp_line("name")
            log.debug("[katago-analysis] keepalive sent")


# ---------------------------------------------------------------------------
# 模块级辅助
# ---------------------------------------------------------------------------

def _parse_kv(tokens: list[str]) -> dict[str, str]:
    """['k1','v1','k2','v2',...] → dict。末尾奇数 token 截掉。"""
    d: dict[str, str] = {}
    i = 0
    while i + 1 < len(tokens):
        d[tokens[i]] = tokens[i + 1]
        i += 2
    return d


def _parse_floats(
    line: str, expected_n: int, truncate: bool = False,
) -> list[float] | None:
    """解析 'header v1 v2 ...' 形式。

    truncate=False：长度 != expected_n 视为失败返回 None。
    truncate=True：长度 >= expected_n 取前 expected_n 个；否则失败 None。
    """
    try:
        vals = [float(x) for x in line.split()[1:]]
    except ValueError:
        return None
    if truncate:
        if len(vals) >= expected_n:
            return vals[:expected_n]
        return None
    return vals if len(vals) == expected_n else None
