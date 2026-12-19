"""Diálogo de llaves de seguridad con una petición simulada. Sin red ni llave real."""
import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QObject, Signal
from PySide6.QtWebEngineCore import QWebEngineWebAuthUxRequest as Real
from PySide6.QtWidgets import QApplication

from caspartu.webauth import WebAuthDialog

State = Real.WebAuthUxState


class Pin:
    def __init__(self, reason, error, attempts=8):
        self.reason, self.error, self.minPinLength, self.remainingAttempts = reason, error, 4, attempts


class Fake(QObject):
    stateChanged = Signal(object)

    def __init__(self):
        super().__init__()
        self._state = State.FinishTokenCollection
        self.calls = []
        self.pin = Pin(Real.PinEntryReason.Challenge, Real.PinEntryError.NoError)
        self.failure = Real.RequestFailureReason.Timeout

    def go(self, state):
        self._state = state
        self.stateChanged.emit(state)

    def state(self): return self._state
    def relyingPartyId(self): return "canva.com"
    def userNames(self): return ["ana@example.com", "luis@example.com"]
    def pinRequest(self): return self.pin
    def requestFailureReason(self): return self.failure
    def setSelectedAccount(self, name): self.calls.append(("account", name))
    def setPin(self, pin): self.calls.append(("pin", pin))
    def retry(self): self.calls.append(("retry",))
    def cancel(self): self.calls.append(("cancel",))


failures = []


def check(ok, text):
    print(("ok   " if ok else "FALLA ") + text, flush=True)
    if not ok:
        failures.append(text)


app = QApplication(sys.argv[:1])
fake = Fake()
dialog = WebAuthDialog(fake)
dialog.show()
check("Toca" in dialog.heading.text() and not dialog.primary.isVisible(), "al empezar pide tocar la llave")

fake.go(State.CollectPin)
check(dialog.pin.isVisible() and not dialog.confirm.isVisible(), "pide el PIN")
dialog.pin.setText("12")
dialog.primary.click()
check(fake.calls == [] and "al menos" in dialog.error.text(), "un PIN demasiado corto no se envía")
dialog.pin.setText("123456")
dialog.primary.click()
check(fake.calls == [("pin", "123456")] and dialog.pin.text() == "", "el PIN se envía y se borra del campo")

fake.pin = Pin(Real.PinEntryReason.Challenge, Real.PinEntryError.WrongPin, attempts=3)
fake.go(State.CollectPin)
check("incorrecto" in dialog.error.text() and "3" in dialog.error.text(), "avisa del PIN incorrecto y los intentos")

fake.pin = Pin(Real.PinEntryReason.Set, Real.PinEntryError.NoError)
fake.go(State.CollectPin)
dialog.pin.setText("abcd1")
dialog.confirm.setText("abcd2")
dialog.primary.click()
check(dialog.confirm.isVisible() and len(fake.calls) == 1 and "coinciden" in dialog.error.text(), "un PIN nuevo debe repetirse igual")

fake.go(State.SelectAccount)
dialog.accounts.setCurrentRow(1)
dialog.primary.click()
check(fake.calls[-1] == ("account", "luis@example.com"), "se elige la cuenta")

fake.go(State.RequestFailed)
check("agotó" in dialog.detail.text() and dialog.primary.isVisible(), "muestra el fallo con opción de reintentar")
dialog.primary.click()
check(fake.calls[-1] == ("retry",), "reintentar")
fake.failure = Real.RequestFailureReason.HardPinBlock
fake.go(State.RequestFailed)
check(not dialog.primary.isVisible(), "un bloqueo definitivo no ofrece reintentar")

dialog.reject()
check(fake.calls[-1] == ("cancel",) and not dialog.isVisible(), "cancelar avisa a la página")

fake2 = Fake()
dialog2 = WebAuthDialog(fake2)
dialog2.show()
fake2.go(State.Completed)
check(not dialog2.isVisible() and fake2.calls == [], "al completarse se cierra sin cancelar")

print("RESULTADO:", "todo bien" if not failures else f"{len(failures)} fallas", flush=True)
sys.exit(1 if failures else 0)
