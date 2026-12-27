import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QPushButton

from about_dialog import AboutDialog
from main import AppWindow


class AboutDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.open_url = self.enterContext(patch.object(QDesktopServices, "openUrl", return_value=True))
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.win = AppWindow(temp.name)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def test_markleaf_identity_across_the_window(self):
        self.assertEqual(self.win.findChild(QLabel, "brand").text(), "Markleaf")
        self.assertEqual(self.win.name(), "欢迎使用 Markleaf.md")
        self.assertEqual(self.win.tabs.current.name(), self.win.name())
        self.assertEqual(self.win.windowTitle(), "欢迎使用 Markleaf.md  —  Markleaf")
        self.assertTrue(self.win.editor.markdown().startswith("# 欢迎使用 Markleaf"))
        self.assertEqual(self.win.publishing.theme, "Markleaf 原色")

    def test_help_menu_in_both_themes_preserves_unsaved_document(self):
        menu = next(a.menu() for a in self.win.menus.actions() if a.text() == "帮助")
        about = next(a for a in menu.actions() if a.text() == "关于 Markleaf")
        self.win.new()
        self.win.editor.insertPlainText("未保存的文稿")
        for dark in (False, True):
            with self.subTest(dark=dark):
                if self.win.dark != dark:
                    self.win.toggle_theme()
                labels = []

                def inspect_dialog():
                    dialog = self.app.activeModalWidget()
                    if isinstance(dialog, AboutDialog):
                        labels.extend(label.text() for label in dialog.findChildren(QLabel)
                                      if label.isVisible())
                    if dialog:
                        QTest.keyClick(dialog, Qt.Key_Escape)

                QTimer.singleShot(0, inspect_dialog)
                about.trigger()
                for text in ("Markleaf", "1.0", "八位一组软件开发工作室"):
                    self.assertIn(text, " ".join(labels))
                self.assertIsNone(self.app.activeModalWidget())
                self.assertEqual(self.win.editor.markdown(), "未保存的文稿")
                self.assertTrue(self.win.dirty)
                self.open_url.assert_not_called()

    def test_website_only_opens_on_click_and_reports_failure(self):
        dialog = AboutDialog(self.win)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.windowTitle(), "关于 Markleaf")
        button, = dialog.findChildren(QPushButton, "website")
        self.assertTrue(button.isVisible())
        self.open_url.assert_not_called()
        for success in (True, False):
            with self.subTest(success=success):
                self.open_url.reset_mock()
                self.open_url.return_value = success
                QTest.mouseClick(button, Qt.LeftButton)
                self.open_url.assert_called_once_with(QUrl("https://frozenfreefall.github.io/lddev/"))
                if success:
                    self.warning.assert_not_called()
                else:
                    self.warning.assert_called_once()
        dialog.close()
