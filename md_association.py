"""Register Markleaf as a per-user Windows handler for .md, leaving the default to Windows."""
import ctypes
from ctypes import wintypes
from enum import Enum, auto
import os
from pathlib import Path
import re
import sys
from urllib.parse import quote
import winreg

from branding import APP_NAME as NAME


# Keep these IDs stable so existing Windows default-app choices still work.
LEGACY_NAME = "墨页"
PROG_ID = "Moye.Markdown"
DOCUMENT = rf"Software\Classes\{PROG_ID}"
COMMAND = DOCUMENT + r"\shell\open\command"
OPEN_WITH = r"Software\Classes\.md\OpenWithProgids"
REGISTERED = r"Software\RegisteredApplications"
CAPABILITIES = r"Software\Moye\Capabilities"
ASSETS = Path(__file__).resolve().parent / "assets"
APP_ICON = ASSETS / "markleaf.ico"
DOC_ICON = ASSETS / "markdown.ico"
ROOT = winreg.HKEY_CURRENT_USER
INITIALIZED = "mdAssociationInitialized"


class Registration(Enum):
    ABSENT = auto()
    OUTDATED = auto()
    CURRENT = auto()


def open_command():
    exe = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{exe}" "%1"'
    # Keep the virtual environment and avoid a console window or a cmd.exe wrapper.
    pythonw = exe.with_name("pythonw.exe")
    script = Path(__file__).resolve().with_name("main.py")
    return f'"{pythonw if pythonw.is_file() else exe}" "{script}" "%1"'


def _entries():
    app_icon = f'"{APP_ICON}",0'
    return {
        (DOCUMENT, ""): f"{NAME} Markdown 文稿",
        (DOCUMENT + r"\DefaultIcon", ""): f'"{DOC_ICON}",0',
        (DOCUMENT + r"\Application", "ApplicationName"): NAME,
        (DOCUMENT + r"\Application", "ApplicationIcon"): app_icon,
        (COMMAND, ""): open_command(),
        (CAPABILITIES, "ApplicationName"): NAME,
        (CAPABILITIES, "ApplicationDescription"): f"使用 {NAME} 阅读和编辑 Markdown 文稿",
        (CAPABILITIES, "ApplicationIcon"): app_icon,
        (CAPABILITIES + r"\FileAssociations", ".md"): PROG_ID,
        (REGISTERED, NAME): CAPABILITIES,
        (OPEN_WITH, PROG_ID): "",
    }


def _read(key, name):
    try:
        with winreg.OpenKey(ROOT, key) as handle:
            return winreg.QueryValueEx(handle, name)
    except FileNotFoundError:
        return None


def registration():
    if _read(REGISTERED, LEGACY_NAME) == (CAPABILITIES, winreg.REG_SZ):
        return Registration.OUTDATED
    entries = _entries()
    actual = {item: _read(*item) for item in entries}
    if not any(actual.values()):
        return Registration.ABSENT
    if all(actual[item] == (value, winreg.REG_SZ) for item, value in entries.items()):
        return Registration.CURRENT
    return Registration.OUTDATED


def _write(key, name, value):
    if value is None:
        with winreg.OpenKey(ROOT, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.DeleteValue(handle, name)
    else:
        data, kind = value
        with winreg.CreateKeyEx(ROOT, key, 0, winreg.KEY_SET_VALUE) as handle:
            winreg.SetValueEx(handle, name, 0, kind, data)


def _prune_empty_keys():
    # Never delete whole subtrees or other handlers' values from shared keys.
    for key in (COMMAND, DOCUMENT + r"\shell\open", DOCUMENT + r"\shell",
                DOCUMENT + r"\DefaultIcon", DOCUMENT + r"\Application", DOCUMENT,
                CAPABILITIES + r"\FileAssociations", CAPABILITIES):
        try:
            with winreg.OpenKey(ROOT, key) as handle:
                if winreg.QueryInfoKey(handle)[:2] != (0, 0):
                    continue
            winreg.DeleteKey(ROOT, key)
        except FileNotFoundError:
            pass


def _notify():
    # SHCNE_ASSOCCHANGED invalidates Explorer's file association and icon caches.
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0, None, None)


