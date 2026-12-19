"""Dialog for security keys and passkeys (WebAuthn).

Qt WebEngine talks to the key, but leaves the visible part to the application: choosing an
account, asking for the PIN, prompting the user to touch the key and showing failures.
Without this dialog the page would wait forever.
"""

from __future__ import annotations

import logging

import shiboken6

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout

from .i18n import tr

log = logging.getLogger("caspartu.webauth")

FAILURES = {
    "Timeout": tr("The operation timed out."),
    "KeyNotRegistered": tr("This key is not registered with the site."),
    "KeyAlreadyRegistered": tr("This key is already registered. Try another one."),
    "SoftPinBlock": tr("Too many attempts with a wrong PIN. Unplug the key, plug it back in and try again."),
    "HardPinBlock": tr("The key was locked after too many wrong PINs and has to be reset."),
    "AuthenticatorRemovedDuringPinEntry": tr("The key was unplugged while the PIN was being requested."),
    "AuthenticatorMissingResidentKeys": tr("This key does not support stored passkeys."),
    "AuthenticatorMissingUserVerification": tr("This key does not support user verification (PIN or fingerprint)."),
    "AuthenticatorMissingLargeBlob": tr("This key does not support a feature the site needs."),
    "NoCommonAlgorithms": tr("The key and the site have no algorithm in common."),
    "StorageFull": tr("The key has no room for another passkey."),
    "UserConsentDenied": tr("Permission was denied."),
    "WinUserCancelled": tr("The operation was cancelled."),
}
PIN_ERRORS = {
    "InternalUvLocked": tr("The key's verification is locked; use the PIN."),
    "WrongPin": tr("Wrong PIN."),
    "TooShort": tr("The new PIN is too short."),
    "InvalidCharacters": tr("The new PIN contains invalid characters."),
    "SameAsCurrentPin": tr("The new PIN is the same as the current one."),
}
RETRYABLE = ("Timeout", "KeyNotRegistered", "KeyAlreadyRegistered", "AuthenticatorRemovedDuringPinEntry")
FINAL = ("Cancelled", "Completed")


def _name(value) -> str:
    return getattr(value, "name", str(value))


