"""Prueba de humo sin pantalla: abre la ventana real con un perfil temporal.

Uso: QT_QPA_PLATFORM=offscreen QTWEBENGINE_CHROMIUM_FLAGS=--disable-gpu python3 tests/smoke_window.py
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import QCoreApplication, QEvent, QTimer
from PySide6.QtWidgets import QApplication

from caspartu import window as window_module
import os

from caspartu.app import build_profile, handle_instance_message
from caspartu.instance import InstanceServer, send_to_running
from caspartu.eyedropper import CANCELLED, ColorPicker


class FakePicker(ColorPicker):
    """Responde sin abrir el selector real: primero un color, luego una cancelación."""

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


def check(condition: bool, text: str) -> None:
    print(("ok   " if condition else "FALLA ") + text, flush=True)
    if not condition:
        failures.append(text)


def open_windows(ok: bool) -> None:
    global started
    if started:
        return
    started = True
    check(ok, "la página de inicio cargó")
    win.home_view.page().runJavaScript(
        "window.open('https://example.com/');"
        "window.open('https://www.canva.com/templates');"
        "window.open('https://accounts.google.com/', 'login', 'width=500,height=600');"
    )
    # Traspaso: un enlace canva:// lanzado por la página, sin clic, en una pestaña aparte.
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
    check(external == ["https://example.com/"], f"enlace externo enviado al navegador: {external}")
    check(roles == ["home", "editor", "editor"], f"pestañas: {roles} {urls}")
    check("continue_in_browser=true" in handoff_view.url().query(), f"traspaso omitido: {handoff_view.url().toString()}")
    check(external == ["https://example.com/"], "ningún protocolo desconocido salió al sistema")
    win.close_tab(win.tabs.indexOf(handoff_view), force=True)
    win.closed_urls.clear()
    check(len(win.popups) == 1, f"ventanas emergentes: {len(win.popups)}")
    check(win.tabs.tabBar().tabButton(0, win.tabs.tabBar().ButtonPosition.RightSide) is None, "inicio sin botón de cerrar")
    win.close_tab(0)
    check(win.tabs.count() == 2, "la pestaña de inicio no se puede cerrar")
    win.close_tab(1, force=True)
    check(win.tabs.count() == 1 and len(win.closed_urls) == 1, "cerrar pestaña la guarda para reabrir")
    win.reopen_closed_tab()
    check(win.tabs.count() == 2, "reabrir pestaña cerrada")
    first = win.open_url("https://www.canva.com/design/DAFrM7qUnpo/x/edit")
    first.page().design_id = "DAFrM7qUnpo"  # sin sesión Canva redirige al login; se fija a mano
    count = win.tabs.count()
    second = win.open_url("https://www.canva.com/design/DAFrM7qUnpo/y/view")
    check(second is first and win.tabs.count() == count, "un diseño ya abierto no se duplica")
    # Instancia única: un enlace canva:// entregado por el socket abre su pestaña.
    name = f"caspartu-test-{os.getpid()}"
    check(not send_to_running({"url": ""}, name), "sin instancia previa no se entrega nada")
    global server
    server = InstanceServer(name)
    server.message.connect(lambda data: handle_instance_message(win, data))
    before = win.tabs.count()
    check(send_to_running({"url": "canva://url/design/DAHXPnY4EzU/abc/edit", "token": ""}, name), "la segunda ejecución entrega su enlace")
    send_to_running({"url": "canva://url/../etc", "token": ""}, name)
    QTimer.singleShot(1500, lambda: verify_instance(before))


def verify_instance(before: int) -> None:
    check(win.tabs.count() == before + 1, f"el enlace canva:// abrió una pestaña ({before} -> {win.tabs.count()})")
    server.close()
    win.home_view.page().runJavaScript("JSON.stringify(window.__dropper)", 0, verify_dropper)


def verify_dropper(raw) -> None:
    import json

    data = json.loads(raw or "{}")
    check(data.get("type") == "function", f"window.EyeDropper definido: {data.get('type')}")
    check(data.get("leaked") == "undefined", "QWebChannel no queda como global de la página")
    check(data.get("first") == "#12ab34", f"el color llega a la página: {data.get('first')}")
    check(data.get("second") == "AbortError", f"cancelar rechaza con AbortError: {data.get('second')}")
    # Sesión: las pestañas restauradas no cargan hasta mostrarlas y se guardan al salir.
    before = win.tabs.count()
    win.restore_tabs([{"url": "https://www.canva.com/design/DAFrM7qUnpo/z/edit", "title": "Restaurada"}])
    view = win.views()[-1]
    check(win.tabs.count() == before + 1 and view.url().isEmpty(), "pestaña restaurada sin cargar")
    check(view.page().tab_title == "Restaurada" and view.page().tab_label.title.text() == "Restaurada", "pestaña restaurada conserva su título")
    widths = {win.tabs.bar.tabRect(i).width() for i in range(1, win.tabs.count())}
    check(len(widths) == 1, f"todas las pestañas tienen el mismo ancho: {widths}")
    win._on_title_changed(view, "https://www.canva.com/design/DAFrM7qUnpo/z/edit")
    win._on_title_changed(view, "Redirecting... | Canva")
    check(view.page().tab_title == "Restaurada", "los títulos provisionales no reemplazan al real")
    saved = [tab["url"] for tab in win.session_state()["tabs"]]
    check("https://www.canva.com/design/DAFrM7qUnpo/z/edit" in saved, "la pestaña pendiente se guarda en la sesión")
    win.tabs.setCurrentWidget(view)
    check(view.page().pending_url is None and not view.url().isEmpty(), "se carga al mostrarla")
    app.quit()


win.home_view.loadFinished.connect(open_windows)
QTimer.singleShot(60000, lambda: (failures.append("tiempo agotado"), app.quit()))
app.exec()
win._close_approved = True
win.close()
win.dispose_pages()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
profile.deleteLater()
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
print("RESULTADO:", "fallas: " + "; ".join(failures) if failures else "todo bien", flush=True)
sys.exit(1 if failures else 0)
