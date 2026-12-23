import html
import io
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from html.parser import HTMLParser
from pathlib import Path
from typing import Protocol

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


def _report(diagnostic, level, message):
    if diagnostic:
        diagnostic(level, message)


def _safe_url(url):
    parts = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parts.query, keep_blank_values=True)
    safe_query = [
        (key, "[redacted]" if re.search(r"token|key|secret|password|auth|signature", key, re.I)
         else value)
        for key, value in query
    ]
    return urllib.parse.urlunsplit((
        parts.scheme, parts.netloc, parts.path,
        urllib.parse.urlencode(safe_query), parts.fragment,
    ))


def _encode_url(url):
    parts = urllib.parse.urlsplit(url)
    path = urllib.parse.quote(parts.path, safe="/%:@!$&'()*+,;=-._~")
    query = urllib.parse.quote(parts.query, safe=";/?:@&=+$,!~*'()-%._")
    return urllib.parse.urlunsplit((
        parts.scheme, parts.netloc, path, query, parts.fragment,
    ))


def _safe_error(error):
    return re.sub(
        r"(?i)([?&](?:api_key|key|token)=)[^&\s]+",
        r"\1[redacted]",
        str(error),
    )


class SubtitleSource(Protocol):
    name: str

    def search(self, code, http=None, diagnostic=None):
        ...

    def subtitle_url(self, rel, http=None, diagnostic=None):
        ...


class Http:
    def __init__(self, use_proxy=True, proxy="", gap=1.2, retry=2, diagnostic=None):
        handlers = []
        if use_proxy and proxy:
            handlers.append(urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
        else:
            handlers.append(urllib.request.ProxyHandler({}))
        self.opener = urllib.request.build_opener(*handlers)
        self.gap = max(0.0, float(gap))
        self.retry = max(0, int(retry))
        self.diagnostic = diagnostic
        self._last_request = 0.0
        self._operation_started = time.monotonic()
        self.total_timeout = 40 * 60
        self._lock = threading.Lock()
        self.headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        }

    def get(self, url, timeout=60, headers=None):
        return self._request(url, timeout=timeout, headers=headers)

    def post_json(self, url, payload, timeout=60, headers=None):
        request_headers = dict(headers or {})
        request_headers.setdefault("Content-Type", "application/json")
        body = json.dumps(payload).encode("utf-8")
        return self._request(url, timeout=timeout, headers=request_headers, data=body)

    def _request(self, url, timeout=60, headers=None, data=None):
        url = _encode_url(url)
        error = None
        for attempt in range(self.retry + 1):
            if time.monotonic() - self._operation_started > self.total_timeout:
                raise TimeoutError("字幕搜索总操作超时（40 分钟）")
            with self._lock:
                delay = self.gap - (time.monotonic() - self._last_request)
                if delay > 0:
                    time.sleep(delay)
                self._last_request = time.monotonic()
            request_headers = dict(self.headers)
            request_headers.update(headers or {})
            request = urllib.request.Request(url, data=data, headers=request_headers)
            try:
                with self.opener.open(request, timeout=timeout) as response:
                    return response.read()
            except urllib.error.HTTPError as exc:
                error = exc
                if exc.code not in {408, 425, 429, 500, 502, 503, 504}:
                    safe_error = _safe_error(exc)
                    _report(
                        self.diagnostic,
                        "error",
                        f"HTTP 请求失败（不重试，HTTP {exc.code}）：{safe_error}",
                    )
                    raise RuntimeError(f"HTTP 请求失败：{safe_error}") from exc
                if attempt < self.retry:
                    delay = min(2 ** (attempt + 1), 8)
                    safe_error = _safe_error(exc)
                    _report(
                        self.diagnostic,
                        "warn",
                        f"HTTP 请求失败（第 {attempt + 1}/{self.retry + 1} 次）："
                        f"{safe_error}；"
                        f"{delay} 秒后重试",
                    )
                    time.sleep(delay)
                else:
                    _report(
                        self.diagnostic,
                        "error",
                        f"HTTP 请求重试 {self.retry} 次后仍失败：{_safe_error(exc)}",
                    )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                error = exc
                if attempt < self.retry:
                    delay = min(2 ** (attempt + 1), 8)
                    _report(
                        self.diagnostic,
                        "warn",
                        f"HTTP 请求失败（第 {attempt + 1}/{self.retry + 1} 次）："
                        f"{_safe_error(exc)}；"
                        f"{delay} 秒后重试",
                    )
                    time.sleep(delay)
                else:
                    _report(
                        self.diagnostic,
                        "error",
                        f"HTTP 请求重试 {self.retry} 次后仍失败：{_safe_error(exc)}",
                    )
        safe_error = _safe_error(error)
        raise RuntimeError(f"HTTP 请求失败：{safe_error}") from error


