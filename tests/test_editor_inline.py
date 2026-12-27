"""Live inline previews must preserve the source buffer and native undo history."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextCharFormat
from PySide6.QtWidgets import QApplication

from editor import Editor
from highlight import units
from render import parser


ALIGN = QTextCharFormat.VerticalAlignment
EXAMPLE = "高亮:==海南==，下/下标:~不错~,^xx^"


class EditorInlineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ed = Editor()
        self.addCleanup(self.ed.deleteLater)
        self.addCleanup(self.ed.close)
        self.ed.resize(720, 400)
        self.ed.apply_style(17, False, False)

    def fmt(self, word, row=0, editor=None):
        block = (editor or self.ed).document().findBlockByNumber(row)
        pos = units(block.text()[:block.text().index(word)])
        for span in block.layout().formats():
            if span.start <= pos < span.start + span.length:
                return QTextCharFormat(span.format)
        self.fail(f"No format at {word!r} in {block.text()!r}")

    def test_active_line_and_preview_keep_the_same_content_styles(self):
        text = "😀" + EXAMPLE + "\n下一行"
        self.ed.load(text)
        for dark in (False, True):
            self.ed.apply_style(20, dark, False)
            for row in (0, 1):
                self.ed.jump(row)
                for marker in ("==", "~", "^"):
                    self.assertEqual(self.fmt(marker).foreground().color().alpha(), 255 if row == 0 else 0)
                self.assertEqual(self.fmt("海南").background().color().name(), "#ffe793")
                self.assertEqual(self.fmt("不错").verticalAlignment(), ALIGN.AlignSubScript)
                self.assertEqual(self.fmt("xx").verticalAlignment(), ALIGN.AlignSuperScript)
                self.assertEqual(self.fmt("，").background().style(), Qt.NoBrush)
        self.ed.apply_style(17, False, True)
        for marker in ("==", "~", "^"):
            self.assertEqual(self.fmt(marker).foreground().color().alpha(), 255)
        self.assertEqual(self.fmt("海南").background().style(), Qt.NoBrush)
        self.assertEqual(self.fmt("不错").verticalAlignment(), ALIGN.AlignNormal)
        self.assertEqual(self.fmt("xx").verticalAlignment(), ALIGN.AlignNormal)
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())

    def test_wrap_undo_and_incomplete_input(self):
        for token, alignment in (("==", ALIGN.AlignNormal), ("~", ALIGN.AlignSubScript),
                                 ("^", ALIGN.AlignSuperScript)):
            self.ed.load("海南")
            self.ed.selectAll()
            self.ed.wrap(token)
            self.assertEqual(self.ed.markdown(), token + "海南" + token)
            self.assertEqual(self.fmt("海南").verticalAlignment(), alignment)
            self.assertEqual(self.fmt("海南").background().style() != Qt.NoBrush, token == "==")
            self.ed.undo()
            self.assertEqual(self.ed.markdown(), "海南")
            self.ed.load(token + "海南")
            self.assertEqual(self.fmt("海南").background().style(), Qt.NoBrush)
            self.assertEqual(self.fmt("海南").verticalAlignment(), ALIGN.AlignNormal)

    def test_code_escapes_formulas_and_strikethrough(self):
        text = (r"\==原样== \~下~ \^上^ ~~删除~~ `==示例== ~代码~ ^code^`"
                "\n~~~text\n" + EXAMPLE + "\n~~~\n$x^2$，^次数^ H~2~O\n~a b~ ^c d^")
        self.ed.load(text)
        self.ed.jump(4)
        self.assertTrue(self.fmt("删除").fontStrikeOut())
        self.assertEqual(self.fmt("原样").background().style(), Qt.NoBrush)
        self.assertEqual(self.fmt("示例").background().color().name(), self.ed.highlighter.paper)
        self.assertEqual(self.fmt("海南", 2).background().style(), Qt.NoBrush)
        for word, row in (("下", 0), ("上", 0), ("代码", 0), ("code", 0), ("不错", 2),
                          ("xx", 2), ("2", 4), ("a b", 5), ("c d", 5)):
            self.assertEqual(self.fmt(word, row).verticalAlignment(), ALIGN.AlignNormal)
        self.assertEqual(self.fmt("次数", 4).verticalAlignment(), ALIGN.AlignSuperScript)
        self.assertEqual(self.fmt("2~O", 4).verticalAlignment(), ALIGN.AlignSubScript)

    def test_separate_highlights_and_bold(self):
        text = "==甲==，==乙==，**==海南==**"
        self.ed.load(text)
        for name in "甲乙海":
            self.assertEqual(self.fmt(name).background().color().name(), "#ffe793")
        self.assertEqual(self.fmt("，").background().style(), Qt.NoBrush)
        self.assertEqual(self.fmt("海南").fontWeight(), QFont.Bold)
        html = parser().render(text)
        self.assertIn('class="highlight">甲</span>，<span class="highlight">乙</span>', html)

    def test_table_display_and_cell_input(self):
        text = "| 标题 |\n| --- |\n| " + EXAMPLE + " |"
        self.ed.load(text)
        grid = self.ed.tables.views[0]
        doc = grid._document(*grid._cell_key(1, 0))
        self.assertEqual(doc.toPlainText(), "高亮:海南，下/下标:不错,xx")
        self.assertEqual(doc.find("不错").charFormat().verticalAlignment(), ALIGN.AlignSubScript)
        self.ed.tables.activate(grid, 1, 0)
        self.app.processEvents()
        self.assertEqual(self.fmt("海南", editor=grid.cell).background().color().name(), "#ffe793")
        self.assertEqual(self.fmt("xx", editor=grid.cell).verticalAlignment(), ALIGN.AlignSuperScript)
        self.assertEqual(self.ed.markdown(), text)
