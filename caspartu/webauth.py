"""Diálogo para llaves de seguridad y passkeys (WebAuthn).

Qt WebEngine habla con la llave, pero deja a la aplicación la parte visible: elegir cuenta,
pedir el PIN, avisar de que hay que tocar la llave y mostrar los fallos. Sin este diálogo
la página se queda esperando para siempre.
"""

from __future__ import annotations

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout

log = logging.getLogger("caspartu.webauth")

FAILURES = {
    "Timeout": "Se agotó el tiempo de espera.",
    "KeyNotRegistered": "Esta llave no está registrada en el sitio.",
    "KeyAlreadyRegistered": "Esta llave ya está registrada. Prueba con otra.",
    "SoftPinBlock": "Demasiados intentos con un PIN incorrecto. Desconecta la llave, vuelve a conectarla y reintenta.",
    "HardPinBlock": "La llave quedó bloqueada por demasiados PIN incorrectos y hay que restablecerla.",
    "AuthenticatorRemovedDuringPinEntry": "La llave se desconectó mientras se pedía el PIN.",
    "AuthenticatorMissingResidentKeys": "Esta llave no admite passkeys almacenadas.",
    "AuthenticatorMissingUserVerification": "Esta llave no admite verificación del usuario (PIN o huella).",
    "AuthenticatorMissingLargeBlob": "Esta llave no admite una función que el sitio necesita.",
    "NoCommonAlgorithms": "La llave y el sitio no comparten ningún algoritmo.",
    "StorageFull": "La llave no tiene espacio para otra passkey.",
    "UserConsentDenied": "Se denegó el permiso.",
    "WinUserCancelled": "Se canceló la operación.",
}
PIN_ERRORS = {
    "InternalUvLocked": "La verificación de la llave está bloqueada; usa el PIN.",
    "WrongPin": "PIN incorrecto.",
    "TooShort": "El PIN nuevo es demasiado corto.",
    "InvalidCharacters": "El PIN nuevo tiene caracteres no válidos.",
    "SameAsCurrentPin": "El PIN nuevo es igual al actual.",
}
RETRYABLE = ("Timeout", "KeyNotRegistered", "KeyAlreadyRegistered", "AuthenticatorRemovedDuringPinEntry")
FINAL = ("Cancelled", "Completed")


def _name(value) -> str:
    return getattr(value, "name", str(value))


