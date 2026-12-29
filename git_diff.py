"""File history and aligned, read-only comparisons for local Markdown documents."""
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFontDatabase, QTextCursor, QTextFormat
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QSplitter, QTextEdit, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from storage import Document, _decode, _normalize, atomic_write


NAMES = {"A": "新增", "M": "修改", "D": "删除", "R": "重命名", "U": "冲突"}
ROLE = Qt.ItemDataRole.UserRole


@cache
def _workers():
    from concurrent.futures import ThreadPoolExecutor
    return ThreadPoolExecutor(max_workers=4, thread_name_prefix="moye-git")


def background(owner, operation, done, failed):
    """Never call Qt objects from a worker. Deleting owner drops the timer callback."""
    future = _workers().submit(operation)

    def check():
        if not future.done():
            QTimer.singleShot(40, owner, check)
            return
        try:
            result = future.result()
        except Exception as error:
            failed(str(error))
        else:
            done(result)

    QTimer.singleShot(20, owner, check)


def button(text, action, tip=""):
    control = QPushButton(text)
    control.setAutoDefault(False)
    control.clicked.connect(lambda: action())
    if tip:
        control.setToolTip(tip)
    return control


def label(text="", muted=False):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setMinimumWidth(0)
    if muted:
        widget.setObjectName("muted")
    return widget


def file_item(change):
    path = f"{change.old_path} → {change.path}" if change.old_path else change.path
    item = QListWidgetItem(f"{NAMES.get(change.status, change.status)}   {path}")
    item.setToolTip(path)
    item.setData(ROLE, change)
    return item


@dataclass(frozen=True)
class Hunk:
    row: int
    length: int
    a: int
    b: int
    c: int
    d: int

    def revert(self, left, right):
        old, new = left.splitlines(True), right.splitlines(True)
        return "".join(new[:self.c] + old[self.a:self.b] + new[self.d:])


def align(left, right):
    """Pad the shorter side of each edit. Keep source offsets for exact reverts."""
    from difflib import SequenceMatcher

    old, new = left.splitlines(True), right.splitlines(True)
    hunks, columns = [], [[], []]
    width = len(str(max(len(old), len(new))))
    for kind, a, b, c, d in SequenceMatcher(None, old, new).get_opcodes():
        count = max(b-a, d-c)
        if kind != "equal":
            hunks.append(Hunk(len(columns[0]), count, a, b, c, d))
        for side, (lines, start, stop) in enumerate(((old, a, b), (new, c, d))):
            for n in range(start, stop):
                line = lines[n]
                content = line[:-1] if line.endswith("\n") else line + "  ⟨无末尾换行⟩"
                columns[side].append(f"{n+1:>{width}}  │  {content}")
            columns[side].extend([""] * (count - stop + start))
    return ["\n".join(col) for col in columns], hunks


def _preview(data):
    if data is None:
        return ""
    if len(data) > 2 * 1024**2 or data.count(b"\n") > 20000:
        return None
    try:
        text = _normalize(_decode(data)[0])
    except UnicodeError:
        return None
    return None if "\0" in text else text


def _snapshot(path):
    return path.read_bytes() if path.is_file() else None


def _comparison(repo, path, previous, commit, base, draft):
    """Use each historical pathname, including both sides of a rename."""
    target = repo.root / repo.relative(path)
    disk = _snapshot(target)
    version = commit.hash if commit else "HEAD"
    source = (commit.path or path) if commit else path
    if commit and not previous and not base:
        previous = next((c.old_path for c in repo.changes_at(version) if c.path == source), "")
    revision = base.hash if base else (version + "^" if commit else version)
    old_path = (base.path if base else previous) or source
    original = repo.read_bytes(old_path, revision)
    latest = repo.read_bytes(source, version) if commit else disk
    left, right = _preview(original), _preview(latest) if draft is None else draft
    if left is None or right is None or len(right) > 2 * 1024**2 or right.count("\n") > 20000:
        return disk, latest, None, None, ["", ""], []
    columns, hunks = align(left, right)
    return disk, latest, left, right, columns, hunks


