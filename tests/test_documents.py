import gzip
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QMimeData, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMessageBox

from desk_tools import move_lines
from library_copy import copy_library
from main import AppWindow
from page_store import PageStore
from storage import Document, read_draft
from writing import tsv_table, normalize, expand, clipboard_md, replace_all


class TabTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.files = []
        for i in range(3):
            p = self.base / f"第{i}篇.md"
            p.write_text("# 标题\n\n正文 " + str(i), encoding="utf-8")
            self.files.append(p)
        self.w = AppWindow(self.base/"settings", self.files[0])
        self.w.show()
        self.app.processEvents()
        self.tabs = self.w.tabs
        self.ed = self.w.editor
        self.messages = self.enterContext(patch.object(QMessageBox, "warning"))

    def tearDown(self):
        for t in self.tabs.ordered():
            t.dirty = False
        self.w.dirty = False
        self.w.close()
        self.w.deleteLater()
        self.app.processEvents()
        self.messages.assert_not_called()

    def test_independent_undo_draft_and_session(self):
        a, b, _ = self.files
        first = self.tabs.current
        self.ed.insertPlainText("A😀")
        self.w.open_file(b)
        self.assertEqual(read_draft(first.draft)[1], "A😀# 标题\n\n正文 0")
        second = self.tabs.current
        self.ed.insertPlainText("B")
        self.tabs.walk(False)
        self.assertIs(self.tabs.current, first)
        self.assertEqual(self.ed.textCursor().position(), 3)
        self.ed.undo()
        self.assertFalse(self.w.dirty)
        self.tabs.walk(True)
        self.assertIs(self.tabs.current, second)
        self.assertTrue(self.ed.markdown().startswith("B"))
        self.ed.undo()
        self.assertFalse(self.tabs.has_dirty())
        self.ed.redo()
        self.assertTrue(self.tabs.save_all())
        self.tabs.pin(second)
        self.w.set_mode(1)
        self.assertTrue(self.w.close())
        self.assertFalse(first.draft.exists())
        self.assertFalse(second.draft.exists())
        other = AppWindow(self.base/"settings")
        self.assertEqual([t.doc.path for t in other.tabs.ordered()], [b, a])
        self.assertEqual(other.doc.path, b)
        self.assertTrue(other.tabs.current.pinned)
        self.assertEqual(other.mode, 1)
        self.assertEqual(other.editor.markdown(), "B# 标题\n\n正文 1")
        other.close()
        other.deleteLater()

    def test_two_dirty_tabs_and_cancel(self):
        self.ed.insertPlainText("保留甲")
        self.w.open_file(self.files[1])
        self.ed.insertPlainText("保留乙")
        with patch.object(QMessageBox, "question", side_effect=[QMessageBox.Discard, QMessageBox.Cancel]):
            self.assertFalse(self.w.close())
        self.assertTrue(all(t.dirty for t in self.tabs.ordered()))
        self.assertTrue(self.tabs.save_all())
        self.assertTrue(self.files[0].read_text(encoding="utf8").startswith("保留甲"))
        self.assertTrue(self.files[1].read_text(encoding="utf8").startswith("保留乙"))

    def test_split_and_live_preview(self):
        a, b, _ = self.files
        self.w.open_file(b)
        self.tabs.split(self.tabs.find(a))
        self.tabs.other.insertPlainText("右文")
        self.tabs.side_backup()
        self.assertTrue(read_draft(self.tabs.side.draft)[1].startswith("右文"))
        self.tabs.other.setFocus()
        self.app.processEvents()
        self.assertTrue(self.w.save_focused())
        self.assertEqual(self.w.doc.path, b)
        self.assertEqual(self.tabs.side.doc.path, a)
        self.assertTrue(a.read_text(encoding="utf8").startswith("右文"))
        self.tabs.preview()
        self.assertEqual(self.w.mode, 1)
        self.ed.insertPlainText("实时修改")
        self.tabs.render()
        self.assertIn("实时修改", self.tabs.reader.toPlainText())
        self.tabs.preview()
        self.assertTrue(self.tabs.panel.isHidden())
        self.assertEqual(len(self.tabs.items), 2)

    def test_folds_and_reordering(self):
        text = "# A\n## a1\n正文\n## a2\n# B\n结束\n"
        self.w.load(Document(text))
        self.w.tools.fold(0)
        self.assertFalse(self.ed.document().findBlockByNumber(1).isVisible())
        self.assertTrue(self.ed.document().findBlockByNumber(4).isVisible())
        self.assertEqual(self.ed.markdown(), text)
        self.w.tools.reorder(0, 4)
        self.assertEqual(self.ed.markdown(), "# B\n结束\n# A\n## a1\n正文\n## a2\n")
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), text)

    def test_recover_all_and_spellcheck_excludes_code(self):
        from storage import write_draft
        from spelling import unknown_words
        for index, p in enumerate(self.files[1:]):
            write_draft(self.w.data_dir / f"draft-test-{index}.json", Document.load(p),
                        "helllo\n~~~python\nexamplle\n~~~")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
            self.assertTrue(self.w.recover())
        self.assertEqual(sum(t.dirty for t in self.tabs.ordered()), 2)
        self.assertEqual([x[0] for x in unknown_words(self.w)], ["helllo"])

    def test_snapshot_paths_respect_filename_case(self):
        history = self.w.history
        upper, lower = self.base / "A.md", self.base / "a.md"
        history.record(upper, "A")
        if os.name == "nt":
            self.assertEqual(history.entries(lower), history.entries(upper))
        else:
            self.assertFalse(history.entries(lower))
            history.record(lower, "a")
            self.assertEqual(len(history.entries(upper)), 1)
            self.assertNotEqual(history.entries(upper), history.entries(lower))

    def test_snapshots_and_slash(self):
        p = self.files[0]
        initial = self.ed.markdown()
        self.ed.insertPlainText("改动")
        self.assertTrue(self.w.save())
        self.assertTrue(self.w.save())
        copies = self.w.history.entries(p)
        self.assertEqual(len(copies), 2)
        self.assertEqual(gzip.decompress(copies[-1].read_bytes()).decode(), initial)
        self.w.new()
        QTest.keyClicks(self.ed, "/")
        self.assertTrue(self.w.tools.pop.isVisible())
        self.w.tools.pop.actions()[0].trigger()
        self.w.tools.pop.close()
        self.assertEqual(self.ed.markdown(), "# ")

    def test_background_rename_and_close_others(self):
        self.w.workspace.set_root(self.base)
        self.w.open_file(self.files[0])
        self.w.open_file(self.files[1])
        first = self.tabs.find(self.files[0])
        with self.w.workspace._page_change():
            self.w.workspace._apply(self.w.workspace.store.rename(self.files[0], "新名字"))
        self.assertEqual(first.doc.path, self.base / "新名字.md")
        self.tabs.pin(first)
        self.w.open_file(self.files[2])
        self.tabs.close_many(self.tabs.ordered()[0:-1])
        self.assertEqual(len(self.tabs.items), 2)
        self.assertEqual(self.tabs.at(0), first)


class WritingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_table_clipboard_template_and_cleanup(self):
        self.assertIn(r"a\|b", tsv_table('甲\t乙\n"a|b"\t"多\n行"\n'))
        self.assertIn("多<br>行", tsv_table('甲\t乙\n1\t"多\n行"\n'))
        self.assertEqual(expand("{{标题}} · {{作者}}", "论文", "Markleaf"), "论文 · Markleaf")
        self.assertEqual(normalize("使用Qt写作,可以\n~~~\n使用Qt\n~~~\n"),
                         "使用 Qt 写作，可以\n~~~\n使用Qt\n~~~\n")
        self.assertEqual(move_lines("甲\n乙\n", 0, 1, 2), ("乙\n甲\n", 1))
        mime = QMimeData()
        mime.setHtml("<h1>文稿</h1><p><b>标题</b></p>")
        self.assertIn("**标题**", clipboard_md(mime))

    def test_library_copy_excludes_git_restores_trash(self):
        with TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            root = folder / "原库"
            root.mkdir()
            store = PageStore(root)
            page = store.create("笔记").path
            store.toggle_favorite(page)
            deleted = store.create("旧文").path
            store.delete(deleted)
            (root/".git").mkdir()
            (root/".git"/"config").write_bytes(b"private")
            copied = copy_library(root, folder, "副本")
            self.assertFalse((copied/".git").exists())
            new = PageStore(copied)
            self.assertEqual(new.favorites(), [copied / page.name])
            new.restore(new.trash_items()[0].id)
            self.assertTrue((copied / deleted.name).is_file())
            self.assertFalse(deleted.exists())
            with self.assertRaises(ValueError):
                copy_library(root, folder, "副本")
            with self.assertRaises(ValueError):
                copy_library(root, root, "嵌套")