def _title_key(title):
    return re.sub(r"[^A-Z0-9]", "", html.unescape(title).upper())


def sc_search(code, http=None):
    return SubtitleCatSource().search(code, http=http)


class SubtitleCatSource:
    name = "SubtitleCat"

    def search(self, code, http=None, diagnostic=None):
        client = http or Http()
        url = f"{SITE}/index.php?search={urllib.parse.quote(code)}"
        _report(diagnostic, "info", f"[{self.name}] 搜索番号 {code}：{_safe_url(url)}")
        try:
            page = client.get(url)
        except RuntimeError as exc:
            _report(diagnostic, "error", f"[{self.name}] 搜索页请求失败：{exc}")
            raise
        page_text = page.decode("utf-8", errors="replace")
        parser = _AnchorParser()
        parser.feed(page_text)
        detail_links = [
            anchor for anchor in parser.anchors
            if re.search(
                r"(?:^|/)subs/(?:[^/?#]+/)*[^/?#]+\.html(?:[?#]|$)",
                anchor["attrs"].get("href", ""),
                re.I,
            )
        ]
        _report(diagnostic, "info",
                f"[{self.name}] 搜索页返回 {len(page)} 字节，共解析到 "
                f"{len(parser.anchors)} 个链接，"
                f"其中 {len(detail_links)} 个符合详情页规则")
        if re.search(r"captcha|verify you are human|access denied|cloudflare", page_text, re.I):
            _report(diagnostic, "warn",
                    f"[{self.name}] 搜索页疑似返回验证/拦截页面，而非正常搜索结果")
        candidates = []
        target = _title_key(code)
        for anchor in detail_links:
            href = anchor["attrs"].get("href", "")
            title = html.unescape(anchor["attrs"].get("title", "") or anchor["text"]).strip()
            key = _title_key(title)
            score = 100 if key == target else 80 if key.startswith(target) else 60 if target in key else 0
            if re.search(r"zh|chinese|简体|中文", title, re.I):
                score += 10
            if score:
                candidates.append((score, urllib.parse.urljoin(SITE, href), title))
        candidates.sort(key=lambda item: item[0], reverse=True)
        results = [{"rel": rel, "title": title} for _, rel, title in candidates[:4]]
        if results:
            _report(diagnostic, "info",
                    f"[{self.name}] 找到 {len(results)} 个候选详情页："
                    + "；".join(item["title"] or item["rel"] for item in results))
        else:
            _report(diagnostic, "warn",
                    f"[{self.name}] 没有匹配候选；请检查页面结构、搜索结果标题或番号")
        return results

    def subtitle_url(self, rel, http=None, diagnostic=None):
        client = http or Http()
        url = urllib.parse.urljoin(SITE, rel)
        _report(diagnostic, "info", f"[{self.name}] 检查详情页：{url}")
        try:
            page = client.get(url)
        except RuntimeError as exc:
            _report(diagnostic, "error", f"[{self.name}] 详情页请求失败：{exc}")
            raise
        parser = _AnchorParser()
        parser.feed(page.decode("utf-8", errors="replace"))
        _report(diagnostic, "info",
                f"[{self.name}] 详情页返回 {len(page)} 字节，解析到 {len(parser.anchors)} 个链接")
        for anchor in parser.anchors:
            href = anchor["attrs"].get("href", "")
            if re.search(r"(?:zh-CN|zh)\.srt(?:$|[?#])", href, re.I):
                result = urllib.parse.urljoin(SITE, href)
                _report(diagnostic, "info",
                        f"[{self.name}] 找到中文字幕链接：{_safe_url(result)}")
                return result
        _report(diagnostic, "warn", f"[{self.name}] 详情页没有找到 zh-CN.srt 或 zh.srt 链接")
        return None


