"""启动检查 + 系统信息收集。

无 Qt 依赖。SettingsDialog 用 collect_system_info() 显示摘要。
"""
from __future__ import annotations

import os
import platform
import re
from dataclasses import dataclass
from typing import Optional

from foxgo.config.user_settings import KatagoPaths, UserSettings, load_settings


DOWNLOAD_LINKS = {
    "KataGo": "https://github.com/lightvector/KataGo/releases/latest",
    "Network": "https://katagotraining.org/networks/",
}


@dataclass
class MissingResource:
    name: str
    path: str
    download_hint: str


def check_paths(paths: KatagoPaths) -> list[MissingResource]:
    """检查 KataGo 关键文件。返回缺失列表（空 = 全 OK）。"""
    missing: list[MissingResource] = []
    if not paths.exe or not os.path.exists(paths.exe):
        missing.append(MissingResource(
            "KataGo 可执行", paths.exe or "(未配置)",
            DOWNLOAD_LINKS["KataGo"],
        ))
    if not paths.model or not os.path.exists(paths.model):
        missing.append(MissingResource(
            "KataGo 模型", paths.model or "(未配置)",
            DOWNLOAD_LINKS["Network"],
        ))
    if not paths.config or not os.path.exists(paths.config):
        missing.append(MissingResource(
            "KataGo 配置", paths.config or "(未配置)",
            DOWNLOAD_LINKS["KataGo"],
        ))
    return missing


@dataclass
class SystemInfo:
    """启动诊断显示的系统信息。"""
    katago_exe: str
    katago_exe_exists: bool
    katago_model: str
    katago_model_exists: bool
    katago_model_size_mb: float
    katago_config: str
    katago_config_exists: bool
    num_threads: int
    benchmark_vps: int
    cpu_count: int
    platform: str
    benchmark_command: str


def collect_system_info(
    settings: Optional[UserSettings] = None,
) -> SystemInfo:
    """收集系统 + KataGo 配置摘要。"""
    s = settings or load_settings()
    paths = KatagoPaths.from_settings(s)

    model_size = 0.0
    if os.path.exists(paths.model):
        model_size = os.path.getsize(paths.model) / (1024 ** 2)

    bench_cmd = (
        f'"{paths.exe}" benchmark '
        f'-model "{paths.model}" '
        f'-config "{paths.config}" '
        f'-t 8,12,16,20,24,32'
    )

    return SystemInfo(
        katago_exe=paths.exe,
        katago_exe_exists=os.path.exists(paths.exe),
        katago_model=paths.model,
        katago_model_exists=os.path.exists(paths.model),
        katago_model_size_mb=model_size,
        katago_config=paths.config,
        katago_config_exists=os.path.exists(paths.config),
        num_threads=s.katago_num_threads,
        benchmark_vps=s.katago_benchmark_vps,
        cpu_count=os.cpu_count() or 1,
        platform=f"{platform.system()} {platform.release()}",
        benchmark_command=bench_cmd,
    )


_BENCHMARK_LINE_RE = re.compile(
    r"[Tt]hreads?\s*=\s*(\d+).*?"
    r"[Vv]isits?\s*/\s*s(?:ec|econd)?\s*=\s*([\d.]+)",
)


def parse_benchmark_output(text: str) -> list[tuple[int, float]]:
    """解析 katago benchmark 输出。返回 [(threads, vps), ...]。"""
    results: list[tuple[int, float]] = []
    for line in text.splitlines():
        m = _BENCHMARK_LINE_RE.search(line)
        if m:
            try:
                results.append((int(m.group(1)), float(m.group(2))))
            except ValueError:
                pass
    return results


def find_optimal_threads(
    results: list[tuple[int, float]],
) -> Optional[tuple[int, float]]:
    """选 vps 最大的 (threads, vps)。"""
    if not results:
        return None
    return max(results, key=lambda x: x[1])
