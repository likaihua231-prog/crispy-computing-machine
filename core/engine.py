import shutil
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QThread, Signal

from . import mux
from .subtitle import (
    Http, OpenSubtitlesSource, SubtitleCatSource, SubDLSource, VIDEO_EXT,
    apply_shift, fetch_subtitle, find_subtitle, find_subtitles, uniq_path,
)

S_PENDING = "pending"
S_FETCHING = "fetching"
S_FETCHED = "fetched"
S_MUXING = "muxing"
S_DONE = "done"
S_FAIL = "fail"
S_SKIP = "skip"
S_STOP = "stopped"


@dataclass
class Task:
    tid: int
    name: str
    path: str
    stem: str
    src_dir: str
    status: str = S_PENDING
    note: str = ""
    cost: float = 0.0
    sub_path: str = ""
    out_path: str = ""
    dur: float = 0.0
    allsubs: tuple = ()
    size_mb: float = 0.0


def scan(directories, mode, ffmpeg="ffmpeg"):
    tasks = []
    for directory in directories:
        root = Path(directory)
        if not root.is_dir():
            continue
        try:
            files = sorted(root.iterdir(), key=lambda item: item.name.casefold())
        except OSError:
            continue
        for path in files:
            if not path.is_file() or path.suffix.casefold() not in VIDEO_EXT:
                continue
            subtitle = find_subtitle(path)
            if mode == "fetch" and subtitle:
                continue
            if mode == "mux" and not subtitle:
                continue
            try:
                stats = path.stat()
            except OSError:
                continue
            try:
                duration = mux.video_duration(path, ffmpeg)
            except (OSError, RuntimeError):
                duration = 0.0
            alternates = tuple(find_subtitles(path))
            tasks.append(Task(
                tid=len(tasks), name=path.name, path=str(path), stem=path.stem,
                src_dir=str(root), sub_path=subtitle or "", dur=duration,
                size_mb=stats.st_size / 1_000_000, allsubs=alternates,
            ))
    return tasks


class Logger:
    def __init__(self, directory, sink):
        self.directory = Path(directory)
        self.sink = sink
        self.lock = threading.Lock()

    def log(self, level, message):
        from datetime import datetime

        stamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{stamp}] [{level.upper()}] {message}"
        self.sink(level, line)
        try:
            with self.lock:
                self.directory.mkdir(parents=True, exist_ok=True)
                path = self.directory / (datetime.now().strftime("%Y-%m-%d") + ".log")
                with path.open("a", encoding="utf-8", newline="\n") as file:
                    file.write(line + "\n")
        except OSError as exc:
            self.sink("error", f"日志落盘失败：{exc}")


