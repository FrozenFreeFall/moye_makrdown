import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pygments.token import Keyword, Name
from PySide6.QtWidgets import QApplication

from code_themes import THEMES, resolve_theme
from render import Reader, _keep_headings, export_html, export_pdf


MARKDOWN = """正文 `inline`

~~~kt
fun hello() = 42
~~~

    plain
"""


class RenderThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_reader_switches_all_themed_elements_independently_of_prose(self):
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.numbers = True
        doc = reader.document()
        for key in THEMES:
            dark = not THEMES[key].dark
            theme = resolve_theme(key, dark)
            with self.subTest(theme=key):
                reader.display(MARKDOWN, Path.cwd(), dark, 17, code_theme=theme)
                for word, color in (
                    ("正文", "#dce3e4" if dark else "#303a3c"),
                    ("inline", "#75cfba" if dark else "#16786c"),
                    ("Kotlin", theme.muted), ("复制代码", theme.accent), ("1", theme.muted),
                    ("fun", theme.colors[Keyword]), ("hello", theme.colors[Name.Function]),
                    ("plain", theme.foreground),
                ):
                    cursor = doc.find(word)
                    self.assertFalse(cursor.isNull(), word)
                    self.assertEqual(cursor.charFormat().foreground().color().name(), color, word)
                self.assertIn("Kotlin", reader.toPlainText())
                for word in ("Kotlin", "fun", "plain"):
                    cursor = doc.find(word)
                    cell = cursor.currentTable().cellAt(cursor).format().toTableCellFormat()
                    self.assertEqual(cell.background().color().name(), theme.background)
                    if word == "Kotlin":
                        self.assertEqual(cell.bottomBorderBrush().color().name(), theme.border)
                self.assertEqual(doc.find("复制代码").charFormat().anchorHref(), "moye-copy:0")
                self.assertEqual(reader._snippets, ["fun hello() = 42\n", "plain\n"])

    def test_reader_escapes_labels_and_keeps_numbering_out_of_source(self):
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.numbers = True
        source = "<div>\n\n</div>\n"
        reader.display("~~~<img>\n" + source + "~~~", Path.cwd(), False, 16,
                       code_theme=THEMES["github-dark"])
        self.assertIn("<img>", reader.toPlainText())
        self.assertIn("3  </div>", reader.toPlainText())
        self.assertEqual(reader._snippets, [source])

    def test_html_and_pdf_keep_code_palette_without_reader_controls(self):
        theme = THEMES["darcula"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            html, pdf = base / "out.html", base / "out.pdf"
            export_html(html, MARKDOWN, base, "Test", code_theme=theme)
            page = html.read_text(encoding="utf-8")
            self.assertIn(f"background-color:{theme.background}", page)
            self.assertIn(f"color:{theme.foreground}", page)
            self.assertIn(f'color:{theme.colors[Keyword]}">fun</span>', page)
            self.assertNotIn("moye-copy:", page)

            # Inspect the actual print document without requiring a PDF decoder.
            def check_print_document(doc):
                self.assertNotIn("复制代码", doc.toPlainText())
                for word, color in (("fun", theme.colors[Keyword]), ("plain", theme.foreground)):
                    fmt = doc.find(word).charFormat()
                    self.assertEqual(fmt.foreground().color().name(), color)
                    self.assertEqual(fmt.background().color().name(), theme.background)
                _keep_headings(doc)

            with patch("render._keep_headings", side_effect=check_print_document) as check:
                export_pdf(pdf, MARKDOWN, base, "Test", css="a,code {color:#141414;}",
                           code_theme=theme)
                check.assert_called_once()
            self.assertTrue(pdf.read_bytes().startswith(b"%PDF"))
