"""Exercise the in-place table of contents through the main editor."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main import AppWindow
from render import _page
from storage import Document


class EditorTocTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.win = AppWindow(Path(self.tmp.name))
        self.ed = self.win.editor
        self.win.resize(1120, 780)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def marker_visible(self, row):
        self.app.processEvents()
        block = self.ed.document().findBlockByNumber(row)
        pos = block.text().lower().index("toc")
        for span in block.layout().formats():
            if span.start <= pos < span.start + span.length:
                return span.format.foreground().color().alpha() > 0
        return True

    def test_cursor_and_source_mode_preserve_markers(self):
        text = "[TOC]\n\n[[tOc]]\n\n# 章节\n"
        self.win.load(Document(text))
        self.ed.jump(5)
        for row in (0, 2):
            self.assertFalse(self.marker_visible(row))
            self.ed.jump(row)
            self.assertTrue(self.marker_visible(row))
            self.ed.jump(5)
            self.assertFalse(self.marker_visible(row))
        for mode in (1, 0):
            self.win.set_mode(mode)
            for row in (0, 2):
                self.assertEqual(self.marker_visible(row), mode == 1)
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())
        self.assertFalse(self.win.dirty)

    def test_insert_without_headings_draws_a_hint(self):
        self.win.load(Document(""))
        self.ed.insert_block("[TOC]")
        QTest.qWait(350)  # Follow the same automatic outline refresh as the insert menu.
        self.assertFalse(self.marker_visible(0))
        # A hidden marker alone would leave a blank first block.
        image = self.ed.viewport().grab().toImage()
        bottom = round(self.ed.cursorRect().top() * image.devicePixelRatio())
        paper = image.pixelColor(image.width() - 1, 0)
        ink = sum(image.pixelColor(x, y) != paper for y in range(bottom // 2, bottom - 4)
                  for x in range(40, min(image.width(), 320)))
        self.assertGreater(ink, 25)
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), "")

    def test_layout_tracks_heading_edits_and_undo(self):
        def height():
            self.win.analyze()
            self.app.processEvents()
            doc = self.ed.document()
            return doc.documentLayout().blockBoundingRect(doc.firstBlock()).height()

        text = "[TOC]\n\n# 一\n"
        self.win.load(Document(text))
        self.ed.jump(3)
        original = height()
        added = "## 二\n\n三\n---\n"
        self.ed.insertPlainText(added)
        self.assertGreater(height(), original)
        self.assertEqual(self.ed.markdown(), text + added)
        self.ed.undo()
        self.assertEqual(height(), original)
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.win.dirty)

    def test_code_prose_and_heading_are_not_placeholders(self):
        text = "~~~text\n[TOC]\n~~~\n\n    [[toc]]\n\n正文 [TOC] 示例\n\n# [TOC]\n\n[TOC]\n---\n"
        self.win.load(Document(text))
        self.ed.jump(12)
        for row in (1, 4, 6, 8, 10):
            self.assertTrue(self.marker_visible(row))

    def test_adjacent_prose_click_duplicate_and_edit_marker(self):
        text = "上文\n[TOC]\n下文\n# 主标题\n## 同名\n\n## 同名\n"
        self.win.load(Document(text))
        self.app.processEvents()
        self.assertFalse(self.marker_visible(1))
        links = self.ed._toc_links
        self.assertEqual([action for _, _, action in links], [("jump", n) for n in (3, 4, 6)])
        self.assertLess(links[0][0].left(), links[1][0].left())
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=links[2][0].center().toPoint())
        self.assertEqual(self.ed.textCursor().blockNumber(), 6)
        self.app.processEvents()
        doc = self.ed.document()
        header = doc.documentLayout().blockBoundingRect(doc.findBlockByNumber(1)).topLeft()
        QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=(header + QPointF(10, 12)).toPoint())
        self.assertTrue(self.marker_visible(1))
        self.assertFalse(doc.isUndoAvailable())
        self.assertEqual(self.ed.markdown(), text)
        html = _page(text, Path(self.tmp.name), "")[0]
        self.assertIn('href="#同名-1"', html)
        self.assertNotIn("[TOC]", html)

    def test_long_outline_paging_and_jump(self):
        text = "[TOC]\n\n" + "\n".join(f"## 章节 {n}" for n in range(60))
        self.win.load(Document(text))
        self.app.processEvents()

        def click(action):
            box = next(box for box, _, value in self.ed._toc_links if value == action)
            QTest.mouseClick(self.ed.viewport(), Qt.LeftButton, pos=box.center().toPoint())
            self.app.processEvents()

        click(("page", 1))
        click(("jump", 50))
        self.assertEqual(self.ed.textCursor().block().text(), "## 章节 48")
        self.assertEqual(self.ed.markdown(), text)
        self.assertFalse(self.ed.document().isUndoAvailable())
