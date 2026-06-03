"""SettingsDialog：用户配置 + GPU benchmark 一键测速。"""
from __future__ import annotations

import logging
import os
import webbrowser
from typing import Optional

from PyQt6.QtCore import Qt, QProcess, pyqtSlot
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from foxgo.config.setup_check import (
    collect_system_info, find_optimal_threads, parse_benchmark_output,
)
from foxgo.config.user_settings import (
    KatagoPaths, UserSettings, detect_foxwq_exe, load_settings,
    save_settings, settings_path,
)

log = logging.getLogger(__name__)


class SettingsDialog(QDialog):
    """用户设置 + GPU 测速 modal 对话框。"""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("FoxGo 设置")
        self.setFixedSize(720, 640)
        self.setStyleSheet(self._dialog_qss())

        self._proc: Optional[QProcess] = None
        self._benchmark_output: list[str] = []

        self._build_ui()

    @staticmethod
    def _dialog_qss() -> str:
        """浅色样式，跟 QMessageBox 一致；不继承 sidebar 暗主题。"""
        return """
            QDialog { background: #fafafa; color: #222; }
            QLabel { background: transparent; color: #222; font-size: 9pt; }
            QLineEdit {
                background: white; color: #222;
                border: 1px solid #b0b0b0; border-radius: 3px;
                padding: 4px 6px; font-size: 9pt;
            }
            QLineEdit:focus { border: 1px solid #4a9eff; }
            QPushButton {
                background: #f0f0f0; color: #222;
                border: 1px solid #999; border-radius: 3px;
                padding: 5px 12px; font-size: 9pt;
            }
            QPushButton:hover { background: #e4e4e4; border-color: #777; }
            QPushButton:pressed { background: #d4d4d4; }
            QPushButton:disabled { background: #f0f0f0; color: #999;
                                    border-color: #ccc; }
            QPlainTextEdit {
                background: white; color: #222;
                border: 1px solid #b0b0b0; border-radius: 3px;
            }
            QFrame[frameShape="4"] { color: #d0d0d0; }
        """

    def _build_ui(self) -> None:
        v = QVBoxLayout(self)

        # 系统信息摘要
        info = collect_system_info()
        mono = QFont("Consolas", 9)
        size_line = (
            f"               大小：{info.katago_model_size_mb:.1f} MB"
            if info.katago_model_exists else ""
        )
        lines = [
            f"操作系统       : {info.platform}",
            f"CPU 核心       : {info.cpu_count}",
            "",
            f"KataGo 可执行  : "
            f"{'✓' if info.katago_exe_exists else '✗ 缺失'}  {info.katago_exe}",
            f"KataGo 模型    : "
            f"{'✓' if info.katago_model_exists else '✗ 缺失'}  {info.katago_model}",
        ]
        if size_line:
            lines.append(size_line)
        lines.extend([
            f"KataGo 配置    : "
            f"{'✓' if info.katago_config_exists else '✗ 缺失'}  {info.katago_config}",
            "",
            f"当前线程数     : {info.num_threads}",
            f"基准 visits/秒 : {info.benchmark_vps}（来自 settings.json 或默认值）",
        ])
        if not info.katago_exe_exists or not info.katago_model_exists:
            lines.extend([
                "",
                "⚠ 检测到缺失文件，请用下方 [下载 KataGo] / [下载 Network] 按钮获取，",
                "  下载后用 [浏览…] 选择路径，再点 [保存配置]。",
            ])
        info_label = QLabel("\n".join(lines), self)
        info_label.setFont(mono)
        info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse,
        )
        v.addWidget(info_label)

        # 用户配置区
        self._build_settings_section(v)

        # benchmark 控制
        btn_row = QHBoxLayout()
        self._run_btn = QPushButton("运行 GPU Benchmark（约 2-5 分钟）", self)
        self._run_btn.setFixedHeight(32)
        self._run_btn.clicked.connect(self._on_run_benchmark)
        self._stop_btn = QPushButton("停止", self)
        self._stop_btn.setFixedHeight(32)
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop_benchmark)
        btn_row.addWidget(self._run_btn)
        btn_row.addWidget(self._stop_btn)
        v.addLayout(btn_row)

        # 输出区
        self._output = QPlainTextEdit(self)
        self._output.setReadOnly(True)
        self._output.setFont(mono)
        self._output.setPlaceholderText(
            "点[运行 GPU Benchmark]后这里显示 katago 输出。"
            "测试完成后会解析并给出推荐线程数。",
        )
        v.addWidget(self._output, stretch=1)

        # 版权 + 关闭
        bottom_row = QHBoxLayout()
        copyright_label = QLabel(
            "© 2026 唐梦  &lt;tomnovember@qq.com&gt;", self,
        )
        copyright_label.setStyleSheet("color: #888; font-size: 9pt;")
        copyright_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse,
        )
        bottom_row.addWidget(copyright_label)
        bottom_row.addStretch(1)
        close_btn = QPushButton("关闭", self)
        close_btn.clicked.connect(self.accept)
        bottom_row.addWidget(close_btn)
        v.addLayout(bottom_row)

    # ------------------------------------------------------------------
    # 配置区
    # ------------------------------------------------------------------

    def _build_settings_section(self, parent_layout: QVBoxLayout) -> None:
        sep = QFrame(self)
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        parent_layout.addWidget(sep)

        tip = QLabel(
            f"用户配置（写入 {settings_path()}，改完需重启 FoxGo 生效）：",
            self,
        )
        tip.setStyleSheet("color: #888; font-size: 9pt;")
        parent_layout.addWidget(tip)

        current = load_settings()

        grid = QGridLayout()
        grid.setColumnStretch(1, 1)

        # KataGo 目录
        grid.addWidget(QLabel("KataGo 目录:", self), 0, 0)
        self._katago_dir_edit = QLineEdit(current.katago_dir, self)
        grid.addWidget(self._katago_dir_edit, 0, 1)
        bd = QPushButton("浏览…", self)
        bd.clicked.connect(self._on_browse_katago_dir)
        grid.addWidget(bd, 0, 2)
        dlk = QPushButton("下载 KataGo", self)
        dlk.clicked.connect(self._on_download_katago)
        grid.addWidget(dlk, 0, 3)

        # Network
        grid.addWidget(QLabel("Network 文件:", self), 1, 0)
        self._network_edit = QLineEdit(current.katago_network, self)
        grid.addWidget(self._network_edit, 1, 1)
        bn = QPushButton("浏览…", self)
        bn.clicked.connect(self._on_browse_network)
        grid.addWidget(bn, 1, 2)
        dln = QPushButton("下载 Network", self)
        dln.clicked.connect(
            lambda: webbrowser.open(
                "https://katagotraining.org/networks/",
            ),
        )
        grid.addWidget(dln, 1, 3)

        # 野狐 exe
        grid.addWidget(QLabel("野狐 exe:", self), 2, 0)
        self._foxwq_edit = QLineEdit(current.foxwq_exe, self)
        grid.addWidget(self._foxwq_edit, 2, 1)
        bf = QPushButton("浏览…", self)
        bf.clicked.connect(self._on_browse_foxwq)
        grid.addWidget(bf, 2, 2)
        df = QPushButton("从运行中检测", self)
        df.clicked.connect(self._on_detect_foxwq)
        grid.addWidget(df, 2, 3)

        # 线程数
        grid.addWidget(QLabel("KataGo 线程数:", self), 3, 0)
        self._threads_edit = QLineEdit(str(current.katago_num_threads), self)
        self._threads_edit.setFixedWidth(80)
        grid.addWidget(
            self._threads_edit, 3, 1, alignment=Qt.AlignmentFlag.AlignLeft,
        )
        grid.addWidget(QLabel("Benchmark vps:", self), 4, 0)
        self._vps_edit = QLineEdit(str(current.katago_benchmark_vps), self)
        self._vps_edit.setFixedWidth(80)
        grid.addWidget(
            self._vps_edit, 4, 1, alignment=Qt.AlignmentFlag.AlignLeft,
        )

        parent_layout.addLayout(grid)

        save_row = QHBoxLayout()
        save_row.addStretch(1)
        self._save_btn = QPushButton("保存配置（重启 FoxGo 生效）", self)
        self._save_btn.clicked.connect(self._on_save_settings)
        save_row.addWidget(self._save_btn)
        parent_layout.addLayout(save_row)

        sep2 = QFrame(self)
        sep2.setFrameShape(QFrame.Shape.HLine)
        sep2.setFrameShadow(QFrame.Shadow.Sunken)
        parent_layout.addWidget(sep2)

    # ------------------------------------------------------------------
    # 配置按钮
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_download_katago(self) -> None:
        guide = (
            "<b>选择哪个 KataGo 版本？</b><br><br>"
            "<table cellpadding='4'>"
            "<tr><td><b>NVIDIA 显卡（GTX 16xx / RTX 20xx 及以上）</b></td>"
            "<td>→ <b>TensorRT 版</b>（最快，推荐）</td></tr>"
            "<tr><td><b>NVIDIA 显卡但 TRT 装不上</b></td>"
            "<td>→ <b>CUDA 版</b>（次快）</td></tr>"
            "<tr><td><b>AMD / Intel 显卡</b></td>"
            "<td>→ <b>OpenCL 版</b>（兼容性最好）</td></tr>"
            "<tr><td><b>无独立显卡 / 仅核显</b></td>"
            "<td>→ <b>Eigen 版</b>（CPU，慢但能用）</td></tr>"
            "</table><br>"
            "下载页面会显示多个 .zip，按上表选对应后端 + Windows x64。<br><br>"
            "<b>下载后</b>：解压到任意目录，点本对话框 [浏览…] 选择该目录。"
        )
        box = QMessageBox(self)
        box.setWindowTitle("KataGo 版本选择指引")
        box.setText(guide)
        box.setTextFormat(Qt.TextFormat.RichText)
        open_btn = box.addButton(
            "打开下载页面", QMessageBox.ButtonRole.AcceptRole,
        )
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() == open_btn:
            webbrowser.open(
                "https://github.com/lightvector/KataGo/releases/latest",
            )

    @pyqtSlot()
    def _on_browse_katago_dir(self) -> None:
        start = self._katago_dir_edit.text() or os.path.expanduser("~")
        d = QFileDialog.getExistingDirectory(self, "选择 KataGo 目录", start)
        if d:
            self._katago_dir_edit.setText(d)

    @pyqtSlot()
    def _on_browse_network(self) -> None:
        start = self._katago_dir_edit.text() or os.path.expanduser("~")
        f, _ = QFileDialog.getOpenFileName(
            self, "选择 Network 文件", start,
            "Network (*.bin.gz *.txt.gz);;All (*.*)",
        )
        if f:
            katago_dir = self._katago_dir_edit.text()
            if (katago_dir
                    and os.path.dirname(f) == os.path.normpath(katago_dir)):
                self._network_edit.setText(os.path.basename(f))
            else:
                self._network_edit.setText(f)

    @pyqtSlot()
    def _on_browse_foxwq(self) -> None:
        start = self._foxwq_edit.text() or r"C:\Program Files"
        f, _ = QFileDialog.getOpenFileName(
            self, "选择 野狐 exe", start, "Executable (*.exe);;All (*.*)",
        )
        if f:
            self._foxwq_edit.setText(f)

    @pyqtSlot()
    def _on_detect_foxwq(self) -> None:
        path = detect_foxwq_exe()
        if path:
            self._foxwq_edit.setText(path)
        else:
            QMessageBox.information(
                self, "未检测到野狐",
                "未在运行进程中找到 foxwq.exe。请先启动野狐，或手动浏览选择。",
            )

    @pyqtSlot()
    def _on_save_settings(self) -> None:
        try:
            num_threads = int(self._threads_edit.text().strip() or "32")
            vps = int(self._vps_edit.text().strip() or "372")
        except ValueError:
            QMessageBox.warning(
                self, "数值无效", "线程数 / Benchmark vps 必须是整数。",
            )
            return
        # 保留对话框未涉及的字段（主题），避免保存时清零
        current = load_settings()
        s = UserSettings(
            katago_dir=self._katago_dir_edit.text().strip(),
            katago_network=self._network_edit.text().strip(),
            foxwq_exe=self._foxwq_edit.text().strip(),
            katago_num_threads=num_threads,
            katago_benchmark_vps=vps,
            sidebar_theme=current.sidebar_theme,
            play_theme=current.play_theme,
        )
        try:
            save_settings(s)
            QMessageBox.information(
                self, "保存成功",
                f"已写入：\n{settings_path()}\n\n需要重启 FoxGo 才会生效。",
            )
        except Exception as e:
            QMessageBox.critical(self, "保存失败", str(e))

    # ------------------------------------------------------------------
    # Benchmark
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_run_benchmark(self) -> None:
        if self._proc is not None:
            return
        info = collect_system_info()
        if not info.katago_exe_exists:
            self._output.appendPlainText(
                "ERROR: KataGo 可执行不存在，无法跑 benchmark。",
            )
            return

        self._output.clear()
        self._benchmark_output.clear()
        self._output.appendPlainText("启动 katago benchmark...\n")
        self._output.appendPlainText(f"命令: {info.benchmark_command}\n")
        self._output.appendPlainText("-" * 60)

        self._proc = QProcess(self)
        self._proc.setProcessChannelMode(
            QProcess.ProcessChannelMode.MergedChannels,
        )
        self._proc.readyReadStandardOutput.connect(self._on_proc_output)
        self._proc.finished.connect(self._on_proc_finished)
        self._proc.errorOccurred.connect(self._on_proc_error)

        # 从当前 settings 算路径
        paths = KatagoPaths.from_settings(load_settings())
        args = [
            "benchmark",
            "-model", paths.model,
            "-config", paths.config,
            "-t", "8,12,16,20,24,32",
        ]
        self._proc.start(paths.exe, args)

        self._run_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)

    @pyqtSlot()
    def _on_stop_benchmark(self) -> None:
        if self._proc is None:
            return
        self._proc.kill()
        self._output.appendPlainText("\n[已手动停止]")

    @pyqtSlot()
    def _on_proc_output(self) -> None:
        if self._proc is None:
            return
        text = self._proc.readAllStandardOutput().data().decode(
            "utf-8", errors="replace",
        )
        self._benchmark_output.append(text)
        self._output.moveCursor(self._output.textCursor().MoveOperation.End)
        self._output.insertPlainText(text)

    @pyqtSlot(int, QProcess.ExitStatus)
    def _on_proc_finished(
        self, _exit_code: int, _exit_status: QProcess.ExitStatus,
    ) -> None:
        self._run_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        full = "".join(self._benchmark_output)
        results = parse_benchmark_output(full)
        self._output.appendPlainText("\n" + "=" * 60)
        if not results:
            self._output.appendPlainText(
                "解析失败：未在输出中识别 (threads, vps) 数据。",
            )
            self._output.appendPlainText(
                "请人工查看上方输出，找最大 'Visits/sec' 对应的线程数。",
            )
        else:
            self._output.appendPlainText("Benchmark 结果（Threads → Visits/秒）：")
            for t, v in results:
                self._output.appendPlainText(f"  {t:>3} 线程 → {v:>8.1f} v/s")
            best = find_optimal_threads(results)
            if best is not None:
                t, v = best
                self._output.appendPlainText(
                    f"\n→ 推荐线程数：{t}（{v:.1f} v/s 最高）",
                )
                self._threads_edit.setText(str(t))
                self._vps_edit.setText(str(int(v)))
                self._output.appendPlainText(
                    f"\n已自动填到配置区：线程数={t}, Benchmark vps={int(v)}。"
                    f"\n点 [保存配置] 按钮写入 settings.json，重启生效。",
                )
        self._proc = None

    @pyqtSlot(QProcess.ProcessError)
    def _on_proc_error(self, err: QProcess.ProcessError) -> None:
        self._output.appendPlainText(f"\n[进程错误] {err}")
        self._run_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._proc = None

    # ------------------------------------------------------------------
    # 关闭
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        if self._proc is not None:
            try:
                self._proc.kill()
            except Exception:
                pass
            self._proc = None
        super().closeEvent(event)
