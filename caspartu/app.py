"""Arranque de la aplicación: perfil, ajustes y ventana principal."""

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
from .instance import InstanceServer, send_to_running
from .window import MainWindow

RESET_MARKER = "reset-pending"

log = logging.getLogger("caspartu")

APP_NAME = "caspartu"
PROFILE_NAME = "canva"


def build_profile(app: QApplication, private: bool) -> QWebEngineProfile:
    """Perfil persistente con nombre propio, o uno temporal con --private."""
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
    # Por defecto Qt descarta en silencio los enlaces canva:// que la página lanza sin clic.
    # Se dejan pasar para que lleguen a WebPage.acceptNavigationRequest, que decide qué hacer.
    # Si una página no carga, se muestra nuestro aviso en vez de la página de error de Chromium.
    settings.setAttribute(QWebEngineSettings.WebAttribute.ErrorPageEnabled, False)
    settings.setUnknownUrlSchemePolicy(QWebEngineSettings.UnknownUrlSchemePolicy.AllowAllUnknownUrlSchemes)
    eyedropper.install_script(profile)
    profile.notifier = Notifier(app)
    profile.setNotificationPresenter(make_notification_presenter(profile.notifier))
    return profile


def make_notification_presenter(notifier: Notifier):
    def present_notification(notification) -> None:
        """Muestra las notificaciones web de Canva como notificaciones del escritorio."""
        if not rules.is_canva(notification.origin().toString()):
            notification.close()
            return
        notifier.notify(notification.title() or "Canva", notification.message(), icon=APP_NAME)
        notification.show()

    return present_notification


def parse_args(argv: list[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(
        prog=APP_NAME, description="Caspartú: cliente no oficial de Canva con pestañas.", allow_abbrev=False
    )
    parser.add_argument("url", nargs="?", help="enlace de Canva (https o canva://) para abrir")
    parser.add_argument("--private", action="store_true", help="sesión temporal: no guarda cookies ni caché")
    parser.add_argument(
        "--frame",
        choices=("auto", decoration.FRAMELESS, decoration.THEME, decoration.SYSTEM),
        default="auto",
        help="marco de la ventana: auto (según el tema), frameless (sin marco), "
        "theme (borde del tema sin barra de título) o system (decoración completa)",
    )
    parser.add_argument("--system-frame", action="store_true", help="equivale a --frame system")
    parser.add_argument(
        "--disable-hardware-acceleration", action="store_true", help="desactiva la aceleración por hardware en esta ejecución"
    )
    parser.add_argument("--debug", action="store_true", help="registro detallado en la terminal")
    parser.add_argument("--wait-pid", type=int, default=0, help=argparse.SUPPRESS)  # uso interno al reiniciar
    parser.add_argument("--version", action="version", version=f"{APP_NAME} {__version__}")
    return parser.parse_known_args(argv)


def handle_instance_message(window: MainWindow, data: dict) -> None:
    """Atiende lo que entrega una segunda ejecución: enfoca la ventana y abre su enlace."""
    token = data.get("token")
    token = token if isinstance(token, str) else ""
    # Sin token, Wayland no deja pasar la ventana al frente: solo avisa en la barra de tareas.
    log.info("otra ejecución pidió la ventana (%s token de activación)", "con" if token else "sin")
    window.bring_to_front(token)
    link = data.get("url")
    target = rules.resolve_link(link if isinstance(link, str) else None)
    if target:
        log.info("enlace recibido de otra ejecución: %s", rules.redact(target))
        window.open_link(target)


def _config_dir() -> Path:
    return Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation))


def apply_pending_reset() -> None:
    """Borra perfil, caché y preferencias si el usuario pidió restablecer antes de reiniciar."""
    marker = _config_dir() / RESET_MARKER
    if not marker.exists():
        return
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppDataLocation))
    cache = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation))
    for folder in (data, cache, _config_dir()):
        # Solo carpetas propias de la app: su nombre es el de la aplicación.
        if folder.name == APP_NAME and folder.is_dir():
            shutil.rmtree(folder, ignore_errors=True)
            log.info("datos restablecidos: %s", folder)
    marker.unlink(missing_ok=True)  # por si la carpeta no se pudo borrar entera


def relaunch(extra: list[str]) -> bool:
    """Arranca otra copia de la app, que esperará a que esta termine antes de abrir el perfil."""
    arguments = ["-m", "caspartu", *extra, "--wait-pid", str(os.getpid())]
    started, _pid = QProcess.startDetached(sys.executable, arguments)  # devuelve (ok, pid)
    return bool(started)


def wait_for_exit(pid: int, timeout: float = 20.0) -> bool:
    """Espera a que termine el proceso `pid` (la copia anterior, al reiniciar)."""
    deadline = time.monotonic() + timeout
    while Path(f"/proc/{pid}").exists():
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return True


