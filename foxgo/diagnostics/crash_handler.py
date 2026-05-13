"""sys.excepthook 兜底 + atexit 清理。

防御未捕获异常导致 KataGo 子进程残留 GPU 占用。

三层弹窗降级：
  1. PyQt6 QMessageBox（QApplication 在线时）
  2. Win32 MessageBoxW
  3. 写日志文件 %LOCALAPPDATA%/foxgo/logs/crash-...txt（最后兜底）

使用：
  1. main.py 早期 install_crash_handler()
  2. AppController 创建完 katago_engine / play_engine 后调
     set_engine_refs(analysis_engine, play_engine_getter)
     —— play_engine_getter 是个 callable，懒拿对弈 engine（避免 controller
     在 enter_play_mode 前 None）
"""
from __future__ import annotations

import atexit
import ctypes
import logging
import os
import sys
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Optional

log = logging.getLogger(__name__)

_analysis_engine: Any | None = None
_play_engine_getter: Optional[Callable[[], Any | None]] = None


def install_crash_handler() -> None:
    """安装 excepthook + atexit。幂等。"""
    sys.excepthook = _handle_uncaught
    atexit.register(_atexit_cleanup)
    log.info("crash handler 已安装")


def set_engine_refs(
    analysis_engine: Any,
    play_engine_getter: Callable[[], Any | None],
) -> None:
    """注入 engine 引用，崩溃路径据此 kill_immediately。

    analysis_engine：直接传 KatagoEngine 实例。
    play_engine_getter：callable，返回当前 PlayEngine 或 None（懒求值，因为对弈 engine 懒加载）。
    """
    global _analysis_engine, _play_engine_getter
    _analysis_engine = analysis_engine
    _play_engine_getter = play_engine_getter


def _kill_all_engines() -> None:
    """同时杀分析 + 对弈两路 katago，确保 GPU 释放。"""
    if _analysis_engine is not None:
        try:
            _analysis_engine.kill_immediately()
        except Exception:
            pass
    if _play_engine_getter is not None:
        try:
            play = _play_engine_getter()
            if play is not None:
                play.kill_immediately()
        except Exception:
            pass


def _atexit_cleanup() -> None:
    """正常退出兜底（aboutToQuit 走完后还会进 atexit）。"""
    _kill_all_engines()


def _handle_uncaught(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_tb: Any,
) -> None:
    """未捕获异常入口。"""
    log.error("未捕获异常", exc_info=(exc_type, exc_value, exc_tb))
    _kill_all_engines()
    _show_crash_dialog(exc_type, exc_value, exc_tb)
    sys.exit(1)


def _show_crash_dialog(
    exc_type: type[BaseException],
    exc_value: BaseException,
    exc_tb: Any,
) -> None:
    """三层降级弹窗。"""
    title = "FoxGo 崩溃"
    body = f"{exc_type.__name__}: {exc_value}"
    full = f"FoxGo 崩溃\n\n{body}"

    # 第一层：QMessageBox
    try:
        from PyQt6.QtWidgets import QApplication, QMessageBox
        if QApplication.instance() is not None:
            QMessageBox.critical(None, title, body)
            return
    except Exception:
        pass

    # 第二层：Win32 MessageBoxW（MB_OK | MB_ICONERROR = 0x10）
    try:
        ctypes.windll.user32.MessageBoxW(0, full, title, 0x10)
        return
    except Exception:
        pass

    # 第三层：写崩溃 dump 文件
    try:
        log_dir = Path(os.environ.get("LOCALAPPDATA", "")) / "foxgo" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d-%H%M%S")
        dump_path = log_dir / f"crash-{ts}.txt"
        dump_path.write_text(
            f"{full}\n\n" + "".join(traceback.format_exception(
                exc_type, exc_value, exc_tb,
            )),
            encoding="utf-8",
        )
        # 顺便往 stderr 写一份
        print(f"{full}\n崩溃详情写入：{dump_path}", file=sys.stderr, flush=True)
    except Exception:
        print(full, file=sys.stderr, flush=True)