class WebAuthDialog(QDialog):
    """Follows a WebAuthn request from start to finish, changing its contents with the request state."""

    def __init__(self, request, parent=None):
        super().__init__(parent)
        self.request = request
        self._state = ""
        self._finished = False
        # Read once, now: Qt frees the object behind the request as soon as it completes, and
        # asking the request for anything after that crashes the whole application.
        self._site = request.relyingPartyId() or tr("the site")
        self.setWindowTitle(tr("Security key"))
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
        self.pin.setPlaceholderText(tr("Security key PIN"))
        self.pin.returnPressed.connect(self._primary)
        self.confirm = QLineEdit(self)
        self.confirm.setEchoMode(QLineEdit.EchoMode.Password)
        self.confirm.setPlaceholderText(tr("Repeat the new PIN"))
        self.confirm.returnPressed.connect(self._primary)
        self.error = QLabel(self)
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color: #c0392b;")
        self.primary = QPushButton(self)
        self.primary.setDefault(True)
        self.primary.clicked.connect(self._primary)
        self.cancel_button = QPushButton(tr("Cancel"), self)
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

    # --- states -------------------------------------------------------------------

    def _show_only(self, *widgets) -> None:
        for widget in (self.accounts, self.pin, self.confirm, self.error, self.primary):
            widget.setVisible(widget in widgets)

    def _on_state(self, state) -> None:
        if self._finished:
            return
        # State changes arrive queued, so the request may already have ended by the time one
        # is handled. state() is the only call that stays safe then; check it before the rest.
        if _name(state) in FINAL or self._request_state() in FINAL:
            self._state = "Completed"
            self._finished = True
            self.accept()
            return
        self._state = name = _name(state)
        site = self._site
        self.error.clear()
        if name == "SelectAccount":
            self.heading.setText(tr("Choose an account"))
            self.detail.setText(tr("The key has several accounts for {site}.").format(site=site))
            self.accounts.clear()
            self.accounts.addItems(list(self.request.userNames()))
            self.accounts.setCurrentRow(0)
            self.primary.setText(tr("Continue"))
            self._show_only(self.accounts, self.primary)
        elif name == "CollectPin":
            self._show_pin(site)
        elif name == "RequestFailed":
            reason = _name(self.request.requestFailureReason())
            self.heading.setText(tr("The security key could not be used"))
            self.detail.setText(FAILURES.get(reason, tr("The operation failed.")))
            self.primary.setText(tr("Retry"))
            self._show_only(*([self.primary] if reason in RETRYABLE else []))
        else:
            # FinishTokenCollection, and also NotStarted or new states: wait for the key.
            self.heading.setText(tr("Touch your security key"))
            self.detail.setText(tr("Plug in the key if you have not done so yet and touch its button to continue on {site}.").format(site=site))
            self._show_only()
        self.adjustSize()

    def _show_pin(self, site: str) -> None:
        info = self.request.pinRequest()
        reason = _name(info.reason)
        self._new_pin = reason in ("Set", "Change")
        self._min_length = max(4, int(getattr(info, "minPinLength", 4) or 4))
        if reason == "Set":
            self.heading.setText(tr("Create a PIN for the key"))
            self.detail.setText(tr("The key needs a PIN of at least {count} characters.").format(count=self._min_length))
        elif reason == "Change":
            self.heading.setText(tr("Change the key's PIN"))
            self.detail.setText(tr("A new PIN has to be set, of at least {count} characters.").format(count=self._min_length))
        else:
            self.heading.setText(tr("Enter the key's PIN"))
            self.detail.setText(tr("It is needed to continue on {site}.").format(site=site))
        self.pin.setPlaceholderText(tr("New PIN") if self._new_pin else tr("Security key PIN"))
        self.pin.clear()
        self.confirm.clear()
        self.primary.setText(tr("Continue"))
        self._show_only(self.pin, self.primary, self.error, *([self.confirm] if self._new_pin else []))
        problem = PIN_ERRORS.get(_name(info.error), "")
        attempts = int(getattr(info, "remainingAttempts", 0) or 0)
        if problem and 0 < attempts <= 5:
            problem += tr(" {count} attempts left.").format(count=attempts)
        self.error.setText(problem)
        self.pin.setFocus()

    # --- actions ------------------------------------------------------------------

    def _alive(self) -> bool:
        """Whether the request can still be talked to."""
        return not self._finished and self._request_state() not in FINAL

    def _request_state(self) -> str:
        if not shiboken6.isValid(self.request):
            return "Completed"  # Qt already deleted the request object itself
        return _name(self.request.state())

    def _primary(self) -> None:
        if not self._alive():
            return
        if self._state == "SelectAccount":
            item = self.accounts.currentItem()
            if item is not None:
                self.request.setSelectedAccount(item.text())
        elif self._state == "CollectPin":
            pin = self.pin.text()
            if len(pin) < self._min_length:
                self.error.setText(tr("The PIN must be at least {count} characters long.").format(count=self._min_length))
                return
            if self._new_pin and pin != self.confirm.text():
                self.error.setText(tr("The two PINs do not match."))
                return
            self.request.setPin(pin)
            self.pin.clear()
            self.confirm.clear()
        elif self._state == "RequestFailed":
            self.request.retry()

    def reject(self) -> None:
        if self._alive():
            self._finished = True
            self.request.cancel()
        self._finished = True
        super().reject()


def show_dialog(request, parent) -> WebAuthDialog:
    dialog = WebAuthDialog(request, parent)
    log.info("WebAuthn request for %s", dialog._site)
    dialog.open()
    return dialog
