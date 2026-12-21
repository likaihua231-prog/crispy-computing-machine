import os
import re
import shutil
import subprocess
import time
from pathlib import Path

DUR_TOL_MIN = 60.0
DUR_TOL_RATIO = 0.03


def _run(command, timeout=None, cancel_event=None, on_output=None):
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    started = time.monotonic()
    lines = []
    try:
        while process.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                process.kill()
                process.wait()
                return -8, "".join(lines)
            if timeout is not None and time.monotonic() - started > timeout:
                process.kill()
                process.wait()
                return -9, "".join(lines)
            line = process.stdout.readline()
            if line:
                lines.append(line)
                if on_output:
                    on_output(line.rstrip())
            else:
                time.sleep(0.05)
        remaining = process.stdout.read()
        if remaining:
            lines.append(remaining)
        return process.returncode, "".join(lines)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def video_duration(path, ffmpeg="ffmpeg"):
    code, output = _run([ffmpeg, "-hide_banner", "-i", str(path)], timeout=30)
    match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    if not match:
        return 0.0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def probe_streams(path, ffmpeg="ffmpeg"):
    _, output = _run([ffmpeg, "-hide_banner", "-i", str(path)], timeout=30)
    duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", output)
    duration = 0.0
    if duration_match:
        h, m, s = duration_match.groups()
        duration = int(h) * 3600 + int(m) * 60 + float(s)
    subtitle_default = any(
        re.search(r"Subtitle:.*\(default\)", line, re.I)
        and re.search(r"\((?:chi|zho|zh)(?:-[^)]+)?\)", line, re.I)
        for line in output.splitlines()
    )
    return {"duration": duration, "has_chi_default": subtitle_default, "output": output}


def pack(video_path, subtitle_path, out_path, ffmpeg="ffmpeg", cancel_event=None, timeout=21600):
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    command = [
        ffmpeg, "-hide_banner", "-y", "-i", str(video_path), "-i", str(subtitle_path),
        "-map", "0:v:0", "-map", "0:a:0?", "-map", "1:s:0",
        "-c:v", "copy", "-c:a", "copy", "-c:s", "srt",
        "-metadata:s:s:0", "language=chi",
        "-metadata:s:s:0", "title=简体中文",
        "-disposition:s:0", "default", str(out_path),
    ]
    try:
        code, output = _run(command, timeout=timeout, cancel_event=cancel_event)
    except OSError as exc:
        out_path.unlink(missing_ok=True)
        return False, f"无法启动 ffmpeg：{exc}"
    if code != 0:
        try:
            out_path.unlink(missing_ok=True)
        except OSError:
            pass
        reason = "用户取消" if code == -8 else "封装超时" if code == -9 else output[-1200:]
        return False, reason
    return True, output


def verify(out_path, src_path, src_dur, ffmpeg="ffmpeg"):
    output = Path(out_path)
    if not output.is_file():
        return False, "输出文件不存在"
    probe = probe_streams(output, ffmpeg)
    if not probe["has_chi_default"]:
        output.unlink(missing_ok=True)
        return False, "未找到默认简体中文字幕轨"
    if src_dur and abs(probe["duration"] - src_dur) > max(DUR_TOL_MIN, src_dur * DUR_TOL_RATIO):
        output.unlink(missing_ok=True)
        return False, "成品时长与源视频差异过大"
    if output.stat().st_size < Path(src_path).stat().st_size * 0.90:
        output.unlink(missing_ok=True)
        return False, "成品体积小于源视频的 90%"
    return True, ""


def move_file(source, destination):
    from .subtitle import uniq_path

    source, destination = Path(source), Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    target = Path(uniq_path(destination / source.name))
    return shutil.move(str(source), str(target))
