"""Main window with tabs, login popup windows and permissions."""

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
from .i18n import tr

log = logging.getLogger("caspartu.window")

APP_TITLE = "Caspartú"
LOADING_TITLE = tr("Loading…")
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
    """Open `url` in the system browser."""
    log.info("sent to the system browser: %s", rules.redact(url))
    QDesktopServices.openUrl(QUrl(url))


class WebPage(QWebEnginePage):
    """Page that applies the navigation rules for its role."""

    def __init__(self, profile: QWebEngineProfile, role: str, window: "MainWindow", parent=None):
        super().__init__(profile, parent)
        self.role = role
        self.window_ref = window
        self.fresh = True  # has not shown any Canva page yet
        self.design_id: str | None = None
        self.pending_url: str | None = None  # restored tab that has not been loaded yet
        self.tab_label = None  # chrome.TabLabel of its tab, if it has one
        self.tab_title = ""
        self.closing = False  # a close was requested and the page may still refuse
        self.close_cancelled = False
        self.close_request = 0  # number of the close request in progress
        self.close_timed_out = False  # the last request got no answer
        self.dialog_open = False
        self.last_unfocused = time.monotonic()
        self.thumbnail = None  # QPixmap from the last time it was visible
        self.overlay = None  # widgets.OfflineOverlay, if a load ever failed
        if role != POPUP:
            # Minimal bridge for the eyedropper; login windows do not get it.
            self.channel = QWebChannel(self)
            self.eyedropper = EyeDropperBridge(self, window.picker)
            self.channel.registerObject(BRIDGE_NAME, self.eyedropper)
            self.setWebChannel(self.channel)
        # Always through window_ref: a tab can move to another window.
        self.newWindowRequested.connect(lambda request: self.window_ref.handle_new_window(self, request))
        self.permissionRequested.connect(self._on_permission)
        self.fullScreenRequested.connect(lambda request: self.window_ref.handle_fullscreen(request, self))
        self.webAuthUxRequested.connect(self._on_webauth)
        self.renderProcessTerminated.connect(
            lambda status, code: log.error("render process terminated (%s, code %s)", status.name, code)
        )

    def acceptNavigationRequest(self, url: QUrl, nav_type, is_main_frame: bool) -> bool:
        scheme = url.scheme()
        if scheme == "canva":
            # Handoff to the desktop app: it does not exist on Linux, so we carry on right here.
            self.window_ref.handle_desktop_handoff(self)
            return False
        if not rules.is_web_scheme(scheme):
            # With the scheme policy left open, any other protocol ends up here.
            # Only a click on a mail or phone link goes out to the system; everything else is blocked.
            link_click = nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked
            if is_main_frame and link_click and scheme in ("mailto", "tel"):
                open_external(url.toString())
            else:
                log.info("blocked protocol: %s", scheme)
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
            log.info("blocked navigation: %s", rules.redact(target))
        if self.fresh and self.role == EDITOR:
            self.window_ref.discard_page(self)
        return False

    def _on_webauth(self, request) -> None:
        # Security key or passkey: the dialog goes over the window showing this page.
        view = QWebEngineView.forPage(self)
        webauth.show_dialog(request, view.window() if view is not None else self.window_ref)

    def javaScriptConfirm(self, url: QUrl, message: str) -> bool:
        if not self.closing:
            return super().javaScriptConfirm(url, message)
        # The page has unsaved changes and Chromium asks before closing it.
        self.dialog_open = True
        if self.window_ref.group.asking(self):
            # The whole window is closing: show which tab this is about.
            self.window_ref.show_page(self)
        box = QMessageBox(self.window_ref)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle(APP_TITLE)
        box.setText(tr("Leave this tab?"))
        box.setInformativeText(tr("Changes you made may not be saved."))
        leave = box.addButton(tr("Continue"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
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
            log.info("permission granted: %s", kind.name)
            permission.grant()
        else:
            log.info("permission denied: %s for %s", kind.name, rules.redact(origin))
            permission.deny()


class PopupWindow(QMainWindow):
    """Login popup window; it closes itself when the page asks for it."""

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
        # While a page loads its "title" is the whole URL; sign-in URLs run to thousands of characters.
        self.page.titleChanged.connect(
            lambda title: self.setWindowTitle(APP_TITLE if rules.is_provisional_title(title) else title)
        )
        self.page.windowCloseRequested.connect(self.close)
        self.page.geometryChangeRequested.connect(lambda rect: self.resize(rect.size()) if rect.isValid() else None)

    def closeEvent(self, event):
        self.owner.forget_popup(self)
        super().closeEvent(event)


def spellcheck_dictionaries() -> list[str]:
    """Languages with an installed dictionary for the Qt WebEngine spell checker."""
    folders = []
    if os.environ.get("QTWEBENGINE_DICTIONARIES_PATH"):
        folders.append(Path(os.environ["QTWEBENGINE_DICTIONARIES_PATH"]))
    folders.append(Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.DataPath)) / "qtwebengine_dictionaries")
    for folder in folders:
        if folder.is_dir():
            return sorted(entry.stem for entry in folder.glob("*.bdic"))
    return []


