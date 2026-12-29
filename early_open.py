"""Windows file forwarding before the PyInstaller Qt runtime hook loads QtCore.

The regular Qt launcher owns discovery locks, crash cleanup and all UI. This
client can only reuse a live listener. It never creates or removes a lock.
"""
import sys


# One newline-terminated JSON array per launch. This accommodates a full
# Windows command line, including escaped control characters in filenames.
MESSAGE_LIMIT = 256 * 1024
TIMEOUT = 15000


def launch_message(paths):
    import json
    import os

    message = json.dumps([os.path.abspath(p) for p in paths], ensure_ascii=False).encode() + b"\n"
    if len(message) > MESSAGE_LIMIT:
        raise OSError("一次打开的文件过多，请分批打开。")
    return message


def profile_directory(current):
    # Keep the old profile across the application rename.
    previous = current.parent / "Moye"
    if previous.is_dir() and not (current / "settings.ini").is_file():
        return previous
    return current


def _transfer(operation, timeout):
    import _winapi as win

    request, status = operation
    if status == win.ERROR_IO_PENDING:
        if win.WaitForSingleObject(request.event, timeout) != win.WAIT_OBJECT_0:
            request.cancel()
            request.GetOverlappedResult(True)
            raise TimeoutError("等待已有窗口响应超时。")
    count, error = request.GetOverlappedResult(True)
    if error:
        raise OSError(error, "无法与已有窗口通信。")
    return request, count


def _exchange(pipe, data, timeout):
    import _winapi as win

    _, sent = _transfer(win.WriteFile(pipe, data, overlapped=True), timeout)
    if sent != len(data):
        raise OSError("未能将文稿路径发送到已有窗口。")
    reply, size = _transfer(win.ReadFile(pipe, 1, overlapped=True), timeout)
    return size == 1 and reply.getbuffer() == b"1"


def forward_if_running(paths, profile=None):
    if sys.platform != "win32" or not paths or paths == ["--self-test"]:
        return False
    import os
    from pathlib import Path
    from branding import APP_NAME

    if profile is None:
        local = os.environ.get("LOCALAPPDATA")
        if not local or not os.path.isabs(local):
            return False
        profile = profile_directory(Path(local) / APP_NAME)
    try:
        markers = list(profile.glob("markleaf-*.instance"))
        if len(markers) != 1:
            return False
        import _winapi as win
        import ctypes
        import re

        message = launch_message(paths)
        name = markers[0].stem
        if not re.fullmatch(r"markleaf-[0-9a-f]{32}", name):
            return False
        with markers[0].open("rb") as marker:
            pid = int(marker.readline(32))
        # SECURITY_SQOS_PRESENT with SECURITY_ANONYMOUS disallows impersonation.
        pipe = win.CreateFile(rf"\\.\pipe\{name}", win.GENERIC_READ | win.GENERIC_WRITE,
                              0, win.NULL, win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED | 0x100000, win.NULL)
    except (OSError, ValueError, ImportError):
        return False

    try:
        try:
            owner = ctypes.c_ulong()
            if not ctypes.windll.kernel32.GetNamedPipeServerProcessId(
                    ctypes.c_void_p(pipe), ctypes.byref(owner)) or owner.value != pid:
                return False
            # Let the server re-read QSettings. Older listeners will reject the
            # probe without receiving any filenames, so Qt can retry safely.
            if not _exchange(pipe, b"?\n", 1000):
                return False
        except OSError:
            return False
        ctypes.windll.user32.AllowSetForegroundWindow(pid)
        # After sending a path an absent ACK is ambiguous. Never open it twice.
        try:
            if not _exchange(pipe, message, TIMEOUT):
                raise OSError("已有窗口未确认收到请求。")
        except OSError:
            ctypes.windll.user32.MessageBoxW(None, "已有窗口未确认收到请求，请检查该窗口后重试。", APP_NAME, 0x10)
            sys.exit(1)
        return True
    finally:
        win.CloseHandle(pipe)


if __name__ == "__main__" and forward_if_running(sys.argv[1:]):
    sys.exit(0)
