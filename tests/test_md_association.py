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
        path = r"C:\我的 软件\墨页.exe"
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
        self.assertIn("双击打开", dialog.default.text())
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
        from PySide6.QtCore import QSettings
        settings = QSettings(str(self.folder / "settings.ini"), QSettings.IniFormat)
        md.first_run(settings)
        self.assertEqual(md.registration(), md.Registration.ABSENT)
        with patch.object(sys, "frozen", True, create=True):
            md.first_run(settings)
            md.first_run(settings)
            self.assertEqual(md.registration(), md.Registration.CURRENT)
            self.notify.assert_called_once()
            self.start.assert_not_called()
            self.assertIsNone(md._read(r"Software\Classes\.md", ""))
