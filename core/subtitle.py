import html
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path

SITE = "https://www.subtitlecat.com"
VIDEO_EXT = {".mp4", ".mkv", ".mov", ".avi", ".ts", ".wmv", ".flv", ".webm"}
SUB_EXT = {".srt", ".ass", ".ssa"}
SUBTITLE_SUFFIXES = (
    ".zh.srt", ".zh.ass", ".zh-CN.srt", "-zh-CN.srt",
    "-zh.srt", ".srt", ".ass", ".ssa",
)
PREFIX_RE = re.compile(r"^[^@]{0,40}@")
BRACKET_RE = re.compile(r"[\(（\[【][^\)）\]】]{0,20}[\)）\]】]")
TAIL_WORDS = re.compile(
    r"(?i)(?:[-_ .](?:ltx|4k|8k|uncensored|uncen|restored|60fps|30fps|hd|fhd|uhd|c|u|ch|cd\d?|a|b|v\d|full|leak|破解|无码|中文字幕))+$"
)
CODE_RE = re.compile(r"(?P<pre>[A-Za-z]{2,7})[-_ ]?(?P<num>\d{2,7})")
DATECODE_RE = re.compile(r"(?P<num1>\d{6})[-_](?P<num2>\d{2,4})")
STOP_WORDS = {"MP4", "MKV", "AVI", "COM", "WWW", "NET", "X264", "X265", "H264", "H265"}
AD_WORDS = (
    "subtitle nexus", "subtitlecat", "opensubtitles", "subscene", "subhd",
    "字幕库", "字幕组招募",
)
SRT_BLOCK_RE = re.compile(
    r"(?m)(?:^|\n)\s*\d+\s*\n"
    r"(?P<time>\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[,.]\d{3}[^\n]*)\n"
    r"(?P<body>.*?)(?=\n\s*\n|\Z)",
    re.DOTALL,
)
TS_RE = re.compile(r"(\d{2}):(\d{2}):(\d{2})[,.](\d{3})")


def _unique(values):
    return list(dict.fromkeys(values))


def extract_codes(filename):
    name = Path(filename).stem
    name = PREFIX_RE.sub("", name)
    name = BRACKET_RE.sub(" ", name)
    name = TAIL_WORDS.sub("", name).strip(" ._-")
    upper = name.upper()
    fc2_match = re.search(r"\bFC2PPV[-_ ]?(\d{2,7})", upper)
    if fc2_match:
        digits = fc2_match.group(1)
        return [f"FC2PPV-{digits}", f"FC2-PPV-{digits}", f"FC2-{digits}"]
    date_match = DATECODE_RE.search(upper)
    if date_match and date_match.start() == 0:
        return [f"{date_match.group('num1')}-{date_match.group('num2')}"]

    matches = list(CODE_RE.finditer(upper))
    for match in matches:
        prefix, digits = match.group("pre"), match.group("num")
        if prefix in STOP_WORDS:
            continue
        # Ignore quality tags such as FHD and continue to a later real identifier.
        if prefix in {"FHD", "UHD", "HD", "X264", "X265"}:
            continue
        number = int(digits)
        canonical = f"{prefix}-{digits}"
        if prefix == "FC2PPV":
            return _unique([f"FC2PPV-{number}", f"FC2-PPV-{number}", f"FC2-{number}"])
        if len(digits) < 3 and number < 100:
            return _unique([canonical, f"{prefix}-{number:03d}"])
        if len(digits) == 3 and digits.startswith("0") and number >= 10:
            return _unique([canonical, f"{prefix}-{number}"])
        return [canonical]

    date_match = DATECODE_RE.search(upper)
    if date_match:
        return [f"{date_match.group('num1')}-{date_match.group('num2')}"]
    return []


def _seconds(timestamp):
    match = TS_RE.search(timestamp)
    if not match:
        return None
    hours, minutes, seconds, millis = map(int, match.groups())
    return hours * 3600 + minutes * 60 + seconds + millis / 1000


