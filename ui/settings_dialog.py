from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDoubleSpinBox, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QMessageBox, QPushButton, QSpinBox, QVBoxLayout, QWidget,
    QComboBox,
)
from datetime import datetime


class SettingsDialog(QDialog):
    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.setWindowTitle("SubtitleMux 设置")
        self.setMinimumWidth(540)
        self.config = config
        self.fields = {}
        layout = QVBoxLayout(self)
        form = QFormLayout()
        layout.addLayout(form)

        self._path_field(form, "MKV 输出目录", "out_dir", directory=True)
        self._path_field(form, "原件归档目录", "done_dir", directory=True)
        self._path_field(form, "日志目录", "log_dir", directory=True)
        self._path_field(form, "ffmpeg 路径", "ffmpeg", file=True)

        self._check_field(form, "启用代理", "use_proxy")
        self._line_field(form, "代理地址", "proxy")
        self._check_field(form, "搜索 SubtitleCat", "use_subtitlecat")
        self._check_field(form, "搜索 OpenSubtitles", "use_opensubtitles")
        self._api_key_field(
            form, "OpenSubtitles API Key", "opensubtitles_api_key",
            "在 opensubtitles.com 申请",
        )
        self._check_field(form, "搜索 SubDL", "use_subdl")
        self._api_key_field(
            form, "SubDL API Key", "subdl_api_key", "在 subdl.com/panel/api 申请",
        )
        self._double_field(form, "请求间隔（秒）", "http_gap", 0, 30, 0.2)
        self._spin_field(form, "下载并发数", "download_threads", 1, 8)
        self._spin_field(form, "失败重试次数", "retry", 0, 5)
        self._double_field(form, "字幕整体平移（秒）", "shift", -120, 120, 0.5)
        self._check_field(form, "成功后移走原件", "move_origin")
        self._check_field(form, "最小化到系统托盘", "minimize_to_tray")
        self._check_field(form, "启用定时巡检", "schedule_enabled")
        self._check_field(form, "仅在空闲时执行", "use_idle_gate")
        self._spin_field(form, "空闲阈值（分钟）", "idle_gate", 1, 240)

        days = QWidget()
        days_layout = QHBoxLayout(days)
        days_layout.setContentsMargins(0, 0, 0, 0)
        existing_days = set(config.get("schedule_days", []))
        self.day_checks = []
        for day in ("周一", "周二", "周三", "周四", "周五", "周六", "周日"):
            check = QCheckBox(day)
            check.setChecked(day in existing_days)
            days_layout.addWidget(check)
            self.day_checks.append(check)
        form.addRow("巡检星期", days)

        times = QLineEdit(", ".join(config.get("schedule_times", ["01:30"])))
        times.setPlaceholderText("例如 01:30, 13:00")
        form.addRow("执行时间", times)
        self.fields["schedule_times"] = times
        mode = QComboBox()
        for label, value in (
            ("只下载字幕", "fetch"),
            ("只封装已有字幕", "mux"),
            ("下载缺少的字幕并封装", "full"),
        ):
            mode.addItem(label, value)
        mode.setCurrentIndex(max(0, mode.findData(config.get("mode", "full"))))
        form.addRow("巡检模式", mode)
        self.fields["mode"] = mode

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        save = QPushButton("保存")
        cancel = QPushButton("取消")
        save.clicked.connect(self._save)
        cancel.clicked.connect(self.reject)
        buttons.addWidget(save)
        buttons.addWidget(cancel)
        layout.addLayout(buttons)

    def _line_field(self, form, label, key):
        field = QLineEdit(str(self.config.get(key, "")))
        form.addRow(label, field)
        self.fields[key] = field

    def _api_key_field(self, form, label, key, placeholder):
        field = QLineEdit(str(self.config.get(key, "")))
        field.setEchoMode(QLineEdit.EchoMode.Password)
        field.setPlaceholderText(placeholder)
        form.addRow(label, field)
        self.fields[key] = field

    def _path_field(self, form, label, key, directory=False, file=False):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        field = QLineEdit(str(self.config.get(key, "")))
        button = QPushButton("浏览…")
        if directory:
            button.clicked.connect(lambda: self._browse_dir(field))
        else:
            button.clicked.connect(lambda: self._browse_file(field))
        layout.addWidget(field)
        layout.addWidget(button)
        form.addRow(label, row)
        self.fields[key] = field

    def _browse_dir(self, field):
        path = QFileDialog.getExistingDirectory(self, "选择目录", field.text())
        if path:
            field.setText(path)

    def _browse_file(self, field):
        path, _ = QFileDialog.getOpenFileName(self, "选择 ffmpeg", field.text(), "ffmpeg (ffmpeg.exe);;所有文件 (*)")
        if path:
            field.setText(path)

    def _check_field(self, form, label, key):
        field = QCheckBox()
        field.setChecked(bool(self.config.get(key, False)))
        form.addRow(label, field)
        self.fields[key] = field

    def _spin_field(self, form, label, key, low, high):
        field = QSpinBox()
        field.setRange(low, high)
        field.setValue(int(self.config.get(key, low)))
        form.addRow(label, field)
        self.fields[key] = field

    def _double_field(self, form, label, key, low, high, step):
        field = QDoubleSpinBox()
        field.setRange(low, high)
        field.setSingleStep(step)
        field.setDecimals(1)
        field.setValue(float(self.config.get(key, low)))
        form.addRow(label, field)
        self.fields[key] = field

    def _save(self):
        if not (self.fields["use_subtitlecat"].isChecked()
                or self.fields["use_opensubtitles"].isChecked()
                or self.fields["use_subdl"].isChecked()):
            QMessageBox.warning(self, "设置无效", "至少选择一个字幕源。")
            return
        for enabled_key, api_key_key, source_name in (
            ("use_opensubtitles", "opensubtitles_api_key", "OpenSubtitles"),
            ("use_subdl", "subdl_api_key", "SubDL"),
        ):
            if (self.fields[enabled_key].isChecked()
                    and not self.fields[api_key_key].text().strip()):
                QMessageBox.warning(
                    self, "设置无效", f"启用 {source_name} 前，请先填写 API Key。",
                )
                return
        for key, field in self.fields.items():
            if isinstance(field, QLineEdit):
                value = field.text().strip()
                if key == "schedule_times":
                    value = [item.strip() for item in value.split(",") if item.strip()]
                    try:
                        for item in value:
                            datetime.strptime(item, "%H:%M")
                    except ValueError:
                        QMessageBox.warning(self, "设置无效", "时间格式应为 HH:MM。")
                        return
                self.config.set(key, value)
            elif isinstance(field, QCheckBox):
                self.config.set(key, field.isChecked())
            elif isinstance(field, QComboBox):
                self.config.set(key, field.currentData())
            else:
                self.config.set(key, field.value())
        self.config.set("schedule_days", [c.text() for c in self.day_checks if c.isChecked()])
        try:
            self.config.save()
        except RuntimeError as exc:
            QMessageBox.critical(self, "保存失败", str(exc))
            return
        self.accept()