def _update(add):
    entries = _entries()
    legacy = (REGISTERED, LEGACY_NAME)
    entries[legacy] = CAPABILITIES  # Only remove our old alias, never create it.
    before = {item: _read(*item) for item in entries}
    if add and before[REGISTERED, NAME] not in (None, (CAPABILITIES, winreg.REG_SZ)):
        raise OSError(f"另一程序已使用「{NAME}」这个名称，未更改其注册信息。")
    if not add and before[COMMAND, ""] not in (None, (open_command(), winreg.REG_SZ)):
        raise OSError(f"打开方式指向另一份 {NAME}，请在对应版本中移除。")
    changed = []
    try:
        for item, data in entries.items():
            value = (data, winreg.REG_SZ)
            if add and item != legacy:
                if before[item] == value:
                    continue
            elif before[item] == value:
                value = None
            else:
                continue
            _write(*item, value)
            changed.append(item)
    except OSError:
        for item in reversed(changed):
            _write(*item, before[item])
        raise
    if not add:
        _prune_empty_keys()
    if changed:
        _notify()


def register():
    if not (APP_ICON.is_file() and DOC_ICON.is_file()):
        raise OSError(f"缺少 {NAME} 图标，请检查程序文件是否完整。")
    _update(True)


def unregister():
    _update(False)


def _can_rename():
    """Only migrate the old packaged handler if it is ours and no other copy uses it."""
    if (_read(REGISTERED, LEGACY_NAME) != (CAPABILITIES, winreg.REG_SZ)
            or _read(CAPABILITIES, "ApplicationName") != (LEGACY_NAME, winreg.REG_SZ)
            or _read(CAPABILITIES + r"\FileAssociations", ".md") != (PROG_ID, winreg.REG_SZ)
            or _read(OPEN_WITH, PROG_ID) != ("", winreg.REG_SZ)):
        return False
    command = _read(COMMAND, "")
    if not command or command[1] != winreg.REG_SZ:
        return False
    if command[0].casefold() == open_command().casefold():
        return True
    match = re.fullmatch(r'"([^"]+\\墨页\.exe)" "%1"', command[0], re.IGNORECASE)
    if not match or not Path(match[1]).is_absolute():
        return False
    try:
        Path(match[1]).stat()
    except FileNotFoundError:
        return True
    return False


def first_run(settings):
    """Offer the portable app once. Never reclaim an explicitly removed registration."""
    if not getattr(sys, "frozen", False):
        return
    initialized = settings.contains(INITIALIZED)
    try:
        if _can_rename() or (not initialized and registration() == Registration.ABSENT):
            register()
    except OSError:
        # A read-only profile must not prevent opening a document. Settings allows retry.
        return
    if not initialized:
        settings.setValue(INITIALIZED, True)


def _query(kind):
    query = ctypes.windll.shlwapi.AssocQueryStringW
    query.argtypes = (wintypes.DWORD, ctypes.c_int, wintypes.LPCWSTR, wintypes.LPCWSTR,
                      wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    size = wintypes.DWORD(32768)
    result = ctypes.create_unicode_buffer(size.value)
    if query(0, kind, ".md", None, result, ctypes.byref(size)) == 0:
        return result.value
    return ""


def is_default():
    # A moved portable copy can share a ProgID but still point to a different path.
    if _query(1).casefold() == open_command().casefold():  # ASSOCSTR_COMMAND
        return True
    # Users can also choose the executable directly in "Open with".
    if getattr(sys, "frozen", False):
        return Path(_query(2)) == Path(sys.executable)  # ASSOCSTR_EXECUTABLE
    return False


def open_defaults():
    uri = "ms-settings:defaultapps"
    if sys.getwindowsversion().build >= 22000 and registration() == Registration.CURRENT:
        uri += "?registeredAppUser=" + quote(NAME)
    os.startfile(uri)
