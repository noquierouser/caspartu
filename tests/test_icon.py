import os
import tempfile
import unittest
from pathlib import Path

from PySide6.QtGui import QColor, QImage

from caspartu import icon


def png(side: int, wide: int | None = None) -> bytes:
    image = QImage(wide or side, side, QImage.Format.Format_ARGB32)
    image.fill(QColor("#336699"))
    return icon._png_bytes(image)


class OfficialIcon(unittest.TestCase):
    def test_bundled_icon_is_our_own_svg(self):
        self.assertTrue(icon.BUNDLED.is_file())
        self.assertIn("<svg", icon.BUNDLED.read_text())

    def test_install_writes_every_size_and_remove_cleans_up(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.assertFalse(icon.official_installed(root))
            self.assertTrue(icon.install_official(png(192), root))
            self.assertTrue(icon.official_installed(root))
            for size in icon.SIZES:
                saved = QImage(str(root / f"{size}x{size}" / "apps" / "caspartu.png"))
                self.assertEqual((saved.width(), saved.height()), (size, size))
            self.assertIn("data:image/png;base64,", (root / "scalable" / "apps" / "caspartu.svg").read_text())
            icon.remove_official(root)
            self.assertFalse(icon.official_installed(root))
            self.assertEqual([p for p in root.rglob("*") if p.is_file()], [])

    def test_rejects_what_is_not_a_usable_icon(self):
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            self.assertFalse(icon.install_official(b"<html>403</html>", root))
            self.assertFalse(icon.install_official(png(32), root))
            self.assertFalse(icon.install_official(png(192, wide=300), root))
            self.assertFalse(icon.official_installed(root))


if __name__ == "__main__":
    unittest.main()
