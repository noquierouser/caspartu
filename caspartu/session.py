"""Guarda y restaura las pestañas abiertas y el tamaño de la ventana."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths

from . import rules

log = logging.getLogger("caspartu.session")

MAX_TABS = 50
MAX_TITLE = 200


def session_path() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)) / "session.json"


def clean(data) -> dict:
    """Deja solo lo que es seguro restaurar: pestañas de canva.com y un tamaño razonable."""
    result: dict = {"tabs": [], "window": {}}
    if not isinstance(data, dict):
        return result
    for entry in data.get("tabs") or []:
        if not isinstance(entry, dict):
            continue
        url, title = entry.get("url"), entry.get("title")
        if isinstance(url, str) and rules.is_canva(url) and len(result["tabs"]) < MAX_TABS:
            result["tabs"].append({"url": url, "title": title[:MAX_TITLE] if isinstance(title, str) else ""})
    window = data.get("window")
    if isinstance(window, dict):
        width, height = window.get("width"), window.get("height")
        if isinstance(width, int) and isinstance(height, int) and 400 <= width <= 10000 and 300 <= height <= 10000:
            result["window"] = {"width": width, "height": height, "maximized": window.get("maximized") is True}
    return result


def load(path: Path | None = None) -> dict:
    path = path or session_path()
    try:
        return clean(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return clean(None)
    except (OSError, ValueError) as error:
        log.warning("no se pudo leer la sesión guardada: %s", error)
        return clean(None)


def save(data: dict, path: Path | None = None) -> None:
    path = path or session_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump(clean(data), handle, ensure_ascii=False, indent=1)
        os.replace(temporary, path)
    except OSError as error:
        log.warning("no se pudo guardar la sesión: %s", error)
