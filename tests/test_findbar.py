import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QTextEdit, QVBoxLayout, QWidget

from findbar import FindBar


class FindBarTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.editor = QTextEdit()
        self.bar = FindBar(self.editor)
        layout = QVBoxLayout(self.window)
        layout.addWidget(self.bar)
        layout.addWidget(self.editor)
        self.window.resize(510, 400)
        self.window.show()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_literal_search_offsets_and_wrap(self):
        self.editor.setPlainText("😀[a] [A]\n[a]")
        self.bar.open_search()
        self.bar.query.setText("[a]")
        self.assertEqual(self.editor.textCursor().selectionStart(), 2)
        self.assertEqual(self.bar.count.text(), "1 / 3")
        QTest.keyClick(self.bar.query, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
        self.assertEqual(self.bar.count.text(), "3 / 3")
        QTest.keyClick(self.bar.query, Qt.Key.Key_Return)
        self.assertEqual(self.bar.count.text(), "1 / 3")
        self.bar.next.click()
        self.assertEqual(self.editor.textCursor().selectedText(), "[A]")
        self.bar.case.click()
        self.assertEqual(self.bar.count.text(), "2 / 2")
        self.bar.previous.click()
        self.assertEqual(self.editor.textCursor().selectionStart(), 2)

    def test_replace_and_undo(self):
        self.editor.setPlainText("写字\n😀写字写字")
        self.bar.open_search(True)
        self.assertLessEqual(self.bar.minimumSizeHint().width(), 510)
        self.bar.query.setText("写字")
        self.bar.replacement.setText("字")
        self.bar.replace_button.click()
        self.assertEqual(self.editor.toPlainText(), "字\n😀写字写字")
        self.assertEqual(self.bar.count.text(), "1 / 2")
        self.bar.replacement.clear()
        self.bar.all_button.click()
        self.assertEqual(self.editor.toPlainText(), "字\n😀")
        self.assertEqual(self.bar.count.text(), "0 / 0")
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "字\n😀写字写字")
        self.bar.replacement.setText("写字写字")
        self.bar.all_button.click()
        self.assertEqual(self.bar.count.text(), "0 / 4")
        self.editor.undo()
        self.editor.undo()
        self.assertEqual(self.editor.toPlainText(), "写字\n😀写字写字")

    def test_prefill_reset_and_escape(self):
        self.editor.setPlainText("查找")
        self.editor.selectAll()
        calls = []
        self.bar.closed.connect(lambda: calls.append(True))
        self.bar.open_search(True)
        self.assertEqual(self.bar.query.text(), "查找")
        self.bar.replacement.setText("修改")
        self.editor.selectAll()
        self.editor.insertPlainText("变更")
        self.assertFalse(self.bar.all_button.isEnabled())
        self.app.processEvents()
        QTest.keyClick(self.bar.replacement, Qt.Key.Key_Escape)
        self.assertTrue(self.bar.isHidden())
        self.assertEqual(calls, [True])
        self.bar.open_search()
        self.bar.reset()
        self.assertFalse(self.bar.query.text())
        self.assertFalse(self.bar.replacement.text())
        self.assertEqual(calls, [True])
