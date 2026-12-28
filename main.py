"""Markleaf · local Markdown editor."""
from pathlib import Path
import sys
from uuid import uuid4

from PySide6.QtCore import (
    QLibraryInfo, QLockFile, QSettings, QStandardPaths, Qt, QTimer, QTranslator,
)
from PySide6.QtGui import QFont, QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from branding import APP_NAME, APP_VERSION
from guide import GUIDE, GUIDE_NAME
from instances import route_launch
from render import export_html, export_pdf
from startup_dialog import single_instance_enabled
from storage import Document, ExternalChangeError, atomic_write, read_draft, write_draft
from window import Window
from workspace import Workspace
from documents import Tabs
from snapshots import History
from desk_tools import DeskTools
from html_menu import HtmlMenu
from shortcuts import ShortcutMap
import git_extra
import publish
import knowledge

BTN = QMessageBox.StandardButton
FILES = "Markdown 与文本 (*.md *.markdown *.mdown *.txt);;所有文件 (*)"


class AppWindow(Window):
    def __init__(self, data_dir, path=None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(exist_ok=True, parents=True)
        self.launch_server = None
        super().__init__(QSettings(str(self.data_dir / "settings.ini"), QSettings.Format.IniFormat))
        self.dirty = False
        self.draft = self.data_dir / f"draft-{uuid4().hex}.json"
        self.lock = QLockFile(str(self.draft) + ".lock")
        if not self.lock.tryLock(0):
            raise OSError("无法创建草稿锁定文件。")
        self.recent_paths = self.settings.value("recent", [], type=list)
        self.refresh_recent()
        self.analysis_timer = QTimer(self, singleShot=True, interval=250)
        self.analysis_timer.timeout.connect(self.analyze)
        self.draft_timer = QTimer(self, singleShot=True, interval=1200)
        self.draft_timer.timeout.connect(self.backup)
        self.editor.edited.connect(self.changed)
        self.editor.fileDropped.connect(self.open_file)
        self.editor.imagePasted.connect(self.insert_image)
        self.workspace = Workspace(self)
        self.editor.commitRequested.connect(lambda: self.workspace.git_command("commit"))
        self.close_timer = QTimer(self, singleShot=True, interval=300)
        self.close_timer.timeout.connect(self.close)
        default_family = "Microsoft YaHei" if sys.platform == "win32" else QApplication.font().family()
        self.editor.body_family = self.settings.value("bodyFamily", default_family)
        self.editor.line_distance = self.settings.value("leading", 5, type=int)
        self.load(Document())
        self.tabs = Tabs(self)
        self.history = History(self)
        self.git_tools = git_extra.install(self)
        self.knowledge = knowledge.install(self)
        self.publishing = publish.install(self)
        self.tools = DeskTools(self)
        self.html_menu = HtmlMenu(self)
        # Keep file, authoring and library commands next to one another.
        actions = {a.text(): a for a in self.menus.actions()}
        for key in ("文件", "编辑", "段落", "格式", "HTML", "视图", "知识", "版本", "导出", "设置", "帮助"):
            self.menus.addAction(actions[key])
        compact = self.compact_menu.menu()
        compact.clear()
        compact.addActions(self.menus.actions())
        self.keymap = ShortcutMap(self)
        self.update_theme()
        self.workspace.restore_library(path)
        if path:
            self.open_file(Path(path))
        else:
            recovered = self.tabs.current if self.recover() else None
            restored = self.tabs.restore()
            if recovered:
                self.tabs.activate(recovered, track=False)
            elif not restored and not self.settings.value("welcomed", False, type=bool):
                self.guide()
                self.settings.setValue("welcomed", True)

    def name(self):
        if self.doc.path:
            return self.doc.path.name
        return GUIDE_NAME if self.doc.text == GUIDE else "未命名.md"

    def base(self):
        return self.doc.path.parent if self.doc.path else self.data_dir / "unsaved"

    def load(self, doc, draft_text=None):
        self.draft_timer.stop()
        self.analysis_timer.stop()
        self.find.reset()
        self.doc = doc
        self.editor.load(doc.text if draft_text is None else draft_text, self.base() if doc.path else None)
        self.dirty = draft_text is not None and draft_text != doc.text
        self.set_mode(0)
        self.editor.verticalScrollBar().setValue(0)
        self.analyze()
        self.update_label()
        self.workspace.pending_assets.clear()
        self.workspace.document_changed()
        if self.dirty:
            self.backup()
        else:
            self.remove_draft()

    def changed(self):
        self.dirty = self.editor.markdown() != self.doc.text
        self.update_label()
        self.analysis_timer.start()
        self.draft_timer.start()

    def update_label(self):
        if hasattr(self, "tabs"):
            self.tabs.sync()
        name = self.name()
        status = ("●  " if self.dirty else "") + name
        self.setWindowTitle(f"{status}  —  {APP_NAME}")
        self.doc_label.setToolTip(str(self.doc.path or name))
        label = status + ("   ·   未保存" if self.dirty else "")
        git_width = self.git_status.sizeHint().width() if not self.git_status.isHidden() else 0
        self.doc_label.setText(self.doc_label.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideMiddle, max(60, self.pages.width() - 410 - git_width)))
        self.encoding.setText(self.doc.encoding.upper().replace("-SIG", " BOM"))
        self.encoding.setToolTip({"\n": "LF", "\r\n": "CRLF", "\r": "CR"}[self.doc.newline])

    def remove_draft(self):
        try:
            self.draft.unlink(missing_ok=True)
        except OSError as error:
            self.doc_label.setToolTip(f"未能清除旧草稿：{error}")

    def backup(self):
        if not self.dirty:
            self.remove_draft()
            return True
        try:
            write_draft(self.draft, self.doc, self.editor.markdown())
            return True
        except OSError as error:
            self.doc_label.setText("草稿写入失败，请手动保存")
            self.doc_label.setToolTip(str(error))
            return False

    def recover(self):
        # Multiple launches have independent draft locks. Never restore a live buffer.
        recovered = False
        for draft in list(self.data_dir.glob("draft-*.json")):
            lock = QLockFile(str(draft) + ".lock")
            if draft == self.draft or not lock.tryLock(0):
                continue
            try:
                doc, text = read_draft(draft)
                name = doc.path.name if doc.path else "未命名文稿"
                choice = QMessageBox.question(
                    self, "恢复草稿", f"发现未正常关闭的「{name}」。要恢复吗？\n"
                    "选择“否”将丢弃这份草稿，选择“取消”可留到下次启动。",
                    BTN.Yes | BTN.No | BTN.Cancel, BTN.Yes)
                if choice == BTN.Yes:
                    if self.dirty or self.doc.path or recovered:
                        # Two crashed windows may have edited the same file.
                        if doc.path and self.tabs.find(doc.path):
                            doc = Document()
                        self.tabs.open(Document(), replace_blank=False)
                    self.load(doc, text)
                    recovered = True
                    if self.draft.exists() or not self.dirty:
                        draft.unlink(missing_ok=True)
                    continue
                if choice == BTN.No:
                    draft.unlink(missing_ok=True)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "草稿处理失败", f"{draft}\n{error}")
            finally:
                lock.unlock()
        return recovered

    def may_leave(self):
        if not self.dirty:
            return True
        choice = QMessageBox.question(self, "保存更改", f"要保存对「{self.name()}」的更改吗？",
                                      BTN.Save | BTN.Discard | BTN.Cancel, BTN.Save)
        return choice == BTN.Discard or (choice == BTN.Save and self.save())

    def new(self):
        self.tabs.open(Document(), replace_blank=False)

    def guide(self):
        self.tabs.open(Document(GUIDE))
        self.sidebar.switch(0)

    def refresh_recent(self):
        self.recent_menu.clear()
        for path in self.recent_paths:
            action = self.recent_menu.addAction(Path(path).name.replace("&", "&&"))
            action.setToolTip(path)
            action.triggered.connect(lambda checked=False, p=path: self.open_file(Path(p)))
        self.recent_menu.setEnabled(bool(self.recent_paths))
        self.sidebar.recent(self.recent_paths)

    def remember(self):
        path = str(self.doc.path)
        # Another window may have opened a file since this window was created.
        self.settings.sync()
        recent = self.settings.value("recent", [], type=list)
        self.recent_paths = [path] + [p for p in recent if p != path][:11]
        self.settings.setValue("recent", self.recent_paths)
        self.settings.setValue("folder", str(self.doc.path.parent))
        self.refresh_recent()

    def folder(self):
        if self.doc.path:
            return self.doc.path.parent
        if self.workspace.store:
            return self.workspace.store.root
        default = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)
        return Path(self.settings.value("folder", default))

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self, "打开文件夹", str(self.folder()))
        if folder:
            self.sidebar_on = True
            self.focus_mode = False
            self._layout_state()
            self.settings.setValue("folder", folder)
            self.sidebar.set_folder(Path(folder))

    def open_file(self, path=None, *, replace_blank=True):
        if path is None:
            filename, _ = QFileDialog.getOpenFileName(self, "打开文稿", str(self.folder()), FILES)
            if not filename:
                return
            path = Path(filename)
        try:
            if path.is_dir():
                self.workspace.set_root(path)
                return
            if t := self.tabs.find(path.resolve()):
                self.tabs.activate(t)
            else:
                self.tabs.open(Document.load(path), replace_blank=replace_blank)
            self.remember()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法打开文稿", f"{path}\n{error}")

    def save_focused(self):
        if self.tabs.side and self.tabs.other.hasFocus():
            current = self.tabs.current
            self.tabs.activate(self.tabs.side, track=False)
            saved = self.save()
            self.tabs.activate(current, track=False)
            self.tabs.other.setFocus()
            return saved
        return self.save()

    def save(self, save_as=False):
        target = self.doc.path
        if save_as or not target:
            name, _ = QFileDialog.getSaveFileName(
                self, "保存文稿", str(self.folder() / self.name()),
                "Markdown (*.md);;文本 (*.txt);;所有文件 (*)")
            if not name:
                return False
            target = Path(name)
        existing = self.tabs.find(target.resolve())
        if existing and existing != self.tabs.current:
            QMessageBox.warning(self, "无法覆盖", "目标文稿已在另一个标签打开，请先关闭该标签。")
            return False
        if target.is_file() and (self.dirty or target.resolve() != self.doc.path):
            self.history.before(target)
        try:
            try:
                self.doc.save(target, self.editor.markdown())
            except ExternalChangeError as error:
                choice = QMessageBox.warning(
                    self, "原文件有变化", f"{error}\n是否用当前内容覆盖原路径？\n"
                    "选择“否”将另存为其他文件。",
                    BTN.Yes | BTN.No | BTN.Cancel, BTN.Cancel)
                if choice == BTN.No:
                    return self.save(True)
                if choice != BTN.Yes:
                    return False
                self.doc.save(target, self.editor.markdown(), force=True)
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "保存失败", f"{target}\n{error}")
            return False
        self.dirty = False
        if self.editor.highlighter.base != self.base():
            self.editor.highlighter.base = self.base()
            self.editor.highlighter.thumbnail.cache_clear()
            self.refresh_page()
        self.editor.document().setModified(False)
        self.draft_timer.stop()
        self.update_label()
        self.remove_draft()
        self.remember()
        self.history.record(self.doc.path, self.doc.text)
        self.workspace.saved(self.doc.path)
        return True

    def export(self, kind, path=None):
        path = path or self.doc.path
        title = Path(path or self.name()).stem
        folder = path.parent if path else self.folder()
        name, _ = QFileDialog.getSaveFileName(self, "导出文稿", str(folder / f"{title}.{kind}"),
                                              f"{kind.upper()} (*.{kind})")
        if not name:
            return
        try:
            target = Path(name).resolve()
            if target in (path, self.doc.path) or self.tabs.find(target):
                raise ValueError("请选择与原文稿不同的导出文件名。")
            current = path == self.doc.path
            tab = self.tabs.current if current else self.tabs.find(path)
            text = tab.text() if tab else Document.load(path).text
            if kind == "md":
                if path and (not tab or not tab.dirty):
                    atomic_write(target, path.read_bytes())
                else:
                    Document().save(target, text)
            else:
                exporter = export_pdf if kind == "pdf" else export_html
                exporter(target, text, self.base() if current else folder, title, code_theme=self.code_theme,
                         html_context=self.editor.html_context if current else None)
            QMessageBox.information(self, "导出完成", f"已保存到\n{target}")
        except (ValueError, OSError, RuntimeError) as error:
            QMessageBox.warning(self, "无法导出", str(error))

    def insert_image(self, source=None):
        if source is None:
            name, _ = QFileDialog.getOpenFileName(self, "插入图片", str(self.folder()),
                                                  "图片 (*.png *.jpg *.jpeg *.gif *.bmp *.webp)")
            if not name:
                return
            source = Path(name)
        if not self.doc.path:
            answer = QMessageBox.question(self, "保存后插入图片",
                                          "需要先保存文稿，以便使用相对路径引用图片。现在保存吗？")
            if answer != BTN.Yes or not self.save():
                return
        try:
            base = self.base()
            if isinstance(source, Path):
                source = source.resolve()
                if source.stat().st_size > 32 * 1024**2:
                    raise ValueError("图片文件超过 32 MiB。")
            if isinstance(source, Path) and source.is_relative_to(base):
                target = source
            else:
                assets = base / "assets"
                assets.mkdir(exist_ok=True)
                if not assets.resolve().is_relative_to(base):
                    raise ValueError("图片目录位于文稿目录之外。")
                stem = uuid4().hex[:16]
                if isinstance(source, Path):
                    target = assets / (stem + source.suffix.lower())
                    atomic_write(target, source.read_bytes())
                else:
                    target = assets / (stem + ".png")
                    if not QImage(source).save(str(target), "PNG"):
                        raise OSError("无法保存剪贴板中的图片。")
                self.workspace.pending_assets.add(target)
            relative = target.relative_to(base).as_posix().replace("%", "%25").replace("#", "%23")
            grid = self.editor.tables.current
            target_edit = grid.cell if grid else self.editor
            target_edit.insertPlainText(f"![图片](<{relative}>)")
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "无法插入图片", str(error))

    def closeEvent(self, event):
        if self.workspace.git.is_busy():
            event.ignore()
            self.doc_label.setText("等待版本操作完成后关闭…")
            self.close_timer.start()
            return
        if not self.tabs.save_all(closing=True):
            event.ignore()
            return
        # An external open can arrive while the Save Changes dialog is running.
        # Let it finish in this window before allowing the app to quit.
        if self.launch_server is not None and self.launch_server.pending:
            event.ignore()
            return
        if self.workspace.git.is_busy():
            event.ignore()
            self.close_timer.start()
            return
        self.draft_timer.stop()
        self.tabs.persist()
        self.settings.setValue("window", self.saveGeometry())
        self.settings.setValue("dark", self.dark)
        self.settings.setValue("sidebar", self.sidebar_on)
        self.settings.setValue("size", self.size_px)
        self.settings.sync()
        event.accept()


