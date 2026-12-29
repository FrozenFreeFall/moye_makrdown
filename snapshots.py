"""Local save points, independent of Git and crash recovery."""
from datetime import datetime
from hashlib import sha256
from pathlib import Path
import os

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout,
    QLabel, QListWidget, QMessageBox, QPlainTextEdit, QSplitter, QVBoxLayout)

from storage import Document, atomic_write


class History:
    def __init__(self, w):
        self.win = w
        self.root = w.data_dir / "history"
        menu = next(a.menu() for a in w.menus.actions() if a.text() == "版本")
        menu.addSeparator()
        menu.addAction("本地历史快照…", self.show)
        enable = menu.addAction("保存时记录本地快照")
        enable.setCheckable(True)
        enable.setChecked(w.settings.value("snapshots", True, type=bool))
        enable.toggled.connect(lambda b: w.settings.setValue("snapshots", b))

    def folder(self, path):
        name = str(path.resolve())
        if os.name == "nt":  # Preserve existing Windows history keys.
            name = name.casefold()
        return self.root / sha256(name.encode()).hexdigest()

    def entries(self, path):
        return sorted(self.folder(path).glob("*.md.gz"), reverse=True)

    def before(self, path):
        try:
            self.record(path, Document.load(path).text)
        except (ValueError, OSError):
            pass

    def record(self, path, text):
        if not path or not self.win.settings.value("snapshots", True, type=bool):
            return
        import gzip

        try:
            directory = self.folder(path)
            directory.mkdir(exist_ok=True, parents=True)
            entries = self.entries(path)
            data = text.encode("utf-8")
            digest = sha256(data).hexdigest()
            if entries and entries[0].name.endswith(digest + ".md.gz"):
                return
            stamp = datetime.now().strftime("%Y-%m-%d_%H-%M-%S_%f")
            atomic_write(directory / f"{stamp}_{digest}.md.gz", gzip.compress(data, compresslevel=3))
            for entry in entries[49:]:
                entry.unlink(missing_ok=True)
        except OSError as error:
            self.win.doc_label.setToolTip(f"本地快照未写入：{error}")

    def show(self):
        import gzip
        from difflib import unified_diff

        w = self.win
        path = w.doc.path
        entries = self.entries(path) if path else []
        if not entries:
            QMessageBox.information(w, "本地历史", "此文稿暂无快照。每次保存会保留最近 50 份不同内容，存放在本机应用数据目录。")
            return
        dlg = QDialog(w)
        dlg.setWindowTitle("本地历史  ·  " + path.name)
        dlg.resize(860, 570)
        layout = QVBoxLayout(dlg)
        layout.addWidget(QLabel("恢复后可撤销，按 Ctrl+S 才会写回原文件。"))
        split = QSplitter()
        listing, preview = QListWidget(), QPlainTextEdit()
        listing.addItems([p.name[:10] + "  " + p.name[11:19].replace("-", ":") for p in entries])
        preview.setReadOnly(True)
        split.addWidget(listing)
        split.addWidget(preview)
        split.setSizes([230, 620])
        layout.addWidget(split)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        apply = buttons.addButton("恢复到编辑器", QDialogButtonBox.AcceptRole)
        diff = QCheckBox("查看与当前内容的差异")
        line = QHBoxLayout()
        line.addWidget(diff)
        line.addStretch()
        line.addWidget(buttons)
        layout.addLayout(line)
        original, selected = w.editor.markdown(), None

        def display(*_):
            nonlocal selected
            try:
                selected = gzip.decompress(entries[listing.currentRow()].read_bytes()).decode("utf-8")
                value = selected
                if diff.isChecked():
                    value = "\n".join(unified_diff(original.split("\n"), value.split("\n"),
                                      "当前", "快照", lineterm="")) or "内容相同"
                preview.setPlainText(value)
                apply.setEnabled(original != selected)
            except (OSError, ValueError, EOFError) as error:
                preview.setPlainText(str(error))
                apply.setEnabled(False)

        listing.currentRowChanged.connect(display)
        diff.toggled.connect(display)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        listing.setCurrentRow(0)
        if dlg.exec() and selected is not None and w.doc.path == path:
            w.set_mode(0)
            c = w.editor.textCursor()
            c.select(QTextCursor.Document)
            c.insertText(selected)
            w.editor.setTextCursor(c)
