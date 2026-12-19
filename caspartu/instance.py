"""Instancia única: la segunda ejecución entrega su enlace a la primera y termina."""

from __future__ import annotations

import json
import logging
import os

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger("caspartu.instance")

def _server_name() -> str:
    """Socket en la carpeta privada del usuario; en /tmp otro usuario podría suplantarlo."""
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if runtime and os.path.isdir(runtime) and os.access(runtime, os.W_OK):
        return os.path.join(runtime, "caspartu.sock")
    return f"caspartu-{os.getuid()}"


SERVER_NAME = _server_name()
MAX_MESSAGE_BYTES = 8192


def send_to_running(message: dict, name: str = SERVER_NAME) -> bool:
    """Entrega `message` a la instancia en ejecución. Devuelve False si no hay ninguna."""
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(500):
        return False
    socket.write(json.dumps(message).encode("utf-8") + b"\n")
    socket.waitForBytesWritten(1000)
    socket.disconnectFromServer()
    return True


class InstanceServer(QObject):
    """Escucha en un socket local, accesible solo para el usuario."""

    message = Signal(dict)

    def __init__(self, name: str = SERVER_NAME, parent=None):
        super().__init__(parent)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        if not self._server.listen(name):
            # Solo si no se pudo escuchar se limpia el socket de una ejecución que terminó mal;
            # quitarlo siempre dejaría sin socket a una instancia que arrancó a la vez.
            QLocalServer.removeServer(name)
        if not self._server.isListening() and not self._server.listen(name):
            log.warning("no se pudo abrir el socket de instancia única: %s", self._server.errorString())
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
            log.warning("mensaje de instancia ilegible, se ignora")
            return
        if isinstance(data, dict):
            self.message.emit(data)

    def close(self) -> None:
        self._server.close()
