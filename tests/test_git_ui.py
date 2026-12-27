"""Qt integration tests with disposable local repositories and no network access."""
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from git_diff import DiffDialog, HistoryDialog, align
from git_service import GitService
from git_ui import GitSettings
from main import AppWindow


class HunkTests(unittest.TestCase):
    def test_disjoint_edits_and_missing_final_newline(self):
        left = "标题\n相同\n尾行"
        right = "新标题\n第二行\n相同\n尾行\n"
        columns, changes = align(left, right)
        self.assertEqual(len(changes), 2)
        self.assertEqual(columns[0].count("\n"), columns[1].count("\n"))
        self.assertEqual(changes[0].revert(left, right), "标题\n相同\n尾行\n")
        self.assertEqual(changes[1].revert(left, right), "新标题\n第二行\n相同\n尾行")
        self.assertEqual(align(left, left)[1], [])


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class GitUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.enterContext(patch.dict(os.environ, {
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "0", "HOME": str(self.base),
        }))
        self.enterContext(patch.object(QMessageBox, "question", return_value=QMessageBox.Yes))
        self.warn = self.enterContext(patch.object(QMessageBox, "warning"))
        self.info = self.enterContext(patch.object(QMessageBox, "information"))
        self.root = self.base / "Markleaf 资料库"
        self.root.mkdir()
        self.path = self.root / "第一页.md"
        self.path.write_bytes("初稿\n正文\n".encode())
        self.repo = GitService(self.root)
        self.window = AppWindow(self.base / "config")
        self.panel = self.window.workspace.git
        self.window.show()
        self.window.workspace.set_root(self.root)
        self.window.workspace.show(3)
        self.app.processEvents()

    def tearDown(self):
        self.window.dirty = False
        self.window.close()
        self.window.deleteLater()
        self.app.processEvents()

    def until(self, condition):
        timeout = time.monotonic() + 25
        while time.monotonic() < timeout:
            self.app.processEvents()
            if condition():
                return
            time.sleep(.015)  # Release the GIL for Git worker callbacks.
        self.fail(f"timeout: {self.panel.message.text()}, {self.warn.call_args}, {self.info.call_args}")

    def test_menu_init_selective_commit_history_restore_and_auto_save(self):
        other = self.root / "保留本地.md"
        other.write_bytes(b"local")
        configured = []

        def initialize():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, GitSettings):
                if dialog:
                    dialog.reject()
                return
            dialog.name.setText("Markleaf 测试")
            dialog.email.setText("test@example.test")
            configured.append(dialog.local.text())
            dialog.apply.click()

        menu = next(a.menu() for a in self.window.menus.actions() if a.text() == "版本")
        QTimer.singleShot(0, initialize)
        next(a for a in menu.actions() if "初始化仓库" in a.text()).trigger()
        self.assertEqual(configured, [str(self.root)])
        self.until(lambda: self.panel.files.count() == 2)
        self.assertEqual(self.panel.paths(), [])
        for i in range(2):
            item = self.panel.files.item(i)
            if self.path.name in item.text():
                item.setCheckState(Qt.Checked)
        self.assertEqual(self.panel.paths(), [self.path.name])
        self.panel.description.setText("首次提交")
        self.window.activateWindow()
        self.panel.description.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.panel.description, Qt.Key_Return, Qt.ControlModifier)
        self.until(lambda: self.panel.files.count() == 1)
        self.assertIsNone(self.repo.read_bytes(other))

        self.window.open_file(self.path)
        options = GitSettings(self.panel, self.repo, self.repo.config(), ["main"])
        options.auto.setChecked(True)
        old_status = self.panel.state
        options.apply.click()
        self.until(lambda: not self.panel.is_busy() and self.panel.state is not None and
                   self.panel.state is not old_status)
        self.assertTrue(self.panel.option("auto"))
        with patch.object(GitService, "available", return_value=False):
            self.panel.saved(self.path)
            self.assertFalse(self.panel.is_busy())
        self.window.editor.selectAll()
        self.window.editor.insertPlainText("二稿\n正文\n")
        self.assertTrue(self.window.save())
        self.assertTrue(self.panel.is_busy())
        self.until(lambda: not self.panel.is_busy())
        self.assertEqual(self.repo.read(self.path), "二稿\n正文\n")
        self.assertIsNone(self.repo.read_bytes(other))

        history = HistoryDialog(self.panel, self.path.name)
        history.show()
        self.until(lambda: history.list.topLevelItemCount() == 2)
        history.list.topLevelItem(1).setSelected(True)
        self.assertEqual(history.compare_button.text(), "对比所选版本")
        with patch("git_diff.DiffDialog") as compare:
            history.compare()
            self.assertEqual(compare.call_args.args[4].message, "首次提交")
        history.close()
        latest, original = self.repo.history(self.path)
        diff = DiffDialog(self.panel, self.path.name, commit=latest, base=original)
        diff.show()
        self.until(lambda: len(diff.hunks) == 1)
        self.assertEqual((diff.left, diff.right), ("初稿\n正文\n", "二稿\n正文\n"))
        self.assertTrue(all(view.extraSelections() for view in diff.views))
        copy = self.base / "另存.md"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(copy), "")):
            diff.copy.click()
        self.assertEqual(copy.read_bytes(), self.path.read_bytes())
        diff.close()
        restore = DiffDialog(self.panel, self.path.name, commit=original)
        restore.show()
        self.until(lambda: restore.restore.isEnabled())
        restore.restore.click()
        self.until(lambda: self.panel.files.count() == 2 and not self.panel.is_busy())
        self.assertEqual(self.window.editor.markdown(), "初稿\n正文\n")
        self.assertEqual(len(self.repo.history(self.path)), 2)
        self.warn.assert_not_called()

    def test_draft_diff_is_undoable_and_never_saves_implicitly(self):
        self.repo.init()
        self.repo.configure("Writer", "writer@example.test", "")
        self.repo.commit("初稿")
        self.panel.refresh()
        self.until(lambda: self.panel.state)
        self.window.open_file(self.path)
        self.window.editor.selectAll()
        self.window.editor.insertPlainText("修改一\n正文\n修改二\n")
        dialog = DiffDialog(self.panel, self.path.name)
        dialog.show()
        self.until(lambda: len(dialog.hunks) == 2)
        dialog.next.click()
        dialog.undo.click()
        self.assertEqual(self.window.editor.markdown(), "修改一\n正文\n")
        self.assertTrue(self.window.dirty)
        self.window.editor.undo()
        self.assertEqual(self.window.editor.markdown(), "修改一\n正文\n修改二\n")
        self.assertEqual(self.path.read_text(encoding="utf8"), "初稿\n正文\n")
        self.warn.assert_not_called()

    def test_clone_sync_and_auto_push_to_local_remote(self):
        # A local bare repository stands in for a server. Credentials never leave the test.
        mirror = self.base / "远程.git"
        self.repo.init()
        self.repo.configure("Writer", "writer@example.test", str(mirror))
        self.repo._run("init", "--bare", "-b", "main", str(mirror), cwd=self.base)
        self.repo.commit("初稿")
        self.repo.push()
        copy = self.base / "工作副本"
        clone = GitSettings(self.panel, self.repo, {}, [], clone=True)
        clone.remote.setText(str(mirror))
        clone.local.setText(str(copy))
        clone.test.click()
        self.until(lambda: clone.test.isEnabled())
        self.assertIn("连接成功", clone.note.text())
        clone.apply.click()
        self.until(lambda: self.panel.root == copy and self.panel.state)
        self.assertFalse(self.panel.option("auto"))
        self.assertFalse(self.panel.option("push"))
        self.path.write_bytes(b"remote\n")
        self.repo.commit("其他电脑更新")
        self.repo.push()
        old = self.panel.state
        self.panel.sync()
        self.until(lambda: not self.panel.is_busy() and self.panel.state is not old)
        target = copy / self.path.name
        self.assertEqual(target.read_bytes(), b"remote\n")
        settings = GitSettings(self.panel, self.panel.repo, self.panel.repo.config(), ["main"])
        settings.name.setText("Writer")
        settings.email.setText("writer@example.test")
        settings.auto.setChecked(True)
        settings.upload.setChecked(True)
        old = self.panel.state
        settings.apply.click()
        self.until(lambda: not self.panel.is_busy() and self.panel.state is not old)
        target.write_bytes(b"uploaded\n")
        old = self.panel.state
        self.panel.saved(target)
        self.until(lambda: not self.panel.is_busy() and self.panel.state is not old)
        self.repo.pull()
        self.assertEqual(self.path.read_bytes(), b"uploaded\n")
        self.warn.assert_not_called()
