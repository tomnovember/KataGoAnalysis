"""Win32 窗口操作：枚举野狐窗口 / 置前 / 取前台 PID / PrintWindow 截图。

纯 ctypes，不依赖 pywin32。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
from dataclasses import dataclass

import numpy as np

log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Win32 常量
# ---------------------------------------------------------------------------

_user32 = ctypes.windll.user32
_kernel32 = ctypes.windll.kernel32
_gdi32 = ctypes.windll.gdi32

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

_SMTO_ABORTIFHUNG = 0x0002
_WM_GETTEXT = 0x000D
_WM_GETTEXTLENGTH = 0x000E

# PrintWindow / GetDIBits
_PW_RENDERFULLCONTENT = 0x00000002
_DIB_RGB_COLORS = 0
_BI_RGB = 0

_MY_PID = os.getpid()

_EnumWindowsProc = ctypes.WINFUNCTYPE(
    ctypes.c_bool, ctypes.wintypes.HWND, ctypes.wintypes.LPARAM,
)


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize",          ctypes.wintypes.DWORD),
        ("biWidth",         ctypes.wintypes.LONG),
        ("biHeight",        ctypes.wintypes.LONG),
        ("biPlanes",        ctypes.wintypes.WORD),
        ("biBitCount",      ctypes.wintypes.WORD),
        ("biCompression",   ctypes.wintypes.DWORD),
        ("biSizeImage",     ctypes.wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.wintypes.LONG),
        ("biYPelsPerMeter", ctypes.wintypes.LONG),
        ("biClrUsed",       ctypes.wintypes.DWORD),
        ("biClrImportant",  ctypes.wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", ctypes.wintypes.DWORD * 3),
    ]


@dataclass
class WindowInfo:
    """野狐窗口的位置和尺寸。"""
    hwnd: int
    pid: int
    left: int
    top: int
    width: int
    height: int

    @property
    def center_x(self) -> int:
        return self.left + self.width // 2

    @property
    def center_y(self) -> int:
        return self.top + self.height // 2


# ---------------------------------------------------------------------------
# 内部辅助
# ---------------------------------------------------------------------------

def _get_window_title(hwnd: int) -> str:
    """SendMessageTimeout 取标题。100ms 内无响应返回空。"""
    result = ctypes.c_size_t(0)
    ret = _user32.SendMessageTimeoutW(
        hwnd, _WM_GETTEXTLENGTH, 0, 0,
        _SMTO_ABORTIFHUNG, 100, ctypes.byref(result),
    )
    if not ret or result.value == 0:
        return ""
    length = int(result.value)
    buf = ctypes.create_unicode_buffer(length + 2)
    _user32.SendMessageTimeoutW(
        hwnd, _WM_GETTEXT, length + 1, buf,
        _SMTO_ABORTIFHUNG, 100, ctypes.byref(ctypes.c_size_t(0)),
    )
    return buf.value


def _get_process_exe(pid: int) -> str:
    """取进程 exe 路径（小写）。失败返回空。"""
    handle = _kernel32.OpenProcess(
        _PROCESS_QUERY_LIMITED_INFORMATION, False, pid,
    )
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(260)
        size = ctypes.wintypes.DWORD(260)
        _kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return buf.value.lower()
    except Exception:
        return ""
    finally:
        _kernel32.CloseHandle(handle)


def _is_foxwq_window(hwnd: int, title: str) -> bool:
    """判窗口是否野狐围棋主窗口。

    优先用进程名（foxwq.exe），标题作辅助。野狐房间窗口标题是中文对局信息。
    """
    pid = get_window_pid(hwnd)
    exe_path = _get_process_exe(pid)
    exe_name = exe_path.split("\\")[-1] if exe_path else ""
    if "foxwq" in exe_name or exe_name == "foxgo.exe":
        return True
    return any(k in title for k in ("野狐围棋", "FoxWq"))


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------

def is_window_alive(hwnd: int) -> bool:
    """IsWindow 单 syscall 验 hwnd 有效。比 EnumWindows 快 100x。

    野狐切房间时主线程可能短暂 hang，SendMessageTimeoutW(ABORTIFHUNG, 100)
    会假阳性返回"不存在"；IsWindow 不依赖消息循环没这个问题。
    """
    if not hwnd:
        return False
    return bool(_user32.IsWindow(hwnd))


def get_window_pid(hwnd: int) -> int:
    """取窗口所属进程 PID。无效返回 0。"""
    if not hwnd:
        return 0
    pid = ctypes.wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def get_window_rect(hwnd: int) -> tuple[int, int, int, int] | None:
    """取窗口当前 (left, top, width, height)。无效返回 None。"""
    if not hwnd:
        return None
    try:
        rect = ctypes.wintypes.RECT()
        if not _user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return None
        w = rect.right - rect.left
        h = rect.bottom - rect.top
        if w <= 0 or h <= 0:
            return None
        return rect.left, rect.top, w, h
    except Exception:
        return None


def find_foxwq_window() -> WindowInfo | None:
    """枚举进程找野狐主窗口。多命中时返回面积最大的。"""
    found: list[WindowInfo] = []

    def _enum_cb(hwnd: int, _lparam: int) -> bool:
        if not _user32.IsWindowVisible(hwnd):
            return True
        try:
            pid = get_window_pid(hwnd)
            if pid == _MY_PID:
                return True
        except Exception:
            return True
        title = _get_window_title(hwnd)
        if not title or not _is_foxwq_window(hwnd, title):
            return True
        try:
            rect = ctypes.wintypes.RECT()
            _user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w > 400 and h > 400:
                found.append(WindowInfo(
                    hwnd=hwnd, pid=pid,
                    left=rect.left, top=rect.top,
                    width=w, height=h,
                ))
        except Exception:
            pass
        return True

    try:
        _user32.EnumWindows(_EnumWindowsProc(_enum_cb), 0)
    except Exception as e:
        log.error("EnumWindows 失败：%s", e)

    if not found:
        return None
    return max(found, key=lambda wi: wi.width * wi.height)


def find_foxwq_pid() -> int | None:
    """找野狐进程 PID。"""
    wi = find_foxwq_window()
    return wi.pid if wi else None


def force_foreground(hwnd: int) -> bool:
    """把窗口强制置前。用 AttachThreadInput 绕开前台锁定。"""
    curr_tid = _kernel32.GetCurrentThreadId()
    target_tid = _user32.GetWindowThreadProcessId(hwnd, None)

    attached = False
    if target_tid and target_tid != curr_tid:
        attached = bool(_user32.AttachThreadInput(curr_tid, target_tid, True))
    try:
        _user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        result = bool(_user32.SetForegroundWindow(hwnd))
    except Exception as e:
        log.warning("SetForegroundWindow 失败：%s", e)
        result = False
    finally:
        if attached:
            _user32.AttachThreadInput(curr_tid, target_tid, False)
    return result


def get_foreground_pid() -> int:
    """前台窗口的进程 PID。失败返回 0（保守：触发 is_foreground=False，不误判 board_lost）。"""
    hwnd = _user32.GetForegroundWindow()
    if not hwnd:
        return 0
    return get_window_pid(hwnd)


def capture_window_content(
    hwnd: int, width: int, height: int,
) -> np.ndarray | None:
    """PrintWindow 截窗口自身渲染（绕过覆盖窗口）。

    跟 mss 全屏截图不同：foxwq 上面盖了 CC 等也只返回 foxwq 自身画面。
    返回 BGRA numpy array (h, w, 4)；失败 None。
    """
    if width <= 0 or height <= 0:
        return None

    hWndDC = _user32.GetWindowDC(hwnd)
    if not hWndDC:
        log.warning("capture_window_content: GetWindowDC failed hwnd=%d", hwnd)
        return None

    hMemDC = _gdi32.CreateCompatibleDC(hWndDC)
    hBitmap = _gdi32.CreateCompatibleBitmap(hWndDC, width, height)
    hOldBitmap = _gdi32.SelectObject(hMemDC, hBitmap)
    try:
        _user32.PrintWindow(hwnd, hMemDC, _PW_RENDERFULLCONTENT)

        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # 负 = top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = _BI_RGB

        buf = (ctypes.c_byte * (width * height * 4))()
        lines = _gdi32.GetDIBits(
            hMemDC, hBitmap, 0, height,
            buf, ctypes.byref(bmi), _DIB_RGB_COLORS,
        )
        if lines == 0:
            log.warning("capture_window_content: GetDIBits returned 0")
            return None
        return np.frombuffer(buf, dtype=np.uint8).reshape(height, width, 4).copy()
    finally:
        _gdi32.SelectObject(hMemDC, hOldBitmap)
        _gdi32.DeleteObject(hBitmap)
        _gdi32.DeleteDC(hMemDC)
        _user32.ReleaseDC(hwnd, hWndDC)
