"""FoxGo v2 进程入口。

12 步顺序严格不可调换：
  1.  SetProcessDpiAwareness（MUST 在任何 PyQt6 import 之前）
  1b. 单实例检测（在 logging / Qt 之前最早做）
  1c. 清理残留 katago.exe（首次启动残留，使用 /IM 安全因为本进程还没启 katago）
  2.  logging_setup
  3.  crash_handler.install_crash_handler
  4.  qt_message_handler
  5.  QApplication 创建
  5b. 启动时资源检查（缺失 → SettingsDialog 引导后退出等重启）
  6.  AppController 创建
  7.  KeyFilter / GlobalHotkeyFilter
  8.  SIGINT handler
  9.  controller.start()
  10. set_engine_refs（让 crash_handler 持有 engine 引用，未捕获异常路径杀 GPU）
  11. app.aboutToQuit 回调
  12. app.exec()
"""

# ============================================================
# 1. SetProcessDpiAwareness（MUST 在所有 PyQt6 import 之前）
# ============================================================
import ctypes
import sys

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PER_MONITOR_DPI_AWARE
except Exception as _e:
    print(f"SetProcessDpiAwareness failed: {_e}", file=sys.stderr)

# ============================================================
# 1b. 单实例检测
# ============================================================
from foxgo.platform.single_instance import (
    acquire_single_instance_lock,
    kill_existing_instance,
    release_single_instance_lock,
)

if not acquire_single_instance_lock():
    MB_YESNO = 0x4
    MB_ICONQUESTION = 0x20
    IDYES = 6
    rv = ctypes.windll.user32.MessageBoxW(
        0,
        "已有 FoxGo 实例在运行。是否结束它并启动本次？",
        "FoxGo",
        MB_YESNO | MB_ICONQUESTION,
    )
    if rv != IDYES:
        sys.exit(0)
    kill_existing_instance()
    import time as _time
    _time.sleep(0.8)
    if not acquire_single_instance_lock():
        ctypes.windll.user32.MessageBoxW(
            0,
            "无法获取单实例锁，请手动结束 FoxGo 进程后重试。",
            "FoxGo", 0,
        )
        sys.exit(1)

# ============================================================
# 1c. 清理残留 katago.exe
# 仅在 main 启动阶段做：本进程还没启 KataGo，/IM 不会误杀自己的；
# 系统里其他用户跑的 katago（Lizzie 等）会被一起清掉——这是已知行为。
# ============================================================
import subprocess as _subprocess

try:
    _result = _subprocess.run(
        ["taskkill", "/F", "/IM", "katago.exe", "/T"],
        capture_output=True, text=True, timeout=5,
        creationflags=_subprocess.CREATE_NO_WINDOW,
    )
    if _result.returncode == 0:
        print(
            f"[main] 清理残留 katago.exe: {_result.stdout.strip()}",
            file=sys.stderr,
        )
except Exception as _e:
    print(f"[main] 清理残留 katago.exe 失败: {_e}", file=sys.stderr)

# ============================================================
# 2. logging_setup
# ============================================================
from foxgo.diagnostics.logging_setup import setup_logging

setup_logging()

import logging
log = logging.getLogger(__name__)
log.info("[main] FoxGo v2 starting")

# ============================================================
# 3. crash_handler
# ============================================================
from foxgo.diagnostics.crash_handler import (
    install_crash_handler, set_engine_refs,
)

install_crash_handler()

# ============================================================
# 4. qt_message_handler
# ============================================================
from foxgo.diagnostics.qt_message import install_qt_message_handler

install_qt_message_handler()

# ============================================================
# 5. QApplication 创建
# ============================================================
from PyQt6.QtWidgets import QApplication, QMessageBox

app = QApplication(sys.argv)
app.setApplicationName("FoxGo")