class DiffDialog(QDialog):
    def __init__(self, panel, path, previous="", commit=None, base=None, parent=None):
        super().__init__(parent or panel)
        self.panel, self.path, self.commit = panel, path, commit
        self.target = panel.repo.root / path
        self.setWindowTitle("版本对比 · " + path)
        self.resize(1020, 660)
        self.index = 0
        self.hunks = []
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        current, text, dirty = panel.tab_document(self.target)
        draft = text if not commit and current == self.target and dirty else None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.info = label("正在读取版本…")
        bar.addWidget(self.info, 1)
        self.back = button("上一处", lambda: self.jump(-1))
        self.next = button("下一处", lambda: self.jump(1))
        self.undo = button("撤销此段", self.revert)
        for b in (self.back, self.next, self.undo):
            b.setEnabled(False)
            bar.addWidget(b)
        self.undo.setVisible(not commit)
        split = QSplitter()
        layout.addWidget(split, 1)
        self.views = []
        left = base.hash[:9] if base else ("上一个版本" if commit else "上次提交 · HEAD")
        right = commit.hash[:9] if commit else ("当前编辑 · 未保存" if draft is not None else "本地文件")
        for name in (left + "  ·  删除", right + "  ·  新增"):
            pane = QWidget()
            body = QVBoxLayout(pane)
            body.setContentsMargins(0, 0, 0, 0)
            body.addWidget(label(name, True))
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
            font = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
            font.setFamilies(["Cascadia Mono", "Consolas", "Microsoft YaHei UI", font.family()])
            font.setPixelSize(15)
            view.setFont(font)
            view.setCenterOnScroll(True)
            view.cursorPositionChanged.connect(lambda v=view: self.at_cursor(v))
            body.addWidget(view)
            self.views.append(view)
            split.addWidget(pane)
        a, b = [v.verticalScrollBar() for v in self.views]
        a.valueChanged.connect(b.setValue)
        b.valueChanged.connect(a.setValue)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.restore = button("恢复此版本", self.restore_file)
        self.copy = button("另存为…", self.save_as)
        for control in (self.restore, self.copy):
            control.setVisible(bool(commit))
            control.setEnabled(False)
            bottom.addWidget(control)
        bottom.addStretch()
        bottom.addWidget(button("关闭", self.accept))
        repo = panel.repo
        background(self, lambda: _comparison(repo, path, previous, commit, base, draft),
                   self.loaded, self.error)

    def error(self, error):
        self.info.setText("未能完成操作")
        QMessageBox.warning(self, "版本对比", error)

    def loaded(self, result):
        self.disk, self.latest, self.left, self.right, columns, hunks = result
        self.restore.setEnabled(self.latest is not None)
        self.copy.setEnabled(self.latest is not None)
        dark = bool(getattr(self.panel.window(), "dark", False))
        colors = ("#553339", "#22493c") if dark else ("#ffe4e3", "#d9f5e7")
        for side, view in enumerate(self.views):
            view.setPlainText(columns[side])
            highlights = []
            for hunk in hunks:
                count = hunk.d - hunk.c if side else hunk.b - hunk.a
                for line in range(hunk.row, hunk.row + count):
                    mark = QTextEdit.ExtraSelection()
                    mark.cursor = QTextCursor(view.document().findBlockByNumber(line))
                    mark.format.setBackground(QColor(colors[side]))
                    mark.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                    highlights.append(mark)
            view.setExtraSelections(highlights)
        if self.left is None:
            self.info.setText("二进制文件或较大文稿不显示行对比")
            return
        self.hunks = hunks
        if not hunks:
            self.info.setText("两个版本的文本内容相同")
            return
        self.undo.setEnabled(self.disk is not None)
        self.back.setEnabled(len(hunks) > 1)
        self.next.setEnabled(len(hunks) > 1)
        self.jump(0)

    def at_cursor(self, view):
        line = view.textCursor().blockNumber()
        for n, h in enumerate(self.hunks):
            if h.row <= line < h.row + h.length:
                self.index = n
                self.undo.setEnabled(self.disk is not None)
                self.info.setText(f"第 {n+1} / {len(self.hunks)} 处变化   ·   +{h.d-h.c}  −{h.b-h.a}")
                return
        if self.hunks:
            self.undo.setEnabled(False)
            self.info.setText("点击变化的行，或使用上一处和下一处定位。")

    def jump(self, step):
        self.index = (self.index + step) % len(self.hunks)
        line = self.hunks[self.index].row
        for view in self.views:
            view.setTextCursor(QTextCursor(view.document().findBlockByNumber(line)))
            view.centerCursor()
        self.at_cursor(self.views[0])

    def revert(self):
        new = self.hunks[self.index].revert(self.left, self.right)
        current, text, _ = self.panel.tab_document(self.target, activate=True)
        if current == self.target and self.panel.replace_text:
            if text != self.right or not self.panel.replace_text(current, new):
                self.error("文稿已经变化，请重新对比。")
                return
        else:
            if QMessageBox.question(self, "撤销此段", "将此处修改还原到上次提交并保存到磁盘？",
                                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                doc = Document.load(self.target)
                if doc.text != self.right or _snapshot(self.target) != self.disk:
                    raise ValueError("文件已变化，请重新对比。")
                doc.save(self.target, new)
            except (OSError, ValueError) as exc:
                self.error(str(exc))
                return
            self.panel.changed()
        self.accept()

    def save_as(self):
        path, _ = QFileDialog.getSaveFileName(self, "版本另存为", str(
            self.target.with_name(f"{self.target.stem}-{self.commit.hash[:8]}{self.target.suffix}")))
        if not path:
            return
        try:
            dest = Path(path).resolve()
            if dest == self.target or any(p.casefold() in (".git", ".moye") for p in dest.parts):
                raise ValueError("请选择原文稿和 Git 管理目录以外的位置。")
            atomic_write(dest, self.latest)
            self.panel.changed()
        except (OSError, ValueError) as error:
            self.error(str(error))

    def restore_file(self):
        if QMessageBox.question(
                self, "恢复历史版本", f"确定用 {self.commit.hash[:9]} 的内容替换「{self.path}」？\n"
                "已提交的历史版本会保留，未提交的修改将被覆盖。",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        if not self.panel.guard():
            return
        repo, target, saved = self.panel.repo, self.target, self.disk
        path, version = self.path, self.commit

        def restore():
            if _snapshot(target) != saved:
                raise ValueError("文件已变化，请重新对比。")
            repo.restore(path, version.hash, version.path or path)

        panel = self.panel
        self.accept()
        panel.run("正在恢复文稿…", restore, lambda _: panel.changed())


class HistoryDialog(QDialog):
    def __init__(self, panel, path=None):
        super().__init__(panel)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowTitle("版本记录 · " + (path or "整个知识库"))
        self.resize(860, 600)
        self.panel, self.path = panel, path
        self.limit = 100
        self.selection = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        self.info = label("正在读取提交记录…", True)
        layout.addWidget(self.info)
        self.list = QTreeWidget()
        self.list.setRootIsDecorated(False)
        self.list.setHeaderLabels(["提交说明", "作者", "时间", "增减行数", "版本"])
        self.list.header().setStretchLastSection(False)
        self.list.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.list.setColumnWidth(2, 168)
        self.list.setAlternatingRowColors(False)
        self.list.setStyleSheet("QHeaderView::section { background: #e7efec; color:#344c48; "
                                "border:none; padding:6px; } QTreeWidget::item { padding:5px; }"
                                if not getattr(panel.window(), "dark", False) else
                                "QHeaderView::section { background:#303d40; color:#dce3e4; "
                                "border:none; padding:6px; } QTreeWidget::item { padding:5px; }")
        if path:
            self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
            self.list.itemDoubleClicked.connect(lambda: self.compare())
        self.list.itemSelectionChanged.connect(self.selected)
        layout.addWidget(self.list, 3)
        self.files = QListWidget()
        self.files.itemDoubleClicked.connect(lambda: self.compare())
        self.files.currentItemChanged.connect(lambda: self.compare_button.setEnabled(bool(self.files.currentItem())))
        self.files.setVisible(not path)
        layout.addWidget(self.files, 2)
        bar = QHBoxLayout()
        layout.addLayout(bar)
        self.more = button("加载更多", self.fetch)
        self.compare_button = button("查看变化", self.compare)
        self.compare_button.setEnabled(False)
        bar.addWidget(self.more)
        bar.addStretch()
        bar.addWidget(self.compare_button)
        bar.addWidget(button("关闭", self.accept))
        self.fetch()

    def fetch(self):
        self.more.setEnabled(False)
        repo, path, limit = self.panel.repo, self.path, self.limit
        background(self, lambda: repo.history(path, limit), self.loaded, self.error)

    def error(self, error):
        self.info.setText("无法读取版本记录")
        QMessageBox.warning(self, "版本记录", error)

    def loaded(self, commits):
        self.list.clear()
        self.more.setVisible(len(commits) == self.limit)
        self.more.setEnabled(True)
        self.limit += 100
        self.info.setText("还没有提交记录" if not commits else
                          ("选择一次提交查看变化，按住 Ctrl 选择两个版本进行对比。" if self.path else
                           "选择提交，再双击下方文稿查看具体改动。"))
        for record in commits:
            item = QTreeWidgetItem([record.message, record.author, record.date[:16].replace("T", " "),
                                    f"+{record.added}  −{record.deleted}", record.hash[:9]])
            item.setData(0, ROLE, record)
            item.setToolTip(0, record.message)
            item.setToolTip(4, record.hash)
            self.list.addTopLevelItem(item)
        if commits:
            self.list.setCurrentItem(self.list.topLevelItem(0))

    def selected(self):
        items = self.list.selectedItems()
        self.selection += 1
        generation = self.selection
        if self.path:
            self.compare_button.setEnabled(1 <= len(items) <= 2)
            self.compare_button.setText("对比所选版本" if len(items) == 2 else "查看变化")
            return
        self.files.clear()
        self.compare_button.setEnabled(False)
        if not items:
            return
        repo, revision = self.panel.repo, items[0].data(0, ROLE).hash

        def received(changes):
            if generation != self.selection:
                return
            for change in changes:
                self.files.addItem(file_item(change))
            if changes:
                self.files.setCurrentRow(0)
        background(self, lambda: repo.changes_at(revision), received, self.error)

    def compare(self):
        items = sorted(self.list.selectedItems(), key=self.list.indexOfTopLevelItem)
        if not 1 <= len(items) <= 2 or not self.compare_button.isEnabled():
            return
        chosen = items[0].data(0, ROLE)
        base = items[1].data(0, ROLE) if len(items) == 2 else None
        entry = self.files.currentItem().data(ROLE) if not self.path else None
        DiffDialog(self.panel, self.path or entry.path, entry.old_path if entry else "",
                   chosen, base, self).exec()
