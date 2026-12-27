"""Exercise mixed HTML/Markdown in the editable, source-preserving surface."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QColor, QHelpEvent, QImage, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolTip

from editor import Editor
from html_preview import find_html


class EditorHtmlTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.base = Path(tmp.name)
        self.addCleanup(tmp.cleanup)
        self.ed = Editor()
        self.addCleanup(self.ed.deleteLater)
        self.addCleanup(self.ed.close)
        self.ed.resize(760, 540)
        self.ed.apply_style(17, False, False)
        self.ed.show()
        self.app.processEvents()

    def load(self, text):
        self.ed.load(text, self.base)
        self.ed.moveCursor(QTextCursor.End)
        self.app.processEvents()

    def hit(self, row):
        self.app.processEvents()
        self.ed.viewport().grab()
        for rect, scale, fragment, doc in self.ed._html_hits:
            if fragment.first == row:
                return rect, doc
        self.fail(f"Row {row} was not painted")

    def visible(self, row):
        block = self.ed.document().findBlockByNumber(row)
        ranges = block.layout().formats()
        return bool(ranges[0].format.foreground().color().alpha())

    def test_local_picture_width_alignment_tooltip_and_source_reveal(self):
        text = ('<p align="center">\n'
                '    <img src="LumaCut-Windows.png" width="60%" alt="软件界面" title="界面提示" />\n'
                '</p>\n下方仍能编辑')
        image = QImage(650, 200, QImage.Format_RGB32)
        ink = QColor("#129178")
        image.fill(ink)
        self.assertTrue(image.save(str(self.base / "LumaCut-Windows.png")))
        self.load(text)
        for width in (720, 390):
            self.ed.resize(width, 400)
            rect, doc = self.hit(0)
            self.assertFalse(any(self.visible(n) for n in range(3)))
            self.assertTrue(self.visible(3))
            view = self.ed.viewport().grab().toImage()
            scale = view.devicePixelRatio()
            point = rect.center().toPoint()
            y = round(18 * scale)
            columns = [x for x in range(view.width()) if view.pixelColor(x, y) == ink]
            self.assertAlmostEqual(len(columns) / scale, (self.ed.viewport().width() - 20) * .6, delta=2)
            self.assertAlmostEqual((columns[0] + columns[-1]) / (2 * scale), point.x(), delta=3)
            with patch.object(QToolTip, "showText") as tooltip:
                event = QHelpEvent(QEvent.ToolTip, point, self.ed.viewport().mapToGlobal(point))
                self.app.sendEvent(self.ed.viewport(), event)
                self.assertIn("界面提示", tooltip.call_args.args[1])
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=point)
        self.assertTrue(all(self.visible(n) for n in range(3)))
        self.ed.jump(3)
        self.assertFalse(self.visible(1))
        self.ed.apply_style(18, True, True)
        self.assertTrue(self.visible(1))
        self.ed.apply_style(18, True, False)
        self.assertFalse(self.visible(1))
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())

    def test_inline_styles_entities_and_real_time_undo(self):
        text = '前文\n**加粗** <span style="color:red;font-size:20px">海南</span> &amp; H<sub>2</sub>O\n后文'
        self.load(text)
        rect, doc = self.hit(1)
        self.assertEqual(doc.toPlainText(), "加粗 海南 & H2O")
        self.assertEqual(doc.find("海南").charFormat().foreground().color(), QColor("red"))
        self.assertTrue(self.visible(0))
        self.assertTrue(self.visible(2))
        self.ed.setTextCursor(self.ed.document().find("海南"))
        self.assertTrue(self.visible(1))
        self.ed.insertPlainText("三亚")
        self.ed.jump(2)
        self.assertIn("三亚", self.hit(1)[1].toPlainText())
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), text)
        self.ed.jump(2)
        self.assertIn("海南", self.hit(1)[1].toPlainText())

    def test_code_and_tables_are_not_fragment_overlays(self):
        literal = ("~~~html\n<img src='x'>\n~~~\n\n    <b>缩进代码</b>\n\n"
                   "`<span>code</span>` \\<u>escaped</u> \\&amp;\n\n"
                   "|标题|\n|---|\n|foo<br>bar|\n")
        self.assertFalse(find_html(literal))
        self.assertEqual(set(find_html("前言\n<span>首行\n末行</span>\n后记")), {1, 2})
        self.assertEqual(set(find_html("&nbsp; &lt; &gt; &amp;\n文本")), {0})
        self.load(literal)
        self.assertEqual(len(self.ed.tables.views), 1)
        self.assertFalse(self.ed._html_hits)

    def test_disclosure_click_repositions_adjacent_markdown_table(self):
        text = ("<details><summary>标题</summary>\n详情文字\n</details>\n\n"
                "|甲|乙|\n|---|---|\n|1|2|\n")
        self.load(text)
        grid = self.ed.tables.views[0]
        initial = grid.y()
        rect, doc = self.hit(0)
        self.assertNotIn("详情文字", doc.toPlainText())
        link = next(p for x in range(2, 100, 2) for y in range(2, int(rect.height()), 2)
                    if self.ed._html_link(p := rect.topLeft() + QPointF(x, y)))
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=link.toPoint())
        self.assertIn("详情文字", self.hit(0)[1].toPlainText())
        self.assertGreater(grid.y(), initial)
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=link.toPoint())
        self.assertNotIn("详情文字", self.hit(0)[1].toPlainText())
        self.assertEqual(grid.y(), initial)
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())

    def test_hidden_tables_do_not_create_secondary_grids(self):
        for start, end in (("<!--", "-->"), ("<details><summary>标题</summary>", "</details>")):
            source = start + "\n| 列头 |\n| --- |\n| 数据 |\n" + end + "\n\n结束"
            self.load(source)
            self.assertFalse(self.ed.tables.views)
            self.assertNotIn("数据", self.hit(0)[1].toPlainText())
            self.assertEqual(self.ed.markdown(), source)

    def test_code_fence_inside_comments_does_not_hide_later_prose(self):
        self.load("<!--\n~~~\n-->\n# 标题\n")
        block = self.ed.document().findBlockByNumber(3)
        self.assertFalse(self.visible(3))
        self.assertEqual(block.userState(), 0)
        self.assertEqual(self.ed.highlighter.code_number(3), 0)

    def test_task_with_html_remains_interactive(self):
        text = "- [ ] 完成 <b>编辑</b>\n"
        self.load(text)
        self.hit(0)
        point = self.ed._boxes[0][0].center().toPoint()
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=point)
        self.assertEqual(self.ed.markdown(), text.replace("[ ]", "[x]"))
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), text)
