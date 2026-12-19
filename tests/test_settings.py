import tempfile
import unittest
from pathlib import Path

from caspartu import settings


class Settings(unittest.TestCase):
    def test_defaults_when_missing_or_broken(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "settings.json"
            self.assertEqual(settings.load(path), settings.DEFAULTS)
            path.write_text("{ no es json")
            self.assertEqual(settings.load(path), settings.DEFAULTS)

    def test_roundtrip_and_cleaning(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "settings.json"
            settings.save({"download_dir": raw, "ask_download_location": True, "otra": 1}, path)
            self.assertEqual(settings.load(path), {**settings.DEFAULTS, "download_dir": raw, "ask_download_location": True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_relative_or_invalid_folder_is_ignored(self):
        self.assertEqual(settings.clean({"download_dir": "relative/x"})["download_dir"], "")
        self.assertEqual(settings.clean({"download_dir": 5, "ask_download_location": "yes"}), settings.DEFAULTS)

    def test_download_dir_uses_configured_folder_or_falls_back(self):
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "nueva"
            self.assertEqual(settings.download_dir({"download_dir": str(target)}), target)
            self.assertTrue(target.is_dir())
        self.assertEqual(settings.download_dir({"download_dir": ""}), settings.system_download_dir())
        self.assertEqual(settings.download_dir({"download_dir": "/proc/not-allowed"}), settings.system_download_dir())


    def test_zoom_steps(self):
        self.assertEqual(settings.zoom_step(1.0, 1), 1.1)
        self.assertEqual(settings.zoom_step(1.0, -1), 0.9)
        self.assertEqual(settings.zoom_step(5.0, 1), 5.0)
        self.assertEqual(settings.zoom_step(0.25, -1), 0.25)
        self.assertEqual(settings.clean({"zoom_factor": 1.27})["zoom_factor"], 1.25)
        self.assertEqual(settings.clean({"zoom_factor": "x"})["zoom_factor"], 1.0)


if __name__ == "__main__":
    unittest.main()
