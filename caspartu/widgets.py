"""Piezas visuales auxiliares: aviso sin conexión, tarjeta de pestaña, campo de enlace y menú contextual."""

from __future__ import annotations

import logging

from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPixmap
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWebEngineCore import QWebEngineLoadingInfo, QWebEnginePage
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QToolButton, QVBoxLayout, QWidget

from . import rules

log = logging.getLogger("caspartu.widgets")

ONLINE_CHECK_URL = "https://www.canva.com/_online"
_OFFLINE_DOMAINS = (
    QWebEngineLoadingInfo.ErrorDomain.ConnectionErrorDomain,
    QWebEngineLoadingInfo.ErrorDomain.DnsErrorDomain,
)
_OFFLINE_CODES = (7, 21, 331, 352)  # tiempo agotado, cambio de red y similares
ABORTED = 3


def is_offline_error(domain, code: int) -> bool:
    return domain in _OFFLINE_DOMAINS or abs(code) in _OFFLINE_CODES or 100 <= abs(code) <= 199


class OfflineOverlay(QWidget):
    """Cubre una pestaña que no pudo cargar, con botón de recarga y reintento automático."""

    retry = Signal()

    def __init__(self, view: QWidget):
        super().__init__(view)
        self._view = view
        self.setAutoFillBackground(True)
        palette = self.palette()
        palette.setColor(self.backgroundRole(), QColor("#ffffff"))
        self.setPalette(palette)
        self.setStyleSheet(
            "QLabel { color: #0f1015; } QLabel#detail { color: #5b6170; }"
            "QPushButton { background: #8b3dff; color: white; border: 0; border-radius: 8px; padding: 10px 18px;"
            " font-weight: 600; } QPushButton:hover { background: #7731d8; }"
        )
        self.title = QLabel()
        font = QFont(self.font())
        font.setPixelSize(22)
        font.setWeight(QFont.Weight.DemiBold)
        self.title.setFont(font)
        self.detail = QLabel()
        self.detail.setObjectName("detail")
        self.detail.setWordWrap(True)
        self.button = QPushButton("Volver a cargar página")
        self.button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.button.clicked.connect(self.retry)
        column = QVBoxLayout(self)
        column.addStretch(1)
        for widget in (self.title, self.detail, self.button):
            widget_row = QHBoxLayout()
            widget_row.addStretch(1)
            widget_row.addWidget(widget)
            widget_row.addStretch(1)
            column.addLayout(widget_row)
            column.addSpacing(10)
        column.addStretch(1)

        self._offline = False
        self._network = QNetworkAccessManager(self)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._check_online)
        self._delay = 1000
        view.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched, event):
        if watched is self._view and event.type() == QEvent.Type.Resize:
            self.setGeometry(self._view.rect())
        return False

    def show_error(self, offline: bool, code: int) -> None:
        self._offline = offline
        if offline:
            self.title.setText("No tienes conexión")
            self.detail.setText("La página se cargará sola cuando vuelva la conexión.")
        else:
            self.title.setText("No se pudo cargar esta página")
            self.detail.setText(f"Código de error: {code}")
        self.setGeometry(self._view.rect())
        self.show()
        self.raise_()
        if offline:
            self._delay = 1000
            self._timer.start(self._delay)

    def dismiss(self) -> None:
        self._timer.stop()
        self.hide()

    def _check_online(self) -> None:
        if not self.isVisible() and not self._view.isVisible():
            # Pestaña en segundo plano: se sigue comprobando, pero sin prisa.
            self._delay = 5000
        request = QNetworkRequest(QUrl(ONLINE_CHECK_URL))
        request.setTransferTimeout(4000)
        reply = self._network.head(request)
        reply.finished.connect(lambda: self._on_checked(reply))

    def _on_checked(self, reply: QNetworkReply) -> None:
        # Cualquier respuesta HTTP, aunque sea un error, prueba que hay red.
        status = reply.attribute(QNetworkRequest.Attribute.HttpStatusCodeAttribute)
        online = reply.error() == QNetworkReply.NetworkError.NoError or status is not None
        reply.deleteLater()
        if not self._offline or self.isHidden():
            return
        if online:
            log.info("volvió la conexión; se recarga la pestaña")
            self.retry.emit()
        else:
            self._delay = min(5000, self._delay + 1000)  # 1 s que crece hasta 5 s
            self._timer.start(self._delay)


