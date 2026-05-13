"""键盘过滤器和全局热键。

KeyFilter        Qt eventFilter，拦截 Esc 触发 sidebar.close()
GlobalHotkeyFilter Win32 RegisterHotKey，F2/F5/F6 全局触发

GlobalHotkeyFilter 在独立线程跑 Win32 GetMessage 消息循环，
回调通过 QTimer.singleShot 投递到主线程执行。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import threading
from typing import TYPE_CHECKING

from PyQt6.QtCore import QEvent, QObject, Qt, QTimer

if TYPE_CHECKING:
    from foxgo.app.controller import AppController
    from foxgo.ui.sidebar.sidebar import Sidebar

log = logging.getLogger(__name__)


class KeyFilter(QObject):
    """Qt eventFilter：sidebar 获焦时按 Esc → close()。"""

    def __init__(self, sidebar: "Sidebar", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._sidebar = sidebar

    def eventFilter(self, _obj: QObject, event: QEvent) -> bool:
        if (event.type() == QEvent.Type.KeyPress
                and event.key() == Qt.Key.Key_Escape):
            self._sidebar.close()   # → closeEvent → 旅程 5
            return True
        return False


class GlobalHotkeyFilter(QObject):
    """Win32 RegisterHotKey 全局热键。F2/F5/F6 任何焦点下都触发。"""

    _HK_F2 = 1
    _HK_F5 = 3
    _HK_F6 = 4

    def __init__(
        self, controller: "AppController", parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._controller = controller
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self._running: bool = False

    def setup(self) -> None:
        self._running = True
        self._thread = threading.Thread(
            target=self._hotkey_loop, daemon=True, name="hotkey-loop",
        )
        self._thread.start()

    def teardown(self) -> None:
        self._running = False
        try:
            # 投递 WM_QUIT 到消息循环
            ctypes.windll.user32.PostThreadMessageW(
                self._thread_id, 0x0012, 0, 0,   # WM_QUIT
            )
        except Exception:
            pass

    def _hotkey_loop(self) -> None:
        """后台线程：Win32 GetMessage 消息循环。"""
        # VK 常量（无 pywin32 时也能用）
        vk_map = {
            self._HK_F2: 0x71,   # VK_F2
            self._HK_F5: 0x74,   # VK_F5
            self._HK_F6: 0x75,   # VK_F6
        }

        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()

        registered: list[int] = []
        for hk_id, vk in vk_map.items():
            if ctypes.windll.user32.RegisterHotKey(None, hk_id, 0, vk):
                registered.append(hk_id)
            else:
                log.warning("[hotkey] RegisterHotKey id=%d vk=%d failed", hk_id, vk)

        log.info("[hotkey] 已注册 %d 个热键", len(registered))

        msg = ctypes.wintypes.MSG()
        WM_HOTKEY = 0x0312
        while self._running:
            ret = ctypes.windll.user32.GetMessageW(
                ctypes.byref(msg), None, 0, 0,
            )
            if ret <= 0:
                break
            if msg.message == WM_HOTKEY:
                self._dispatch(msg.wParam)

        for hk_id in registered:
            ctypes.windll.user32.UnregisterHotKey(None, hk_id)
        log.info("[hotkey] loop exit")

    def _dispatch(self, hk_id: int) -> None:
        """投递到主线程。"""
        sidebar = self._controller.sidebar
        if sidebar is None:
            return
        if hk_id == self._HK_F2:
            QTimer.singleShot(0, sidebar.cycle_f2)
        elif hk_id in (self._HK_F5, self._HK_F6):
            QTimer.singleShot(0, lambda: sidebar.layout_relayout_requested.emit())
