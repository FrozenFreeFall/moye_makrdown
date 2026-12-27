import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QInputDialog, QMessageBox, QToolButton

from main import AppWindow
from page_panel import PATH, TRASH


class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "开发笔记"
        self.root.mkdir()
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.win = AppWindow(self.base / "settings")
        self.win.show()
        self.ws = self.win.workspace
        self.ws.set_root(self.root)
        self.panel = self.ws.panel
        self.tree = self.panel.tree
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.warning.assert_not_called()

    def named_action(self, command, name, parent=None):
        with patch.object(QInputDialog, "getText", return_value=(name, True)):
            self.ws.action(command, parent)
        self.app.processEvents()
        return self.win.doc.path

    def test_create_rename_move_and_restore_parent_and_child(self):
        parent = self.named_action("new", "Kotlin")
        child = self.named_action("child", "Flow", parent)
        self.assertEqual(child, self.root / "Kotlin" / "Flow.md")
        self.assertEqual(self.tree.currentItem().data(0, PATH), child)
        self.assertEqual(self.tree.currentItem().parent().data(0, PATH), parent)
        self.win.editor.insertPlainText("正文")
        self.assertTrue(self.win.save())
        self.ws.action("favorite", child)
        renamed = self.named_action("rename", "协程", parent)
        self.assertEqual(renamed, self.root / "协程" / "Flow.md")
        self.assertEqual(self.ws.store.favorites(), [renamed])
        self.assertIn("正文", self.win.editor.markdown())
        parent = self.root / "协程.md"
        self.ws.action("copy", parent)
        copied = self.win.doc.path
        self.assertNotEqual(copied, parent)
        self.ws.move(parent, copied, 0)
        moved = copied.with_suffix("") / parent.name
        self.assertTrue(moved.is_file())
        self.assertEqual(self.ws.store.favorites(), [moved.with_suffix("") / "Flow.md"])
        self.ws.action("open", moved)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.ws.action("delete", moved)
        self.assertIsNone(self.win.doc.path)
        self.panel.select_mode("trash")
        self.assertEqual(self.tree.topLevelItemCount(), 1)
        self.ws.action("restore", self.tree.topLevelItem(0).data(0, TRASH))
        self.assertEqual(self.win.doc.path, moved)
        self.assertTrue((moved.with_suffix("") / "Flow.md").is_file())

    def test_selection_breadcrumbs_favorites_and_search(self):
        parent = self.named_action("new", "父页面")
        child = self.named_action("child", "子页面", parent)
        self.win.editor.insertPlainText("只在正文中出现")
        self.assertTrue(self.win.save())
        buttons = self.win.breadcrumbs.findChildren(QToolButton)
        next(b for b in buttons if b.text() == "父页面" and not b.isHidden()).click()
        self.assertEqual(self.win.doc.path, parent)
        self.ws.action("favorite", child)
        self.panel.buttons["favorites"].click()
        self.assertEqual(self.tree.topLevelItemCount(), 1)
        self.tree.setCurrentItem(self.tree.topLevelItem(0))
        QTest.keyClick(self.tree, Qt.Key_Return)
        self.assertEqual(self.win.doc.path, child)
        self.ws.action("search")
        self.panel.search.setText("只在正文")
        for _ in range(80):
            QTest.qWait(25)
            if self.tree.topLevelItemCount():
                break
        self.assertEqual(self.tree.topLevelItemCount(), 1)
        self.assertEqual(self.tree.topLevelItem(0).data(0, PATH), child)
        self.panel.buttons["recent"].click()
        self.assertEqual(self.tree.topLevelItem(0).data(0, PATH), child)
        self.panel.buttons["pages"].click()
        self.assertTrue(self.tree.dragEnabled())
        self.assertEqual(self.tree.topLevelItemCount(), 1)
        self.assertEqual(self.tree.currentItem().data(0, PATH), child)

    def test_import_export_switch_and_reopen(self):
        src = self.base / "原始笔记"
        src.mkdir()
        data = "# 知识库\r\n".encode("utf-8-sig")
        file = src / "入门.md"
        file.write_bytes(data)
        second = src / "小结.md"
        second.write_text("结束", encoding="utf-8")
        with patch.object(QFileDialog, "getOpenFileNames", return_value=([str(file), str(second)], "")):
            self.ws.action("import")
        self.assertEqual(self.win.doc.path, self.root / file.name)
        self.assertEqual(self.tree.topLevelItemCount(), 2)
        dest = self.base / "副本.md"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(dest), "")), \
                patch.object(QMessageBox, "information"):
            self.ws.action("md", self.win.doc.path)
        self.assertEqual(dest.read_bytes(), data)
        self.win.editor.insertPlainText("更新")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.ws.set_root(src)
        self.assertEqual(self.ws.store.root, self.root)
        self.assertTrue(self.win.save())
        self.assertEqual(file.read_bytes(), data)
        with patch.object(QFileDialog, "getExistingDirectory", return_value=str(src)):
            self.ws.action("importDir")
        self.assertTrue((self.root / src.name / file.name).is_file())
        self.ws.set_root(src)
        self.assertEqual(self.ws.libraries()[:2], [src, self.root])
        self.win.settings.sync()
        other = AppWindow(self.base / "settings")
        self.assertEqual(other.workspace.store.root, src)
        other.close()
        self.ws.action("closeLibrary")
        self.assertIsNone(self.ws.store)
        self.assertFalse(self.win.git_status.isVisible())

    def test_repository_refresh_and_undo_do_not_discard_edits(self):
        path = self.named_action("new", "历史")
        path.write_text("外部版本", encoding="utf-8")
        self.ws.git.repoChanged.emit()
        self.assertEqual(self.win.editor.markdown(), "外部版本")
        self.assertTrue(self.ws.git.replace_text(path, "局部撤销"))
        self.assertTrue(self.win.dirty)
        self.ws.git.repoChanged.emit()
        self.assertEqual(self.win.editor.markdown(), "局部撤销")
        self.win.editor.undo()
        self.assertEqual(self.win.editor.markdown(), "外部版本")
        self.assertFalse(self.win.dirty)

    def test_relative_links_stay_inside_the_library(self):
        parent = self.named_action("new", "上级")
        child = self.named_action("child", "笔记", parent)
        self.win.set_mode(2)
        outside = self.base / "外部.md"
        outside.write_text("outside", encoding="utf-8")
        self.win.reader.anchorClicked.emit(QUrl("../../外部.md"))
        self.assertEqual(self.win.doc.path, child)
        self.win.reader.anchorClicked.emit(QUrl("../上级.md"))
        self.assertEqual(self.win.doc.path, parent)
        self.assertEqual(self.win.mode, 2)
