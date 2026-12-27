"""Browse and edit the window's shortcuts one menu category at a time."""
import re

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QKeySequence, QPainter, QPen
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QGraphicsOpacityEffect, QHeaderView,
    QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QPushButton, QStyle,
    QStyledItemDelegate, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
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


class BindingTree(QTreeWidget):
    pageRequested = Signal(int)

    def __init__(self):
        super().__init__()
        effect = QGraphicsOpacityEffect(self.viewport())
        effect.setOpacity(1)
        self.viewport().setGraphicsEffect(effect)
        self.fade = QPropertyAnimation(effect, b"opacity", self)
        self.fade.setDuration(150)
        self.fade.setStartValue(0.25)
        self.fade.setEndValue(1.0)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)
        self.last_step = 0

    def reveal(self, step):
        self.last_step = step
        self.fade.stop()
        self.fade.start()

    def wheelEvent(self, event):
        delta = event.pixelDelta()
        if delta.isNull():
            delta = event.angleDelta()
        bar = self.verticalScrollBar()
        step = 1 if delta.y() < 0 else -1
        edge = bar.maximum() if step > 0 else bar.minimum()
        if event.modifiers() or abs(delta.x()) >= abs(delta.y()) or bar.value() != edge:
            return super().wheelEvent(event)

        # A wheel tick that reaches the edge still belongs to the current page.
        # Ignore momentum and repeated ticks through a run of short pages.
        event.accept()
        if event.phase() == Qt.ScrollMomentum or (
                self.last_step == step and self.fade.state() == QPropertyAnimation.Running):
            return
        self.pageRequested.emit(step)


