"""Minimal translation layer.

Source strings are written in English. A translation is a JSON file in ``locale/`` that
maps each English string to its translation; strings without an entry stay in English.
The language is chosen once, at first use, from ``CASPARTU_LANG`` or the usual locale
environment variables.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

log = logging.getLogger("caspartu.i18n")

LOCALE_DIR = Path(__file__).resolve().parent / "locale"
_catalog: dict[str, str] | None = None


def language() -> str:
    """Two-letter language code requested by the environment, or ``en``."""
    for variable in ("CASPARTU_LANG", "LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(variable, "")
        code = value.split(":")[0].split(".")[0].split("_")[0].split("-")[0].lower()
        if code and code not in ("c", "posix"):
            return code
    return "en"


def load(code: str | None = None) -> dict[str, str]:
    """Load (or reload) the catalog for ``code``; an unknown language means English."""
    global _catalog
    _catalog = {}
    path = LOCALE_DIR / f"{code or language()}.json"
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _catalog = {key: value for key, value in data.items() if isinstance(key, str) and isinstance(value, str)}
        except (OSError, ValueError) as error:
            log.warning("could not read translation %s: %s", path, error)
    return _catalog


def tr(text: str) -> str:
    """Translate a user-visible string; falls back to the English source."""
    catalog = _catalog if _catalog is not None else load()
    return catalog.get(text, text)
