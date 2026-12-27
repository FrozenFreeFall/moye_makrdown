"""Test palette changes on live QTextDocuments, including fractional display scales."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pygments.token import Keyword, Name, String
from PySide6.QtGui import QAction, QImage, QPainter, QTextCursor
from PySide6.QtWidgets import QApplication

from code_themes import THEMES, resolve_theme
from editor import Editor
from gutter import Margin
from highlight import units


TEXT = """正文
~~~kt
fun greet() = "😀"

// note
~~~
~~~text
plain
~~~"""


class EditorThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ed = Editor()
        self.addCleanup(self.ed.deleteLater)
        self.addCleanup(self.ed.close)
        self.ed.resize(640, 480)
        self.ed.setViewportMargins(48, 0, 0, 0)
        self.ed.line_distance = 13
        self.ed.load(TEXT)

    def color(self, row, word):
        block = self.ed.document().findBlockByNumber(row)
        pos = units(block.text()[:block.text().index(word)])
        for span in block.layout().formats():
            if span.start <= pos < span.start + span.length:
                return span.format.foreground().color().name()
        self.fail(f"No format for {word}")

    def test_palette_changes_reuse_tokens_and_preserve_selection_and_undo(self):
        ed = self.ed
        selection = ed.document().find("greet")
        ed.setTextCursor(selection)
        with patch("highlight.code_tokens", side_effect=AssertionError("retokenized")):
            for key in THEMES:
                for source in (False, True):
                    with self.subTest(theme=key, source=source):
                        dark = not THEMES[key].dark
                        theme = resolve_theme(key, dark)
                        ed.apply_style(17, dark, source, code_theme=theme)
                        self.assertEqual(self.color(0, "正文"), ed.highlighter.ink)
                        self.assertEqual(self.color(1, "kt"), theme.accent)
                        if source:
                            self.assertEqual(self.color(1, "~"), theme.muted)
                        self.assertEqual(self.color(2, "fun"), theme.colors[Keyword])
                        self.assertEqual(self.color(2, "greet"), theme.colors[Name.Function])
                        self.assertEqual(self.color(2, "😀"), theme.colors[String])
                        self.assertEqual(self.color(7, "plain"), theme.foreground)
                        self.assertEqual(ed.textCursor().selectedText(), "greet")
                        self.assertEqual(ed.markdown(), TEXT)
                        self.assertFalse(ed.document().isUndoAvailable())
        ed.insertPlainText("hello")
        ed.apply_style(17, False, False, THEMES["darcula"])
        ed.undo()
        self.assertEqual(ed.markdown(), TEXT)

    def test_continuous_code_background_at_150_percent(self):
        ed = self.ed
        ed.show()
        for source, key in ((False, "darcula"), (True, "github-light")):
            theme = THEMES[key]
            ed.apply_style(17, not theme.dark, source, theme)
            self.app.processEvents()
            # Render at fractional scale even when the test machine is at 100%.
            image = QImage(960, 720, QImage.Format_RGB32)
            image.setDevicePixelRatio(1.5)
            image.fill(0xffffff if theme.dark else 0)
            with QPainter(image) as painter:
                painter.setRenderHint(QPainter.Antialiasing)
                ed._paint_blocks(painter)
            doc = ed.document()
            bounds = doc.documentLayout().blockBoundingRect
            top = bounds(doc.findBlockByNumber(1)).center().y()
            bottom = bounds(doc.findBlockByNumber(5)).center().y()
            pixels = {image.pixelColor(790, y).name()
                      for y in range(round(top * 1.5), round(bottom * 1.5))}
            self.assertEqual(pixels, {theme.background})

    def test_large_fence_reflows_once_and_keeps_scroll_position(self):
        ed = self.ed
        ed.show()
        text = "~~~kt\n" + 'val name = "Markleaf"\n' * 2000 + "~~~\n"
        ed.load(text)
        ed.apply_style(17, False, True)
        ed.jump(1240)
        self.app.processEvents()
        doc = ed.document()
        scroll = ed.verticalScrollBar().value()
        self.assertGreater(scroll, 0)
        hl = ed.highlighter
        original = hl.highlightBlock
        layout_active = set()

        def record(line):
            layout_active.add(doc.isLayoutEnabled())
            original(line)

        with patch.object(hl, "highlightBlock", record):
            ed.apply_style(17, False, True, THEMES["darcula"])
        self.app.processEvents()
        self.assertEqual(layout_active, {False})
        self.assertTrue(doc.isLayoutEnabled())
        self.assertEqual(ed.verticalScrollBar().value(), scroll)
        self.assertEqual(self.color(1240, "val"), THEMES["darcula"].colors[Keyword])
        self.assertEqual(ed.markdown(), text)
        self.assertFalse(doc.isModified())

    def test_margin_colors_and_numbering_after_edits(self):
        ed = self.ed
        action = QAction(ed)
        action.setCheckable(True)
        action.setChecked(True)
        margin = Margin(SimpleNamespace(ed=ed, w=SimpleNamespace(headings=[]), numbers=action))
        ed.show()
        for source, key in ((False, "github-dark"), (True, "github-light")):
            theme = THEMES[key]
            ed.apply_style(17, not theme.dark, source, theme)
            self.app.processEvents()
            image = margin.grab().toImage()
            doc = ed.document()
            y = doc.documentLayout().blockBoundingRect(doc.findBlockByNumber(3)).center().y()
            colors = {image.pixelColor(x, round(y * image.devicePixelRatio())).name()
                      for x in range(image.width())}
            self.assertIn(theme.background, colors)
            self.assertIn(theme.border, colors)
        self.assertEqual([ed.highlighter.code_number(n) for n in (2, 3, 4, 7)], [1, 2, 3, 1])
        ed.moveCursor(QTextCursor.Start)
        ed.insertPlainText("开头\n")
        self.assertEqual([ed.highlighter.code_number(n) for n in (3, 4, 5, 8)], [1, 2, 3, 1])