class OpenSubtitlesSource:
    name = "OpenSubtitles"
    api = "https://api.opensubtitles.com/api/v1"
    user_agent = "SubtitleMux/1.0"

    def __init__(self, api_key):
        self.api_key = str(api_key or "").strip()

    def _headers(self):
        if not self.api_key:
            raise RuntimeError("未配置 OpenSubtitles API Key")
        return {
            "Api-Key": self.api_key,
            "User-Agent": self.user_agent,
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def search(self, code, http=None, diagnostic=None):
        client = http or Http()
        params = urllib.parse.urlencode({
            "query": code,
            "languages": "zh",
            "order_by": "download_count",
            "order_direction": "desc",
        })
        url = f"{self.api}/subtitles?{params}"
        _report(diagnostic, "info", f"[{self.name}] 搜索番号 {code}")
        payload = client.get(url, headers=self._headers())
        try:
            response = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("OpenSubtitles 返回了无效 JSON") from exc
        if not isinstance(response, dict) or not isinstance(response.get("data"), list):
            raise RuntimeError("OpenSubtitles 返回格式异常")

        wanted = {
            re.sub(r"[^A-Z0-9]", "", candidate.upper())
            for candidate in extract_codes(f"{code}.mp4")
        }
        results = []
        for item in response["data"]:
            if not isinstance(item, dict):
                continue
            attributes = item.get("attributes") or {}
            files = attributes.get("files") or []
            details = attributes.get("feature_details") or {}
            title = " ".join(str(value or "") for value in (
                attributes.get("release"), details.get("title"),
                details.get("original_title"),
                *(item.get("file_name") for item in files if isinstance(item, dict)),
            ))
            found = {
                re.sub(r"[^A-Z0-9]", "", match.group(0).upper())
                for match in CODE_RE.finditer(title)
            }
            if not wanted.intersection(found):
                continue
            for subtitle_file in files:
                file_id = subtitle_file.get("file_id") if isinstance(subtitle_file, dict) else None
                if file_id is None:
                    continue
                filename = str(subtitle_file.get("file_name") or title or code)
                results.append({
                    "rel": str(file_id),
                    "title": filename,
                })
        _report(diagnostic, "info", f"[{self.name}] 找到 {len(results)} 个番号匹配候选")
        return results

    def subtitle_url(self, rel, http=None, diagnostic=None):
        client = http or Http()
        if not str(rel).isdigit():
            raise ValueError("OpenSubtitles 字幕文件编号无效")
        payload = client.post_json(
            f"{self.api}/download",
            {"file_id": int(rel)},
            headers=self._headers(),
        )
        try:
            response = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("OpenSubtitles 下载接口返回了无效 JSON") from exc
        url = response.get("link") if isinstance(response, dict) else None
        if not isinstance(url, str) or not url.startswith(("https://", "http://")):
            raise RuntimeError("OpenSubtitles 未返回有效下载链接（可能是配额或权限限制）")
        return url


class SubDLSource:
    name = "SubDL"
    api = "https://api.subdl.com/api/v1/subtitles"
    download_host = "https://dl.subdl.com"

    def __init__(self, api_key):
        self.api_key = str(api_key or "").strip()

    def search(self, code, http=None, diagnostic=None):
        if not self.api_key:
            raise RuntimeError("未配置 SubDL API Key")
        client = http or Http()
        params = urllib.parse.urlencode({
            "api_key": self.api_key,
            "film_name": code,
            "languages": "ZH",
            "type": "movie",
            "subs_per_page": 30,
        })
        url = f"{self.api}?{params}"
        _report(diagnostic, "info", f"[{self.name}] 搜索番号 {code}")
        payload = client.get(url, headers={"Accept": "application/json"})
        try:
            response = json.loads(payload.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("SubDL 返回了无效 JSON") from exc
        if not isinstance(response, dict) or response.get("status") is not True:
            error = response.get("error") if isinstance(response, dict) else None
            raise RuntimeError(f"SubDL 搜索失败：{_safe_error(error or '返回格式异常')}")
        subtitles = response.get("subtitles")
        if not isinstance(subtitles, list):
            raise RuntimeError("SubDL 返回格式异常")

        wanted = {
            re.sub(r"[^A-Z0-9]", "", candidate.upper())
            for candidate in extract_codes(f"{code}.mp4")
        }
        results = []
        for item in subtitles:
            if not isinstance(item, dict):
                continue
            language = str(item.get("language") or item.get("lang") or "").upper()
            if not (language == "ZH" or language.startswith(("ZH_", "ZH-"))
                    or "CHINESE" in language):
                continue
            title = str(item.get("release_name") or item.get("name") or "")
            found = {
                re.sub(r"[^A-Z0-9]", "", match.group(0).upper())
                for match in CODE_RE.finditer(title)
            }
            if not wanted.intersection(found):
                continue
            rel = str(item.get("url") or "")
            if not re.fullmatch(r"/subtitle/[A-Za-z0-9._-]+(?:\.zip|\.srt)", rel):
                continue
            results.append({"rel": rel, "title": title or code})
        _report(diagnostic, "info", f"[{self.name}] 找到 {len(results)} 个番号匹配中文字幕候选")
        return results

    def subtitle_url(self, rel, http=None, diagnostic=None):
        if not re.fullmatch(r"/subtitle/[A-Za-z0-9._-]+(?:\.zip|\.srt)", str(rel)):
            raise ValueError("SubDL 字幕下载路径无效")
        return urllib.parse.urljoin(self.download_host, rel)


class SubtitleSearchError(RuntimeError):
    pass


def sc_zh_srt(rel, http=None):
    return SubtitleCatSource().subtitle_url(rel, http=http)


def fetch_subtitle(video_path, duration, http=None, diagnostic=None, sources=None):
    video_path = Path(video_path)
    client = http or Http()
    codes = extract_codes(video_path.name)
    if not codes:
        message = f"无法从文件名提取番号：{video_path.name}"
        _report(diagnostic, "error", message)
        raise SubtitleSearchError(message)
    _report(diagnostic, "info", f"字幕搜索开始：文件={video_path.name}；提取番号={', '.join(codes)}")
    source_list = list(sources) if sources is not None else [SubtitleCatSource()]
    failures = []
    for source in source_list:
        for code in codes:
            try:
                results = source.search(code, http=client, diagnostic=diagnostic)
            except Exception as exc:
                failures.append(f"{source.name} 搜索失败：{exc}")
                continue
            if not results:
                failures.append(f"{source.name} 未解析到番号 {code} 的候选结果")
                continue
            for result in results:
                try:
                    download_url = source.subtitle_url(
                        result["rel"], http=client, diagnostic=diagnostic)
                    if not download_url:
                        failures.append(f"{source.name} 详情页没有简体中文字幕链接：{result['title']}")
                        continue
                    _report(diagnostic, "info",
                            f"[{source.name}] 下载字幕：{_safe_url(download_url)}")
                    payload = client.get(download_url)
                    _report(diagnostic, "info", f"[{source.name}] 下载响应大小：{len(payload)} 字节")
                    if zipfile.is_zipfile(io.BytesIO(payload)):
                        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                            subtitle_names = [
                                name for name in archive.namelist()
                                if Path(name).suffix.casefold() == ".srt"
                                and not name.startswith(("/", "\\"))
                                and ".." not in Path(name).parts
                            ]
                            if not subtitle_names:
                                failures.append(f"{source.name} 下载 ZIP 中没有 SRT 文件")
                                continue
                            payload = archive.read(subtitle_names[0])
                            _report(
                                diagnostic, "info",
                                f"[{source.name}] 已从 ZIP 解出字幕："
                                f"{Path(subtitle_names[0]).name}",
                            )
                    raw = payload.decode("utf-8-sig", errors="replace")
                    if re.search(r"^\s*<(?:!doctype\s+html|html)\b", raw, re.I):
                        failures.append(f"{source.name} 下载返回 HTML 页面而非字幕文件")
                        _report(diagnostic, "warn",
                                f"[{source.name}] 下载链接返回 HTML 页面，而非 SRT 字幕")
                        continue
                    _, _, _, subtitle_end = _subtitle_stats(raw)
                    if duration and subtitle_end is not None:
                        difference = subtitle_end - duration
                        _report(
                            diagnostic,
                            "info",
                            f"[{source.name}] 字幕末条={subtitle_end:.1f}s，"
                            f"视频时长={duration:.1f}s，差值={difference:+.1f}s"
                            "（差值不等同于字幕整体偏移）",
                        )
                    valid, value = validate_subtitle(raw, duration)
                    if not valid:
                        failures.append(f"{source.name} 字幕校验失败：{value}")
                        _report(diagnostic, "warn",
                                f"[{source.name}] 字幕校验失败（{result['title']}）：{value}")
                        continue
                    text, note = fix_text_timeline(value, duration)
                    _report(diagnostic, "success",
                            f"[{source.name}] 字幕下载并通过校验：{result['title']}")
                    return text, f"{code}：{result['title']}" + (f"；{note}" if note else "")
                except Exception as exc:
                    failures.append(f"{source.name} 候选处理失败：{exc}")
                    _report(diagnostic, "error",
                            f"[{source.name}] 候选处理失败（{result.get('title', '')}）：{exc}")
    detail = "；".join(failures[-8:]) or "没有可用字幕源"
    message = f"未找到通过校验的简体中文字幕。诊断：{detail}"
    _report(diagnostic, "error", message)
    raise SubtitleSearchError(message)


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
