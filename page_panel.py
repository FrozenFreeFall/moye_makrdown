"""Page navigation, lazy hierarchy and keyboard / pointer actions."""
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QLabel, QLineEdit, QMenu, QPushButton, QToolButton,
    QTreeWidget, QTreeWidgetItem, QWidget,
)

from icons import icon
from ui import column, recolor, row, tool

PATH = Qt.ItemDataRole.UserRole
TRASH = PATH + 1
LOADED = PATH + 2


class PageTree(QTreeWidget):
    dropped = Signal(object, object, int)
    command = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setHeaderHidden(True)
        self.setIndentation(17)
        self.setUniformRowHeights(True)
        self.setMouseTracking(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setExpandsOnDoubleClick(False)
        self.hover = QWidget(self.viewport())
        self.hover.setObjectName("pageActions")
        bar = row(self.hover)
        self.add = tool("new", "新建子页面", lambda: self.request("child"), size=15)
        bar.addWidget(self.add)
        bar.addWidget(tool("more", "更多操作", lambda: self.request("menu"), size=17))
        self.hover.hide()
        self.hover_item = None

    def request(self, action):
        if self.hover_item:
            self.command.emit(action, self.hover_item)

    def clear(self):
        self.hover_item = None
        self.hover.hide()
        super().clear()

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        item = self.itemAt(event.position().toPoint())
        if not item or event.buttons():
            self.hover.hide()
            return
        self.hover_item = item
        self.add.setVisible(not item.data(0, TRASH))
        rect = self.visualItemRect(item)
        width = self.hover.sizeHint().width()
        self.hover.setGeometry(self.viewport().width() - width, rect.top(), width, rect.height())
        self.hover.show()

    def leaveEvent(self, event):
        self.hover.hide()
        super().leaveEvent(event)

    def scrollContentsBy(self, dx, dy):
        if hasattr(self, "hover"):
            self.hover.hide()
        super().scrollContentsBy(dx, dy)

    def keyPressEvent(self, event):
        action = {Qt.Key.Key_F2: "rename", Qt.Key.Key_Delete: "delete",
                  Qt.Key.Key_Return: "open", Qt.Key.Key_Enter: "open"}.get(event.key())
        item = self.currentItem()
        if item and action and (action == "open" or not item.data(0, TRASH)):
            self.command.emit(action, item)
        else:
            super().keyPressEvent(event)

    def dropEvent(self, event):
        # The store must finish the filesystem operation before the UI can move a row.
        # Do not let QTreeWidget remove the source a second time after the drag.
        event.ignore()
        source = self.currentItem()
        target = self.itemAt(event.position().toPoint())
        if event.source() is not self or not source or target is source:
            return
        position = self.dropIndicatorPosition()
        drop = QAbstractItemView.DropIndicatorPosition
        index = -1
        if target and position in (drop.AboveItem, drop.BelowItem):
            parent = target.parent() or self.invisibleRootItem()
            index = parent.indexOfChild(target) + int(position == drop.BelowItem)
            if 0 <= parent.indexOfChild(source) < index:
                index -= 1
            target = target.parent()
        self.dropped.emit(source.data(0, PATH), target.data(0, PATH) if target else None, index)


class _SearchSignals(QObject):
    finished = Signal(int, object)


class PagePanel(QFrame):
    action = Signal(str, object)

    def __init__(self):
        super().__init__()
        self.setObjectName("pagePanel")
        self.store = None
        self.active = None
        self.mode = "pages"
        self.recents = []
        self.generation = 0
        self.search_events = _SearchSignals()
        self.search_events.finished.connect(self._search_done)
        self.delay = QTimer(self, singleShot=True, interval=260)
        self.delay.timeout.connect(self._search)
        layout = column(self, (10, 0, 10, 0), 8)
        toolbar = QWidget()
        top = row(toolbar)
        self.name = tool("down", "切换或管理知识库", lambda: None, " 知识库", size=14)
        self.name.setObjectName("libraryName")
        self.name.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.menu = QMenu(self.name)
        self.name.setMenu(self.menu)
        top.addWidget(self.name)
        top.addStretch()
        self.reload = tool("refresh", "刷新页面  F5", lambda: self.action.emit("refresh", None), size=15)
        self.plus = tool("new", "在知识库根目录新建页面", lambda: self.action.emit("new", None))
        top.addWidget(self.reload)
        top.addWidget(self.plus)
        layout.addWidget(toolbar)

        self.welcome = QWidget()
        intro = column(self.welcome, (10, 26, 10, 4), 12)
        title = QLabel("本地知识库")
        title.setObjectName("brand")
        intro.addWidget(title)
        sub = QLabel("用文件夹管理页面与子页面，文稿仍以 Markdown 文件保存。")
        sub.setObjectName("muted")
        sub.setWordWrap(True)
        intro.addWidget(sub)
        intro.addSpacing(6)
        for key, caption in [("newLibrary", "新建知识库"), ("openLibrary", "打开已有目录…"),
                             ("clone", "从 Git 克隆…")]:
            button = QPushButton(caption)
            button.setObjectName(key)
            button.clicked.connect(lambda checked=False, k=key: self.action.emit(k, None))
            intro.addWidget(button)
        intro.addStretch()
        layout.addWidget(self.welcome, 1)

        self.search = QLineEdit()
        self.search.setClearButtonEnabled(True)
        self.search.setPlaceholderText("搜索标题和正文   Ctrl+Shift+F")
        self.search.textChanged.connect(self.refresh)
        layout.addWidget(self.search)
        self.filters = QWidget()
        self.filters.setObjectName("pageFilters")
        filters = row(self.filters)
        self.buttons = {}
        for key, art, caption in [("pages", "pages", "全部"), ("favorites", "star", "收藏"),
                                  ("recent", "history", "最近"), ("trash", "trash", "回收站")]:
            button = tool(art, caption, lambda k=key: self.select_mode(k), caption, True, 14)
            self.buttons[key] = button
            filters.addWidget(button)
        layout.addWidget(self.filters)
        self.empty = QLabel()
        self.empty.setObjectName("muted")
        self.empty.setWordWrap(True)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.empty)
        self.tree = PageTree()
        layout.addWidget(self.tree, 1)
        self.tree.itemClicked.connect(lambda item, _: self._request("open", item))
        self.tree.command.connect(self._request)
        self.tree.itemExpanded.connect(self._expand)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.set_store(None, [])

    def set_store(self, store, libraries):
        self.store = store
        self.active = None
        self.tree.clear()
        current = store.root if store else None
        self.name.setText(" " + (self.fontMetrics().elidedText(
            current.name or str(current), Qt.TextElideMode.ElideMiddle, 155) if current else "知识库"))
        self.name.setToolTip(str(current) if current else "切换或管理知识库")
        self.menu.clear()
        for key, text in [("newLibrary", "新建知识库…"), ("openLibrary", "打开知识库…"),
                          ("clone", "从 Git 克隆…")]:
            self.menu.addAction(text, lambda checked=False, k=key: self.action.emit(k, None))
        if libraries:
            self.menu.addSeparator()
        for root in libraries:
            act = self.menu.addAction(str(root).replace("&", "&&"))
            act.setCheckable(True)
            act.setChecked(root == current)
            act.triggered.connect(lambda checked=False, p=root: self.action.emit("switch", p))
        if current:
            self.menu.addSeparator()
            self.menu.addAction("关闭知识库", lambda: self.action.emit("closeLibrary", None))
        self.welcome.setVisible(not store)
        for widget in (self.search, self.filters, self.tree, self.reload, self.plus):
            widget.setVisible(bool(store))
        self.select_mode("pages")

    def select_mode(self, mode):
        self.mode = mode
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self.refresh()

    def _message(self, text=""):
        self.empty.setText(text)
        self.empty.setVisible(bool(text))

    def refresh(self, *_):
        self.generation += 1
        self.delay.stop()
        expanded = set()
        if self.tree.dragEnabled():
            def remember(parent):
                for n in range(parent.childCount()):
                    child = parent.child(n)
                    if child.isExpanded():
                        expanded.add(child.data(0, PATH))
                        remember(child)
            remember(self.tree.invisibleRootItem())
        self.tree.clear()
        self._message()
        if not self.store:
            return
        query = self.search.text().strip()
        for key, button in self.buttons.items():
            button.setChecked(key == self.mode and not query)
            recolor(button, bool(getattr(self.window(), "dark", False)))
        full = self.mode == "pages" and not query
        self.tree.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove if full
                                  else QAbstractItemView.DragDropMode.NoDragDrop)
        if query:
            self._message("正在搜索…")
            self.delay.start()
            return
        try:
            if full:
                self._populate(self.tree.invisibleRootItem(), None, expanded)
                self.locate(self.active)
            elif self.mode == "trash":
                for entry in self.store.trash_items():
                    item = self._add(entry.path, self.tree.invisibleRootItem(), flat=True)
                    item.setData(0, TRASH, entry.id)
                    item.setToolTip(0, f"{entry.path}\n删除时间  {entry.deleted_at}\n点击恢复")
            else:
                paths = self.store.favorites() if self.mode == "favorites" else [
                    Path(p) for p in self.recents if Path(p).is_relative_to(self.store.root)
                    and Path(p).is_file()]
                for path in paths:
                    self._add(path, self.tree.invisibleRootItem(), flat=True)
        except (OSError, ValueError) as error:
            self._message(f"无法读取页面\n{error}")
            return
        if not self.tree.topLevelItemCount():
            self._message({"pages": "点击右上角 ＋ 新建页面，或从文件菜单导入文稿",
                           "trash": "回收站为空", "recent": "还没有打开过本库的文稿",
                           "favorites": "右键点击页面即可收藏"}[self.mode])

    def _add(self, path, parent, flat=False):
        item = QTreeWidgetItem(parent)
        item.setData(0, PATH, path)
        folder = path.is_dir()
        title = path.name if folder else path.stem
        if flat and path.parent != self.store.root:
            title += "  ·  " + path.parent.relative_to(self.store.root).as_posix()
        item.setText(0, title)
        item.setToolTip(0, str(path))
        art = "star" if self.store.is_favorite(path) else ("open" if folder else "file")
        item.setIcon(0, icon(art, "#c3903e" if art == "star" else "#659489", 16))
        if not flat and (folder or path.with_suffix("").is_dir()):
            item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        return item

    def _populate(self, item, path, expanded=()):
        if path and item.data(0, LOADED):
            return
        nodes = self.store.children(path)
        item.setData(0, LOADED, True)
        for child in nodes:
            entry = self._add(child, item)
            if child in expanded:
                self._populate(entry, child, expanded)
                entry.setExpanded(True)
        item.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.DontShowIndicatorWhenChildless)

    def _expand(self, item):
        try:
            self._populate(item, item.data(0, PATH))
        except (OSError, ValueError) as error:
            self._message(str(error))

    def locate(self, path):
        self.active = path
        if not path:
            self.tree.clearSelection()
        if not path or not self.store or not self.tree.dragEnabled():
            return
        if not path.is_relative_to(self.store.root) or path == self.store.root:
            return
        parent = self.tree.invisibleRootItem()
        parts = path.relative_to(self.store.root).parts
        for level, part in enumerate(parts):
            def matches(row):
                candidate = row.data(0, PATH)
                if level == len(parts) - 1:
                    return candidate == path
                return (candidate.name if candidate.is_dir() else candidate.stem) == part
            item = next((parent.child(i) for i in range(parent.childCount())
                         if matches(parent.child(i))), None)
            if not item:
                return
            if item.data(0, PATH) == path:
                self.tree.setCurrentItem(item)
                self.tree.scrollToItem(item)
                return
            item.setExpanded(True)
            parent = item

    def _search(self):
        store, query = self.store, self.search.text().strip()
        signals, generation = self.search_events, self.generation

        def work():
            try:
                result = store.search(query)
            except (OSError, ValueError) as error:
                result = str(error)
            signals.finished.emit(generation, result)

        QThreadPool.globalInstance().start(QRunnable.create(work))

    def _search_done(self, generation, result):
        if generation != self.generation:
            return
        if isinstance(result, str):
            self._message(result)
            return
        self._message("" if result else "未找到匹配的页面")
        for path in result:
            self._add(path, self.tree.invisibleRootItem(), flat=True)

    def _request(self, action, item):
        if action == "menu":
            self._menu(self.tree.visualItemRect(item).center())
        elif item.data(0, TRASH):
            self.action.emit("restore", item.data(0, TRASH))
        elif action == "open" and item.data(0, PATH).is_dir():
            if self.tree.dragEnabled():
                item.setExpanded(not item.isExpanded())
            else:
                path = item.data(0, PATH)
                self.select_mode("pages")
                self.locate(path)
                if self.tree.currentItem():
                    self.tree.currentItem().setExpanded(True)
        else:
            self.action.emit(action, item.data(0, PATH))

    def _menu(self, point):
        item = self.tree.itemAt(point)
        path = item.data(0, PATH) if item else None
        menu = QMenu(self)
        if item and item.data(0, TRASH):
            menu.addAction("恢复页面", lambda: self._request("restore", item))
        else:
            def add(label, key):
                menu.addAction(label, lambda: self.action.emit(key, path))
            if path:
                add("新建同级页面…", "sibling")
                add("新建子页面…", "child")
            else:
                add("新建页面…", "new")
            add("导入 Markdown 文件…", "import")
            add("导入文件夹…", "importDir")
            if path:
                menu.addSeparator()
                add("取消收藏" if self.store.is_favorite(path) else "收藏", "favorite")
                add("重命名…\tF2", "rename")
                add("复制页面", "copy")
                add("移动到…", "move")
                if path.is_file():
                    menu.addSeparator()
                    add("引用与反向链接…", "references")
                    add("按标题拆分为子页面…", "split")
                    add("合并页面…", "merge")
                    add("导出图文包 ZIP…", "bundle")
                    menu.addSeparator()
                    add("版本历史…", "history")
                    add("查看修改…", "diff")
                    add("导出 Markdown…", "md")
                    add("导出 PDF…", "pdf")
                    add("导出 HTML…", "html")
                menu.addSeparator()
                add("打开所在目录", "reveal")
                add("移到回收站…\tDelete", "delete")
        menu.exec(self.tree.viewport().mapToGlobal(point))
        menu.deleteLater()
