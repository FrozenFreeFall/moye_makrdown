"""Open documents the same way as Explorer's file association command."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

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
