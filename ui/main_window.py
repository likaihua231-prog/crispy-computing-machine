import os
import shutil
import sys
import zipfile
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Qt, Signal
from PySide6.QtGui import QIcon, QFont
from PySide6.QtWidgets import (
    QApplication, QComboBox, QFileDialog, QHBoxLayout, QLabel, QListWidget, QMainWindow,
    QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QStatusBar,
    QTableView, QSystemTrayIcon, QToolBar, QVBoxLayout, QWidget,
)

from core.engine import Engine, S_FAIL, scan
from core.config import APP_NAME, app_dir
from .settings_dialog import SettingsDialog
from .task_model import TaskModel


class _ScanWorker(QThread):
    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, directories, mode, ffmpeg):
        super().__init__()
        self.directories = directories
        self.mode = mode
        self.ffmpeg = ffmpeg

    def run(self):
        try:
            self.completed.emit(scan(self.directories, self.mode, self.ffmpeg))
        except Exception as exc:
            self.failed.emit(str(exc))


class MainWindow(QMainWindow):
    def __init__(self, config):
        super().__init__()
        self.config = config
        self.tasks = []
        self.scanned_mode = None
        self.engine = None
        self.scan_worker = None
        self._auto_scan_pending = False
        self.auto_run = False
        self._allow_close = False
        self.last_schedule_key = ""
        self.setWindowTitle(APP_NAME)
        self.resize(1120, 720)
        icon_path = app_dir() / "assets" / "icon.ico"
        if icon_path.is_file():
            self.setWindowIcon(QIcon(str(icon_path)))
        self._build_ui()
        self._build_tray()
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self._check_schedule)
        self.schedule_timer.start(30_000)

    def _build_ui(self):
        toolbar = QToolBar("工具栏")
        toolbar.setMovable(False)
        toolbar.setContentsMargins(8, 8, 8, 8)
        self.addToolBar(toolbar)
        toolbar.addWidget(QLabel("工作模式"))
        self.mode = QComboBox()
        for label, value in (
            ("只下载字幕", "fetch"),
            ("只封装已有字幕", "mux"),
            ("下载缺少的字幕并封装", "full"),
        ):
            self.mode.addItem(label, value)
        self.mode.setToolTip(
            "“只封装已有字幕”会直接处理扫描目录中与视频匹配的字幕；"
            "“下载缺少的字幕并封装”会先尝试下载缺失字幕，再封装并校验。"
        )
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.config.get("mode", "full"))))
        toolbar.addWidget(self.mode)
        toolbar.addSeparator()
        self.scan_button = self._button(toolbar, "扫描目录", self.on_scan, 96)
        self.start_button = self._button(toolbar, "开始", self.on_start, 96)
        self.stop_button = self._button(toolbar, "停止", self.on_stop, 96)
        self.stop_button.setEnabled(False)
        toolbar.addSeparator()
        self._button(toolbar, "设置", self.on_settings)
        self._button(toolbar, "导出日志", self.export_logs)
        self._button(toolbar, "打开日志目录", self.open_logs)
        toolbar.addSeparator()
        add_button = QPushButton("添加目录")
        add_button.clicked.connect(self.add_directory)
        toolbar.addWidget(add_button)

        split = QSplitter(Qt.Orientation.Horizontal)
        self.directory_list = QListWidget()
        self.directory_list.setMinimumWidth(210)
        self.directory_list.setMaximumWidth(360)
        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.addWidget(QLabel("源目录"))
        left_layout.addWidget(self.directory_list)
        directory_actions = QHBoxLayout()
        add = QPushButton("添加")
        remove = QPushButton("移除")
        add.clicked.connect(self.add_directory)
        remove.clicked.connect(self.remove_directory)
        directory_actions.addWidget(add)
        directory_actions.addWidget(remove)
        left_layout.addLayout(directory_actions)
        split.addWidget(left)

        right_split = QSplitter(Qt.Orientation.Vertical)
        self.table = QTableView()
        self.model = TaskModel()
        self.table.setModel(self.model)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.horizontalHeader().setStretchLastSection(True)
        right_split.addWidget(self.table)
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setFont(QFont("Consolas", 9))
        right_split.addWidget(self.log_view)
        right_split.setSizes([460, 220])
        split.addWidget(right_split)
        split.setSizes([260, 850])
        self.setCentralWidget(split)

        status = QStatusBar()
        self.setStatusBar(status)
        self.lb_state = QLabel("就绪")
        self.lb_stat = QLabel("成功 0 | 失败 0")
        self.progress = QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setMaximumWidth(260)
        status.addWidget(self.lb_state, 1)
        status.addPermanentWidget(self.progress, 1)
        status.addPermanentWidget(self.lb_stat)

    def _button(self, toolbar, label, callback, width=None):
        button = QPushButton(label)
        if width:
            button.setFixedWidth(width)
        button.clicked.connect(callback)
        toolbar.addWidget(button)
        return button

    def _build_tray(self):
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon_path = app_dir() / "assets" / "icon.ico"
        icon = QIcon(str(icon_path)) if icon_path.is_file() else self.windowIcon()
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        show = menu.addAction("显示主界面")
        run = menu.addAction("立即执行巡检")
        menu.addSeparator()
        quit_action = menu.addAction("退出")
        show.triggered.connect(self.show_main)
        run.triggered.connect(self.on_start_auto)
        quit_action.triggered.connect(self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def add_directory(self):
        directory = QFileDialog.getExistingDirectory(self, "选择源目录")
        if directory and directory not in [self.directory_list.item(i).text()
                                            for i in range(self.directory_list.count())]:
            self.directory_list.addItem(directory)

    def remove_directory(self):
        row = self.directory_list.currentRow()
        if row >= 0:
            self.directory_list.takeItem(row)

    def _directories(self):
        return [self.directory_list.item(i).text() for i in range(self.directory_list.count())]

    def on_scan(self):
        if self.engine and self.engine.isRunning():
            return
        if self.scan_worker and self.scan_worker.isRunning():
            return
        if not self._directories():
            QMessageBox.information(self, APP_NAME, "请先添加至少一个源目录。")
            self._auto_scan_pending = False
            return
        self.scan_button.setEnabled(False)
        self.start_button.setEnabled(False)
        self.mode.setEnabled(False)
        self.lb_state.setText("扫描中…")
        self.tasks = []
        self.scanned_mode = self.mode.currentData()
        self.model.set_tasks([])
        self.scan_worker = _ScanWorker(
            self._directories(), self.scanned_mode, self.config.get("ffmpeg") or "ffmpeg")
        self.scan_worker.completed.connect(self._scan_completed)
        self.scan_worker.failed.connect(self._scan_failed)
        self.scan_worker.finished.connect(self._scan_thread_finished)
        self.scan_worker.start()

    def _scan_completed(self, tasks):
        self.tasks = tasks
        self.model.set_tasks(tasks)
        self.lb_state.setText(f"扫描完成：{len(tasks)} 个任务")
        self.lb_stat.setText("成功 0 | 失败 0")
        self.progress.setRange(0, max(1, len(tasks)))
        self.progress.setValue(0)
        self._log("info", f"扫描完成，发现 {len(tasks)} 个待处理视频")
        self._finish_scan()

    def _scan_failed(self, message):
        self._auto_scan_pending = False
        self.lb_state.setText("扫描失败")
        self._finish_scan()
        QMessageBox.critical(self, APP_NAME, message)

    def _scan_thread_finished(self):
        if self._auto_scan_pending:
            self._auto_scan_pending = False
            self.on_start(auto=True)

    def _finish_scan(self):
        self.scan_button.setEnabled(True)
        self.start_button.setEnabled(True)
        self.mode.setEnabled(True)

    def on_start_auto(self):
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.config.get("mode", "full"))))
        if ((self.scan_worker and self.scan_worker.isRunning())
                or (self.engine and self.engine.isRunning())):
            return
        if not self._directories():
            self._log("warn", "定时巡检未启动：尚未添加源目录")
            return
        self._auto_scan_pending = True
        self.on_scan()

    def on_start(self, auto=False):
        if self.engine and self.engine.isRunning():
            return
        if self.scan_worker and self.scan_worker.isRunning():
            return
        if not self.tasks:
            if not auto:
                QMessageBox.information(self, APP_NAME, "没有可执行任务，请先扫描目录。")
            return
        if self.scanned_mode != self.mode.currentData():
            QMessageBox.information(
                self, APP_NAME, "工作模式已更改，请重新扫描目录后再开始。",
            )
            return
        self.auto_run = auto
        self._auto_scan_pending = False
        self.progress.setRange(0, len(self.tasks))
        self.progress.setValue(0)
        self.engine = Engine(self.tasks, self.scanned_mode, self.config)
        self.engine.sigLog.connect(self._log)
        self.engine.sigTask.connect(self.model.update_task)
        self.engine.sigProgress.connect(self._progress)
        self.engine.sigFinished.connect(self._finished)
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.scan_button.setEnabled(False)
        self.lb_state.setText("定时巡检" if auto else "执行中…")
        self.engine.start()

    def on_stop(self):
        if self.engine and self.engine.isRunning():
            self.stop_button.setEnabled(False)
            self.engine.stop()
            self._log("warn", "已请求停止当前任务")

    def _progress(self, completed, total, success, failed):
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(completed)
        if self.mode.currentData() == "fetch" and self.engine:
            success += self.engine._stats["download_success"]
            failed += self.engine._stats["download_fail"]
        self.lb_stat.setText(f"成功 {success} | 失败 {failed}")
        if total:
            self.lb_state.setText(("定时巡检" if self.auto_run else "执行中…")
                                  + f" ({completed}/{total})")

    def _finished(self, summary):
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.scan_button.setEnabled(True)
        self.lb_state.setText("定时巡检" if self.auto_run else "完成")
        self.lb_stat.setText(
            f"成功 {summary['mux_success'] + summary['download_success']} | "
            f"失败 {summary['mux_fail'] + summary['download_fail']}"
        )

    def on_settings(self):
        dialog = SettingsDialog(self.config, self)
        if dialog.exec():
            self._log("info", "设置已保存")

    def _log(self, level, message):
        self.log_view.appendPlainText(message)

    def export_logs(self):
        log_dir = Path(self.config.get("log_dir") or app_dir() / "logs")
        if not log_dir.is_dir():
            QMessageBox.information(self, APP_NAME, "当前没有日志可导出。")
            return
        today = datetime.now().strftime("%Y-%m-%d")
        files = [str(file) for file in log_dir.glob(f"{today}*.log")]
        if not files:
            QMessageBox.information(self, APP_NAME, "今天还没有生成日志。")
            return
        desktop = Path.home() / "Desktop"
        if not desktop.is_dir():
            desktop = Path.home()
        destination = desktop / f"SubtitleMux_logs_{datetime.now():%Y%m%d_%H%M%S}.zip"
        try:
            with zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as archive:
                for file in files:
                    archive.write(file, Path(file).name)
            self._log("success", f"日志已导出：{destination}")
        except OSError as exc:
            QMessageBox.critical(self, APP_NAME, f"导出日志失败：{exc}")

    def open_logs(self):
        directory = Path(self.config.get("log_dir") or app_dir() / "logs")
        directory.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "win32":
                os.startfile(str(directory))
            elif sys.platform == "darwin":
                os.spawnlp(os.P_NOWAIT, "open", "open", str(directory))
            else:
                os.spawnlp(os.P_NOWAIT, "xdg-open", "xdg-open", str(directory))
        except OSError as exc:
            QMessageBox.critical(self, APP_NAME, f"无法打开日志目录：{exc}")

    def _check_schedule(self):
        if not self.config.get("schedule_enabled", False):
            return
        now = datetime.now()
        days = self.config.get("schedule_days", [])
        names = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")
        if names[now.weekday()] not in days or now.strftime("%H:%M") not in self.config.get("schedule_times", []):
            return
        key = now.strftime("%Y-%m-%d %H:%M")
        if key == self.last_schedule_key or (self.engine and self.engine.isRunning()):
            return
        if self.config.get("use_idle_gate", False):
            idle = self._idle_minutes()
            if idle < int(self.config.get("idle_gate", 15)):
                self._log("warn", f"定时巡检跳过：空闲 {idle:.1f} 分钟，未达到阈值")
                return
        self.last_schedule_key = key
        self.on_start_auto()

    @staticmethod
    def _idle_minutes():
        if sys.platform != "win32":
            return 10_000.0
        import ctypes
        from ctypes import wintypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.UINT), ("dwTime", wintypes.DWORD)]
        info = LASTINPUTINFO()
        info.cbSize = ctypes.sizeof(info)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
            return 0.0
        ticks = ctypes.windll.kernel32.GetTickCount()
        return ((ticks - info.dwTime) & 0xFFFFFFFF) / 60000.0

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_main()

    def show_main(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def quit_app(self):
        if self.scan_worker and self.scan_worker.isRunning():
            if not self.scan_worker.wait(3000):
                QMessageBox.information(self, APP_NAME, "目录扫描仍在进行，请稍后再退出。")
                return
        if self.engine and self.engine.isRunning():
            self.engine.stop()
            if not self.engine.wait(3000):
                QMessageBox.information(self, APP_NAME, "任务仍在停止中，请稍后再退出。")
                return
        if self.tray:
            self.tray.hide()
        self._allow_close = True
        self.close()
        QApplication.instance().quit()

    def closeEvent(self, event):
        if not self._allow_close and self.config.get("minimize_to_tray", True) and self.tray:
            event.ignore()
            self.hide()
            self.tray.showMessage(APP_NAME, "程序仍在后台运行。", QSystemTrayIcon.MessageIcon.Information, 2500)
            return
        if self.scan_worker and self.scan_worker.isRunning():
            if not self.scan_worker.wait(3000):
                event.ignore()
                QMessageBox.information(self, APP_NAME, "目录扫描仍在进行，请稍后再退出。")
                return
        if self.engine and self.engine.isRunning():
            self.engine.stop()
            if not self.engine.wait(3000):
                event.ignore()
                QMessageBox.information(self, APP_NAME, "任务仍在停止中，请稍后再退出。")
                return
        event.accept()
