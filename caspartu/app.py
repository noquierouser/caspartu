"""Application startup: profile, settings and main window."""

from __future__ import annotations

import argparse
import logging
import os
import sys

from pathlib import Path

import shutil
import signal
import tempfile
import time

from PySide6.QtCore import QCoreApplication, QEvent, QLockFile, QProcess, QStandardPaths, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWebEngineCore import (
    QWebEngineProfile,
    QWebEngineSettings,
    qWebEngineChromiumVersion,
    qWebEngineVersion,
)
from PySide6.QtWidgets import QApplication

from . import __version__, decoration, eyedropper, icon, migrate, rules, session
from . import settings as preferences
from .downloads import Notifier
from .i18n import tr
from .instance import InstanceServer, send_to_running
from .window import MainWindow

RESET_MARKER = "reset-pending"

log = logging.getLogger("caspartu")

APP_NAME = "caspartu"
PROFILE_NAME = "canva"


def build_profile(app: QApplication, private: bool) -> QWebEngineProfile:
    """Persistent named profile, or a temporary one with --private."""
    profile = QWebEngineProfile(app) if private else QWebEngineProfile(PROFILE_NAME, app)
    if not private:
        profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
    settings = profile.settings()
    for attribute in (
        QWebEngineSettings.WebAttribute.JavascriptCanAccessClipboard,
        QWebEngineSettings.WebAttribute.JavascriptCanPaste,
        QWebEngineSettings.WebAttribute.FullScreenSupportEnabled,
        QWebEngineSettings.WebAttribute.ScrollAnimatorEnabled,
    ):
        settings.setAttribute(attribute, True)
    # If a page fails to load, our own notice is shown instead of Chromium's error page.
    settings.setAttribute(QWebEngineSettings.WebAttribute.ErrorPageEnabled, False)
    # By default Qt silently drops the canva:// links that the page triggers without a click.
    # They are let through so they reach WebPage.acceptNavigationRequest, which decides what to do.
    settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.AllowAllUnknownUrlSchemes)
    eyedropper.install_script(profile)
    profile.notifier = Notifier(app)
    profile.setNotificationPresenter(make_notification_presenter(profile.notifier))
    return profile


def make_notification_presenter(notifier: Notifier):
    def present_notification(notification) -> None:
        """Show Canva's web notifications as desktop notifications."""
        if not rules.is_canva(notification.origin().toString()):
            notification.close()
            return
        notifier.notify(notification.title() or "Canva", notification.message(), icon=APP_NAME)
        notification.show()

    return present_notification


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog=APP_NAME, description=tr("Caspartú: unofficial Canva client with tabs."), allow_abbrev=False
    )
    parser.add_argument("url", nargs="?", help=tr("Canva link (https or canva://) to open"))
    parser.add_argument("--private", action="store_true", help=tr("temporary session: cookies and cache are not kept"))
    parser.add_argument(
        "--frame",
        choices=("auto", decoration.FRAMELESS, decoration.THEME, decoration.SYSTEM),
        default="auto",
        help=tr(
            "window frame: auto (follow the theme), frameless (no frame), theme (theme border without a title bar) or system (full decoration)"
        ),
    )
    parser.add_argument("--system-frame", action="store_true", help=tr("same as --frame system"))
    parser.add_argument(
        "--disable-hardware-acceleration",
        action="store_true",
        help=tr("disable hardware acceleration for this run"),
    )
    parser.add_argument("--debug", action="store_true", help=tr("verbose logging in the terminal"))
    parser.add_argument("--wait-pid", type=int, default=0, help=argparse.SUPPRESS)  # internal use when restarting
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser.parse_known_args(argv)


def handle_instance_message(window: MainWindow, data: dict) -> None:
    """Handle what a second launch hands over: focus the window and open its link."""
    token = data.get("token")
    token = token if isinstance(token, str) else ""
    # Without a token, Wayland does not let the window come to the front: it only flags it in the taskbar.
    log.info("another launch requested the window (%s an activation token)", "with" if token else "without")
    window.bring_to_front(token)
    link = data.get("url")
    target = rules.resolve_link(link if isinstance(link, str) else None)
    if target:
        log.info("link received from another launch: %s", rules.redact(target))
        window.open_link(target)


def _config_dir() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation))


def apply_pending_reset() -> None:
    """Delete profile, cache and preferences if the user asked for a reset before restarting."""
    marker = _config_dir() / RESET_MARKER
    if not marker.exists():
        return
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
    cache = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation))
    for folder in (data, cache, _config_dir()):
        # Only folders that belong to the app: they are named after the application.
        if folder.name == APP_NAME and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            log.info("data reset: %s", folder)
    marker.unlink(missing_ok=True)  # in case the folder could not be removed entirely


def relaunch(extra: list[str]) -> bool:
    """Start another copy of the app, which waits for this one to exit before opening the profile."""
    arguments = ["-m", "caspartu", *extra, "--wait-pid", str(os.getpid())]
    started, _pid = QProcess.startDetached(sys.executable, arguments)  # returns (ok, pid)
    return bool(started)


def wait_for_exit(pid: int, timeout: float = 20.0) -> bool:
    """Wait for process `pid` to exit (the previous copy, when restarting)."""
    deadline = time.monotonic() + timeout
    while Path(f"/proc/{pid}").exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def restart_options(options: argparse.Namespace) -> list[str]:
    """Options that must survive a restart requested from the menu."""
    keep = []
    if options.private:
        keep.append("--private")
    if options.debug:
        keep.append("--debug")
    if options.disable_hardware_acceleration:
        keep.append("--disable-hardware-acceleration")
    if options.system_frame:
        keep.append("--system-frame")
    elif options.frame != "auto":
        keep += ["--frame", options.frame]
    return keep