def restart_options(options: argparse.Namespace) -> list[str]:
    """Opciones que deben sobrevivir a un reinicio pedido desde el menú."""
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
    """Cerrojo que hace atómico «¿hay otra instancia?»: solo quien lo tiene abre el perfil."""
    runtime = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.RuntimeLocation) or tempfile.gettempdir()
    lock = QLockFile(os.path.join(runtime, f"{APP_NAME}.lock"))
    lock.setStaleLockTime(0)  # solo se considera abandonado si su proceso ya no existe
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
        migrate.migrate_legacy()  # datos de cuando la app se llamaba canva-linux

    app = QApplication([argv[0], *qt_args])
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("Caspartú")
    app.setApplicationVersion(__version__)
    app.setDesktopFileName(APP_NAME)
    app.setWindowIcon(icon.app_icon())

    if options.wait_pid and not wait_for_exit(options.wait_pid):
        log.warning("la instancia anterior no terminó a tiempo; se continúa igualmente")

    target = rules.resolve_link(options.url)
    if options.url and not target:
        log.warning("se ignora el enlace: no es un enlace de Canva admitido")

    # Instancia única: si ya hay una ventana abierta, se le entrega el enlace y se termina.
    # Va antes de tocar ningún dato, para no borrar ni abrir un perfil que otra copia usa.
    lock = None
    server = None
    pending: list[dict] = []
    if not options.private:
        message = {"url": target or "", "token": os.environ.get("XDG_ACTIVATION_TOKEN", "")}
        if send_to_running(message):
            log.info("ya hay una instancia abierta; se le entregó la solicitud")
            return 0
        lock = acquire_instance_lock()
        if lock is None:
            # Otra copia está arrancando: se le da tiempo a abrir su socket y se le entrega.
            for _attempt in range(50):
                time.sleep(0.2)
                if send_to_running(message):
                    log.info("la otra instancia terminó de arrancar; se le entregó la solicitud")
                    return 0
            log.error("otra instancia tiene el perfil pero no responde; no se abre una segunda")
            return 1
        # El socket se abre ya, y lo que llegue durante el arranque se atiende al final.
        server = InstanceServer(parent=app)
        server.message.connect(pending.append)
        apply_pending_reset()

    # Las preferencias se leen después de un posible restablecimiento y antes de crear el perfil.
    if preferences.load().get("disable_hardware_acceleration") or options.disable_hardware_acceleration:
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
        if "--disable-gpu" not in flags:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = f"{flags} --disable-gpu".strip()

    profile = build_profile(app, options.private)
    log.info("Qt WebEngine %s, Chromium %s, plataforma %s", qWebEngineVersion(), qWebEngineChromiumVersion(), app.platformName())
    log.info("perfil: %s", "temporal" if profile.isOffTheRecord() else profile.persistentStoragePath())

    frame_mode = decoration.choose_frame_mode(decoration.SYSTEM if options.system_frame else options.frame)
    log.info("marco de ventana: %s", frame_mode)
    window = MainWindow(profile, frame_mode=frame_mode)
    group = window.group
    state = {"skip_save": options.private, "last": None}

    def save_session() -> None:
        """Guarda las pestañas de todas las ventanas; solo escribe si algo cambió."""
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
        # Guardado periódico: si la app muere sin cerrar bien, se pierde como mucho medio minuto.
        autosave = QTimer(app)
        autosave.setInterval(30_000)
        autosave.timeout.connect(save_session)
        autosave.start()
    if target:
        window.open_link(target)
    if first_run and not options.private:
        window.showMaximized()  # como la app oficial en su primera apertura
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
        # Como al cerrar la ventana: primero las pestañas pueden avisar de cambios sin guardar.
        if group.ask_to_close(list(group.windows), lambda: do_restart(reset)):
            do_restart(reset)

    def do_restart(reset: bool) -> None:
        nonlocal server
        marker = _config_dir() / RESET_MARKER
        if not options.private:
            group.final_state = group.session_state()  # con todas las ventanas aún abiertas
            save_session()
        if reset:
            marker.parent.mkdir(parents=True, exist_ok=True)
            marker.write_text("")
        if not relaunch(keep):
            log.error("no se pudo reiniciar la aplicación")
            if reset:
                marker.unlink(missing_ok=True)
            group.final_state = None
            window.statusBar().showMessage("No se pudo reiniciar Caspartú; el cambio se aplicará la próxima vez que la abras.", 10000)
            return
        if reset:
            state["skip_save"] = True  # no volver a guardar la sesión que se va a borrar
        if server:
            server.close()
            server = None
        group.approve_close()
        app.quit()

    # Con SIGTERM o Ctrl+C se sale ordenadamente, guardando la sesión. Python solo atiende
    # señales cuando ejecuta su propio código, de ahí el temporizador vacío.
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

    # Las páginas deben destruirse antes que el perfil.
    group.dispose()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()
    profile.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    if lock:
        lock.unlock()
    return code
