"""Forward Explorer launches to a running Markleaf in the same local profile."""
from collections import deque
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

from PySide6.QtCore import QLockFile, QTimer, Qt
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication

from early_open import MESSAGE_LIMIT, TIMEOUT, launch_message


def _lock(path):
    lock = QLockFile(str(path))
    lock.setStaleLockTime(0)  # A long editing session is not a stale lock.
    return lock


def _forward(name, pid, paths):
    message = launch_message(paths)
    socket = QLocalSocket()
    socket.connectToServer(name)
    if not socket.waitForConnected(1000):
        return False  # The previous editor may have just exited.
    if sys.platform == "win32" and pid > 0:
        import ctypes
        # Transfer foreground permission from the Explorer-launched process.
        ctypes.windll.user32.AllowSetForegroundWindow(pid)
    if socket.write(message) != len(message):
        raise OSError("未能将文稿路径发送到已有窗口。")
    while socket.bytesToWrite():
        if not socket.waitForBytesWritten(TIMEOUT) and socket.bytesToWrite():
            raise OSError("向已有窗口发送文稿路径超时。")
    if not socket.bytesAvailable():
        socket.waitForReadyRead(TIMEOUT)
    if bytes(socket.read(1)) != b"1":
        raise OSError("已有窗口未确认收到请求，请检查该窗口后重试。")
    socket.disconnectFromServer()
    return True


def route_launch(data: Path, paths, single: bool):
    """Return a local listener, or None when a running process accepted the launch."""
    data.mkdir(parents=True, exist_ok=True)
    # Serialize discovery and publication even when Explorer starts several
    # processes at once. Never hold this lock while waiting for the UI.
    gate = _lock(data / "startup.lock")
    for _ in range(2):
        if not gate.tryLock(5000):
            raise OSError("无法取得启动锁，请稍后重试。")
        try:
            for marker in sorted(data.glob("markleaf-*.instance")):
                if not re.fullmatch(r"markleaf-[0-9a-f]{32}", marker.stem):
                    continue
                peer = _lock(marker)
                if peer.tryLock(0):
                    # Qt also detects locks orphaned by a crash.
                    peer.unlock()
                    continue
                if peer.error() != QLockFile.LockError.LockFailedError:
                    raise OSError("无法读取已有窗口的启动信息。")
                if single:
                    pid, _, _ = peer.getLockInfo()
                    break
            else:
                # Multi-instance windows remain discoverable if the user later
                # switches back to single-instance without closing them.
                return LaunchServer(data)
        finally:
            gate.unlock()
        if _forward(marker.stem, pid, paths):
            return None
    raise OSError("无法连接已有的 Markleaf 窗口，请检查该窗口后重试。")


def _activate(widget):
    if widget.isMinimized():
        widget.setWindowState(widget.windowState() & ~Qt.WindowMinimized)
    widget.raise_()
    widget.activateWindow()


class LaunchServer(QLocalServer):
    def __init__(self, data):
        super().__init__()
        name = "markleaf-" + uuid4().hex
        self.marker = _lock(data / f"{name}.instance")
        self.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self.newConnection.connect(self._accept)
        self.pending = deque()
        self.windows = []
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self._deliver)
        if not self.marker.tryLock(0):
            raise OSError("无法创建窗口的启动信息。")
        if not self.listen(name):
            self.marker.unlock()
            raise OSError(f"无法接收本机启动请求。{self.errorString()}")

    def close(self):
        self.timer.stop()
        super().close()
        self.marker.unlock()

    def attach(self, windows):
        self.windows = windows
        for window in windows:
            window.launch_server = self
        if self.pending:
            self.timer.start(0)

    def _accept(self):
        while self.hasPendingConnections():
            socket = self.nextPendingConnection()
            socket.setReadBufferSize(MESSAGE_LIMIT + 1)
            socket.disconnected.connect(socket.deleteLater)
            timeout = QTimer(socket, singleShot=True)
            # Accepted sockets may lack a Python slot wrapper for abort() on Linux.
            timeout.timeout.connect(lambda s=socket: s.abort())
            timeout.start(TIMEOUT)
            socket.readyRead.connect(lambda s=socket: self._read(s))
            self._read(socket)

    def _read(self, socket):
        if socket.bytesAvailable() > MESSAGE_LIMIT:
            socket.abort()
            return
        if not socket.canReadLine():
            return
        line = bytes(socket.readLine())
        if line == b"?\n":
            # A lightweight Windows client asks before sending any files.
            # Reading the setting here also picks up live mode changes.
            from startup_dialog import single_instance_enabled
            live = set(QApplication.topLevelWidgets())
            window = next((w for w in self.windows if w in live and w.isVisible()), None)
            if window and single_instance_enabled(window.settings):
                socket.write(b"1")
                socket.flush()
            else:
                socket.disconnectFromServer()
            return
        try:
            paths = json.loads(line.decode("utf-8"))
            if not isinstance(paths, list) or not all(
                    isinstance(p, str) and "\0" not in p and Path(p).is_absolute() for p in paths):
                raise ValueError
        except (ValueError, RecursionError):
            socket.abort()
            return
        modal = QApplication.activeModalWidget()
        if modal:
            _activate(modal)
        # Raising the dialog is sufficient for a launch without files.
        if paths or not modal:
            self.pending.append([Path(p) for p in paths])
            if self.windows and not self.timer.isActive():
                self.timer.start(0)
        socket.write(b"1")
        socket.flush()
        socket.disconnectFromServer()

    def _deliver(self):
        # A file picker or save confirmation must finish before changing tabs.
        if QApplication.activeModalWidget():
            self.timer.start(200)
            return
        live = set(QApplication.topLevelWidgets())
        windows = [w for w in self.windows if w in live and w.isVisible()]
        if not windows:
            return
        paths = self.pending.popleft()
        window = next((w for w in windows if w.isActiveWindow()), windows[0])
        if paths:
            window = next((w for w in windows if w.tabs.find(paths[0])), window)
        _activate(window)
        for path in paths:
            window.open_file(path, replace_blank=False)
        if self.pending:
            self.timer.start(0)