# 全局 tooltip 固定深色（顶层弹窗，须设在 application 级）。sidebar 深 + 对弈浅
# 共存时，深色 tooltip 在两种背景上都清晰，故固定不随窗口主题切换。
from foxgo.ui.theme import theme_hex
_tt = theme_hex("dark")
app.setStyleSheet(
    f"QToolTip {{ background: {_tt['btn_normal']}; color: {_tt['fg']};"
    f" border: 1px solid {_tt['btn_sep']}; padding: 4px; }}"
)

# ============================================================
# 5b. 启动时资源检查
# ============================================================
from foxgo.config.setup_check import check_paths
from foxgo.config.user_settings import KatagoPaths, load_settings

_user_settings = load_settings()

# 侧栏主题按用户设置应用（对弈窗主题独立，在对弈窗内部初始化）
from foxgo.ui.theme import apply_theme
apply_theme(_user_settings.sidebar_theme)
_paths = KatagoPaths.from_settings(_user_settings)
_missing = check_paths(_paths)
if _missing:
    from foxgo.ui.settings_dialog import SettingsDialog
    missing_names = "、".join(r.name for r in _missing)
    QMessageBox.information(
        None, "FoxGo 首次启动",
        f"检测到以下资源未配置：\n  {missing_names}\n\n"
        "接下来打开 [设置] 对话框：\n"
        "  1. 用 [下载 KataGo] / [下载 Network] 获取文件\n"
        "  2. 用 [浏览…] 选择正确路径\n"
        "  3. 点 [保存配置]\n\n"
        "保存后需重启 FoxGo 生效。",
    )
    dlg = SettingsDialog()
    dlg.exec()
    QMessageBox.information(
        None, "请重启 FoxGo",
        "配置保存后请重启 FoxGo 生效。如果未保存，下次启动会再次弹此向导。",
    )
    log.info("[main] 首次启动配置完成，退出等待重启")
    sys.exit(0)

# ============================================================
# 6. AppController 创建
# ============================================================
from foxgo.app.controller import AppController

controller = AppController(app, _user_settings)

# ============================================================
# 7. KeyFilter / GlobalHotkeyFilter（在 start() 之后才有 sidebar）
# ============================================================
from foxgo.platform.hotkeys import GlobalHotkeyFilter, KeyFilter

_hotkey_filter: GlobalHotkeyFilter | None = None

# ============================================================
# 8. SIGINT handler
# ============================================================
import signal as _signal


def _sigint_handler(_signum, _frame) -> None:
    log.info("[main] SIGINT received, shutting down")
    QApplication.instance().quit()


_signal.signal(_signal.SIGINT, _sigint_handler)

# ============================================================
# 9. controller.start()
# ============================================================
controller.start()

# 安装 KeyFilter（sidebar 现在已存在）
_key_filter = KeyFilter(controller.sidebar)
app.installEventFilter(_key_filter)

_hotkey_filter = GlobalHotkeyFilter(controller)
_hotkey_filter.setup()

# ============================================================
# 10. set_engine_refs — 让 crash_handler 持有 engine 引用
#     未捕获异常 / atexit 路径据此 kill GPU，闭环 ^P5 防御
# ============================================================
set_engine_refs(
    analysis_engine=controller.katago_engine,
    play_engine_getter=lambda: controller.play_engine,
)

# ============================================================
# 11. app.aboutToQuit
# ============================================================

def on_quit() -> None:
    """退出兜底清理（旅程 5）。

    覆盖三种 GPU 占用源：分析 engine + 对弈 engine + hotkey 注册。
    SIGINT 直接 quit 时 sidebar.closeEvent → shutdown 不一定走，本兜底必跑。
    """
    try:
        if controller.katago_engine is not None:
            controller.katago_engine.kill_immediately()
    except Exception:
        pass
    try:
        if controller.play_engine is not None:
            controller.play_engine.kill_immediately()
    except Exception:
        pass
    try:
        if _hotkey_filter is not None:
            _hotkey_filter.teardown()
    except Exception:
        pass
    try:
        release_single_instance_lock()
    except Exception:
        pass


app.aboutToQuit.connect(on_quit)

# ============================================================
# 12. app.exec()
# ============================================================
sys.exit(app.exec())
