"""End-to-end theme selection, document state and both export menus."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pygments.token import Keyword
from PySide6.QtCore import QTimer
from PySide6.QtGui import QFontMetricsF, QTextCursor
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from code_syntax import CODE_PADDING, COLORS, language_label
from code_themes import THEMES, resolve_theme
from main import AppWindow
from publish import Styles, rich_mime


SOURCE = '# 文章\n\n~~~kt\nfun hello() = "你好 😀"\n~~~\n'


class CodeThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "one.md"
        self.file.write_text(SOURCE, encoding="utf8")
        self.win = self.window()

    def window(self):
        w = AppWindow(self.root / "settings", self.file)
        w.show()
        self.app.processEvents()

        def close():
            w.dirty = False
            for tab in w.tabs.ordered():
                tab.dirty = False
            w.close()
            w.deleteLater()
            self.app.processEvents()

        self.addCleanup(close)
        return w

    def test_palettes_and_fallback(self):
        self.assertEqual(len(THEMES), 12)
        for key, theme in THEMES.items():
            self.assertEqual(set(theme.colors), set(COLORS))
            if key != "default":
                self.assertIs(resolve_theme(key, not theme.dark), theme)
        for dark in (False, True):
            self.assertEqual(resolve_theme("obsolete-key", dark).dark, dark)
            self.assertEqual(resolve_theme("obsolete-key", dark).key, "default")
        self.assertEqual(language_label("kt title=abc"), "Kotlin")
        self.assertEqual(language_label("js"), "JavaScript")
        self.assertEqual(language_label("text"), "纯文本")

    def assert_reader(self, reader, theme):
        keyword = reader.document().find("fun")
        self.assertFalse(keyword.isNull())
        self.assertEqual(keyword.charFormat().foreground().color().name(), theme.colors[Keyword])

    def test_line_number_menus_stay_in_sync_with_reader_and_split_preview(self):
        w = self.win
        self.assertEqual(w.tools.numbers.isChecked(), w.reader.numbers)
        w.tabs.preview()
        w.tools.numbers.setChecked(True)
        self.assertTrue(w.publishing.number_action.isChecked())
        self.assertIn("1  fun", w.tabs.reader.toPlainText())
        w.set_mode(2)
        self.assertIn("1  fun", w.reader.toPlainText())
        w.publishing.number_action.setChecked(False)
        self.assertFalse(w.tools.numbers.isChecked())
        self.assertNotIn("1  fun", w.reader.toPlainText())
        self.assertNotIn("1  fun", w.tabs.reader.toPlainText())
        self.assertFalse(w.dirty)
        w.settings.setValue("codeNumbers", True)
        restored = self.window()
        self.assertFalse(restored.tools.numbers.isChecked())
        restored.settings.remove("output/numbers")
        legacy = self.window()
        self.assertTrue(legacy.reader.numbers)
        self.assertTrue(legacy.tools.numbers.isChecked())

    def test_line_numbers_fit_inside_edit_mode_at_maximum_zoom(self):
        w = self.win
        w.resize(820, 680)
        w.zoom(20)
        w.tools.numbers.setChecked(True)
        self.app.processEvents()
        initial = w.editor.viewport().x()
        w.editor.load("~~~\n" + "line\n" * 1000 + "~~~")
        self.app.processEvents()
        font = w.editor.highlighter.code_text.font()
        required = QFontMetricsF(font).horizontalAdvance("1000  ") + CODE_PADDING
        first = QTextCursor(w.editor.document().findBlockByNumber(1))
        self.assertAlmostEqual(w.editor.cursorRect(first).left(), required, delta=1)
        self.assertEqual(w.editor.viewport().x(), initial)
        w.tools.numbers.setChecked(False)
        self.app.processEvents()
        self.assertEqual(w.editor.viewport().x(), initial)
        self.assertEqual(w.editor.cursorRect(first).left(), CODE_PADDING)

        # The separate source mode keeps its existing external gutter.
        w.tabs.preview()
        w.tools.numbers.setChecked(True)
        self.app.processEvents()
        self.assertGreaterEqual(w.tools.margin.width(), required)
        self.assertGreaterEqual(w.tools.margin.x(), 0)
        self.assertEqual(w.editor.cursorRect(first).left(), 0)

    def test_view_menu_applies_across_windows_and_persists(self):
        w = self.win
        other = self.window()
        w.set_mode(2)
        view = next(a.menu() for a in w.menus.actions() if a.text() == "视图")
        action = next(a for a in view.actions() if a.text() == "代码主题…")
        self.assertTrue(action.isEnabled())

        def select():
            dialog = self.app.activeModalWidget()
            try:
                dialog.themes.setCurrentItem(dialog.items["darcula"])
                dialog.apply.click()
                dialog.themes.setCurrentItem(dialog.items["github-dark"])
            finally:
                dialog.reject()

        QTimer.singleShot(0, select)
        action.trigger()
        theme = THEMES["darcula"]
        self.assert_reader(w.reader, theme)
        self.assertIs(other.editor.highlighter.code_theme, theme)
        self.assertIs(self.window().code_theme, theme)
        w.toggle_theme()
        self.assert_reader(w.reader, theme)
        w.set_code_theme("default")
        self.assert_reader(w.reader, resolve_theme("default", True))
        self.assertFalse(other.code_theme.dark)
        self.assertFalse(w.dirty)
        self.assertFalse(w.editor.document().isUndoAvailable())

    def test_background_tab_side_editor_and_live_preview_keep_unsaved_text(self):
        w, tabs = self.win, self.win.tabs
        first = tabs.current
        w.editor.insertPlainText("草稿")
        for name in ("two.md", "three.md"):
            file = self.root / name
            file.write_text(SOURCE, encoding="utf8")
            w.open_file(file)
        tabs.split(first)
        w.set_code_theme("github-dark")
        for tab in tabs.ordered():
            self.assertIs(tab.highlighter.code_theme, THEMES["github-dark"])
        self.assertIs(tabs.other.highlighter, first.highlighter)
        self.assertFalse(tabs.side_timer.isActive())
        self.assertTrue(first.dirty)
        self.assertFalse(w.dirty)
        tabs.preview()
        w.set_code_theme("dracula")
        self.assert_reader(tabs.reader, THEMES["dracula"])
        tabs.activate(first)
        self.assertEqual(w.editor.markdown(), "草稿" + SOURCE)
        w.editor.undo()
        self.assertEqual(w.editor.markdown(), SOURCE)
        self.assertFalse(tabs.has_dirty())

    def test_file_and_publish_exports_with_dark_code_on_white_paper(self):
        w, theme = self.win, THEMES["darcula"]
        w.set_code_theme(theme.key)
        w.publishing.theme = "技术蓝"
        dialog = Styles(w.publishing)
        self.addCleanup(dialog.deleteLater)
        self.assert_reader(dialog.preview, theme)
        self.assertEqual(dialog.preview.document().find("fun").charFormat().background().color().name(),
                         theme.background)
        html = rich_mime(SOURCE, self.root, "", code_theme=theme).html()
        self.assertIn(theme.colors[Keyword], html)
        for export in (w.export, w.publishing.output):
            for kind in ("html", "pdf"):
                dest = self.root / f"{export.__name__}.{kind}"
                with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")), \
                        patch.object(QMessageBox, "information"), patch.object(QMessageBox, "warning") as warning:
                    export(kind)
                    warning.assert_not_called()
                if kind == "html":
                    page = dest.read_text(encoding="utf8")
                    self.assertIn(f'color:{theme.colors[Keyword]}">fun</span>', page)
                    self.assertIn(theme.background, page)
                else:
                    self.assertTrue(dest.read_bytes().startswith(b"%PDF"))
        dest = self.root / "output.epub"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")), \
                patch.object(QMessageBox, "information"), patch.object(QMessageBox, "warning") as warning:
            w.publishing.output("epub")
            warning.assert_not_called()
        with ZipFile(dest) as book:
            self.assertIn(theme.colors[Keyword], book.read("OEBPS/article.xhtml").decode())
            self.assertIn(theme.background, book.read("OEBPS/book.css").decode())
