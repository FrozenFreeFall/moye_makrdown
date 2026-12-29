"""Open documents the same way as Explorer's file association command."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtNetwork import QLocalSocket
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from instances import route_launch
from main import _data_directory, _launch_windows
from storage import read_draft


class LaunchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.windows = []

    def launch(self, *paths):
        windows = _launch_windows(self.root / "data", [str(path) for path in paths])
        self.windows.extend(windows)
        return windows

    def tearDown(self):
        for window in self.windows:
            for tab in window.tabs.ordered():
                tab.dirty = False
            window.dirty = False
            window.close()
            window.deleteLater()
        self.app.processEvents()

    def test_new_and_existing_profile_directories(self):
        current = self.root / "Markleaf"
        previous = self.root / "Moye"
        with patch("main.QStandardPaths.writableLocation", return_value=str(current)):
            self.assertEqual(_data_directory(), current)
            previous.mkdir()
            (previous / "settings.ini").write_text("[General]\ndark=true\n")
            current.mkdir()
            self.assertEqual(_data_directory(), previous)
            (current / "settings.ini").touch()
            self.assertEqual(_data_directory(), current)

    def illustrated_file(self):
        path = self.root / "图文长稿.md"
        text = ("# 首屏标题\n\n**内容**\n\n" + "一段说明和正文。\n" * 100
                + '<a id="intro"></a>\n\n| A | B |\n|---|---|\n| x | y |\n\n'
                + "~~~py\nprint(1)\n~~~\n\n"
                + ("![图](example.png)\n\n" + "图文说明" * 180 + "\n\n") * 100
                + "## 末尾")
        path.write_text(text, encoding="utf-8")
        return path, text

    def test_first_paint_precedes_full_illustrated_document_layout(self):
        path, text = self.illustrated_file()
        w, = self.launch(path)
        e = w.editor
        self.assertEqual(e.markdown(), text)
        self.assertFalse(e.document().isUndoAvailable())
        self.assertFalse(e.tables.views)
        w.show()
        e.viewport().grab()
        title = e.document().firstBlock().layout().formats()
        self.assertTrue(any(span.format.fontPointSize() > w.size_px * 72 / 96 for span in title))
        for _ in range(100):
            QTest.qWait(10)
            if e.tables.views and w.headings:
                break
        self.assertEqual(len(e.tables.views), 1)
        self.assertEqual(len(e.highlighter.html.rows), 1)
        self.assertEqual(e.highlighter.max_code_lines, 1)
        self.assertEqual([t[2] for t in w.headings], ["首屏标题", "末尾"])
        self.assertEqual(e.markdown(), text)
        self.assertFalse(w.dirty)
        self.assertFalse(e.document().isUndoAvailable())

    def test_edit_and_switch_during_first_paint(self):
        path, text = self.illustrated_file()
        w, = self.launch(path)
        with patch("editor.background") as submit:
            w.show()
            w.editor.viewport().grab()
            self.app.processEvents()
        _, parse, apply, _ = submit.call_args.args
        old = parse()
        w.editor.insertPlainText("修改\n")
        tab = w.tabs.current
        w.new()
        apply(old)
        self.app.processEvents()
        self.assertEqual(w.editor.markdown(), "")
        self.assertFalse(w.headings)
        self.assertFalse(w.editor.tables.views)
        w.tabs.activate(tab)
        self.assertEqual(w.editor.markdown(), "修改\n" + text)
        self.assertEqual(w.headings[0], (1, 1, "首屏标题"))
        self.assertEqual(len(w.editor.tables.views), 1)
        w.editor.undo()
        self.assertEqual(w.editor.markdown(), text)
        self.assertFalse(w.dirty)

    def test_edit_while_indexing_uses_live_table_and_anchor_offsets(self):
        path, text = self.illustrated_file()
        w, = self.launch(path)
        e = w.editor
        with patch("editor.background") as submit:
            w.show()
            e.viewport().grab()
            self.app.processEvents()
        _, parse, apply, _ = submit.call_args.args
        old = parse()
        e.insertPlainText("前言\n\n")
        apply(old)
        self.assertEqual(e.markdown(), "前言\n\n" + text)
        self.assertEqual(w.headings[0], (2, 1, "首屏标题"))
        anchor, = e.highlighter.html.rows
        self.assertEqual(e.document().findBlockByNumber(anchor).text(), '<a id="intro"></a>')
        table, = e.tables.views
        self.assertEqual(e.document().findBlockByNumber(table.model.start).text(), "| A | B |")
        e.undo()
        self.assertEqual(e.markdown(), text)
        self.assertFalse(w.dirty)

    def test_open_and_save_original_by_shortcut(self):
        path = self.root / ("工作 笔记 & 😀" + "abc" * 50 + ".MD")
        path.write_bytes("# 第一稿\r\n".encode("utf-8-sig"))
        window, = self.launch(path)
        self.assertEqual(window.doc.path, path)
        self.assertEqual(window.editor.markdown(), "# 第一稿\n")
        window.show()
        window.activateWindow()
        window.editor.setFocus()
        self.app.processEvents()
        window.editor.selectAll()
        window.editor.insertPlainText("# 第二稿\n")
        QTest.keyClick(window.editor, Qt.Key_S, Qt.ControlModifier)
        self.assertEqual(path.read_bytes(), "# 第二稿\r\n".encode("utf-8-sig"))
        self.assertFalse(window.dirty)

    def test_multiple_paths_leave_live_draft_alone(self):
        original, = self.launch()
        original.settings.setValue("singleInstance", False)
        original.settings.sync()
        original.new()
        original.editor.insertPlainText("保留这份草稿")
        self.assertTrue(original.backup())
        first, second = self.root / "一.md", self.root / "二.md"
        first.write_bytes(b"one")
        second.write_bytes(b"two")
        with patch.object(QMessageBox, "question") as question:
            a, b = self.launch(first, second)
        question.assert_not_called()
        self.assertEqual([a.doc.path, b.doc.path], [first, second])
        self.assertTrue(original.dirty)
        self.assertEqual(original.editor.markdown(), "保留这份草稿")
        self.assertEqual(read_draft(original.draft)[1], "保留这份草稿")
        self.assertTrue(a.save())
        self.assertEqual(a.recent_paths, [str(first), str(second)])

    def test_default_opens_one_tab_per_distinct_path(self):
        first, second = self.root / "一.md", self.root / "二.md"
        first.write_bytes(b"one")
        second.write_bytes(b"two")
        window, = self.launch(first, second, first)
        self.assertEqual([t.doc.path for t in window.tabs.ordered()], [first, second])
        self.assertEqual(window.doc.path, first)

    def test_incoming_open_waits_for_dialog_and_preserves_empty_tab(self):
        window, = self.launch()
        window.show()
        window.new()
        original = window.tabs.current
        second = self.root / "二 😀.md"
        second.write_bytes(b"two")
        server = route_launch(window.data_dir, [], True)
        self.addCleanup(server.close)
        server.attach([window])
        dialog = QDialog(window)
        dialog.open()
        client = QLocalSocket()
        client.connectToServer(server.serverName())
        self.assertTrue(client.waitForConnected(2000))
        message = json.dumps([str(second)], ensure_ascii=False).encode()
        client.write(message)
        client.flush()
        QTest.qWait(30)
        self.assertFalse(server.pending)
        client.write(b"\n")
        client.flush()
        for _ in range(200):
            if server.pending:
                break
            QTest.qWait(10)
        self.assertTrue(server.pending)
        self.assertIs(window.tabs.current, original)
        dialog.accept()
        self.assertFalse(window.close())  # Don't lose an accepted, queued open.
        for _ in range(300):
            if window.doc.path == second:
                break
            QTest.qWait(10)
        self.assertEqual(window.doc.path, second)
        self.assertIn(original, window.tabs.ordered())
        self.assertEqual(window.editor.markdown(), "two")

    def test_restart_ignores_orphaned_instance_marker(self):
        marker = self.root / ("markleaf-" + "a" * 32 + ".instance")
        subprocess.run([sys.executable, "-c",
                        "import os, sys; from PySide6.QtCore import QLockFile; "
                        "lock = QLockFile(sys.argv[1]); assert lock.tryLock(0); os._exit(0)",
                        str(marker)], check=True, timeout=15)
        server = route_launch(self.root, [], True)
        self.assertTrue(server.isListening())
        server.close()
        self.assertEqual(list(self.root.glob("*.instance")), [])
        self.assertFalse((self.root / "startup.lock").exists())

    def test_second_window_detects_first_window_save(self):
        path = self.root / "共享.md"
        path.write_bytes(b"draft")
        a, = self.launch(path)
        b, = self.launch(path)
        a.editor.selectAll()
        b.editor.selectAll()
        a.editor.insertPlainText("a")
        b.editor.insertPlainText("b")
        self.assertTrue(a.save())
        with patch.object(QMessageBox, "warning", return_value=QMessageBox.Cancel) as warning:
            self.assertFalse(b.save())
        warning.assert_called_once()
        self.assertTrue(b.dirty)
        self.assertEqual(path.read_bytes(), b"a")

    def test_missing_file_does_not_block_next_document(self):
        missing, good = self.root / "已移动.md", self.root / "继续打开.md"
        good.write_bytes(b"ok")
        with patch.object(QMessageBox, "warning") as warning:
            windows = self.launch(missing, good)
        warning.assert_called_once()
        self.assertIn(str(missing), warning.call_args.args[2])
        self.assertEqual(windows[-1].doc.path, good)
        self.assertFalse(missing.exists())
