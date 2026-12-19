import tempfile
import unittest
from pathlib import Path

from caspartu.downloads import unique_name


class UniqueName(unittest.TestCase):
    def test_avoids_existing_files_and_names_in_progress(self):
        with tempfile.TemporaryDirectory() as raw:
            folder = Path(raw)
            self.assertEqual(unique_name(folder, "a.png"), "a.png")
            (folder / "a.png").write_text("x")
            self.assertEqual(unique_name(folder, "a.png"), "a (1).png")
            # Una descarga en curso con ese nombre todavía no tiene archivo en disco.
            self.assertEqual(unique_name(folder, "a.png", {"a (1).png"}), "a (2).png")
            self.assertEqual(unique_name(folder, "b.png", {"b.png"}), "b (1).png")


if __name__ == "__main__":
    unittest.main()
