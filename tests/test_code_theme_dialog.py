import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from pygments.token import Keyword
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from code_theme_dialog import CodeThemeDialog, SAMPLES
from code_themes import THEMES, resolve_theme


class CodeThemeDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, key="default", dark=False):
        dialog = CodeThemeDialog(key, dark)
        dialog.resize(630, 400)
        dialog.open()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def test_themes_and_languages_only_affect_preview(self):
        dialog = self.dialog()
        applied = []
        dialog.applied.connect(applied.append)
        self.assertEqual(set(dialog.items), set(THEMES))
        self.assertFalse(dialog.reset.isEnabled())
        for key, item in dialog.items.items():
            dialog.themes.setCurrentItem(item)
            self.assertEqual(dialog.selected, key)
            theme = resolve_theme(key, False)
            document = dialog.preview.document()
            keyword = document.find("fun")
            self.assertFalse(keyword.isNull())
            self.assertEqual(keyword.charFormat().foreground().color().name(), theme.colors[Keyword].lower())
            self.assertEqual(document.rootFrame().frameFormat().background().color().name(), theme.background.lower())
        for language, sample in SAMPLES.items():
            dialog.language.setCurrentText(language)
            self.assertEqual(dialog.preview._snippets, [sample + "\n"])
            self.assertIn("复制代码", dialog.preview.toPlainText())
        dialog.cancel.click()
        self.assertEqual(applied, [])

    def test_navigation_apply_reset_and_cancel(self):
        dialog = self.dialog("invalid-theme", dark=True)
        applied = []
        dialog.applied.connect(applied.append)
        self.assertEqual(dialog.selected, "default")
        QTest.keyClick(dialog.themes, Qt.Key_Down)
        key = dialog.selected
        self.assertIn(key, THEMES)
        self.assertNotEqual(key, "default")
        self.assertTrue(dialog.apply.isEnabled())
        dialog.apply.click()
        self.assertEqual(applied, [key])
        self.assertFalse(dialog.apply.isEnabled())
        dialog.reset.click()
        self.assertEqual(dialog.selected, "default")
        self.assertTrue(dialog.apply.isEnabled())
        dialog.cancel.click()
        self.assertEqual(applied, [key])
        reopened = self.dialog(key, dark=True)
        reopened.applied.connect(applied.append)
        self.assertEqual(reopened.selected, key)
        reopened.reset.click()
        reopened.ok.click()
        self.assertEqual(applied, [key, "default"])
        self.assertEqual(reopened.result(), QDialog.DialogCode.Accepted)
