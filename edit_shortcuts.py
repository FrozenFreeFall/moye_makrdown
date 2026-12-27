"""Route editable standard shortcuts to the focused text control."""
from functools import partial

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QLineEdit, QPlainTextEdit, QTextEdit


TEXT_FIELDS = (QLineEdit, QPlainTextEdit, QTextEdit)


class EditShortcuts(QObject):
    def __init__(self, window, command):
        super().__init__(window)
        self.defaults = {}
        self.overrides = set()
        for label, key, method in [
            ("撤销", "Ctrl+Z", "undo"), ("重做", "Ctrl+Y", "redo"),
            ("剪切", "Ctrl+X", "cut"), ("复制", "Ctrl+C", "copy"),
            ("粘贴", "Ctrl+V", "paste"), ("全选", "Ctrl+A", "selectAll"),
        ]:
            action = command(label, key, partial(self.invoke, method))
            self.defaults[action] = action.shortcut()
            action.changed.connect(self.refresh)
        QApplication.instance().focusChanged.connect(self.focus_changed)

    def refresh(self):
        # Leave unchanged native combinations to Qt, including cursor/IME handling.
        self.overrides = {
            seq[0].toCombined()
            for action, default in self.defaults.items() if action.shortcuts() != [default]
            for seq in (default, *action.shortcuts()) if not seq.isEmpty()
        }

    def focus_changed(self, old, new):
        if isinstance(old, TEXT_FIELDS) and old.window() == self.parent():
            old.removeEventFilter(self)
        if isinstance(new, TEXT_FIELDS) and new.window() == self.parent():
            new.installEventFilter(self)

    def eventFilter(self, obj, event):
        if (self.overrides and event.type() in (QEvent.ShortcutOverride, QEvent.KeyPress)
                and event.keyCombination().toCombined() in self.overrides):
            # Decline the widget override so a reassigned QAction can run.
            # An unmatched key press must not run the old built-in shortcut.
            event.setAccepted(event.type() == QEvent.KeyPress)
            return True
        return False

    def invoke(self, method):
        win = self.parent()
        target = win.focusWidget() or win.pages.currentWidget()
        if not isinstance(target, TEXT_FIELDS):
            return
        grid = win.editor.tables.current
        if grid and target is grid.cell and method in ("undo", "redo"):
            target = win.editor  # The Markdown buffer owns the table history.
        if not target.isReadOnly() or method in ("copy", "selectAll"):
            getattr(target, method)()
