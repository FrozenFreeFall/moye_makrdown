"""Block quotes share the reader's layout while the editor keeps Markdown source."""
import os
from pathlib import Path
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from editor import Editor
from render import Reader


class EditorQuoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ed = Editor()
        self.ed.apply_style(17, False, False)
        self.ed.resize(380, 640)
        self.ed.show()
        self.addCleanup(self.ed.deleteLater)
        self.addCleanup(self.ed.close)

    def load(self, text):
        self.ed.load(text)
        self.ed.moveCursor(QTextCursor.End)
        self.app.processEvents()
        return self.ed.viewport().grab().toImage()

    def test_wrapped_and_consecutive_lines_share_reader_indent_and_border(self):
        text = "上文\n\n> " + "引用正文" * 16 + "\n> 下一行\n\n下文"
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        self.addCleanup(reader.close)
        reader.show()
        for width, dark in ((380, False), (540, True)):
            with self.subTest(width=width, dark=dark):
                self.ed.resize(width, 640)
                self.ed.apply_style(17, dark, False)
                reader.resize(width, 640)
                reader.display(text, Path.cwd(), dark, 17)
                image = self.load(text)
                reference = reader.viewport().grab().toImage()
                (rect, scale, fragment, preview), = self.ed._html_hits
                self.assertEqual((fragment.first, fragment.last), (2, 3))
                self.assertIn("下一行", preview.toPlainText())
                block = preview.find("引用正文").block()
                bounds = preview.documentLayout().blockBoundingRect(block)
                lines = block.layout()
                self.assertGreater(lines.lineCount(), 2)
                start = QTextCursor(reader.document().find("引用正文").block())
                expected = reader.cursorRect(start).left()
                self.assertGreater(expected, 8)
                for i in range(lines.lineCount()):
                    x = rect.left() + scale * (bounds.left() + lines.lineAt(i).x())
                    self.assertAlmostEqual(x, expected, delta=1)

                dpr = image.devicePixelRatio()
                y = round(reader.cursorRect(start).center().y() * reference.devicePixelRatio())
                stripe = reference.pixelColor(0, y)
                shade = reference.pixelColor(round(8 * reference.devicePixelRatio()), y)
                self.assertNotEqual(stripe, shade)
                top = round((rect.top() + scale * bounds.top()) * dpr)
                end = round((rect.top() + scale * bounds.bottom()) * dpr)
                for row in range(top, end):
                    self.assertEqual(image.pixelColor(round(3 * dpr), row), stripe)
                    self.assertEqual(image.pixelColor(round(8 * dpr), row), shade)
                self.assertEqual(self.ed.markdown(), text)
                self.assertFalse(self.ed.document().isUndoAvailable())

    def test_click_edit_undo_and_leave_quote(self):
        text = "上文\n\n> 引用正文\n\n下文"
        self.load(text)
        ed = self.ed
        point = ed._html_hits[0][0].center().toPoint()
        QTest.mouseClick(ed.viewport(), Qt.LeftButton, pos=point)
        self.app.processEvents()
        self.assertFalse(ed._html_hits)
        self.assertEqual(ed.textCursor().blockNumber(), 2)
        self.assertGreaterEqual(ed.textCursor().positionInBlock(), 2)
        pos = ed.textCursor().position()
        QTest.keyClicks(ed, "abc")
        self.assertEqual(ed.markdown(), text[:pos] + "abc" + text[pos:])
        ed.undo()
        ed.moveCursor(QTextCursor.End)
        self.app.processEvents()
        self.assertTrue(ed._html_hits)
        self.assertEqual(ed.markdown(), text)
        self.assertFalse(ed.document().isUndoAvailable())

    def test_source_mode_and_fenced_examples_stay_literal(self):
        text = "~~~md\n> 示例\n~~~\n\n> 第一段\n>\n> 第二段\n\n下文"
        self.load(text)
        for source in (True, False):
            self.ed.apply_style(17, False, source)
            self.app.processEvents()
            self.ed.viewport().grab()
            rows = [(fragment.first, fragment.last) for _, _, fragment, _ in self.ed._html_hits]
            self.assertEqual(rows, [] if source else [(4, 6)])
            self.assertEqual(self.ed.highlighter.code_number(1), 1)
            self.assertEqual(self.ed.markdown(), text)
            self.assertFalse(self.ed.document().isUndoAvailable())

    def test_click_wrapped_continuation_keeps_source_position(self):
        text = "上文\n\n> 第一行\n> " + "引用😀正文" * 12 + "结尾\n\n下文"
        self.load(text)
        ed = self.ed
        rect, scale, _, preview = ed._html_hits[0]
        target = preview.find("结尾")
        block = target.block()
        bounds = preview.documentLayout().blockBoundingRect(block)
        offset = target.selectionStart() - block.position()
        line = block.layout().lineForTextPosition(offset)
        self.assertGreater(line.lineNumber(), 1)
        local = QPointF(line.cursorToX(offset)[0], line.y() + line.height() / 2)
        point = rect.topLeft() + (bounds.topLeft() + local) * scale
        QTest.mouseClick(ed.viewport(), Qt.LeftButton, pos=point.toPoint())
        self.assertEqual(ed.textCursor().position(), ed.document().find("结尾").selectionStart())
        QTest.keyClicks(ed, "abc")
        self.assertEqual(ed.markdown(), text.replace("结尾", "abc结尾"))
        ed.undo()
        self.assertEqual(ed.markdown(), text)
