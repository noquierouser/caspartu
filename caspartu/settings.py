"""User preferences, stored in ~/.config/caspartu/settings.json."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths

log = logging.getLogger("caspartu.settings")

ZOOM_STEPS = (0.25, 0.33, 0.5, 0.67, 0.75, 0.8, 0.9, 1.0, 1.1, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0, 4.0, 5.0)

DEFAULTS = {
    "download_dir": "",  # empty: the system downloads folder
    "ask_download_location": False,
    "zoom_factor": 1.0,
    "disable_hardware_acceleration": False,
    "discard_inactive_tabs": True,
    "spellcheck": True,
    "spellcheck_languages": [],  # empty: chosen from the system language
}


def settings_path() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)) / "settings.json"


def clean(data) -> dict:
    result = dict(DEFAULTS)
    if isinstance(data, dict):
        folder = data.get("download_dir")
        if isinstance(folder, str) and (not folder or Path(folder).is_absolute()):
            result["download_dir"] = folder
        result["ask_download_location"] = data.get("ask_download_location") is True
        zoom = data.get("zoom_factor")
        if isinstance(zoom, (int, float)) and not isinstance(zoom, bool):
            result["zoom_factor"] = nearest_zoom(float(zoom))
        result["disable_hardware_acceleration"] = data.get("disable_hardware_acceleration") is True
        result["discard_inactive_tabs"] = data.get("discard_inactive_tabs") is not False
        result["spellcheck"] = data.get("spellcheck") is not False
        languages = data.get("spellcheck_languages")
        if isinstance(languages, list):
            result["spellcheck_languages"] = [
                item for item in languages if isinstance(item, str) and item.replace("_", "").replace("-", "").isalnum()
            ][:8]
    return result


def nearest_zoom(value: float) -> float:
    return min(ZOOM_STEPS, key=lambda step: abs(step - value))


def zoom_step(current: float, direction: int) -> float:
    """Next zoom step up (1) or down (-1), staying within the list."""
    index = ZOOM_STEPS.index(nearest_zoom(current)) + direction
    return ZOOM_STEPS[max(0, min(len(ZOOM_STEPS) - 1, index))]


def load(path: Path | None = None) -> dict:
    path = path or settings_path()
    try:
        return clean(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return dict(DEFAULTS)
    except (OSError, ValueError) as error:
        log.warning("could not read the preferences: %s", error)
        return dict(DEFAULTS)


def save(data: dict, path: Path | None = None) -> None:
    path = path or settings_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(clean(data), ensure_ascii=False, indent=2), encoding="utf-8")
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    except OSError as error:
        log.warning("could not save the preferences: %s", error)


def system_download_dir() -> Path:
    """System downloads folder (honours xdg-user-dirs)."""
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation))


def download_dir(data: dict) -> Path:
    """The configured folder if it exists or can be created; otherwise the system one."""
    folder = data.get("download_dir") or ""
    if folder:
        candidate = Path(folder)
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            if os.access(candidate, os.W_OK):
                return candidate
        except OSError as error:
            log.warning("downloads folder unavailable (%s): %s", candidate, error)
    return system_download_dir()
