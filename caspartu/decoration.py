"""Detect whether the KDE window theme hides its title bar for this app.

Breeze and Oxygen allow a per-window exception that removes the title bar but keeps the
theme's border, shadow and rounded corners. If one exists for this app, the window is
left decorated by the system instead of being drawn frameless.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("caspartu.decoration")

WINDOW_CLASS = "caspartu"
_RC_BY_LIBRARY = {"org.kde.oxygen": "oxygenrc", "org.kde.breeze": "breezerc"}

FRAMELESS = "frameless"  # no system decoration: the app draws everything
THEME = "theme"  # system decoration without a title bar
SYSTEM = "system"  # full system decoration


def _config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _read(path: Path) -> dict[str, dict[str, str]]:
    """Read a KDE configuration file.

    configparser is not used: KDE files contain nested groups (`[A][B]`), repeated keys
    and keys with brackets, and any of those would make the whole file fail.
    """
    groups: dict[str, dict[str, str]] = {}
    current = groups.setdefault("", {})
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        log.debug("could not read %s: %s", path, error)
        return groups
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = groups.setdefault(line[1:-1], {})
        elif "=" in line:
            key, value = line.split("=", 1)
            current[key.strip()] = value.strip()
    return groups


def active_decoration_rc(config_dir: Path | None = None) -> Path | None:
    """Settings file of the active window theme, if it is one that supports exceptions."""
    explicit = config_dir is not None
    config_dir = config_dir or _config_dir()
    # KDE looks each key up in cascade: the user's configuration first, then the default
    # folders (Plasma's global theme writes to ~/.config/kdedefaults).
    folders = [config_dir, config_dir / "kdedefaults"]
    if not explicit:
        extra = os.environ.get("XDG_CONFIG_DIRS") or "/etc/xdg"
        folders += [Path(entry) for entry in extra.split(":") if entry]
    library = "org.kde.breeze"
    for folder in folders:
        value = _read(folder / "kwinrc").get("org.kde.kdecoration2", {}).get("library")
        if value:
            library = value
            break
    name = _RC_BY_LIBRARY.get(library)
    return config_dir / name if name else None


def titlebar_hidden_by_theme(config_dir: Path | None = None) -> bool:
    path = active_decoration_rc(config_dir)
    if not path or not path.exists():
        return False
    groups = _read(path)
    index = 0
    # The theme reads exceptions in order from 0 and stops at the first gap.
    while f"Windeco Exception {index}" in groups:
        group = groups[f"Windeco Exception {index}"]
        index += 1
        if (
            group.get("ExceptionPattern") == WINDOW_CLASS
            and group.get("ExceptionType", "0") == "0"
            and group.get("Enabled", "true").lower() == "true"
            and group.get("HideTitleBar", "").lower() == "true"
        ):
            return True
    return False


def choose_frame_mode(requested: str = "auto") -> str:
    if requested in (FRAMELESS, THEME, SYSTEM):
        return requested
    return THEME if titlebar_hidden_by_theme() else FRAMELESS


# --- enabling or removing the integration from the app ----------------------------


def _decoration_rc_name(config_dir: Path | None = None) -> str | None:
    path = active_decoration_rc(config_dir)
    return path.name if path else None


def integration_supported() -> bool:
    """A window theme that supports exceptions is active and the KDE tools to write them exist."""
    import shutil

    return bool(_decoration_rc_name()) and bool(shutil.which("kwriteconfig6"))


def _exception_index(path: Path) -> tuple[int | None, int]:
    """(index of this app's exception if it exists, first free index)."""
    found, used = None, set()
    for name, group in _read(path).items():
        if name.startswith("Windeco Exception "):
            try:
                index = int(name.rsplit(" ", 1)[1])
            except ValueError:
                continue
            used.add(index)
            if group.get("ExceptionPattern") == WINDOW_CLASS:
                found = index
    free = 0
    while free in used:
        free += 1
    if found is not None and found > free:
        found = None  # it sits after a gap: the theme does not read it
    return found, free


def set_theme_integration(enabled: bool) -> bool:
    """Add or remove this app's exception in the window theme. Returns whether it succeeded."""
    import shutil
    import subprocess

    rc = _decoration_rc_name()
    tool = shutil.which("kwriteconfig6")
    if not rc or not tool:
        return False
    found, free = _exception_index(_config_dir() / rc)
    last = free - 1  # with contiguous indices, the last one in use

    def write(group: str, key: str, *value: str) -> None:
        subprocess.run([tool, "--file", rc, "--group", group, "--key", key, *value], check=True, timeout=10)

    try:
        if enabled:
            group = f"Windeco Exception {found if found is not None else free}"
            write(group, "Enabled", "--type", "bool", "true")
            write(group, "ExceptionPattern", WINDOW_CLASS)
            write(group, "ExceptionType", "0")
            write(group, "HideTitleBar", "--type", "bool", "true")
            write(group, "Mask", "0")
        elif found is not None:
            if found == last:
                for key in ("Enabled", "ExceptionPattern", "ExceptionType", "HideTitleBar", "Mask", "BorderSize"):
                    write(f"Windeco Exception {found}", key, "--delete")
            else:
                # User exceptions follow this one: deleting it would leave a gap and the theme
                # would stop reading the later ones. It is disabled instead of removed.
                write(f"Windeco Exception {found}", "Enabled", "--type", "bool", "false")
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("could not change the theme integration: %s", error)
        return False
    for name in ("qdbus6", "qdbus-qt6", "qdbus"):
        qdbus = shutil.which(name)
        if qdbus:
            try:
                subprocess.run([qdbus, "org.kde.KWin", "/KWin", "reconfigure"], capture_output=True, timeout=5)
            except (OSError, subprocess.SubprocessError) as error:
                # The configuration is already written; KWin will read it when the session restarts.
                log.warning("could not notify KWin: %s", error)
            break
    return True
