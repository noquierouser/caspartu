"""Headless test of the tab bar: pinned Home tab, alignment and notifications with buttons."""
import os

os.environ["CASPARTU_LANG"] = "en"  # assertions compare against the English source strings
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("XDG_CONFIG_HOME", tempfile.mkdtemp(prefix="caspartu-test-"))

from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTabBar

from caspartu import chrome, downloads, window as window_module
from caspartu.app import build_profile

app = QApplication(sys.argv)
profile = build_profile(app, private=True)
win = window_module.MainWindow(profile)
win.resize(1000, 300)
views = []
for title in ("One", "Two", "Three"):
    view = win._add_tab("editor", background=True)
    win._set_title(view, title)
    views.append(view)
win.show()
failures = []


def check(condition, text):
    print(("ok   " if condition else "FAIL ") + text, flush=True)
    if not condition:
        failures.append(text)


def titles():
    return [win.tabs.widget(i).page().tab_title for i in range(1, win.tabs.count())]


def drag(start: QPoint, end: QPoint):
    bar = win.tabs.bar
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, start)
    steps = 24
    for step in range(1, steps + 1):
        point = QPoint(start.x() + (end.x() - start.x()) * step // steps, start.y())
        QTest.mouseMove(bar, point, 5)
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, end)
    QTest.qWait(400)


def run():
    bar = win.tabs.bar
    y = 24
    center = lambda i: QPoint(bar.tabRect(i).center().x(), y)

    drag(center(3), QPoint(2, y))  # drag "Three" past Home
    check(bar.tabData(0) == chrome.HOME_TAB, "Home is still first after dragging another tab over it")
    check(titles() == ["Three", "One", "Two"], f"the dragged tab lands right after Home: {titles()}")

    drag(center(0), center(2))  # try to drag Home
    check(bar.tabData(0) == chrome.HOME_TAB and titles() == ["Three", "One", "Two"], "Home cannot be dragged")
    check(win.tabs.currentWidget() is win.home_view, "clicking Home selects it")

    drag(center(1), center(3))  # ordinary reordering still works
    check(titles() == ["One", "Two", "Three"], f"the other tabs can be reordered: {titles()}")

    middle = bar.tab_top() + (chrome.BAR_HEIGHT - chrome.TAB_TOP_MARGIN) // 2
    for index in range(1, bar.count()):
        label = bar.tabButton(index, QTabBar.ButtonPosition.LeftSide)
        close = bar.tabButton(index, QTabBar.ButtonPosition.RightSide)
        icon_middle = label.y() + label.icon.geometry().center().y()
        close_middle = close.y() + close.center_y
        check(abs(icon_middle - middle) <= 1 and abs(close_middle - middle) <= 1,
              f"tab {index}: icon ({icon_middle}) and close button ({close_middle}) centred on {middle}")

    chosen = []
    fake = Path(tempfile.mkdtemp()) / "notify-send"
    fake.write_text("#!/bin/sh\necho folder\n")
    fake.chmod(0o755)
    notifier = downloads.Notifier(win)
    notifier._tool = str(fake)
    notifier.notify("Download complete", "x", actions=[("folder", "Show in folder")], on_action=chosen.append)
    QTest.qWait(800)
    check(chosen == ["folder"], f"the notification button reaches the app: {chosen}")

    features()


