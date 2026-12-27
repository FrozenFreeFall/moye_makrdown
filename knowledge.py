"""知识菜单：普通 Markdown 文件上的页面、任务、附件与图文包工具。"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, timedelta
from html import escape
from pathlib import Path
import re
import time
from urllib.parse import unquote
from zipfile import BadZipFile, LargeZipFile
from zlib import error as ZlibError

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QAction, QCursor, QDesktopServices, QIcon, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem,
    QMessageBox, QProgressDialog, QPushButton, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from knowledge_index import Index, frontmatter, inspect_page, markdown_link, set_properties
from knowledge_io import (
    archive_plan, duplicate_assets, make_archive, merge_pages, recycle_asset, rename_asset,
    split_pages, unpack_archive,
)
from knowledge_visuals import Picture
from page_store import EXTENSIONS, PageStore, _IMAGES, _safe_child
from render import _page_link, local_image
from storage import Document


class _Cancelled(Exception):
    pass


def _button(layout, label, fn):
    button = QPushButton(label)
    button.setAutoDefault(False)
    button.clicked.connect(lambda: fn())
    layout.addWidget(button)
    return button


class _Listing(QDialog):
    def __init__(self, win, title, columns, description=""):
        super().__init__(win)
        self.setWindowTitle(title)
        self.finished.connect(self.deleteLater)
        self.resize(860, 535)
        layout = QVBoxLayout(self)
        if description:
            label = QLabel(description)
            label.setWordWrap(True)
            label.setTextFormat(Qt.PlainText)
            layout.addWidget(label)
        self.filters = QHBoxLayout()
        layout.addLayout(self.filters)
        self.find = QLineEdit()
        self.find.setClearButtonEnabled(True)
        self.find.setPlaceholderText("输入关键词，空格分隔多个条件")
        self.filters.addWidget(self.find, 1)
        self.find.textChanged.connect(self.refresh)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(columns)
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.AscendingOrder)
        self.tree.setColumnWidth(0, 245)
        layout.addWidget(self.tree)
        self.actions = QHBoxLayout()
        layout.addLayout(self.actions)
        self.count = QLabel()
        self.actions.addWidget(self.count)
        self.actions.addStretch()
        self.layout_box = layout
        self.rows, self.criteria = [], []
        self.new_text = None
        self.snippets = {}
        self.grid = None
        self.command = ""
        self.tree.itemActivated.connect(lambda *_: self.choose(self.default))
        self.find.returnPressed.connect(lambda: self.choose(self.default))
        self.default = ""

    def row(self, labels, info, body=None):
        item = QTreeWidgetItem([str(x) for x in labels])
        for i, value in enumerate(labels):
            item.setToolTip(i, str(value))
        item.setData(0, Qt.UserRole, len(self.rows))
        self.tree.addTopLevelItem(item)
        searchable = " ".join(str(x) for x in labels).casefold()
        if body is not None:
            _, start = frontmatter(body)
            lines = [(n, line.strip(), line.casefold()) for n, line in enumerate(body.split("\n"))
                     if n >= start and line.strip()]
            self.snippets[len(self.rows)] = (len(labels)-1, lines)
            searchable += "\n" + body.casefold()
        self.rows.append((item, info, searchable))

    def create_option(self):
        self.new_text = ""
        _button(self.actions, "新建并引用…", self.create)

    def create(self):
        self.new_text = self.find.text().strip()
        self.command = "new"
        self.accept()

    def thumbnails(self):
        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setIconSize(QSize(145, 106))
        self.grid.setGridSize(QSize(188, 153))
        self.grid.setWordWrap(True)
        self.grid.setTextElideMode(Qt.ElideMiddle)
        self.grid.hide()
        self.layout_box.insertWidget(self.layout_box.indexOf(self.tree)+1, self.grid, 1)
        self.grid.itemActivated.connect(lambda *_: self.choose(self.default))
        self.toggle_grid = _button(self.filters, "图片网格", self.switch_grid)
        self.pending = []
        self.timer = QTimer(self, interval=18)
        self.timer.timeout.connect(self._load_thumbnails)
        self.finished.connect(self.timer.stop)
        for n, (_, path, _) in enumerate(self.rows):
            if path.suffix.lower() in _IMAGES:
                item = QListWidgetItem(path.name)
                item.setData(Qt.UserRole, n)
                item.setToolTip(str(path))
                self.grid.addItem(item)
                self.pending.append(item)
        self.pending.reverse()

    def _load_thumbnails(self):
        if self.grid.isHidden() or not self.pending:
            self.timer.stop()
            return
        item = self.pending.pop()
        _, path, _ = self.rows[item.data(Qt.UserRole)]
        image = local_image(path.name, path.parent, self.grid.iconSize())
        if image is not None:
            item.setIcon(QIcon(QPixmap.fromImage(image)))

    def switch_grid(self):
        show = self.grid.isHidden()
        self.grid.setVisible(show)
        self.tree.setVisible(not show)
        self.toggle_grid.setText("列表" if show else "图片网格")
        if show:
            self.timer.start()
        self.refresh()

    def criterion(self, label, options, check):
        combo = QComboBox()
        combo.addItem(label, "")
        for value in options:
            if value:
                combo.addItem(value, value)
        combo.currentIndexChanged.connect(self.refresh)
        self.filters.addWidget(combo)
        self.criteria.append((combo, check))
        return combo

    def action(self, label, command):
        if not self.default:
            self.default = command
        _button(self.actions, label, lambda: self.choose(command))

    def choose(self, command):
        if self.grid is not None and not self.grid.isHidden():
            item = self.grid.currentItem()
        else:
            item = self.tree.currentItem()
        if not item or item.isHidden():
            if self.new_text is not None and self.find.text().strip():
                self.create()
            return
        self.command = command
        self.line = (item.data(1, Qt.UserRole) or 0) if self.snippets else 0
        n = item.data(Qt.UserRole) if isinstance(item, QListWidgetItem) else item.data(0, Qt.UserRole)
        self.selected = self.rows[n][1]
        self.accept()

    def refresh(self, *_):
        terms = self.find.text().casefold().split()
        first = None
        count = 0
        for n, (item, info, text) in enumerate(self.rows):
            visible = all(term in text for term in terms) and all(
                not box.currentData() or check(info, box.currentData()) for box, check in self.criteria)
            item.setHidden(not visible)
            if visible:
                if n in self.snippets:
                    column, lines = self.snippets[n]
                    hit = next((entry for entry in lines if any(word in entry[2] for word in terms)), None)
                    line, source, folded = hit or (lines[0] if lines else (0, "", ""))
                    left = max(0, min((folded.index(w) for w in terms if w in folded), default=0) - 20)
                    snippet = ("…" if left else "") + source[left:left+130]
                    item.setText(column, f"第 {line+1} 行  {snippet}")
                    item.setToolTip(column, source[:400])
                    item.setData(1, Qt.UserRole, line)
                first = first or item
                count += 1
        current = self.tree.currentItem()
        if not current or current.isHidden():
            self.tree.setCurrentItem(first)
        if self.grid is not None and not self.grid.isHidden():
            count = 0
            first = None
            for n in range(self.grid.count()):
                thumb = self.grid.item(n)
                hidden = self.rows[thumb.data(Qt.UserRole)][0].isHidden()
                thumb.setHidden(hidden)
                if not hidden:
                    first = first or thumb
                    count += 1
            if not self.grid.currentItem() or self.grid.currentItem().isHidden():
                self.grid.setCurrentItem(first)
        self.count.setText(f"{count} 项" if count else "没有匹配项")

    def run(self):
        self.refresh()
        self.find.setFocus()
        return self.exec() == QDialog.Accepted


def _form(win, title, fields, hint=""):
    dialog = QDialog(win)
    dialog.finished.connect(dialog.deleteLater)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(410)
    layout = QFormLayout(dialog)
    if hint:
        label = QLabel(hint)
        label.setWordWrap(True)
        layout.addRow(label)
    inputs = {}
    for key, label, value, options in fields:
        if options:
            widget = QComboBox()
            widget.setEditable(True)
            widget.addItems(options)
            widget.setCurrentText(value)
        else:
            widget = QLineEdit(value)
        layout.addRow(label, widget)
        inputs[key] = widget
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    layout.addRow(buttons)
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    if dialog.exec() != QDialog.Accepted:
        raise _Cancelled
    return {k: (w.currentText() if isinstance(w, QComboBox) else w.text()).strip() for k, w in inputs.items()}


def _choose_pages(win, index, title, active, merge=False):
    dialog = QDialog(win)
    dialog.finished.connect(dialog.deleteLater)
    dialog.setWindowTitle(title)
    dialog.resize(590, 490)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("拖动调整合并顺序，结果保存到首篇旁边，原文保留。" if merge else
                            "选择页面。仅打包所选文稿及文中引用的本地图片和常用附件。"))
    buttons = QHBoxLayout()
    layout.addLayout(buttons)
    listing = QListWidget()
    if merge:
        listing.setDragDropMode(QAbstractItemView.InternalMove)
    layout.addWidget(listing)
    status = QLabel()
    layout.addWidget(status)
    bottom = QHBoxLayout()
    layout.addLayout(bottom)
    bottom.addStretch()
    _button(bottom, "取消", dialog.reject)
    confirm = _button(bottom, "继续", dialog.accept)
    def refresh():
        count = sum(listing.item(n).checkState() == Qt.Checked for n in range(listing.count()))
        status.setText(f"已选 {count} / {listing.count()} 页")
        confirm.setEnabled(count >= (2 if merge else 1))
    def select(scope):
        listing.blockSignals(True)
        for n in range(listing.count()):
            item = listing.item(n)
            path = item.data(Qt.UserRole)
            selected = (scope == "all" or (scope != "none" and active and
                        (path == active or (scope == "children" and path.is_relative_to(active.with_suffix(""))))))
            item.setCheckState(Qt.Checked if selected else Qt.Unchecked)
        listing.blockSignals(False)
        refresh()
    if active:
        _button(buttons, "当前页", lambda: select("one"))
        _button(buttons, "当前页和子页面", lambda: select("children"))
    _button(buttons, "全选", lambda: select("all"))
    _button(buttons, "清空", lambda: select("none"))
    buttons.addStretch()
    store = win.workspace.store
    if store and store.root == index.root:
        def ordered(parent=None):
            for node in store.children(parent):
                if node in index.pages:
                    yield node
                if node.is_dir() or node.with_suffix("").is_dir():
                    yield from ordered(node)
        pages = list(dict.fromkeys(ordered()))
        pages.extend(sorted(set(index.pages).difference(pages)))
    else:
        pages = sorted(index.pages)
    for path in pages:
        item = QListWidgetItem(index.relative(path))
        item.setData(Qt.UserRole, path)
        listing.addItem(item)
    listing.itemChanged.connect(refresh)
    select("children" if active else "none")
    if dialog.exec() != QDialog.Accepted:
        raise _Cancelled
    return [listing.item(n).data(Qt.UserRole) for n in range(listing.count())
            if listing.item(n).checkState() == Qt.Checked]


def _task_fields(task):
    due = re.search(r"(?:📅|@due|截止[:：]?)\s*(\d{4}-\d\d-\d\d)", task.label)
    priority = re.search(r"(?<!\S)!([高中低])(?=\s|$)", task.label)
    status = "已完成" if task.checked else "进行中" if "#进行中" in task.label.split() else "待办"
    return status, due[1] if due else "", priority[1] if priority else ""


class Knowledge(QObject):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.ws = win.workspace
        menu = win.menus.addMenu("知识")
        compact = win.compact_menu.menu()
        if compact and menu.menuAction() not in compact.actions():
            compact.addAction(menu.menuAction())
        for label, command in [
                ("插入页面链接…", self.link), ("引用与反向链接…", self.references),
                ("编辑文稿属性…", self.properties), ("标签与属性筛选…", self.catalog),
                ("全局任务…", self.tasks), ("任务看板…", self.board),
                ("", None),
                ("图片处理与标注…", self.picture), ("资源管理…", self.assets),
                ("检查知识库…", self.check),
                ("", None), ("按标题拆分为子页面…", self.split), ("合并页面…", self.merge),
                ("导出图文包 ZIP…", self.bundle), ("导入图文包 ZIP…", self.unpack)]:
            if not label:
                menu.addSeparator()
                continue
            action = QAction(label, win)
            if command == self.link:
                action.setShortcut("Ctrl+Alt+K")
            action.triggered.connect(lambda checked=False, fn=command: self.run(fn))
            menu.addAction(action)
            win.addAction(action)
        win.editor.installEventFilter(self)
        for reader in (win.reader, getattr(getattr(win, "tabs", None), "reader", None)):
            if reader:
                reader.highlighted.connect(lambda url, r=reader: self.preview(r, url))

    def preview(self, reader, url):
        if not isinstance(url, QUrl) or not _page_link(url):
            if getattr(self, "previewing", False):
                QToolTip.hideText()
                self.previewing = False
            return
        path = self.win.doc.path
        if not path or not self.ws.contains(path):
            return
        try:
            dest = (path.parent / url.path()).resolve()
            if not _safe_child(dest, self.ws.store.root) or not dest.is_file():
                return
            tab = self.win.tabs.find(dest)
            if tab:
                text = tab.text()
            elif dest.stat().st_size <= 2 * 1024**2:
                text = Document.load(dest).text
            else:
                text = "文稿较大，点击链接打开。"
            _, start = frontmatter(text)
            if url.hasFragment():
                page = inspect_page(dest, self.ws.store.root, text)
                start = next((h.line for h in page.headings if h.anchor == url.fragment()), start)
            body = "\n".join(text.split("\n")[start:]).strip()[:230]
            preview = escape(body or "空白页面").replace("\n", "<br>")
            QToolTip.showText(QCursor.pos(), f"<b>{escape(dest.name)}</b><br>{preview}", reader)
            self.previewing = True
        except (OSError, ValueError, RuntimeError):
            return

    def eventFilter(self, editor, event):
        if (event.type() == QEvent.KeyPress and event.text() == "[" and self.ws.contains(self.win.doc.path)
                and not editor.textCursor().hasSelection()):
            c = editor.textCursor()
            c.movePosition(QTextCursor.PreviousCharacter, QTextCursor.KeepAnchor)
            if c.selectedText() == "[" and not editor._code_opening():
                QTimer.singleShot(0, lambda: self.link(True))
        return False

    def run(self, fn):
        try:
            return fn()
        except _Cancelled:
            return
        except (ValueError, OSError, BadZipFile, LargeZipFile, RuntimeError, ZlibError, EOFError) as err:
            QMessageBox.warning(self.win, "未完成操作", str(err) or "文件已损坏或格式不受支持。")

    @contextmanager
    def progress(self, title):
        dialog = QProgressDialog(title, "取消", 0, 0, self.win)
        dialog.setWindowModality(Qt.WindowModal)
        dialog.setMinimumDuration(500)
        start = last = time.monotonic()
        def update(path):
            nonlocal last
            now = time.monotonic()
            if now - start > .5 and now - last > .1:
                last = now
                dialog.setLabelText(title + "\n" + path.name)
                dialog.show()
                QApplication.processEvents()
                if dialog.wasCanceled():
                    raise _Cancelled
        try:
            yield update
        finally:
            dialog.close()
            dialog.deleteLater()

    def store(self):
        if not self.ws.store:
            self.ws.choose_library()
        if not self.ws.store:
            raise _Cancelled
        return self.ws.store

    def current(self):
        path = self.win.doc.path
        if not self.ws.contains(path) or path.suffix.lower() not in EXTENSIONS:
            raise ValueError("请先打开知识库中的 Markdown 文稿。")
        return path

    def scan(self, store=None, *, contents=False, only=None):
        store = store or self.store()
        overrides = {}
        if hasattr(self.win, "tabs"):
            overrides = {t.doc.path: t.text() for t in self.win.tabs.ordered() if t.dirty and t.doc.path}
        with self.progress("正在读取知识库…") as update:
            return Index(store.root, self.win.doc.path, self.win.editor.markdown(), update, overrides,
                         contents=contents, only=only)

    def visit(self, path, line=0):
        if path != self.win.doc.path:
            self.win.open_file(path)
        if self.win.doc.path == path:
            if self.win.mode == 2:
                self.win.set_mode(0)
            self.win.editor.jump(line)

    def _insert(self, value):
        if self.win.mode == 2:
            self.win.set_mode(0)
        ed = self.win.editor
        target = ed.tables.current.cell if ed.tables.current else ed
        target.insertPlainText(value)
        target.setFocus()

    def link(self, typed=False):
        return self.run(lambda: self._link(typed))

    def _link(self, typed):
        path = self.current()
        cursor = self.win.editor.textCursor()
        if typed:
            cursor.movePosition(QTextCursor.PreviousCharacter, QTextCursor.KeepAnchor, 2)
            if cursor.selectedText() != "[[":
                return
        index = self.scan()
        dialog = _Listing(self.win, "插入页面链接", ["页面", "目标位置"],
                          "选择页面或具体标题，将插入可在其他编辑器打开的标准 Markdown 相对链接。")
        for page in index.pages.values():
            dialog.row([index.relative(page.path), "页面开头"], (page.path, None))
            for h in page.headings:
                dialog.row([index.relative(page.path), "  " * (h.level-1) + h.title], (page.path, h))
        dialog.action("插入链接", "link")
        dialog.create_option()
        if dialog.run():
            if dialog.command == "new":
                name, ok = QInputDialog.getText(self.win, "新建并引用", "新页面名称（与当前文稿同级）",
                                                 text=dialog.new_text)
                if not ok:
                    return
                with self.ws._page_change():
                    change = self.ws.store.create(name, self.ws.store.parent(path))
                    self.ws._apply(change)
                dest, heading = change.path, None
            else:
                dest, heading = dialog.selected
            if typed:
                self.win.editor.setTextCursor(cursor)
            label = "" if typed else cursor.selectedText().replace("\u2029", " ")
            self._insert(markdown_link(path, dest, label or (heading.title if heading else ""),
                                       heading.anchor if heading else ""))

    def references(self):
        path = self.current()
        index = self.scan()
        dialog = _Listing(self.win, "引用与反向链接 · " + path.stem,
                          ["页面", "方向", "原文行号", "目标"], "双击反向链接定位引用原文。")
        for src, ref in index.incoming[path]:
            dialog.row([index.relative(src), "引用了本页", ref.line+1, unquote(ref.raw)], (src, ref.line))
        if path in index.pages:
            for ref in index.pages[path].refs:
                if ref.target in index.pages:
                    page = index.pages[ref.target]
                    anchor = unquote(ref.raw.partition("#")[2])
                    line = next((h.line for h in page.headings if h.anchor == anchor), 0)
                    dialog.row([index.relative(ref.target), "本页引用", ref.line+1,
                                unquote(ref.raw)], (ref.target, line))
        dialog.action("跳转", "jump")
        if dialog.run():
            self.visit(*dialog.selected)

    def properties(self):
        win = self.win
        text = win.editor.markdown()
        props, _ = frontmatter(text)
        labels = {"tags": "标签", "status": "状态", "author": "作者", "date": "日期", "category": "分类"}
        fields = [(k, labels.get(k, k), props.get(k, ""),
                   ["", "草稿", "审核中", "待发布", "已发布", "归档"] if k == "status" else None)
                  for k in dict.fromkeys([*labels, *props])]
        values = _form(win, "文稿属性", fields, "标签用逗号分隔。属性保存到文稿顶部的 YAML 区域，支持在源码中添加其他字段。")
        changed = {k: val for k, val in values.items() if val != props.get(k, "")}
        if changed:
            self.ws.replace_text(win.doc.path, set_properties(text, changed))

    def catalog(self):
        index = self.scan(contents=True)
        dialog = _Listing(self.win, "标签与属性筛选", ["页面", "标签", "状态", "其他属性", "修改日期", "创建日期", "正文片段"],
                          "组合筛选标签、状态和时间，关键词同时检索属性及正文。双击定位到匹配行。")
        dialog.resize(1170, 570)
        for n, width in enumerate((178, 95, 74, 128, 97, 97, 305)):
            dialog.tree.setColumnWidth(n, width)
        dates = {}
        for page in index.pages.values():
            info = page.path.stat()
            modified = date.fromtimestamp(info.st_mtime)
            created = date.fromtimestamp(info.st_birthtime) if hasattr(info, "st_birthtime") else None
            dates[page.path] = (modified, created)
            meta = "   ".join(f"{k}={v}" for k, v in page.properties.items() if k not in ("tags", "status"))
            dialog.row([index.relative(page.path), " · ".join(sorted(page.tags)), page.properties.get("status", ""),
                        meta, modified.isoformat(), created.isoformat() if created else "—", ""],
                       page, index.contents[page.path])
        dialog.criterion("所有标签", sorted({t for p in index.pages.values() for t in p.tags}),
                         lambda p, t: t in p.tags)
        dialog.criterion("所有状态", sorted({p.properties.get("status", "") for p in index.pages.values()}),
                         lambda p, status: p.properties.get("status") == status)
        today = date.today()
        for n, label in enumerate(("修改", "创建")):
            spans = {f"今天{label}": 1, **{f"近 {days} 天{label}": days for days in (7, 30, 90)}}
            dialog.criterion(f"{label}时间", spans,
                             lambda p, s, col=n, options=spans: dates[p.path][col] is not None and
                             today-timedelta(days=options[s]-1) <= dates[p.path][col] <= today)
        dialog.action("打开页面", "open")
        dialog.action("编辑属性", "edit")
        if dialog.run():
            self.visit(dialog.selected.path, dialog.line)
            if dialog.command == "edit" and self.win.doc.path == dialog.selected.path:
                self.properties()

    def tasks(self):
        index = self.scan()
        dialog = _Listing(self.win, "全局任务", ["任务", "状态", "到期日", "优先级", "来源页面"],
                          "切换状态和编辑任务会更新原文，可继续编辑、撤销或保存。")
        for p in index.pages.values():
            for task in p.tasks:
                fields = _task_fields(task)
                dialog.row([task.label, *fields, index.relative(p.path)], (p.path, task, fields))
        dialog.criterion("全部状态", ["待办", "进行中", "已完成", "已逾期"],
                         lambda row, s: row[2][0] == s or (s == "已逾期" and not row[1].checked
                                                          and "" < row[2][1] < date.today().isoformat()))
        dialog.criterion("全部优先级", ["高", "中", "低"], lambda row, value: row[2][2] == value)
        dialog.action("定位原文", "jump")
        dialog.action("切换完成状态", "toggle")
        dialog.action("编辑任务", "edit")
        if dialog.run():
            self.task_action(dialog.selected, dialog.command)

    def board(self):
        index = self.scan()
        dialog = QDialog(self.win)
        dialog.finished.connect(dialog.deleteLater)
        dialog.resize(950, 530)
        dialog.setWindowTitle("任务看板")
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("双击任务编辑状态、截止日期和优先级。更改写入对应的文稿编辑区。"))
        columns = QHBoxLayout()
        layout.addLayout(columns)
        groups = {}
        def select(item):
            dialog.task = item.data(Qt.UserRole)
            dialog.accept()
        for status in ("待办", "进行中", "已完成"):
            column = QVBoxLayout()
            columns.addLayout(column)
            column.addWidget(QLabel(status))
            listing = QListWidget()
            listing.setWordWrap(True)
            listing.setSpacing(4)
            listing.itemActivated.connect(select)
            column.addWidget(listing)
            groups[status] = listing
        for page in index.pages.values():
            for task in page.tasks:
                fields = _task_fields(task)
                item = QListWidgetItem(task.label + "\n" + index.relative(page.path))
                item.setData(Qt.UserRole, (page.path, task, fields))
                item.setToolTip(task.original)
                groups[fields[0]].addItem(item)
        if dialog.exec():
            self.task_action(dialog.task, "edit")

    def task_action(self, info, command):
        path, task, fields = info
        self.visit(path, task.line)
        if self.win.doc.path != path or command == "jump":
            return
        text = self.win.editor.markdown()
        toggled = task.toggle(text)
        if command == "edit":
            state, deadline, priority = fields
            values = _form(self.win, "任务详情", [
                ("status", "状态", state, ["待办", "进行中", "已完成"]),
                ("due", "截止日期", deadline, None),
                ("priority", "优先级", priority, ["", "高", "中", "低"])],
                "日期格式 YYYY-MM-DD。使用 #进行中、📅 日期和 !高 等标记，清空即可移除。")
            if values["due"]:
                values["due"] = date.fromisoformat(values["due"]).isoformat()
            if values["status"] not in ("待办", "进行中", "已完成") or values["priority"] not in ("", "高", "中", "低"):
                raise ValueError("请选择列表中的状态和优先级。")
            result = toggled if (values["status"] == "已完成") != task.checked else text
            rows = result.split("\n")
            row = re.sub(r"(?:📅|@due|截止[:：]?)\s*\d{4}-\d\d-\d\d", "", rows[task.line])
            row = re.sub(r"(?<!\S)(?:![高中低]|#进行中)(?=\s|$)", "", row).rstrip()
            if values["status"] == "进行中":
                row += " #进行中"
            if values["due"]:
                row += " 📅 " + values["due"]
            if values["priority"]:
                row += " !" + values["priority"]
            rows[task.line] = row
            toggled = "\n".join(rows)
        self.ws.replace_text(path, toggled)
        self.visit(path, task.line)

    def picture(self, path=None):
        if not path:
            name = QFileDialog.getOpenFileName(self.win, "选择要处理的图片", str(self.win.folder()),
                                               "图片 (*.png *.jpg *.jpeg *.bmp *.webp *.gif)")[0]
            if not name:
                return
            path = Path(name)
        dialog = Picture(self.win, path)
        if dialog.exec() and dialog.output:
            if dialog.insert.isChecked():
                self.win.insert_image(dialog.output)
                if dialog.output.is_relative_to(self.win.base()):
                    self.ws.pending_assets.add(dialog.output)
            if self.ws.contains(dialog.output):
                self.ws.git.refresh()

    def assets(self):
        index = self.scan()
        with self.progress("正在核对同尺寸文件…") as update:
            duplicates = duplicate_assets(index, update)
        dialog = _Listing(self.win, "资源管理", ["附件", "体积", "引用数", "备注"],
                          "按内容识别重复文件。未发现引用的附件仍可能被外部程序使用，回收前请确认。")
        for path, size in index.assets.items():
            notes = []
            if not index.incoming[path]:
                notes.append("未发现引用")
            if path in duplicates:
                notes.append("重复组 · " + index.relative(duplicates[path]))
            dialog.row([index.relative(path), f"{size / 1024:.1f} KB", len(index.incoming[path]),
                        "   ".join(notes)], path)
        dialog.criterion("所有附件", ["图片", "未发现引用", "重复文件"], lambda p, filt:
                         p in duplicates if filt == "重复文件" else
                         p.suffix.lower() in _IMAGES if filt == "图片" else not index.incoming[p])
        dialog.thumbnails()
        dialog.action("查看引用", "refs")
        dialog.action("所在文件夹", "folder")
        dialog.action("插入", "insert")
        dialog.action("处理图片", "edit")
        dialog.action("重命名", "rename")
        dialog.action("回收", "remove")
        if not dialog.run():
            return
        path = dialog.selected
        if dialog.command == "folder":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
        elif dialog.command == "refs":
            links = _Listing(self.win, path.name, ["引用页面", "行号", "引用地址"])
            for src, ref in index.incoming[path]:
                links.row([index.relative(src), ref.line+1, unquote(ref.raw)], (src, ref.line))
            links.action("定位引用", "jump")
            if links.run():
                self.visit(*links.selected)
        elif dialog.command == "edit":
            self.picture(path)
        elif dialog.command == "insert":
            current = self.current()
            if path.suffix.lower() in _IMAGES:
                self.win.insert_image(path)
            else:
                self._insert(markdown_link(current, path, path.name))
        elif dialog.command == "rename":
            name, ok = QInputDialog.getText(self.win, "重命名并更新引用", "新文件名（不含扩展名）", text=path.stem)
            if ok and name != path.stem:
                self.change(lambda store: rename_asset(store, path, name))
                self.ws.refresh()
        elif dialog.command == "remove":
            if index.incoming[path]:
                raise ValueError("附件仍被文稿引用，不能回收。")
            if QMessageBox.question(self.win, "回收附件",
                    f"将「{path.name}」移到知识库回收站？可从页面侧栏恢复。未检查库外引用。",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                self.change(lambda store: recycle_asset(store, path))

    def check(self):
        index = self.scan()
        dialog = _Listing(self.win, "检查知识库", ["位置", "行号", "检查结果", "详情"],
                          f"已检查 {len(index.pages)} 个页面、{len(index.assets)} 个附件。仅检查本地引用，不访问网络。")
        for path, line, reason, details in index.problems():
            dialog.row([index.relative(path), line+1 if line is not None else "—", reason, details],
                       (path, line, reason))
        dialog.criterion("所有问题", sorted({row[1][2] for row in dialog.rows}), lambda info, reason: info[2] == reason)
        dialog.action("定位", "jump")
        if dialog.run():
            path, line, _ = dialog.selected
            if line is not None:
                self.visit(path, line)
            else:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def change(self, operation, reveal=False):
        store = self.store()
        with self.ws._page_change():
            if not self.ws.save_before_change():
                raise _Cancelled
            change = operation(store)
            self.ws._apply(change, open_target=reveal)
            return change

    def split(self):
        path = self.current()
        level, ok = QInputDialog.getInt(self.win, "拆分为子页面",
            "按几级标题拆分？原文和标题前的导言保留在父页面，子页另存。", 2, 1, 6)
        if ok:
            change = self.change(lambda store: split_pages(store, path, level), True)
            QMessageBox.information(self.win, "拆分完成", f"已创建 {len(change.paths)} 个子页面，原文已保留。")

    def merge(self):
        index = self.scan()
        active = self.win.doc.path if self.win.doc.path in index.pages else None
        paths = _choose_pages(self.win, index, "合并页面", active, True)
        title, ok = QInputDialog.getText(self.win, "合并页面", "新文稿名称（不合并各页顶部的属性）",
                                         text=paths[0].stem + " - 合集")
        if ok:
            self.change(lambda store: merge_pages(store, paths, title), True)

    def bundle(self):
        path = self.win.doc.path
        if path and path.suffix.lower() in EXTENSIONS and not self.ws.contains(path):
            store = PageStore(path.parent)
        else:
            store = self.store()
        if not self.ws.save_before_change():
            return
        index = self.scan(store, only=path if self.ws.store is not store else None)
        active = path if path in index.pages else None
        paths = _choose_pages(self.win, index, "导出图文包", active)
        files, issues = archive_plan(index, paths)
        if issues:
            warning = QMessageBox(self.win)
            warning.setWindowTitle("图文包检查")
            warning.setText(f"有 {len(issues)} 处引用可能无法离线使用。仍要继续导出吗？")
            warning.setDetailedText("\n".join(issues))
            warning.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
            warning.setDefaultButton(QMessageBox.No)
            if warning.exec() != QMessageBox.Yes:
                return
        default = paths[0].with_suffix(".zip")
        name = QFileDialog.getSaveFileName(self.win, "导出图文包", str(default), "图文包 (*.zip)")[0]
        if not name:
            return
        with self.progress("正在打包…") as update:
            make_archive(store.root, files, Path(name), update)
        QMessageBox.information(self.win, "导出完成",
            f"已打包 {len(paths)} 页、{len(files)-len(paths)} 个附件。\n{name}")

    def unpack(self):
        self.store()
        name = QFileDialog.getOpenFileName(self.win, "导入图文包到独立目录", str(self.win.folder()),
                                           "图文包 (*.zip)")[0]
        if not name:
            return
        with self.progress("正在检查并解压…") as update:
            change = self.change(lambda store: unpack_archive(store, name, update), True)
        QMessageBox.information(self.win, "导入完成", f"已导入 {len(change.paths)} 个页面，原文件保留。")


def install(win):
    return Knowledge(win)
