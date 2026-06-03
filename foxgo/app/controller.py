"""AppController：顶层中央控制器。

持有所有子模块引用、串联所有信号、维护 Phase 生命周期、处理 KataGo 崩溃恢复、
处理退出清理。

信号连接拓扑见 DESIGN.md §3。所有 pipeline 后台线程 / KataGo 后台线程 emit
的信号到 Qt UI 槽都显式 QueuedConnection。
"""
from __future__ import annotations

import logging
import os
import subprocess
from typing import Optional

from PyQt6.QtCore import QObject, Qt, QTimer, pyqtSignal, pyqtSlot
from PyQt6.QtWidgets import QApplication, QMessageBox

from foxgo.config.user_settings import KatagoPaths, UserSettings, save_settings
from foxgo.core.constants import (
    ANALYSIS_OVERRIDE_TEMPLATE, KATAGO_RESTART_MAX, KATAGO_STABLE_TIMER_MS,
    PIPELINE_WAIT_MS, PLAY_OVERRIDE_TEMPLATE,
)
from foxgo.core.types import AppMode, KatagoState, Phase
from foxgo.engine.analysis import AnalysisEngine
from foxgo.engine.play import PlayEngine
from foxgo.engine.scheduler import AnalysisScheduler
from foxgo.platform.layout import LayoutManager
from foxgo.platform.win32_window import find_foxwq_window
from foxgo.recognition.worker import PipelineWorker
from foxgo.ui.play.controller import PlayController
from foxgo.ui.play.window import PlayWindow
from foxgo.ui.sidebar import Sidebar
from foxgo.ui.theme import apply_theme, current_theme

log = logging.getLogger(__name__)


