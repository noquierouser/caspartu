"""Descargas: a la carpeta elegida, sin sobrescribir, con aviso y acciones."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
from PySide6.QtWidgets import QFileDialog

from . import settings

log = logging.getLogger("caspartu.downloads")

OPEN_FILE = "open"
SHOW_IN_FOLDER = "folder"


def unique_name(folder: Path, name: str, taken=()) -> str:
    """Devuelve `name`, o `nombre (1).ext`, `nombre (2).ext`… si ya existe o está en `taken`."""
    candidate = Path(name)
    stem, suffix = candidate.stem, candidate.suffix
    counter = 1
    while (folder / candidate.name).exists() or candidate.name in taken:
        candidate = Path(f"{stem} ({counter}){suffix}")
        counter += 1
    return candidate.name


def show_in_folder(path: Path) -> None:
    """Abre el gestor de archivos con el archivo seleccionado; si no puede, abre la carpeta."""
    try:
        from gi.repository import Gio, GLib

        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        bus.call_sync(
            "org.freedesktop.FileManager1",
            "/org/freedesktop/FileManager1",
            "org.freedesktop.FileManager1",
            "ShowItems",
            GLib.Variant("(ass)", ([path.as_uri()], "")),
            None,
            Gio.DBusCallFlags.NONE,
            3000,
            None,
        )
        return
    except Exception as error:  # sin PyGObject, sin gestor compatible, etc.
        log.debug("ShowItems no disponible: %s", error)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def open_file(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class Notifier(QObject):
    """Notificaciones del escritorio mediante notify-send, con botones opcionales."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tool = shutil.which("notify-send")
        self._running: list[QProcess] = []

    def notify(self, summary: str, body: str, icon: str = "folder-download", actions=None, on_action=None) -> None:
        """`actions` es una lista de (id, texto); `on_action(id)` se llama si el usuario pulsa uno."""
        if not self._tool:
            return
        arguments = ["--app-name=Canva", f"--icon={icon}"]
        for name, label in actions or []:
            arguments.append(f"--action={name}={label}")
        arguments += ["--", summary, body]
        process = QProcess(self)
        self._running.append(process)

        def finished(*_args) -> None:
            chosen = bytes(process.readAllStandardOutput()).decode("utf-8", "replace").strip()
            if process in self._running:
                self._running.remove(process)
            process.deleteLater()
            if chosen and on_action:
                on_action(chosen)

        process.finished.connect(finished)
        process.errorOccurred.connect(lambda error: log.warning("no se pudo mostrar la notificación: %s", error))
        # Con botones, notify-send espera a que la notificación se cierre y escribe el elegido.
        process.start(self._tool, arguments)

    def shutdown(self) -> None:
        for process in list(self._running):
            process.finished.disconnect()
            process.kill()
            process.waitForFinished(500)
        self._running.clear()


class DownloadManager:
    def __init__(self, status_callback, notifier: Notifier, preferences: dict, parent_window=None):
        self._status = status_callback
        self._notifier = notifier
        self._preferences = preferences
        self._window = parent_window
        self._active: list[QWebEngineDownloadRequest] = []
        self._targets: dict[int, Path] = {}  # destinos de las descargas en curso

    def _target(self, suggested: str) -> Path | None:
        folder = settings.download_dir(self._preferences)
        folder.mkdir(parents=True, exist_ok=True)
        if self._preferences.get("ask_download_location"):
            chosen, _ = QFileDialog.getSaveFileName(self._window, "Guardar descarga", str(folder / suggested))
            if not chosen:
                return None
            return Path(chosen)  # el diálogo ya preguntó si se sobrescribe
        # También se evitan los nombres de descargas en curso, cuyo archivo aún no existe.
        taken = {path.name for path in self._targets.values() if path.parent == folder}
        return folder / unique_name(folder, suggested, taken)

    def handle(self, download: QWebEngineDownloadRequest) -> None:
        suggested = Path(download.downloadFileName()).name or "descarga"
        try:
            target = self._target(suggested)
        except OSError as error:
            download.cancel()
            log.warning("no se puede guardar la descarga: %s", error)
            self._status(f"No se puede guardar {suggested}: {error.strerror or error}")
            self._notifier.notify("Falló la descarga", f"{suggested}: {error.strerror or error}", icon="dialog-error")
            return
        if target is None:
            download.cancel()
            log.info("descarga cancelada por el usuario: %s", suggested)
            return
        download.setDownloadDirectory(str(target.parent))
        download.setDownloadFileName(target.name)
        self._active.append(download)
        self._targets[id(download)] = target
        download.isFinishedChanged.connect(lambda: self._finished(download, target))
        download.accept()
        log.info("descarga iniciada: %s", target.name)
        self._status(f"Descargando {target.name}…")

    def _on_action(self, action: str, path: Path) -> None:
        if action == SHOW_IN_FOLDER:
            show_in_folder(path)
        elif action == OPEN_FILE:
            open_file(path)

    def _finished(self, download: QWebEngineDownloadRequest, path: Path) -> None:
        if download in self._active:
            self._active.remove(download)
        self._targets.pop(id(download), None)
        state = download.state()
        if state == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            log.info("descarga completa: %s", path.name)
            self._status(f"Descargado en {path}")
            self._notifier.notify(
                "Descarga completa",
                f"{path.name}\n{path.parent}",
                actions=[(SHOW_IN_FOLDER, "Mostrar en carpeta"), (OPEN_FILE, "Abrir")],
                on_action=lambda action: self._on_action(action, path),
            )
        elif state == QWebEngineDownloadRequest.DownloadState.DownloadCancelled:
            log.info("descarga cancelada: %s", path.name)
            self._status(f"Descarga cancelada: {path.name}")
        else:
            reason = download.interruptReasonString()
            log.warning("descarga fallida: %s (%s)", path.name, reason)
            self._status(f"Falló la descarga de {path.name}: {reason}")
            self._notifier.notify("Falló la descarga", f"{path.name}: {reason}", icon="dialog-error")