def _timestamp(seconds):
    seconds = max(0.0, seconds)
    millis = int(round(seconds * 1000))
    hours, millis = divmod(millis, 3_600_000)
    minutes, millis = divmod(millis, 60_000)
    secs, millis = divmod(millis, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def _blocks(text):
    return list(SRT_BLOCK_RE.finditer(text.replace("\r\n", "\n").replace("\r", "\n")))


def strip_ads(text):
    kept = []
    for block in _blocks(text):
        body = block.group("body")
        if any(word in body.casefold() for word in AD_WORDS):
            continue
        kept.append((block.group("time"), body.strip()))
    return "".join(f"{i}\n{timing}\n{body}\n\n" for i, (timing, body) in enumerate(kept, 1))


def _subtitle_stats(text):
    cleaned = strip_ads(text)
    cjk = len(re.findall(r"[\u3400-\u9fff]", cleaned))
    visible = len(re.sub(r"\s", "", cleaned))
    endings = [m.group(0).split("-->")[-1].strip() for m in _blocks(cleaned)]
    end = _seconds(endings[-1]) if endings else None
    return cleaned, cjk, visible, end


def validate_subtitle(text, duration):
    cleaned, cjk, visible, end = _subtitle_stats(text)
    if cjk < 20 or not visible or cjk / visible <= 0.02:
        return False, "中文字符不足或字幕内容无效"
    if end is None:
        return False, "字幕时间轴无效"
    if duration and abs(end - duration) > max(60.0, duration * 0.03):
        return False, f"字幕末条与视频时长差异过大（{abs(end - duration):.1f}s）"
    if not _blocks(cleaned):
        return False, "去除推广内容后没有有效字幕"
    return True, cleaned


def fix_text_timeline(text, duration):
    if duration <= 0:
        return text, ""
    blocks = _blocks(text)
    if not blocks:
        return text, ""
    final_end = _seconds(blocks[-1].group("time").split("-->")[-1])
    if final_end is None or final_end <= duration + 0.05:
        return text, ""
    limit = max(0.0, duration - 0.1)
    output = []
    for index, block in enumerate(blocks):
        timing = block.group("time")
        start_text, end_text = [part.strip() for part in timing.split("-->")[:2]]
        start, end = _seconds(start_text), _seconds(end_text)
        if start is None or end is None:
            continue
        if index == 0:
            output.append((start, end, block.group("body").strip()))
            continue
        if start >= limit:
            continue
        output.append((start, min(end, limit), block.group("body").strip()))
    result = "".join(
        f"{i}\n{_timestamp(start)} --> {_timestamp(end)}\n{body}\n\n"
        for i, (start, end, body) in enumerate(output, 1)
        if end > start
    )
    return result, "字幕末条已裁剪至视频结束前"


def _fmt_ts(seconds):
    return _timestamp(seconds)


def shift_srt(text, seconds):
    def replace(match):
        original = match.group(0)
        return _fmt_ts(_seconds(original) - seconds)
    return TS_RE.sub(replace, text)


def apply_shift(path, stem, seconds):
    from .config import app_dir

    work = app_dir() / "work"
    work.mkdir(parents=True, exist_ok=True)
    output = work / f"{stem}.shift.srt"
    output.write_text(shift_srt(Path(path).read_text(encoding="utf-8-sig"), seconds),
                      encoding="utf-8")
    return str(output)


class _AnchorParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.anchors = []
        self.current = None

    def handle_starttag(self, tag, attrs):
        if tag.lower() == "a":
            self.current = {"attrs": dict(attrs), "text": ""}

    def handle_data(self, data):
        if self.current is not None:
            self.current["text"] += data

    def handle_endtag(self, tag):
        if tag.lower() == "a" and self.current is not None:
            self.anchors.append(self.current)
            self.current = None


class Http:
    def __init__(self, use_proxy=True, proxy="", gap=1.2, retry=0):
        handlers = []
        if use_proxy and proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)
        self.gap = max(0.0, float(gap))
        self.retry = max(0, int(retry))
        self._last_request = 0.0
        self._operation_started = time.monotonic()
        self.total_timeout = 40 * 60
        self._lock = threading.Lock()
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }

    def get(self, url, timeout=60):
        error = None
        for attempt in range(self.retry + 1):
            if time.monotonic() - self._operation_started > self.total_timeout:
                raise TimeoutError("字幕搜索总操作超时（40 分钟）")
            with self._lock:
                delay = self.gap - (time.monotonic() - self._last_request)
                if delay > 0:
                    time.sleep(delay)
                self._last_request = time.monotonic()
            request = urllib.request.Request(url, headers=self.headers)
            try:
                with self.opener.open(request, timeout=timeout) as response:
                    return response.read()
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                error = exc
                if attempt < self.retry:
                    time.sleep(min(2 ** attempt, 5))
        raise RuntimeError(f"HTTP 请求失败：{error}") from error