def split_title(title: str) -> tuple[str, str]:
    """«Nombre - Tipo» → («Nombre», «Tipo»), cortando por el último guion."""
    head, separator, tail = title.rpartition("-")
    if separator and head.strip() and tail.strip():
        return head.strip(), tail.strip()
    return title.strip(), ""


class HoverCard(QWidget):
    """Tarjeta con miniatura y título que aparece al dejar el ratón sobre una pestaña."""

    WIDTH = 240
    PADDING = 8
    RADIUS = 12

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._title = ""
        self._subtitle = ""
        self._thumbnail = QPixmap()
        self.hide()

    def show_for(self, title: str, thumbnail: QPixmap, anchor: QPoint) -> None:
        self._title, self._subtitle = split_title(title)
        inner = self.WIDTH - 2 * self.PADDING
        self._thumbnail = QPixmap()
        if thumbnail is not None and not thumbnail.isNull():
            ratio = self.devicePixelRatioF()
            scaled = thumbnail.scaledToWidth(int(inner * ratio), Qt.TransformationMode.SmoothTransformation)
            scaled.setDevicePixelRatio(ratio)
            self._thumbnail = scaled
        image_height = min(150, int(self._thumbnail.height() / self._thumbnail.devicePixelRatio())) if not self._thumbnail.isNull() else 0
        text_height = 22 + (18 if self._subtitle else 0)
        height = self.PADDING * 2 + image_height + (8 if image_height else 0) + text_height
        self._image_height = image_height
        # Margen de 6 px alrededor para la sombra.
        self.resize(self.WIDTH + 12, height + 12)
        parent = self.parentWidget()
        x = max(0, min(anchor.x(), parent.width() - self.width()))
        self.move(x, anchor.y())
        self.show()
        self.raise_()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        card = QRectF(6, 4, self.width() - 12, self.height() - 12)
        for spread, alpha in ((5, 10), (3, 16), (1, 24)):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(21, 30, 130, alpha))
            painter.drawRoundedRect(card.adjusted(-spread, -spread + 2, spread, spread + 2), self.RADIUS + spread, self.RADIUS + spread)
        painter.setBrush(QColor("#ffffff"))
        painter.drawRoundedRect(card, self.RADIUS, self.RADIUS)
        x, y = card.left() + self.PADDING, card.top() + self.PADDING
        inner = card.width() - 2 * self.PADDING
        if self._image_height:
            clip = QPainterPath()
            clip.addRoundedRect(QRectF(x, y, inner, self._image_height), 6, 6)
            painter.save()
            painter.setClipPath(clip)
            painter.drawPixmap(QPoint(int(x), int(y)), self._thumbnail)
            painter.restore()
            y += self._image_height + 8
        font = QFont(self.font())
        font.setPixelSize(13)
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor("#0f1015"))
        metrics = painter.fontMetrics()
        painter.drawText(QRectF(x, y, inner, 20), Qt.AlignmentFlag.AlignVCenter, metrics.elidedText(self._title, Qt.TextElideMode.ElideRight, int(inner)))
        if self._subtitle:
            font.setWeight(QFont.Weight.Normal)
            font.setPixelSize(12)
            painter.setFont(font)
            painter.setPen(QColor("#5b6170"))
            painter.drawText(QRectF(x, y + 20, inner, 18), Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(self._subtitle, Qt.TextElideMode.ElideRight, int(inner)))
        painter.end()


def design_link(text: str) -> str | None:
    """Devuelve la URL si `text` es un enlace a un diseño de Canva; si no, None."""
    target = rules.resolve_link(text.strip())
    if target and (rules.design_id(target) or "/design/" in target):
        return target
    return None


