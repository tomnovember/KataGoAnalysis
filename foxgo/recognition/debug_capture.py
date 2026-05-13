"""调试截图：把抓到的野狐窗口图存盘供事后分析。

用户报识别错时，去 debug/ 目录看最新的 png 给开发者看。

文件名编码定位结果：
  locate_153012_OK_o400_240_cs40.png
  locate_153013_FAIL.png
  recog_153020_o400_240_cs40.png
"""
from __future__ import annotations

import datetime
import logging
from typing import Optional

import cv2
import numpy as np

from foxgo.core.types import BoardParams
from foxgo.paths import debug_dir

log = logging.getLogger(__name__)

# debug 目录：dev 模式 = 项目根 debug/；打包模式 = exe 同级 debug/
_DEBUG_DIR = debug_dir()
_KEEP_RECENT = 30   # 只保留最近 N 张


def save_capture(
    img: np.ndarray, params: Optional[BoardParams], reason: str,
) -> None:
    """存一张截图到 debug/，自动清理旧文件。失败静默。"""
    try:
        _DEBUG_DIR.mkdir(exist_ok=True)
        ts = datetime.datetime.now().strftime("%H%M%S")
        if params is None:
            fname = f"{reason}_{ts}_FAIL.png"
        else:
            fname = (
                f"{reason}_{ts}_o{params.origin_x}_{params.origin_y}"
                f"_cs{int(round(params.cell_size))}.png"
            )
        cv2.imwrite(str(_DEBUG_DIR / fname), img)
        _cleanup_old()
    except Exception as e:
        log.warning("[debug] 保存截图失败: %s", e)


def _cleanup_old() -> None:
    """保留最近 _KEEP_RECENT 张 png，删旧的。"""
    try:
        files = [f for f in _DEBUG_DIR.iterdir() if f.suffix == ".png"]
        files.sort(key=lambda f: f.stat().st_mtime, reverse=True)
        for f in files[_KEEP_RECENT:]:
            try:
                f.unlink()
            except OSError:
                pass
    except OSError:
        pass
