"""用户配置：%APPDATA%/foxgo/settings.json 读写。

字段：
  katago_dir          KataGo 目录（含 katago.exe / default_gtp.cfg）
  katago_network      network 文件名（默认在 katago_dir 下；可绝对路径）
  foxwq_exe           野狐 exe 全路径（可选，工具检测不到时弹窗用）
  katago_num_threads  benchmark 测出的最优线程数（写到 KataGo override）
  katago_benchmark_vps benchmark 测出的 visits/秒（剩余时间估算用）
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import asdict, dataclass

log = logging.getLogger(__name__)


@dataclass
class UserSettings:
    katago_dir: str = ""
    katago_network: str = ""
    foxwq_exe: str = ""
    katago_num_threads: int = 32
    katago_benchmark_vps: int = 372
    sidebar_theme: str = "dark"   # 侧栏主题："dark" / "light"
    play_theme: str = "light"     # 对弈窗主题："dark" / "light"


def settings_path() -> str:
    """settings.json 全路径。"""
    appdata = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(appdata, "foxgo", "settings.json")


def load_settings() -> UserSettings:
    """读 settings.json。不存在 → 写一份默认值并返回。

    损坏 / 缺字段 → 缺啥用 dataclass 默认补啥。
    """
    path = settings_path()
    defaults = UserSettings()

    if not os.path.isfile(path):
        try:
            save_settings(defaults)
            log.info("[settings] 首次启动，创建 %s", path)
        except Exception as e:
            log.warning("[settings] 创建失败（用默认值）: %s", e)
        return defaults

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        merged = asdict(defaults)
        merged.update({k: v for k, v in data.items() if k in merged})
        return UserSettings(**merged)
    except Exception as e:
        log.warning("[settings] 读取失败（用默认值）: %s", e)
        return defaults


def save_settings(s: UserSettings) -> None:
    """写 settings.json。父目录自动创建。"""
    path = settings_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(asdict(s), f, indent=2, ensure_ascii=False)
    log.info("[settings] 写入 %s", path)


def detect_foxwq_exe() -> str:
    """从运行中的野狐进程取 exe 路径。找不到返回空串。"""
    try:
        import psutil
        for p in psutil.process_iter(["name", "exe"]):
            name = (p.info.get("name") or "").lower()
            if name in ("foxwq.exe", "foxwq"):
                return p.info.get("exe") or ""
    except Exception as e:
        log.debug("[settings] detect_foxwq_exe 失败: %s", e)
    return ""


# ---------------------------------------------------------------------------
# 派生路径（按当前 settings 算 KataGo 各文件的绝对路径）
# ---------------------------------------------------------------------------

@dataclass
class KatagoPaths:
    """从 UserSettings 派生的 KataGo 可执行 / 模型 / 配置文件路径。"""
    exe: str
    model: str
    config: str

    @classmethod
    def from_settings(cls, s: UserSettings) -> "KatagoPaths":
        exe = os.path.join(s.katago_dir, "katago.exe") if s.katago_dir else ""
        # network：绝对路径直接用，否则视作 katago_dir 下的相对文件名
        if s.katago_network and os.path.isabs(s.katago_network):
            model = s.katago_network
        elif s.katago_network and s.katago_dir:
            model = os.path.join(s.katago_dir, s.katago_network)
        else:
            model = ""
        config = (
            os.path.join(s.katago_dir, "default_gtp.cfg")
            if s.katago_dir else ""
        )
        return cls(exe=exe, model=model, config=config)
