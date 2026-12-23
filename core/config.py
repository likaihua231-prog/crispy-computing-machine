import json
import os
import sys
from pathlib import Path


APP_NAME = "SubtitleMux"

DEFAULTS = {
    "out_dir": "",
    "done_dir": "",
    "log_dir": "",
    "ffmpeg": "",
    "http_gap": 1.2,
    "download_threads": 2,
    "retry": 0,
    "shift": 0.0,
    "move_origin": True,
    "schedule_enabled": False,
    "use_idle_gate": False,
    "idle_gate": 15,
    "schedule_days": ["周一", "周四"],
    "schedule_times": ["01:30"],
    "mode": "full",
    "minimize_to_tray": True,
}


def app_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def default_ffmpeg():
    candidate = app_dir() / "bin" / "ffmpeg.exe"
    if candidate.is_file():
        return str(candidate)
    return "ffmpeg"


class Config:
    def __init__(self, path=None):
        self.path = Path(path) if path else app_dir() / "config.json"
        self.data = dict(DEFAULTS)

    def load(self):
        if self.path.is_file():
            try:
                with self.path.open("r", encoding="utf-8-sig") as file:
                    stored = json.load(file)
                if isinstance(stored, dict):
                    self.data.update(stored)
                    self.data.pop("use_proxy", None)
                    self.data.pop("proxy", None)
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"无法读取配置文件 {self.path}: {exc}") from exc
        if not self.data.get("ffmpeg"):
            self.data["ffmpeg"] = default_ffmpeg()
        if not self.path.exists():
            self.save()
        return self

    def get(self, key, default=None):
        if key in self.data:
            return self.data[key]
        if key in DEFAULTS:
            return DEFAULTS[key]
        return default

    def set(self, key, value):
        self.data[key] = value

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        try:
            with tmp.open("w", encoding="utf-8", newline="\n") as file:
                json.dump(self.data, file, ensure_ascii=False, indent=2)
                file.write("\n")
            os.replace(tmp, self.path)
        except OSError as exc:
            raise RuntimeError(f"无法保存配置文件 {self.path}: {exc}") from exc
