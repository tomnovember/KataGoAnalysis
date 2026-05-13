"""路径辅助：在源码运行 / PyInstaller 打包两种模式下都返回正确路径。

PyInstaller 打包后 `__file__` 会指向解压目录，跟开发时不一样。
所有依赖资源文件位置的模块统一走这里，避免散落各处用 `__file__.parent.parent.parent`。

约定：
  resources/         打包时跟着 exe 走（add-data），运行时通过 sys._MEIPASS 找
  debug/             用户可见的运行时输出，固定写到 exe 所在目录（onedir）
                     或源码项目根（dev）
"""
from __future__ import annotations

import sys
from pathlib import Path


def _is_frozen() -> bool:
    """是否是 PyInstaller 打包后的运行环境。"""
    return hasattr(sys, "_MEIPASS")


def resources_dir() -> Path:
    """resources/ 根目录。

    打包时：sys._MEIPASS/foxgo/resources（spec 文件用 add-data 把它们放这里）
    开发时：源码里的 foxgo/resources（本文件上一级的 resources）
    """
    if _is_frozen():
        return Path(sys._MEIPASS) / "foxgo" / "resources"
    return Path(__file__).resolve().parent / "resources"


def ocr_templates_dir() -> Path:
    """OCR 数字模板 + 提子模板目录。"""
    return resources_dir() / "ocr_templates"


def debug_dir() -> Path:
    """运行时调试截图输出目录。

    打包时：跟 exe 同级（用户能直接找到）
    开发时：项目根（foxgo 上一级）的 debug/
    """
    if _is_frozen():
        return Path(sys.executable).resolve().parent / "debug"
    return Path(__file__).resolve().parent.parent / "debug"
