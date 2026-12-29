"""Exercise the in-place table through Qt input and the real Markdown document."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QInputMethodEvent, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from main import AppWindow
from md_table import find_tables
from storage import Document, read_draft
from table_tools import TableTools
from table_view import CellEdit

SOURCE = """开头😀

| 名称 | 状态 | 编号 |
| --- | :---: | ---: |
| **首页** | 进行中 | 01 |
| 消息 | 已完成 | 02 |

结尾"""
CTRL, SHIFT, ALT = Qt.ControlModifier, Qt.ShiftModifier, Qt.AltModifier


class VisualTableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.win = AppWindow(self.tmp.name)
        self.win.resize(1120, 780)
        self.win.show()
        self.win.activateWindow()
        self.editor = self.win.editor
        self.tables = self.editor.tables
        self.load(SOURCE)

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def load(self, source):
        self.win.load(Document(source))
        self.app.processEvents()
        self.grid = self.tables.views[0]
        self.cell = self.grid.cell

    def click(self, row, col):
        QTest.mouseClick(self.grid, Qt.LeftButton, pos=self.grid.rect_for(row, col).center())
        self.app.processEvents()
        self.assertIs(self.tables.current, self.grid)
        self.assertEqual((self.grid.row, self.grid.col), (row, col))

    def test_display_and_reflow_do_not_build_editors_or_reparse_tables(self):
        source = SOURCE + "\n\n" + SOURCE
        self.win.load(Document(source))
        self.app.processEvents()
        first, second = self.tables.views
        width = first.width()
        with patch("table_controller.find_tables", wraps=find_tables) as parse:
            self.win.resize(840, 780)
            self.app.processEvents()
            self.app.processEvents()
            self.assertNotEqual(first.width(), width)
            parse.assert_not_called()
        for grid in (first, second):
            self.assertIsNone(grid.findChild(CellEdit))
            self.assertIsNone(grid.findChild(TableTools))
        self.tables.activate(first, 1, 1)
        self.assertTrue(first.cell.hasFocus())
        self.assertTrue(first.tools.isVisible())
        self.assertIsNone(second.findChild(CellEdit))
        self.assertIsNone(second.findChild(TableTools))
        self.assertEqual(self.editor.markdown(), source)
        self.assertFalse(self.win.dirty)

    def test_unchanged_table_restored_after_source_mode_and_reload(self):
        self.win.set_mode(1)
        self.assertFalse(self.tables.views)
        self.win.set_mode(0)
        self.assertEqual(self.tables.views[0].model.cells[1][1], "进行中")
        self.win.load(Document(SOURCE))
        self.assertEqual(self.tables.views[0].model.cells[1][1], "进行中")
        self.assertFalse(self.win.dirty)

    def test_input_save_and_reopen(self):
        self.assertFalse(self.grid.tools.isVisible())
        self.click(1, 1)
        self.assertTrue(self.cell.hasFocus())
        self.assertTrue(self.grid.tools.isVisible())
        self.assertIn("第 2 行，2 列", self.win.position.text())
        self.assertFalse(self.win.dirty)
        self.cell.selectAll()
        event = QInputMethodEvent()
        event.setCommitString("正确😀|测试")
        self.app.sendEvent(self.cell, event)
        QTest.keyClick(self.cell, Qt.Key_Return, SHIFT)
        self.cell.insertPlainText("下一行")
        expected = SOURCE.replace("进行中", r"正确😀\|测试<br>下一行")
        self.assertEqual(self.editor.markdown(), expected)
        self.assertEqual(self.grid.model.cells[1][1], "正确😀|测试\n下一行")
        self.assertTrue(self.win.dirty)
        self.win.backup()
        self.assertEqual(read_draft(self.win.draft)[1], expected)
        name = Path(self.tmp.name) / "表格.md"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(name), "")):
            self.assertTrue(self.win.save())
        self.assertEqual(name.read_text(encoding="utf-8"), expected)
        self.win.open_file(name)
        self.assertEqual(self.tables.views[0].model.cells[1][1], "正确😀|测试\n下一行")
        self.assertFalse(self.win.dirty)

    def test_insert_picker_and_navigation(self):
        self.win.new()
        QTest.keyClick(self.editor, Qt.Key_T, CTRL)
        picker = self.tables.picker
        self.assertTrue(picker.isVisible())
        QTest.mouseClick(picker.grid, Qt.LeftButton, pos=QPoint(84, 84))
        grid = self.tables.current
        self.assertEqual((grid.model.rows, grid.model.cols), (4, 4))
        self.assertEqual((grid.row, grid.col), (0, 0))
        self.assertTrue(grid.cell.hasFocus())
        for key, mods, expected in (
                (Qt.Key_Tab, Qt.NoModifier, (0, 1)), (Qt.Key_Tab, SHIFT, (0, 0)),
                (Qt.Key_Down, Qt.NoModifier, (1, 0)), (Qt.Key_Right, Qt.NoModifier, (1, 1)),
                (Qt.Key_Left, Qt.NoModifier, (1, 0)), (Qt.Key_Up, Qt.NoModifier, (0, 0))):
            QTest.keyClick(grid.cell, key, mods)
            self.assertEqual((grid.row, grid.col), expected)
        self.tables.activate(grid, 3, 3)
        QTest.keyClick(grid.cell, Qt.Key_Tab)
        self.assertEqual((grid.model.rows, grid.row, grid.col), (5, 4, 0))
        QTest.keyClick(grid.cell, Qt.Key_Escape)
        self.assertIsNone(self.tables.current)
        self.assertFalse(grid.tools.isVisible())
        self.assertTrue(self.editor.hasFocus())
        self.editor.undo()
        self.assertEqual(grid.model.rows, 4)
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), "")
        self.assertFalse(self.tables.views)
        self.assertFalse(self.win.dirty)

    def test_insert_between_tables_and_undo(self):
        previous = "| 甲 | 乙 |\n| --- | --- |\n| 1 | 2 |"
        source = previous + "\n\n" + previous
        self.load(source)
        self.editor.jump(3)
        self.tables.insert(2, 3)
        self.assertEqual(len(self.tables.views), 3)
        self.assertIs(self.tables.current, self.tables.views[1])
        self.editor.undo()
        self.assertIsNone(self.tables.current)
        self.assertEqual(self.editor.markdown(), source)
        self.assertEqual(len(self.tables.views), 2)

    def test_commands_and_history(self):
        self.click(1, 1)
        QTest.keyClick(self.cell, Qt.Key_Return, CTRL)
        self.assertEqual(self.grid.model.cells[2], ["", "", ""])
        self.cell.insertPlainText("新增")
        QTest.keyClick(self.cell, Qt.Key_Up, ALT)
        QTest.keyClick(self.cell, Qt.Key_Right, ALT)
        self.assertEqual(self.grid.model.cells[1][2], "新增")
        self.assertEqual(self.grid.model.alignments, ["left", "right", "center"])
        QTest.keyClick(self.cell, Qt.Key_Backspace, CTRL | SHIFT)
        self.assertNotIn("新增", self.editor.markdown())
        QTest.keyClick(self.cell, Qt.Key_Z, CTRL)
        self.assertIn("新增", self.editor.markdown())
        QTest.keyClick(self.cell, Qt.Key_Y, CTRL)
        self.assertNotIn("新增", self.editor.markdown())
        self.tables.command("col_before")
        self.tables.command("col_after")
        self.tables.command("delete_col")
        self.assertEqual(self.grid.model.cols, 4)
        self.tables.command("row_above")
        data = self.grid.model.cells
        self.tables.command("format")
        self.assertEqual(find_tables(self.editor.markdown())[0].cells, data)
        with patch.object(QApplication, "clipboard") as clipboard:
            self.tables.command("copy")
            clipboard.return_value.setText.assert_called_once_with(self.grid.raw)
        formatted = self.editor.markdown()
        self.tables.command("delete")
        self.assertEqual(self.editor.markdown(), "开头😀\n\n\n\n结尾")
        self.assertFalse(self.tables.views)
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), formatted)

    def test_resize_with_modal_confirmation(self):
        self.click(1, 1)
        QTest.mouseClick(self.grid.tools.grid_button, Qt.LeftButton)
        picker = self.grid.tools.picker
        picker.row_input.setText("5")
        picker.col_input.setText("4")
        QTest.keyClick(picker.col_input, Qt.Key_Return)
        self.assertEqual((self.grid.model.rows, self.grid.model.cols), (5, 4))
        previous = self.editor.markdown()
        for answer in (QMessageBox.No, QMessageBox.Yes):
            def respond():
                dialog = self.app.activeModalWidget()
                dialog.button(answer).click()

            QTimer.singleShot(20, respond)
            self.tables.resize_table(2, 2)
            self.assertIs(self.tables.current, self.grid)
            if answer == QMessageBox.No:
                self.assertEqual(self.editor.markdown(), previous)
        self.assertEqual((self.grid.model.rows, self.grid.model.cols), (2, 2))
        self.assertNotIn("已完成", self.editor.markdown())
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), previous)

    def test_column_alignment_and_modes(self):
        self.click(2, 0)
        QTest.mouseClick(self.grid.tools.alignment_buttons["right"], Qt.LeftButton)
        self.assertEqual(self.grid.model.alignments, ["right", "center", "right"])
        self.cell.selectAll()
        QTest.keyClick(self.cell, Qt.Key_B, CTRL)
        self.assertIn("**消息**", self.editor.markdown())
        self.cell.selectAll()
        self.cell.insertPlainText("A😀 B")
        self.cell.moveCursor(QTextCursor.Left)
        edited = self.editor.markdown()
        self.win.set_mode(1)
        self.assertFalse(self.tables.views)
        self.assertEqual(self.editor.textCursor().block().text().split("B")[0], "| A😀 ")
        self.assertEqual(self.editor.textCursor().positionInBlock(), 6)
        self.win.set_mode(2)
        self.assertIn("A😀 B", self.win.reader.toPlainText())
        self.win.set_mode(0)
        self.assertEqual(self.editor.markdown(), edited)
        self.editor.undo()
        self.assertEqual(self.tables.views[0].model.cells[2][0], "**消息**")
        self.editor.redo()
        self.assertEqual(self.editor.markdown(), edited)

    def assert_alignment(self, key):
        buttons = self.grid.tools.alignment_buttons
        self.assertIs(self.tables.current, self.grid)
        self.assertTrue(self.grid.tools.isVisible())
        self.assertTrue(self.cell.hasFocus())
        self.assertEqual([k for k, button in buttons.items() if button.isChecked()], [key])
        col = self.grid.col
        self.assertEqual(self.grid.model.alignments[col], key)
        # Inspect laid-out text, not just the Markdown model. Include the header,
        # multiline cells and the live QTextEdit where the caret is drawn.
        for row in range(self.grid.model.rows):
            doc = (self.cell.document() if row == self.grid.row else
                   self.grid._document(*self.grid._cell_key(row, col)))
            doc.size()
            block = doc.firstBlock()
            while block.isValid():
                line = block.layout().lineAt(0)
                rect = line.naturalTextRect()
                space = doc.textWidth() - rect.width()
                self.assertAlmostEqual(rect.left(), space * {"left": 0, "center": .5, "right": 1}[key],
                                       delta=2)
                block = block.next()

    def test_mouse_alignment_keeps_caret_and_only_changes_current_column(self):
        source = "前文😀\n\n1|标题|编号\n---| :------: |---:\n北京<br>上海|A|22\n\n结尾"
        self.load(source)
        self.click(0, 0)
        self.cell.moveCursor(QTextCursor.End)
        self.assert_alignment("left")
        buttons = self.grid.tools.alignment_buttons
        for key in ("center", "right", "left"):
            with self.subTest(key=key):
                QTest.mousePress(buttons[key], Qt.LeftButton)
                self.app.processEvents()
                self.assertTrue(self.cell.hasFocus())
                QTest.mouseRelease(buttons[key], Qt.LeftButton)
                self.app.processEvents()
                self.assert_alignment(key)
                self.assertEqual(self.cell.textCursor().position(), 1)
                self.assertEqual(self.grid.model.alignments[1:], ["center", "right"])
                self.assertEqual(self.editor.markdown().split("| :------:")[1],
                                 source.split("| :------:")[1])
                self.assertTrue(self.editor.markdown().startswith("前文😀\n\n1|标题|编号\n"))
        QTest.keyClicks(self.cell, "2")
        self.assertEqual(self.grid.model.cells[0][0], "12")
        QTest.keyClick(self.cell, Qt.Key_Tab)
        self.assert_alignment("center")
        self.click(1, 2)
        self.assert_alignment("right")

    def test_mouse_alignment_preserves_selection_and_survives_save(self):
        self.click(1, 1)
        self.cell.selectAll()
        buttons = self.grid.tools.alignment_buttons
        QTest.mouseClick(buttons["center"], Qt.LeftButton)
        self.assertFalse(self.win.dirty)
        QTest.mouseClick(buttons["right"], Qt.LeftButton)
        self.assert_alignment("right")
        self.assertEqual(self.cell.textCursor().selectedText(), "进行中")
        changed = self.editor.markdown()
        QTest.mouseClick(buttons["right"], Qt.LeftButton)
        self.editor.undo()
        self.assert_alignment("center")
        self.assertEqual(self.editor.markdown(), SOURCE)
        self.editor.redo()
        self.assert_alignment("right")
        self.assertEqual(self.editor.markdown(), changed)
        name = Path(self.tmp.name) / "对齐.md"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(name), "")):
            self.assertTrue(self.win.save())
        self.load(Document.load(name).text)
        self.click(0, 1)
        self.assert_alignment("right")

    def test_escaped_and_missing_columns_and_dismissal(self):
        self.load("名称|备注|编号\n---|---|---\n文字|详情")
        self.click(0, 0)
        self.cell.selectAll()
        self.cell.insertPlainText("# 说明")
        self.click(1, 2)
        self.cell.insertPlainText("结尾\\")
        self.assertEqual(self.grid.model.cells, [["# 说明", "备注", "编号"], ["文字", "详情", "结尾\\"]])
        self.load(self.editor.markdown())
        self.click(1, 2)
        QTest.keyClick(self.cell, Qt.Key_Escape)
        self.assertFalse(self.win.dirty)
        self.assertFalse(self.editor.document().isUndoAvailable())

    def test_scroll_after_reflowing_tables_in_long_document(self):
        table = "| A | B |\n| --- | --- |\n| foo | " + "更多介绍，请阅读安装说明。" * 6 + " |"
        tasks = "\n".join("- [ ] " + "这段说明文字在较窄的窗口里会换行。" * 5 for _ in range(25))
        source = (table + "\n\n" + tasks + "\n\n") * 5 + "- [ ] 文档末尾"
        self.load(source)
        ed = self.editor
        doc = ed.document()
        self.assertEqual(len(self.tables.views), 5)
        for width in (840, 1200):
            self.win.resize(width, 780)
            self.app.processEvents()
            self.app.processEvents()
            doc.documentLayout().documentSize()
            missing = [i for i in range(doc.blockCount())
                       if not doc.findBlockByNumber(i).layout().lineCount()]
            self.assertEqual(missing, [])
            bar = ed.verticalScrollBar()
            for y in range(0, bar.maximum(), ed.viewport().height() // 2):
                bar.setValue(y)
                self.app.processEvents()
            bar.setValue(bar.maximum())
            self.app.processEvents()
            self.assertIn(doc.lastBlock().position() + 3, [pos for _, pos in ed._boxes])
            bar.setValue(0)
        self.assertEqual(ed.markdown(), source)
        self.assertFalse(self.win.dirty)
        self.assertFalse(doc.isUndoAvailable())

    def test_two_tables_scrolling_and_search(self):
        self.load(SOURCE + "\n\n" + SOURCE)
        self.assertEqual(len(self.tables.views), 2)
        self.editor.setTextCursor(self.editor.document().find("进行中"))
        self.assertEqual(self.grid.highlighted, {(1, 1)})
        self.assertFalse(self.tables.views[1].highlighted)
        self.click(1, 1)
        self.tables.resize_table(30, 12)
        self.win.toggle_theme()
        self.win.zoom(1)
        self.app.processEvents()
        self.tables.activate(self.grid, 27, 11)
        self.assertGreater(self.grid.bar.value(), 0)
        self.assertGreater(self.editor.verticalScrollBar().value(), 0)
        self.assertTrue(self.editor.viewport().rect().contains(
            self.grid.cell.geometry().center() + self.grid.pos()))
        self.cell.insertPlainText("末列")
        self.assertEqual(self.grid.model.cells[27][11], "末列")
        self.assertEqual(self.tables.views[1].model.cells[1][1], "进行中")
        self.assertTrue(self.editor.markdown().endswith(SOURCE))
