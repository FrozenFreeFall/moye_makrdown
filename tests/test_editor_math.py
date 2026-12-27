"""Math previews must leave the editable Markdown and its undo history intact."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from editor import Editor
from highlight import units


class EditorMathTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ed = Editor()
        self.addCleanup(self.ed.deleteLater)
        self.addCleanup(self.ed.close)
        self.ed.resize(760, 480)
        self.ed.apply_style(17, False, False)
        self.ed.load("")
        self.ed.show()
        self.app.processEvents()

    def visible(self, row, char):
        block = self.ed.document().findBlockByNumber(row)
        pos = units(block.text()[:block.text().index(char)])
        for span in block.layout().formats():
            if span.start <= pos < span.start + span.length:
                return span.format.foreground().color().alpha() > 0
        return True

    def test_insert_click_edit_and_undo(self):
        ed = self.ed
        formula = "$$\nx^2 + y^2 = r^2\n$$"
        ed.insert_block(formula)
        self.app.processEvents()
        self.assertEqual(ed.textCursor().blockNumber(), 3)
        self.assertFalse(self.visible(1, "x"))

        # Transparent text alone would produce a blank page. Click the rendered ink.
        image = ed.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        middle = image.width() // 2
        paper = image.pixelColor(middle, image.height() - 1)
        ink = [QPoint(round(x / scale), round(y / scale))
               for y in range(round(ed.cursorRect().top() * scale))
               for x in range(middle - 40, middle + 40)
               if image.pixelColor(x, y) != paper]
        self.assertGreater(len(ink), 20)
        QTest.mouseClick(ed.viewport(), Qt.LeftButton, pos=ink[len(ink) // 2])
        self.assertEqual(ed.textCursor().blockNumber(), 1)
        self.assertTrue(ed.textCursor().atBlockEnd())
        for row in (0, 2, 1):
            ed.jump(row)
            self.app.processEvents()
            self.assertTrue(self.visible(1, "x"))
        ed.insertPlainText("+1")
        ed.jump(3)
        self.app.processEvents()
        self.assertFalse(self.visible(1, "x"))
        self.assertEqual(ed.markdown(), formula.replace("r^2", "r^2+1") + "\n")
        ed.undo()
        self.assertEqual(ed.markdown(), formula + "\n")
        ed.undo()
        self.assertEqual(ed.markdown(), "")

    def test_edit_delimiters_after_prose_and_shift_rows(self):
        ed = self.ed
        text = "上文\n$$\n" + r"\frac{a}{b}" + "\n$$\n下文"
        ed.load(text)
        ed.jump(4)
        self.assertFalse(self.visible(2, "a"))
        ed.jump(3)
        QTest.keyClick(ed, Qt.Key_Backspace)
        ed.jump(4)
        self.assertTrue(self.visible(2, "a"))
        ed.jump(3)
        ed.insertPlainText("$")
        ed.jump(0)
        ed.insertPlainText("\n新增一行")
        self.assertFalse(self.visible(3, "a"))
        self.assertTrue(self.visible(5, "下"))
        ed.undo()
        self.assertEqual(ed.markdown(), text)
        self.assertFalse(self.visible(2, "a"))

    def test_inline_and_display_source_switch(self):
        text = "😀 半径 $r^2$，代码 `$a$`，转义 \\$b\\$。\n\n$$x^2$$\n"
        self.ed.load(text)
        self.ed.jump(3)
        for source in (False, True, False):
            self.ed.apply_style(20, True, source)
            self.app.processEvents()
            self.assertEqual(self.visible(0, "r"), source)
            self.assertTrue(self.visible(0, "a"))
            self.assertTrue(self.visible(0, "b"))
            self.assertEqual(self.visible(2, "x"), source)
        self.ed.jump(0)
        self.assertTrue(self.visible(0, "r"))
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())

    def test_code_unclosed_and_unsupported_math_stay_visible(self):
        text = "~~~text\n$$\nx^2\n$$\n~~~\n\n$$\\input{file}$$\n\n$$\ny^2\n"
        self.ed.load(text)
        self.ed.jump(10)
        self.app.processEvents()
        for row, char in [(2, "x"), (6, "i"), (9, "y")]:
            self.assertTrue(self.visible(row, char))
        self.assertEqual(self.ed.markdown(), text)
