"""Test palette changes on live QTextDocuments, including fractional display scales."""
import os
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pygments.token import Keyword, Name, String
from PySide6.QtGui import QAction, QFontMetricsF, QImage, QPainter, QTextCursor
from PySide6.QtWidgets import QApplication, QTextEdit

from code_syntax import CODE_PADDING, number_prefix
from code_themes import THEMES, resolve_theme
from editor import Editor
from gutter import Margin
from highlight import units
from render import Reader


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

    def make_margin(self):
        ed = self.ed
        action = QAction(ed)
        action.setCheckable(True)
        action.setChecked(True)
        margin = Margin(SimpleNamespace(ed=ed, w=SimpleNamespace(headings=[]), numbers=action))
        ed.show()
        return margin

    def test_margin_colors_and_numbering_after_edits(self):
        ed = self.ed
        margin = self.make_margin()
        for source, key in ((False, "github-dark"), (True, "github-light")):
            theme = THEMES[key]
            ed.apply_style(17, not theme.dark, source, theme)
            self.app.processEvents()
            image = margin.grab().toImage()
            doc = ed.document()
            y = doc.documentLayout().blockBoundingRect(doc.findBlockByNumber(3)).center().y()
            colors = {image.pixelColor(x, round(y * image.devicePixelRatio())).name()
                      for x in range(image.width())}
            if source:
                self.assertIn(theme.background, colors)
            else:
                self.assertNotIn(theme.background, colors)
                frame = ed.viewport().grab().toImage()
                self.assertEqual(frame.pixelColor(0, round(y * frame.devicePixelRatio())).name(),
                                 theme.background)
            self.assertNotIn(theme.border, colors)
        self.assertEqual([ed.highlighter.code_number(n) for n in range(9)], [0, 0, 1, 2, 3, 0, 0, 1, 0])
        ed.moveCursor(QTextCursor.Start)
        ed.insertPlainText("开头\n")
        self.assertEqual([ed.highlighter.code_number(n) for n in (3, 4, 5, 8)], [1, 2, 3, 1])

    def test_wrapped_line_number_matches_reader_font_spacing_and_baseline(self):
        ed = self.ed
        ed.setViewportMargins(120, 0, 0, 0)
        margin = self.make_margin()
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.numbers = True
        source = "~~~text\n" + "word " * 32 + "\nline" * 9 + "\n~~~"
        ed.load(source)
        ed.setTextCursor(QTextCursor(ed.document().findBlockByNumber(1)))
        for size, key in ((17, "monokai"), (26, "github-light")):
            theme = THEMES[key]
            reader.display(source, Path.cwd(), False, size, code_theme=theme)
            ed.apply_style(size, False, False, theme)
            self.app.processEvents()
            first = ed.document().findBlockByNumber(1)
            self.assertGreater(first.layout().lineCount(), 1)
            font = reader.document().find("1  word").charFormat().font()
            span = first.layout().formats()[0]
            self.assertEqual(span.format.font().pixelSize(), font.pixelSize())
            self.assertEqual(span.format.font().families(), font.families())
            metrics = QFontMetricsF(font)
            rect = ed.document().documentLayout().blockBoundingRect(first)
            line = first.layout().lineAt(0)
            baseline = rect.top() + line.y() + line.ascent() - ed.verticalScrollBar().value()
            image = ed.viewport().grab().toImage()
            scale = image.devicePixelRatio()
            # Inspect the units column and its trailing gap, including the continuation.
            inset = CODE_PADDING + metrics.horizontalAdvance(number_prefix(1, 10))
            self.assertAlmostEqual(ed.cursorRect(QTextCursor(first)).left(), inset, delta=1)
            self.assertEqual(ed.cursorForPosition(ed.cursorRect(QTextCursor(first)).center()).position(),
                             first.position())
            left = round(scale * (inset - metrics.horizontalAdvance("1  ")))
            points = [(x / scale, y / scale) for x in range(left, round(scale * (inset - 2)))
                      for y in range(round(scale * (baseline - line.ascent())), round(scale * (baseline + line.height())))
                      if image.pixelColor(x, y).name() != theme.background]
            self.assertTrue(points)
            ink = metrics.tightBoundingRect("1")
            self.assertAlmostEqual(min(x for x, _ in points),
                                   inset - metrics.horizontalAdvance("1  ") + ink.left(), delta=2)
            self.assertAlmostEqual(min(y for _, y in points), baseline + ink.top(), delta=2)
            self.assertLessEqual(max(y for _, y in points), baseline + 2)
            self.assertEqual(ed.markdown(), source)
            self.assertFalse(ed.document().isUndoAvailable())

    def test_long_code_stays_inside_viewport_with_and_without_numbers(self):
        ed = self.ed
        margin = self.make_margin()
        ed.resize(384, 640)
        ed.apply_style(17, False, False)
        text = "prose\n~~~text\n" + "a" * 130 + "\n~~~"
        ed.load(text)
        for enabled in (True, False, True):
            margin.owner.numbers.setChecked(enabled)
            self.app.processEvents()
            ed.viewport().grab()
            block = ed.document().findBlockByNumber(2)
            layout = block.layout()
            self.assertGreater(layout.lineCount(), 1)
            for i in range(layout.lineCount()):
                line = layout.lineAt(i)
                self.assertEqual(line.x(), layout.lineAt(0).x())
                self.assertGreaterEqual(line.x(), CODE_PADDING)
                self.assertLessEqual(line.x() + line.naturalTextWidth(), ed.viewport().width())
            self.assertEqual(ed.markdown(), text)
            self.assertFalse(ed.document().isUndoAvailable())
        ed.load("~~~text\nabc\n~~~")
        self.assertEqual(ed.lineWrapMode(), QTextEdit.WidgetWidth)

    def test_empty_and_unclosed_fence_match_reader(self):
        source = "~~~kt\n~~~\n\n~~~kt\nfirst\n\nthird\n"
        self.ed.load(source)
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.numbers = True
        reader.display(source, Path.cwd(), False, 17)
        self.assertEqual(reader.toPlainText().count("1  "), 1)
        self.assertEqual([self.ed.highlighter.code_number(n) for n in range(8)],
                         [0, 0, 0, 0, 1, 2, 3, 0])
