"""Connect the filesystem-backed page tree, editor and optional Git panel."""
from contextlib import contextmanager
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCursor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QInputDialog, QLabel, QMenu, QMessageBox,
    QSizePolicy, QToolButton, QTreeWidget, QTreeWidgetItem,
)

from page_store import PageStore
from storage import Document
from ui import column

MD_FILES = "Markdown 文稿 (*.md *.markdown *.mdown)"
ROLE = Qt.ItemDataRole.UserRole


def choose_parent(window, store, source):
    """Choose a logical page, including pages which do not yet have a folder."""
    dialog = QDialog(window)
    dialog.setWindowTitle(f"移动「{source.stem}」到")
    dialog.resize(370, 440)
    layout = column(dialog, (16, 16, 16, 16), 12)
    tree = QTreeWidget()
    tree.setHeaderHidden(True)
    root = QTreeWidgetItem(tree, [store.root.name or str(store.root)])
    root.setData(0, ROLE, store.root)

    def expand(item):
        if item.childCount():
            return
        try:
            for path in store.children(item.data(0, ROLE)):
                if path == source:
                    continue
                folder = path.is_dir()
                child = QTreeWidgetItem(item, [path.name if folder else path.stem])
                child.setData(0, ROLE, path)
                if folder or path.with_suffix("").is_dir():
                    child.setChildIndicatorPolicy(QTreeWidgetItem.ChildIndicatorPolicy.ShowIndicator)
        except (OSError, ValueError) as error:
            QMessageBox.warning(dialog, "无法读取页面", str(error))

    tree.itemExpanded.connect(expand)
    root.setExpanded(True)
    tree.setCurrentItem(root)
    layout.addWidget(tree)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText("移动到此处")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    accepted = dialog.exec()
    destination = tree.currentItem().data(0, ROLE) if accepted else None
    dialog.deleteLater()
    return destination


