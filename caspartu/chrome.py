"""Barra superior propia: degradado, pestañas integradas y botones de ventana."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetricsF, QIcon, QMouseEvent, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QHBoxLayout, QTabBar, QTabWidget, QToolButton, QWidget

ASSETS = Path(__file__).resolve().parent / "assets"
UI = ASSETS / "ui"

GRADIENT_START = "#00c4cc"
GRADIENT_END = "#7d2ae8"
BAR_HEIGHT = 40
GRIP = 5

# Medidas y colores tomados como referencia de la hoja de estilos de la app oficial
# (modo «classic»): son datos de diseño, el código es propio.
BAR_SHADE_ACTIVE = (0x2B, 0x35, 0x4A, 0x4D)  # velo sobre el degradado, ventana activa
BAR_SHADE_INACTIVE = (0x24, 0x2C, 0x3D, 0x66)  # ventana sin foco
TEXT_ACTIVE = (255, 255, 255, 0xE5)  # título de la pestaña activa
TEXT_DIM = (255, 255, 255, 0x80)  # resto de pestañas, o ventana sin foco
HOVER_FILL = (255, 255, 255, 0x12)
SEPARATOR = (255, 255, 255, 0x26)

TAB_TOP_MARGIN = 6  # las pestañas miden 34 px dentro de una barra de 40
TAB_RADIUS = 8
TAB_MAX_WIDTH = 195
FIXED_TAB_WIDTH = 48  # Inicio y «+»; también el mínimo de la pestaña activa
TAB_FLOOR = 28  # por debajo de esto Qt muestra flechas de desplazamiento
COMPACT_BELOW = TAB_MAX_WIDTH // 3  # más estrecha que esto: solo icono, sin «×»
BAR_SIDE_PADDING = 8
HOME_TAB_WIDTH = FIXED_TAB_WIDTH + BAR_SIDE_PADDING  # incluye el margen izquierdo de la fila
PLUS_RESERVED = FIXED_TAB_WIDTH
ICON_LEFT = 10  # el icono ocupa x = 10..26 y el título empieza en 36
ICON_GAP = 10
TAB_CLOSE_SIZE = 20
CLOSE_RESERVED = 28
TITLE_PIXEL_SIZE = 12
DETACH_DISTANCE = 40
HOME_TAB = "home"  # dato de la pestaña de Inicio, que no se puede mover
ICON_SIZE = 16

STYLE = f"""
QTabWidget::pane {{ border: 0; }}
QTabBar {{ background: transparent; qproperty-drawBase: 0; }}
QTabBar::tab {{ background: transparent; border: 0; padding: 0; margin: {TAB_TOP_MARGIN}px 0 0 0; }}
QToolButton[chrome="tab-close"] {{ border: 0; background: transparent; }}
QToolButton[chrome="menu"] {{ border: 0; border-radius: 10px; background: transparent; }}
QToolButton[chrome="menu"]:hover {{ background: rgba(255, 255, 255, 0.07); }}
QToolButton[chrome="menu"]:pressed, QToolButton[chrome="menu"][open="true"] {{ background: rgba(255, 255, 255, 0.15); }}
QToolButton[chrome="plus"] {{
    border: 0; background: transparent;
    border-top-left-radius: {TAB_RADIUS}px; border-top-right-radius: {TAB_RADIUS}px;
}}
QToolButton[chrome="plus"]:hover {{ background: rgba(255, 255, 255, 0.07); }}
QToolButton[chrome="window"] {{ border: 0; border-radius: 0; background: transparent; }}
QToolButton[chrome="window"]:hover {{ background: rgba(255, 255, 255, 0.2); }}
QToolButton[chrome="close"] {{ border: 0; border-radius: 0; background: transparent; }}
QToolButton[chrome="close"]:hover {{ background: #e81123; }}
"""


def ui_icon(name: str) -> QIcon:
    return QIcon(str(UI / f"{name}.svg"))


def chrome_button(
    icon: str, tooltip: str, kind: str = "true", size: QSize = QSize(30, 28), icon_size: int = ICON_SIZE
) -> QToolButton:
    button = QToolButton()
    button.setProperty("chrome", kind)
    button.setIcon(ui_icon(icon))
    button.setIconSize(QSize(icon_size, icon_size))
    button.setFixedSize(size)
    button.setToolTip(tooltip)
    button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    button.setCursor(Qt.CursorShape.ArrowCursor)
    return button


def window_gradient(widget: QWidget) -> QLinearGradient:
    """Degradado de Canva alineado con la ventana entera, en coordenadas de `widget`."""
    window = widget.window()
    origin = widget.mapTo(window, QPoint(0, 0))
    gradient = QLinearGradient(-origin.x(), 0, window.width() - origin.x(), 0)
    gradient.setColorAt(0.0, QColor(GRADIENT_START))
    gradient.setColorAt(1.0, QColor(GRADIENT_END))
    return gradient


def close_icon() -> QIcon:
    """«×» tenue que se aclara al pasar el ratón (QToolButton usa el modo Active)."""
    icon = QIcon(str(UI / "tab-close.svg"))
    icon.addFile(str(UI / "tab-close-hover.svg"), QSize(), QIcon.Mode.Active)
    return icon


class TabCloseButton(QToolButton):
    """«×» de una pestaña.

    Ocupa todo el alto de la barra porque Qt lo centra en esos 40 px y lo recoloca en cada
    arrastre; el icono se dibuja a la altura que indica la barra y solo esa zona responde.
    """

    def __init__(self, tooltip: str, parent=None):
        super().__init__(parent)
        self.setFixedSize(TAB_CLOSE_SIZE, BAR_HEIGHT)
        self.setToolTip(tooltip)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setIcon(close_icon())
        self.center_y = BAR_HEIGHT // 2

    def set_center(self, center_y: int) -> None:
        if center_y != self.center_y:
            self.center_y = center_y
            self.update()

    def _zone(self) -> QRect:
        return QRect(0, self.center_y - TAB_CLOSE_SIZE // 2, TAB_CLOSE_SIZE, TAB_CLOSE_SIZE)

    def hitButton(self, pos) -> bool:
        return self._zone().contains(pos)

    def paintEvent(self, _event):
        painter = QPainter(self)
        hovered = self.underMouse() and self._zone().contains(self.mapFromGlobal(QCursor.pos()))
        side = 12
        self.icon().paint(
            painter,
            QRect((self.width() - side) // 2, self.center_y - side // 2, side, side),
            Qt.AlignmentFlag.AlignCenter,
            QIcon.Mode.Active if hovered else QIcon.Mode.Normal,
        )
        painter.end()

    def mouseMoveEvent(self, event):
        self.update()
        super().mouseMoveEvent(event)


class IconSlot(QWidget):
    """Hueco fijo de 16 px para el icono de la pestaña; mientras carga muestra un indicador giratorio."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(ICON_SIZE, ICON_SIZE)
        self._icon = QIcon()
        self._loading = False
        self._opacity = 1.0
        self._angle = 0
        self._timer = QTimer(self)
        self._timer.setInterval(80)
        self._timer.timeout.connect(self._spin)

    def _spin(self) -> None:
        self._angle = (self._angle + 30) % 360
        self.update()

    def set_icon(self, icon: QIcon) -> None:
        self._icon = icon
        self.update()

    def set_opacity(self, opacity: float) -> None:
        if opacity != self._opacity:
            self._opacity = opacity
            self.update()

    def set_loading(self, loading: bool) -> None:
        if loading == self._loading:
            return
        self._loading = loading
        self._timer.start() if loading else self._timer.stop()
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setOpacity(self._opacity)
        if self._loading:  # indicador de 12 px, como el de la app oficial
            pen = QPen(QColor(255, 255, 255, 235), 1.6)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            painter.drawArc(QRectF(2.8, 2.8, 10.4, 10.4), -self._angle * 16, 270 * 16)
        elif not self._icon.isNull():
            self._icon.paint(painter, self.rect())
        painter.end()


class ElidedLabel(QWidget):
    """Texto de una línea, alineado a la izquierda y recortado con «…» si no cabe."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._text = ""
        self._color = QColor(*TEXT_DIM)
        font = self.font()
        font.setPixelSize(TITLE_PIXEL_SIZE)
        font.setWeight(QFont.Weight.DemiBold)
        self.setFont(font)

    def set_text(self, text: str) -> None:
        if text != self._text:
            self._text = text
            self.update()

    def set_color(self, color: QColor) -> None:
        if color != self._color:
            self._color = color
            self.update()

    def text(self) -> str:
        return self._text

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setPen(self._color)
        metrics = QFontMetricsF(self.font())
        elided = metrics.elidedText(self._text, Qt.TextElideMode.ElideRight, self.width())
        # Se centra la altura de las mayúsculas, no la caja de la fuente: así el texto
        # queda a la misma altura que el icono y el «×».
        baseline = (self.height() + metrics.capHeight()) / 2
        painter.drawText(QPointF(0, round(baseline)), elided)
        painter.end()


class TabLabel(QWidget):
    """Contenido de una pestaña: icono (o indicador de carga) y título, siempre en el mismo sitio."""

    def __init__(self, placeholder: QIcon, parent=None):
        super().__init__(parent)
        # Los clics pasan a la barra, para seleccionar y arrastrar la pestaña.
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self._placeholder = placeholder
        self.icon = IconSlot(self)
        self.icon.set_icon(placeholder)
        self.title = ElidedLabel(self)
        self._layout = QHBoxLayout(self)
        # Los márgenes van aquí: Qt no aplica el padding de la hoja de estilos a este widget.
        self._layout.setContentsMargins(ICON_LEFT, 0, 0, 0)
        self._layout.setSpacing(ICON_GAP)
        self._layout.addWidget(self.icon)
        self._layout.addWidget(self.title, 1)

    def set_title(self, text: str) -> None:
        self.title.set_text(text)

    def set_icon(self, icon: QIcon) -> None:
        self.icon.set_icon(self._placeholder if icon.isNull() else icon)

    def set_loading(self, loading: bool) -> None:
        self.icon.set_loading(loading)

    def set_state(
        self, active: bool, window_active: bool, compact: bool, width: int, center_y: int, indent: int = 0
    ) -> None:
        self.title.set_color(QColor(*(TEXT_ACTIVE if active and window_active else TEXT_DIM)))
        self.icon.set_opacity(1.0 if window_active else 0.5)
        self.title.setVisible(not compact)
        left = indent + (max(0, (width - indent - ICON_SIZE) // 2) if compact else ICON_LEFT)
        # Qt centra este widget en los 40 px de la barra; el margen superior baja el
        # contenido hasta el centro real de la pestaña.
        top = max(0, 2 * center_y - BAR_HEIGHT)
        self._layout.setContentsMargins(left, top, 0, 0)
        self.setFixedSize(max(ICON_SIZE, width), BAR_HEIGHT)


class ChromeTabBar(QTabBar):
    """Barra de pestañas pintada a mano, que además sirve para arrastrar la ventana."""

    layoutChanged = Signal()
    dragRequested = Signal()
    maximizeToggled = Signal()
    tabHovered = Signal(int)  # índice bajo el ratón, o -1
    entered = Signal()
    contextMenuRequested = Signal(int, QPoint)  # índice (o -1) y posición global
    detachRequested = Signal(int)  # se soltó la pestaña fuera de la barra
    # A nivel de clase: Qt llama a tabLayoutChange durante la construcción.
    _fitting = False
    _hover = -1
    _label_offset = 0
    _last_widths = (0, 0)
    _drag_last_x = None

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setExpanding(False)
        self.setUsesScrollButtons(True)
        self.setMouseTracking(True)
        self.setIconSize(QSize(24, 24))
        self.currentChanged.connect(self._on_current_changed)

    # --- anchos ---------------------------------------------------------------

    def tab_widths(self) -> tuple[int, int]:
        """(ancho de la pestaña activa, ancho de las demás), sin contar Inicio.

        Todas miden 195 px mientras quepan; después se reparten el espacio, y la
        activa nunca baja de 48 px.
        """
        fixed = self.fixed_count()
        others = self.count() - fixed
        if others <= 0:
            return (TAB_MAX_WIDTH, TAB_MAX_WIDTH)
        lead = HOME_TAB_WIDTH if fixed else BAR_SIDE_PADDING
        available = self.width() - lead - PLUS_RESERVED - BAR_SIDE_PADDING
        if available <= 0:
            return (TAB_MAX_WIDTH, TAB_MAX_WIDTH)
        each = available // others
        if self.currentIndex() >= fixed and each < FIXED_TAB_WIDTH and others > 1:
            rest = (available - FIXED_TAB_WIDTH) // (others - 1)
            return (FIXED_TAB_WIDTH, max(TAB_FLOOR, min(TAB_MAX_WIDTH, rest)))
        width = max(TAB_FLOOR, min(TAB_MAX_WIDTH, each))
        return (width, width)

    def fixed_count(self) -> int:
        """1 si la primera pestaña es Inicio (ventana principal), 0 en las secundarias."""
        return 1 if self.count() and self.tabData(0) == HOME_TAB else 0

    def tab_width(self, index: int) -> int:
        if index == 0 and self.fixed_count():
            return HOME_TAB_WIDTH
        active, other = self.tab_widths()
        width = active if index == self.currentIndex() else other
        # La primera pestaña incluye el margen izquierdo de la fila.
        return width + BAR_SIDE_PADDING if index == 0 else width

    def tabSizeHint(self, index: int) -> QSize:
        return QSize(self.tab_width(index), BAR_HEIGHT)

    def minimumTabSizeHint(self, index: int) -> QSize:
        return self.tabSizeHint(index)

    def _relayout(self) -> None:
        if self.count():
            self.setTabText(0, self.tabText(0))  # obliga a Qt a recalcular los anchos

    def _on_current_changed(self, _index: int) -> None:
        if self.tab_widths() != self._last_widths or self.tab_widths()[0] != self.tab_widths()[1]:
            self._relayout()
        self._fit_labels()
        self.update()

    def _fit_labels(self) -> None:
        window_active = self.window().isActiveWindow() or not self.window().isVisible()
        current = self.currentIndex()
        center_y = self.tab_top() + (BAR_HEIGHT - TAB_TOP_MARGIN) // 2
        offsets = []
        for index in range(self.fixed_count(), self.count()):
            label = self.tabButton(index, QTabBar.ButtonPosition.LeftSide)
            close = self.tabButton(index, QTabBar.ButtonPosition.RightSide)
            indent = BAR_SIDE_PADDING if index == 0 else 0
            width = self.tab_width(index) - indent
            compact = width < COMPACT_BELOW
            show_close = index == current or not compact
            if close:
                close.setVisible(show_close and width >= FIXED_TAB_WIDTH)
                close.set_center(center_y - close.y())
            if isinstance(label, TabLabel):
                reserved = CLOSE_RESERVED if show_close and not compact else 0
                label.set_state(
                    index == current, window_active, compact and index != current or width < 60,
                    width - reserved + indent, center_y, indent,
                )
                if index != current:
                    offsets.append(label.x() - self.tabRect(index).x())
        if offsets:
            self._label_offset = min(offsets)
        self._last_widths = self.tab_widths()

    def tabLayoutChange(self):
        super().tabLayoutChange()
        if not self._fitting:
            self._fitting = True
            try:
                self._fit_labels()
            finally:
                self._fitting = False
        self.layoutChanged.emit()

    # --- pintado --------------------------------------------------------------

    def tab_top(self) -> int:
        """Borde superior de las pestañas en coordenadas de la barra.

        Qt coloca la barra 1 px por debajo del borde de la ventana y su última fila queda
        sobre la página; se compensa para que las pestañas terminen justo donde la franja.
        """
        return TAB_TOP_MARGIN - self.y()

    def _visual_rect(self, index: int) -> QRectF:
        rect = self.tabRect(index)
        x, width = rect.x(), rect.width()
        if index == 0 and self.fixed_count():
            x += BAR_SIDE_PADDING
            width -= BAR_SIDE_PADDING
        elif index == self.currentIndex():
            # Mientras se arrastra, Qt mueve los botones de la pestaña pero no su rectángulo.
            label = self.tabButton(index, QTabBar.ButtonPosition.LeftSide)
            if label is not None and label.isVisible():
                x = label.x() - self._label_offset
        if index == 0 and not self.fixed_count():
            x += BAR_SIDE_PADDING
            width -= BAR_SIDE_PADDING
        return QRectF(x, self.tab_top(), width, BAR_HEIGHT - TAB_TOP_MARGIN)

    @staticmethod
    def _active_shape(rect: QRectF) -> QPainterPath:
        """Pestaña con esquinas superiores redondeadas y base que se abre hacia la barra."""
        r, d = TAB_RADIUS, TAB_RADIUS * 2
        left, right, top, bottom = rect.left(), rect.right(), rect.top(), rect.bottom()
        path = QPainterPath()
        path.moveTo(left - r, bottom)
        path.arcTo(QRectF(left - d, bottom - d, d, d), 270, 90)
        path.lineTo(left, top + r)
        path.arcTo(QRectF(left, top, d, d), 180, -90)
        path.lineTo(right - r, top)
        path.arcTo(QRectF(right - d, top, d, d), 90, -90)
        path.lineTo(right, bottom - r)
        path.arcTo(QRectF(right, bottom - d, d, d), 180, 90)
        path.closeSubpath()
        return path

    @staticmethod
    def _hover_shape(rect: QRectF) -> QPainterPath:
        r, d = TAB_RADIUS, TAB_RADIUS * 2
        path = QPainterPath()
        path.moveTo(rect.left(), rect.bottom())
        path.lineTo(rect.left(), rect.top() + r)
        path.arcTo(QRectF(rect.left(), rect.top(), d, d), 180, -90)
        path.lineTo(rect.right() - r, rect.top())
        path.arcTo(QRectF(rect.right() - d, rect.top(), d, d), 90, -90)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()
        return path

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        current, hover = self.currentIndex(), self._hover
        rects = [self._visual_rect(index) for index in range(self.count())]
        for index, rect in enumerate(rects):
            if index == current:
                continue
            if index == hover:
                painter.fillPath(self._hover_shape(rect), QColor(*HOVER_FILL))
            if index > 0 and index not in (current + 1, hover, hover + 1):
                painter.fillRect(QRectF(rect.left() - 1, rect.top() + (rect.height() - 16) / 2, 2, 16), QColor(*SEPARATOR))
        if 0 <= current < len(rects):
            # La pestaña activa muestra el degradado sin velo, continuo con el de la ventana.
            painter.fillPath(self._active_shape(rects[current]), window_gradient(self))
        if rects and self.fixed_count():
            home = rects[0]
            painter.setOpacity(1.0 if self.window().isActiveWindow() or current == 0 else 0.75)
            side = 24
            self.tabIcon(0).paint(
                painter,
                QRect(int(home.center().x() - side / 2) + 1, int(home.center().y() - side / 2) + 1, side, side),
            )
        painter.end()

    # --- ratón ----------------------------------------------------------------

    def _set_hover(self, index: int) -> None:
        if index != self._hover:
            self._hover = index
            self.update()
            self.tabHovered.emit(index)

    def enterEvent(self, event):
        self.entered.emit()
        super().enterEvent(event)

    def contextMenuEvent(self, event):
        self.contextMenuRequested.emit(self.tabAt(event.pos()), event.globalPos())

    def _home_index(self) -> int:
        for index in range(self.count()):
            if self.tabData(index) == HOME_TAB:
                return index
        return -1

    def _pin_home(self) -> None:
        home = self._home_index()
        if home > 0:
            self.moveTab(home, 0)

    def mouseMoveEvent(self, event):
        self._set_hover(self.tabAt(event.position().toPoint()))
        if self._drag_last_x is not None and event.buttons() & Qt.MouseButton.LeftButton:
            # La pestaña arrastrada no puede pasar por encima de Inicio: se frena el
            # movimiento que Qt ve, en vez de deshacer el reordenado después.
            x = event.position().x()
            label = self.tabButton(self.currentIndex(), QTabBar.ButtonPosition.LeftSide)
            if label is not None:
                left = label.x() - self._label_offset + (x - self._drag_last_x)
                limit = self.tabRect(0).right() + 1 if self.fixed_count() else 0
                if left < limit:
                    x += limit - left
            self._drag_last_x = x
            event = QMouseEvent(
                event.type(),
                QPointF(x, event.position().y()),
                event.globalPosition(),
                event.button(),
                event.buttons(),
                event.modifiers(),
            )
        super().mouseMoveEvent(event)
        if self._drag_last_x is not None:
            self._fit_labels()  # Qt recoloca los botones al arrastrar; se vuelven a alinear

    def leaveEvent(self, event):
        self._set_hover(-1)
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.tab_widths() != self._last_widths:
            self._relayout()
        self.layoutChanged.emit()

    def mousePressEvent(self, event):
        index = self.tabAt(event.position().toPoint())
        if event.button() == Qt.MouseButton.LeftButton:
            if index < 0:
                self.dragRequested.emit()
                return
            if self.tabData(index) == HOME_TAB:
                # Inicio se selecciona sin pasar por Qt, que empezaría a arrastrarla.
                self.setCurrentIndex(index)
                return
            self._drag_last_x = event.position().x()
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.tabAt(event.position().toPoint()) < 0:
            self.maximizeToggled.emit()
            return
        super().mouseDoubleClickEvent(event)

    def mouseReleaseEvent(self, event):
        # Clic central cierra la pestaña, como en un navegador.
        if event.button() == Qt.MouseButton.MiddleButton:
            index = self.tabAt(event.position().toPoint())
            if index >= 0:
                self.tabCloseRequested.emit(index)
                return
        dragging = self._drag_last_x is not None
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_last_x = None
            self._pin_home()  # red de seguridad: Inicio siempre es la primera
            self._fit_labels()
            y = event.position().y()
            if dragging and (y < -DETACH_DISTANCE or y > self.height() + DETACH_DISTANCE):
                # Soltar la pestaña lejos de la barra la saca a una ventana nueva.
                self.detachRequested.emit(self.currentIndex())


class ChromeTabWidget(QTabWidget):
    """QTabWidget con la fila de pestañas pintada con el degradado de Canva."""

    dragRequested = Signal()
    maximizeToggled = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.bar = ChromeTabBar(self)
        self.setTabBar(self.bar)
        self.bar.dragRequested.connect(self.dragRequested)
        self.bar.maximizeToggled.connect(self.maximizeToggled)
        self.setDocumentMode(True)
        self.setStyleSheet(STYLE)

    def refresh_activation(self) -> None:
        """La barra se atenúa cuando la ventana pierde el foco."""
        self.bar._fit_labels()
        self.bar.update()
        self.update()

    def paintEvent(self, event):
        if self.bar.isVisible():
            height = BAR_HEIGHT
            active = self.window().isActiveWindow() or not self.window().isVisible()
            painter = QPainter(self)
            painter.fillRect(0, 0, self.width(), height, window_gradient(self))
            painter.fillRect(0, 0, self.width(), height, QColor(*(BAR_SHADE_ACTIVE if active else BAR_SHADE_INACTIVE)))
            painter.end()
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= BAR_HEIGHT:
            self.dragRequested.emit()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and event.position().y() <= BAR_HEIGHT:
            self.maximizeToggled.emit()
            return
        super().mouseDoubleClickEvent(event)


class CornerBox(QWidget):
    """Contenedor transparente para los botones de las esquinas de la barra."""

    def __init__(self, buttons: list[QToolButton], margins=(6, 0, 6, 0), spacing: int = 2, parent=None):
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(*margins)
        layout.setSpacing(spacing)
        for button in buttons:
            layout.addWidget(button)
        self.setFixedHeight(BAR_HEIGHT)

    def sizeHint(self) -> QSize:
        # QTabWidget alinea las esquinas según esta altura; debe ser la de la barra completa.
        return QSize(super().sizeHint().width(), BAR_HEIGHT)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()


class EdgeGrip(QWidget):
    """Franja invisible en un borde de la ventana sin marco, para redimensionarla."""

    _CURSORS = {
        Qt.Edge.LeftEdge: Qt.CursorShape.SizeHorCursor,
        Qt.Edge.RightEdge: Qt.CursorShape.SizeHorCursor,
        Qt.Edge.TopEdge: Qt.CursorShape.SizeVerCursor,
        Qt.Edge.BottomEdge: Qt.CursorShape.SizeVerCursor,
        Qt.Edge.LeftEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeFDiagCursor,
        Qt.Edge.RightEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeFDiagCursor,
        Qt.Edge.RightEdge | Qt.Edge.TopEdge: Qt.CursorShape.SizeBDiagCursor,
        Qt.Edge.LeftEdge | Qt.Edge.BottomEdge: Qt.CursorShape.SizeBDiagCursor,
    }

    def __init__(self, edges, parent: QWidget):
        super().__init__(parent)
        self.edges = edges
        self.setCursor(self._CURSORS[edges])

    def mousePressEvent(self, event):
        handle = self.window().windowHandle()
        if event.button() == Qt.MouseButton.LeftButton and handle:
            handle.startSystemResize(self.edges)

    def place(self, width: int, height: int) -> None:
        left = bool(self.edges & Qt.Edge.LeftEdge)
        right = bool(self.edges & Qt.Edge.RightEdge)
        top = bool(self.edges & Qt.Edge.TopEdge)
        bottom = bool(self.edges & Qt.Edge.BottomEdge)
        corner = GRIP * 3
        if (left or right) and (top or bottom):
            x = 0 if left else width - corner
            y = 0 if top else height - corner
            self.setGeometry(x, y, corner, corner)
            # La esquina solo ocupa una L fina, no un cuadrado que tape botones.
            from PySide6.QtGui import QRegion

            region = QRegion(0, 0 if top else corner - GRIP, corner, GRIP)
            region += QRegion(0 if left else corner - GRIP, 0, GRIP, corner)
            self.setMask(region)
        elif left or right:
            self.setGeometry(0 if left else width - GRIP, corner, GRIP, max(0, height - 2 * corner))
        else:
            self.setGeometry(corner, 0 if top else height - GRIP, max(0, width - 2 * corner), GRIP)


ALL_EDGES = (
    Qt.Edge.LeftEdge,
    Qt.Edge.RightEdge,
    Qt.Edge.TopEdge,
    Qt.Edge.BottomEdge,
    Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
    Qt.Edge.RightEdge | Qt.Edge.TopEdge,
    Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
    Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
)
