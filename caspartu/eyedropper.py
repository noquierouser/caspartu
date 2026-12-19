"""Cuentagotas: reemplazo de window.EyeDropper respaldado por el portal PickColor.

Qt WebEngine desactiva la API EyeDropper de Chromium, así que se inyecta una
implementación propia en las páginas de Canva. Cuando la página la usa, el color
se pide al portal de escritorio (XDG), que permite elegirlo en toda la pantalla.
"""

from __future__ import annotations

import logging
import threading
import uuid

from PySide6.QtCore import QFile, QIODevice, QObject, Signal, Slot
from PySide6.QtWebEngineCore import QWebEngineProfile, QWebEngineScript

from . import rules

log = logging.getLogger("caspartu.eyedropper")

BRIDGE_NAME = "canvaLinux"
SCRIPT_NAME = "caspartu-eyedropper"
CANCELLED = "cancelled"
BUSY = "busy"
PORTAL_TIMEOUT_SECONDS = 120

_POLYFILL_JS = r"""
  if (window.top !== window) return;
  if (!/(^|\.)canva\.com$/.test(location.hostname)) return;

  const pending = new Map();
  let bridgePromise = null;

  const failure = (reason) => {
    if (reason === '%(cancelled)s') return new DOMException('The user canceled the selection.', 'AbortError');
    if (reason === '%(busy)s') return new DOMException('EyeDropper is already open.', 'InvalidStateError');
    return new DOMException(String(reason), 'OperationError');
  };

  const settle = (id, action) => {
    const entry = pending.get(id);
    if (!entry) return;
    pending.delete(id);
    action(entry);
  };

  const getBridge = () => {
    if (!bridgePromise) {
      bridgePromise = new Promise((resolve, reject) => {
        if (!window.qt || !window.qt.webChannelTransport) {
          bridgePromise = null;
          reject(failure('color picker bridge unavailable'));
          return;
        }
        new QWebChannel(window.qt.webChannelTransport, (channel) => {
          const bridge = channel.objects.%(bridge)s;
          bridge.colorPicked.connect((id, hex) => settle(id, (entry) => entry.resolve({ sRGBHex: hex })));
          bridge.colorFailed.connect((id, reason) => settle(id, (entry) => entry.reject(failure(reason))));
          resolve(bridge);
        });
      });
    }
    return bridgePromise;
  };

  class EyeDropper {
    open(options) {
      const signal = options && options.signal;
      if (signal && signal.aborted) {
        return Promise.reject(new DOMException('The operation was aborted.', 'AbortError'));
      }
      return getBridge().then((bridge) => new Promise((resolve, reject) => {
        const id = crypto.randomUUID();
        pending.set(id, { resolve, reject });
        if (signal) {
          signal.addEventListener('abort', () => {
            settle(id, (entry) => entry.reject(new DOMException('The operation was aborted.', 'AbortError')));
          }, { once: true });
        }
        bridge.pickColor(id);
      }));
    }
  }

  Object.defineProperty(window, 'EyeDropper', { value: EyeDropper, configurable: true, writable: true });
""" % {"cancelled": CANCELLED, "busy": BUSY, "bridge": BRIDGE_NAME}


def _read_qwebchannel_js() -> str:
    source = QFile(":/qtwebchannel/qwebchannel.js")
    if not source.open(QIODevice.OpenModeFlag.ReadOnly):
        raise RuntimeError("no se encontró qwebchannel.js en los recursos de Qt")
    try:
        return bytes(source.readAll()).decode("utf-8")
    finally:
        source.close()


def install_script(profile: QWebEngineProfile) -> None:
    """Inyecta el reemplazo de EyeDropper antes que los scripts de cada página."""
    scripts = profile.scripts()
    if scripts.find(SCRIPT_NAME):
        return
    script = QWebEngineScript()
    script.setName(SCRIPT_NAME)
    script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
    script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
    script.setRunsOnSubFrames(False)
    # Todo va dentro de una función para no dejar QWebChannel como global de la página.
    script.setSourceCode("(() => {\n" + _read_qwebchannel_js() + "\n" + _POLYFILL_JS + "\n})();")
    scripts.insert(script)