class ZoomRow(QWidget):
    """Fila de menú «Escala  −  100 %  +»; pulsar el porcentaje lo devuelve a 100 %."""

    stepped = Signal(int)
    reset = Signal()

    def __init__(self, label: str, percent: int, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(28, 2, 8, 2)
        layout.setSpacing(4)
        layout.addWidget(QLabel(label, self))
        layout.addStretch(1)
        self.minus = self._button("−", "Reducir (Ctrl+Shift+-)")
        self.value = self._button("", "Restablecer a 100 %")
        self.value.setMinimumWidth(56)
        self.plus = self._button("+", "Aumentar (Ctrl+Shift++)")
        self.minus.clicked.connect(lambda: self.stepped.emit(-1))
        self.plus.clicked.connect(lambda: self.stepped.emit(1))
        self.value.clicked.connect(self.reset.emit)
        for button in (self.minus, self.value, self.plus):
            layout.addWidget(button)
        self.set_percent(percent)

    def _button(self, text: str, tooltip: str) -> QToolButton:
        button = QToolButton(self)
        button.setText(text)
        button.setToolTip(tooltip)
        button.setAutoRaise(True)
        button.setMinimumSize(28, 26)
        return button

    def set_percent(self, percent: int) -> None:
        self.value.setText(f"{percent} %")


class LinkBox(QWidget):
    """Campo «Abre el enlace de un diseño» del botón «+»."""

    submitted = Signal(str)  # URL validada
    empty_submitted = Signal()  # Intro sin texto: pestaña nueva en Inicio

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet(
            "QLabel#error { color: #c8102e; } QLineEdit { padding: 7px 9px; border: 1px solid #c3c6d1; border-radius: 6px; }"
            "QLineEdit:focus { border-color: #8b3dff; }"
            "QPushButton { background: #8b3dff; color: white; border: 0; border-radius: 6px; padding: 8px 14px; font-weight: 600; }"
            "QPushButton:hover { background: #7731d8; }"
        )
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 10, 12, 10)
        column.addWidget(QLabel("Abre el enlace de un diseño:"))
        row = QHBoxLayout()
        self.field = QLineEdit()
        self.field.setPlaceholderText("Escribe o pega la URL")
        self.field.setMinimumWidth(300)
        self.field.setClearButtonEnabled(True)
        self.button = QPushButton("Abrir diseño")
        row.addWidget(self.field, 1)
        row.addWidget(self.button)
        column.addLayout(row)
        self.error = QLabel("")
        self.error.setObjectName("error")
        self.error.hide()
        column.addWidget(self.error)
        self.field.returnPressed.connect(self._submit)
        self.button.clicked.connect(self._submit)
        self.field.textEdited.connect(lambda _text: self.error.hide())

    def reset(self) -> None:
        self.field.clear()
        self.error.hide()
        self.field.setFocus()

    def _submit(self) -> None:
        text = self.field.text().strip()
        if not text:
            self.empty_submitted.emit()
            return
        target = design_link(text)
        if target:
            self.submitted.emit(target)
        else:
            self.error.setText("Ingresa un enlace de diseño válido")
            self.error.show()


class WebView(QWebEngineView):
    """Vista web con el menú contextual de la app oficial: solo en campos editables."""

    def contextMenuEvent(self, event):
        request = self.lastContextMenuRequest()
        if request is None or not request.isContentEditable():
            return  # fuera de un campo de texto, Canva dibuja sus propios menús
        page = self.page()
        menu = QMenu(self)
        suggestions = list(request.spellCheckerSuggestions())[:4]
        for word in suggestions:
            action = menu.addAction(word)
            font = action.font()
            font.setBold(True)
            action.setFont(font)
            action.triggered.connect(lambda _checked=False, w=word: page.replaceMisspelledWord(w))
        if suggestions:
            menu.addSeparator()
        actions = (
            ("Deshacer", QWebEnginePage.WebAction.Undo),
            ("Rehacer", QWebEnginePage.WebAction.Redo),
            None,
            ("Cortar", QWebEnginePage.WebAction.Cut),
            ("Copiar", QWebEnginePage.WebAction.Copy),
            ("Pegar", QWebEnginePage.WebAction.Paste),
            ("Pegar con el mismo estilo", QWebEnginePage.WebAction.PasteAndMatchStyle),
            None,
            ("Seleccionar todo", QWebEnginePage.WebAction.SelectAll),
        )
        for entry in actions:
            if entry is None:
                menu.addSeparator()
                continue
            label, web_action = entry
            action = menu.addAction(label)
            action.setEnabled(page.action(web_action).isEnabled())
            action.triggered.connect(lambda _checked=False, a=web_action: page.triggerAction(a))
        menu.exec(event.globalPos())
        menu.deleteLater()
