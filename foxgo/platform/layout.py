"""LayoutManager：sidebar 摆位 + 野狐窗口贴右排。

唯一入口 apply_layout()。两个时机：AppController.start 第 4 步 + F5/F6 重布局。
不在运行时轮询野狐位置（用户用 F6 显式触发）。
"""
from __future__ import annotations

import ctypes
import logging
from typing import TYPE_CHECKING

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication

from foxgo.core.constants import SIDEBAR_W
from foxgo.platform.win32_window import find_foxwq_window

if TYPE_CHECKING:
    from foxgo.ui.sidebar.sidebar import Sidebar

log = logging.getLogger(__name__)

_SWP_NOZORDER = 0x0004
_SWP_NOACTIVATE = 0x0010


class LayoutManager:
    """sidebar 摆位 + 野狐窗口位置。不继承 QObject（无信号需求）。"""

    def __init__(self, sidebar: "Sidebar") -> None:
        self._sidebar = sidebar
        self._dpi_scale: float | None = None

    def apply_layout(self) -> None:
        """统一入口：sidebar 贴左 + 野狐贴右。

        找不到野狐 → sidebar 照常摆。
        """
        log.info("[layout] apply_layout 开始")

        foxwq = find_foxwq_window()
        if foxwq is None:
            log.warning("[layout] 未找到野狐窗口，仅摆 sidebar")
            target_screen = QApplication.primaryScreen()
        else:
            target_screen = QApplication.screenAt(
                QPoint(foxwq.center_x, foxwq.center_y),
            ) or QApplication.primaryScreen()

        if self._dpi_scale is None:
            self._dpi_scale = target_screen.devicePixelRatio()
            log.info("[layout] DPI scale = %f", self._dpi_scale)

        screen_geom = target_screen.geometry()
        avail_geom = target_screen.availableGeometry()
        sb_left = avail_geom.left()
        sb_top = avail_geom.top()
        sb_w = SIDEBAR_W
        sb_h = avail_geom.height()
        self._sidebar.setGeometry(sb_left, sb_top, sb_w, sb_h)
        log.info(
            "[layout] sidebar geom=(%d,%d,%d,%d) screen=%dx%d avail=%dx%d",
            sb_left, sb_top, sb_w, sb_h,
            screen_geom.width(), screen_geom.height(),
            avail_geom.width(), avail_geom.height(),
        )

        if foxwq is not None:
            self._resize_foxwq(
                foxwq.hwnd, sb_left, sb_top, sb_w, sb_h,
                screen_geom.width(),
            )

        log.info("[layout] apply_layout 完成")

    def _resize_foxwq(
        self,
        hwnd: int,
        sb_left: int, sb_top: int, sb_w: int, sb_h: int,
        screen_w: int,
    ) -> None:
        """野狐贴到 sidebar 右侧。SetWindowPos 要物理像素。"""
        scale = self._dpi_scale or 1.0
        new_left = sb_left + sb_w
        new_top = sb_top
        new_width = screen_w - sb_w
        new_height = sb_h
        log.info(
            "[layout] SetWindowPos logical=(%d,%d,%d,%d) → physical scale=%g",
            new_left, new_top, new_width, new_height, scale,
        )
        try:
            ctypes.windll.user32.SetWindowPos(
                hwnd, 0,
                round(new_left * scale),
                round(new_top * scale),
                round(new_width * scale),
                round(new_height * scale),
                _SWP_NOZORDER | _SWP_NOACTIVATE,
            )
        except Exception as e:
            log.error("[layout] SetWindowPos 失败: %s", e)