class Workspace(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.win = window
        self.settings = window.settings
        self.panel = window.sidebar.library
        self.git = window.sidebar.git
        self.store = None
        self.page_changes = None
        self.pending_assets = set()
        self.panel.action.connect(self.action)
        self.panel.tree.dropped.connect(self.move)
        self.git.settings = self.settings
        self.git.may_change = self.save_before_change
        self.git.current_document = self.current_document
        self.git.replace_text = self.replace_text
        self.git.statusChanged.connect(self.status)
        self.git.repoChanged.connect(self.refresh)
        self.git.cloned.connect(lambda path: self.action("switch", Path(path)))
        self.git.fileRequested.connect(window.open_file)
        window.sidebar.viewChanged.connect(self.view_changed)
        window.reader.pageRequested.connect(self.follow_link)
        self.panel.set_store(None, self.libraries())

    def current_document(self):
        return self.win.doc.path, self.win.editor.markdown(), self.win.dirty

    def replace_text(self, path, text):
        if path != self.win.doc.path:
            return False
        self.win.set_mode(1)
        cursor = self.win.editor.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        cursor.insertText(text)
        self.win.editor.setTextCursor(cursor)
        return True

    def save_before_change(self):
        return self.win.tabs.save_all(ask=True)

    def libraries(self):
        return [Path(p) for p in self.settings.value("libraries", [], type=list) if p]

    def restore_library(self, path):
        recent = self.settings.value("lastLibrary", "")
        if not recent:
            return
        try:
            root = Path(recent)
            if path:
                file = Path(path).resolve()
                root = next((p for p in self.libraries() if file.is_relative_to(p)), None)
            if root and root.is_dir():
                self.set_root(root, remember=False)
        except (OSError, ValueError):
            # A disconnected disk must not prevent starting the standalone editor.
            return

    def contains(self, path):
        return bool(self.store and path and path.is_relative_to(self.store.root))

    def set_root(self, root, *, remember=True):
        root = Path(root).resolve() if root else None
        if root and not root.is_dir():
            raise ValueError(f"找不到这个知识库，请检查目录是否已移动。\n{root}")
        if self.store and root == self.store.root:
            self.refresh()
            self.show(2)
            return
        if self.git.is_busy():
            raise ValueError("版本操作仍在进行，请稍后切换知识库。")
        if remember and not self.save_before_change():
            return
        if self.git.is_busy():
            raise ValueError("正在保存本次修改的版本，请完成后再切换知识库。")
        previous = self.contains(self.win.doc.path)
        self.store = PageStore(root) if root else None
        if remember:
            self.settings.setValue("lastLibrary", str(root or ""))
            if root:
                self.settings.sync()
                libraries = [root] + [p for p in self.libraries() if p != root][:14]
                self.settings.setValue("libraries", [str(p) for p in libraries])
        self.panel.set_store(self.store, self.libraries())
        if root:
            self.win.sidebar.set_folder(root, show=False)
            self.settings.setValue("folder", str(root))
        else:
            self.win.sidebar.clear_folder()
        self.win.git_status.setVisible(bool(root))
        self.git.set_root(root)
        if previous:
            self.win.tabs.open(Document(), replace_blank=False)
        elif root and self.win.doc.path is None and not self.win.dirty:
            self.win.load(Document())
        else:
            self.document_changed()
        if remember:
            self.show(2)

    def choose_library(self, new=False):
        root = QFileDialog.getExistingDirectory(
            self.win, "选择新知识库的存放位置" if new else "打开已有知识库目录", str(self.win.folder()))
        if not root:
            return
        path = Path(root)
        if new:
            name, ok = QInputDialog.getText(self.win, "新建知识库", "知识库名称")
            if not ok:
                return
            name = name.strip()
            if not name or name in (".", "..") or Path(name).name != name or "/" in name or "\\" in name:
                raise ValueError("请输入有效的知识库名称，不能包含路径。")
            path /= name
            if not self.save_before_change():
                return
            path.mkdir()
        self.set_root(path)

    def show(self, index):
        self.win.focus_mode = False
        self.win.sidebar_on = True
        if not self.win.sidebar.tabs[index].isChecked():
            self.win.sidebar.switch(index)
        self.win._layout_state()

    def view_changed(self, index):
        if index == 3:
            self.git.refresh()
        elif index == 2 and self.store:
            self.panel.refresh()

    def status(self, text):
        status = self.win.git_status
        status.setToolTip(text or "版本管理")
        status.setText(" " + status.fontMetrics().elidedText(
            text or "Git", Qt.TextElideMode.ElideRight, 160))
        self.win.update_label()

    def git_command(self, command):
        self.show(3)
        if command == "commit" and self.git.state and not self.git.description.text().strip():
            self.git.description.setFocus()
            return
        getattr(self.git, command)()

    def document_changed(self):
        path = self.win.doc.path
        self.panel.locate(path if self.contains(path) else None)
        crumbs = self.win.crumbs
        while crumbs.count():
            item = crumbs.takeAt(0)
            if item.widget():
                item.widget().hide()
                item.widget().deleteLater()
        if self.contains(path):
            items = [path]
            try:
                while (parent := self.store.parent(items[-1])) and parent != self.store.root:
                    items.append(parent)
            except (OSError, ValueError):
                pass
            items.append(self.store.root)
            items.reverse()
            for i, node in enumerate(items):
                if i == 1 and len(items) > 6:
                    extra = QToolButton()
                    extra.setText("…")
                    menu = QMenu(extra)
                    for hidden in items[1:-2]:
                        menu.addAction(hidden.name.replace("&", "&&"),
                                       lambda checked=False, p=hidden: self.browse(p))
                    extra.setMenu(menu)
                    extra.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
                    crumbs.addWidget(extra)
                if len(items) > 6 and 0 < i < len(items) - 2:
                    continue
                if i:
                    crumbs.addWidget(QLabel("›"))
                label = node.name if node.is_dir() else node.stem
                button = QToolButton()
                button.setToolTip(str(node))
                button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                button.setMinimumWidth(0)
                button.setText(button.fontMetrics().elidedText(
                    label or str(node), Qt.TextElideMode.ElideMiddle, 96).replace("&", "&&"))
                button.clicked.connect(lambda checked=False, p=node: self.browse(p))
                crumbs.addWidget(button)
            crumbs.addStretch()
        self.win.breadcrumbs.setVisible(bool(crumbs.count()) and not self.win.focus_mode)

    def browse(self, path):
        if path.is_file() and path != self.win.doc.path:
            self.win.open_file(path)
            return
        self.show(2)
        self.panel.select_mode("pages")
        if path == self.store.root:
            self.panel.tree.scrollToTop()
        else:
            self.panel.locate(path)
            if path.is_dir() and self.panel.tree.currentItem():
                self.panel.tree.currentItem().setExpanded(True)

    def follow_link(self, url):
        if not self.win.doc.path:
            return
        try:
            path = (self.win.base() / url.path()).resolve()
            root = self.store.root if self.contains(self.win.doc.path) else self.win.base()
            if (not path.is_relative_to(root) or any(p.startswith(".") for p in path.relative_to(root).parts)
                    or path.suffix.lower() not in (".md", ".markdown", ".mdown") or not path.is_file()):
                return
            if self.win.doc.path != path:
                self.win.open_file(path)
            if self.win.doc.path == path:
                self.win.set_mode(2)
                if url.hasFragment():
                    self.win.reader.scrollToAnchor(url.fragment())
        except (ValueError, OSError):
            return

    def saved(self, path):
        if self.contains(path):
            related = [p for p in self.pending_assets if p.is_relative_to(path.parent)
                       and p.name in self.win.doc.text and p.is_file()]
            if self.page_changes is not None:
                self.page_changes.update([path, *related])
            else:
                self.git.saved([path, *related])
            if path != self.panel.active or self.panel.mode != "pages" or self.panel.search.text():
                self.panel.refresh()
        self.pending_assets.clear()
        if path != self.panel.active:
            self.document_changed()

    def refresh(self):
        self.panel.refresh()
        path = self.win.doc.path
        if not self.contains(path) or self.win.dirty:
            return
        try:
            if not path.is_file():
                self.win.load(Document())
            else:
                current = Document.load(path)
                if current != self.win.doc:
                    self.win.load(current)
                else:
                    self.document_changed()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self.win, "无法重新载入文稿", str(error))

    @contextmanager
    def _page_change(self):
        # Submit a preceding Ctrl+S and the entire move as one set. Git must not
        # read a file while its page directory or incoming links are being moved.
        if self.git.is_busy() or self.page_changes is not None:
            raise ValueError("正在执行版本或页面操作，请稍后再试。")
        self.page_changes = set()
        try:
            yield
        finally:
            paths, self.page_changes = self.page_changes, None
            if paths:
                self.git.saved(sorted(paths))

    def _apply(self, change, *, open_target=False):
        self.win.tabs.reconcile(change)
        old = self.win.doc.path
        self.page_changes.update(change.changed | change.deleted)
        self.page_changes.update(src for src, dst in change.moved.items() if dst.is_file())
        if change.moved or change.deleted:
            paths = self.settings.value("recent", [], type=list)
            self.win.recent_paths = list(dict.fromkeys(
                str(change.moved.get(Path(p), p)) for p in paths if Path(p) not in change.deleted))
            self.settings.setValue("recent", self.win.recent_paths)
            self.win.refresh_recent()
        self.panel.select_mode("pages")
        if old in change.deleted:
            self.win.load(Document())
        elif old in change.moved or old in change.changed:
            self.win.load(Document.load(change.moved.get(old, old)))
            self.win.remember()
        if change.path:
            if open_target and change.path.is_file():
                self.win.open_file(change.path)
            self.panel.locate(self.win.doc.path if old in change.moved else change.path)
            if change.path.is_dir() and self.panel.tree.currentItem():
                self.panel.tree.currentItem().setExpanded(True)

    def move(self, source, parent, index):
        try:
            with self._page_change():
                if self.save_before_change():
                    self._apply(self.store.move(source, parent, None if index < 0 else index))
        except (ValueError, OSError) as error:
            QMessageBox.warning(self.win, "无法移动页面", str(error))

    def action(self, key, path=None):
        try:
            self._action(key, path)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self.win, "无法完成操作", str(error))

    def _action(self, key, path):
        if key == "open":
            if path != self.win.doc.path:
                self.win.open_file(path)
            return
        if key in ("newLibrary", "openLibrary"):
            return self.choose_library(key == "newLibrary")
        if key in ("switch", "closeLibrary"):
            return self.set_root(path)
        if key == "clone":
            return self.git_command("clone")
        if key == "refresh":
            self.refresh()
            self.git.refresh()
            return
        if key in ("references", "split", "merge", "bundle"):
            self.win.open_file(path)
            if self.win.doc.path == path:
                self.win.knowledge.run(getattr(self.win.knowledge, key))
            return
        if key in ("history", "diff"):
            if not self.contains(path):
                raise ValueError("请先打开知识库中的文稿。")
            return getattr(self.git, key)(path)
        if key in ("md", "html", "pdf"):
            return self.win.export(key, path)
        if key == "reveal":
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))
            return
        self.show(2)
        if not self.store:
            self.choose_library()
            if not self.store:
                return
        if key == "search":
            self.panel.search.setFocus()
            self.panel.search.selectAll()
            return
        if key == "favorite":
            self.store.toggle_favorite(path)
            self.panel.refresh()
            return
        if key == "move":
            target = choose_parent(self.win, self.store, path)
            if target:
                self.move(path, target, -1)
            return
        with self._page_change():
            self._edit(key, path)

    def _edit(self, key, path):
        if key == "child" and not self.contains(path):
            raise ValueError("请选择知识库中的父页面。")
        if key in ("new", "sibling", "child", "rename"):
            title = {"new": "新建页面", "sibling": "新建同级页面",
                     "child": "新建子页面", "rename": "重命名页面"}[key]
            default = (path.name if path.is_dir() else path.stem) if key == "rename" else ""
            name, ok = QInputDialog.getText(self.win, title, "页面名称", text=default)
            if not ok or not self.save_before_change():
                return
            if key == "rename":
                self._apply(self.store.rename(path, name))
            else:
                parent = self.store.parent(path) if key == "sibling" else path
                self._apply(self.store.create(name, parent), open_target=True)
        elif key == "copy":
            if self.save_before_change():
                self._apply(self.store.copy(path), open_target=True)
        elif key in ("import", "importDir"):
            if key == "import":
                files, _ = QFileDialog.getOpenFileNames(
                    self.win, "导入 Markdown 副本（可多选）", str(self.win.folder()), MD_FILES)
            else:
                files = [QFileDialog.getExistingDirectory(
                    self.win, "导入文件夹副本并保留层级", str(self.win.folder()))]
            if files and files[0] and self.save_before_change():
                self._apply(self.store.import_paths([Path(f) for f in files], path), open_target=True)
        elif key == "delete":
            if QMessageBox.question(self.win, "移到回收站",
                    f"将「{path.name}」和它的全部子页面及同名目录中的附件移到本地回收站？",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) == QMessageBox.Yes:
                if self.save_before_change():
                    self._apply(self.store.delete(path))
        elif key == "restore":
            if self.save_before_change():
                self._apply(self.store.restore(path), open_target=True)
