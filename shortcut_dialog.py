"""A searchable two-column editor for the window's shortcut map."""
import re

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QHeaderView, QHBoxLayout, QKeySequenceEdit,
    QLabel, QLineEdit, QPushButton, QStyle, QStyledItemDelegate, QTreeWidget,
    QTreeWidgetItem, QVBoxLayout,
)

from icons import icon
from shortcuts import problem


def _display(keys):
    return "  /  ".join(keys) or "未设置"


class KeyCaps(QStyledItemDelegate):
    """Keep real, searchable key names in the model and paint the keycaps on demand."""

    def __init__(self, parent, dark):
        super().__init__(parent)
        self.paper, self.border, self.ink, self.muted = map(QColor, (
            ("#30393b", "#506063", "#e3edeb", "#9aadaa") if dark else
            ("#f8fafb", "#cbd6d5", "#304340", "#728580")))

    def paint(self, painter, option, index):
        text = index.data()
        if not text or text == "未设置" or len(text) > 30:
            return super().paint(painter, option, index)
        # Let the active theme draw the same selection and hover as the first column.
        self.initStyleOption(option, index)
        option.text = ""
        option.widget.style().drawControl(QStyle.CE_ItemViewItem, option, painter, option.widget)
        painter.save()
        try:
            painter.setClipRect(option.rect)
            painter.setRenderHint(QPainter.Antialiasing)
            font = option.font
            font.setPixelSize(13)
            painter.setFont(font)
            fm = painter.fontMetrics()
            x = option.rect.left() + 10
            y = option.rect.center().y() - 11
            for n, sequence in enumerate(text.split("  /  ")):
                if n:
                    painter.setPen(self.muted)
                    painter.drawText(QRectF(x, y, 20, 23), Qt.AlignCenter, "/")
                    x += 20
                for i, label in enumerate(re.split(r"\+(?!$)", sequence)):
                    if i:
                        painter.setPen(self.muted)
                        painter.drawText(QRectF(x, y, 16, 23), Qt.AlignCenter, "+")
                        x += 16
                    width = max(24, fm.horizontalAdvance(label) + 14)
                    rect = QRectF(x, y, width, 23)
                    painter.setBrush(self.paper)
                    painter.setPen(QPen(self.border, 1))
                    painter.drawRoundedRect(rect, 4, 4)
                    painter.setPen(self.ink)
                    painter.drawText(rect, Qt.AlignCenter, label)
                    x += width
        finally:
            painter.restore()


class Recorder(QKeySequenceEdit):
    cancelled = Signal()
    cleared = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setMaximumSequenceLength(1)
        self.setFinishingKeyCombinations([])  # Ctrl+Tab and Ctrl+Shift+Tab are assignable.
        self.findChild(QLineEdit).setPlaceholderText("请按下新的组合键…")
        self.setAccessibleName("录入快捷键")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.cancelled.emit()
        elif event.key() in (Qt.Key_Delete, Qt.Key_Backspace) and not event.modifiers():
            self.cleared.emit()
        else:
            super().keyPressEvent(event)


class ShortcutDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("自定义快捷键")
        self.setMinimumSize(620, 420)
        available = window.screen().availableGeometry()
        self.resize(min(820, available.width() - 48), min(690, available.height() - 80))
        self.keymap = window.keymap
        self.pending = {cmd: cmd.keys() for cmd in self.keymap.commands}
        self.items = {}
        self.groups = {}
        self.recorder = None
        self.collapsed = set()
        dark = window.dark
        accent, surface, border, muted, self.error = (
            ("#75cfba", "#293234", "#424f51", "#a6b5b4", "#ffad9e") if dark else
            ("#146f62", "#f3f7f6", "#dce6e4", "#637472", "#b43c30"))
        self.accent, self.muted = QColor(accent), QColor(muted)
        self.setStyleSheet(f"""
            QTreeWidget#bindings {{ border:1px solid {border}; border-radius:7px; }}
            #bindings::item {{ height:36px; padding:0 8px; border-radius:0; }}
            #bindings QHeaderView::section {{
                background:{surface}; border:none; border-bottom:1px solid {border};
                font-weight:bold; padding:9px 10px;
            }}
            #bindings QKeySequenceEdit QLineEdit {{ border:1px solid {accent}; padding:4px 8px; }}
            QLineEdit#searchKeys {{ padding:8px; border-radius:7px; }}
            QPushButton {{ padding:6px 13px; }}
            QPushButton#confirm {{ color:white; background:#16786c; border-color:#16786c; }}
            QPushButton#confirm:hover {{ background:#116559; }}
            QPushButton:disabled {{ color:{muted}; background:{surface}; border-color:{surface}; }}
            QCheckBox::indicator {{ width:15px; height:15px; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(14)
        self.search = QLineEdit()
        self.search.setObjectName("searchKeys")
        self.search.setClearButtonEnabled(True)
        self.search.addAction(icon("find", muted, 16), QLineEdit.LeadingPosition)
        self.search.setPlaceholderText("搜索功能名称或快捷键，例如 保存、Ctrl+S")
        self.search.setAccessibleName("搜索功能或快捷键")
        top.addWidget(self.search, 1)
        self.modified = QCheckBox("仅看已修改")
        top.addWidget(self.modified)
        self.expand = QPushButton("全部折叠")
        top.addWidget(self.expand)
        layout.addLayout(top)

        self.tree = tree = QTreeWidget()
        tree.setObjectName("bindings")
        tree.setHeaderLabels(["功能名称", "快捷键"])
        tree.header().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        tree.header().setStretchLastSection(False)
        tree.header().setSectionsMovable(False)
        tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        tree.header().setSectionResizeMode(1, QHeaderView.Fixed)
        tree.setColumnWidth(1, 294)
        tree.setSelectionBehavior(QAbstractItemView.SelectRows)
        tree.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        tree.setEditTriggers(QAbstractItemView.NoEditTriggers)
        tree.setExpandsOnDoubleClick(False)
        tree.setMouseTracking(True)
        tree.setIndentation(20)
        self.caps = KeyCaps(tree, dark)
        tree.setItemDelegateForColumn(1, self.caps)
        for cmd in self.pending:
            if cmd.group not in self.groups:
                root = QTreeWidgetItem(tree, [cmd.group])
                root.setFirstColumnSpanned(True)
                root.setData(0, Qt.UserRole + 1, cmd.group)
                font = root.font(0)
                font.setBold(True)
                root.setFont(0, font)
                root.setForeground(0, self.accent)
                root.setBackground(0, QColor(surface))
                self.groups[cmd.group] = root
            item = QTreeWidgetItem(self.groups[cmd.group], [cmd.name])
            item.setData(0, Qt.UserRole, cmd)
            self.items[cmd] = item
            self.update_item(cmd)
        for root in self.groups.values():
            root.setExpanded(True)
        layout.addWidget(tree, 1)
        self.empty = QLabel("没有匹配的功能", tree.viewport())
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.empty.hide()
        empty_layout = QVBoxLayout(tree.viewport())
        empty_layout.addWidget(self.empty)

        line = QHBoxLayout()
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        self.hint.setTextFormat(Qt.PlainText)
        self.hint.setWordWrap(True)
        line.addWidget(self.hint, 1)
        self.change = QPushButton("修改")
        self.clear = QPushButton("清除")
        self.reset = QPushButton("恢复此项")
        for button in (self.change, self.clear, self.reset):
            line.addWidget(button)
        layout.addLayout(line)

        footer = QHBoxLayout()
        self.reset_all = QPushButton("恢复全部默认")
        footer.addWidget(self.reset_all)
        footer.addStretch()
        self.cancel = QPushButton("取消")
        self.apply = QPushButton("应用")
        self.ok = QPushButton("确定")
        self.ok.setObjectName("confirm")
        for button in (self.cancel, self.apply, self.ok):
            button.setMinimumWidth(80)
            footer.addWidget(button)
        layout.addLayout(footer)
        for button in self.findChildren(QPushButton):
            button.setAutoDefault(False)

        self.search.textChanged.connect(self.filter)
        self.search.returnPressed.connect(self.focus_results)
        self.modified.toggled.connect(self.filter)
        self.expand.clicked.connect(self.toggle_groups)
        tree.itemExpanded.connect(self.expansion_changed)
        tree.itemCollapsed.connect(self.expansion_changed)
        tree.itemClicked.connect(self.click_item)
        tree.itemActivated.connect(self.activate)
        tree.currentItemChanged.connect(self.selection)
        self.change.clicked.connect(self.record)
        self.clear.clicked.connect(lambda: self.assign(self.selected(), ()))
        self.reset.clicked.connect(lambda: self.assign(self.selected(), self.selected().defaults))
        self.reset_all.clicked.connect(self.restore_all)
        self.cancel.clicked.connect(self.reject)
        self.apply.clicked.connect(self.save)
        self.ok.clicked.connect(self.accept)
        self.filter()
        self.search.setFocus()

    def update_item(self, cmd):
        item = self.items[cmd]
        keys = self.pending[cmd]
        item.setText(1, _display(keys))
        item.setForeground(0, self.accent if keys != cmd.defaults else QBrush())
        item.setForeground(1, self.muted)
        tip = (f"{cmd.path}\n当前快捷键：{_display(keys)}\n默认快捷键：{_display(cmd.defaults)}"
               if cmd.action else "此按键仅在对应控件中生效，不能修改。")
        for col in (0, 1):
            item.setToolTip(col, tip)

    def selected(self):
        item = self.tree.currentItem()
        if item and item.parent() and item.parent().isExpanded() and not item.isHidden():
            return item.data(0, Qt.UserRole)

    def selection(self):
        cmd = self.selected()
        editable = bool(cmd and cmd.action)
        self.change.setEnabled(editable)
        self.clear.setEnabled(editable and bool(self.pending[cmd]))
        self.reset.setEnabled(editable and self.pending[cmd] != cmd.defaults)
        self.apply.setEnabled(any(keys != c.keys() for c, keys in self.pending.items()))
        self.reset_all.setEnabled(any(keys != c.defaults for c, keys in self.pending.items()))
        self.hint.setStyleSheet("")
        if cmd and not editable:
            self.hint.setText("该按键仅在对应控件中生效，不能修改。")
        else:
            self.hint.setText("双击快捷键或选中功能后按 Enter 修改。")

    def filtering(self):
        return bool(self.search.text().strip() or self.modified.isChecked())

    def filter(self):
        query = "".join(self.search.text().casefold().split())
        sequence = QKeySequence(query).toString() if "+" in query else ""
        if sequence.endswith(("+Shift", "+Ctrl", "+Alt", "+Meta")):
            sequence = ""
        first = None
        tree = self.tree
        tree.setUpdatesEnabled(False)
        try:
            for cmd, item in self.items.items():
                text = (cmd.path + _display(self.pending[cmd])).casefold().replace(" ", "")
                matched = sequence in self.pending[cmd] if sequence else query in text
                if self.modified.isChecked() and self.pending[cmd] == cmd.defaults:
                    matched = False
                item.setHidden(not matched)
                if matched and first is None:
                    first = item
            for name, root in self.groups.items():
                count = sum(not root.child(i).isHidden() for i in range(root.childCount()))
                root.setHidden(not count)
                root.setText(0, f"{name}   ·   {count}" + ("    仅供查看" if name == "局部操作" else ""))
                root.setExpanded(self.filtering() or name not in self.collapsed)
            current = tree.currentItem()
            if self.filtering() and (not current or current.isHidden() or not current.parent()):
                tree.setCurrentItem(first)
            self.empty.setVisible(first is None)
            self.expand.setEnabled(first is not None)
            self.selection()
        finally:
            tree.setUpdatesEnabled(True)

    def expansion_changed(self, item):
        if item.parent():
            return
        if not self.filtering():
            name = item.data(0, Qt.UserRole + 1)
            if item.isExpanded():
                self.collapsed.discard(name)
            else:
                self.collapsed.add(name)
        expanded = any(r.isExpanded() and not r.isHidden() for r in self.groups.values())
        self.expand.setText("全部折叠" if expanded else "全部展开")
        if self.tree.updatesEnabled():
            self.selection()

    def toggle_groups(self):
        expand = not any(r.isExpanded() and not r.isHidden() for r in self.groups.values())
        for root in self.groups.values():
            if not root.isHidden():
                root.setExpanded(expand)

    def focus_results(self):
        self.tree.setFocus()
        if self.selected():
            self.tree.scrollToItem(self.tree.currentItem())

    def click_item(self, item, column):
        if not item.parent() and column == 0:
            item.setExpanded(not item.isExpanded())

    def activate(self, item, column):
        if item.parent():
            self.record()
        else:
            item.setExpanded(not item.isExpanded())

    def record(self):
        cmd = self.selected()
        if not cmd or not cmd.action or self.recorder:
            return
        item = self.items[cmd]
        self.tree.scrollToItem(item)
        edit = self.recorder = Recorder(self.tree)
        self.tree.setItemWidget(item, 1, edit)
        self.hint.setStyleSheet("")
        self.hint.setText("按下组合键，Esc 取消，Delete 清除。")

        def finish(keys=None):
            if self.recorder is not edit:
                return
            self.recorder = None
            if edit.hasFocus():
                self.tree.setFocus()
            edit.hide()
            self.tree.removeItemWidget(item, 1)
            if keys is None:
                self.selection()
            else:
                self.assign(cmd, keys)

        def captured():
            sequence = edit.keySequence()
            finish((sequence.toString(),) if not sequence.isEmpty() else None)

        edit.cancelled.connect(finish)
        edit.cleared.connect(lambda: finish(()))
        edit.editingFinished.connect(captured)
        edit.setFocus()

    def assign(self, cmd, keys):
        if not cmd or not cmd.action:
            return
        error = problem(cmd, keys, self.pending)
        if error:
            self.hint.setStyleSheet(f"color:{self.error}")
            self.hint.setText(error)
            return
        self.pending[cmd] = keys
        self.update_item(cmd)
        self.filter()

    def restore_all(self):
        for cmd in self.pending:
            self.pending[cmd] = cmd.defaults
            self.update_item(cmd)
        self.filter()

    def save(self):
        self.keymap.save(self.pending)
        self.selection()

    def accept(self):
        self.save()
        super().accept()