class AppController(QObject):
    """唯一知道全局的模块。"""

    phase_changed = pyqtSignal(object)   # Phase

    def __init__(
        self,
        app: QApplication,
        user_settings: UserSettings,
        parent: Optional[QObject] = None,
    ) -> None:
        super().__init__(parent)
        self._app = app
        self._user_settings = user_settings
        self._katago_paths = KatagoPaths.from_settings(user_settings)

        # ------ 子模块（start() 内创建）------
        self.katago_engine: AnalysisEngine | None = None
        self.pipeline_worker: PipelineWorker | None = None
        self.analysis_scheduler: AnalysisScheduler | None = None
        self.layout_manager: LayoutManager | None = None
        self.sidebar: Sidebar | None = None

        # ------ 对弈三层（懒加载）------
        self.play_engine: PlayEngine | None = None
        self.play_controller: PlayController | None = None
        self.play_window: PlayWindow | None = None

        # ------ 生命周期 ------
        self._current_phase: Phase = Phase.STARTING

        # ------ 崩溃恢复 ------
        self._katago_restart_count: int = 0
        self._katago_stable_timer = QTimer(self)
        self._katago_stable_timer.setSingleShot(True)
        self._katago_stable_timer.setInterval(KATAGO_STABLE_TIMER_MS)
        self._katago_stable_timer.timeout.connect(self._on_katago_stable)
        self._pending_board_during_recovery: tuple | None = None

        # ------ 启动野狐后的轮询 ------
        self._foxwq_wait_count: int = 0
        self._foxwq_wait_timer: QTimer | None = None

        # ------ shutdown 幂等 ------
        self._shutdown_called: bool = False

    # ------------------------------------------------------------------
    # 公开方法
    # ------------------------------------------------------------------

    def start(self) -> None:
        """启动整个工具。同步顺序：创建 → wire → show → 布局 → 启动后台线程。"""
        log.info("[controller] start() begin")

        # 1. 创建分析 engine
        analysis_override = ANALYSIS_OVERRIDE_TEMPLATE.format(
            threads=self._user_settings.katago_num_threads,
        )
        self.katago_engine = AnalysisEngine(
            exe=self._katago_paths.exe,
            model=self._katago_paths.model,
            config=self._katago_paths.config,
            override=analysis_override,
            parent=self,
        )

        # 2. 创建其他子模块
        self.pipeline_worker = PipelineWorker(self)
        self.analysis_scheduler = AnalysisScheduler(self.katago_engine, self)
        self.sidebar = Sidebar(self.katago_engine, self)
        self.layout_manager = LayoutManager(self.sidebar)

        # 3. 串信号
        self._wire_signals()

        # 4. show UI
        self.sidebar.show()

        # 5. 布局
        try:
            self.layout_manager.apply_layout()
        except Exception as e:
            log.error("[controller] apply_layout 失败: %s", e)

        # 6. 启动 pipeline 后台线程
        self.pipeline_worker.start()

        # 7. 启动 katago 子进程
        self.katago_engine.start()

        # 8. 进 RUNNING
        self._set_phase(Phase.RUNNING)
        log.info("[controller] start() done → RUNNING")

    def shutdown(self) -> None:
        """退出清理，幂等。"""
        if self._shutdown_called:
            return
        self._shutdown_called = True

        log.info("[controller] shutdown() begin")
        self._set_phase(Phase.SHUTTING_DOWN)

        # 对弈层先关（独立子进程释放 GPU）
        try:
            self._teardown_play()
        except Exception as e:
            log.error("[controller] play teardown 失败: %s", e)

        # 分析引擎 kill（GPU 兜底）
        try:
            if self.katago_engine is not None:
                self.katago_engine.kill_immediately()
        except Exception as e:
            log.error("[controller] kill_immediately 失败: %s", e)

        # pipeline stop + wait
        try:
            if self.pipeline_worker is not None:
                self.pipeline_worker.stop()
                if not self.pipeline_worker.wait(PIPELINE_WAIT_MS):
                    log.warning("[controller] pipeline 超时，强制 terminate")
                    self.pipeline_worker.terminate()
        except Exception as e:
            log.error("[controller] pipeline stop 失败: %s", e)

        try:
            QApplication.quit()
        except Exception as e:
            log.error("[controller] QApplication.quit 失败: %s", e)

        log.info("[controller] shutdown() done")

    # ------------------------------------------------------------------
    # 信号串联（所有后台→主线程 emit 显式 QueuedConnection）
    # ------------------------------------------------------------------

    def _wire_signals(self) -> None:
        """串联所有信号。详细拓扑见 DESIGN.md §3。"""
        QC = Qt.ConnectionType.QueuedConnection

        # ------ Pipeline → 主线程槽（必须 Queued）------
        self.pipeline_worker.board_recognized.connect(
            self.sidebar.on_board_recognized, QC,
        )
        self.pipeline_worker.board_changed.connect(
            self.sidebar.on_new_move, QC,
        )
        self.pipeline_worker.board_changed.connect(
            self.analysis_scheduler.on_board_changed, QC,
        )
        self.pipeline_worker.board_changed.connect(
            self._on_board_changed_route, QC,
        )
        self.pipeline_worker.board_located.connect(
            self.sidebar.on_board_located, QC,
        )
        self.pipeline_worker.board_located.connect(
            self._on_board_located, QC,
        )
        self.pipeline_worker.board_lost.connect(
            self.sidebar.on_board_lost, QC,
        )
        self.pipeline_worker.board_absent.connect(
            self.sidebar.on_board_absent, QC,
        )
        self.pipeline_worker.board_lost.connect(
            self.analysis_scheduler.on_no_board, QC,
        )
        self.pipeline_worker.board_absent.connect(
            self.analysis_scheduler.on_no_board, QC,
        )

        # ------ KataGo → 主线程槽（必须 Queued）------
        self.katago_engine.state_changed.connect(
            self.sidebar.on_katago_state_changed, QC,
        )
        self.katago_engine.state_changed.connect(
            self._on_katago_state_changed, QC,
        )
        self.katago_engine.analysis_update.connect(
            self.sidebar.on_analysis_update, QC,
        )
        self.katago_engine.process_died.connect(
            self._on_katago_died, QC,
        )

        # ------ 主线程内连接（Direct 即可）------
        self.analysis_scheduler.analysis_paused.connect(
            self.sidebar.on_analysis_paused,
        )
        self.phase_changed.connect(self.sidebar.on_phase_changed)
        self.sidebar.intensity_changed.connect(
            self.analysis_scheduler.on_intensity_changed,
        )
        self.sidebar.wide_root_noise_changed.connect(
            self._on_wide_root_noise_changed,
        )
        self.sidebar.pda_changed.connect(self._on_pda_changed)
        self.sidebar.theme_toggle_requested.connect(self._on_theme_toggle)
        self.sidebar.manual_board_changed.connect(
            self.analysis_scheduler.on_manual_board_changed,
        )
        self.sidebar.relocate_requested.connect(self._on_relocate_requested)
        self.sidebar.next_color_override_requested.connect(
            self._on_next_color_override,
        )
        self.sidebar.foxwq_start_requested.connect(
            self._on_foxwq_start_requested,
        )
        self.sidebar.layout_relayout_requested.connect(
            self._on_layout_relayout_requested,
        )
        self.sidebar.game_settings_applied.connect(
            self._on_game_settings_applied,
        )

        log.info("[controller] _wire_signals done")

    # ------------------------------------------------------------------
    # 槽
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_board_located(self) -> None:
        """野狐刚定位成功 → 自动重布局（处理"野狐后启动"场景）。"""
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        try:
            self.layout_manager.apply_layout()
        except Exception as e:
            log.error("[controller] auto apply_layout 失败: %s", e)

    @pyqtSlot()
    def _on_relocate_requested(self) -> None:
        """F5：仅调 pipeline，不调 katago。"""
        if self.pipeline_worker is not None:
            self.pipeline_worker.relocate_requested()
        if self.analysis_scheduler is not None:
            self.analysis_scheduler.reset_chain()

    @pyqtSlot()
    def _on_foxwq_start_requested(self) -> None:
        """点[启动野狐]：用 settings 里的 foxwq_exe 启动。"""
        exe = self._user_settings.foxwq_exe
        if not exe or not os.path.isfile(exe):
            QMessageBox.warning(
                self.sidebar, "野狐路径无效",
                f"配置的野狐路径不存在：\n{exe or '(空)'}\n\n"
                "请在 [设置] 对话框设置正确路径。",
            )
            return
        try:
            subprocess.Popen([exe], cwd=os.path.dirname(exe))
            log.info("[controller] 启动野狐: %s", exe)
        except Exception as e:
            log.error("[controller] 启动野狐失败: %s", e)
            QMessageBox.critical(
                self.sidebar, "启动失败", f"无法启动野狐：\n{e}",
            )
            return

        # 轮询等窗口出现 → 自动 F5 (apply_layout + relocate)
        self._foxwq_wait_count = 0
        if self._foxwq_wait_timer is None:
            self._foxwq_wait_timer = QTimer(self)
            self._foxwq_wait_timer.setInterval(1000)
            self._foxwq_wait_timer.timeout.connect(
                self._wait_foxwq_then_layout,
            )
        self._foxwq_wait_timer.start()

    @pyqtSlot()
    def _wait_foxwq_then_layout(self) -> None:
        """轮询野狐窗口 30 秒。"""
        self._foxwq_wait_count += 1
        if find_foxwq_window() is not None:
            log.info(
                "[controller] 野狐窗口出现 (等了 %ds)，自动重布局",
                self._foxwq_wait_count,
            )
            self._foxwq_wait_timer.stop()
            self._on_layout_relayout_requested()
        elif self._foxwq_wait_count >= 30:
            log.warning("[controller] 等待野狐 30 秒无果，停止轮询")
            self._foxwq_wait_timer.stop()

    @pyqtSlot(str)
    def _on_next_color_override(self, color: str) -> None:
        """轮黑/轮白校正：pipeline 改 _next_color_override。"""
        if self.pipeline_worker is not None:
            self.pipeline_worker.override_next_color(color)

    @pyqtSlot(object)
    def _on_game_settings_applied(self, settings) -> None:
        """sidebar 应用新 rules/komi：更新 engine + 立即重算。"""
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        self.katago_engine.set_game_settings(settings)
        self.analysis_scheduler.force_reanalyze()

    @pyqtSlot(float)
    def _on_wide_root_noise_changed(self, value: float) -> None:
        """sidebar 切棋力档：更新 engine + 立即重算当前局面。"""
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        self.katago_engine.set_wide_root_noise(value)
        self.analysis_scheduler.force_reanalyze()

    def _persist_settings(self, what: str) -> None:
        """落盘 user_settings（失败仅告警，不打断交互）。what 仅用于日志。"""
        try:
            save_settings(self._user_settings)
        except Exception as e:
            log.warning("[controller] 保存%s失败: %s", what, e)

    @pyqtSlot(float)
    def _on_pda_changed(self, pda: float) -> None:
        """sidebar 切默认/激进档：更新 engine PDA + 立即重算当前局面。"""
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        self.katago_engine.set_pda(pda)
        self.analysis_scheduler.force_reanalyze()

    @pyqtSlot()
    def _on_theme_toggle(self) -> None:
        """侧栏切深 / 浅：apply_theme 触发侧栏即时重绘 + 持久化（对弈窗独立）。"""
        new = "light" if current_theme() == "dark" else "dark"
        apply_theme(new)
        self._user_settings.sidebar_theme = new
        self._persist_settings("侧栏主题")

    @pyqtSlot(str)
    def _on_play_theme_changed(self, theme: str) -> None:
        """对弈窗切深 / 浅：持久化（对弈窗自己已即时重绘）。"""
        self._user_settings.play_theme = theme
        self._persist_settings("对弈窗主题")

    @pyqtSlot()
    def _on_layout_relayout_requested(self) -> None:
        """F5：重布局 + 触发 pipeline 软重置（重新识别 + 重新算）。"""
        try:
            self.layout_manager.apply_layout()
        except Exception as e:
            log.error("[controller] apply_layout (F5) 失败: %s", e)
        if self.pipeline_worker is not None:
            self.pipeline_worker.trigger_relocate()

    @pyqtSlot()
    def _on_katago_died(self) -> None:
        """KataGo 进程死亡。"""
        log.warning(
            "[controller] KataGo 进程死亡，restart_count=%d",
            self._katago_restart_count,
        )
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        if self._katago_restart_count >= KATAGO_RESTART_MAX:
            self._set_phase(Phase.DEGRADED)
            return
        self._set_phase(Phase.RECOVERING)
        self._katago_restart_count += 1
        self.katago_engine.start()

    @pyqtSlot(object)
    def _on_katago_state_changed(self, state: KatagoState) -> None:
        """KataGo 状态切换。"""
        if state == KatagoState.READY and self._current_phase == Phase.RUNNING:
            # 首次启动 READY：scheduler 可能有 STARTING 期间的 pending
            self.analysis_scheduler.on_katago_ready()

        if (self._current_phase == Phase.RECOVERING
                and state == KatagoState.READY):
            # 重启成功
            self._set_phase(Phase.RUNNING)
            if self._pending_board_during_recovery is not None:
                board, next_color, last_move, b_caps, w_caps = (
                    self._pending_board_during_recovery
                )
                self.analysis_scheduler.on_board_changed(
                    board, next_color, last_move, b_caps, w_caps,
                )
                self._pending_board_during_recovery = None
            self._katago_stable_timer.start()

        elif state == KatagoState.FAILED:
            if self._current_phase == Phase.SHUTTING_DOWN:
                return
            if self._katago_restart_count < KATAGO_RESTART_MAX:
                self._katago_restart_count += 1
                self.katago_engine.start()
            else:
                self._set_phase(Phase.DEGRADED)

    @pyqtSlot(object, str, object, int, int)
    def _on_board_changed_route(
        self, board, next_color: str, last_move,
        black_captures: int, white_captures: int,
    ) -> None:
        """board_changed 双订阅之二：RECOVERING 期间缓存最新盘面 + 提子。

        提子必须一起缓存：恢复后重放分析时，日韩规则 KM 折算依赖准确提子。
        """
        if self._current_phase != Phase.RECOVERING:
            return
        self._pending_board_during_recovery = (
            board, next_color, last_move, black_captures, white_captures,
        )

    # ------------------------------------------------------------------
    # 内部辅助
    # ------------------------------------------------------------------

    def _set_phase(self, new_phase: Phase) -> None:
        """唯一的 phase 写入点。幂等 + emit。"""
        if self._current_phase == new_phase:
            return
        log.info(
            "[controller] Phase: %s → %s",
            self._current_phase.value, new_phase.value,
        )
        self._current_phase = new_phase
        self.phase_changed.emit(new_phase)

    def _on_katago_stable(self) -> None:
        """60s 稳定计时器到期：重置 restart_count。"""
        log.info("[controller] KataGo stable 60s，reset restart_count")
        self._katago_restart_count = 0

    # ------------------------------------------------------------------
    # 对弈模式生命周期
    # ------------------------------------------------------------------

    def enter_play_mode(self) -> None:
        """sidebar 切 PLAY 时调。懒创建三层（engine + controller + window）。

        异常安全：任何步骤抛异常都回滚到无残留状态。
        """
        if self.play_window is not None and self.play_window.isVisible():
            log.debug("[controller] enter_play_mode: 已在 PLAY 模式")
            return
        log.info("[controller] enter_play_mode")

        try:
            if self.play_engine is None:
                play_override = PLAY_OVERRIDE_TEMPLATE.format(
                    threads=self._user_settings.katago_num_threads,
                )
                self.play_engine = PlayEngine(
                    exe=self._katago_paths.exe,
                    model=self._katago_paths.model,
                    config=self._katago_paths.config,
                    override=play_override,
                    parent=self,
                )
            self.play_engine.start()

            if self.play_controller is None:
                self.play_controller = PlayController(
                    self.play_engine, self,
                )
                # 数据通路：GameWindow 落子 → controller → 分析引擎 + sidebar
                self.play_controller.board_for_analysis.connect(
                    self.analysis_scheduler.on_manual_board_changed,
                )
                self.play_controller.board_for_analysis.connect(
                    self.sidebar.on_play_board_changed,
                )

            # 屏蔽 pipeline 信号
            self.analysis_scheduler.set_manual_mode(True)
            self.analysis_scheduler.reset_chain()
            self.sidebar.set_play_mode_active(True)

            if self.play_window is None:
                self.play_window = PlayWindow(
                    self.play_controller, self._user_settings.play_theme,
                )
                self.play_window.closed.connect(self._on_play_window_closed)
                self.play_window.play_theme_changed.connect(
                    self._on_play_theme_changed,
                )
            self.play_window.show()
            self._dock_play_window_to_sidebar()
            self.play_window.raise_()
            self.play_window.activateWindow()
        except Exception as e:
            log.error("[controller] enter_play_mode 异常: %s", e)
            self._teardown_play()
            raise

    def exit_play_mode(self) -> None:
        """sidebar 主动切走时调。"""
        log.info("[controller] exit_play_mode")
        # 断 closed 信号防 _on_play_window_closed 再跑一遍
        if self.play_window is not None:
            try:
                self.play_window.closed.disconnect(
                    self._on_play_window_closed,
                )
            except Exception:
                pass
        self._teardown_play()

    @pyqtSlot()
    def _on_play_window_closed(self) -> None:
        """用户点 PlayWindow 自己的关闭 → 同步 sidebar 回 LIVE。"""
        log.info("[controller] play window closed by user")
        if self._current_phase == Phase.SHUTTING_DOWN:
            return
        self._teardown_play()
        if self.sidebar is not None:
            self.sidebar.force_mode(AppMode.LIVE)

    def _dock_play_window_to_sidebar(self) -> None:
        """对弈窗口贴 sidebar 右侧。"""
        if self.play_window is None or self.sidebar is None:
            return
        try:
            screen = self.sidebar.screen() or QApplication.primaryScreen()
            avail = screen.availableGeometry()
            sb_geom = self.sidebar.geometry()
            x = sb_geom.right() + 1
            y = avail.top()
            w = avail.right() - sb_geom.right()
            h = avail.height()
            self.play_window.setGeometry(x, y, w, h)
            log.info(
                "[controller] dock play_window geom=(%d,%d,%d,%d)",
                x, y, w, h,
            )
        except Exception as e:
            log.error("[controller] dock play_window 失败: %s", e)

    def _teardown_play(self) -> None:
        """对弈三层全清理（幂等）。顺序：window → controller → engine（依赖反向）。"""
        # 1. PlayWindow
        if self.play_window is not None:
            w = self.play_window
            self.play_window = None
            try:
                w.close()
            except RuntimeError as e:
                log.debug("[controller] play_window.close 失败: %s", e)
            try:
                w.deleteLater()
            except RuntimeError:
                pass

        # 2. PlayController
        if self.play_controller is not None:
            c = self.play_controller
            self.play_controller = None
            try:
                c.disconnect_engine_signals()
            except RuntimeError as e:
                log.debug("[controller] play_controller disconnect 失败: %s", e)
            try:
                c.deleteLater()
            except RuntimeError:
                pass

        # 3. PlayEngine
        if self.play_engine is not None:
            engine = self.play_engine
            self.play_engine = None
            try:
                engine.kill_immediately()
            except RuntimeError as ex:
                log.debug("[controller] play_engine.kill 失败: %s", ex)
            try:
                engine.deleteLater()
            except RuntimeError:
                pass

        # 4. 回滚 enter_play_mode 设的 manual_mode
        try:
            if self.analysis_scheduler is not None:
                self.analysis_scheduler.set_manual_mode(False)
        except Exception:
            pass
        try:
            if self.sidebar is not None:
                self.sidebar.set_play_mode_active(False)
        except Exception:
            pass
