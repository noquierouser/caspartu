"""Headless smoke test: opens the real window with a temporary profile.

Usage: QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu python3 tests/smoke_window.py
"""

import os
import sys
from pathlib import Path

os.environ["CASPARTU_LANG"] = "en"  # deterministic English UI strings

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication

from caspartu import window as window_module
from caspartu.app import build_profile, handle_instance_message
from caspartu.instance import InstanceServer, send_to_running
from caspartu.eyedropper import CANCELLED, ColorPicker


class FakePicker(ColorPicker):
    """Answers without opening the real picker: first a colour, then a cancellation."""

    answers = [("picked", "#12ab34"), ("failed", CANCELLED)]

    def pick(self) -> bool:
        if self._busy or not self.answers:
            return False
        self._busy = True
        kind, value = self.answers.pop(0)
        QTimer.singleShot(50, lambda: getattr(self, kind).emit(value))
        return True


external: list[str] = []
window_module.open_external = external.append

app = QApplication(sys.argv)
profile = build_profile(app, private=True)
win = window_module.MainWindow(profile, picker=FakePicker())
win.show()
failures: list[str] = []
handoff_view = None
server = None
started = False
give_up = False


def check(condition: bool, text: str) -> None:
    print(("ok   " if condition else "FAIL ") + text, flush=True)
    if not condition:
        failures.append(text)


def open_windows(ok: bool) -> None:
    global started
    if started:
        return
    if not ok and not give_up:
        # A redirect on the way to the home page reports an aborted load first; wait for
        # the real one, and only accept a failure once the fallback timer has fired.
        print(f"(load reported as failed at {win.home_view.url().toString()}; waiting)", flush=True)
        return
    started = True
    check(ok, "the home page loaded")
    win.home_view.page().runJavaScript(
        "window.open('https://example.com/');"
        "window.open('https://www.canva.com/templates');"
        "window.open('https://accounts.google.com/', 'login', 'width=500,height=600');"
    )
    # Handoff: a canva:// link fired by the page, without a click, in a separate tab.
    global handoff_view
    handoff_view = win.open_url("https://www.canva.com/templates")
    QTimer.singleShot(3000, lambda: handoff_view.page().runJavaScript(
        "location.href = 'canva://url/templates'; const f = document.createElement('iframe');"
        "f.src = 'zoommtg://probe'; document.body.appendChild(f);"))
    win.home_view.page().runJavaScript(
        "window.__dropper = {type: typeof window.EyeDropper, leaked: typeof window.QWebChannel};"
        "new EyeDropper().open().then(r => { window.__dropper.first = r.sRGBHex;"
        "  return new EyeDropper().open(); }).then(r => { window.__dropper.second = 'resolved'; },"
        "  e => { window.__dropper.second = e.name; });"
    )
    QTimer.singleShot(7000, verify)


def verify() -> None:
    roles = [view.page().role for view in win.views()]
    urls = [view.url().host() for view in win.views()]
    check(external == ["https://example.com/"], f"external link sent to the browser: {external}")
    check(roles == ["home", "editor", "editor"], f"tabs: {roles} {urls}")
    check("continue_in_browser=true" in handoff_view.url().query(), f"handoff skipped: {handoff_view.url().toString()}")
    check(external == ["https://example.com/"], "no unknown scheme was handed to the system")
    win.close_tab(win.tabs.indexOf(handoff_view), force=True)
    win.closed_urls.clear()
    check(len(win.popups) == 1, f"popup windows: {len(win.popups)}")
    check(win.tabs.tabBar().tabButton(0, win.tabs.tabBar().ButtonPosition.RightSide) is None, "Home has no close button")
    win.close_tab(0)
    check(win.tabs.count() == 2, "the Home tab cannot be closed")
    win.close_tab(1, force=True)
    check(win.tabs.count() == 1 and len(win.closed_urls) == 1, "closing a tab keeps it for reopening")
    win.reopen_closed_tab()
    check(win.tabs.count() == 2, "reopen closed tab")
    first = win.open_url("https://www.canva.com/design/DAFrM7qUnpo/x/edit")
    first.page().design_id = "DAFrM7qUnpo"  # without a session Canva redirects to the login page; set by hand
    count = win.tabs.count()
    second = win.open_url("https://www.canva.com/design/DAFrM7qUnpo/y/view")
    check(second is first and win.tabs.count() == count, "a design that is already open is not duplicated")
    # Single instance: a canva:// link delivered through the socket opens its tab.
    name = f"caspartu-test-{os.getpid()}"
    check(not send_to_running({"url": ""}, name), "nothing is delivered without a running instance")
    global server
    server = InstanceServer(name)
    server.message.connect(lambda data: handle_instance_message(win, data))
    before = win.tabs.count()
    check(send_to_running({"url": "canva://url/design/DAHXPnY4EzU/abc/edit", "token": ""}, name), "the second launch delivers its link")
    send_to_running({"url": "canva://url/../etc", "token": ""}, name)
    QTimer.singleShot(1500, lambda: verify_instance(before))


def verify_instance(before: int) -> None:
    check(win.tabs.count() == before + 1, f"the canva:// link opened a tab ({before} -> {win.tabs.count()})")
    server.close()
    win.home_view.page().runJavaScript("JSON.stringify(window.__dropper)", 0, verify_dropper)


def verify_dropper(raw) -> None:
    import json

    data = json.loads(raw or "{}")
    check(data.get("type") == "function", f"window.EyeDropper defined: {data.get('type')}")
    check(data.get("leaked") == "undefined", "QWebChannel is not left as a page global")
    check(data.get("first") == "#12ab34", f"the colour reaches the page: {data.get('first')}")
    check(data.get("second") == "AbortError", f"cancelling rejects with AbortError: {data.get('second')}")
    # Session: restored tabs do not load until shown and are saved on exit.
    before = win.tabs.count()
    win.restore_tabs([{"url": "https://www.canva.com/design/DAFrM7qUnpo/z/edit", "title": "Restored"}])
    view = win.views()[-1]
    check(win.tabs.count() == before + 1 and view.url().isEmpty(), "restored tab not loaded yet")
    check(view.page().tab_title == "Restored" and view.page().tab_label.title.text() == "Restored", "restored tab keeps its title")
    widths = {win.tabs.bar.tabRect(i).width() for i in range(1, win.tabs.count())}
    check(len(widths) == 1, f"every tab has the same width: {widths}")
    win._on_title_changed(view, "https://www.canva.com/design/DAFrM7qUnpo/z/edit")
    win._on_title_changed(view, "Redirecting... | Canva")
    check(view.page().tab_title == "Restored", "provisional titles do not replace the real one")
    saved = [tab["url"] for tab in win.session_state()["tabs"]]
    check("https://www.canva.com/design/DAFrM7qUnpo/z/edit" in saved, "the pending tab is saved in the session")
    win.tabs.setCurrentWidget(view)
    check(view.page().pending_url is None and not view.url().isEmpty(), "it loads when shown")
    app.quit()


win.home_view.loadFinished.connect(open_windows)


def home_fallback() -> None:
    global give_up
    give_up = True
    open_windows(False)


QTimer.singleShot(25000, home_fallback)
QTimer.singleShot(60000, lambda: (failures.append("timed out"), app.quit()))
app.exec()
win._close_approved = True
win.close()
win.dispose_pages()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
profile.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print("RESULT:", f"{len(failures)} failures: " + "; ".join(failures) if failures else "all good", flush=True)
sys.exit(1 if failures else 0)
