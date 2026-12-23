import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from core.subtitle import (
    Http, SITE, SubtitleCatSource, _safe_url, extract_codes, fetch_subtitle, fix_text_timeline,
    shift_srt, strip_ads, validate_subtitle,
)


class ExtractCodesTests(unittest.TestCase):
    def test_examples(self):
        cases = {
            "LAFBD-41_4K.mp4": ["LAFBD-41", "LAFBD-041"],
            "[ThZu.Cc]AVOP-127.mp4": ["AVOP-127"],
            "HNDS-069-C.mp4": ["HNDS-069", "HNDS-69"],
            "START-663-UC.mp4": ["START-663"],
            "hhd800.com@ABC-123.mp4": ["ABC-123"],
            "123456-789.mp4": ["123456-789"],
            "fhd-ssis-001-4k.mp4": ["SSIS-001"],
            "测试视频.mp4": [],
        }
        for filename, expected in cases.items():
            with self.subTest(filename=filename):
                self.assertEqual(extract_codes(filename), expected)

    def test_fc2_and_date_code(self):
        self.assertEqual(extract_codes("FC2PPV-1234567.mkv"),
                         ["FC2PPV-1234567", "FC2-PPV-1234567", "FC2-1234567"])
        self.assertEqual(extract_codes("123456-78.mp4"), ["123456-78"])


class SubtitleTextTests(unittest.TestCase):
    def test_ads_removed_and_sequences_renumbered(self):
        source = "1\n00:00:01,000 --> 00:00:02,000\n保留字幕内容\n\n2\n00:00:03,000 --> 00:00:04,000\nSubtitleCat advertisement\n\n3\n00:00:05,000 --> 00:00:06,000\n另一个有效中文字幕\n"
        result = strip_ads(source)
        self.assertIn("1\n00:00:01,000", result)
        self.assertIn("2\n00:00:05,000", result)
        self.assertNotIn("SubtitleCat", result)

    def test_validation_and_shift(self):
        text = "1\n00:00:01,000 --> 00:00:03,000\n" + ("这是有效的中文字幕内容。" * 5) + "\n"
        self.assertTrue(validate_subtitle(text, 3)[0])
        self.assertIn("00:00:00,000 --> 00:00:02,000", shift_srt(text, 1))

    def test_fix_timeline_crops_end(self):
        text = (
            "1\n00:00:01,000 --> 00:00:02,000\n首条字幕\n\n"
            "2\n00:00:03,000 --> 00:00:10,000\n末条字幕\n"
        )
        result, note = fix_text_timeline(text, 5)
        self.assertIn("00:00:04,900", result)
        self.assertIn("00:00:01,000 --> 00:00:02,000", result)
        self.assertTrue(note)


