"""Window commands and their bindings. Keep defaults separate from saved overrides."""
from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QApplication

from branding import ABOUT_TITLE
from shortcut_hints import bind_hints
from table_view import COMMANDS


@dataclass(eq=False)
class Command:
    group: str
    name: str
    defaults: tuple[str, ...]
    action: QAction | None = None

    @property
    def path(self):
        return f"{self.group} / {self.name}"

    @property
    def setting(self):
        # A slash in a label (e.g. 行首 / 快捷菜单) is not a QSettings group.
        return "keymap/" + self.path.replace("%", "%25").replace("/", "%2F")

    @property
    def legacy(self):
        # The About action was customizable before the product was renamed.
        if self.group == "帮助" and self.name == ABOUT_TITLE:
            return "keymap/帮助 %2F 关于墨页"
        # Old versions keyed only the first shortcut of pre-bound actions by title.
        return "bindings/" + self.action.text() if self.action and self.defaults else None

    def keys(self):
        if not self.action:
            return self.defaults
        return tuple(key.toString() for key in self.action.shortcuts())


def _menu_commands(win):
    seen = set(win.actions())
    visited = set()

    def visit(menu, group, prefix=""):
        for action in menu.actions():
            if action.isSeparator() or not action.text() or action in visited:
                continue
            visited.add(action)
            name = prefix + action.text().removesuffix("…")
            if submenu := action.menu():
                if submenu != win.recent_menu:
                    yield from visit(submenu, group, name + " / ")
                continue
            if action not in seen:
                # Some commands were attached only to a menu.
                # A window association also works in focus mode and the compact menu.
                win.addAction(action)
                if menu.menuAction() in win.edit_actions:
                    win.edit_actions.append(action)
            yield Command(group, name, tuple(k.toString() for k in action.shortcuts()), action)

    for category in win.menus.actions():
        if category.menu() and not category.property("menuOnly"):
            yield from visit(category.menu(), category.text())


def _local_commands():
    # These gestures belong to the focused widget, not to the whole window.
    for label, key in [
        ("编辑区、版本面板 / 提交修改", "Ctrl+Enter"),
        ("编辑区 / 插入换行", "Shift+Enter"),
        ("编辑区 / 缩进", "Tab"), ("编辑区 / 取消缩进", "Shift+Tab"),
        ("查找栏 / 下一个匹配", "Enter"), ("查找栏 / 上一个匹配", "Shift+Enter"),
        ("页面树 / 打开页面", "Enter"), ("页面树 / 重命名", "F2"), ("页面树 / 删除", "Del"),
        ("表格 / 下一单元格", "Tab"), ("表格 / 上一单元格", "Shift+Tab"),
        ("表格 / 退出单元格编辑", "Esc"),
    ]:
        yield Command("局部操作", label, (key,))
    # Text controls also accept platform-specific alternatives, e.g. Shift+Ins.
    for label, standard in [("撤销", "Undo"), ("重做", "Redo"), ("剪切", "Cut"),
                            ("复制", "Copy"), ("粘贴", "Paste")]:
        aliases = QKeySequence.keyBindings(getattr(QKeySequence.StandardKey, standard))[1:]
        keys = tuple(seq.toString() for seq in aliases if "+" in seq.toString())
        if keys:
            yield Command("局部操作", "文本控件 / " + label + "（备用）", keys)
    arrows = str.maketrans({"↑": "Up", "↓": "Down", "←": "Left", "→": "Right"})
    for _, title, key in filter(None, COMMANDS):
        if key:
            yield Command("局部操作", "表格 / " + title, (key.translate(arrows),))


def _normalized(key):
    return key.replace("Return", "Enter").replace("Backtab", "Tab")


def problem(command, keys, pending):
    """Check aliases and prefixes of existing multi-stroke bindings as well."""
    for key in keys:
        seq = QKeySequence(key)
        if seq.isEmpty() or not seq.toString():
            return "无法识别该快捷键，请重新录入。"
        a = _normalized(key)
        for other, assigned in pending.items():
            if other == command or (not other.action and key in command.defaults):
                continue  # The table and tab history deliberately share Alt + Left / Right.
            for used in assigned:
                b = _normalized(used)
                if a == b or a.startswith(b + ", ") or b.startswith(a + ", "):
                    return f"{key} 已用于「{other.path}」。"
        first = seq[0]
        if not (first.keyboardModifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)
                or Qt.Key_F1 <= first.key() <= Qt.Key_F35):
            return "请使用 Ctrl、Alt 或 Win 组合键，或 F1–F12 功能键，以免影响文字输入。"
    return ""


class ShortcutMap:
    def __init__(self, window):
        self.settings = window.settings
        self.commands = list(_menu_commands(window)) + list(_local_commands())
        self.load()
        bind_hints(window)

    def load(self):
        for cmd in self.commands:
            if not cmd.action:
                continue
            keys = cmd.defaults
            if self.settings.contains(cmd.setting):
                value = self.settings.value(cmd.setting, "", type=str)
                keys = (value,) if value else ()  # An explicit empty value disables a default.
            elif cmd.legacy and (old := self.settings.value(cmd.legacy, "", type=str)):
                keys = (old,)
            if cmd.keys() != keys:
                cmd.action.setShortcuts([QKeySequence(k) for k in keys])

    def save(self, pending):
        for cmd, keys in pending.items():
            if not cmd.action or keys == cmd.keys():
                continue
            if cmd.legacy:
                self.settings.remove(cmd.legacy)
            if keys == cmd.defaults:
                self.settings.remove(cmd.setting)
            else:
                self.settings.setValue(cmd.setting, keys[0] if keys else "")
        self.settings.sync()
        self.load()
        # Explorer may have opened several windows in this process.
        for widget in QApplication.topLevelWidgets():
            other = getattr(widget, "keymap", None)
            if isinstance(other, ShortcutMap) and other is not self and (
                    other.settings.fileName() == self.settings.fileName()):
                other.load()
