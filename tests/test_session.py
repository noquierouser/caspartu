import json
import stat
import tempfile
import unittest
from pathlib import Path

from caspartu import session


class SessionFile(unittest.TestCase):
    def test_round_trip_keeps_only_canva_tabs(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sub" / "session.json"
            session.save(
                {
                    "tabs": [
                        {"url": "https://www.canva.com/design/DAHXPnY4EzU/x/edit", "title": "My design"},
                        {"url": "https://example.com/", "title": "ajeno"},
                        {"url": "file:///etc/passwd", "title": "malo"},
                        "basura",
                    ],
                    "window": {"width": 1200, "height": 800, "maximized": True},
                },
                path,
            )
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            loaded = session.load(path)
            self.assertEqual(loaded["tabs"], [{"url": "https://www.canva.com/design/DAHXPnY4EzU/x/edit", "title": "My design"}])
            self.assertEqual(loaded["window"], {"width": 1200, "height": 800, "maximized": True})

    def test_missing_or_broken_file_gives_empty_session(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "session.json"
            self.assertEqual(session.load(path), {"tabs": [], "window": {}})
            path.write_text("{no es json")
            self.assertEqual(session.load(path), {"tabs": [], "window": {}})
            path.write_text(json.dumps({"tabs": "x", "window": {"width": 5, "height": 5}}))
            self.assertEqual(session.load(path), {"tabs": [], "window": {}})

    def test_tab_limit(self):
        tabs = [{"url": f"https://www.canva.com/folder/{n}", "title": ""} for n in range(50)]
        self.assertEqual(len(session.clean({"tabs": tabs})["tabs"]), session.MAX_TABS)


if __name__ == "__main__":
    unittest.main()
