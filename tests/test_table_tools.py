import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMainWindow, QTextEdit, QVBoxLayout, QWidget

from table_tools import SizePicker, TableTools
from ui import stylesheet


class TableToolsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QMainWindow()
        self.window.setStyleSheet(stylesheet(False))
        panel = QWidget()
        self.window.setCentralWidget(panel)
        layout = QVBoxLayout(panel)
        self.tools = TableTools(panel)
        layout.addWidget(self.tools)
        self.editor = QTextEdit()
        layout.addWidget(self.editor)
        self.window.resize(490, 460)
        self.window.show()
        self.window.activateWindow()
        self.editor.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def test_alignments_and_more_leave_focus_on_editor(self):
        log = []
        self.tools.aligned.connect(log.append)
        self.tools.more.connect(log.append)
        self.tools.configure(4, 3, "center", False)
        self.assertEqual(self.tools.height(), 38)
        self.assertTrue(self.tools.alignment_buttons["center"].isChecked())
        QTest.mouseClick(self.tools.alignment_buttons["right"], Qt.MouseButton.LeftButton)
        self.assertFalse(self.tools.alignment_buttons["center"].isChecked())
        self.assertTrue(self.tools.alignment_buttons["right"].isChecked())
        QTest.mouseClick(self.tools.more_button, Qt.MouseButton.LeftButton)
        self.assertEqual(log[0], "right")
        self.assertIsInstance(log[1], QPoint)
        self.assertTrue(self.editor.hasFocus())

    def test_hover_and_choose_grid_size(self):
        chosen = []
        self.tools.resized.connect(lambda r, c: chosen.append((r, c)))
        self.tools.configure(3, 3, "left", False)
        QTest.mouseClick(self.tools.grid_button, Qt.MouseButton.LeftButton)
        picker = self.tools.picker
        self.app.processEvents()
        self.assertTrue(picker.isVisible())
        self.assertEqual(picker.row_input.text(), "3")
        point = QPoint(5 * picker.grid.pitch + 4, 7 * picker.grid.pitch + 6)
        QTest.mouseMove(picker.grid, point)
        self.assertEqual((picker.row_input.text(), picker.col_input.text()), ("8", "6"))
        self.assertFalse(chosen)
        QTest.mouseClick(picker.grid, Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertEqual(chosen, [(8, 6)])
        self.assertFalse(picker.isVisible())
        self.assertFalse(self.tools.grid_button.isChecked())
        self.assertTrue(self.editor.hasFocus())

    def test_manual_dimensions_and_validation(self):
        self.window.setStyleSheet(stylesheet(True))
        picker = SizePicker(self.window, 4, 4, True)
        chosen = []
        picker.chosen.connect(lambda r, c: chosen.append((r, c)))
        screen = self.window.screen().availableGeometry()
        picker.popup(screen.bottomRight())
        self.app.processEvents()
        self.assertTrue(screen.contains(picker.geometry()))
        picker.row_input.clear()
        self.assertFalse(picker.confirm.isEnabled())
        picker.row_input.setText("1001")
        self.assertFalse(picker.confirm.isEnabled())
        picker.row_input.setText("110")
        picker.col_input.setText("0")
        self.assertFalse(picker.confirm.isEnabled())
        picker.col_input.setText("74")
        self.assertTrue(picker.confirm.isEnabled())
        QTest.keyClick(picker.col_input, Qt.Key.Key_Return)
        self.assertEqual(chosen, [(110, 74)])
        self.assertFalse(picker.isVisible())

    def test_cancel_and_reopen(self):
        log = []
        self.tools.resized.connect(lambda r, c: log.append((r, c)))
        self.tools.grid_button.click()
        self.tools.picker.row_input.setText("8")
        QTest.keyClick(self.tools.picker.row_input, Qt.Key.Key_Escape)
        self.assertFalse(self.tools.picker.isVisible())
        self.assertFalse(log)
        self.tools.configure(5, 6, "left", False)
        self.tools.grid_button.click()
        self.tools.picker.confirm.click()
        self.assertEqual(log, [(5, 6)])
