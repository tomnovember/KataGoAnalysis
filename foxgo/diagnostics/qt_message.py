"""Qt 内部消息接管到 Python logging。

防止 Qt warning/critical/fatal 打到 stderr 被忽略。
"""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)


def install_qt_message_handler() -> None:
    """安装 Qt 消息处理器，把 Qt 日志写入 Python logging。"""
    from PyQt6.QtCore import QtMsgType, qInstallMessageHandler

    def _handler(msg_type: QtMsgType, _context, message: str) -> None:
        if msg_type == QtMsgType.QtDebugMsg:
            log.debug("Qt: %s", message)
        elif msg_type == QtMsgType.QtInfoMsg:
            log.info("Qt: %s", message)
        elif msg_type == QtMsgType.QtWarningMsg:
            log.warning("Qt: %s", message)
        elif msg_type == QtMsgType.QtCriticalMsg:
            log.error("Qt: %s", message)
        elif msg_type == QtMsgType.QtFatalMsg:
            log.critical("Qt: %s", message)

    qInstallMessageHandler(_handler)
    log.info("Qt message handler 已安装")
