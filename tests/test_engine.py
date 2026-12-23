import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.engine import Engine, Task, S_DONE


class EngineTests(unittest.TestCase):
    def test_full_mode_packs_existing_subtitle_without_searching(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            video = root / "STARS-209.mp4"
            subtitle = root / "STARS-209.zh.srt"
            video.write_bytes(b"video")
            subtitle.write_text("subtitle", encoding="utf-8")

            class Config:
                path = root / "config.json"

                @staticmethod
                def get(key, default=None):
                    return {
                        "out_dir": str(root / "output"),
                        "done_dir": str(root / "done"),
                        "log_dir": str(root / "logs"),
                        "move_origin": False,
                        "shift": 0.0,
                        "ffmpeg": "",
                        "use_proxy": False,
                        "retry": 0,
                    }.get(key, default)

            task = Task(
                tid=0, name=video.name, path=str(video), stem=video.stem,
                src_dir=directory, sub_path=str(subtitle), dur=120.0,
            )
            engine = Engine([task], "full", Config())
            with patch("core.engine.fetch_subtitle") as fetch, patch(
                    "core.engine.mux.pack", return_value=(True, "")) as pack, patch(
                    "core.engine.mux.verify", return_value=(True, "")) as verify:
                engine.run()

            fetch.assert_not_called()
            pack.assert_called_once()
            verify.assert_called_once()
            self.assertEqual(task.status, S_DONE)


if __name__ == "__main__":
    unittest.main()
