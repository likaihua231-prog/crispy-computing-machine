import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.engine import scan


class ScanTests(unittest.TestCase):
    def test_mode_filters_and_subtitle_priority(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "without.mkv").write_bytes(b"video")
            (root / "with.mp4").write_bytes(b"video")
            (root / "with.srt").write_text("1\n", encoding="utf-8")
            (root / "with.zh.ass").write_text("subtitle", encoding="utf-8")
            (root / "ignore.txt").write_text("not a video", encoding="utf-8")
            with patch("core.engine.mux.video_duration", return_value=42.0):
                fetch_tasks = scan([directory], "fetch")
                mux_tasks = scan([directory], "mux")
                full_tasks = scan([directory], "full")
            self.assertEqual([task.name for task in fetch_tasks], ["without.mkv"])
            self.assertEqual([task.name for task in mux_tasks], ["with.mp4"])
            self.assertEqual(len(full_tasks), 2)
            self.assertEqual(Path(mux_tasks[0].sub_path).name, "with.zh.ass")
            self.assertEqual(mux_tasks[0].dur, 42.0)
            self.assertIn(str(root / "with.srt"), mux_tasks[0].allsubs)

    def test_subtitlecat_language_suffix_is_recognized(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "STARS-209.FHD.mp4").write_bytes(b"video")
            subtitle = root / "STARS-209.FHD-zh-CN.srt"
            subtitle.write_text("subtitle", encoding="utf-8")
            with patch("core.engine.mux.video_duration", return_value=42.0):
                tasks = scan([directory], "mux")
            self.assertEqual(len(tasks), 1)
            self.assertEqual(Path(tasks[0].sub_path), subtitle)

    def test_subtitle_matches_by_code_with_extra_prefix_and_suffix(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "STARS-209.FHD.mp4").write_bytes(b"video")
            subtitle = root / "[ReleaseTeam] STARS-209.1080p.zh-CN.srt"
            subtitle.write_text("subtitle", encoding="utf-8")
            with patch("core.engine.mux.video_duration", return_value=42.0):
                tasks = scan([directory], "mux")
            self.assertEqual(len(tasks), 1)
            self.assertEqual(Path(tasks[0].sub_path), subtitle)

    def test_exact_name_has_priority_over_other_same_code_subtitles(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "STARS-209.FHD.mp4").write_bytes(b"video")
            preferred = root / "STARS-209.FHD.srt"
            preferred.write_text("exact", encoding="utf-8")
            (root / "[ReleaseTeam] STARS-209.1080p.srt").write_text(
                "release", encoding="utf-8")
            with patch("core.engine.mux.video_duration", return_value=42.0):
                tasks = scan([directory], "mux")
            self.assertEqual(Path(tasks[0].sub_path), preferred)


if __name__ == "__main__":
    unittest.main()
