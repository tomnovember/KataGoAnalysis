"""进程诊断采样：主进程 RSS / GDI / USER 句柄 + KataGo / sgf tmp 文件计数。

PipelineWorker 周期调 sample_and_log() 输出诊断信息。
本模块零业务依赖，纯采样 + 日志。
"""
from __future__ import annotations

import ctypes
import glob
import logging
import os
import tempfile
import time
from typing import Optional

import psutil

log = logging.getLogger(__name__)

# GetGuiResources flags
_GR_GDIOBJECTS = 0
_GR_USEROBJECTS = 1
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def _gui_resource_count(pid: int, flag: int) -> int:
    """Windows 进程 GUI 句柄数（GDI 或 USER）。失败 -1。"""
    try:
        h = ctypes.windll.kernel32.OpenProcess(
            _PROCESS_QUERY_LIMITED_INFORMATION, False, pid,
        )
        if not h:
            return -1
        try:
            return int(ctypes.windll.user32.GetGuiResources(h, flag))
        finally:
            ctypes.windll.kernel32.CloseHandle(h)
    except Exception:
        return -1


def _count_sgf_tmpfiles() -> int:
    """%TEMP% 下 tmp*.sgf 文件数（KataGo loadsgf 用）。"""
    try:
        return len(glob.glob(os.path.join(tempfile.gettempdir(), "tmp*.sgf")))
    except Exception:
        return -1


class ProcessSampler:
    """主 + KataGo 进程资源采样器。

    KataGo PID 懒查（首次或 PID 失效时重新枚举 katago.exe 进程）。
    """

    def __init__(self) -> None:
        self._self_proc: Optional[psutil.Process] = None
        self._katago_pid: Optional[int] = None
        self._start_time: float = time.monotonic()
        self._frame: int = 0

    def sample_and_log(self) -> None:
        """采样 + INFO 日志一行。"""
        self._frame += 1

        try:
            if self._self_proc is None:
                self._self_proc = psutil.Process(os.getpid())
            rss_mb = self._self_proc.memory_info().rss / (1024 * 1024)
            self_pid = self._self_proc.pid
            self_gdi = _gui_resource_count(self_pid, _GR_GDIOBJECTS)
            self_user = _gui_resource_count(self_pid, _GR_USEROBJECTS)
        except Exception as e:
            rss_mb, self_gdi, self_user = -1.0, -1, -1
            log.warning("[diag] 主进程信息获取失败: %s", e)

        kata_rss_mb: float = -1.0
        kata_gdi: int = -1
        kata_user: int = -1
        try:
            if (self._katago_pid is None
                    or not psutil.pid_exists(self._katago_pid)):
                self._katago_pid = None
                for p in psutil.process_iter(["name", "pid"]):
                    name = p.info["name"] or ""
                    if "katago" in name.lower():
                        self._katago_pid = p.info["pid"]
                        break
            if self._katago_pid is not None:
                kp = psutil.Process(self._katago_pid)
                kata_rss_mb = kp.memory_info().rss / (1024 * 1024)
                kata_gdi = _gui_resource_count(self._katago_pid, _GR_GDIOBJECTS)
                kata_user = _gui_resource_count(self._katago_pid, _GR_USEROBJECTS)
        except Exception:
            pass

        uptime_s = time.monotonic() - self._start_time
        log.info(
            "[diag] frame=%d uptime=%.0fs main_rss=%.1fMB gdi=%d user=%d "
            "kata_rss=%.1fMB kata_gdi=%d kata_user=%d sgf_tmp=%d",
            self._frame, uptime_s,
            rss_mb, self_gdi, self_user,
            kata_rss_mb, kata_gdi, kata_user, _count_sgf_tmpfiles(),
        )
