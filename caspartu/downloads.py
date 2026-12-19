"""Downloads: saved to the chosen folder, never overwriting, with a notification and actions."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path

from PySide6.QtCore import QObject, QProcess, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest
from PySide6.QtWidgets import QFileDialog

from . import settings
from .i18n import tr

log = logging.getLogger("caspartu.downloads")

OPEN_FILE = "open"
SHOW_IN_FOLDER = "folder"


def unique_name(folder: Path, name: str, taken=()) -> str:
    """Return `name`, or `name (1).ext`, `name (2).ext`… if it already exists or is in `taken`."""
    candidate = Path(name)
    stem, suffix = candidate.stem, candidate.suffix
    counter = 1
    while (folder / candidate.name).exists() or candidate.name in taken:
        candidate = Path(f"{stem} ({counter}){suffix}")
        counter += 1
    return candidate.name


def show_in_folder(path: Path) -> None:
    """Open the file manager with the file selected; if that fails, open the folder."""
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
    except Exception as error:  # no PyGObject, no compatible file manager, etc.
        log.debug("ShowItems unavailable: %s", error)
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


def open_file(path: Path) -> None:
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


class Notifier(QObject):
    """Desktop notifications through notify-send, with optional buttons."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._tool = shutil.which("notify-send")
        self._running: list[QProcess] = []

    def notify(self, summary: str, body: str, icon: str = "folder-download", actions=None, on_action=None) -> None:
        """`actions` is a list of (id, label); `on_action(id)` is called if the user presses one."""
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
        process.errorOccurred.connect(lambda error: log.warning("could not show the notification: %s", error))
        # With buttons, notify-send waits until the notification closes and prints the chosen one.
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
        self._targets: dict[int, Path] = {}  # targets of the downloads in progress

    def _target(self, suggested: str) -> Path | None:
        folder = settings.download_dir(self._preferences)
        folder.mkdir(parents=True, exist_ok=True)
        if self._preferences.get("ask_download_location"):
            chosen, _ = QFileDialog.getSaveFileName(self._window, tr("Save download"), str(folder / suggested))
            if not chosen:
                return None
            return Path(chosen)  # the dialog already asked whether to overwrite
        # Names of downloads in progress are avoided too, since their file does not exist yet.
        taken = {path.name for path in self._targets.values() if path.parent == folder}
        return folder / unique_name(folder, suggested, taken)

    def handle(self, download: QWebEngineDownloadRequest) -> None:
        suggested = Path(download.downloadFileName()).name or tr("download")
        try:
            target = self._target(suggested)
        except OSError as error:
            download.cancel()
            log.warning("cannot save the download: %s", error)
            self._status(tr("Cannot save {name}: {error}").format(name=suggested, error=error.strerror or error))
            self._notifier.notify(tr("Download failed"), f"{suggested}: {error.strerror or error}", icon="dialog-error")
            return
        if target is None:
            download.cancel()
            log.info("download cancelled by the user: %s", suggested)
            return
        download.setDownloadDirectory(str(target.parent))
        download.setDownloadFileName(target.name)
        self._active.append(download)
        self._targets[id(download)] = target
        download.isFinishedChanged.connect(lambda: self._finished(download, target))
        download.accept()
        log.info("download started: %s", target.name)
        self._status(tr("Downloading {name}…").format(name=target.name))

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
            log.info("download complete: %s", path.name)
            self._status(tr("Downloaded to {path}").format(path=path))
            self._notifier.notify(
                tr("Download complete"),
                f"{path.name}\n{path.parent}",
                actions=[(SHOW_IN_FOLDER, tr("Show in folder")), (OPEN_FILE, tr("Open"))],
                on_action=lambda action: self._on_action(action, path),
            )
        elif state == QWebEngineDownloadRequest.DownloadState.DownloadCancelled:
            log.info("download cancelled: %s", path.name)
            self._status(tr("Download cancelled: {name}").format(name=path.name))
        else:
            reason = download.interruptReasonString()
            log.warning("download failed: %s (%s)", path.name, reason)
            self._status(tr("Download of {name} failed: {reason}").format(name=path.name, reason=reason))
            self._notifier.notify(tr("Download failed"), f"{path.name}: {reason}", icon="dialog-error")