def _title_key(title):
    return re.sub(r"[^A-Z0-9]", "", html.unescape(title).upper())


def sc_search(code, http=None):
    client = http or Http()
    url = f"{SITE}/index.php?search={urllib.parse.quote(code)}"
    parser = _AnchorParser()
    parser.feed(client.get(url).decode("utf-8", errors="replace"))
    candidates = []
    target = _title_key(code)
    for anchor in parser.anchors:
        href = anchor["attrs"].get("href", "")
        if not re.search(r"(?:^|/)subs/[^/]+\.html", href, re.I):
            continue
        title = html.unescape(anchor["attrs"].get("title", "") or anchor["text"]).strip()
        key = _title_key(title)
        score = 100 if key == target else 80 if key.startswith(target) else 60 if target in key else 0
        if re.search(r"zh|chinese|简体|中文", title, re.I):
            score += 10
        if score:
            candidates.append((score, urllib.parse.urljoin(SITE, href), title))
    candidates.sort(key=lambda item: item[0], reverse=True)
    return [{"rel": rel, "title": title} for _, rel, title in candidates[:4]]


def sc_zh_srt(rel, http=None):
    client = http or Http()
    parser = _AnchorParser()
    parser.feed(client.get(urllib.parse.urljoin(SITE, rel)).decode("utf-8", errors="replace"))
    for anchor in parser.anchors:
        href = anchor["attrs"].get("href", "")
        if re.search(r"(?:zh-CN|zh)\.srt(?:$|[?#])", href, re.I):
            return urllib.parse.urljoin(SITE, href)
    return None


def fetch_subtitle(video_path, duration, http=None):
    video_path = Path(video_path)
    client = http or Http()
    for code in extract_codes(video_path.name):
        try:
            results = sc_search(code, client)
        except RuntimeError:
            continue
        for result in results[:4]:
            try:
                download_url = sc_zh_srt(result["rel"], client)
                if not download_url:
                    continue
                raw = client.get(download_url).decode("utf-8-sig", errors="replace")
                valid, value = validate_subtitle(raw, duration)
                if valid:
                    text, note = fix_text_timeline(value, duration)
                    return text, f"{code}：{result['title']}" + (f"；{note}" if note else "")
            except (RuntimeError, ValueError):
                continue
    raise RuntimeError("未找到通过校验的简体中文字幕")


def find_subtitles(video_path):
    path = Path(video_path)
    try:
        candidates = [
            item for item in path.parent.iterdir()
            if item.is_file() and item.suffix.casefold() in SUB_EXT
        ]
    except OSError as exc:
        raise RuntimeError(f"无法读取字幕目录 {path.parent}: {exc}") from exc

    exact_names = {
        (path.stem + suffix).casefold(): index
        for index, suffix in enumerate(SUBTITLE_SUFFIXES)
    }
    video_codes = set(extract_codes(path.name))

    def rank(candidate):
        name = candidate.name.casefold()
        if name in exact_names:
            return (0, exact_names[name], name)
        language_rank = next(
            (index for index, suffix in enumerate(SUBTITLE_SUFFIXES)
             if name.endswith(suffix.casefold())),
            len(SUBTITLE_SUFFIXES),
        )
        return (1, language_rank, name)

    matched = []
    for candidate in candidates:
        if candidate.name.casefold() in exact_names:
            matched.append(candidate)
            continue
        if video_codes and video_codes.intersection(extract_codes(candidate.name)):
            matched.append(candidate)
    return [str(candidate) for candidate in sorted(matched, key=rank)]


def find_subtitle(video_path):
    candidates = find_subtitles(video_path)
    return candidates[0] if candidates else None


def uniq_path(path):
    path = Path(path)
    if not path.exists():
        return str(path)
    for index in range(1, 100000):
        candidate = path.with_name(f"{path.stem} ({index}){path.suffix}")
        if not candidate.exists():
            return str(candidate)
    raise RuntimeError(f"无法为文件分配唯一名称：{path}")
