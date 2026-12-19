"""Single instance: a second launch hands its link to the first one and exits."""

from __future__ import annotations

import json
import logging
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("caspartu.instance")

def _server_name() -> str:
    """Socket in the user's private runtime folder; in /tmp another user could impersonate it."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isdir(runtime) and os.access(runtime, os.W_OK):
        return os.path.join(runtime, "caspartu.sock")
    return f"caspartu-{os.getuid()}"


SERVER_NAME = _server_name()
MAX_MESSAGE_BYTES = 8192


def send_to_running(message: dict, name: str = SERVER_NAME) -> bool:
    """Deliver `message` to the running instance. Returns False if there is none."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write(json.dumps(message).encode("utf-8") + b"\n")
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


class InstanceServer(QObject):
    """Listen on a local socket that only the user can access."""

    message = Signal(dict)

    def __init__(self, name: str = SERVER_NAME, parent=None):
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self._server.listen(name):
            # The socket left by a run that ended badly is cleaned up only if listening failed;
            # always removing it would leave an instance that started at the same time without one.
            QLocalServer.removeServer(name)
        if not self._server.isListening() and not self._server.listen(name):
            log.warning("could not open the single-instance socket: %s", self._server.errorString())
        self._server.newConnection.connect(self._on_connection)

    def _on_connection(self) -> None:
        while self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            connection.readyRead.connect(lambda c=connection: self._on_ready(c))
            connection.disconnected.connect(connection.deleteLater)

    def _on_ready(self, connection: QLocalSocket) -> None:
        if not connection.canReadLine() and connection.bytesAvailable() < MAX_MESSAGE_BYTES:
            return
        raw = bytes(connection.readLine(MAX_MESSAGE_BYTES))
        connection.disconnectFromServer()
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            log.warning("unreadable instance message, ignoring it")
            return
        if isinstance(data, dict):
            self.message.emit(data)

    def close(self) -> None:
        self._server.close()
