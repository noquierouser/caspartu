"""Ventana principal con pestañas, ventanas emergentes de login y permisos."""

from __future__ import annotations

import logging
import os
import time
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEvent, QLibraryInfo, QLocale, QObject, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QKeySequence, QShortcut
from PySide6.QtWebChannel import QWebChannel
from PySide6.QtWebEngineCore import (
    QWebEngineLoadingInfo,
    QWebEngineNewWindowRequest,
    QWebEnginePage,
    QWebEnginePermission,
    QWebEngineProfile,
)
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog, QMainWindow, QMenu, QMessageBox, QTabBar, QWidgetAction

from . import __version__, chrome, decoration, icon, rules, settings, webauth, widgets
from .config_dialog import SettingsDialog
from .downloads import DownloadManager, Notifier
from .eyedropper import BRIDGE_NAME, ColorPicker, EyeDropperBridge

log = logging.getLogger("caspartu.window")

APP_TITLE = "Caspartú"
LOADING_TITLE = "Cargando…"
CLOSED_TABS_MAX = 10
MIN_WINDOW_SIZE = QSize(700, 500)
HOVER_CARD_DELAY_MS = 200
CLOSE_TIMEOUT_MS = 6000
THUMBNAIL_MIN_INTERVAL = 2.0
HELP_URL = "https://www.canva.com/help/"

HOME = "home"
EDITOR = "editor"
POPUP = "popup"

_GRANTED_PERMISSIONS = {
    QWebEnginePermission.PermissionType.ClipboardReadWrite,
    QWebEnginePermission.PermissionType.Notifications,
    QWebEnginePermission.PermissionType.MediaAudioCapture,
    QWebEnginePermission.PermissionType.MediaVideoCapture,
    QWebEnginePermission.PermissionType.MediaAudioVideoCapture,
    QWebEnginePermission.PermissionType.LocalFontsAccess,
}


def open_external(url: str) -> None:
    """Abre `url` en el navegador del sistema."""
    log.info("al navegador del sistema: %s", rules.redact(url))
    QDesktopServices.openUrl(QUrl(url))


class WebPage(QWebEnginePage):
    """Página que aplica las reglas de navegación según su papel."""

    def __init__(self, profile: QWebEngineProfile, role: str, window: "MainWindow", parent=None):
        super().__init__(profile, parent)
        self.role = role
        self.window_ref = window
        self.fresh = True  # aún no ha mostrado ninguna página de Canva
        self.design_id: str | None = None
        self.pending_url: str | None = None  # pestaña restaurada que aún no se ha cargado
        self.tab_label = None  # chrome.TabLabel de su pestaña, si tiene
        self.tab_title = ""
        self.closing = False  # se pidió cerrar y la página aún puede negarse
        self.close_cancelled = False
        self.close_request = 0  # número de la petición de cierre en curso
        self.close_timed_out = False  # la última petición no obtuvo respuesta
        self.dialog_open = False
        self.last_unfocused = time.monotonic()
        self.thumbnail = None  # QPixmap de la última vez que estuvo a la vista
        self.overlay = None  # widgets.OfflineOverlay, si alguna carga falló
        if role != POPUP:
            # Puente mínimo para el cuentagotas; las ventanas de login no lo reciben.
            self.channel = QWebChannel(self)
            self.eyedropper = EyeDropperBridge(self, window.picker)
            self.channel.registerObject(BRIDGE_NAME, self.eyedropper)
            self.setWebChannel(self.channel)
        # Siempre a través de window_ref: una pestaña puede cambiar de ventana.
        self.newWindowRequested.connect(lambda request: self.window_ref.handle_new_window(self, request))
        self.permissionRequested.connect(self._on_permission)
        self.fullScreenRequested.connect(lambda request: self.window_ref.handle_fullscreen(request, self))
        self.webAuthUxRequested.connect(self._on_webauth)
        self.renderProcessTerminated.connect(
            lambda status, code: log.error("el proceso de render terminó (%s, código %s)", status.name, code)
        )

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        scheme = url.scheme()
        if scheme == "canva":
            # Traspaso a la app de escritorio: no existe en Linux, se sigue aquí mismo.
            self.window_ref.handle_desktop_handoff(self)
            return False
        if not rules.is_web_scheme(scheme):
            # Con la política de esquemas abierta, cualquier otro protocolo llega aquí.
            # Solo un clic en un enlace de correo o teléfono sale al sistema; el resto se bloquea.
            link_click = nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
            if is_main_frame and link_click and scheme in ("mailto", "tel"):
                open_external(url.toString())
            else:
                log.info("protocolo bloqueado: %s", scheme)
            return False
        if not is_main_frame or self.role == POPUP:
            return True
        target = url.toString()
        decision = rules.classify_navigation(
            target,
            link_click=nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked,
            fresh=self.fresh and self.role == EDITOR,
        )
        if decision == rules.ALLOW:
            return True
        if decision == rules.EXTERNAL:
            open_external(target)
        else:
            log.info("navegación bloqueada: %s", rules.redact(target))
        if self.fresh and self.role == EDITOR:
            self.window_ref.discard_page(self)
        return False

    def _on_webauth(self, request) -> None:
        # Llave de seguridad o passkey: el diálogo va sobre la ventana que muestra esta página.
        view = QWebEngineView.forPage(self)
        webauth.show_dialog(request, view.window() if view is not None else self.window_ref)

    def javaScriptConfirm(self, url: QUrl, message: str) -> bool:
        if not self.closing:
            return super().javaScriptConfirm(url, message)
        # La página tiene cambios sin guardar y Chromium pregunta antes de cerrarla.
        self.dialog_open = True
        if self.window_ref.group.asking(self):
            # Se está cerrando la ventana entera: se muestra de qué pestaña se trata.
            self.window_ref.show_page(self)
        box = QMessageBox(self.window_ref)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(APP_TITLE)
        box.setText("¿Quieres salir de esta pestaña?")
        box.setInformativeText("Es posible que los cambios que hiciste no se guarden.")
        leave = box.addButton("Continuar", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        accepted = box.clickedButton() is leave
        self.dialog_open = False
        if not accepted:
            self.closing = False
            self.close_cancelled = True
            self.close_timed_out = False
            self.window_ref.group.ask_cancelled()
        return accepted

    def _on_permission(self, permission: QWebEnginePermission) -> None:
        origin = permission.origin().toString()
        kind = permission.permissionType()
        if rules.is_canva(origin) and kind in _GRANTED_PERMISSIONS:
            log.info("permiso concedido: %s", kind.name)
            permission.grant()
        else:
            log.info("permiso denegado: %s para %s", kind.name, rules.redact(origin))
            permission.deny()


class PopupWindow(QMainWindow):
    """Ventana emergente de login; se cierra sola cuando la página lo pide."""

    def __init__(self, profile: QWebEngineProfile, window: "MainWindow"):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.owner = window
        self.view = QWebEngineView(self)
        self.page = WebPage(profile, POPUP, window.group.main, self.view)
        self.view.setPage(self.page)
        self.setCentralWidget(self.view)
        self.setWindowTitle(APP_TITLE)
        self.resize(560, 760)
        self.page.titleChanged.connect(lambda title: self.setWindowTitle(title or APP_TITLE))
        self.page.windowCloseRequested.connect(self.close)
        self.page.geometryChangeRequested.connect(lambda rect: self.resize(rect.size()) if rect.isValid() else None)

    def closeEvent(self, event):
        self.owner.forget_popup(self)
        super().closeEvent(event)


def spellcheck_dictionaries() -> list[str]:
    """Idiomas con diccionario instalado para el corrector de Qt WebEngine."""
    folders = []
    if os.environ.get("QTWEBENGINE_DICTIONARIES_PATH"):
        folders.append(Path(os.environ["QTWEBENGINE_DICTIONARIES_PATH"]))
    folders.append(Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath)) / "qtwebengine_dictionaries")
    for folder in folders:
        if folder.is_dir():
            return sorted(entry.stem for entry in folder.glob("*.bdic"))
    return []


