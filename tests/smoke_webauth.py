"""Security key dialog driven by a simulated request. No network, no real key."""
import os
import sys

os.environ["CASPARTU_LANG"] = "en"  # assertions compare against the English source strings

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

    def _use(self, what):
        # Like Qt: once the request has ended, anything but state() is a use-after-free.
        if self._state in (State.Completed, State.Cancelled):
            self.calls.append(("CRASH", what))

    def relyingPartyId(self): self._use("relyingPartyId"); return "canva.com"
    def userNames(self): self._use("userNames"); return ["alice@example.com", "bob@example.com"]
    def pinRequest(self): self._use("pinRequest"); return self.pin
    def requestFailureReason(self): self._use("requestFailureReason"); return self.failure
    def setSelectedAccount(self, name): self._use("setSelectedAccount"); self.calls.append(("account", name))
    def setPin(self, pin): self._use("setPin"); self.calls.append(("pin", pin))
    def retry(self): self._use("retry"); self.calls.append(("retry",))
    def cancel(self): self._use("cancel"); self.calls.append(("cancel",))


failures = []


def check(ok, text):
    print(("ok   " if ok else "FAIL ") + text, flush=True)
    if not ok:
        failures.append(text)


app = QApplication(sys.argv[:1])
fake = Fake()
dialog = WebAuthDialog(fake)
dialog.show()
check("Touch" in dialog.heading.text() and not dialog.primary.isVisible(), "it starts by asking to touch the key")

fake.go(State.CollectPin)
check(dialog.pin.isVisible() and not dialog.confirm.isVisible(), "asks for the PIN")
dialog.pin.setText("12")
dialog.primary.click()
check(fake.calls == [] and "at least" in dialog.error.text(), "a PIN that is too short is not sent")
dialog.pin.setText("123456")
dialog.primary.click()
check(fake.calls == [("pin", "123456")] and dialog.pin.text() == "", "the PIN is sent and cleared from the field")

fake.pin = Pin(Real.PinEntryReason.Challenge, Real.PinEntryError.WrongPin, attempts=3)
fake.go(State.CollectPin)
check("Wrong PIN" in dialog.error.text() and "3" in dialog.error.text(), "reports the wrong PIN and the attempts left")

fake.pin = Pin(Real.PinEntryReason.Set, Real.PinEntryError.NoError)
fake.go(State.CollectPin)
dialog.pin.setText("abcd1")
dialog.confirm.setText("abcd2")
dialog.primary.click()
check(dialog.confirm.isVisible() and len(fake.calls) == 1 and "do not match" in dialog.error.text(), "a new PIN has to be repeated identically")

fake.go(State.SelectAccount)
dialog.accounts.setCurrentRow(1)
dialog.primary.click()
check(fake.calls[-1] == ("account", "bob@example.com"), "the account is chosen")

fake.go(State.RequestFailed)
check("timed out" in dialog.detail.text() and dialog.primary.isVisible(), "shows the failure with the option to retry")
dialog.primary.click()
check(fake.calls[-1] == ("retry",), "retry")
fake.failure = Real.RequestFailureReason.HardPinBlock
fake.go(State.RequestFailed)
check(not dialog.primary.isVisible(), "a permanent lock does not offer a retry")

dialog.reject()
check(fake.calls[-1] == ("cancel",) and not dialog.isVisible(), "cancelling notifies the page")

fake2 = Fake()
dialog2 = WebAuthDialog(fake2)
dialog2.show()
fake2.go(State.Completed)
check(not dialog2.isVisible() and fake2.calls == [], "on completion it closes without cancelling")

# Regression: the app crashed when the key was touched. A queued state change was handled
# after the request had already completed, and the dialog asked the dead request for data.
fake3 = Fake()
dialog3 = WebAuthDialog(fake3)
dialog3.show()
fake3._state = State.Completed  # the request ends first...
fake3.stateChanged.emit(State.CollectPin)  # ...and a stale state change arrives afterwards
dialog3._primary()
dialog3.reject()
check(not dialog3.isVisible() and fake3.calls == [], f"a finished request is never touched again: {fake3.calls}")

print("RESULT:", "all good" if not failures else f"{len(failures)} failures", flush=True)
sys.exit(1 if failures else 0)
