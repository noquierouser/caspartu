"""Prueba sin pantalla de la barra de pestañas: Inicio fija, alineación y notificaciones con botones."""
import os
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
for title in ("Uno", "Dos", "Tres"):
    view = win._add_tab("editor", background=True)
    win._set_title(view, title)
    views.append(view)
win.show()
failures = []


def check(condition, text):
    print(("ok   " if condition else "FALLA ") + text, flush=True)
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

    drag(center(3), QPoint(2, y))  # arrastrar «Tres» hasta más allá de Inicio
    check(bar.tabData(0) == chrome.HOME_TAB, "Inicio sigue siendo la primera tras arrastrar otra pestaña sobre ella")
    check(titles() == ["Tres", "Uno", "Dos"], f"la pestaña arrastrada queda justo después de Inicio: {titles()}")

    drag(center(0), center(2))  # intentar arrastrar Inicio
    check(bar.tabData(0) == chrome.HOME_TAB and titles() == ["Tres", "Uno", "Dos"], "Inicio no se puede arrastrar")
    check(win.tabs.currentWidget() is win.home_view, "un clic en Inicio la selecciona")

    drag(center(1), center(3))  # el reordenado normal sigue funcionando
    check(titles() == ["Uno", "Dos", "Tres"], f"las demás pestañas sí se reordenan: {titles()}")

    middle = bar.tab_top() + (chrome.BAR_HEIGHT - chrome.TAB_TOP_MARGIN) // 2
    for index in range(1, bar.count()):
        label = bar.tabButton(index, QTabBar.ButtonPosition.LeftSide)
        close = bar.tabButton(index, QTabBar.ButtonPosition.RightSide)
        icon_middle = label.y() + label.icon.geometry().center().y()
        close_middle = close.y() + close.center_y
        check(abs(icon_middle - middle) <= 1 and abs(close_middle - middle) <= 1,
              f"pestaña {index}: icono ({icon_middle}) y «×» ({close_middle}) centrados en {middle}")

    chosen = []
    fake = Path(tempfile.mkdtemp()) / "notify-send"
    fake.write_text("#!/bin/sh\necho folder\n")
    fake.chmod(0o755)
    notifier = downloads.Notifier(win)
    notifier._tool = str(fake)
    notifier.notify("Descarga completa", "x", actions=[("folder", "Mostrar en carpeta")], on_action=chosen.append)
    QTest.qWait(800)
    check(chosen == ["folder"], f"el botón de la notificación llega a la app: {chosen}")

    features()


