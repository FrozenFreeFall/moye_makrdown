"""Inline literal search and replacement in the editable Markdown source."""
from bisect import bisect_left

from PySide6.QtCore import QRegularExpression, Qt, Signal
from PySide6.QtGui import QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QHBoxLayout, QLabel, QLineEdit, QPushButton, QTextEdit,
    QToolButton, QVBoxLayout, QWidget,
)


class FindBar(QWidget):
    closed = Signal()

    def __init__(self, editor: QTextEdit, parent=None):
        super().__init__(parent)
        self.setObjectName("findBar")
        self.editor = editor
        self._matches: list[tuple[int, int]] = []
        self.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 6, 12, 6)
        layout.setSpacing(5)
        row = QHBoxLayout()
        row.setSpacing(5)
        layout.addLayout(row)
        self.query = QLineEdit(placeholderText="查找")
        self.query.setClearButtonEnabled(True)
        row.addWidget(self.query, 1)
        self.count = QLabel()
        row.addWidget(self.count)

        def tool(text, hint, action=None):
            button = QToolButton()
            button.setText(text)
            button.setToolTip(hint)
            button.setAccessibleName(hint)
            if action:
                button.clicked.connect(action)
            else:
                button.setCheckable(True)
            row.addWidget(button)
            return button

        self.case = tool("Aa", "区分大小写")
        self.previous = tool("↑", "上一个 (Shift+Enter)", lambda: self._move(True))
        self.next = tool("↓", "下一个 (Enter)", lambda: self._move(False))
        self.toggle = tool("替换", "显示或隐藏替换栏 (Ctrl+H)")
        tool("×", "关闭 (Esc)", self.dismiss)

        self.replace_row = QWidget()
        layout.addWidget(self.replace_row)
        second = QHBoxLayout(self.replace_row)
        second.setContentsMargins(0, 0, 0, 0)
        second.setSpacing(5)
        self.replacement = QLineEdit(placeholderText="替换为")
        self.replace_button = QPushButton("替换")
        self.all_button = QPushButton("全部替换")
        second.addWidget(self.replacement, 1)
        second.addWidget(self.replace_button)
        second.addWidget(self.all_button)
        self.replace_row.hide()

        self.toggle.toggled.connect(self.replace_row.setVisible)
        self.query.textChanged.connect(self._search)
        self.case.toggled.connect(self._search)
        self.query.returnPressed.connect(self._enter)
        self.replacement.returnPressed.connect(self._enter)
        self.replace_button.clicked.connect(lambda: self._replace(False))
        self.all_button.clicked.connect(lambda: self._replace(True))
        self.editor.textChanged.connect(self._scan)
        self.editor.selectionChanged.connect(self._update_count)
        escape = QShortcut(Qt.Key.Key_Escape, self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(self.dismiss)

    def open_search(self, replace: bool = False):
        selected = self.editor.textCursor().selectedText()
        self.toggle.setChecked(replace)
        self.show()
        if selected and "\u2029" not in selected and len(selected) <= 4096:
            self.query.setText(selected)
        self._search()
        field = self.replacement if replace and self.query.text() else self.query
        field.setFocus()
        field.selectAll()

    def dismiss(self):
        self.hide()
        self.editor.setFocus()
        self.closed.emit()

    def reset(self):
        self.hide()
        self.query.clear()
        self.replacement.clear()
        self.toggle.setChecked(False)
        self.case.setChecked(False)
        self._matches.clear()

    def _scan(self):
        if self.isHidden():
            return
        self._matches.clear()
        if self.query.text():
            # Qt provides UTF-16 offsets directly usable by QTextCursor, even after emoji.
            pattern = QRegularExpression(QRegularExpression.escape(self.query.text()))
            if not self.case.isChecked():
                pattern.setPatternOptions(QRegularExpression.PatternOption.CaseInsensitiveOption)
            matches = pattern.globalMatch(self.editor.document().toRawText())
            while matches.hasNext():
                match = matches.next()
                self._matches.append((match.capturedStart(), match.capturedEnd()))
        self._update_count()

    def _search(self):
        self._scan()
        if self._matches and not self.isHidden():
            start = self.editor.textCursor().selectionStart()
            self._select(bisect_left(self._matches, (start,)))

    def _update_count(self):
        if self.isHidden():
            return
        cur = self.editor.textCursor()
        span = (cur.selectionStart(), cur.selectionEnd())
        total = len(self._matches)
        index = bisect_left(self._matches, span)
        exact = index < total and self._matches[index] == span
        self.count.setText(f"{index + 1 if exact else 0} / {total}" if self.query.text() else "")
        self.previous.setEnabled(bool(total))
        self.next.setEnabled(bool(total))
        writable = not self.editor.isReadOnly()
        self.replace_button.setEnabled(exact and writable)
        self.all_button.setEnabled(bool(total) and writable)

    def _select(self, index):
        start, end = self._matches[index % len(self._matches)]
        cur = self.editor.textCursor()
        cur.setPosition(start)
        cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.editor.setTextCursor(cur)
        self.editor.ensureCursorVisible()
        self._update_count()

    def _enter(self):
        self._move(bool(QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier))

    def _move(self, backward):
        if not self._matches:
            return
        cur = self.editor.textCursor()
        if backward:
            index = bisect_left(self._matches, (cur.selectionStart(),)) - 1
        else:
            index = bisect_left(self._matches, (cur.selectionEnd(),))
        self._select(index)

    def _replace(self, replace_all):
        if not self._matches or self.editor.isReadOnly():
            return
        cur = self.editor.textCursor()
        spans = self._matches.copy() if replace_all else [(cur.selectionStart(), cur.selectionEnd())]
        if not replace_all and spans[0] not in self._matches:
            return
        value = self.replacement.text()
        cur.beginEditBlock()
        for start, end in reversed(spans):
            cur.setPosition(start)
            cur.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cur.insertText(value)
        cur.endEditBlock()
        self.editor.setTextCursor(cur)
        if not replace_all:
            self._move(False)
        self._update_count()
