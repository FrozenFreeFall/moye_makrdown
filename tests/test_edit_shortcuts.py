"""Exercise shortcut changes against native Qt text editing and table undo."""
import os
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QLineEdit

from main import AppWindow
from storage import Document


class EditShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.win = AppWindow(temp.name)
        self.win.load(Document("原文"))
        self.win.show()
        self.win.activateWindow()
        self.ed = self.win.editor
        self.ed.setFocus()
        self.app.processEvents()
        menu = next(a.menu() for a in self.win.menus.actions() if a.text() == "编辑")
        self.actions = {a.text(): a for a in menu.actions()}

    def tearDown(self):
        self.win.dirty = False
        for tab in self.win.tabs.ordered():
            tab.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def test_clear_reassign_and_restore_native_keys(self):
        for name, letter in zip(("撤销", "重做", "剪切", "复制", "粘贴", "全选"), "ZYXCVA"):
            self.assertEqual(self.actions[name].shortcuts(), [QKeySequence("Ctrl+" + letter)])
        self.actions["全选"].setShortcuts([])
        QTest.keyClick(self.ed, Qt.Key_A, Qt.ControlModifier)
        self.assertFalse(self.ed.textCursor().hasSelection())
        self.actions["全选"].setShortcuts(["Ctrl+Z"])
        self.actions["撤销"].setShortcuts(["F9"])
        self.ed.insertPlainText("前缀")
        QTest.keyClick(self.ed, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(self.ed.textCursor().selectedText(), "前缀原文")
        QTest.keyClick(self.ed, Qt.Key_F9)
        self.assertEqual(self.ed.markdown(), "原文")
        self.actions["全选"].setShortcuts(["Ctrl+A"])
        QTest.keyClick(self.ed, Qt.Key_A, Qt.ControlModifier)
        self.assertEqual(self.ed.textCursor().selectedText(), "原文")

    def test_find_field_and_split_editor_own_their_edits(self):
        self.actions["撤销"].setShortcuts(["F9"])
        self.actions["全选"].setShortcuts(["F10"])
        self.ed.insertPlainText("主")
        self.win.open_find()
        query = self.win.find.query
        query.insert("abc")
        QTest.keyClick(query, Qt.Key_F10)
        self.assertEqual(query.selectedText(), "abc")
        QTest.keyClick(query, Qt.Key_F9)
        self.assertEqual(query.text(), "")
        self.win.find.dismiss()
        first = self.win.tabs.current
        self.win.tabs.open(Document("第二篇"), replace_blank=False)
        self.win.tabs.split(first)
        other = self.win.tabs.other
        other.setFocus()
        other.moveCursor(QTextCursor.End)
        other.insertPlainText("改动")
        QTest.keyClick(other, Qt.Key_F9)
        self.assertEqual(other.toPlainText(), "主原文")
        self.assertEqual(self.ed.markdown(), "第二篇")

    def test_table_history_and_modal_input(self):
        self.actions["撤销"].setShortcuts(["F9"])
        self.actions["重做"].setShortcuts(["F10"])
        source = "| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |"
        self.win.load(Document(source))
        grid = self.ed.tables.views[0]
        self.ed.tables.activate(grid, 1, 0)
        grid.cell.selectAll()
        grid.cell.insertPlainText("测试")
        QTest.keyClick(grid.cell, Qt.Key_Z, Qt.ControlModifier)
        self.assertIn("测试", self.ed.markdown())
        QTest.keyClick(grid.cell, Qt.Key_F9)
        self.assertEqual(self.ed.markdown(), source)
        QTest.keyClick(grid.cell, Qt.Key_F10)
        self.assertIn("测试", self.ed.markdown())
        dialog = QDialog(self.win)
        field = QLineEdit(dialog)
        dialog.open()
        dialog.activateWindow()
        field.setFocus()
        self.app.processEvents()
        field.insert("abc")
        QTest.keyClick(field, Qt.Key_Z, Qt.ControlModifier)
        self.assertEqual(field.text(), "")
        dialog.reject()