class WebAuthDialog(QDialog):
    """Sigue una petición WebAuthn de principio a fin, cambiando de contenido con su estado."""

    def __init__(self, request, parent=None):
        super().__init__(parent)
        self.request = request
        self._state = ""
        self._finished = False
        self.setWindowTitle("Llave de seguridad")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setMinimumWidth(380)

        self.heading = QLabel(self)
        font = self.heading.font()
        font.setBold(True)
        self.heading.setFont(font)
        self.heading.setWordWrap(True)
        self.detail = QLabel(self)
        self.detail.setWordWrap(True)
        self.accounts = QListWidget(self)
        self.accounts.itemDoubleClicked.connect(lambda _item: self._primary())
        self.pin = QLineEdit(self)
        self.pin.setEchoMode(QLineEdit.EchoMode.Password)
        self.pin.setPlaceholderText("PIN de la llave")
        self.pin.returnPressed.connect(self._primary)
        self.confirm = QLineEdit(self)
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText("Repite el PIN nuevo")
        self.confirm.returnPressed.connect(self._primary)
        self.error = QLabel(self)
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #c0392b;")
        self.primary = QPushButton(self)
        self.primary.setDefault(True)
        self.primary.clicked.connect(self._primary)
        self.cancel_button = QPushButton("Cancelar", self)
        self.cancel_button.clicked.connect(self.reject)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.primary)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        for widget in (self.heading, self.detail, self.accounts, self.pin, self.confirm, self.error):
            layout.addWidget(widget)
        layout.addLayout(buttons)

        request.stateChanged.connect(self._on_state)
        self._on_state(request.state())

    # --- estados ------------------------------------------------------------------

    def _show_only(self, *widgets) -> None:
        for widget in (self.accounts, self.pin, self.confirm, self.error, self.primary):
            widget.setVisible(widget in widgets)

    def _on_state(self, state) -> None:
        self._state = name = _name(state)
        site = self.request.relyingPartyId() or "el sitio"
        self.error.clear()
        if name in FINAL:
            self._finished = True
            self.accept()
            return
        if name == "SelectAccount":
            self.heading.setText("Elige una cuenta")
            self.detail.setText(f"La llave tiene varias cuentas para {site}.")
            self.accounts.clear()
            self.accounts.addItems(list(self.request.userNames()))
            self.accounts.setCurrentRow(0)
            self.primary.setText("Continuar")
            self._show_only(self.accounts, self.primary)
        elif name == "CollectPin":
            self._show_pin(site)
        elif name == "RequestFailed":
            reason = _name(self.request.requestFailureReason())
            self.heading.setText("No se pudo usar la llave de seguridad")
            self.detail.setText(FAILURES.get(reason, "La operación falló."))
            self.primary.setText("Reintentar")
            self._show_only(*([self.primary] if reason in RETRYABLE else []))
        else:
            # FinishTokenCollection, y también NotStarted o estados nuevos: se espera a la llave.
            self.heading.setText("Toca tu llave de seguridad")
            self.detail.setText(f"Conecta la llave si aún no lo hiciste y toca su botón para continuar en {site}.")
            self._show_only()
        self.adjustSize()

    def _show_pin(self, site: str) -> None:
        info = self.request.pinRequest()
        reason = _name(info.reason)
        self._new_pin = reason in ("Set", "Change")
        self._min_length = max(4, int(getattr(info, "minPinLength", 4) or 4))
        if reason == "Set":
            self.heading.setText("Crea un PIN para la llave")
            self.detail.setText(f"La llave necesita un PIN de al menos {self._min_length} caracteres.")
        elif reason == "Change":
            self.heading.setText("Cambia el PIN de la llave")
            self.detail.setText(f"Hay que definir un PIN nuevo, de al menos {self._min_length} caracteres.")
        else:
            self.heading.setText("Escribe el PIN de la llave")
            self.detail.setText(f"Se necesita para continuar en {site}.")
        self.pin.setPlaceholderText("PIN nuevo" if self._new_pin else "PIN de la llave")
        self.pin.clear()
        self.confirm.clear()
        self.primary.setText("Continuar")
        self._show_only(self.pin, self.primary, self.error, *([self.confirm] if self._new_pin else []))
        problem = PIN_ERRORS.get(_name(info.error), "")
        attempts = int(getattr(info, "remainingAttempts", 0) or 0)
        if problem and 0 < attempts <= 5:
            problem += f" Quedan {attempts} intentos."
        self.error.setText(problem)
        self.pin.setFocus()

    # --- acciones -----------------------------------------------------------------

    def _primary(self) -> None:
        if self._state == "SelectAccount":
            item = self.accounts.currentItem()
            if item is not None:
                self.request.setSelectedAccount(item.text())
        elif self._state == "CollectPin":
            pin = self.pin.text()
            if len(pin) < self._min_length:
                self.error.setText(f"El PIN debe tener al menos {self._min_length} caracteres.")
                return
            if self._new_pin and pin != self.confirm.text():
                self.error.setText("Los dos PIN no coinciden.")
                return
            self.request.setPin(pin)
            self.pin.clear()
            self.confirm.clear()
        elif self._state == "RequestFailed":
            self.request.retry()

    def reject(self) -> None:
        if not self._finished:
            self._finished = True
            self.request.cancel()
        super().reject()


def show_dialog(request, parent) -> WebAuthDialog:
    log.info("petición WebAuthn para %s", request.relyingPartyId())
    dialog = WebAuthDialog(request, parent)
    dialog.open()
    return dialog
