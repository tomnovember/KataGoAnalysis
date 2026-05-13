"""logging 初始化。

日志：%LOCALAPPDATA%/foxgo/logs/foxgo-YYYYMMDD.log，按天文件。
StreamHandler 始终添加（开发时 terminal 可见）。

三层降级：
  1. %LOCALAPPDATA%/foxgo/logs/
  2. %TEMP%/
  3. 仅 stderr
"""
from __future__ import annotations

import logging
import os
from datetime import datetime
from pathlib import Path

_initialized = False


def setup_logging(level: int = logging.INFO) -> None:
    """初始化全局 logging。幂等。"""
    global _initialized
    if _initialized:
        return
    _initialized = True

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)-8s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    date_str = datetime.now().strftime("%Y%m%d")
    handlers: list[logging.Handler] = []

    log_path = _try_make_log_path(
        Path(os.environ.get("LOCALAPPDATA", "")) / "foxgo" / "logs",
        date_str,
    )
    if log_path is None:
        log_path = _try_make_log_path(
            Path(os.environ.get("TEMP", os.getcwd())),
            date_str,
        )

    if log_path is not None:
        fh = logging.FileHandler(log_path, encoding="utf-8")
        fh.setFormatter(fmt)
        handlers.append(fh)

    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    handlers.append(sh)

    logging.basicConfig(level=level, handlers=handlers)

    log = logging.getLogger(__name__)
    if log_path:
        log.info("logging 初始化完成，日志文件：%s", log_path)
    else:
        log.warning("无法创建日志文件，仅输出到 stderr")


def _try_make_log_path(directory: Path, date_str: str) -> Path | None:
    """尝试创建可写日志文件路径，失败返回 None。"""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"foxgo-{date_str}.log"
        path.touch(exist_ok=True)
        return path
    except Exception:
        return None
