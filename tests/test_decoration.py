import tempfile
import unittest
from pathlib import Path

from caspartu import decoration


def write(folder: Path, kwinrc: str, name: str = "", body: str = "") -> None:
    (folder / "kwinrc").write_text(kwinrc)
    if name:
        (folder / name).write_text(body)


EXCEPTION = """[Style]
ScrollBarWidth=8

[Windeco Exception 0]
Enabled=true
ExceptionPattern=caspartu
ExceptionType=0
HideTitleBar=true
Mask=0
"""


class ThemeDetection(unittest.TestCase):
    def test_oxygen_exception_is_detected(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, "[org.kde.kdecoration2]\nlibrary=org.kde.oxygen\n", "oxygenrc", EXCEPTION)
            self.assertTrue(decoration.titlebar_hidden_by_theme(folder))

    def test_breeze_is_the_default_library(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, "[Plugins]\nx=1\n", "breezerc", EXCEPTION)
            self.assertTrue(decoration.titlebar_hidden_by_theme(folder))

    def test_real_world_kwinrc_with_nested_groups_and_duplicates(self):
        kwinrc = (
            "[$Version]\nupdate_info=kwin.upd:x\n\n[Desktops]\nId_1=a\nId_1=b\n\n"
            "[Effect-overview][Sub]\nBorderActivate=9\n\n[org.kde.kdecoration2]\n"
            "ButtonsOnLeft[$i]=M\nlibrary=org.kde.oxygen\ntheme=Breeze\n"
        )
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, kwinrc, "oxygenrc", EXCEPTION)
            self.assertTrue(decoration.titlebar_hidden_by_theme(folder))

    def test_library_from_plasma_defaults_folder(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, "[Plugins]\nx=1\n", "oxygenrc", EXCEPTION)
            (folder / "kdedefaults").mkdir()
            (folder / "kdedefaults" / "kwinrc").write_text("[org.kde.kdecoration2]\nlibrary=org.kde.oxygen\n")
            self.assertTrue(decoration.titlebar_hidden_by_theme(folder))

    def test_exception_after_a_gap_is_ignored_like_the_theme_does(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, "[org.kde.kdecoration2]\nlibrary=org.kde.oxygen\n", "oxygenrc", EXCEPTION.replace("Exception 0", "Exception 2"))
            self.assertFalse(decoration.titlebar_hidden_by_theme(folder))
            self.assertEqual(decoration._exception_index(folder / "oxygenrc"), (None, 0))

    def test_exception_index_with_user_exceptions(self):
        body = "[Windeco Exception 0]\nExceptionPattern=otra\n\n" + EXCEPTION.replace("Exception 0", "Exception 1")
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            write(folder, "[org.kde.kdecoration2]\nlibrary=org.kde.oxygen\n", "oxygenrc", body)
            self.assertTrue(decoration.titlebar_hidden_by_theme(folder))
            self.assertEqual(decoration._exception_index(folder / "oxygenrc"), (1, 2))

    def test_not_detected_without_matching_exception(self):
        cases = [
            EXCEPTION.replace("caspartu", "otra-app"),
            EXCEPTION.replace("HideTitleBar=true", "HideTitleBar=false"),
            EXCEPTION.replace("Enabled=true", "Enabled=false"),
            "[Style]\nScrollBarWidth=8\n",
        ]
        for body in cases:
            with tempfile.TemporaryDirectory() as raw:
                folder = Path(raw)
                write(folder, "[org.kde.kdecoration2]\nlibrary=org.kde.oxygen\n", "oxygenrc", body)
                self.assertFalse(decoration.titlebar_hidden_by_theme(folder), body)

    def test_other_themes_and_missing_files(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            self.assertFalse(decoration.titlebar_hidden_by_theme(folder))
            write(folder, "[org.kde.kdecoration2]\nlibrary=org.kde.kwin.aurorae\n", "oxygenrc", EXCEPTION)
            self.assertFalse(decoration.titlebar_hidden_by_theme(folder))

    def test_explicit_mode_wins(self):
        for mode in (decoration.FRAMELESS, decoration.THEME, decoration.SYSTEM):
            self.assertEqual(decoration.choose_frame_mode(mode), mode)


if __name__ == "__main__":
    unittest.main()
