"""Run real Git only in disposable repositories, with no user config or network."""
import os
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from git_service import Change, GitError, GitService


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class GitServiceTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.enterContext(patch.dict(os.environ, {
            "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_CONFIG_COUNT": "0", "HOME": str(self.base),
        }))
        self.repo = GitService(self.base / "本地 笔记")
        self.repo.init()
        self.repo.configure("小墨", "moye@example.test", "")
        self.path = self.base / "本地 笔记" / "初稿 [1] & 2.md"

    def test_history_rename_delete_restore(self):
        repo = self.repo
        self.assertTrue(repo.is_repo())
        self.assertEqual(repo.history(), [])
        self.assertEqual(repo.branches(), ["main"])
        self.assertIsNone(repo.read_bytes(self.path))
        self.assertEqual(repo.config(), dict(name="小墨", email="moye@example.test",
                                            remote="", branch="main"))
        first_bytes = "第一段\n第二段\n".encode("utf-8-sig")
        self.path.write_bytes(first_bytes)
        self.assertEqual(repo.status().changes, [Change(self.path.name, "A")])
        first = repo.commit("初次保存")
        self.assertEqual(repo.read(self.path, first + "^"), "")
        folder = repo.root / "子页面"
        folder.mkdir()
        new = self.path.rename(folder / "改名 😀.md")
        name = new.relative_to(repo.root).as_posix()
        rename = Change(name, "R", self.path.name)
        self.assertEqual(repo.status().changes, [rename])
        second = repo.commit("更名", [new])
        self.assertEqual(repo.changes_at(second), [rename])
        new.write_bytes("第一段\n补充\n".encode("utf-8-sig"))
        third = repo.commit("修改一段", [name])
        self.assertEqual(repo.read(name), "第一段\n补充\n")
        history = repo.history(name)
        self.assertEqual([c.hash for c in history], [third, second, first])
        self.assertEqual([c.path for c in history], [name, name, self.path.name])
        self.assertEqual((history[0].added, history[0].deleted), (1, 1))
        self.assertEqual((history[-1].author, history[-1].message), ("小墨", "初次保存"))
        self.assertEqual(repo.history(limit=1)[0].hash, third)
        new.unlink()
        fourth = repo.commit("删除")
        self.assertEqual(repo.changes_at(fourth), [Change(name, "D")])
        self.assertIsNone(repo.read_bytes(new))
        with self.assertRaises(GitError):
            repo.restore(name, fourth)
        repo.restore(name, first, history[-1].path)
        self.assertEqual(new.read_bytes(), first_bytes)
        self.assertEqual(repo.history()[0].hash, fourth)

    def test_partial_commit_respects_index_and_private_data(self):
        repo = self.repo
        other = repo.root / "初稿 1 & 2.md"
        for private in (repo.root / ".moye", repo.root / "内层" / ".moye"):
            private.mkdir(parents=True)
            (private / "回收站.md").write_bytes(b"private")
        self.path.write_bytes(b"a")
        other.write_bytes(b"other")
        repo._run("add", "--", other.name)
        repo.commit("单篇提交", [self.path])
        self.assertEqual(repo.read(self.path), "a")
        self.assertIsNone(repo.read_bytes(other))
        self.assertEqual(repo._text("diff", "--cached", "--name-only"), other.name)
        self.assertEqual(repo.commit("无改动", [self.path]), "")
        self.assertEqual(repo.commit("空选项", []), "")
        self.assertEqual(repo.status().changes, [Change(other.name, "A")])
        repo.commit("剩余文稿")
        self.assertEqual(set(repo._text("ls-files").splitlines()), {self.path.name, other.name})
        self.assertEqual(repo.status().changes, [])
        with self.assertRaises(GitError):
            repo.commit("拒绝私有文件", [".moye/回收站.md"])

    def test_non_utf8_and_empty_file(self):
        repo = self.repo
        self.path.write_bytes(b"")
        repo.commit("空文稿")
        self.assertEqual(repo.read_bytes(self.path), b"")
        self.path.write_bytes("海南\r\n".encode("utf-16"))
        repo.commit("改用 UTF-16")
        self.assertEqual(repo.read(self.path), "海南\n")
        self.path.write_bytes(b"\0\x01\x02")
        repo.commit("二进制")
        with self.assertRaises(GitError):
            repo.read(self.path)

    def test_failed_commit_does_not_leave_new_intent_or_clear_user_staging(self):
        repo = self.repo
        for name in ("staged.md", "intent.md", self.path.name):
            (repo.root / name).write_bytes(b"original\n")
        repo._run("add", "--", "staged.md")
        repo._run("add", "-N", "--", "intent.md")
        (repo.root / "staged.md").write_bytes(b"unstaged\n")
        before = repo._run("status", "--porcelain=v2", "-z")
        run = repo._run

        def rejected(*args, **kwargs):
            if args[0] == "commit":
                raise GitError("提交失败")
            return run(*args, **kwargs)

        with patch.object(repo, "_run", side_effect=rejected), self.assertRaises(GitError):
            repo.commit("测试失败场景")
        self.assertEqual(repo._run("status", "--porcelain=v2", "-z"), before)
        self.assertEqual(repo._run("show", ":staged.md"), b"original\n")
        self.assertEqual((repo.root / "staged.md").read_bytes(), b"unstaged\n")
        self.assertEqual(self.path.read_bytes(), b"original\n")

    def test_prevent_cross_repository_changes_and_invalid_inputs(self):
        folder = self.repo.root / "子目录"
        folder.mkdir()
        nested = GitService(folder)
        self.assertFalse(nested.is_repo())
        with self.assertRaises(GitError):
            nested.configure("bad", "bad@example.test", "")
        for bad in (self.base / "other.md", ".git/config", "child/../.git/HEAD"):
            with self.subTest(path=bad), self.assertRaises(GitError):
                self.repo.read(bad)
        for url in ("-o", "ext::not-a-remote", "https://token@example.test/x",
                    "https://example.test/x?secret=1", "http://example.test/x"):
            with self.subTest(url=url), self.assertRaises(GitError):
                self.repo.configure("bad", "bad@example.test", url)
        self.assertEqual(self.repo.config()["name"], "小墨")
        self.repo._run("config", "--local", "remote.origin.url", "https://token@example.test/x?k=hidden")
        self.assertEqual(self.repo.config()["remote"], "https://example.test/x")
        self.repo.configure("小墨", "moye@example.test", "")
        with self.assertRaises(GitError):
            self.repo.switch("--detach")
        with self.assertRaises(GitError):
            self.repo.read(self.path, "--help")
        with self.assertRaises(GitError):
            self.repo.push()
        with patch("git_service.shutil.which", return_value=None):
            self.assertFalse(self.repo.available())
            with self.assertRaises(GitError):
                self.repo.status()

    def make_remote(self):
        bare = self.base / "远程 仓库.git"
        self.repo._run("init", "--bare", "-b", "main", str(bare))
        self.repo.test_remote(bare)
        self.repo.configure("小墨", "moye@example.test", str(bare))
        self.path.write_bytes(b"initial\n")
        self.repo.commit("创建")
        self.repo.sync()
        clone = GitService(self.base / "其他 电脑")
        clone.clone(bare, "main")
        clone.configure("小页", "ye@example.test", str(bare))
        return clone

    def test_clone_pull_push_sync_branches_and_upstream(self):
        other = self.make_remote()
        self.assertEqual(self.repo.status().upstream, "origin/main")
        self.assertEqual(other.read(self.path.name), "initial\n")
        with self.assertRaises(GitError):
            other.clone(str(self.base / "远程 仓库.git"))
        self.path.write_bytes(b"changed\n")
        with self.assertRaises(GitError):
            self.repo.switch("试验")
        with self.assertRaises(GitError):
            self.repo.pull()
        self.repo.commit("更新")
        self.assertEqual(self.repo.status().ahead, 1)
        self.repo.push()
        other.pull()
        self.assertEqual((other.root / self.path.name).read_bytes(), b"changed\n")
        other.switch("试验")
        self.assertIn("试验", other.branches())
        other.push()
        other.switch("main")
        self.assertEqual(other.status().branch, "main")
        other.configure("", "", "")
        self.assertEqual(other.config()["remote"], "")

    def test_conflict_manual_resolution_and_abort(self):
        other = self.make_remote()
        other_path = other.root / self.path.name
        other_path.write_bytes(b"remote\n")
        other.commit("异地修改")
        other.push()
        self.path.write_bytes(b"local\n")
        self.repo.commit("本地修改")
        with self.assertRaises(GitError):
            self.repo.sync()
        status = self.repo.status()
        self.assertTrue(status.merging)
        self.assertEqual(status.changes, [Change(self.path.name, "U")])
        with self.assertRaises(GitError):
            self.repo.resolve(self.path)
        with self.assertRaises(GitError):
            self.repo.commit("冲突未解决")
        self.repo.resolve(self.path, "theirs")
        self.assertEqual(self.path.read_bytes(), b"remote\n")
        self.repo.abort_merge()
        self.assertEqual(self.path.read_bytes(), b"local\n")
        with self.assertRaises(GitError):
            self.repo.pull()
        self.path.write_bytes(b"both\n")
        self.repo.resolve(self.path)
        self.repo.commit("手动合并")
        self.assertFalse(self.repo.status().merging)
        self.assertEqual(self.repo.history()[0].message, "手动合并")
        self.repo.push()
        other.pull()
        self.assertEqual(other_path.read_bytes(), b"both\n")