class ShortcutDialog(QDialog):
    def __init__(self, window):
        super().__init__(window)
        self.setWindowTitle("自定义快捷键")
        self.setMinimumSize(620, 420)
        available = window.screen().availableGeometry()
        self.resize(min(900, available.width() - 48), min(690, available.height() - 80))
        self.keymap = window.keymap
        self.pending = {cmd: cmd.keys() for cmd in self.keymap.commands}
        self.items = {}
        self.groups = {}
        self.recorder = None
        dark = window.dark
        accent, surface, border, muted, self.error = (
            ("#75cfba", "#293234", "#424f51", "#a6b5b4", "#ffad9e") if dark else
            ("#146f62", "#f3f7f6", "#dce6e4", "#637472", "#b43c30"))
        self.accent, self.muted = QColor(accent), QColor(muted)
        self.setStyleSheet(f"""
            QTreeWidget {{ border:1px solid {border}; border-radius:7px; }}
            QTreeWidget::item {{ height:36px; padding:0 8px; border-radius:0; }}
            #categories::item:selected {{ color:{accent}; font-weight:bold; }}
            QHeaderView::section {{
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
            QCheckBox::indicator:unchecked {{ border:1px solid {muted}; border-radius:3px; }}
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
        self.search.setPlaceholderText("搜索所有分类的功能或快捷键，例如 保存、Ctrl+S")
        self.search.setAccessibleName("搜索功能或快捷键")
        top.addWidget(self.search, 1)
        self.modified = QCheckBox("仅看已修改")
        top.addWidget(self.modified)
        layout.addLayout(top)

        body = QHBoxLayout()
        self.nav = QTreeWidget()
        self.nav.setObjectName("categories")
        self.nav.setAccessibleName("快捷键分类")
        self.nav.setFixedWidth(152)
        self.nav.setHeaderLabels(["分类", "数量"])
        self.nav.headerItem().setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
        self.tree = tree = BindingTree()
        tree.setObjectName("bindings")
        tree.setAccessibleName("快捷键列表")
        tree.setHeaderLabels(["功能名称", "快捷键"])
        for view in (self.nav, tree):
            view.header().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            view.header().setStretchLastSection(False)
            view.header().setSectionsMovable(False)
            view.header().setSectionResizeMode(QHeaderView.Stretch)
            view.setRootIsDecorated(False)
            view.setItemsExpandable(False)
            view.setSelectionBehavior(QAbstractItemView.SelectRows)
            view.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
            view.setEditTriggers(QAbstractItemView.NoEditTriggers)
            view.setMouseTracking(True)
            body.addWidget(view)
        self.nav.header().setSectionResizeMode(1, QHeaderView.Fixed)
        self.nav.setColumnWidth(1, 56)
        layout.addLayout(body, 1)
        self.caps = KeyCaps(tree, dark)
        tree.setItemDelegateForColumn(1, self.caps)
        for cmd in self.pending:
            if cmd.group not in self.groups:
                category = QTreeWidgetItem(self.nav, [cmd.group])
                category.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                category.setForeground(1, self.muted)
                self.groups[cmd.group] = QTreeWidgetItem(tree, [cmd.group])
            item = QTreeWidgetItem(self.groups[cmd.group], [cmd.name])
            item.setData(0, Qt.UserRole, cmd)
            self.items[cmd] = item
            self.update_item(cmd)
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
        self.nav.currentItemChanged.connect(self.show_page)
        tree.pageRequested.connect(self.turn_page)
        tree.itemActivated.connect(self.record)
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
               if cmd.action else f"{cmd.path}\n{_display(keys)}\n此按键仅在对应控件中生效，不能修改。")
        for col in (0, 1):
            item.setToolTip(col, tip)

    def selected(self):
        item = self.tree.currentItem()
        if item and not item.isHidden() and item.parent() == self.tree.itemFromIndex(self.tree.rootIndex()):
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
        if not cmd:
            self.hint.clear()
        elif not editable:
            self.hint.setText("该按键仅在对应控件中生效，不能修改。")
        else:
            self.hint.setText("双击或按 Enter 修改，滚至页首或页尾可翻页。")

    def filter(self):
        query = "".join(self.search.text().casefold().split())
        sequence = QKeySequence(query).toString() if "+" in query else ""
        if sequence.endswith(("+Shift", "+Ctrl", "+Alt", "+Meta")):
            sequence = ""
        counts = dict.fromkeys(self.groups, 0)
        for cmd, item in self.items.items():
            text = (cmd.path + _display(self.pending[cmd])).casefold().replace(" ", "")
            matched = sequence in self.pending[cmd] if sequence else query in text
            if self.modified.isChecked() and self.pending[cmd] == cmd.defaults:
                matched = False
            item.setHidden(not matched)
            if matched:
                counts[cmd.group] += 1

        current = self.nav.currentItem()
        first = None
        with QSignalBlocker(self.nav):
            for i, count in enumerate(counts.values()):
                category = self.nav.topLevelItem(i)
                category.setHidden(not count)
                category.setText(1, str(count))
                if count and first is None:
                    first = category
        self.empty.setVisible(first is None)
        self.show_page(current if current and not current.isHidden() else first)

    def turn_page(self, step):
        current = self.nav.currentItem()
        if not current or self.recorder:
            return
        target = self.nav.itemBelow(current) if step > 0 else self.nav.itemAbove(current)
        if target:
            self.show_page(target, step=step)

    def show_page(self, category, *, step=0):
        tree = self.tree
        if self.nav.currentItem() != category:
            with QSignalBlocker(self.nav):
                self.nav.setCurrentItem(category)
        if category is None:
            tree.setCurrentItem(None)
            self.selection()
            return

        self.nav.scrollToItem(category)
        root = self.groups[category.text(0)]
        index = tree.indexFromItem(root)
        changed = tree.rootIndex() != index
        if changed:
            if self.recorder:
                self.recorder.cancelled.emit()
            tree.setRootIndex(index)
        if changed or not self.selected():
            # Enter the previous page from below so scrolling up continues in order.
            rows = range(root.childCount())
            if step < 0:
                rows = reversed(rows)
            item = next(root.child(i) for i in rows if not root.child(i).isHidden())
            tree.setCurrentItem(item)
            if step < 0:
                tree.scrollToBottom()
            else:
                tree.scrollToTop()
        else:
            tree.scrollToItem(tree.currentItem())
        if changed and self.isVisible():
            tree.reveal(step)
        self.selection()

    def focus_results(self):
        self.tree.setFocus()
        if self.selected():
            self.tree.scrollToItem(self.tree.currentItem())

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
