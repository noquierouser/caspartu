import ast
import json
import os
import re
import unittest
from pathlib import Path
from unittest import mock

from caspartu import i18n

PACKAGE = Path(i18n.__file__).resolve().parent


def source_strings() -> set[str]:
    """Every literal passed to tr() anywhere in the package."""
    found = set()
    for path in PACKAGE.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "tr":
                argument = node.args[0]
                assert isinstance(argument, ast.Constant), f"{path.name}:{node.lineno}: tr() needs a string literal"
                found.add(argument.value)
    return found


class Catalogs(unittest.TestCase):
    def test_every_catalog_matches_the_source_strings(self):
        strings = source_strings()
        self.assertGreater(len(strings), 100)
        for path in i18n.LOCALE_DIR.glob("*.json"):
            catalog = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(strings - set(catalog), set(), f"{path.name}: missing translations")
            self.assertEqual(set(catalog) - strings, set(), f"{path.name}: unused entries")
            for english, translated in catalog.items():
                placeholders = re.findall(r"\{\w*\}", english)
                self.assertEqual(sorted(placeholders), sorted(re.findall(r"\{\w*\}", translated)), f"{path.name}: {english!r}")

    def test_language_comes_from_the_environment(self):
        with mock.patch.dict(os.environ, {"CASPARTU_LANG": "", "LANGUAGE": "", "LC_ALL": "", "LC_MESSAGES": "", "LANG": "es_CL.UTF-8"}):
            self.assertEqual(i18n.language(), "es")
        with mock.patch.dict(os.environ, {"CASPARTU_LANG": "en", "LANG": "es_CL.UTF-8"}):
            self.assertEqual(i18n.language(), "en")
        with mock.patch.dict(os.environ, {"CASPARTU_LANG": "", "LANGUAGE": "", "LC_ALL": "C", "LC_MESSAGES": "", "LANG": ""}):
            self.assertEqual(i18n.language(), "en")

    def test_unknown_language_falls_back_to_english(self):
        previous = i18n._catalog
        try:
            i18n.load("xx")
            self.assertEqual(i18n.tr("Settings…"), "Settings…")
            i18n.load("es")
            self.assertEqual(i18n.tr("Settings…"), "Configuración…")
        finally:
            i18n._catalog = previous


if __name__ == "__main__":
    unittest.main()