class ColorPicker(QObject):
    """Pide un color al portal de escritorio; emite `picked` o `failed`.

    El portal se llama con Gio en un hilo aparte porque QtDBus en PySide6 no
    permite leer la tupla (ddd) con la que el portal devuelve el color.
    """

    picked = Signal(str)  # "#rrggbb"
    failed = Signal(str)  # CANCELLED u otro motivo

    def __init__(self, parent=None):
        super().__init__(parent)
        self._busy = False
        self.picked.connect(self._release)
        self.failed.connect(self._release)

    def _release(self, _value: str) -> None:
        self._busy = False

    def is_busy(self) -> bool:
        return self._busy

    def pick(self) -> bool:
        """Inicia la selección. Devuelve False si ya hay una en curso."""
        if self._busy:
            return False
        self._busy = True
        threading.Thread(target=self._run, name="portal-pick-color", daemon=True).start()
        return True

    def _run(self) -> None:
        try:
            import gi

            gi.require_version("Gio", "2.0")
            from gi.repository import Gio, GLib

            context = GLib.MainContext.new()
            context.push_thread_default()
            try:
                loop = GLib.MainLoop.new(context, False)
                bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
                token = "canvalinux_" + uuid.uuid4().hex
                sender = bus.get_unique_name()[1:].replace(".", "_")
                request_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
                result: dict = {}

                def on_response(_conn, _sender, _path, _iface, _signal, params, *_rest):
                    result["code"], result["data"] = params.unpack()
                    loop.quit()

                def on_timeout():
                    result["timeout"] = True
                    loop.quit()
                    return False

                subscription = bus.signal_subscribe(
                    "org.freedesktop.portal.Desktop",
                    "org.freedesktop.portal.Request",
                    "Response",
                    request_path,
                    None,
                    Gio.DBusSignalFlags.NONE,
                    on_response,
                )
                try:
                    bus.call_sync(
                        "org.freedesktop.portal.Desktop",
                        "/org/freedesktop/portal/desktop",
                        "org.freedesktop.portal.Screenshot",
                        "PickColor",
                        GLib.Variant("(sa{sv})", ("", {"handle_token": GLib.Variant("s", token)})),
                        GLib.VariantType("(o)"),
                        Gio.DBusCallFlags.NONE,
                        -1,
                        None,
                    )
                    timeout = GLib.timeout_source_new_seconds(PORTAL_TIMEOUT_SECONDS)
                    timeout.set_callback(on_timeout)
                    timeout.attach(context)
                    loop.run()
                    timeout.destroy()
                finally:
                    bus.signal_unsubscribe(subscription)
            finally:
                context.pop_thread_default()

            if result.get("timeout"):
                self.failed.emit("the color picker did not answer in time")
            elif result.get("code") == 0 and "color" in result.get("data", {}):
                self.picked.emit(to_hex(result["data"]["color"]))
            elif result.get("code") == 1:
                self.failed.emit(CANCELLED)
            else:
                self.failed.emit("the color picker returned an unexpected answer")
        except Exception as error:
            log.error("falló el portal de color: %s: %s", type(error).__name__, error)
            self.failed.emit(f"color picker unavailable ({type(error).__name__})")


def to_hex(color) -> str:
    """Convierte (r, g, b) con valores entre 0 y 1 en "#rrggbb"."""
    red, green, blue = (round(max(0.0, min(1.0, float(channel))) * 255) for channel in color)
    return f"#{red:02x}{green:02x}{blue:02x}"


class EyeDropperBridge(QObject):
    """Objeto que la página ve por QWebChannel. Su único método es pickColor."""

    colorPicked = Signal(str, str)  # id de la solicitud, "#rrggbb"
    colorFailed = Signal(str, str)  # id de la solicitud, motivo

    def __init__(self, page, picker: ColorPicker):
        super().__init__(page)
        self._page = page
        self._picker = picker
        self._request_id: str | None = None
        picker.picked.connect(self._on_picked)
        picker.failed.connect(self._on_failed)

    @Slot(str)
    def pickColor(self, request_id: str) -> None:
        request_id = request_id[:64]
        if not rules.is_canva(self._page.url().toString()):
            log.warning("cuentagotas rechazado: la página no es de Canva")
            self.colorFailed.emit(request_id, "not allowed")
            return
        if not self._picker.pick():
            self.colorFailed.emit(request_id, BUSY)
            return
        log.info("cuentagotas solicitado")
        self._request_id = request_id

    def _on_picked(self, color: str) -> None:
        if self._request_id is not None:
            request_id, self._request_id = self._request_id, None
            log.info("cuentagotas: color %s", color)
            self.colorPicked.emit(request_id, color)

    def _on_failed(self, reason: str) -> None:
        if self._request_id is not None:
            request_id, self._request_id = self._request_id, None
            log.info("cuentagotas sin color: %s", reason)
            self.colorFailed.emit(request_id, reason)
