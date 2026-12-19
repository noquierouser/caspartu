import tempfile
import unittest
from pathlib import Path

from caspartu.migrate import migrate_legacy


def dirs(root: Path) -> dict:
    result = {kind: root / kind for kind in ("config", "data", "cache")}
    for path in result.values():
        path.mkdir()
    return result


class Migration(unittest.TestCase):
    def test_moves_folders_icons_and_link_handler(self):
        with tempfile.TemporaryDirectory() as raw:
            d = dirs(Path(raw))
            (d["config"] / "canva-linux").mkdir()
            (d["config"] / "canva-linux" / "session.json").write_text("{}")
            (d["data"] / "canva-linux" / "QtWebEngine").mkdir(parents=True)
            icons = d["data"] / "icons" / "hicolor" / "48x48" / "apps"
            icons.mkdir(parents=True)
            (icons / "canva-linux.png").write_text("png")
            (icons / "otra-app.png").write_text("png")
            (d["config"] / "mimeapps.list").write_text(
                "[Default Applications]\ntext/html=firefox.desktop\nx-scheme-handler/canva=canva-linux.desktop\n"
            )
            migrate_legacy(d)
            self.assertTrue((d["config"] / "caspartu" / "session.json").is_file())
            self.assertTrue((d["data"] / "caspartu" / "QtWebEngine").is_dir())
            self.assertFalse((d["config"] / "canva-linux").exists())
            self.assertTrue((icons / "caspartu.png").is_file())
            self.assertTrue((icons / "otra-app.png").is_file())
            text = (d["config"] / "mimeapps.list").read_text()
            self.assertIn("x-scheme-handler/canva=caspartu.desktop", text)
            self.assertIn("text/html=firefox.desktop", text)
            self.assertEqual(migrate_legacy(d), [])  # la segunda vez no hay nada que hacer

    def test_never_overwrites_existing_data(self):
        with tempfile.TemporaryDirectory() as raw:
            d = dirs(Path(raw))
            (d["config"] / "canva-linux").mkdir()
            (d["config"] / "canva-linux" / "session.json").write_text("vieja")
            (d["config"] / "caspartu").mkdir()
            (d["config"] / "caspartu" / "session.json").write_text("nueva")
            migrate_legacy(d)
            self.assertEqual((d["config"] / "caspartu" / "session.json").read_text(), "nueva")
            self.assertEqual((d["config"] / "canva-linux" / "session.json").read_text(), "vieja")


if __name__ == "__main__":
    unittest.main()
