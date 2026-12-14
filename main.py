"""墨页 · local Markdown editor."""
from pathlib import Path
import sys
from uuid import uuid4

from PySide6.QtCore import (
    QLibraryInfo, QLockFile, QSettings, QStandardPaths, Qt, QTimer, QTranslator,
)
from PySide6.QtGui import QFont, QImage
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from guide import GUIDE
from render import export_html, export_pdf
from storage import Document, ExternalChangeError, atomic_write, read_draft, write_draft
from window import Window

BTN = QMessageBox.StandardButton
FILES = "Markdown 与文本 (*.md *.markdown *.mdown *.txt);;所有文件 (*)"


class AppWindow(Window):
    def __init__(self, data_dir, path=None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(exist_ok=True, parents=True)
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
        self.load(Document())
        if path:
            self.open_file(Path(path))
        elif not self.recover() and not self.settings.value("welcomed", False, type=bool):
            self.guide()
            self.settings.setValue("welcomed", True)

    def name(self):
        if self.doc.path:
            return self.doc.path.name
        return "欢迎使用墨页.md" if self.doc.text == GUIDE else "未命名.md"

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
        name = self.name()
        status = ("●  " if self.dirty else "") + name
        self.setWindowTitle(status + "  —  墨页")
        self.doc_label.setToolTip(str(self.doc.path or name))
        label = status + ("   ·   未保存" if self.dirty else "")
        self.doc_label.setText(self.doc_label.fontMetrics().elidedText(
            label, Qt.TextElideMode.ElideMiddle, max(90, self.pages.width() - 425)))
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
        for draft in self.data_dir.glob("draft-*.json"):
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
                    self.load(doc, text)
                    if self.draft.exists() or not self.dirty:
                        draft.unlink(missing_ok=True)
                    return True
                if choice == BTN.No:
                    draft.unlink(missing_ok=True)
            except (OSError, ValueError) as error:
                QMessageBox.warning(self, "草稿处理失败", f"{draft}\n{error}")
            finally:
                lock.unlock()
        return False

    def may_leave(self):
        if not self.dirty:
            return True
        choice = QMessageBox.question(self, "保存更改", f"要保存对「{self.name()}」的更改吗？",
                                      BTN.Save | BTN.Discard | BTN.Cancel, BTN.Save)
        return choice == BTN.Discard or (choice == BTN.Save and self.save())

    def new(self):
        if self.may_leave():
            self.load(Document())

    def guide(self):
        if self.may_leave():
            self.load(Document(GUIDE))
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
        self.recent_paths = [path] + [p for p in self.recent_paths if p != path][:11]
        self.settings.setValue("recent", self.recent_paths)
        self.settings.setValue("folder", str(self.doc.path.parent))
        self.refresh_recent()

    def folder(self):
        if self.doc.path:
            return self.doc.path.parent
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

    def open_file(self, path=None):
        if path is None:
            filename, _ = QFileDialog.getOpenFileName(self, "打开文稿", str(self.folder()), FILES)
            if not filename:
                return
            path = Path(filename)
        if path.is_dir():
            self.sidebar_on = True
            self.focus_mode = False
            self._layout_state()
            self.sidebar.set_folder(path)
            return
        if not self.may_leave():
            return
        try:
            doc = Document.load(path)
            self.load(doc)
            self.remember()
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "无法打开文稿", f"{path}\n{error}")

    def save(self, save_as=False):
        target = self.doc.path
        if save_as or not target:
            name, _ = QFileDialog.getSaveFileName(
                self, "保存文稿", str(self.folder() / self.name()),
                "Markdown (*.md);;文本 (*.txt);;所有文件 (*)")
            if not name:
                return False
            target = Path(name)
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
        return True

    def export(self, kind):
        title = Path(self.name()).stem
        name, _ = QFileDialog.getSaveFileName(self, "导出文稿", str(self.folder() / f"{title}.{kind}"),
                                              f"{kind.upper()} (*.{kind})")
        if not name:
            return
        try:
            target = Path(name).resolve()
            if target == self.doc.path:
                raise ValueError("请选择与原文稿不同的导出文件名。")
            exporter = export_pdf if kind == "pdf" else export_html
            exporter(target, self.editor.markdown(), self.base(), title)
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
            relative = target.relative_to(base).as_posix().replace("%", "%25").replace("#", "%23")
            grid = self.editor.tables.current
            target_edit = grid.cell if grid else self.editor
            target_edit.insertPlainText(f"![图片](<{relative}>)")
        except (ValueError, OSError) as error:
            QMessageBox.warning(self, "无法插入图片", str(error))

    def closeEvent(self, event):
        if not self.may_leave():
            event.ignore()
            return
        self.draft_timer.stop()
        self.remove_draft()
        self.lock.unlock()
        self.settings.setValue("window", self.saveGeometry())
        self.settings.setValue("dark", self.dark)
        self.settings.setValue("sidebar", self.sidebar_on)
        self.settings.setValue("size", self.size_px)
        self.settings.sync()
        event.accept()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Moye")
    app.setApplicationDisplayName("墨页")
    app.setStyle("Fusion")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(14)
    app.setFont(font)
    translator = QTranslator()
    if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
        app.installTranslator(translator)
    data = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    try:
        window = AppWindow(data, sys.argv[1] if len(sys.argv) > 1 else None)
    except OSError as error:
        QMessageBox.critical(None, "墨页无法启动", f"无法访问应用数据目录 {data}\n{error}")
        return 1
    window.show()
    window.editor.setFocus()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