class Engine(QThread):
    sigLog = Signal(str, str)
    sigTask = Signal(object)
    sigProgress = Signal(int, int, int, int)
    sigFinished = Signal(dict)

    def __init__(self, tasks, mode, config):
        super().__init__()
        self.tasks = tasks
        self.mode = mode
        self.config = config
        self.stop_event = threading.Event()
        log_dir = config.get("log_dir") or str(Path(config.path).parent / "logs")
        self.logger = Logger(log_dir, self._sink)
        self.http = Http(
            use_proxy=config.get("use_proxy", False),
            proxy=config.get("proxy", ""),
            gap=config.get("http_gap", 1.2),
            retry=config.get("retry", 0),
            diagnostic=self.logger.log,
        )
        self.subtitle_sources = []
        if config.get("use_subtitlecat", True):
            self.subtitle_sources.append(SubtitleCatSource())
        if config.get("use_opensubtitles", False):
            self.subtitle_sources.append(
                OpenSubtitlesSource(config.get("opensubtitles_api_key", ""))
            )
        if config.get("use_subdl", False):
            self.subtitle_sources.append(SubDLSource(config.get("subdl_api_key", "")))
        self._stats = {
            "download_success": 0, "download_fail": 0,
            "mux_success": 0, "mux_fail": 0,
        }
        self._stats_lock = threading.Lock()

    def _sink(self, level, message):
        self.sigLog.emit(level, message)

    def stop(self):
        self.stop_event.set()

    def _update(self, task):
        self.sigTask.emit(task)
        terminal = (S_DONE, S_FAIL, S_SKIP, S_STOP)
        if self.mode == "fetch":
            terminal += (S_FETCHED,)
        completed = sum(t.status in terminal for t in self.tasks)
        self.sigProgress.emit(completed, len(self.tasks),
                              self._stats["mux_success"], self._stats["mux_fail"])

    def _fetch_one(self, task):
        if self.stop_event.is_set():
            task.status, task.note = S_STOP, "用户取消"
            self._update(task)
            return False
        task.status = S_FETCHING
        self._update(task)
        try:
            text, note = fetch_subtitle(
                task.path, task.dur, self.http, diagnostic=self.logger.log,
                sources=self.subtitle_sources)
            target = Path(task.path).with_name(task.stem + ".zh.srt")
            target.write_text(text, encoding="utf-8")
            task.sub_path = str(target)
            task.note = note
            task.status = S_FETCHED
            with self._stats_lock:
                self._stats["download_success"] += 1
            self.logger.log("success", f"字幕就绪：{task.name}（{note}）")
            return True
        except Exception as exc:
            task.status = S_FAIL
            task.note = str(exc)
            with self._stats_lock:
                self._stats["download_fail"] += 1
            self.logger.log("error", f"字幕获取失败：{task.name}：{exc}")
            return False
        finally:
            self._update(task)

    def _mux_one(self, task):
        if not task.sub_path or not Path(task.sub_path).is_file():
            task.status = S_SKIP
            task.note = "没有可用字幕"
            self._update(task)
            return
        task.status = S_MUXING
        self._update(task)
        started = time.monotonic()
        output = None
        try:
            out_dir = self.config.get("out_dir") or str(Path(task.src_dir) / "字幕版")
            output = Path(uniq_path(Path(out_dir) / f"{task.stem}.mkv"))
            task.out_path = str(output)
            ffmpeg = self.config.get("ffmpeg") or "ffmpeg"
            subtitle_path = task.sub_path
            shift = float(self.config.get("shift", 0.0))
            if shift:
                subtitle_path = apply_shift(subtitle_path, task.stem, shift)
            ok, reason = mux.pack(task.path, subtitle_path, output, ffmpeg,
                                  cancel_event=self.stop_event)
            if ok:
                ok, reason = mux.verify(output, task.path, task.dur, ffmpeg)
        except Exception as exc:
            ok, reason = False, str(exc)
            if output:
                try:
                    output.unlink(missing_ok=True)
                except OSError as cleanup_error:
                    self.logger.log("warn", f"无法清理封装半成品 {output}：{cleanup_error}")
        task.cost = time.monotonic() - started
        if not ok:
            task.status = S_STOP if self.stop_event.is_set() else S_FAIL
            task.note = reason
            with self._stats_lock:
                self._stats["mux_fail"] += 1
            self.logger.log("warn" if self.stop_event.is_set() else "error",
                            f"封装失败：{task.name}：{reason}")
            self._update(task)
            return
        task.status = S_DONE
        with self._stats_lock:
            self._stats["mux_success"] += 1
        task.note = "封装及校验完成"
        if self.config.get("move_origin", True):
            done_dir = self.config.get("done_dir") or str(Path(task.src_dir) / "已完成")
            try:
                mux.move_file(task.path, done_dir)
                if task.sub_path and Path(task.sub_path).is_file():
                    mux.move_file(task.sub_path, done_dir)
            except OSError as exc:
                self.logger.log("warn", f"归档失败（任务仍标记完成）：{task.name}：{exc}")
        self.logger.log("success", f"封装完成：{task.name} → {output}")
        self._update(task)

    def run(self):
        started = time.monotonic()
        try:
            self.logger.log("info", f"开始执行：模式={self.mode}，任务数={len(self.tasks)}")
            proxy_enabled = bool(self.config.get("use_proxy", False)
                                 and self.config.get("proxy", "").strip())
            self.logger.log("info", "字幕网络请求方式：" +
                            ("使用设置中的代理" if proxy_enabled else "直连"))
            self.logger.log(
                "info",
                "启用字幕源：" + "、".join(source.name for source in self.subtitle_sources),
            )
            if self.mode in ("mux", "full"):
                total = sum(Path(task.path).stat().st_size for task in self.tasks
                            if Path(task.path).exists() and task.status == S_PENDING)
                out_root = Path(
                    self.config.get("out_dir")
                    or (self.tasks[0].src_dir if self.tasks else Path.cwd()))
                while not out_root.exists() and out_root != out_root.parent:
                    out_root = out_root.parent
                usage = shutil.disk_usage(out_root).free if self.tasks else 0
                if total > usage * 0.95:
                    self.logger.log("error", "待封装视频总体积超过可用空间的 95%，已跳过封装阶段")
                    for task in self.tasks:
                        if task.status == S_PENDING:
                            task.status, task.note = S_FAIL, "磁盘可用空间不足"
                            self._update(task)
                    return

            if self.mode in ("fetch", "full"):
                pending = [task for task in self.tasks if not task.sub_path]
                workers = max(1, min(8, int(self.config.get("download_threads", 2))))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = {pool.submit(self._fetch_one, task): task for task in pending}
                    for future in as_completed(futures):
                        task = futures[future]
                        try:
                            fetched = future.result()
                        except Exception as exc:
                            task.status, task.note = S_FAIL, str(exc)
                            with self._stats_lock:
                                self._stats["download_fail"] += 1
                            self.logger.log("error", f"字幕获取失败：{task.name}：{exc}")
                            self._update(task)
                            fetched = False
                        if fetched and self.mode == "fetch":
                            task.status = S_FETCHED
                            task.note = "字幕下载完成"
                            self._update(task)
                if self.stop_event.is_set():
                    for task in self.tasks:
                        if task.status in (S_PENDING, S_FETCHED):
                            task.status, task.note = S_STOP, "用户取消"
                            self._update(task)

            if self.mode in ("mux", "full") and not self.stop_event.is_set():
                for task in self.tasks:
                    if self.stop_event.is_set():
                        if task.status in (S_PENDING, S_FETCHED):
                            task.status, task.note = S_STOP, "用户取消"
                            self._update(task)
                        continue
                    if task.status == S_FAIL:
                        continue
                    if task.status in (S_PENDING, S_FETCHED):
                        self._mux_one(task)
        except Exception as exc:
            self.logger.log("error", f"任务引擎异常：{exc}\n{traceback.format_exc()}")
        finally:
            elapsed = (time.monotonic() - started) / 60
            summary = dict(self._stats)
            summary["elapsed_minutes"] = elapsed
            self.logger.log(
                "info",
                f"耗时 {elapsed:.1f} 分钟 | 下载成功 {summary['download_success']} "
                f"| 下载失败 {summary['download_fail']} | 封装成功 {summary['mux_success']} "
                f"| 封装失败 {summary['mux_fail']}",
            )
            self.sigFinished.emit(summary)
