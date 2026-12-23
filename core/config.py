import json
import os
import sys
from pathlib import Path


APP_NAME = "SubtitleMux"
CONFIG_VERSION = 4

DEFAULTS = {
    "config_version": CONFIG_VERSION,
    "out_dir": "",
    "done_dir": "",
    "log_dir": "",
    "ffmpeg": "",
    "use_proxy": False,
    "proxy": "http://127.0.0.1:20085",
    "http_gap": 1.2,
    "download_threads": 2,
    "retry": 2,
    "shift": 0.0,
    "use_subtitlecat": True,
    "use_opensubtitles": False,
    "opensubtitles_api_key": "",
    "use_subdl": False,
    "subdl_api_key": "",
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
        migrated = False
        if self.path.is_file():
            try:
                with self.path.open("r", encoding="utf-8-sig") as file:
                    stored = json.load(file)
                if isinstance(stored, dict):
                    self.data.update(stored)
                    if stored.get("config_version", 1) < CONFIG_VERSION:
                        if stored.get("config_version", 1) < 2 and self.data.get("retry") == 0:
                            self.data["retry"] = DEFAULTS["retry"]
                        self.data["config_version"] = CONFIG_VERSION
                        migrated = True
            except (OSError, ValueError) as exc:
                raise RuntimeError(f"无法读取配置文件 {self.path}: {exc}") from exc
        if not self.data.get("ffmpeg"):
            self.data["ffmpeg"] = default_ffmpeg()
        if not self.path.exists():
            self.save()
        elif migrated:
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
