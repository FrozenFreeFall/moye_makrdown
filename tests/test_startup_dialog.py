"""Exercise the launch preference without accessing the real user profile."""
import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings, Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox

from main import AppWindow
from startup_dialog import StartupDialog, single_instance_enabled


class StartupDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.win = AppWindow(temp.name)
        self.win.show()
        self.settings = self.win.settings
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        for tab in self.win.tabs.ordered():
            tab.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def test_settings_menu_and_cancel_leave_defaults_untouched(self):
        menu = next(a.menu() for a in self.win.menus.actions() if a.text() == "设置")
        action = next(a for a in menu.actions() if a.text() == "启动设置…")
        self.assertTrue(single_instance_enabled(self.settings))
        observed = []

        def cancel():
            dialog = self.app.activeModalWidget()
            if isinstance(dialog, StartupDialog):
                observed.append((dialog.single.isChecked(), dialog.multiple.isChecked()))
                dialog.multiple.click()
                dialog.buttons.button(QDialogButtonBox.Cancel).click()
            elif dialog:
                dialog.reject()

        QTimer.singleShot(0, cancel)
        action.trigger()
        self.assertEqual(observed, [(True, False)])
        self.assertFalse(self.settings.contains("singleInstance"))

    def test_save_and_reopen_preserve_tabs_and_unrelated_settings(self):
        self.win.new()
        self.win.editor.insertPlainText("未保存的修改")
        tabs = self.win.tabs.ordered()
        self.settings.setValue("reopen", False)
        dialog = StartupDialog(self.win)
        dialog.open()
        dialog.multiple.click()
        self.assertFalse(dialog.single.isChecked())
        dialog.buttons.button(QDialogButtonBox.Ok).click()
        other = QSettings(self.settings.fileName(), QSettings.IniFormat)
        self.assertFalse(single_instance_enabled(other))
        self.assertFalse(other.value("reopen", type=bool))
        self.win.toggle_theme()
        reopened = StartupDialog(self.win)
        reopened.open()
        self.assertTrue(reopened.multiple.isChecked())
        reopened.single.click()
        QTest.keyClick(reopened, Qt.Key_Escape)
        self.assertFalse(single_instance_enabled(other))
        other.setValue("singleInstance", True)
        other.sync()
        updated = StartupDialog(self.win)
        self.assertTrue(updated.single.isChecked())
        updated.reject()
        self.assertTrue(self.win.isVisible())
        self.assertEqual(self.win.tabs.ordered(), tabs)
        self.assertTrue(self.win.dirty)
        self.assertEqual(self.win.editor.markdown(), "未保存的修改")
        self.win.editor.undo()
        self.assertEqual(self.win.editor.markdown(), "")

    def test_write_error_keeps_dialog_open(self):
        dialog = StartupDialog(self.win)
        dialog.open()
        dialog.multiple.click()
        with patch.object(QSettings, "status", return_value=QSettings.Status.AccessError), \
                patch.object(QMessageBox, "warning") as warning:
            dialog.accept()
            warning.assert_called_once()
        self.assertTrue(dialog.isVisible())
        dialog.reject()