def acquire_instance_lock() -> QLockFile | None:
    """Lock that makes "is there another instance?" atomic: only its holder opens the profile."""
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation) or tempfile.gettempdir()
    lock = QLockFile(os.path.join(runtime, f"{APP_NAME}.lock"))
    lock.setStaleLockTime(0)  # only considered stale if its process no longer exists
    return lock if lock.tryLock(0) else None


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    options, qt_args = parse_args(argv[1:])
    logging.basicConfig(
        level=logging.DEBUG if options.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    if not options.private:
        migrate.migrate_legacy()  # data from when the app was called canva-linux

    app = QApplication([argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("Caspartú")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(APP_NAME)
    app.setWindowIcon(icon.app_icon())

    if options.wait_pid and not wait_for_exit(options.wait_pid):
        log.warning("the previous instance did not exit in time; continuing anyway")

    target = rules.resolve_link(options.url)
    if options.url and not target:
        log.warning("ignoring the link: it is not a supported Canva link")

    # Single instance: if a window is already open, the link is handed to it and this run exits.
    # This comes before touching any data, so a profile in use by another copy is never deleted or opened.
    lock = None
    server = None
    pending: list[dict] = []
    if not options.private:
        message = {"url": target or "", "token": os.environ.get("XDG_ACTIVATION_TOKEN", "")}
        if send_to_running(message):
            log.info("an instance is already running; the request was handed to it")
            return 0
        lock = acquire_instance_lock()
        if lock is None:
            # Another copy is starting up: give it time to open its socket, then hand the request over.
            for _attempt in range(50):
                time.sleep(0.2)
                if send_to_running(message):
                    log.info("the other instance finished starting; the request was handed to it")
                    return 0
            log.error("another instance holds the profile but does not respond; not opening a second one")
            return 1
        # The socket opens right away; whatever arrives during startup is handled at the end.
        server = InstanceServer(parent=app)
        server.message.connect(pending.append)
        apply_pending_reset()

    # Preferences are read after a possible reset and before the profile is created.
    if preferences.load().get("disable_hardware_acceleration") or options.disable_hardware_acceleration:
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--disable-gpu" not in flags:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{flags} --disable-gpu".strip()

    profile = build_profile(app, options.private)
    log.info("Qt WebEngine %s, Chromium %s, platform %s", qWebEngineVersion(), qWebEngineChromiumVersion(), app.platformName())
    log.info("profile: %s", "temporary" if profile.isOffTheRecord() else profile.persistentStoragePath())

    frame_mode = decoration.choose_frame_mode(decoration.SYSTEM if options.system_frame else options.frame)
    log.info("window frame: %s", frame_mode)
    window = MainWindow(profile, frame_mode=frame_mode)
    group = window.group
    state = {"skip_save": options.private, "last": None}

    def save_session() -> None:
        """Save the tabs of every window; only writes if something changed."""
        if state["skip_save"]:
            return
        current = group.final_state or group.session_state()
        if current != state["last"]:
            session.save(current)
            state["last"] = current

    first_run = True
    if not options.private:
        saved = session.load()
        first_run = not saved["window"]
        window.apply_window_state(saved["window"])
        window.restore_tabs(saved["tabs"])
        app.aboutToQuit.connect(save_session)
        # Periodic save: if the app dies without a clean exit, at most half a minute is lost.
        autosave = QTimer(app)
        autosave.setInterval(30_000)
        autosave.timeout.connect(save_session)
        autosave.start()
    if target:
        window.open_link(target)
    if first_run and not options.private:
        window.showMaximized()  # like the official app on its first launch
    else:
        window.show()

    if server:
        server.message.disconnect(pending.append)
        server.message.connect(lambda data: handle_instance_message(window, data))
        for data in pending:
            handle_instance_message(window, data)
        pending.clear()

    keep = restart_options(options)

    def restart(reset: bool = False) -> None:
        # As when closing the window: tabs first get the chance to warn about unsaved changes.
        if group.ask_to_close(list(group.windows), lambda: do_restart(reset)):
            do_restart(reset)

    def do_restart(reset: bool) -> None:
        nonlocal server
        marker = _config_dir() / RESET_MARKER
        if not options.private:
            group.final_state = group.session_state()  # while every window is still open
            save_session()
        if reset:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("")
        if not relaunch(keep):
            log.error("could not restart the application")
            if reset:
                marker.unlink(missing_ok=True)
            group.final_state = None
            window.statusBar().showMessage(
                tr("Could not restart Caspartú; the change will take effect the next time you open it."), 10000
            )
            return
        if reset:
            state["skip_save"] = True  # do not save again the session that is about to be deleted
        if server:
            server.close()
            server = None
        group.approve_close()
        app.quit()

    # SIGTERM or Ctrl+C exit cleanly, saving the session. Python only handles signals
    # while it is running its own code, hence the empty timer.
    for number in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(number, lambda *_args: (group.approve_close(), app.quit()))
    heartbeat = QTimer(app)
    heartbeat.setInterval(400)
    heartbeat.timeout.connect(lambda: None)
    heartbeat.start()

    group.restart_requested.connect(lambda: restart(False))
    group.reset_requested.connect(lambda: restart(True))

    code = app.exec()
    if server:
        server.close()

    # Pages must be destroyed before the profile.
    group.dispose()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    profile.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    if lock:
        lock.unlock()
    return code