class SubtitleSearchTests(unittest.TestCase):
    class FakeHttp:
        def __init__(self, pages):
            self.pages = pages
            self.urls = []

        def get(self, url):
            self.urls.append(url)
            if url not in self.pages:
                raise RuntimeError(f"no fixture for {url}")
            return self.pages[url]

    def test_subtitlecat_search_and_diagnostics_report_each_stage(self):
        search_url = f"{SITE}/index.php?search=STARS-209"
        detail_url = f"{SITE}/subs/stars-209.html"
        download_url = f"{SITE}/download/zh.srt"
        subtitle = (
            "1\n00:00:01,000 --> 00:00:02,000\n"
            + "这是有效的简体中文字幕内容。" * 5
            + "\n"
        )
        client = self.FakeHttp({
            search_url: b'<a href="/subs/stars-209.html" title="STARS-209 Chinese">sub</a>',
            detail_url: '<a href="/download/zh.srt">简体中文</a>'.encode("utf-8"),
            download_url: subtitle.encode("utf-8"),
        })
        diagnostics = []
        text, note = fetch_subtitle(
            "STARS-209.FHD.mp4", 0, client,
            diagnostic=lambda level, message: diagnostics.append((level, message)),
        )
        self.assertIn("有效的简体中文字幕", text)
        self.assertIn("STARS-209", note)
        self.assertEqual(client.urls, [search_url, detail_url, download_url])
        messages = "\n".join(message for _, message in diagnostics)
        self.assertIn("提取番号=STARS-209", messages)
        self.assertIn("符合详情页规则", messages)
        self.assertIn("找到中文字幕链接", messages)
        self.assertIn("通过校验", messages)

    def test_search_diagnostics_distinguish_empty_result_page(self):
        client = self.FakeHttp({
            f"{SITE}/index.php?search=STARS-209": b"<html><body>No matching anchors</body></html>"
        })
        diagnostics = []
        results = SubtitleCatSource().search(
            "STARS-209", client,
            diagnostic=lambda level, message: diagnostics.append((level, message)),
        )
        self.assertEqual(results, [])
        self.assertTrue(any("0 个链接" in message for _, message in diagnostics))
        self.assertTrue(any("没有匹配候选" in message for _, message in diagnostics))

    def test_subtitlecat_search_accepts_nested_subs_path(self):
        url = f"{SITE}/index.php?search=STARS-145"
        result_url = (
            f"{SITE}/subs/321/"
            "hdd600.com%40STARS-145_UNCENSORED_LEAKED_NOWATERMARK.html"
        )
        client = self.FakeHttp({
            url: (
                '<a href="/subs/321/hdd600.com%40STARS-145_'
                'UNCENSORED_LEAKED_NOWATERMARK.html">'
                "STARS-145 简体中文</a>"
            ).encode("utf-8")
        })
        results = SubtitleCatSource().search("STARS-145", http=client)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["rel"], result_url)

    def test_fetch_accepts_an_additional_source_adapter(self):
        class CustomSource:
            name = "FixtureSource"

            def search(self, code, http=None, diagnostic=None):
                self.asserted_code = code
                return [{"rel": "fixture://detail", "title": f"{code} zh-CN"}]

            def subtitle_url(self, rel, http=None, diagnostic=None):
                return "fixture://subtitle"

        source = CustomSource()
        client = self.FakeHttp({
            "fixture://subtitle": (
                "1\n00:00:01,000 --> 00:00:02,000\n"
                + "这是有效的简体中文字幕内容。" * 5 + "\n"
            ).encode("utf-8")
        })
        diagnostics = []
        text, note = fetch_subtitle(
            "STARS-209.FHD.mp4", 0, client,
            diagnostic=lambda level, message: diagnostics.append((level, message)),
            sources=[source],
        )
        self.assertIn("有效的简体中文字幕", text)
        self.assertIn("STARS-209", note)
        self.assertEqual(source.asserted_code, "STARS-209")
        self.assertTrue(any("FixtureSource" in message for _, message in diagnostics))

    def test_diagnostic_urls_redact_credential_parameters(self):
        safe = _safe_url("https://example.test/search?q=STARS-209&access_token=secret")
        self.assertIn("q=STARS-209", safe)
        self.assertIn("access_token=%5Bredacted%5D", safe)
        self.assertNotIn("secret", safe)

    def test_http_retries_transient_connection_reset(self):
        diagnostics = []
        http = Http(
            use_proxy=False,
            gap=0,
            retry=2,
            diagnostic=lambda level, message: diagnostics.append((level, message)),
        )
        responses = [
            urllib.error.URLError(ConnectionResetError(10054, "connection reset")),
            b"ok",
        ]

        def fake_open(*args, **kwargs):
            result = responses.pop(0)
            if isinstance(result, Exception):
                raise result

            class Response:
                def __enter__(self):
                    return self

                def __exit__(self, *exc):
                    return False

                def read(self):
                    return result

            return Response()

        with patch.object(http.opener, "open", side_effect=fake_open), patch(
                "core.subtitle.time.sleep"):
            self.assertEqual(http.get("https://example.test"), b"ok")
        self.assertTrue(any("后重试" in message for _, message in diagnostics))
        self.assertEqual(len(responses), 0)

    def test_http_proxy_is_optional_and_uses_configured_address(self):
        direct = Http(use_proxy=False, proxy="http://127.0.0.1:7890")
        proxied = Http(use_proxy=True, proxy="http://127.0.0.1:7890")
        direct_handlers = [h for h in direct.opener.handlers
                           if isinstance(h, urllib.request.ProxyHandler)]
        proxy_handler = next(h for h in proxied.opener.handlers
                             if isinstance(h, urllib.request.ProxyHandler))
        self.assertEqual(direct_handlers, [])
        self.assertEqual(proxy_handler.proxies, {
            "http": "http://127.0.0.1:7890",
            "https": "http://127.0.0.1:7890",
        })


if __name__ == "__main__":
    unittest.main()
