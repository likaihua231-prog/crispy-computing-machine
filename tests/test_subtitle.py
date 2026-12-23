import unittest
import urllib.error
import urllib.request
from unittest.mock import patch

from core.subtitle import (
    Http, OpenSubtitlesSource, SITE, SubtitleCatSource, SubDLSource,
    _encode_url, _safe_error, _safe_url, extract_codes, fetch_subtitle,
    fix_text_timeline, shift_srt, strip_ads, validate_subtitle,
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
            self.headers = []

        def get(self, url, headers=None):
            self.urls.append(url)
            self.headers.append(headers or {})
            if url not in self.pages:
                raise RuntimeError(f"no fixture for {url}")
            return self.pages[url]

        def post_json(self, url, payload, headers=None):
            self.urls.append(url)
            self.headers.append(headers or {})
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

    def test_opensubtitles_source_searches_exact_code_and_resolves_download_link(self):
        source = OpenSubtitlesSource("test-api-key")
        query_url = (
            f"{source.api}/subtitles?query=STARS-209&languages=zh"
            "&order_by=download_count&order_direction=desc"
        )
        download_api = f"{source.api}/download"
        client = self.FakeHttp({
            query_url: (
                '{"data":['
                '{"attributes":{"release":"STARS-209 Chinese",'
                '"files":[{"file_id":321,"file_name":"STARS-209.zh.srt"}]}},'
                '{"attributes":{"release":"STARS-2099 Chinese",'
                '"files":[{"file_id":322,"file_name":"unrelated.srt"}]}}]}'
            ).encode(),
            download_api: b'{"link":"https://download.example/subtitle.zip"}',
        })
        results = source.search("STARS-209", client)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["rel"], "321")
        self.assertEqual(source.subtitle_url(results[0]["rel"], client),
                         "https://download.example/subtitle.zip")
        self.assertEqual(client.headers[0]["Api-Key"], "test-api-key")
        self.assertEqual(client.headers[1]["Api-Key"], "test-api-key")

    def test_opensubtitles_source_requires_api_key(self):
        with self.assertRaisesRegex(RuntimeError, "API Key"):
            OpenSubtitlesSource("").search("STARS-209", self.FakeHttp({}))

    def test_subdl_source_filters_to_matching_chinese_candidate(self):
        source = SubDLSource("subdl-test-key")
        query = (
            f"{source.api}?api_key=subdl-test-key&film_name=STARS-209"
            "&languages=ZH&type=movie&subs_per_page=30"
        )
        client = self.FakeHttp({
            query: (
                '{"status":true,"subtitles":['
                '{"language":"ZH","release_name":"STARS-209 Chinese",'
                '"url":"/subtitle/12345.zip"},'
                '{"language":"EN","release_name":"STARS-209 English",'
                '"url":"/subtitle/12346.zip"},'
                '{"language":"ZH","release_name":"STARS-2090 Chinese",'
                '"url":"/subtitle/12347.zip"}]}'
            ).encode(),
        })
        results = source.search("STARS-209", client)
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["rel"], "/subtitle/12345.zip")
        self.assertEqual(source.subtitle_url(results[0]["rel"]),
                         "https://dl.subdl.com/subtitle/12345.zip")

    def test_http_redacts_api_key_from_errors(self):
        safe = _safe_error(
            "HTTP 401 for https://example.test/search?api_key=private-subdl-key"
        )
        self.assertIn("api_key=[redacted]", safe)
        self.assertNotIn("private-subdl-key", safe)

    def test_fetch_logs_subtitle_end_difference_without_using_it_as_shift(self):
        source = self._fixture_source()
        subtitle = (
            "1\n00:00:01,000 --> 00:00:02,000\n"
            + "这是有效的简体中文字幕内容。" * 5 + "\n"
        )
        client = self.FakeHttp({"fixture://subtitle": subtitle.encode()})
        diagnostics = []
        fetch_subtitle(
            "STARS-209.mp4", 5, client, sources=[source],
            diagnostic=lambda level, message: diagnostics.append(message),
        )
        self.assertTrue(any("差值=-3.0s" in message for message in diagnostics))

    @staticmethod
    def _fixture_source():
        class FixtureSource:
            name = "FixtureSource"

            def search(self, code, http=None, diagnostic=None):
                return [{"rel": "detail", "title": code}]

            def subtitle_url(self, rel, http=None, diagnostic=None):
                return "fixture://subtitle"

        return FixtureSource()

    def test_diagnostic_urls_redact_credential_parameters(self):
        safe = _safe_url("https://example.test/search?q=STARS-209&access_token=secret")
        self.assertIn("q=STARS-209", safe)
        self.assertIn("access_token=%5Bredacted%5D", safe)
        self.assertNotIn("secret", safe)

    def test_url_path_encodes_spaces_and_unicode_and_preserves_escapes(self):
        url = "https://example.test/subs/字幕 甲%20.srt?lang=中文"
        self.assertEqual(
            _encode_url(url),
            "https://example.test/subs/%E5%AD%97%E5%B9%95%20%E7%94%B2%20.srt"
            "?lang=%E4%B8%AD%E6%96%87",
        )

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

    def test_http_does_not_retry_not_found(self):
        http = Http(use_proxy=False, gap=0, retry=2)
        error = urllib.error.HTTPError(
            "https://example.test/missing.srt", 404, "Not Found", {}, None,
        )
        with patch.object(http.opener, "open", side_effect=error) as open_request:
            with self.assertRaisesRegex(RuntimeError, "404"):
                http.get("https://example.test/missing.srt")
        open_request.assert_called_once()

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
