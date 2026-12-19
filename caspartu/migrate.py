"""Migration of the data from when the app was called "canva-linux".

It happens only once, at startup: session, cache and preference folders, the icon the
user may have downloaded and the association of canva:// links.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("caspartu.migrate")

OLD_NAME = "canva-linux"
NEW_NAME = "caspartu"


def _base(variable: str, default: str) -> Path:
    value = os.environ.get(variable, "")
    return Path(value) if value and os.path.isabs(value) else Path.home() / default


def migrate_legacy(home_dirs: dict[str, Path] | None = None) -> list[str]:
    """Move whatever is left under the old name. Returns a list of what was moved."""
    dirs = home_dirs or {
        "config": _base("XDG_CONFIG_HOME", ".config"),
        "data": _base("XDG_DATA_HOME", ".local/share"),
        "cache": _base("XDG_CACHE_HOME", ".cache"),
    }
    moved: list[str] = []
    for kind in ("config", "data", "cache"):
        old, new = dirs[kind] / OLD_NAME, dirs[kind] / NEW_NAME
        try:
            # Only if nothing exists under the new name yet: an existing session is never overwritten.
            if old.is_dir() and not new.exists():
                old.rename(new)
                moved.append(str(new))
        except OSError as error:
            log.warning("could not move %s: %s", old, error)

    icons = dirs["data"] / "icons" / "hicolor"
    if icons.is_dir():
        for old in icons.glob(f"*/apps/{OLD_NAME}.*"):
            new = old.with_name(NEW_NAME + old.suffix)
            try:
                if not new.exists():
                    old.rename(new)
                    moved.append(str(new))
            except OSError as error:
                log.warning("could not move %s: %s", old, error)

    mimeapps = dirs["config"] / "mimeapps.list"
    try:
        if mimeapps.is_file():
            text = mimeapps.read_text()
            line = f"x-scheme-handler/canva={OLD_NAME}.desktop"
            if line in text:
                mimeapps.write_text(text.replace(line, f"x-scheme-handler/canva={NEW_NAME}.desktop"))
                moved.append(str(mimeapps))
    except OSError as error:
        log.warning("could not update %s: %s", mimeapps, error)
    if moved:
        log.info("data migrated from %s: %s", OLD_NAME, ", ".join(moved))
    return moved