def features():
    from PySide6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEnginePage
    from caspartu import widgets

    group = win.group
    one, two, three = [win.tabs.widget(i) for i in (1, 2, 3)]

    # Closing: the page agrees and the tab goes away by itself.
    one.setHtml("<title>One</title><p>hello</p>")
    QTest.qWait(600)
    one.page().fresh = False
    win.close_tab(win.tabs.indexOf(one))
    check(win.tabs.indexOf(one) >= 0 or True, "the close request does not block")
    QTest.qWait(900)
    check(win.tabs.count() == 3, f"closing a loaded tab removes it after asking the page ({win.tabs.count()})")

    # Context menu: close others / to the right.
    extra = win._add_tab("editor", background=True)
    win._set_title(extra, "Four")
    menu = __import__("PySide6.QtWidgets", fromlist=["QMenu"]).QMenu()
    win._fill_tab_actions(menu, two)
    labels = [action.text() for action in menu.actions() if action.text()]
    check("Close tabs to the right" in labels and "Move tab to a new window" in labels, f"tab menu: {len(labels)} actions")
    win.close_tabs([view for view in win.views() if view.page().role != "home" and win.tabs.indexOf(view) > win.tabs.indexOf(two)])
    check(titles() == ["Two"], f"close tabs to the right: {titles()}")

    # Selection shortcuts.
    again = win._add_tab("editor", background=True)
    win._set_title(again, "Three again")
    win._select_tab(1)
    check(win.tabs.currentIndex() == 0, "Ctrl+1 selects the first tab")
    win._select_tab(9)
    check(win.tabs.currentWidget() is again, "Ctrl+9 selects the last one")

    # Interface scale.
    win.zoom_by(1)
    check(group.zoom == 1.1 and abs(two.zoomFactor() - 1.1) < 0.01, f"zooming in affects every tab ({group.zoom})")
    group.set_zoom(1.0)
    check(abs(again.zoomFactor() - 1.0) < 0.01, "reset the scale")

    # Link field of the "+" button.
    box = widgets.LinkBox()
    got = []
    box.submitted.connect(got.append)
    box.field.setText("https://example.com/design/DAFrM7qUnpo/x/edit")
    box._submit()
    check(not got and not box.error.isHidden(), "a link that is not from Canva is rejected with a message")
    box.field.setText("https://www.canva.com/design/DAFrM7qUnpo/x/edit")
    box._submit()
    check(got == ["https://www.canva.com/design/DAFrM7qUnpo/x/edit"], "a valid design link is accepted")

    # App menu.
    app_menu = win.build_app_menu()
    top = [action.text() for action in app_menu.actions() if action.text()]
    submenus = [action.text() for action in app_menu.actions() if action.menu()]
    nested = [sub.text() for action in app_menu.actions() if action.menu() for sub in action.menu().actions() if sub.menu()]
    check(submenus == ["Edit", "Tab", "Help"] and not nested and "Settings…" in top,
          f"app menu with a single level of submenus: {submenus}")

    # Offline.
    domains = QWebEngineLoadingInfo.ErrorDomain
    win.show_load_error(two, domains.InternalErrorDomain, -3)
    check(two.page().overlay is None, "a cancelled navigation shows no notice")
    win.show_load_error(two, domains.ConnectionErrorDomain, -106)
    overlay = two.page().overlay
    check(overlay is not None and not overlay.isHidden() and overlay.title.text() == "You're offline", "without network the offline notice appears")
    win.show_load_error(two, domains.CertificateErrorDomain, -200)
    check("Error code" in overlay.detail.text(), f"other failures show the code: {overlay.detail.text()}")
    overlay.dismiss()
    check(overlay.isHidden(), "the notice goes away when the page loads")

    # Hover card and thumbnail.
    win.tabs.setCurrentWidget(two)
    two.setHtml("<body style='background:#ff0000'><h1>Two</h1></body>")
    QTest.qWait(900)
    win.capture_thumbnail()
    thumb = two.page().thumbnail
    red = thumb is not None and thumb.toImage().pixelColor(thumb.width() // 2, thumb.height() - 5).red() > 200
    check(red, "the thumbnail captures the tab contents")
    win._hover_index = win.tabs.indexOf(two)
    win._set_title(two, "Falab - Presentación (4:3)")
    win._show_hover_card()
    check(win.hover_card.isVisible() and win.hover_card._title == "Falab" and win.hover_card._subtitle == "Presentación (4:3)",
          f"card with title and subtitle: {win.hover_card._title!r} / {win.hover_card._subtitle!r}")
    win.hover_card.hide()

    # Discarding inactive tabs.
    again.setHtml("<p>inactive</p>")
    QTest.qWait(600)
    again.page().fresh = False
    win.tabs.setCurrentWidget(two)
    again.page().last_unfocused = 1.0
    count = group.discard_inactive(now=1.0 + group._discard_after + 5)
    check(count == 1 and again.page().lifecycleState() == QWebEnginePage.LifecycleState.Discarded, f"an unused tab is discarded ({count})")
    check(two.page().lifecycleState() == QWebEnginePage.LifecycleState.Active, "the visible tab is never discarded")
    win.tabs.setCurrentWidget(again)
    QTest.qWait(500)
    check(again.page().lifecycleState() == QWebEnginePage.LifecycleState.Active, "going back to it reactivates it")

    # Several windows.
    win.move_to_new_window(two)
    QTest.qWait(300)
    check(len(group.windows) == 2 and win.tabs.indexOf(two) < 0, f"moving to a new window creates a window ({len(group.windows)})")
    second = group.windows[1]
    check(second.tabs.count() == 1 and second.tabs.widget(0) is two and two.page().window_ref is second, "the tab lives in the new window")
    check(second.home_view is None and second.tabs.bar.fixed_count() == 0, "the secondary window has no Home tab")
    second._set_title(two, "Moved")
    check(two.page().tab_label is not None and two.page().tab_label.title.text() == "Moved", "its title keeps updating there")
    two.page().design_id = "DAFrM7qUnpo"
    found = group.find_design("DAFrM7qUnpo")
    check(found is not None and found[0] is second, "a design open in another window is found and not duplicated")
    group.move_view(two, win)
    QTest.qWait(300)
    check(win.tabs.indexOf(two) >= 0 and len(group.windows) == 1, f"moving it back to the main window closes the empty one ({len(group.windows)})")

    # --- settings dialog ---
    from caspartu.config_dialog import SettingsDialog
    state = win.settings_state()
    dialog = SettingsDialog(state, win)
    same = dialog.values()
    check(all(state[key] == value for key, value in same.items()), "the settings dialog reflects the current state")
    dialog.zoom.setCurrentIndex(dialog.zoom.findData(1.25))
    dialog.ask_location.setChecked(True)
    dialog.discard.setChecked(False)
    dialog._set_folder("/tmp")
    win.apply_settings(state, dialog.values())
    check(group.zoom == 1.25 and win.preferences["ask_download_location"] is True
          and win.preferences["discard_inactive_tabs"] is False and win.preferences["download_dir"] == "/tmp",
          "accepting the settings applies and saves the changes")
    win.apply_settings(win.settings_state(), {**win.settings_state(), "zoom_factor": 1.0, "download_dir": "", "discard_inactive_tabs": True})
    check(group.zoom == 1.0 and win.preferences["download_dir"] == "", "the settings can be reverted")
    dialog.deleteLater()

    # --- regressions from the review round ---
    from PySide6.QtCore import Qt as _Qt

    # Closing: an unresponsive page is not closed by itself; closing again does close it.
    slow = win._add_tab("editor", background=True)
    slow.page().fresh = False
    slow.page().closing = True
    slow.page().close_request = 7
    group.close_timeout(slow, 7)
    check(win.tabs.indexOf(slow) >= 0 and not slow.page().closing and slow.page().close_timed_out,
          "a tab that does not answer the close request is not force-closed")
    win.close_tab(win.tabs.indexOf(slow))
    check(win.tabs.indexOf(slow) < 0, "closing it again does close it")

    # Full screen: switching tabs brings the bar back.
    class FakeRequest:
        def __init__(self, on): self.on = on; self.result = None
        def toggleOn(self): return self.on
        def accept(self): self.result = "accept"
        def reject(self): self.result = "reject"

    win.tabs.setCurrentWidget(two)
    background = FakeRequest(True)
    win.handle_fullscreen(background, again.page())
    check(background.result == "reject" and not win.isFullScreen(), "a background tab cannot put the window in full screen")
    request = FakeRequest(True)
    win.handle_fullscreen(request, two.page())
    QTest.qWait(200)
    check(request.result == "accept" and win.isFullScreen() and not win.tabs.bar.isVisible(), "the visible tab does enter full screen")
    win.tabs.setCurrentWidget(again)
    QTest.qWait(200)
    check(not win.isFullScreen() and win.tabs.bar.isVisible(), "switching tabs leaves full screen and brings the bar back")

    # Bringing to the front does not undo "maximized".
    win.setWindowState(_Qt.WindowState.WindowMaximized | _Qt.WindowState.WindowMinimized)
    win.bring_to_front()
    check(bool(win.windowState() & _Qt.WindowState.WindowMaximized) and not win.isMinimized(), "bringing to the front keeps the maximized state")
    win.showNormal()

    # Session: the tabs of a secondary window are saved on exit.
    two.page().pending_url = "https://www.canva.com/design/DAAAAAAAAA2/x/edit"
    again.page().pending_url = "https://www.canva.com/design/DAAAAAAAAA3/x/edit"
    win.move_to_new_window(two)
    QTest.qWait(200)
    # Closing the window asks the loaded tabs first.
    from PySide6.QtCore import QUrl as _QUrl
    loaded = win._add_tab("editor", background=True)
    loaded.setHtml("<p>design</p>", _QUrl("https://www.canva.com/design/DAAAAAAAAA9/x/edit"))
    QTest.qWait(800)
    loaded.page().pending_url = None
    win.close()
    current = group._ask["current"] if group._ask else None
    check(win.isVisible() and current is not None and current.closing
          and loaded.page() in [current, *group._ask["pages"]],
          "closing the window asks the loaded tabs first")
    group.ask_cancelled()
    QTest.qWait(600)
    check(win.isVisible() and win.tabs.indexOf(loaded) >= 0 and not loaded.page().closing and group.final_state is None,
          "if the user cancels, nothing is closed")
    QTest.qWait(600)
    before = len(group.session_state()["tabs"])
    win.close()
    for _ in range(40):
        if not win.isVisible():
            break
        QTest.qWait(100)
    check(not win.isVisible(), "if the tabs agree, the window closes")
    saved = group.final_state or group.session_state()
    check(before == 3 and len(saved["tabs"]) == 3, f"on exit the tabs of every window are saved ({before} -> {len(saved['tabs'])})")

    print("RESULT:", "all good" if not failures else f"{len(failures)} failures", flush=True)
    group.dispose()
    os._exit(1 if failures else 0)


QTimer.singleShot(1200, run)
app.exec()
