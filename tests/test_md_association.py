"""Exercise Windows registration in a private, file-backed hive, never the desktop."""
import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if sys.platform == "win32":
    import winreg

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox
    import md_association as md
    from association_dialog import AssociationDialog
    from main import AppWindow


@unittest.skipUnless(sys.platform == "win32", "Windows file associations")
class AssociationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        handle = wintypes.HKEY()
        load = ctypes.windll.advapi32.RegLoadAppKeyW
        load.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.HKEY), wintypes.DWORD,
                         wintypes.DWORD, wintypes.DWORD)
        error = load(str(self.folder / "private.dat"), ctypes.byref(handle), winreg.KEY_ALL_ACCESS, 1, 0)
        if error or not handle.value:
            raise ctypes.WinError(error)
        self.addCleanup(winreg.CloseKey, handle.value)
        self.enterContext(patch.object(md, "ROOT", handle.value))
        self.notify = self.enterContext(patch.object(md, "_notify"))
        self.query = self.enterContext(patch.object(md, "_query", return_value=""))
        self.start = self.enterContext(patch.object(os, "startfile"))
        self.settings = QSettings(str(self.folder / "settings.ini"), QSettings.IniFormat)

    def test_register_repeat_and_remove_preserve_other_handlers(self):
        other = {(r"Software\Classes\.md", ""): "Existing.Markdown",
                 (md.OPEN_WITH, "Other.Editor"): "", (md.REGISTERED, "其他"): r"Software\Other"}
        for key, value in other.items():
            md._write(*key, (value, winreg.REG_SZ))
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        md.register()
        md.register()
        self.notify.assert_called_once()
        self.assertEqual(md.registration(), md.Registration.CURRENT)
        self.assertEqual(md._read(md.REGISTERED, "Markleaf"), (md.CAPABILITIES, winreg.REG_SZ))
        self.assertIn("markleaf.ico", md._read(md.CAPABILITIES, "ApplicationIcon")[0])
        self.assertEqual(md._read(md.OPEN_WITH, md.PROG_ID), ("", winreg.REG_SZ))
        self.assertEqual(md._read(md.CAPABILITIES + r"\FileAssociations", ".md")[0], md.PROG_ID)
        self.assertIsNone(md._read(md.CAPABILITIES + r"\FileAssociations", ".txt"))
        self.assertIn("markdown.ico", md._read(md.DOCUMENT + r"\DefaultIcon", "")[0])
        self.assertIn('main.py" "%1"', md._read(md.COMMAND, "")[0])
        md.unregister()
        md.unregister()
        self.assertEqual(self.notify.call_count, 2)
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        for key, value in other.items():
            self.assertEqual(md._read(*key), (value, winreg.REG_SZ))

    def test_packaged_path_and_relocation(self):
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        path = r"C:\我的 软件\Markleaf.exe"
        with patch.object(sys, "executable", path):
            md.register()
            self.assertEqual(md._read(md.COMMAND, "")[0], f'"{path}" "%1"')
            self.query.side_effect = {1: f'"{path}" "%L"', 2: path}.get
            self.assertTrue(md.is_default())
        self.assertEqual(md.registration(), md.Registration.OUTDATED)
        self.assertFalse(md.is_default())
        with self.assertRaises(OSError):
            md.unregister()
        self.assertEqual(md._read(md.COMMAND, "")[0], f'"{path}" "%1"')
        md.register()
        self.assertEqual(md.registration(), md.Registration.CURRENT)

    def legacy_copy(self):
        self.enterContext(patch.object(sys, "frozen", True, create=True))
        exe = self.folder / "墨页.exe"
        exe.touch()
        legacy = {
            (md.REGISTERED, "墨页"): r"Software\Moye\Capabilities",
            (md.CAPABILITIES, "ApplicationName"): "墨页",
            (md.CAPABILITIES + r"\FileAssociations", ".md"): "Moye.Markdown",
            (md.OPEN_WITH, "Moye.Markdown"): "",
            (md.COMMAND, ""): f'"{exe}" "%1"',
        }
        for item, value in legacy.items():
            md._write(*item, (value, winreg.REG_SZ))
        self.settings.setValue(md.INITIALIZED, True)
        return exe

    def test_rename_migrates_missing_legacy_copy_without_changing_defaults(self):
        old = self.legacy_copy()
        choice = r"Software\Microsoft\Windows\CurrentVersion\Explorer\FileExts\.md\UserChoice"
        md._write(choice, "ProgId", ("Moye.Markdown", winreg.REG_SZ))
        md.first_run(self.settings)
        self.assertEqual(md._read(md.COMMAND, "")[0], f'"{old}" "%1"')
        self.notify.assert_not_called()
        old.unlink()
        md.first_run(self.settings)
        md.first_run(self.settings)
        self.notify.assert_called_once()
        self.assertEqual(md.registration(), md.Registration.CURRENT)
        self.assertIsNone(md._read(md.REGISTERED, "墨页"))
        self.assertEqual(md._read(md.REGISTERED, "Markleaf")[0], md.CAPABILITIES)
        self.assertEqual(md._read(choice, "ProgId")[0], md.PROG_ID)
        self.assertIsNone(md._read(r"Software\Classes\.md", ""))

    def test_rename_skips_incomplete_or_foreign_registration(self):
        old = self.legacy_copy()
        old.unlink()
        md._write(md.OPEN_WITH, md.PROG_ID, None)
        md.first_run(self.settings)
        self.notify.assert_not_called()
        md._write(md.OPEN_WITH, md.PROG_ID, ("", winreg.REG_SZ))
        foreign = (r"Software\Other\Capabilities", winreg.REG_SZ)
        md._write(md.REGISTERED, "墨页", foreign)
        md.first_run(self.settings)
        self.notify.assert_not_called()
        md.register()
        self.assertEqual(md._read(md.REGISTERED, "墨页"), foreign)

    def test_rename_preserves_other_owner_of_new_name(self):
        old = self.legacy_copy()
        other = (r"Software\Other\Capabilities", winreg.REG_SZ)
        md._write(md.REGISTERED, "Markleaf", other)
        with patch.object(sys, "executable", str(old)):
            md.first_run(self.settings)
            self.notify.assert_not_called()
            self.assertEqual(md._read(md.REGISTERED, "Markleaf"), other)
            self.assertEqual(md._read(md.REGISTERED, "墨页")[0], md.CAPABILITIES)
            md._write(md.REGISTERED, "Markleaf", None)
            md.first_run(self.settings)
            self.assertEqual(md.registration(), md.Registration.CURRENT)

    def test_failed_registration_restores_prior_values(self):
        original = ('"old.exe" "%1"', winreg.REG_SZ)
        md._write(md.COMMAND, "", original)
        write = md._write

        def fail_at_open_with(key, name, value):
            if key == md.OPEN_WITH:
                raise PermissionError("read only")
            write(key, name, value)

        with patch.object(md, "_write", side_effect=fail_at_open_with), self.assertRaises(PermissionError):
            md.register()
        self.assertEqual(md._read(md.COMMAND, ""), original)
        self.assertIsNone(md._read(md.REGISTERED, md.NAME))
        self.assertIsNone(md._read(md.DOCUMENT, ""))
        self.notify.assert_not_called()

    def test_dialog_add_default_cancel_and_remove(self):
        app = QApplication.instance() or QApplication([])
        window = AppWindow(self.folder)
        self.addCleanup(window.close)
        dialog = AssociationDialog(window)
        dialog.show()
        app.processEvents()
        self.assertIn("未加入", dialog.status.text())
        dialog.choose.click()
        self.assertEqual(md.registration(), md.Registration.CURRENT)
        self.assertTrue(self.start.call_args.args[0].startswith("ms-settings:defaultapps"))
        self.assertIsNone(md._read(r"Software\Classes\.md", ""))
        self.query.return_value = md.open_command().lower()
        dialog.refresh()
        self.assertEqual(dialog.default.text(), "双击打开 · Markleaf")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
            dialog.toggle.click()
        self.assertEqual(md.registration(), md.Registration.CURRENT)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            dialog.toggle.click()
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        with patch.object(sys, "frozen", True, create=True):
            md.first_run(window.settings)
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        dialog.close()

    def test_first_run_only_offers_packaged_app_once(self):
        settings = self.settings
        md.first_run(settings)
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        with patch.object(sys, "frozen", True, create=True):
            md.first_run(settings)
            md.first_run(settings)
            self.assertEqual(md.registration(), md.Registration.CURRENT)
            self.notify.assert_called_once()
            self.start.assert_not_called()
            self.assertIsNone(md._read(r"Software\Classes\.md", ""))
