"""Win32 named mutex 单实例锁。

mutex 名：Global\\foxgo-rewrite-v2

main 第 5 步调 acquire_single_instance_lock；失败时弹询问、用户确认覆盖后
kill_existing_instance() + 重试一次。
"""
from __future__ import annotations

import ctypes
import logging
import subprocess
from ctypes import WinDLL, get_last_error

log = logging.getLogger(__name__)

# 显式 use_last_error=True，让 get_last_error() 可靠工作
_kernel32 = WinDLL("kernel32", use_last_error=True)
_kernel32.CreateMutexW.restype = ctypes.c_void_p
_kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
_kernel32.ReleaseMutex.argtypes = [ctypes.c_void_p]

_MUTEX_NAME = "Global\\foxgo-rewrite-v2"
_ERROR_ALREADY_EXISTS = 183

_mutex_handle: int | None = None


def acquire_single_instance_lock() -> bool:
    """首个实例 True / 已存在 False。失败时 handle 不泄漏。"""
    global _mutex_handle

    handle = _kernel32.CreateMutexW(None, True, _MUTEX_NAME)
    err = get_last_error()

    if not handle:
        log.error("CreateMutexW 返回 NULL，err=%d", err)
        return False

    if err == _ERROR_ALREADY_EXISTS:
        _kernel32.CloseHandle(handle)
        log.info("单实例锁已被占用（ERROR_ALREADY_EXISTS）")
        return False

    _mutex_handle = handle
    log.info("单实例锁获取成功")
    return True


def release_single_instance_lock() -> None:
    """释放锁。幂等。"""
    global _mutex_handle
    if _mutex_handle is None:
        return
    try:
        _kernel32.ReleaseMutex(_mutex_handle)
        _kernel32.CloseHandle(_mutex_handle)
    except Exception as e:
        log.warning("release_single_instance_lock 异常：%s", e)
    finally:
        _mutex_handle = None
    log.info("单实例锁已释放")


def kill_existing_instance() -> bool:
    """找已运行的 foxgo 实例并杀掉（含 katago 子进程）。

    用于"单实例锁失败 + 用户确认覆盖"路径。
    wmic 在 Win10/11 仍可用；未来移除时改 EnumProcesses。
    """
    killed_any = False
    try:
        result = subprocess.run(
            ["wmic", "process", "where", "name='python.exe'",
             "get", "ProcessId,CommandLine"],
            capture_output=True, text=True, timeout=5,
        )
        for line in result.stdout.splitlines():
            ll = line.lower()
            if "foxgo" in ll and "main.py" in ll:
                parts = line.strip().rsplit(None, 1)
                if len(parts) == 2 and parts[1].isdigit():
                    pid = int(parts[1])
                    try:
                        subprocess.run(
                            ["taskkill", "/F", "/T", "/PID", str(pid)],
                            timeout=3, capture_output=True,
                        )
                        log.info("已杀 foxgo 实例（含子树）PID=%d", pid)
                        killed_any = True
                    except Exception as e:
                        log.warning("taskkill PID=%d 失败：%s", pid, e)
    except Exception as e:
        log.error("kill_existing_instance 失败：%s", e)

    # 兜底：强制清掉残留 katago.exe
    try:
        subprocess.run(
            ["taskkill", "/F", "/IM", "katago.exe"],
            timeout=3, capture_output=True,
        )
        log.info("已强制结束所有 katago.exe")
    except Exception:
        pass

    return killed_any
