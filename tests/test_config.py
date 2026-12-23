import tempfile
import unittest
from pathlib import Path

from core.config import Config


class ConfigTests(unittest.TestCase):
    def test_first_load_creates_default_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = Config(path).load()
            self.assertTrue(path.is_file())
            self.assertEqual(config.get("download_threads"), 2)
            self.assertTrue(config.get("use_subtitlecat"))
            self.assertFalse(config.get("use_opensubtitles"))
            self.assertFalse(config.get("use_subdl"))

    def test_roundtrip_and_chainable_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            config = Config(path)
            config.set("http_gap", 2.4)
            config.set("schedule_days", ["周一", "周四"])
            config.save()
            loaded = Config(path).load()
            self.assertIsInstance(loaded, Config)
            self.assertEqual(loaded.get("http_gap"), 2.4)
            self.assertEqual(loaded.get("schedule_days"), ["周一", "周四"])

    def test_utf8_bom_is_supported(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"mode":"mux"}', encoding="utf-8-sig")
            self.assertEqual(Config(path).load().get("mode"), "mux")

    def test_legacy_config_keeps_proxy_preferences_and_migrates_retry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(
                '{"use_proxy":true,"proxy":"http://127.0.0.1:20085","retry":0}',
                encoding="utf-8",
            )
            config = Config(path).load()
            self.assertTrue(config.get("use_proxy"))
            self.assertEqual(config.get("proxy"), "http://127.0.0.1:20085")
            self.assertEqual(config.get("retry"), 2)

    def test_explicit_no_retry_is_preserved_in_current_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text('{"config_version":3,"retry":0}', encoding="utf-8")
            config = Config(path).load()
            self.assertEqual(config.get("retry"), 0)

    def test_proxy_defaults_to_disabled_and_can_be_enabled(self):
        config = Config()
        self.assertFalse(config.get("use_proxy"))
        self.assertEqual(config.get("proxy"), "http://127.0.0.1:20085")
        config.set("use_proxy", True)
        self.assertTrue(config.get("use_proxy"))


if __name__ == "__main__":
    unittest.main()