def discard_after_seconds() -> int:
    """Tiempo sin usar tras el que una pestaña libera su memoria; menos RAM, menos espera."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                gigabytes = int(line.split()[1]) / 1024 / 1024
                break
        else:
            gigabytes = 8
    except (OSError, ValueError, IndexError):
        gigabytes = 8
    minutes = 10 if gigabytes < 8 else 20 if gigabytes < 16 else 45 if gigabytes < 32 else 90
    return minutes * 60


class WindowGroup(QObject):
    """Lo que comparten todas las ventanas: preferencias, descargas, zoom y pestañas cerradas."""

    restart_requested = Signal()
    reset_requested = Signal()

    def __init__(self, profile: QWebEngineProfile, home_url: str, picker, frame_mode: str, parent=None):
        super().__init__(parent)
        self.profile = profile
        self.home_url = home_url
        self.picker = picker
        self.frame_mode = frame_mode
        self.preferences = settings.load()
        self.windows: list["MainWindow"] = []
        self.main: "MainWindow | None" = None
        self.closed_urls: list[str] = []
        self.final_state: dict | None = None  # sesión tomada justo antes de cerrar las ventanas
        self.icon_fetcher = None
        self._ask: dict | None = None  # consulta en curso a las pestañas antes de cerrar ventanas
        self._ask_serial = 0
        self._force_until = 0.0  # tras una pestaña que no respondió, insistir cierra sin preguntar
        self.notifier = getattr(profile, "notifier", None) or Notifier(self)
        self.downloads: DownloadManager | None = None
        self.dictionaries = spellcheck_dictionaries()
        self.apply_spellcheck()
        self._discard_after = discard_after_seconds()
        self._discard_timer = QTimer(self)
        self._discard_timer.setInterval(60_000)
        self._discard_timer.timeout.connect(self.discard_inactive)
        self._discard_timer.start()

    def register(self, window: "MainWindow") -> None:
        self.windows.append(window)
        if self.main is None:
            self.main = window
            self.downloads = DownloadManager(
                lambda text: self.main.statusBar().showMessage(text, 8000), self.notifier, self.preferences, window
            )
            self.profile.downloadRequested.connect(self.downloads.handle)

    def unregister(self, window: "MainWindow") -> None:
        if window in self.windows:
            self.windows.remove(window)

    def save(self) -> None:
        settings.save(self.preferences)

    def all_views(self):
        return [(window, view) for window in self.windows for view in window.views()]

    def find_design(self, design_id: str | None, exclude=None):
        if design_id:
            for window, view in self.all_views():
                if view is not exclude and view.page().design_id == design_id:
                    return window, view
        return None

    def focus(self, window: "MainWindow", view) -> None:
        window.tabs.setCurrentWidget(view)
        if not window.isActiveWindow() and len(self.windows) > 1:
            window.bring_to_front()

    def new_window(self) -> "MainWindow":
        window = MainWindow(self.profile, self.home_url, self.picker, self.frame_mode, group=self, secondary=True)
        window.resize(self.main.size() if self.main and not self.main.isMaximized() else QSize(1200, 800))
        window.show()
        return window

    def move_view(self, view, target: "MainWindow") -> None:
        source = view.page().window_ref
        if source is target:
            return
        source.detach_view(view)
        target.adopt_view(view)
        target.bring_to_front()
        source.close_if_empty()

    # --- zoom -----------------------------------------------------------------

    @property
    def zoom(self) -> float:
        return float(self.preferences.get("zoom_factor") or 1.0)

    def set_zoom(self, factor: float) -> None:
        self.preferences["zoom_factor"] = settings.nearest_zoom(factor)
        self.save()
        for _window, view in self.all_views():
            view.setZoomFactor(self.zoom)
        if self.main:
            self.main.statusBar().showMessage(f"Escala de interfaz: {round(self.zoom * 100)} %", 3000)

    # --- corrector ------------------------------------------------------------

    def spellcheck_languages(self) -> list[str]:
        chosen = [name for name in self.preferences.get("spellcheck_languages") or [] if name in self.dictionaries]
        if chosen:
            return chosen
        # Por defecto solo el idioma del sistema: con un diccionario de otro idioma todo saldría subrayado.
        locale = QLocale.system().name()
        language = locale.split("_")[0]
        if locale in self.dictionaries:
            return [locale]
        return [name for name in self.dictionaries if name.split("_")[0] == language][:1]

    def apply_spellcheck(self) -> None:
        languages = self.spellcheck_languages()
        enabled = bool(self.preferences.get("spellcheck")) and bool(languages)
        self.profile.setSpellCheckLanguages(languages)
        self.profile.setSpellCheckEnabled(enabled)

    # --- memoria --------------------------------------------------------------

    # --- preguntar antes de cerrar ventanas ---------------------------------------

    def ask_to_close(self, windows: list, on_accept) -> bool:
        """Da a las pestañas de `windows` la ocasión de avisar de cambios sin guardar.

        Devuelve True si no hay nada que preguntar y se puede cerrar ya. Si no, pregunta a
        las pestañas de una en una y llama a `on_accept` cuando todas aceptan; si el usuario
        cancela en alguna, no se cierra nada.
        """
        if self._ask is not None:
            return False  # ya hay una consulta en marcha
        if time.monotonic() < self._force_until:
            self._force_until = 0.0
            return True
        pages = [
            view.page()
            for window in windows
            for view in window.views()
            if not view.page().pending_url
            and not view.page().closing
            and view.page().lifecycleState() != QWebEnginePage.LifecycleState.Discarded
            and rules.is_web_scheme(view.url().scheme())
        ]
        if not pages:
            return True
        self._ask = {"pages": pages, "current": None, "accept": on_accept}
        self._ask_next()
        return False

    def asking(self, page) -> bool:
        return self._ask is not None and self._ask["current"] is page

    def _ask_next(self) -> None:
        ask = self._ask
        while ask["pages"]:
            page = ask["pages"].pop(0)
            if not shiboken6.isValid(page):
                continue
            ask["current"] = page
            page.closing = True
            page.close_cancelled = False
            self._ask_serial += 1
            serial = self._ask_serial
            page.triggerAction(QWebEnginePage.WebAction.RequestClose)
            QTimer.singleShot(CLOSE_TIMEOUT_MS, self, lambda: self._ask_timeout(serial))
            return
        self._ask = None
        ask["accept"]()

    def ask_answered(self, page) -> bool:
        """La página aceptó cerrarse. True si la respuesta era para la consulta de ventana."""
        if not self.asking(page):
            return False
        page.closing = False
        self._ask["current"] = None
        self._ask_serial += 1  # anula el temporizador de esta página
        self._ask_next()
        return True

    def ask_cancelled(self) -> None:
        """El usuario decidió quedarse: se abandona el cierre de ventanas."""
        ask, self._ask = self._ask, None
        if ask is None:
            return
        self._ask_serial += 1
        page = ask["current"]
        if page is not None and shiboken6.isValid(page):
            page.closing = False
        self.final_state = None

    def _ask_timeout(self, serial: int) -> None:
        if self._ask is None or serial != self._ask_serial:
            return
        page = self._ask["current"]
        if page is not None and shiboken6.isValid(page) and page.dialog_open:
            # El usuario aún tiene la pregunta delante: se sigue esperando.
            QTimer.singleShot(CLOSE_TIMEOUT_MS, self, lambda: self._ask_timeout(serial))
            return
        self.ask_cancelled()
        self._force_until = time.monotonic() + 30
        if self.main is not None:
            self.main.statusBar().showMessage(
                "Una pestaña no respondió. Vuelve a cerrar la ventana para forzar el cierre.", 10000
            )

    def approve_close(self) -> None:
        """Marca todas las ventanas para cerrarse sin preguntar (ya se preguntó, o no procede)."""
        for window in self.windows:
            window._close_approved = True

    def close_timeout(self, view, request: int) -> None:
        """La página no contestó a la petición de cierre.

        No se cierra a la fuerza: podría tener cambios sin guardar y estar solo lenta. Se
        libera la petición y, si el usuario vuelve a cerrarla, entonces sí se cierra.
        """
        if not shiboken6.isValid(view):
            return
        page = view.page()
        if page.close_request != request or not page.closing or page.dialog_open:
            return
        page.closing = False
        page.close_timed_out = True
        page.window_ref.statusBar().showMessage(
            "La pestaña no respondió. Vuelve a cerrarla para forzar el cierre.", 10000
        )

    def discard_inactive(self, now: float | None = None) -> int:
        """Descarta las pestañas que llevan mucho sin verse; se recargan al volver a ellas."""
        if not self.preferences.get("discard_inactive_tabs"):
            return 0
        now = time.monotonic() if now is None else now
        discarded = 0
        for window, view in self.all_views():
            page = view.page()
            if (
                page.role != EDITOR
                or view is window.current_view()
                or page.pending_url
                or page.isLoading()
                or page.recentlyAudible()
                or page.closing
                or page.dialog_open
                # Qt marca como Active las páginas que no conviene tocar (visibles, con sonido…).
                or page.recommendedState() == QWebEnginePage.LifecycleState.Active
                or page.lifecycleState() == QWebEnginePage.LifecycleState.Discarded
                or now - page.last_unfocused < self._discard_after
            ):
                continue
            page.setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
            discarded += 1
        if discarded:
            log.info("pestañas inactivas descartadas: %d", discarded)
        return discarded

    def session_state(self) -> dict:
        state = self.main.session_state()
        for window in self.windows:
            if window is not self.main:
                state["tabs"] += window.session_state()["tabs"]
        return state

    def dispose(self) -> None:
        self._discard_timer.stop()
        self.notifier.shutdown()
        for window in list(self.windows):
            window.dispose_pages()


class MainWindow(QMainWindow):
    def __init__(
        self,
        profile: QWebEngineProfile,
        home_url: str = rules.HOME_URL,
        picker: ColorPicker | None = None,
        frame_mode: str = decoration.FRAMELESS,
        group: WindowGroup | None = None,
        secondary: bool = False,
    ):
        super().__init__()
        # frameless: la app dibuja todo; theme: el tema pone borde, sombra y redondeo pero no
        # barra de título; system: decoración completa del sistema, sin botones propios.
        self.frame_mode = frame_mode
        self.own_controls = frame_mode != decoration.SYSTEM
        if frame_mode == decoration.FRAMELESS:
            # Sin marco del sistema: la fila de pestañas hace de barra de título, como en la app oficial.
            self.setWindowFlag(Qt.WindowType.FramelessWindowHint, True)
        self.profile = profile
        self.secondary = secondary
        self.picker = picker or (group.picker if group else None) or ColorPicker(self)
        self.group = group or WindowGroup(profile, home_url, self.picker, frame_mode, parent=self)
        self.group.register(self)
        self.preferences = self.group.preferences
        self.notifier = self.group.notifier
        self.downloads = self.group.downloads
        self.home_url = home_url
        self.popups: list[PopupWindow] = []
        self._was_maximized = False
        self._fullscreen_page = None
        self._close_approved = False
        self._last_capture = 0.0
        self.home_view = None

        self.setWindowTitle(APP_TITLE)
        self.setMinimumSize(MIN_WINDOW_SIZE)
        self.resize(1400, 900)

        self.tabs = chrome.ChromeTabWidget(self)
        self._placeholder_icon = icon.app_icon()
        self.tabs.setMovable(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideRight)
        self.tabs.tabCloseRequested.connect(self.close_tab)
        self.tabs.currentChanged.connect(self._on_current_changed)
        self.setCentralWidget(self.tabs)
        self._build_chrome()

        self.hover_card = widgets.HoverCard(self)
        self._hover_index = -1
        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.setInterval(HOVER_CARD_DELAY_MS)
        self._hover_timer.timeout.connect(self._show_hover_card)
        self.tabs.bar.tabHovered.connect(self._on_tab_hovered)
        self.tabs.bar.entered.connect(self._capture_on_enter)
        self.tabs.bar.contextMenuRequested.connect(self._show_tab_menu)
        self.tabs.bar.detachRequested.connect(self._detach_index)

        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().hide()
        self.statusBar().messageChanged.connect(lambda text: self.statusBar().setVisible(bool(text)))

        if not secondary:
            self.home_view = self._add_tab(HOME)
            self.home_view.setUrl(QUrl(home_url))
        self._install_shortcuts()

    @property
    def closed_urls(self) -> list[str]:
        return self.group.closed_urls

    # --- pestañas -------------------------------------------------------------

    def _add_tab(self, role: str, background: bool = False) -> QWebEngineView:
        view = widgets.WebView(self.tabs)
        page = WebPage(self.profile, role, self, view)
        view.setPage(page)
        view.setZoomFactor(self.group.zoom)
        # Las señales pasan por window_ref: la pestaña puede mudarse a otra ventana.
        page.titleChanged.connect(lambda title: page.window_ref._on_title_changed(view, title))
        page.iconChanged.connect(lambda icon: page.window_ref._on_icon_changed(view, icon))
        page.urlChanged.connect(lambda url: page.window_ref._on_url_changed(view, url))
        page.windowCloseRequested.connect(
            lambda: page.window_ref.group.ask_answered(page) or page.window_ref._remove_view(view)
        )
        page.loadingChanged.connect(lambda info: page.window_ref._on_loading(view, info))
        page.loadStarted.connect(lambda: page.tab_label and page.tab_label.set_loading(True))
        page.loadFinished.connect(lambda _ok: page.window_ref._on_load_finished(view))
        self._attach(view, background)
        return view

    def _attach(self, view: QWebEngineView, background: bool = False) -> None:
        """Coloca una vista en la barra de esta ventana, con su icono, título y botón de cerrar."""
        page = view.page()
        page.window_ref = self
        index = self.tabs.addTab(view, "")
        if page.role == HOME:
            self.tabs.setTabIcon(index, chrome.ui_icon("home"))
            self.tabs.bar.setTabData(index, chrome.HOME_TAB)
            self.tabs.setTabToolTip(index, "Inicio")
        else:
            # Icono, título y botón de cerrar propios: ocupan siempre el mismo sitio,
            # así la pestaña no cambia de ancho ni salta mientras carga.
            page.tab_label = chrome.TabLabel(self._placeholder_icon)
            self.tabs.bar.setTabButton(index, QTabBar.ButtonPosition.LeftSide, page.tab_label)
            close = chrome.TabCloseButton("Cerrar pestaña")
            close.setMouseTracking(True)
            close.clicked.connect(lambda: page.window_ref._close_view(view))
            self.tabs.bar.setTabButton(index, QTabBar.ButtonPosition.RightSide, close)
            page.tab_label.set_title(page.tab_title or LOADING_TITLE)
            if not page.tab_title:
                page.tab_title = LOADING_TITLE
            if not page.icon().isNull():
                page.tab_label.set_icon(page.icon())
            page.tab_label.set_loading(page.isLoading())
        if not background:
            self.tabs.setCurrentIndex(index)

    def detach_view(self, view: QWebEngineView) -> None:
        """Saca una vista de la barra sin destruirla (para llevarla a otra ventana)."""
        index = self.tabs.indexOf(view)
        if index >= 0:
            self._leave_fullscreen(view.page())
            view.page().tab_label = None  # Qt destruye los botones de la pestaña al quitarla
            self.tabs.removeTab(index)

    def adopt_view(self, view: QWebEngineView) -> None:
        self._attach(view)
        view.setZoomFactor(self.group.zoom)

    def close_if_empty(self) -> None:
        if self.secondary and self.tabs.count() == 0:
            self.close()

    def _on_current_changed(self, _index: int) -> None:
        self.hover_card.hide()
        if self._fullscreen_page is not None and (
            self.current_view() is None or self.current_view().page() is not self._fullscreen_page
        ):
            self._leave_fullscreen(self._fullscreen_page)
        now = time.monotonic()
        for other in self.views():
            if other is not self.current_view() and other.page().last_unfocused == 0:
                other.page().last_unfocused = now
        view = self.current_view()
        if view:
            view.page().last_unfocused = 0  # 0: a la vista
            if view.page().pending_url:
                # Las pestañas restauradas se cargan recién al mostrarlas.
                url, view.page().pending_url = view.page().pending_url, None
                view.setUrl(QUrl(url))
        self._update_window_title()

    def restore_tabs(self, entries: list[dict]) -> None:
        """Recrea las pestañas de la sesión anterior sin cargarlas todavía."""
        for entry in entries:
            url = entry["url"]
            view = self._add_tab(EDITOR, background=True)
            page = view.page()
            page.pending_url = url
            page.design_id = rules.dedupe_id(url)
            page.fresh = False
            self._set_title(view, entry.get("title") or "Canva")

    def session_state(self) -> dict:
        """Pestañas abiertas y tamaño de la ventana, para guardarlos al salir."""
        tabs = []
        for view in self.views():
            page = view.page()
            if page.role != EDITOR:
                continue
            url = page.pending_url or view.url().toString()
            if rules.is_canva(url):
                tabs.append({"url": url, "title": "" if page.tab_title == LOADING_TITLE else page.tab_title})
        size = self.normalGeometry().size()
        return {
            "tabs": tabs,
            "window": {"width": size.width(), "height": size.height(), "maximized": self.isMaximized()},
        }

    def apply_window_state(self, state: dict) -> None:
        if state:
            self.resize(state["width"], state["height"])
            if state["maximized"]:
                self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)

    def views(self) -> list[QWebEngineView]:
        return [self.tabs.widget(index) for index in range(self.tabs.count())]

    def current_view(self) -> QWebEngineView | None:
        return self.tabs.currentWidget()

    def open_url(self, url: str, background: bool = False) -> QWebEngineView:
        """Abre una URL de Canva: enfoca la pestaña del diseño si ya existe, o crea una."""
        existing = self.group.find_design(rules.dedupe_id(url))
        if existing:
            self.group.focus(*existing)
            return existing[1]
        view = self._add_tab(EDITOR, background)
        view.setUrl(QUrl(url))
        return view

    def open_link(self, url: str) -> None:
        """Abre un enlace llegado desde fuera: los diseños en su pestaña, el resto en Inicio."""
        if rules.design_id(url) or "/design" in rules.redact(url) or self.home_view is None:
            self.open_url(url)
        else:
            self.home_view.setUrl(QUrl(url))
            self.tabs.setCurrentWidget(self.home_view)

    def bring_to_front(self, activation_token: str = "") -> None:
        """Muestra y enfoca la ventana; en Wayland usa el token de quien la pidió."""
        if activation_token:
            os.environ["XDG_ACTIVATION_TOKEN"] = activation_token
        if self.isMinimized():
            # Solo se quita «minimizada»: showNormal() también desharía «maximizada».
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    # --- cerrar pestañas ------------------------------------------------------

    def close_tab(self, index: int, force: bool = False) -> None:
        """Cierra una pestaña; si la página tiene cambios sin guardar, Chromium pregunta antes."""
        view = self.tabs.widget(index)
        if view is None or view.page().role == HOME:
            return
        page = view.page()
        unloaded = (
            page.pending_url
            or page.fresh
            or page.lifecycleState() == QWebEnginePage.LifecycleState.Discarded
            or (page.overlay is not None and page.overlay.isVisible())
        )
        if force or unloaded:
            self._remove_view(view)
            return
        if page.closing:
            return
        if page.close_timed_out:
            # La vez anterior la página no respondió: insistir la cierra sin esperarla.
            self._remove_view(view)
            return
        page.closing = True
        page.close_cancelled = False
        page.close_request += 1
        request = page.close_request
        # Pide el cierre a la página: si acepta, llega windowCloseRequested y se quita la pestaña.
        page.triggerAction(QWebEnginePage.WebAction.RequestClose)
        QTimer.singleShot(CLOSE_TIMEOUT_MS, self.group, lambda: self.group.close_timeout(view, request))

    def show_page(self, page) -> None:
        """Pone a la vista la pestaña de `page` y trae la ventana al frente."""
        for view in self.views():
            if view.page() is page:
                self.tabs.setCurrentWidget(view)
                break
        self.bring_to_front()

    def _approved_close(self) -> None:
        self._close_approved = True
        self.close()

    def _remove_view(self, view: QWebEngineView) -> None:
        if not shiboken6.isValid(view):
            return
        index = self.tabs.indexOf(view)
        if index < 0 or view.page().role == HOME:
            return
        url = view.page().pending_url or view.url().toString()
        if rules.is_canva(url):
            self.closed_urls.append(url)
            del self.closed_urls[:-CLOSED_TABS_MAX]
        self._leave_fullscreen(view.page())
        self.tabs.removeTab(index)
        view.page().deleteLater()
        view.deleteLater()
        self.close_if_empty()

    def _close_view(self, view: QWebEngineView) -> None:
        index = self.tabs.indexOf(view)
        if index >= 0:
            self.close_tab(index)

    def close_tabs(self, views: list[QWebEngineView]) -> None:
        for view in views:
            self._close_view(view)

    def discard_page(self, page: WebPage) -> None:
        """Cierra una pestaña recién creada que resultó no ser de Canva."""
        for view in self.views():
            if view.page() is page:
                index = self.tabs.indexOf(view)
                self._leave_fullscreen(page)
                self.tabs.removeTab(index)
                view.page().deleteLater()
                view.deleteLater()
                self.close_if_empty()
                return

    def reopen_closed_tab(self) -> None:
        if self.closed_urls:
            self.open_url(self.closed_urls.pop())

    # --- estado de las páginas ------------------------------------------------

    def _on_title_changed(self, view: QWebEngineView, title: str) -> None:
        index = self.tabs.indexOf(view)
        if index < 0:
            return
        # Mientras carga, Qt informa la URL como título y Canva pone «Redirecting…»;
        # esos títulos provisionales se ignoran para que la pestaña no parpadee.
        if view.page().role != HOME and not rules.is_provisional_title(title):
            self._set_title(view, title.strip())
        self._update_window_title()

    def _set_title(self, view: QWebEngineView, title: str) -> None:
        page = view.page()
        page.tab_title = title
        if page.tab_label:
            page.tab_label.set_title(title)

    def _on_icon_changed(self, view: QWebEngineView, icon) -> None:
        index = self.tabs.indexOf(view)
        if index >= 0 and view.page().tab_label and not icon.isNull():  # Inicio conserva su icono de casa
            view.page().tab_label.set_icon(icon)

    def _on_url_changed(self, view: QWebEngineView, url: QUrl) -> None:
        page = view.page()
        target = url.toString()
        log.debug("%s: %s", page.role, rules.redact(target))
        if rules.is_canva(target):
            page.fresh = False
        new_id = rules.dedupe_id(target)
        if new_id and new_id != page.design_id and page.role == EDITOR:
            existing = self.group.find_design(new_id, exclude=view)
            if existing:
                # El diseño ya estaba abierto: se enfoca esa pestaña y esta se descarta.
                log.info("diseño ya abierto, se enfoca la pestaña existente")
                self.group.focus(*existing)
                self.discard_page(page)
                return
        page.design_id = new_id

    def _on_load_finished(self, view: QWebEngineView) -> None:
        page = view.page()
        if page.tab_label:
            page.tab_label.set_loading(False)
        view.setZoomFactor(self.group.zoom)  # Chromium puede olvidar el zoom al cambiar de sitio
        if view is self.current_view():
            QTimer.singleShot(1500, self, self.capture_thumbnail)

    def _on_loading(self, view: QWebEngineView, info: QWebEngineLoadingInfo) -> None:
        """Muestra el aviso de «sin conexión» o de error cuando la página no carga."""
        page = view.page()
        status = info.status()
        if status == QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus:
            if page.overlay:
                page.overlay.dismiss()
            return
        if status != QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
            return
        self.show_load_error(view, info.errorDomain(), info.errorCode())

    def show_load_error(self, view: QWebEngineView, domain, code: int) -> None:
        domains = QWebEngineLoadingInfo.ErrorDomain
        network = domain in (domains.ConnectionErrorDomain, domains.DnsErrorDomain, domains.CertificateErrorDomain)
        timeout = domain == domains.InternalErrorDomain and abs(code) in widgets._OFFLINE_CODES
        if abs(code) == widgets.ABORTED or not (network or timeout):
            return  # navegaciones canceladas o bloqueadas por nuestras reglas: no son un fallo
        page = view.page()
        if page.overlay is None:
            page.overlay = widgets.OfflineOverlay(view)
            page.overlay.retry.connect(lambda: self._retry(view))
        offline = widgets.is_offline_error(domain, code) and domain != domains.CertificateErrorDomain
        log.warning("la página no cargó (%s, código %s)", domain.name, code)
        page.overlay.show_error(offline, code)

    def _retry(self, view: QWebEngineView) -> None:
        if view.url().isEmpty():
            view.setUrl(QUrl(self.home_url))
        else:
            view.reload()

    def _update_window_title(self) -> None:
        view = self.current_view()
        title = view.page().title().strip() if view else ""
        self.setWindowTitle(f"{title} — {APP_TITLE}" if title and title != APP_TITLE else APP_TITLE)

    # --- miniaturas y tarjeta al pasar el ratón -------------------------------

    def _capture_on_enter(self) -> None:
        # Al entrar el ratón en la barra; con límite, porque capturar un diseño pesado cuesta.
        now = time.monotonic()
        if now - self._last_capture >= THUMBNAIL_MIN_INTERVAL:
            self.capture_thumbnail()

    def capture_thumbnail(self) -> None:
        """Guarda una miniatura de la pestaña visible (las ocultas no se pueden capturar)."""
        view = self.current_view()
        if view is None or not view.isVisible() or view.page().role == HOME:
            return
        if view.page().overlay is not None and view.page().overlay.isVisible():
            return
        self._last_capture = time.monotonic()
        pixmap = view.grab()
        if not pixmap.isNull():
            view.page().thumbnail = pixmap.scaledToWidth(480, Qt.TransformationMode.SmoothTransformation)

    def _on_tab_hovered(self, index: int) -> None:
        self._hover_index = index
        self.hover_card.hide()
        if index >= self.tabs.bar.fixed_count():
            self._hover_timer.start()
        else:
            self._hover_timer.stop()

    def _show_hover_card(self) -> None:
        index = self._hover_index
        view = self.tabs.widget(index) if index >= 0 else None
        if view is None or view.page().role == HOME or QApplication_mouse_down():
            return
        if view is self.current_view():
            self.capture_thumbnail()
        bar = self.tabs.bar
        rect = bar.tabRect(index)
        anchor = bar.mapTo(self, QPoint(rect.left(), bar.height() + 2))
        title = view.page().tab_title or APP_TITLE
        self.hover_card.show_for(title, view.page().thumbnail, anchor)

    # --- ventanas nuevas ------------------------------------------------------

    def handle_new_window(self, source: WebPage, request: QWebEngineNewWindowRequest) -> None:
        url = request.requestedUrl().toString()
        destination = request.destination()
        is_dialog = destination == QWebEngineNewWindowRequest.DestinationType.InNewDialog
        decision = rules.POPUP if source.role == POPUP else rules.classify_new_window(url, is_dialog)
        log.info("ventana nueva (%s) -> %s: %s", destination.name, decision, rules.redact(url))

        if decision == rules.POPUP:
            popup = PopupWindow(self.profile, self)
            self.popups.append(popup)
            geometry = request.requestedGeometry()
            if geometry.isValid() and geometry.width() > 200 and geometry.height() > 200:
                popup.resize(geometry.size())
            request.openIn(popup.page)
            popup.show()
        elif decision == rules.TAB:
            existing = self.group.find_design(rules.dedupe_id(url))
            if existing:
                self.group.focus(*existing)
                return
            background = destination == QWebEngineNewWindowRequest.DestinationType.InNewBackgroundTab
            view = self._add_tab(EDITOR, background)
            request.openIn(view.page())
        elif decision == rules.EXTERNAL:
            open_external(url)

    def handle_desktop_handoff(self, page: WebPage) -> None:
        """Salta la pantalla «Abriendo en la app para escritorio» recargando con el parámetro de Canva."""
        target = rules.continue_in_browser(page.url().toString())
        if target:
            log.info("traspaso a la app de escritorio omitido en %s", rules.redact(target))
            page.setUrl(QUrl(target))
        else:
            log.info("enlace canva:// ignorado")

    def forget_popup(self, popup: PopupWindow) -> None:
        if popup in self.popups:
            self.popups.remove(popup)

    def _detach_index(self, index: int) -> None:
        view = self.tabs.widget(index)
        if view is not None:
            self.move_to_new_window(view)

    def move_to_new_window(self, view: QWebEngineView) -> None:
        if view.page().role == HOME or (self.secondary and self.tabs.count() <= 1):
            return
        self.group.move_view(view, self.group.new_window())

    # --- pantalla completa ----------------------------------------------------

    def handle_fullscreen(self, request, page: WebPage | None = None) -> None:
        current = self.current_view()
        if request.toggleOn():
            # Solo la pestaña a la vista puede ocupar la pantalla: ni ventanas de login ni pestañas de fondo.
            if page is None or current is None or current.page() is not page:
                request.reject()
                return
            request.accept()
            if self._fullscreen_page is None:
                self._was_maximized = self.isMaximized()
            self._fullscreen_page = page
            self._set_chrome_visible(False)
            self.showFullScreen()
        else:
            request.accept()
            if page is None or page is self._fullscreen_page:
                self._fullscreen_page = None
                self._restore_from_fullscreen()

    def _restore_from_fullscreen(self) -> None:
        self._set_chrome_visible(True)
        if self.isFullScreen():
            self.showMaximized() if self._was_maximized else self.showNormal()

    def _leave_fullscreen(self, page: WebPage) -> None:
        """Sale de pantalla completa si `page` era quien la tenía (se cambia, cierra o muda de pestaña)."""
        if page is None or page is not self._fullscreen_page:
            return
        self._fullscreen_page = None
        if shiboken6.isValid(page):
            page.triggerAction(QWebEnginePage.WebAction.ExitFullScreen)
        self._restore_from_fullscreen()

    # --- barra superior -------------------------------------------------------

    def _build_chrome(self) -> None:
        self.menu_button = chrome.chrome_button("dots", "Menú de la app", "menu", QSize(34, 20), icon_size=20)
        # El menú se abre a mano: con setMenu() Qt reserva sitio para una flecha y descentra el icono.
        self.menu_button.clicked.connect(self.show_app_menu)
        self.left_corner = chrome.CornerBox([self.menu_button], margins=(11, chrome.TAB_TOP_MARGIN, 3, 0))
        self.tabs.setCornerWidget(self.left_corner, Qt.Corner.TopLeftCorner)

        self.plus_button = chrome.chrome_button(
            "plus", "Nueva pestaña", "plus",
            QSize(chrome.FIXED_TAB_WIDTH, chrome.BAR_HEIGHT - chrome.TAB_TOP_MARGIN), icon_size=16,
        )
        self.plus_button.setParent(self.tabs.bar)
        self.plus_button.clicked.connect(self.show_new_tab_menu)
        self.tabs.bar.layoutChanged.connect(self._place_plus_button)

        self.grips: list[chrome.EdgeGrip] = []
        self.right_corner = None
        if self.own_controls:
            size = QSize(46, chrome.BAR_HEIGHT)
            minimize = chrome.chrome_button("minimize", "Minimizar", "window", size)
            self.maximize_button = chrome.chrome_button("maximize", "Maximizar", "window", size)
            close = chrome.chrome_button("close", "Cerrar", "close", size)
            minimize.clicked.connect(self.showMinimized)
            self.maximize_button.clicked.connect(self.toggle_maximized)
            close.clicked.connect(self.close)
            self.right_corner = chrome.CornerBox([minimize, self.maximize_button, close], margins=(52, 0, 0, 0), spacing=0)
            self.tabs.setCornerWidget(self.right_corner, Qt.Corner.TopRightCorner)
            self.tabs.dragRequested.connect(self._start_move)
            self.tabs.maximizeToggled.connect(self.toggle_maximized)
            if self.frame_mode == decoration.FRAMELESS:
                # Con decoración del tema, el propio borde del sistema permite redimensionar.
                self.grips = [chrome.EdgeGrip(edges, self) for edges in chrome.ALL_EDGES]

    # --- menús ----------------------------------------------------------------

    def _page_action(self, action):
        def run():
            view = self.current_view()
            if view:
                view.triggerPageAction(action)

        return run

    def _step_tab(self, delta: int) -> None:
        if self.tabs.count():
            self.tabs.setCurrentIndex((self.tabs.currentIndex() + delta) % self.tabs.count())

    def _select_tab(self, position: int) -> None:
        """Ctrl+1…8 eligen esa pestaña; Ctrl+9, la última."""
        count = self.tabs.count()
        index = count - 1 if position == 9 else position - 1
        if 0 <= index < count:
            self.tabs.setCurrentIndex(index)

    def build_app_menu(self) -> QMenu:
        menu = QMenu(self)
        current = self.current_view()
        actions = QWebEnginePage.WebAction
        if self.home_view is not None:
            menu.addAction("Inicio\tAlt+Home", lambda: self.tabs.setCurrentWidget(self.home_view))
        menu.addAction("Nueva pestaña…\tCtrl+T", self.show_new_tab_menu)
        reopen = menu.addAction("Volver a abrir última pestaña cerrada\tCtrl+Shift+T", self.reopen_closed_tab)
        reopen.setEnabled(bool(self.closed_urls))
        menu.addAction("Volver a cargar la pestaña\tCtrl+R", self._page_action(actions.Reload))
        menu.addSeparator()

        edit = menu.addMenu("Editar")
        for label, action, keys in (
            ("Deshacer", actions.Undo, "Ctrl+Z"),
            ("Rehacer", actions.Redo, "Ctrl+Shift+Z"),
            (None, None, None),
            ("Cortar", actions.Cut, "Ctrl+X"),
            ("Copiar", actions.Copy, "Ctrl+C"),
            ("Pegar", actions.Paste, "Ctrl+V"),
            ("Pegar con el mismo estilo", actions.PasteAndMatchStyle, "Ctrl+Shift+V"),
            ("Seleccionar todo", actions.SelectAll, "Ctrl+A"),
        ):
            if label is None:
                edit.addSeparator()
                continue
            # El atajo solo se muestra: la propia página ya responde a esas teclas.
            edit.addAction(f"{label}\t{keys}", self._page_action(action))
        edit.addSeparator()
        self._fill_spellcheck_menu(edit.addMenu("Ortografía"))

        view_menu = menu.addMenu("Ver")
        scale = view_menu.addMenu(f"Escala de interfaz: {round(self.group.zoom * 100)} %")
        scale.addAction("Restablecer", lambda: self.group.set_zoom(1.0))
        scale.addAction("Aumentar\tCtrl+Shift++", lambda: self.zoom_by(1))
        scale.addAction("Reducir\tCtrl+Shift+-", lambda: self.zoom_by(-1))

        tab_menu = menu.addMenu("Pestaña")
        tab_menu.addAction("Seleccionar pestaña siguiente\tCtrl+Tab", lambda: self._step_tab(1))
        tab_menu.addAction("Seleccionar pestaña anterior\tCtrl+Shift+Tab", lambda: self._step_tab(-1))
        tab_menu.addSeparator()
        self._fill_tab_actions(tab_menu, current)

        downloads_menu = menu.addMenu("Descargas")
        downloads_menu.addAction("Abrir carpeta de descargas", self.open_download_dir)
        downloads_menu.addAction("Cambiar carpeta de descargas…", self.choose_download_dir)
        downloads_menu.addAction("Usar la carpeta del sistema", lambda: self._set_download_dir(""))
        ask = downloads_menu.addAction("Preguntar dónde guardar cada archivo")
        ask.setCheckable(True)
        ask.setChecked(bool(self.preferences.get("ask_download_location")))
        ask.toggled.connect(self._set_ask_download_location)

        window_menu = menu.addMenu("Ventana")
        window_menu.addAction("Minimizar", self.showMinimized)
        if decoration.integration_supported():
            border = window_menu.addAction("Usar el borde y la sombra del tema del sistema")
            border.setCheckable(True)
            border.setChecked(decoration.titlebar_hidden_by_theme())
            border.toggled.connect(self._set_theme_border)

        help_menu = menu.addMenu("Ayuda")
        help_menu.addAction("Ayuda de Canva", lambda: open_external(HELP_URL))
        help_menu.addAction("Acerca de Caspartú", self.show_about)
        trouble = help_menu.addMenu("Solución de problemas")
        hardware = trouble.addAction("Aceleración por hardware")
        hardware.setCheckable(True)
        hardware.setChecked(not self.preferences.get("disable_hardware_acceleration"))
        hardware.toggled.connect(self._set_hardware_acceleration)
        discard = trouble.addAction("Liberar la memoria de las pestañas inactivas")
        discard.setCheckable(True)
        discard.setChecked(bool(self.preferences.get("discard_inactive_tabs")))
        discard.toggled.connect(lambda enabled: self._set_preference("discard_inactive_tabs", enabled))
        if not self.profile.isOffTheRecord():
            # En una sesión temporal no hay datos propios que restablecer.
            trouble.addSeparator()
            trouble.addAction("Restablecer los datos de la app…", self.confirm_reset)

        menu.addSeparator()
        if self.secondary:
            menu.addAction("Cerrar ventana", self.close)
        menu.addAction("Configuración…", self.show_settings)
        menu.addSeparator()
        menu.addAction("Salir de Caspartú\tCtrl+Q", self.group.main.close)
        return menu

    def show_app_menu(self) -> None:
        self.hover_card.hide()
        menu = self.build_app_menu()
        menu.exec(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height() + 2)))
        menu.deleteLater()

    def _fill_tab_actions(self, menu: QMenu, view: QWebEngineView | None) -> None:
        """Acciones sobre una pestaña concreta (menú Pestaña y clic derecho en la barra)."""
        editors = [other for other in self.views() if other.page().role != HOME]
        is_editor = view is not None and view.page().role != HOME
        position = self.tabs.indexOf(view) if view is not None else -1
        right = [other for other in editors if self.tabs.indexOf(other) > position]
        others = [other for other in editors if other is not view]
        if view is not None:
            menu.addAction("Volver a cargar la pestaña", view.reload)
        reopen = menu.addAction("Volver a abrir última pestaña cerrada", self.reopen_closed_tab)
        reopen.setEnabled(bool(self.closed_urls))
        menu.addSeparator()
        menu.addAction("Cerrar pestaña", lambda: self._close_view(view)).setEnabled(is_editor)
        menu.addAction("Cerrar otras pestañas", lambda: self.close_tabs(others)).setEnabled(bool(others))
        menu.addAction("Cerrar pestañas a la derecha", lambda: self.close_tabs(right)).setEnabled(bool(right))
        menu.addAction("Cerrar todas las pestañas", lambda: self.close_tabs(editors)).setEnabled(bool(editors))
        menu.addSeparator()
        if self.secondary:
            move = menu.addAction("Mover pestaña a la ventana principal", lambda: self.group.move_view(view, self.group.main))
            move.setEnabled(is_editor)
        can_split = is_editor and not (self.secondary and self.tabs.count() <= 1)
        menu.addAction("Mover pestaña a una ventana nueva", lambda: self.move_to_new_window(view)).setEnabled(can_split)

    def _show_tab_menu(self, index: int, position: QPoint) -> None:
        self.hover_card.hide()
        self._hover_timer.stop()
        menu = QMenu(self)
        self._fill_tab_actions(menu, self.tabs.widget(index) if index >= 0 else None)
        menu.exec(position)
        menu.deleteLater()

    def show_new_tab_menu(self) -> None:
        """Menú del botón «+»: pegar el enlace de un diseño o abrir una pestaña en Inicio."""
        self.hover_card.hide()
        menu = QMenu(self)
        box = widgets.LinkBox(menu)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(box)
        menu.addAction(holder)
        menu.addSeparator()
        menu.addAction("Nueva pestaña en Inicio", self.new_tab)

        def open_design(url: str) -> None:
            menu.close()
            self.open_url(url)

        def open_home() -> None:
            menu.close()
            self.new_tab()

        box.submitted.connect(open_design)
        box.empty_submitted.connect(open_home)
        QTimer.singleShot(0, box.reset)
        menu.exec(self.plus_button.mapToGlobal(QPoint(0, self.plus_button.height() + 2)))
        menu.deleteLater()

    def _fill_spellcheck_menu(self, menu: QMenu) -> None:
        group = self.group
        active = group.spellcheck_languages()
        check = menu.addAction("Revisar ortografía")
        check.setCheckable(True)
        check.setChecked(bool(self.preferences.get("spellcheck")) and bool(active))
        check.setEnabled(bool(group.dictionaries))
        check.toggled.connect(self._set_spellcheck)
        menu.addSeparator()
        language = QLocale.system().name().split("_")[0]
        # Primero los del idioma del sistema; el resto, en un submenú para no alargar la lista.
        own = [name for name in group.dictionaries if name.split("_")[0] == language]
        rest = [name for name in group.dictionaries if name not in own]
        for names, target in ((own, menu), (rest, menu.addMenu("Otros idiomas") if rest else None)):
            for name in names:
                entry = target.addAction(QLocale(name).nativeLanguageName().capitalize() + f" ({name})")
                entry.setCheckable(True)
                entry.setChecked(name in active)
                entry.toggled.connect(lambda enabled, n=name: self._toggle_spellcheck_language(n, enabled))
        if not own:
            hint = menu.addAction(f"No hay diccionario de tu idioma ({language}) instalado")
            hint.setEnabled(False)

    # --- preferencias ---------------------------------------------------------

    def _set_preference(self, key: str, value) -> None:
        self.preferences[key] = value
        self.group.save()

    def _set_spellcheck(self, enabled: bool) -> None:
        self._set_preference("spellcheck", bool(enabled))
        self.group.apply_spellcheck()

    def _toggle_spellcheck_language(self, name: str, enabled: bool) -> None:
        languages = list(self.group.spellcheck_languages())
        if enabled and name not in languages:
            languages.append(name)
        elif not enabled and name in languages:
            languages.remove(name)
        self.preferences["spellcheck_languages"] = languages
        self.preferences["spellcheck"] = bool(languages)
        self.group.save()
        self.group.apply_spellcheck()

    def zoom_by(self, direction: int) -> None:
        self.group.set_zoom(settings.zoom_step(self.group.zoom, direction))

    def _ask_restart(self, text: str) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(APP_TITLE)
        box.setText(text)
        keeps = "" if self.profile.isOffTheRecord() else " Tus pestañas se conservan."
        box.setInformativeText("El cambio se aplica al reiniciar Caspartú." + keeps)
        now = box.addButton("Reiniciar ahora", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Más tarde", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is now:
            self.group.restart_requested.emit()

    def _set_theme_border(self, enabled: bool) -> None:
        if decoration.set_theme_integration(enabled):
            self._ask_restart(
                "La ventana usará el borde y la sombra del tema del sistema."
                if enabled
                else "La ventana dejará de usar el borde del tema del sistema."
            )
        else:
            self.statusBar().showMessage("No se pudo cambiar la configuración del tema de ventanas", 8000)

    # --- configuración --------------------------------------------------------

    def settings_state(self) -> dict:
        """Estado actual de todo lo que muestra el diálogo de configuración."""
        prefs = self.preferences
        return {
            "official_icon": icon.official_installed(),
            "icon_available": not self.profile.isOffTheRecord(),
            "theme_border": decoration.titlebar_hidden_by_theme(),
            "border_available": decoration.integration_supported(),
            "zoom_factor": self.group.zoom,
            "download_dir": prefs.get("download_dir") or "",
            "default_download_dir": str(settings.system_download_dir()),
            "ask_download_location": bool(prefs.get("ask_download_location")),
            "spellcheck": bool(prefs.get("spellcheck")),
            "spellcheck_languages": self.group.spellcheck_languages(),
            "dictionaries": self.group.dictionaries,
            "disable_hardware_acceleration": bool(prefs.get("disable_hardware_acceleration")),
            "discard_inactive_tabs": bool(prefs.get("discard_inactive_tabs")),
        }

    def show_settings(self) -> None:
        before = self.settings_state()
        dialog = SettingsDialog(before, self)
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self.apply_settings(before, dialog.values())

    def apply_settings(self, before: dict, chosen: dict) -> None:
        """Aplica solo lo que cambió respecto a `before`."""
        changed = {key for key, value in chosen.items() if before.get(key) != value}
        for key in ("download_dir", "ask_download_location", "spellcheck", "discard_inactive_tabs",
                    "disable_hardware_acceleration"):
            if key in changed:
                self.preferences[key] = chosen[key]
        if "spellcheck_languages" in changed:
            self.preferences["spellcheck_languages"] = [
                name for name in chosen["spellcheck_languages"] if name in self.group.dictionaries
            ]
        self.group.save()
        if changed & {"spellcheck", "spellcheck_languages"}:
            self.group.apply_spellcheck()
        if "zoom_factor" in changed:
            self.group.set_zoom(chosen["zoom_factor"])
        if "official_icon" in changed and before.get("icon_available", True):
            self._set_official_icon(chosen["official_icon"])
        restart = []
        if "theme_border" in changed and before.get("border_available"):
            if decoration.set_theme_integration(chosen["theme_border"]):
                restart.append("el borde de la ventana")
            else:
                self.statusBar().showMessage("No se pudo cambiar la configuración del tema de ventanas", 8000)
        if "disable_hardware_acceleration" in changed:
            restart.append("la aceleración por hardware")
        if restart:
            self._ask_restart("Cambió " + " y ".join(restart) + ".")

    def _set_official_icon(self, enabled: bool) -> None:
        if enabled == icon.official_installed():
            return
        if not enabled:
            icon.remove_official()
            self._apply_app_icon()
            self.statusBar().showMessage("Se volvió al icono propio de la app", 6000)
            return
        fetcher = self.group.icon_fetcher
        if fetcher is None:
            fetcher = self.group.icon_fetcher = icon.OfficialIconFetcher(self.group)
            fetcher.finished.connect(self.group.main._on_official_icon)
        self.statusBar().showMessage("Descargando el icono de Canva…", 6000)
        fetcher.start()

    def _on_official_icon(self, ok: bool) -> None:
        if ok:
            self._apply_app_icon()
            self.statusBar().showMessage("Icono de Canva instalado; el menú del sistema puede tardar en mostrarlo", 8000)
        else:
            self.statusBar().showMessage("No se pudo descargar el icono de Canva", 8000)

    def _apply_app_icon(self) -> None:
        root = icon.user_icon_root()
        current = QIcon(str(root / "256x256" / "apps" / "caspartu.png")) if icon.official_installed() else QIcon(str(icon.BUNDLED))
        QApplication.setWindowIcon(current)
        for window in self.group.windows:
            window.setWindowIcon(current)

    def _set_hardware_acceleration(self, enabled: bool) -> None:
        self._set_preference("disable_hardware_acceleration", not enabled)
        self._ask_restart("Aceleración por hardware " + ("activada." if enabled else "desactivada."))

    def confirm_reset(self) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(APP_TITLE)
        box.setText("¿Restablecer los datos de la app?")
        box.setInformativeText(
            "Se cerrará tu sesión de Canva y se borrarán la caché, las pestañas guardadas y las "
            "preferencias de esta app. Tus diseños en Canva no se tocan."
        )
        reset = box.addButton("Restablecer y reiniciar", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Cancelar", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is reset:
            self.group.reset_requested.emit()

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            "Acerca de Caspartú",
            f"<b>Caspartú</b> {__version__}<br>"
            "Cliente no oficial de canva.com hecho con Python, PySide6 y Qt WebEngine.<br><br>"
            "No está afiliada a Canva ni respaldada por Canva.<br><br>"
            '<a href="https://github.com/noquierouser/caspartu">github.com/noquierouser/caspartu</a>',
        )

    # --- descargas ------------------------------------------------------------

    def open_download_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(settings.download_dir(self.preferences))))

    def choose_download_dir(self) -> None:
        current = str(settings.download_dir(self.preferences))
        chosen = QFileDialog.getExistingDirectory(self, "Carpeta de descargas", current)
        if chosen:
            self._set_download_dir(chosen)

    def _set_download_dir(self, folder: str) -> None:
        self._set_preference("download_dir", folder)
        self.statusBar().showMessage(f"Las descargas se guardarán en {settings.download_dir(self.preferences)}", 8000)

    def _set_ask_download_location(self, enabled: bool) -> None:
        self._set_preference("ask_download_location", bool(enabled))

    # --- ventana --------------------------------------------------------------

    def _place_plus_button(self) -> None:
        bar = self.tabs.bar
        last = bar.tabRect(bar.count() - 1) if bar.count() else None
        x = (last.right() + 1) if last else chrome.BAR_SIDE_PADDING
        x = min(x, max(0, bar.width() - self.plus_button.width() - 2))
        self.plus_button.move(x, bar.tab_top())
        self.plus_button.show()
        self.plus_button.raise_()

    def _start_move(self) -> None:
        handle = self.windowHandle()
        if handle:
            handle.startSystemMove()

    def toggle_maximized(self) -> None:
        self.showNormal() if self.isMaximized() else self.showMaximized()

    def new_tab(self) -> None:
        view = self._add_tab(EDITOR)
        view.setUrl(QUrl(self.home_url))

    def _set_chrome_visible(self, visible: bool) -> None:
        self.tabs.tabBar().setVisible(visible)
        self.left_corner.setVisible(visible)
        if self.right_corner:
            self.right_corner.setVisible(visible)
        self._update_grips()

    def _update_grips(self) -> None:
        resizable = not (self.isMaximized() or self.isFullScreen())
        for grip in self.grips:
            grip.setVisible(resizable)
            if resizable:
                grip.place(self.width(), self.height())
                grip.raise_()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_grips()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange:
            self.tabs.refresh_activation()
            if not self.isActiveWindow():
                self.hover_card.hide()
        if event.type() == QEvent.Type.WindowStateChange and self.own_controls:
            maximized = self.isMaximized()
            self.maximize_button.setIcon(chrome.ui_icon("restore" if maximized else "maximize"))
            self.maximize_button.setToolTip("Restaurar" if maximized else "Maximizar")
            self._update_grips()

    def _install_shortcuts(self) -> None:
        actions = QWebEnginePage.WebAction
        close_current = lambda: self.close_tab(self.tabs.currentIndex())
        bindings = {
            "Ctrl+T": self.show_new_tab_menu,
            "Ctrl+N": self.show_new_tab_menu,
            "Ctrl+W": close_current,
            "Ctrl+F4": close_current,
            "Ctrl+Shift+T": self.reopen_closed_tab,
            "Ctrl+Tab": lambda: self._step_tab(1),
            "Ctrl+PgDown": lambda: self._step_tab(1),
            "Ctrl+Shift+Tab": lambda: self._step_tab(-1),
            "Ctrl+PgUp": lambda: self._step_tab(-1),
            "Ctrl+R": self._page_action(actions.Reload),
            "F5": self._page_action(actions.Reload),
            "Ctrl+Shift+R": self._page_action(actions.ReloadAndBypassCache),
            "Alt+Left": self._page_action(actions.Back),
            "Alt+Right": self._page_action(actions.Forward),
            "Alt+Home": lambda: self.home_view is not None and self.tabs.setCurrentWidget(self.home_view),
            "Ctrl+Shift++": lambda: self.zoom_by(1),
            "Ctrl+Shift+=": lambda: self.zoom_by(1),
            "Ctrl+Shift+-": lambda: self.zoom_by(-1),
            "Ctrl+Shift+_": lambda: self.zoom_by(-1),
            "Ctrl+Q": lambda: self.group.main.close(),
        }
        for position in range(1, 10):
            bindings[f"Ctrl+{position}"] = lambda p=position: self._select_tab(p)
        for keys, handler in bindings.items():
            shortcut = QShortcut(QKeySequence(keys), self)
            shortcut.activated.connect(handler)

    # --- cierre ---------------------------------------------------------------

    def closeEvent(self, event):
        closing = list(self.group.windows) if self is self.group.main else [self]
        if not self._close_approved and not getattr(self, "_disposed", False):
            # Antes de cerrar, las pestañas pueden avisar de cambios sin guardar.
            if not self.group.ask_to_close(closing, self._approved_close):
                event.ignore()
                return
        for popup in list(self.popups):
            popup.close()
        if self is self.group.main:
            # La sesión se toma ahora, con todas las ventanas aún abiertas.
            self.group.final_state = self.group.session_state()
            # Cerrar la ventana principal cierra las demás, como en la app oficial.
            for window in list(self.group.windows):
                if window is not self:
                    window._close_approved = True
                    window.close()
        elif not getattr(self, "_disposed", False):
            # Una ventana secundaria que se cierra devuelve sus pestañas al historial de cerradas.
            for view in self.views():
                url = view.page().pending_url or view.url().toString()
                if rules.is_canva(url):
                    self.closed_urls.append(url)
            del self.closed_urls[:-CLOSED_TABS_MAX]
            self.dispose_pages()
        super().closeEvent(event)

    def dispose_pages(self) -> None:
        """Destruye todas las páginas; debe llamarse antes de destruir el perfil."""
        if getattr(self, "_disposed", False):
            return
        self._disposed = True
        self.group.unregister(self)
        if self is self.group.main:
            self.notifier.shutdown()
        for popup in list(self.popups):
            popup.page.deleteLater()
            popup.deleteLater()
        for view in self.views():
            view.page().deleteLater()
        self.deleteLater()


def QApplication_mouse_down() -> bool:
    from PySide6.QtWidgets import QApplication

    return QApplication.mouseButtons() != Qt.MouseButton.NoButton