def _single_instance(data):
    settings = QSettings(str(data / "settings.ini"), QSettings.Format.IniFormat)
    return single_instance_enabled(settings)


def _launch_windows(data, paths, *, single=None):
    if single is None:
        single = _single_instance(data)
    if not single or not paths:
        return [AppWindow(data, path) for path in paths or [None]]
    # Pass the first path at construction so an explicit open never restores
    # the previous session. All remaining files use normal tab deduplication.
    window = AppWindow(data, paths[0])
    for path in paths[1:]:
        window.open_file(Path(path))
    return [window]


def _data_directory():
    # Keep existing settings, sessions and recovery locks together across the rename.
    current = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    previous = current.parent / "Moye"
    if previous.is_dir() and not (current / "settings.ini").is_file():
        return previous
    return current


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    if sys.argv[1:] == ["--self-test"]:
        import tempfile
        import traceback
        try:
            with tempfile.TemporaryDirectory() as root:
                window = AppWindow(Path(root))
                listener = route_launch(Path(root), [], True)
                listener.close()
                window.new()
                window.editor.insertPlainText("# 本地测试")
                window.editor.undo()
                if window.editor.markdown():
                    raise RuntimeError("编辑器自检失败")
                window.close()
                window.deleteLater()
            from spelling import dictionary
            if "hello" not in dictionary():
                raise RuntimeError("本地词典缺失")
            publish.verify_bundle()
            return 0
        except Exception:
            if sys.stderr:
                traceback.print_exc()
            return 1
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI") if sys.platform == "win32" else app.font()
    font.setPixelSize(14)
    app.setFont(font)
    translator = QTranslator()
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    data = _data_directory()
    server = None
    try:
        # Qt can replace characters outside the Windows code page with '?'.
        paths = sys.argv[1:]
        single = _single_instance(data)
        server = route_launch(data, paths, single)
        if server is None:
            return 0
        windows = _launch_windows(data, paths, single=single)
    except OSError as error:
        if server is not None:
            server.close()
        QMessageBox.critical(None, f"{APP_NAME} 无法启动", str(error))
        return 1
    if sys.platform == "win32":
        from md_association import first_run
        first_run(windows[0].settings)
    for window in windows:
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.show()
        window.editor.setFocus()
    server.attach(windows)
    app.aboutToQuit.connect(server.close)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