def discard_after_seconds() -> int:
    """Idle time after which a tab releases its memory; the less RAM, the shorter the wait."""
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
    """What all windows share: preferences, downloads, zoom and closed tabs."""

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
        self.final_state: dict | None = None  # session captured right before the windows close
        self.icon_fetcher = None
        self._ask: dict | None = None  # query in progress to the tabs before closing windows
        self._ask_serial = 0
        self._force_until = 0.0  # after a tab that did not answer, trying again closes without asking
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
            self.main.statusBar().showMessage(
                tr("Interface scale: {percent}%").format(percent=round(self.zoom * 100)), 3000
            )

    # --- spell checker --------------------------------------------------------

    def spellcheck_languages(self) -> list[str]:
        chosen = [name for name in self.preferences.get("spellcheck_languages") or [] if name in self.dictionaries]
        if chosen:
            return chosen
        # By default only the system language: a dictionary for another language would underline everything.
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

    # --- memory ---------------------------------------------------------------

    # --- ask before closing windows -----------------------------------------------

    def ask_to_close(self, windows: list, on_accept) -> bool:
        """Give the tabs in `windows` a chance to warn about unsaved changes.

        Returns True if there is nothing to ask and closing can go ahead right away. Otherwise
        it asks the tabs one at a time and calls `on_accept` once all of them agree; if the
        user cancels on any of them, nothing is closed.
        """
        if self._ask is not None:
            return False  # a query is already in progress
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
        """The page agreed to close. True if the answer was for the window-level query."""
        if not self.asking(page):
            return False
        page.closing = False
        self._ask["current"] = None
        self._ask_serial += 1  # cancels this page's timer
        self._ask_next()
        return True

    def ask_cancelled(self) -> None:
        """The user chose to stay: closing the windows is abandoned."""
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
            # The user still has the question on screen: keep waiting.
            QTimer.singleShot(CLOSE_TIMEOUT_MS, self, lambda: self._ask_timeout(serial))
            return
        self.ask_cancelled()
        self._force_until = time.monotonic() + 30
        if self.main is not None:
            self.main.statusBar().showMessage(
                tr("A tab did not respond. Close the window again to force it to close."), 10000
            )

    def approve_close(self) -> None:
        """Mark every window to close without asking (already asked, or not applicable)."""
        for window in self.windows:
            window._close_approved = True

    def close_timeout(self, view, request: int) -> None:
        """The page did not answer the close request.

        It is not closed by force: it might have unsaved changes and just be slow. The
        request is released and, if the user closes it again, then it does get closed.
        """
        if not shiboken6.isValid(view):
            return
        page = view.page()
        if page.close_request != request or not page.closing or page.dialog_open:
            return
        page.closing = False
        page.close_timed_out = True
        page.window_ref.statusBar().showMessage(
            tr("The tab did not respond. Close it again to force it to close."), 10000
        )

    def discard_inactive(self, now: float | None = None) -> int:
        """Discard tabs that have not been seen for a long time; they reload when revisited."""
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
                # Qt marks as Active the pages that are best left alone (visible, playing sound…).
                or page.recommendedState() == QWebEnginePage.LifecycleState.Active
                or page.lifecycleState() == QWebEnginePage.LifecycleState.Discarded
                or now - page.last_unfocused < self._discard_after
            ):
                continue
            page.setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
            discarded += 1
        if discarded:
            log.info("inactive tabs discarded: %d", discarded)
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
        # frameless: the app draws everything; theme: the theme provides border, shadow and
        # rounded corners but no title bar; system: full system decoration, no buttons of our own.
        self.frame_mode = frame_mode
        self.own_controls = frame_mode != decoration.SYSTEM
        if frame_mode == decoration.FRAMELESS:
            # No system frame: the tab row acts as the title bar, as in the official app.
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

    # --- tabs -----------------------------------------------------------------

    def _add_tab(self, role: str, background: bool = False) -> QWebEngineView:
        view = widgets.WebView(self.tabs)
        page = WebPage(self.profile, role, self, view)
        view.setPage(page)
        view.setZoomFactor(self.group.zoom)
        # Signals go through window_ref: the tab can move to another window.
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
        """Place a view in this window's tab bar, with its icon, title and close button."""
        page = view.page()
        page.window_ref = self
        index = self.tabs.addTab(view, "")
        if page.role == HOME:
            self.tabs.setTabIcon(index, chrome.ui_icon("home"))
            self.tabs.bar.setTabData(index, chrome.HOME_TAB)
            self.tabs.setTabToolTip(index, tr("Home"))
        else:
            # Our own icon, title and close button: they always take up the same space,
            # so the tab neither changes width nor jumps while it loads.
            page.tab_label = chrome.TabLabel(self._placeholder_icon)
            self.tabs.bar.setTabButton(index, QTabBar.ButtonPosition.LeftSide, page.tab_label)
            close = chrome.TabCloseButton(tr("Close tab"))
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
        """Take a view out of the tab bar without destroying it (to move it to another window)."""
        index = self.tabs.indexOf(view)
        if index >= 0:
            self._leave_fullscreen(view.page())
            view.page().tab_label = None  # Qt destroys the tab's buttons when it is removed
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
            view.page().last_unfocused = 0  # 0: visible
            if view.page().pending_url:
                # Restored tabs are only loaded once they are shown.
                url, view.page().pending_url = view.page().pending_url, None
                view.setUrl(QUrl(url))
        self._update_window_title()

    def restore_tabs(self, entries: list[dict]) -> None:
        """Recreate the tabs of the previous session without loading them yet."""
        for entry in entries:
            url = entry["url"]
            view = self._add_tab(EDITOR, background=True)
            page = view.page()
            page.pending_url = url
            page.design_id = rules.dedupe_id(url)
            page.fresh = False
            self._set_title(view, entry.get("title") or "Canva")

    def session_state(self) -> dict:
        """Open tabs and window size, to be saved on exit."""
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
        """Open a Canva URL: focus the design's tab if it already exists, or create one."""
        existing = self.group.find_design(rules.dedupe_id(url))
        if existing:
            self.group.focus(*existing)
            return existing[1]
        view = self._add_tab(EDITOR, background)
        view.setUrl(QUrl(url))
        return view

    def open_link(self, url: str) -> None:
        """Open a link that came from outside: designs in their own tab, everything else in Home."""
        if rules.design_id(url) or "/design" in rules.redact(url) or self.home_view is None:
            self.open_url(url)
        else:
            self.home_view.setUrl(QUrl(url))
            self.tabs.setCurrentWidget(self.home_view)

    def bring_to_front(self, activation_token: str = "") -> None:
        """Show and focus the window; on Wayland it uses the token of whoever requested it."""
        if activation_token:
            os.environ["XDG_ACTIVATION_TOKEN"] = activation_token
        if self.isMinimized():
            # Only the minimized state is cleared: showNormal() would also undo the maximized one.
            self.setWindowState(self.windowState() & ~Qt.WindowState.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    # --- closing tabs ---------------------------------------------------------

    def close_tab(self, index: int, force: bool = False) -> None:
        """Close a tab; if the page has unsaved changes, Chromium asks first."""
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
            # Last time the page did not answer: trying again closes it without waiting.
            self._remove_view(view)
            return
        page.closing = True
        page.close_cancelled = False
        page.close_request += 1
        request = page.close_request
        # Ask the page to close: if it agrees, windowCloseRequested arrives and the tab is removed.
        page.triggerAction(QWebEnginePage.WebAction.RequestClose)
        QTimer.singleShot(CLOSE_TIMEOUT_MS, self.group, lambda: self.group.close_timeout(view, request))

    def show_page(self, page) -> None:
        """Bring the tab of `page` into view and raise the window."""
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
        """Close a newly created tab that turned out not to be a Canva page."""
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

    # --- page state -----------------------------------------------------------

    def _on_title_changed(self, view: QWebEngineView, title: str) -> None:
        index = self.tabs.indexOf(view)
        if index < 0:
            return
        # While loading, Qt reports the URL as the title and Canva sets "Redirecting…";
        # those provisional titles are ignored so the tab does not flicker.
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
        if index >= 0 and view.page().tab_label and not icon.isNull():  # Home keeps its house icon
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
                # The design was already open: focus that tab and discard this one.
                log.info("design already open, focusing the existing tab")
                self.group.focus(*existing)
                self.discard_page(page)
                return
        page.design_id = new_id

    def _on_load_finished(self, view: QWebEngineView) -> None:
        page = view.page()
        if page.tab_label:
            page.tab_label.set_loading(False)
        view.setZoomFactor(self.group.zoom)  # Chromium may forget the zoom when changing sites
        if view is self.current_view():
            QTimer.singleShot(1500, self, self.capture_thumbnail)

    def _on_loading(self, view: QWebEngineView, info: QWebEngineLoadingInfo) -> None:
        """Show the offline or error notice when the page fails to load."""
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
            return  # navigations cancelled or blocked by our rules: not a failure
        page = view.page()
        if page.overlay is None:
            page.overlay = widgets.OfflineOverlay(view)
            page.overlay.retry.connect(lambda: self._retry(view))
        offline = widgets.is_offline_error(domain, code) and domain != domains.CertificateErrorDomain
        log.warning("page failed to load (%s, code %s)", domain.name, code)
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

    # --- thumbnails and hover card --------------------------------------------

    def _capture_on_enter(self) -> None:
        # When the mouse enters the tab bar; rate-limited, because capturing a heavy design is expensive.
        now = time.monotonic()
        if now - self._last_capture >= THUMBNAIL_MIN_INTERVAL:
            self.capture_thumbnail()

    def capture_thumbnail(self) -> None:
        """Store a thumbnail of the visible tab (hidden ones cannot be captured)."""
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

    # --- new windows ----------------------------------------------------------

    def handle_new_window(self, source: WebPage, request: QWebEngineNewWindowRequest) -> None:
        url = request.requestedUrl().toString()
        destination = request.destination()
        is_dialog = destination == QWebEngineNewWindowRequest.DestinationType.InNewDialog
        decision = rules.POPUP if source.role == POPUP else rules.classify_new_window(url, is_dialog)
        log.info("new window (%s) -> %s: %s", destination.name, decision, rules.redact(url))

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
        """Skip the "Opening in the desktop app" screen by reloading with Canva's parameter."""
        target = rules.continue_in_browser(page.url().toString())
        if target:
            log.info("desktop app handoff skipped for %s", rules.redact(target))
            page.setUrl(QUrl(target))
        else:
            log.info("canva:// link ignored")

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

    # --- fullscreen -----------------------------------------------------------

    def handle_fullscreen(self, request, page: WebPage | None = None) -> None:
        current = self.current_view()
        if request.toggleOn():
            # Only the visible tab may take over the screen: neither login windows nor background tabs.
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
        """Leave fullscreen if `page` was the one holding it (the tab is switched, closed or moved)."""
        if page is None or page is not self._fullscreen_page:
            return
        self._fullscreen_page = None
        if shiboken6.isValid(page):
            page.triggerAction(QWebEnginePage.WebAction.ExitFullScreen)
        self._restore_from_fullscreen()

    # --- top bar --------------------------------------------------------------

    def _build_chrome(self) -> None:
        self.menu_button = chrome.chrome_button("dots", tr("App menu"), "menu", QSize(34, 20), icon_size=20)
        # The menu is opened by hand: with setMenu() Qt reserves room for an arrow and pushes the icon off centre.
        self.menu_button.clicked.connect(self.show_app_menu)
        self.left_corner = chrome.CornerBox([self.menu_button], margins=(11, chrome.TAB_TOP_MARGIN, 3, 0))
        self.tabs.setCornerWidget(self.left_corner, Qt.Corner.TopLeftCorner)

        self.plus_button = chrome.chrome_button(
            "plus", tr("New tab"), "plus",
            QSize(chrome.FIXED_TAB_WIDTH, chrome.BAR_HEIGHT - chrome.TAB_TOP_MARGIN), icon_size=16,
        )
        self.plus_button.setParent(self.tabs.bar)
        self.plus_button.clicked.connect(self.show_new_tab_menu)
        self.tabs.bar.layoutChanged.connect(self._place_plus_button)

        self.grips: list[chrome.EdgeGrip] = []
        self.right_corner = None
        if self.own_controls:
            size = QSize(46, chrome.BAR_HEIGHT)
            minimize = chrome.chrome_button("minimize", tr("Minimize"), "window", size)
            self.maximize_button = chrome.chrome_button("maximize", tr("Maximize"), "window", size)
            close = chrome.chrome_button("close", tr("Close"), "close", size)
            minimize.clicked.connect(self.showMinimized)
            self.maximize_button.clicked.connect(self.toggle_maximized)
            close.clicked.connect(self.close)
            self.right_corner = chrome.CornerBox([minimize, self.maximize_button, close], margins=(52, 0, 0, 0), spacing=0)
            self.tabs.setCornerWidget(self.right_corner, Qt.Corner.TopRightCorner)
            self.tabs.dragRequested.connect(self._start_move)
            self.tabs.maximizeToggled.connect(self.toggle_maximized)
            if self.frame_mode == decoration.FRAMELESS:
                # With theme decoration, the system's own border already allows resizing.
                self.grips = [chrome.EdgeGrip(edges, self) for edges in chrome.ALL_EDGES]

    # --- menus ----------------------------------------------------------------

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
        """Ctrl+1…8 select that tab; Ctrl+9 selects the last one."""
        count = self.tabs.count()
        index = count - 1 if position == 9 else position - 1
        if 0 <= index < count:
            self.tabs.setCurrentIndex(index)

    def build_app_menu(self) -> QMenu:
        """The "⋯" menu: frequent actions at the top and a single level of submenus.

        Preferences are not here: they all live in the settings dialog.
        """
        menu = QMenu(self)
        current = self.current_view()
        actions = QWebEnginePage.WebAction
        if self.home_view is not None:
            menu.addAction(tr("Home") + "\tAlt+Home", lambda: self.tabs.setCurrentWidget(self.home_view))
        menu.addAction(tr("New tab…") + "\tCtrl+T", self.show_new_tab_menu)
        reopen = menu.addAction(tr("Reopen last closed tab") + "\tCtrl+Shift+T", self.reopen_closed_tab)
        reopen.setEnabled(bool(self.closed_urls))
        menu.addAction(tr("Reload tab") + "\tCtrl+R", self._page_action(actions.Reload))
        menu.addSeparator()

        # Scale on a single row, no submenu: − 100 % +
        zoom_row = widgets.ZoomRow(tr("Scale"), round(self.group.zoom * 100), menu)
        zoom_row.stepped.connect(lambda direction: (self.zoom_by(direction), zoom_row.set_percent(round(self.group.zoom * 100))))
        zoom_row.reset.connect(lambda: (self.group.set_zoom(1.0), zoom_row.set_percent(100)))
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(zoom_row)
        menu.addAction(holder)
        menu.addAction(tr("Open downloads folder"), self.open_download_dir)
        menu.addSeparator()

        edit = menu.addMenu(tr("Edit"))
        for label, action, keys in (
            (tr("Undo"), actions.Undo, "Ctrl+Z"),
            (tr("Redo"), actions.Redo, "Ctrl+Shift+Z"),
            (None, None, None),
            (tr("Cut"), actions.Cut, "Ctrl+X"),
            (tr("Copy"), actions.Copy, "Ctrl+C"),
            (tr("Paste"), actions.Paste, "Ctrl+V"),
            (tr("Paste and match style"), actions.PasteAndMatchStyle, "Ctrl+Shift+V"),
            (tr("Select all"), actions.SelectAll, "Ctrl+A"),
        ):
            if label is None:
                edit.addSeparator()
                continue
            # The shortcut is only displayed: the page itself already responds to those keys.
            edit.addAction(f"{label}\t{keys}", self._page_action(action))

        tab_menu = menu.addMenu(tr("Tab"))
        tab_menu.addAction(tr("Select next tab") + "\tCtrl+Tab", lambda: self._step_tab(1))
        tab_menu.addAction(tr("Select previous tab") + "\tCtrl+Shift+Tab", lambda: self._step_tab(-1))
        tab_menu.addSeparator()
        self._fill_tab_actions(tab_menu, current)
        menu.addSeparator()

        menu.addAction(tr("Settings…"), self.show_settings)
        help_menu = menu.addMenu(tr("Help"))
        help_menu.addAction(tr("Canva Help"), lambda: open_external(HELP_URL))
        if not self.profile.isOffTheRecord():
            # A temporary session has no data of its own to reset.
            help_menu.addAction(tr("Reset app data…"), self.confirm_reset)
        help_menu.addSeparator()
        help_menu.addAction(tr("About Caspartú"), self.show_about)
        menu.addSeparator()
        if self.secondary:
            menu.addAction(tr("Close window"), self.close)
        menu.addAction(tr("Quit Caspartú") + "\tCtrl+Q", self.group.main.close)
        return menu

    def show_app_menu(self) -> None:
        self.hover_card.hide()
        menu = self.build_app_menu()
        menu.exec(self.menu_button.mapToGlobal(QPoint(0, self.menu_button.height() + 2)))
        menu.deleteLater()

    def _fill_tab_actions(self, menu: QMenu, view: QWebEngineView | None) -> None:
        """Actions on one specific tab (Tab menu and right-click on the tab bar)."""
        editors = [other for other in self.views() if other.page().role != HOME]
        is_editor = view is not None and view.page().role != HOME
        position = self.tabs.indexOf(view) if view is not None else -1
        right = [other for other in editors if self.tabs.indexOf(other) > position]
        others = [other for other in editors if other is not view]
        if view is not None:
            menu.addAction(tr("Reload tab"), view.reload)
        reopen = menu.addAction(tr("Reopen last closed tab"), self.reopen_closed_tab)
        reopen.setEnabled(bool(self.closed_urls))
        menu.addSeparator()
        menu.addAction(tr("Close tab"), lambda: self._close_view(view)).setEnabled(is_editor)
        menu.addAction(tr("Close other tabs"), lambda: self.close_tabs(others)).setEnabled(bool(others))
        menu.addAction(tr("Close tabs to the right"), lambda: self.close_tabs(right)).setEnabled(bool(right))
        menu.addAction(tr("Close all tabs"), lambda: self.close_tabs(editors)).setEnabled(bool(editors))
        menu.addSeparator()
        if self.secondary:
            move = menu.addAction(
                tr("Move tab to the main window"), lambda: self.group.move_view(view, self.group.main)
            )
            move.setEnabled(is_editor)
        can_split = is_editor and not (self.secondary and self.tabs.count() <= 1)
        menu.addAction(tr("Move tab to a new window"), lambda: self.move_to_new_window(view)).setEnabled(can_split)

    def _show_tab_menu(self, index: int, position: QPoint) -> None:
        self.hover_card.hide()
        self._hover_timer.stop()
        menu = QMenu(self)
        self._fill_tab_actions(menu, self.tabs.widget(index) if index >= 0 else None)
        menu.exec(position)
        menu.deleteLater()

    def show_new_tab_menu(self) -> None:
        """Menu of the "+" button: paste a design link or open a tab on Home."""
        self.hover_card.hide()
        menu = QMenu(self)
        box = widgets.LinkBox(menu)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(box)
        menu.addAction(holder)
        menu.addSeparator()
        menu.addAction(tr("New tab on Home"), self.new_tab)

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

    # --- preferences ----------------------------------------------------------

    def _set_preference(self, key: str, value) -> None:
        self.preferences[key] = value
        self.group.save()

    def zoom_by(self, direction: int) -> None:
        self.group.set_zoom(settings.zoom_step(self.group.zoom, direction))

    def _ask_restart(self, text: str) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Information)
        box.setWindowTitle(APP_TITLE)
        box.setText(text)
        keeps = "" if self.profile.isOffTheRecord() else " " + tr("Your tabs will be kept.")
        box.setInformativeText(tr("The change takes effect when Caspartú restarts.") + keeps)
        now = box.addButton(tr("Restart now"), QMessageBox.ButtonRole.AcceptRole)
        box.addButton(tr("Later"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is now:
            self.group.restart_requested.emit()

    # --- settings -------------------------------------------------------------

    def settings_state(self) -> dict:
        """Current state of everything the settings dialog shows."""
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
        """Apply only what changed relative to `before`."""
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
                restart.append(tr("the window border"))
            else:
                self.statusBar().showMessage(tr("Could not change the window theme settings"), 8000)
        if "disable_hardware_acceleration" in changed:
            restart.append(tr("hardware acceleration"))
        if restart:
            self._ask_restart(tr("You changed {items}.").format(items=tr(" and ").join(restart)))

    def _set_official_icon(self, enabled: bool) -> None:
        if enabled == icon.official_installed():
            return
        if not enabled:
            icon.remove_official()
            self._apply_app_icon()
            self.statusBar().showMessage(tr("Switched back to the app's own icon"), 6000)
            return
        fetcher = self.group.icon_fetcher
        if fetcher is None:
            fetcher = self.group.icon_fetcher = icon.OfficialIconFetcher(self.group)
            fetcher.finished.connect(self.group.main._on_official_icon)
        self.statusBar().showMessage(tr("Downloading the Canva icon…"), 6000)
        fetcher.start()

    def _on_official_icon(self, ok: bool) -> None:
        if ok:
            self._apply_app_icon()
            self.statusBar().showMessage(
                tr("Canva icon installed; the system menu may take a while to show it"), 8000
            )
        else:
            self.statusBar().showMessage(tr("Could not download the Canva icon"), 8000)

    def _apply_app_icon(self) -> None:
        root = icon.user_icon_root()
        current = QIcon(str(root / "256x256" / "apps" / "caspartu.png")) if icon.official_installed() else QIcon(str(icon.BUNDLED))
        QApplication.setWindowIcon(current)
        for window in self.group.windows:
            window.setWindowIcon(current)

    def confirm_reset(self) -> None:
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(APP_TITLE)
        box.setText(tr("Reset app data?"))
        box.setInformativeText(
            tr(
                "You will be signed out of Canva, and the cache, saved tabs and preferences of "
                "this app will be deleted. Your designs in Canva are not affected."
            )
        )
        reset = box.addButton(tr("Reset and restart"), QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(tr("Cancel"), QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is reset:
            self.group.reset_requested.emit()

    def show_about(self) -> None:
        QMessageBox.about(
            self,
            tr("About Caspartú"),
            f"<b>Caspartú</b> {__version__}<br>"
            + tr("Unofficial client for canva.com built with Python, PySide6 and Qt WebEngine.")
            + "<br><br>"
            + tr("It is not affiliated with or endorsed by Canva.")
            + "<br><br>"
            + '<a href="https://github.com/noquierouser/caspartu">github.com/noquierouser/caspartu</a>',
        )

    # --- downloads ------------------------------------------------------------

    def open_download_dir(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(settings.download_dir(self.preferences))))

    # --- window ---------------------------------------------------------------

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
            self.maximize_button.setToolTip(tr("Restore") if maximized else tr("Maximize"))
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

    # --- closing --------------------------------------------------------------

    def closeEvent(self, event):
        closing = list(self.group.windows) if self is self.group.main else [self]
        if not self._close_approved and not getattr(self, "_disposed", False):
            # Before closing, tabs get a chance to warn about unsaved changes.
            if not self.group.ask_to_close(closing, self._approved_close):
                event.ignore()
                return
        for popup in list(self.popups):
            popup.close()
        if self is self.group.main:
            # The session is captured now, while every window is still open.
            self.group.final_state = self.group.session_state()
            # Closing the main window closes the others, as in the official app.
            for window in list(self.group.windows):
                if window is not self:
                    window._close_approved = True
                    window.close()
        elif not getattr(self, "_disposed", False):
            # A secondary window that closes hands its tabs back to the closed-tabs history.
            for view in self.views():
                url = view.page().pending_url or view.url().toString()
                if rules.is_canva(url):
                    self.closed_urls.append(url)
            del self.closed_urls[:-CLOSED_TABS_MAX]
            self.dispose_pages()
        super().closeEvent(event)

    def dispose_pages(self) -> None:
        """Destroy all pages; must be called before the profile is destroyed."""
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
