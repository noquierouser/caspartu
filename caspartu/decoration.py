"""Detecta si el tema de ventanas de KDE oculta su barra de título para esta app.

Breeze y Oxygen permiten una excepción por ventana que quita la barra de título pero
conserva el borde, la sombra y el redondeo del tema. Si existe para esta app, la ventana
se deja decorada por el sistema en vez de dibujarse sin marco.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

log = logging.getLogger("caspartu.decoration")

WINDOW_CLASS = "caspartu"
_RC_BY_LIBRARY = {"org.kde.oxygen": "oxygenrc", "org.kde.breeze": "breezerc"}

FRAMELESS = "frameless"  # sin decoración del sistema: la app dibuja todo
THEME = "theme"  # decoración del sistema sin barra de título
SYSTEM = "system"  # decoración completa del sistema


def _config_dir() -> Path:
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")


def _read(path: Path) -> dict[str, dict[str, str]]:
    """Lee un archivo de configuración de KDE.

    No se usa configparser: los archivos de KDE traen grupos anidados (`[A][B]`), claves
    repetidas y claves con corchetes, y con cualquiera de ellos fallaría todo el archivo.
    """
    groups: dict[str, dict[str, str]] = {}
    current = groups.setdefault("", {})
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        log.debug("no se pudo leer %s: %s", path, error)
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
    """Archivo de ajustes del tema de ventanas activo, si es uno que admite excepciones."""
    explicit = config_dir is not None
    config_dir = config_dir or _config_dir()
    # KDE busca cada clave en cascada: la configuración del usuario y después las carpetas
    # de valores por defecto (el tema global de Plasma escribe en ~/.config/kdedefaults).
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
    # El tema lee las excepciones en orden desde la 0 y se detiene en el primer hueco.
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


# --- activar o quitar la integración desde la app ---------------------------------


def _decoration_rc_name(config_dir: Path | None = None) -> str | None:
    path = active_decoration_rc(config_dir)
    return path.name if path else None


def integration_supported() -> bool:
    """Hay un tema de ventanas que admite excepciones y las herramientas de KDE para escribirlas."""
    import shutil

    return bool(_decoration_rc_name()) and bool(shutil.which("kwriteconfig6"))


def _exception_index(path: Path) -> tuple[int | None, int]:
    """(índice de la excepción de esta app si existe, primer índice libre)."""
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
        found = None  # está tras un hueco: el tema no la lee
    return found, free


def set_theme_integration(enabled: bool) -> bool:
    """Añade o quita la excepción de esta app en el tema de ventanas. Devuelve si lo logró."""
    import shutil
    import subprocess

    rc = _decoration_rc_name()
    tool = shutil.which("kwriteconfig6")
    if not rc or not tool:
        return False
    found, free = _exception_index(_config_dir() / rc)
    last = free - 1  # con índices contiguos, el último usado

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
                # Hay excepciones del usuario después: borrar esta dejaría un hueco y el tema
                # dejaría de leer las siguientes. Se desactiva sin quitarla.
                write(f"Windeco Exception {found}", "Enabled", "--type", "bool", "false")
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("no se pudo cambiar la integración con el tema: %s", error)
        return False
    for name in ("qdbus6", "qdbus-qt6", "qdbus"):
        qdbus = shutil.which(name)
        if qdbus:
            try:
                subprocess.run([qdbus, "org.kde.KWin", "/KWin", "reconfigure"], capture_output=True, timeout=5)
            except (OSError, subprocess.SubprocessError) as error:
                # La configuración ya quedó escrita; KWin la leerá al reiniciar la sesión.
                log.warning("no se pudo avisar a KWin: %s", error)
            break
    return True
