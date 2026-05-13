"""KataGo GTP 引擎共享底座。

子类需要实现 _on_ready_started() —— READY 后启动子类自己的 worker 线程。

线程模型：
  main          外部 API（start / kill / 入队命令）
  *-startup     拉起子进程 + stderr 握手 + 触发 on_ready
  *-stderr-drain 静默消费 stderr 防 pipe buffer 满

stdin 写入由 _stdin_lock 保护，任何线程发 GTP 命令都过 _send_gtp_line。
"""
from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from typing import Optional

from PyQt6.QtCore import QObject, pyqtSignal

from foxgo.core.constants import STARTUP_TIMEOUT_S
from foxgo.core.types import KatagoState

log = logging.getLogger(__name__)


class KatagoEngineBase(QObject):
    """共享子进程管理 + 状态机 + stdin 写入。

    构造时传入 exe / model / config / override 字符串和线程名前缀。
    子类用 _send_gtp_line(cmd) 发送命令；用 _proc 直接访问子进程（已加锁）。
    """

    state_changed = pyqtSignal(KatagoState)
    process_died = pyqtSignal()

    def __init__(
        self,
        exe: str,
        model: str,
        config: str,
        override: str,
        thread_prefix: str = "katago",
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._exe = exe
        self._model = model
        self._config = config
        self._override = override
        self._thread_prefix = thread_prefix

        self._proc: Optional[subprocess.Popen] = None
        self._state: KatagoState = KatagoState.STARTING
        self._stop_flag: bool = False

        # 保护 _state / _proc 跨线程访问
        self._lock = threading.Lock()
        # 保护对 _proc.stdin 的写入（A5 修复：keepalive vs analyze 并发写）
        self._stdin_lock = threading.Lock()

        self._startup_thread: Optional[threading.Thread] = None
        self._stderr_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def start(self) -> None:
        """异步启动 KataGo 子进程。幂等。"""
        with self._lock:
            if self._state == KatagoState.READY:
                log.debug("[%s] start() 已 READY，忽略", self._thread_prefix)
                return
            if (self._startup_thread is not None
                    and self._startup_thread.is_alive()):
                log.debug("[%s] start() 已在启动中，忽略", self._thread_prefix)
                return
            # A1 修复：只 kill 自己上一个 _proc（按 PID），不再用 /IM
            prev_proc = self._proc
            self._proc = None
            self._stop_flag = False
            self._state = KatagoState.STARTING

        if prev_proc is not None and prev_proc.poll() is None:
            self._taskkill_pid(prev_proc.pid)

        self._startup_thread = threading.Thread(
            target=self._startup_worker,
            daemon=True,
            name=f"{self._thread_prefix}-startup",
        )
        self._startup_thread.start()

    def is_ready(self) -> bool:
        with self._lock:
            return self._state == KatagoState.READY

    def is_alive(self) -> bool:
        with self._lock:
            return self._state in (KatagoState.READY, KatagoState.STARTING)

    def kill_immediately(self) -> None:
        """同步幂等 taskkill /F /T /PID（按 PID 精准杀，不影响其他 katago.exe）。"""
        with self._lock:
            proc = self._proc
            self._proc = None
            self._stop_flag = True
            if self._state != KatagoState.KILLED:
                self._state = KatagoState.KILLED

        if proc is None or proc.poll() is not None:
            return
        self._taskkill_pid(proc.pid)

    # ------------------------------------------------------------------
    # 子类钩子
    # ------------------------------------------------------------------

    def _on_ready(self) -> None:
        """子进程进入 READY 状态时调用，子类用来启动自己的 worker。

        默认实现什么都不做。子类 override。
        """

    def _on_proc_died(self) -> None:
        """子进程意外死亡（非主动 kill）时调用一次。

        状态：READY → DIED；同时 emit state_changed + process_died。
        KILLED（主动杀）路径下不触发。
        """
        with self._lock:
            if self._state == KatagoState.KILLED:
                return
            prev = self._state
            self._state = KatagoState.DIED
            proc = self._proc

        exit_code = proc.poll() if proc is not None else "?"
        log.warning(
            "[%s] 进程意外死亡（前状态 %s，exit_code=%s）",
            self._thread_prefix, prev, exit_code,
        )
        self.state_changed.emit(KatagoState.DIED)
        self.process_died.emit()

    # ------------------------------------------------------------------
    # GTP I/O
    # ------------------------------------------------------------------

    def _send_gtp_line(self, command: str) -> bool:
        """写一行 GTP 命令到 stdin（含换行）。

        所有线程都走这个入口；stdin 锁保护并发写。
        子进程不可用时返回 False（调用方决定怎么处理）。
        """
        with self._lock:
            proc = self._proc
        if proc is None or proc.poll() is not None:
            log.warning("[%s] _send_gtp_line: proc 不可用，丢弃: %s",
                        self._thread_prefix, command)
            return False

        with self._stdin_lock:
            try:
                proc.stdin.write((command + "\n").encode("utf-8"))
                proc.stdin.flush()
                log.debug("[%s] >> %s", self._thread_prefix, command)
                return True
            except (BrokenPipeError, OSError) as e:
                log.error("[%s] _send_gtp_line 写失败: %s",
                          self._thread_prefix, e)
                return False

    # ------------------------------------------------------------------
    # Internal: 启动
    # ------------------------------------------------------------------

    def _startup_worker(self) -> None:
        """后台线程：拉起子进程 + stderr 握手。"""
        try:
            proc = subprocess.Popen(
                [
                    self._exe, "gtp",
                    "-model", self._model,
                    "-config", self._config,
                    "-override-config", self._override,
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=(
                    subprocess.CREATE_NO_WINDOW
                    | subprocess.BELOW_NORMAL_PRIORITY_CLASS
                ),
                bufsize=8192,
                cwd=os.path.dirname(self._exe) if self._exe else None,
            )

            # 启动期间被 kill 的 race：先检查再赋值
            with self._lock:
                if self._state == KatagoState.KILLED:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                    return
                self._proc = proc

            log.info(
                "[%s] KataGo 子进程已启动 PID=%d，等待 GTP ready ...",
                self._thread_prefix, proc.pid,
            )

            ready = self._wait_for_ready(proc)

            # 关键防御：状态转换前再次检查是否已被 kill
            with self._lock:
                if self._state == KatagoState.KILLED:
                    log.info("[%s] startup 期间被 kill，跳过 emit",
                             self._thread_prefix)
                    return
                self._state = KatagoState.READY if ready else KatagoState.FAILED

            if ready:
                log.info("[%s] KataGo READY", self._thread_prefix)
                self.state_changed.emit(KatagoState.READY)
                self._stderr_thread = threading.Thread(
                    target=self._drain_stderr, args=(proc,),
                    daemon=True, name=f"{self._thread_prefix}-stderr-drain",
                )
                self._stderr_thread.start()
                self._on_ready()
            else:
                log.error("[%s] 握手失败（超时或子进程立即退出）",
                          self._thread_prefix)
                self.state_changed.emit(KatagoState.FAILED)

        except Exception as e:
            log.error("[%s] 子进程启动异常: %s", self._thread_prefix, e)
            with self._lock:
                if self._state == KatagoState.KILLED:
                    return
                self._state = KatagoState.FAILED
            self.state_changed.emit(KatagoState.FAILED)

    def _wait_for_ready(self, proc: subprocess.Popen) -> bool:
        """阻塞读 stderr 等 "GTP ready" 或 "beginning main protocol loop"。"""
        start = time.monotonic()
        while time.monotonic() - start < STARTUP_TIMEOUT_S:
            if self._stop_flag:
                return False
            line = proc.stderr.readline()
            if not line:
                return False
            decoded = line.decode("utf-8", errors="replace").strip()
            log.debug("[%s] stderr: %s", self._thread_prefix, decoded)
            if ("GTP ready" in decoded
                    or "beginning main protocol loop" in decoded):
                return True
            if proc.poll() is not None:
                return False
        log.warning("[%s] _wait_for_ready 超时 (%ds)",
                    self._thread_prefix, STARTUP_TIMEOUT_S)
        return False

    def _drain_stderr(self, proc: subprocess.Popen) -> None:
        """静默消费 stderr，防止 64KB pipe buffer 满阻塞 KataGo。"""
        try:
            while not self._stop_flag:
                line = proc.stderr.readline()
                if not line:
                    break
                log.debug(
                    "[%s] stderr: %s",
                    self._thread_prefix,
                    line.decode("utf-8", errors="replace").rstrip(),
                )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Internal: 杀进程
    # ------------------------------------------------------------------

    @staticmethod
    def _taskkill_pid(pid: int) -> None:
        """按 PID 杀掉进程树（不影响其他 katago.exe）。"""
        try:
            subprocess.Popen(
                ["taskkill", "/F", "/T", "/PID", str(pid)],
                creationflags=subprocess.CREATE_NO_WINDOW,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception as e:
            log.error("taskkill PID=%d 失败: %s", pid, e)
