"""Icono de la aplicación.

El paquete lleva un icono propio. El oficial de Canva no se puede redistribuir, así que
cada usuario que lo quiera lo descarga de canva.com a su carpeta personal de iconos, que
tiene prioridad sobre la del sistema.
"""

from __future__ import annotations

import base64
import logging
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QIcon, QImage
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest

log = logging.getLogger("caspartu.icon")

ICON_NAME = "caspartu"
BUNDLED = Path(__file__).resolve().parent / "assets" / "caspartu.svg"
# Direcciones públicas del icono de la app web de Canva, de mayor a menor tamaño.
OFFICIAL_URLS = (
    "https://static.canva.com/static/images/android-192x192-2.png",
    "https://static.canva.com/static/images/apple-touch-180x180-1.png",
)
SIZES = (16, 22, 24, 32, 48, 64, 128, 256)
MAX_BYTES = 2 * 1024 * 1024
MIN_SIDE = 120


def user_icon_root() -> Path:
    data = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.GenericDataLocation)
    return Path(data) / "icons" / "hicolor"


def _png_path(root: Path, size: int) -> Path:
    return root / f"{size}x{size}" / "apps" / f"{ICON_NAME}.png"


def _svg_path(root: Path) -> Path:
    return root / "scalable" / "apps" / f"{ICON_NAME}.svg"


def official_installed(root: Path | None = None) -> bool:
    return _png_path(root or user_icon_root(), 256).is_file()


def app_icon() -> QIcon:
    """El icono del tema (el del usuario gana al del sistema) o, si no hay, el del paquete."""
    return QIcon.fromTheme(ICON_NAME, QIcon(str(BUNDLED)))


def _png_bytes(image: QImage) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    image.save(buffer, "PNG")
    return bytes(data)


def install_official(data: bytes, root: Path | None = None) -> bool:
    """Guarda la imagen descargada como icono del usuario, en todos los tamaños habituales."""
    root = root or user_icon_root()
    image = QImage.fromData(data)
    side = min(image.width(), image.height())
    # Casi cuadrada basta: el icono de 192 px de Canva mide en realidad 193×192.
    if image.isNull() or side < MIN_SIDE or abs(image.width() - image.height()) > side * 0.02:
        log.warning("la imagen descargada no sirve como icono")
        return False
    try:
        largest = b""
        for size in SIZES:
            scaled = image.scaled(
                size, size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation
            )
            target = _png_path(root, size)
            target.parent.mkdir(parents=True, exist_ok=True)
            largest = _png_bytes(scaled)
            target.write_bytes(largest)
        # Una versión «escalable» que envuelve el PNG: así ningún tamaño cae en el icono del sistema.
        encoded = base64.b64encode(largest).decode("ascii")
        svg = _svg_path(root)
        svg.parent.mkdir(parents=True, exist_ok=True)
        svg.write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'width="256" height="256" viewBox="0 0 256 256">'
            f'<image width="256" height="256" xlink:href="data:image/png;base64,{encoded}"/></svg>\n'
        )
    except OSError as error:
        log.warning("no se pudo guardar el icono: %s", error)
        return False
    refresh_caches(root)
    return True


def remove_official(root: Path | None = None) -> None:
    root = root or user_icon_root()
    for path in [_svg_path(root), *(_png_path(root, size) for size in SIZES)]:
        try:
            path.unlink(missing_ok=True)
        except OSError as error:
            log.warning("no se pudo quitar %s: %s", path, error)
    refresh_caches(root)


def refresh_caches(root: Path) -> None:
    """Avisa al escritorio de que los iconos cambiaron."""
    try:
        if root.is_dir():
            root.touch()
        if (root / "icon-theme.cache").is_file() and shutil.which("gtk-update-icon-cache"):
            subprocess.run(["gtk-update-icon-cache", "-q", "-f", "-t", str(root)], capture_output=True, timeout=10)
        if shutil.which("kbuildsycoca6"):
            subprocess.Popen(["kbuildsycoca6"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError) as error:
        log.warning("no se pudo refrescar la caché de iconos: %s", error)


class OfficialIconFetcher(QObject):
    """Descarga el icono oficial desde canva.com y lo instala para el usuario."""

    finished = Signal(bool)

    def __init__(self, parent=None, urls=OFFICIAL_URLS, root: Path | None = None):
        super().__init__(parent)
        self._network = QNetworkAccessManager(self)
        self._urls = list(urls)
        self._root = root
        self._busy = False

    def start(self) -> None:
        if self._busy:
            return
        self._busy = True
        self._pending = list(self._urls)
        self._next()

    def _next(self) -> None:
        if not self._pending:
            self._busy = False
            self.finished.emit(False)
            return
        request = QNetworkRequest(QUrl(self._pending.pop(0)))
        request.setAttribute(
            QNetworkRequest.Attribute.RedirectPolicyAttribute, QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy
        )
        request.setTransferTimeout(15000)
        reply = self._network.get(request)
        reply.finished.connect(lambda: self._on_reply(reply))

    def _on_reply(self, reply: QNetworkReply) -> None:
        reply.deleteLater()
        ok = reply.error() == QNetworkReply.NetworkError.NoError
        host = reply.url().host()
        data = bytes(reply.readAll()) if ok else b""
        if (
            ok
            and (host == "canva.com" or host.endswith(".canva.com"))
            and 0 < len(data) <= MAX_BYTES
            and install_official(data, self._root)
        ):
            self._busy = False
            self.finished.emit(True)
            return
        self._next()