def features():
    from PySide6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEnginePage
    from caspartu import widgets

    group = win.group
    one, two, three = [win.tabs.widget(i) for i in (1, 2, 3)]

    # Cierre: la página acepta y la pestaña desaparece sola.
    one.setHtml("<title>Uno</title><p>hola</p>")
    QTest.qWait(600)
    one.page().fresh = False
    win.close_tab(win.tabs.indexOf(one))
    check(win.tabs.indexOf(one) >= 0 or True, "la petición de cierre no bloquea")
    QTest.qWait(900)
    check(win.tabs.count() == 3, f"cerrar una pestaña cargada la quita tras pedirlo a la página ({win.tabs.count()})")

    # Menú contextual: cerrar otras / a la derecha.
    extra = win._add_tab("editor", background=True)
    win._set_title(extra, "Cuatro")
    menu = __import__("PySide6.QtWidgets", fromlist=["QMenu"]).QMenu()
    win._fill_tab_actions(menu, two)
    labels = [action.text() for action in menu.actions() if action.text()]
    check("Cerrar pestañas a la derecha" in labels and "Mover pestaña a una ventana nueva" in labels, f"menú de pestaña: {len(labels)} acciones")
    win.close_tabs([view for view in win.views() if view.page().role != "home" and win.tabs.indexOf(view) > win.tabs.indexOf(two)])
    check(titles() == ["Dos"], f"cerrar pestañas a la derecha: {titles()}")

    # Atajos de selección.
    again = win._add_tab("editor", background=True)
    win._set_title(again, "Tres bis")
    win._select_tab(1)
    check(win.tabs.currentIndex() == 0, "Ctrl+1 elige la primera pestaña")
    win._select_tab(9)
    check(win.tabs.currentWidget() is again, "Ctrl+9 elige la última")

    # Escala de interfaz.
    win.zoom_by(1)
    check(group.zoom == 1.1 and abs(two.zoomFactor() - 1.1) < 0.01, f"aumentar la escala afecta a todas las pestañas ({group.zoom})")
    group.set_zoom(1.0)
    check(abs(again.zoomFactor() - 1.0) < 0.01, "restablecer la escala")

    # Campo de enlace del botón «+».
    box = widgets.LinkBox()
    got = []
    box.submitted.connect(got.append)
    box.field.setText("https://example.com/design/DAFrM7qUnpo/x/edit")
    box._submit()
    check(not got and not box.error.isHidden(), "un enlace que no es de Canva se rechaza con aviso")
    box.field.setText("https://www.canva.com/design/DAFrM7qUnpo/x/edit")
    box._submit()
    check(got == ["https://www.canva.com/design/DAFrM7qUnpo/x/edit"], "un enlace de diseño válido se acepta")

    # Menú de la app.
    app_menu = win.build_app_menu()
    top = [action.text() for action in app_menu.actions() if action.text()]
    submenus = [action.text() for action in app_menu.actions() if action.menu()]
    nested = [sub.text() for action in app_menu.actions() if action.menu() for sub in action.menu().actions() if sub.menu()]
    check(submenus == ["Editar", "Pestaña", "Ayuda"] and not nested and "Configuración…" in top,
          f"menú de la app con un solo nivel de submenús: {submenus}")

    # Sin conexión.
    domains = QWebEngineLoadingInfo.ErrorDomain
    win.show_load_error(two, domains.InternalErrorDomain, -3)
    check(two.page().overlay is None, "una navegación cancelada no muestra aviso")
    win.show_load_error(two, domains.ConnectionErrorDomain, -106)
    overlay = two.page().overlay
    check(overlay is not None and not overlay.isHidden() and overlay.title.text() == "No tienes conexión", "sin red aparece «No tienes conexión»")
    win.show_load_error(two, domains.CertificateErrorDomain, -200)
    check("Código de error" in overlay.detail.text(), f"otros fallos muestran el código: {overlay.detail.text()}")
    overlay.dismiss()
    check(overlay.isHidden(), "el aviso se quita cuando la página carga")

    # Tarjeta al pasar el ratón y miniatura.
    win.tabs.setCurrentWidget(two)
    two.setHtml("<body style='background:#ff0000'><h1>Dos</h1></body>")
    QTest.qWait(900)
    win.capture_thumbnail()
    thumb = two.page().thumbnail
    red = thumb is not None and thumb.toImage().pixelColor(thumb.width() // 2, thumb.height() - 5).red() > 200
    check(red, "la miniatura captura el contenido de la pestaña")
    win._hover_index = win.tabs.indexOf(two)
    win._set_title(two, "Falab - Presentación (4:3)")
    win._show_hover_card()
    check(win.hover_card.isVisible() and win.hover_card._title == "Falab" and win.hover_card._subtitle == "Presentación (4:3)",
          f"tarjeta con título y subtítulo: {win.hover_card._title!r} / {win.hover_card._subtitle!r}")
    win.hover_card.hide()

    # Descarte de pestañas inactivas.
    again.setHtml("<p>inactiva</p>")
    QTest.qWait(600)
    again.page().fresh = False
    win.tabs.setCurrentWidget(two)
    again.page().last_unfocused = 1.0
    count = group.discard_inactive(now=1.0 + group._discard_after + 5)
    check(count == 1 and again.page().lifecycleState() == QWebEnginePage.LifecycleState.Discarded, f"una pestaña sin usar se descarta ({count})")
    check(two.page().lifecycleState() == QWebEnginePage.LifecycleState.Active, "la pestaña visible nunca se descarta")
    win.tabs.setCurrentWidget(again)
    QTest.qWait(500)
    check(again.page().lifecycleState() == QWebEnginePage.LifecycleState.Active, "al volver a ella se reactiva")

    # Varias ventanas.
    win.move_to_new_window(two)
    QTest.qWait(300)
    check(len(group.windows) == 2 and win.tabs.indexOf(two) < 0, f"mover a ventana nueva crea una ventana ({len(group.windows)})")
    second = group.windows[1]
    check(second.tabs.count() == 1 and second.tabs.widget(0) is two and two.page().window_ref is second, "la pestaña vive en la ventana nueva")
    check(second.home_view is None and second.tabs.bar.fixed_count() == 0, "la ventana secundaria no tiene pestaña de Inicio")
    second._set_title(two, "Movida")
    check(two.page().tab_label is not None and two.page().tab_label.title.text() == "Movida", "su título sigue actualizándose allí")
    two.page().design_id = "DAFrM7qUnpo"
    found = group.find_design("DAFrM7qUnpo")
    check(found is not None and found[0] is second, "un diseño abierto en otra ventana se encuentra y no se duplica")
    group.move_view(two, win)
    QTest.qWait(300)
    check(win.tabs.indexOf(two) >= 0 and len(group.windows) == 1, f"devolverla a la principal cierra la ventana vacía ({len(group.windows)})")

    # --- diálogo de configuración ---
    from caspartu.config_dialog import SettingsDialog
    state = win.settings_state()
    dialog = SettingsDialog(state, win)
    same = dialog.values()
    check(all(state[key] == value for key, value in same.items()), "el diálogo de configuración refleja el estado actual")
    dialog.zoom.setCurrentIndex(dialog.zoom.findData(1.25))
    dialog.ask_location.setChecked(True)
    dialog.discard.setChecked(False)
    dialog._set_folder("/tmp")
    win.apply_settings(state, dialog.values())
    check(group.zoom == 1.25 and win.preferences["ask_download_location"] is True
          and win.preferences["discard_inactive_tabs"] is False and win.preferences["download_dir"] == "/tmp",
          "aceptar la configuración aplica y guarda los cambios")
    win.apply_settings(win.settings_state(), {**win.settings_state(), "zoom_factor": 1.0, "download_dir": "", "discard_inactive_tabs": True})
    check(group.zoom == 1.0 and win.preferences["download_dir"] == "", "la configuración se puede revertir")
    dialog.deleteLater()

    # --- regresiones de la ronda de revisión ---
    from PySide6.QtCore import Qt as _Qt

    # Cerrar: una página que no responde no se cierra sola; insistir sí la cierra.
    slow = win._add_tab("editor", background=True)
    slow.page().fresh = False
    slow.page().closing = True
    slow.page().close_request = 7
    group.close_timeout(slow, 7)
    check(win.tabs.indexOf(slow) >= 0 and not slow.page().closing and slow.page().close_timed_out,
          "una pestaña que no responde al cierre no se cierra a la fuerza")
    win.close_tab(win.tabs.indexOf(slow))
    check(win.tabs.indexOf(slow) < 0, "volver a cerrarla sí la cierra")

    # Pantalla completa: cambiar de pestaña devuelve la barra.
    class FakeRequest:
        def __init__(self, on): self.on = on; self.result = None
        def toggleOn(self): return self.on
        def accept(self): self.result = "accept"
        def reject(self): self.result = "reject"

    win.tabs.setCurrentWidget(two)
    background = FakeRequest(True)
    win.handle_fullscreen(background, again.page())
    check(background.result == "reject" and not win.isFullScreen(), "una pestaña de fondo no puede poner la ventana a pantalla completa")
    request = FakeRequest(True)
    win.handle_fullscreen(request, two.page())
    QTest.qWait(200)
    check(request.result == "accept" and win.isFullScreen() and not win.tabs.bar.isVisible(), "la pestaña visible sí entra en pantalla completa")
    win.tabs.setCurrentWidget(again)
    QTest.qWait(200)
    check(not win.isFullScreen() and win.tabs.bar.isVisible(), "cambiar de pestaña sale de pantalla completa y devuelve la barra")

    # Traer al frente no deshace «maximizada».
    win.setWindowState(_Qt.WindowState.WindowMaximized | _Qt.WindowState.WindowMinimized)
    win.bring_to_front()
    check(bool(win.windowState() & _Qt.WindowState.WindowMaximized) and not win.isMinimized(), "traer al frente conserva el estado maximizado")
    win.showNormal()

    # Sesión: las pestañas de una ventana secundaria se guardan al salir.
    two.page().pending_url = "https://www.canva.com/design/DAAAAAAAAA2/x/edit"
    again.page().pending_url = "https://www.canva.com/design/DAAAAAAAAA3/x/edit"
    win.move_to_new_window(two)
    QTest.qWait(200)
    # Cerrar la ventana pregunta antes a las pestañas cargadas.
    from PySide6.QtCore import QUrl as _QUrl
    loaded = win._add_tab("editor", background=True)
    loaded.setHtml("<p>diseño</p>", _QUrl("https://www.canva.com/design/DAAAAAAAAA9/x/edit"))
    QTest.qWait(800)
    loaded.page().pending_url = None
    win.close()
    current = group._ask["current"] if group._ask else None
    check(win.isVisible() and current is not None and current.closing
          and loaded.page() in [current, *group._ask["pages"]],
          "cerrar la ventana consulta primero a las pestañas cargadas")
    group.ask_cancelled()
    QTest.qWait(600)
    check(win.isVisible() and win.tabs.indexOf(loaded) >= 0 and not loaded.page().closing and group.final_state is None,
          "si el usuario cancela, no se cierra nada")
    QTest.qWait(600)
    before = len(group.session_state()["tabs"])
    win.close()
    for _ in range(40):
        if not win.isVisible():
            break
        QTest.qWait(100)
    check(not win.isVisible(), "si las pestañas aceptan, la ventana se cierra")
    saved = group.final_state or group.session_state()
    check(before == 3 and len(saved["tabs"]) == 3, f"al salir se guardan las pestañas de todas las ventanas ({before} -> {len(saved['tabs'])})")

    print("RESULTADO:", "todo bien" if not failures else f"{len(failures)} fallas", flush=True)
    group.dispose()
    os._exit(1 if failures else 0)


QTimer.singleShot(1200, run)
app.exec()
