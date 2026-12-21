import unittest

from core.subtitle import extract_codes, fix_text_timeline, shift_srt, strip_ads, validate_subtitle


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


if __name__ == "__main__":
    unittest.main()
