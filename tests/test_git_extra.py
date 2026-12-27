"""Local-only integration tests under an isolated, disposable Git configuration."""
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QMessageBox

from git_extra import (Timeline, change_branch, check_attachments, graph, local_branches,
                       name_version, paragraph_history)
from git_diff import DiffDialog
from git_service import GitError, GitService
from git_ui import GitPanel


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class ExtraTests(unittest.TestCase):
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
        self.repo = GitService(self.base / "本地")
        self.repo.init()
        self.repo.configure("作者", "moye@example.test", "")
        self.path = self.repo.root / "文章 A.md"
        self.path.write_bytes("题目\n摘要\n".encode())
        self.rev = self.repo.commit("初稿")

    def wait(self, predicate):
        end = time.monotonic() + 25
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.02)
        self.fail("Git worker did not finish")

    def test_omitted_missing_ignored_and_linked_pages(self):
        root = self.repo.root
        (root / "已跟踪.png").write_bytes(b"ok")
        self.repo.commit("已保存的资源")
        (root / "图 一.png").write_bytes(b"png")
        (root / ".gitignore").write_text("local.pdf\n")
        (root / "local.pdf").write_bytes(b"ignored")
        (root / "文章 B.md").write_bytes(b"page")
        self.path.write_bytes(("![标题](<图 一.png>)\n![原图](已跟踪.png)\n[文稿](<文章 B.md>)\n"
                               "[附件](local.pdf)\n![错误](失效.png)\n"
                               "![外链](https://invalid.example/remote.jpg)\n").encode())
        report = check_attachments(self.repo, [self.path])
        self.assertEqual(report.omitted, {"图 一.png"})
        self.assertEqual(len(report.issues), 2, report.text())
        self.assertIn("local.pdf", report.text())
        self.assertIn("失效.png", report.text())
        self.assertNotIn("外链", report.text())
        self.assertFalse(check_attachments(self.repo, [self.path, "图 一.png"]).omitted)

    def test_graph_tag_branch_and_line_history(self):
        repo = self.repo
        self.assertEqual(graph(repo)[0].commit.hash, self.rev)
        name_version(repo, self.rev, "初稿")
        with self.assertRaises(GitError):
            name_version(repo, self.rev, "初稿")
        change_branch(repo, "new", "笔记")
        self.path.write_bytes("题目\n新的内容\n".encode())
        new = repo.commit("修改")
        self.assertIn("新的内容", paragraph_history(repo, self.path, repo.read(self.path), 2, 2))
        with self.assertRaises(GitError):
            paragraph_history(repo, self.path, "未保存", 1, 1)
        change_branch(repo, "rename", "编辑稿")
        change_branch(repo, "switch", "main")
        self.assertEqual(local_branches(repo)[0], "main")
        self.assertEqual(repo.read(self.path), "题目\n摘要\n")
        nodes = graph(repo)
        self.assertEqual([n.commit.hash for n in nodes], [new, self.rev])
        self.assertTrue(nodes[-1].incoming)
        self.assertIn("初稿", nodes[-1].refs)
        self.assertEqual(nodes[0].parents, [0])

    def test_scheduled_commit_is_local_and_limited_to_saves(self):
        panel = GitPanel()
        panel.settings = QSettings(str(self.base / "git.ini"), QSettings.IniFormat)
        panel.set_root(self.repo.root)
        self.wait(lambda: panel.state)
        panel.settings.setValue(panel._key(panel.root, "push"), True)
        panel.set_schedule(True, 10)
        self.assertEqual(panel._schedule.interval(), 600000)
        self.path.write_bytes(b"one")
        other = self.repo.root / "other.md"
        other.write_bytes(b"local")
        with patch.object(panel.repo, "push") as push, patch.object(QMessageBox, "warning") as warn:
            panel.saved(self.path)
            self.assertEqual(panel._scheduled, {self.path.name})
            panel.flush_scheduled()
            self.wait(lambda: not panel.is_busy() and panel.state and len(panel.state.changes) == 1)
            push.assert_not_called()
            warn.assert_not_called()
        self.assertEqual(self.repo.read(self.path), "one")
        self.assertIsNone(self.repo.read_bytes(other))
        dialog = Timeline(panel)
        dialog.show()
        self.wait(lambda: dialog.files.count())
        self.assertEqual(dialog.tree.topLevelItemCount(), 2)
        dialog.mode.setCurrentIndex(1)
        self.wait(lambda: dialog.files.count())
        self.assertTrue(dialog.tree.topLevelItem(0).childCount())
        dialog.close()
        dialog.deleteLater()
        panel.set_schedule(False, 10)
        self.assertFalse(panel._schedule.isActive())
        panel.deleteLater()
        self.app.processEvents()

    def open_two(self):
        from main import AppWindow
        second = self.repo.root / "对照.md"
        second.write_bytes(b"other")
        self.repo.commit("增加对照")
        self.enterContext(patch.object(QMessageBox, "question", return_value=QMessageBox.Save))
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        win = AppWindow(self.base / "config")
        win.show()
        win.workspace.set_root(self.repo.root)
        win.open_file(self.path)
        win.open_file(second)
        win.tabs.split(win.tabs.find(self.path))
        panel = win.workspace.git
        self.wait(lambda: panel.state)
        panel.settings.setValue(panel._key(panel.root, "auto"), True)

        def close():
            for t in win.tabs.ordered():
                t.dirty = False
            win.dirty = False
            self.wait(lambda: not panel.is_busy())
            win.close()
            win.deleteLater()
            self.app.processEvents()
        self.addCleanup(close)
        return win, panel, second

    def test_save_all_single_commit_and_explicit_sync_refreshes_side(self):
        win, panel, second = self.open_two()
        win.tabs.other.insertPlainText("first")
        win.editor.insertPlainText("second")
        self.assertTrue(panel.dirty_selection([self.path.name]))
        initial = len(self.repo.history())
        self.assertTrue(win.tabs.save_all())
        self.wait(lambda: not panel.is_busy())
        self.assertEqual(len(self.repo.history()), initial + 1)
        self.assertEqual(self.repo.read(self.path), "first题目\n摘要\n")
        self.assertEqual(self.repo.read(second), "secondother")
        self.assertEqual(win.doc.path, second)
        win.tabs.other.insertPlainText("side")
        win.editor.insertPlainText("main")
        panel.settings.setValue(panel._key(panel.root, "push"), True)
        observed = []

        def fake_explicit_sync():
            observed.append((self.repo.read(self.path), self.repo.read(second)))
            self.path.write_bytes(b"updated")

        old = panel.state
        with patch.object(panel.repo, "push") as push, patch.object(panel.repo, "sync", fake_explicit_sync):
            panel.sync()
            self.wait(lambda: not panel.is_busy() and panel.state is not old)
            push.assert_not_called()
        self.assertEqual(len(observed), 1)
        self.assertIn("side", observed[0][0])
        self.assertIn("main", observed[0][1])
        self.assertEqual(win.tabs.side.text(), "updated")
        self.assertEqual(len(self.repo.history()), initial + 2)
        self.warning.assert_not_called()

    def test_side_draft_diff_revert_and_cancelled_batch(self):
        win, panel, second = self.open_two()
        win.tabs.other.insertPlainText("仅在草稿")
        self.assertTrue(panel.dirty_selection([self.path.name]))
        self.assertFalse(panel.dirty_selection([second.name]))
        dialog = DiffDialog(panel, self.path.name)
        dialog.show()
        self.wait(lambda: dialog.hunks)
        self.assertIn("仅在草稿", dialog.right)
        dialog.undo.click()
        self.assertEqual(win.doc.path, self.path)
        self.assertEqual(win.editor.markdown(), self.repo.read(self.path))
        win.editor.undo()
        self.assertIn("仅在草稿", win.editor.markdown())
        previous = panel.state
        with patch.object(panel, "_commit") as commit:
            with panel.batch_saves():
                panel.saved(self.path)
            commit.assert_not_called()
        self.wait(lambda: panel.state is not previous)
        self.warning.assert_not_called()
