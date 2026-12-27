from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from page_store import PageStore
from storage import Document


class PageStoreTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "知识库"
        self.root.mkdir()
        self.store = PageStore(self.root)

    def write(self, path, text, encoding="utf-8"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode(encoding))
        return target

    def test_hierarchy_existing_folder_favorites_and_search(self):
        page = self.store.create("笔记.md").path
        self.assertEqual(page.read_text(encoding="utf-8"), "# 笔记\n\n")
        child = self.store.create("任务", page).path
        folder = self.root / "老目录"
        folder.mkdir()
        leaf = self.store.create("新稿", folder).path
        legacy = self.write("老目录/旧稿.markdown", "旧的天气", "gb18030")
        other = self.write("附录.mdown", "abcdef")
        for name in (".git", ".moye", "venv", ".venv", "__pycache__", "node_modules", ".tmp"):
            self.write(f"{name}/天气.md", "天气")
        self.write("环境/pyvenv.cfg", "")
        self.write("环境/天气.md", "天气")
        self.assertEqual(set(self.store.children()), {folder, page, other})
        self.assertEqual(self.store.children(page), [child])
        self.assertEqual(self.store.parent(child), page)
        self.assertEqual(self.store.parent(leaf), folder)
        self.assertIsNone(self.store.parent(page))
        self.assertEqual(self.store.search("天气"), [legacy])
        self.assertEqual(self.store.search("ABC"), [other])
        self.assertEqual(self.store.search("老目录"), [folder])
        another = PageStore(self.root)
        self.assertTrue(self.store.toggle_favorite(child))
        self.assertEqual(another.favorites(), [child])
        self.assertFalse(self.store.toggle_favorite(child))
        self.assertFalse(another.is_favorite(child))

    def test_move_sort_rename_rewrite_and_preserve_legacy_encoding(self):
        src = self.write("A.markdown", "[孩子](A/c.mdown)\r\n![图](<assets/好 图.png>)", "utf-8-sig")
        child = self.write("A/c.mdown", "[父](../A.markdown) [同行](../b.md)", "utf-16")
        img = self.write("assets/好 图.png", "img")
        other = self.write("b.md", '[回](A/c.mdown#x "标题")\r\n[父]: A.markdown\r\n', "gb18030")
        code = self.write("Code.md", "`[a](A.markdown)`\n~~~\n[a](A.markdown)\n~~~\n[a](https://e/A.markdown)")
        untouched = code.read_bytes()
        parent = self.store.create("目标").path
        self.store.toggle_favorite(child)
        renamed = self.store.rename(src, "新 标题")
        self.assertEqual(renamed.moved[child], self.root / "新 标题/c.mdown")
        self.assertIn(other, renamed.changed)
        self.assertEqual(other.read_bytes(), '[回](新%20标题/c.mdown#x "标题")\r\n[父]: 新%20标题.markdown\r\n'.encode("gb18030"))
        self.assertEqual(code.read_bytes(), untouched)
        moved = self.store.move(renamed.path, parent)
        dest = moved.path
        self.assertEqual(dest, self.root / "目标/新 标题.markdown")
        self.assertIn(dest.parent / "assets/好 图.png", moved.changed)
        self.assertEqual((dest.parent / "assets/好 图.png").read_bytes(), img.read_bytes())
        self.assertIn("(目标/新%20标题/c.mdown#x", Document.load(other).text)
        c = dest.parent / "新 标题/c.mdown"
        self.assertEqual(self.store.favorites(), [c])
        self.assertEqual(Document.load(c).encoding, "utf-16-le")
        self.assertEqual(Document.load(dest).encoding, "utf-8-sig")
        self.assertIn("(../../b.md)", Document.load(c).text)
        self.store.move(parent, None, 0)
        self.assertEqual(PageStore(self.root).children()[0], parent)
        self.store.move(code, None, 1)
        self.assertEqual(PageStore(self.root).children()[1], code)

    def test_copy_and_trash_with_reused_name(self):
        src = self.write("A.md", "[c](A/C.md)")
        child = self.write("A/C.md", "[a](../A.md)")
        self.store.toggle_favorite(child)
        copied = self.store.copy(src)
        self.assertNotEqual(src, copied.path)
        self.assertIn("A%20-%20副本/C.md", Document.load(copied.path).text)
        self.assertEqual(self.store.children(src), [child])
        change = self.store.delete(src)
        self.assertEqual(change.deleted, {src, child})
        self.assertEqual(self.store.favorites(), [])
        item, = PageStore(self.root).trash_items()
        self.assertEqual(item.path, src)
        self.write("A.md", "new content")
        result = self.store.restore(item.id)
        self.assertNotEqual(result.path, src)
        self.assertEqual(src.read_text(), "new content")
        self.assertEqual(self.store.favorites(), self.store.children(result.path))
        self.assertIn("A%20%282%29/C.md", Document.load(result.path).text)
        self.assertEqual(self.store.trash_items(), [])

    def test_import_multiple_and_nested_pages_with_attachments(self):
        outside = self.base / "笔记包"
        page = self.write(outside / "甲.md", "![图](assets/a.png) [乙](乙.markdown)")
        child = self.write(outside / "甲/小节.mdown", "[父](../甲.md)")
        second = self.write(outside / "乙.markdown", "![图](assets/a.png)")
        self.write(outside / "assets/a.png", "new")
        self.write(outside / "misc.txt", "ignore unrelated files")
        self.write(outside / ".git/temp.md", "not a page")
        self.write("assets/a.png", "old")
        original = self.write("乙.md", "keep me")
        result = self.store.import_paths([page, second, child, child.parent])
        self.assertEqual(len(result.paths), 2)
        self.assertEqual(self.store.children(result.path), [self.root / "甲/小节.mdown"])
        self.assertEqual((self.root / "assets/a.png").read_text(), "old")
        self.assertEqual((self.root / "assets/a (2).png").read_text(), "new")
        self.assertIn(self.root / "assets/a (2).png", result.changed)
        self.assertIn("assets/a%20%282%29.png", Document.load(result.path).text)
        self.assertIn("乙%20%282%29.markdown", Document.load(result.path).text)
        self.assertEqual(original.read_text(), "keep me")
        self.store.import_paths([outside])
        self.assertFalse((self.root / "笔记包/.git").exists())
        self.assertFalse((self.root / "笔记包/misc.txt").exists())
        self.assertEqual((self.root / "笔记包/assets/a.png").read_text(), "new")

    def test_reject_paths_cycles_and_existing_content(self):
        src = self.store.create("父").path
        child = self.store.create("子", src).path
        outside = self.write(self.base / "outside.md", "keep")
        for name in ("父", "../outside", "../other.md", "A:B", ".git", "CON", r"x\y", " "):
            with self.subTest(name=name), self.assertRaises((OSError, ValueError)):
                self.store.create(name)
        with self.assertRaises(ValueError):
            self.store.move(src, child)
        with self.assertRaises(ValueError):
            self.store.copy(src, src)
        with self.assertRaises(ValueError):
            self.store.delete(outside)
        with self.assertRaises(ValueError):
            self.store.restore("../oops")
        self.assertEqual(outside.read_text(), "keep")
        self.assertTrue(child.is_file())

    def test_rollback_if_metadata_save_fails(self):
        src = self.write("源.md", "[子](源/子.md)")
        child = self.write("源/子.md", "body")
        ref = self.write("链接.md", "[源](源.md)")
        self.store.toggle_favorite(child)
        before = {p: p.read_bytes() for p in (src, child, ref)}
        with patch("page_store.atomic_write", side_effect=OSError("磁盘已满")):
            with self.assertRaises(OSError):
                self.store.rename(src, "目标")
        for path, data in before.items():
            self.assertEqual(path.read_bytes(), data)
        self.assertEqual(self.store.favorites(), [child])
        self.assertFalse((self.root / "目标.md").exists())

    def test_plain_directory_moves_children_and_restores_attachments(self):
        child = self.write("材料/清单.md", "[下载](file.pdf)")
        other = self.write("正文.md", "[索引](材料/清单.md)")
        extra = self.write("材料/file.pdf", "pdf")
        parent = self.store.create("归档").path
        moved = self.store.move(child.parent, parent)
        self.assertEqual(moved.path, self.root / "归档/材料")
        self.assertEqual(moved.moved[extra], moved.path / "file.pdf")
        self.assertEqual(Document.load(other).text, "[索引](归档/材料/清单.md)")
        self.store.delete(moved.path)
        restored = self.store.restore(self.store.trash_items()[0].id)
        self.assertEqual(restored.path, moved.path)
        self.assertEqual((restored.path / "file.pdf").read_text(), "pdf")
        self.assertEqual(Document.load(restored.path / child.name).text, "[下载](file.pdf)")

    def test_import_restricts_attachment_scope_and_ignores_code_and_urls(self):
        doc = ("![外部](../private.png) ![远程](https://example.com/image.png)\n"
               "`![示例](example.png)`\n\n    ![缩进](indented.png)\n"
               "~~~\n![代码](fenced.png)\n~~~\n\n![正常](img/a%23b.png)\n")
        source = self.write(self.base / "输入/图文.md", doc)
        for name in ("../private.png", "example.png", "indented.png", "fenced.png", "img/a#b.png"):
            self.write(source.parent / name, "image")
        result = self.store.import_paths([source])
        self.assertEqual(result.changed, {result.path, self.root / "img/a#b.png"})
        self.assertEqual(source.read_bytes(), result.path.read_bytes())

    def test_two_extensions_do_not_both_own_the_directory(self):
        primary = self.write("A.md", "main")
        secondary = self.write("A.markdown", "other")
        child = self.write("A/detail.md", "detail")
        self.store.rename(secondary, "B")
        self.assertEqual(self.store.children(primary), [child])
        self.assertTrue(child.exists())
        self.assertEqual((self.root / "B.markdown").read_text(), "other")

    def test_corrupt_metadata_is_not_overwritten(self):
        path = self.write("keep.md", "good")
        bad = self.write(".moye/pages.json", '{"order":{},"favorites":[],"trash":{"bad":null}}')
        saved = bad.read_bytes()
        with self.assertRaises(ValueError):
            self.store.delete(path)
        self.assertEqual(path.read_text(), "good")
        self.assertEqual(bad.read_bytes(), saved)

    def test_never_move_a_nested_project_with_a_page_or_folder(self):
        src = self.write("README.md", "document")
        git = self.write("README/.git/config", "repository")
        worktree = self.write("group/site/.git", "gitdir: elsewhere")
        nested = self.write("more/site/.moye/trash/item/page.md", "private")
        hidden = self.write("hidden/.cache/project/.git/config", "hidden project")
        target = self.store.create("目标").path
        for node, marker in ((src, git), (self.root / "group", worktree),
                             (self.root / "more", nested), (self.root / "hidden", hidden)):
            with self.subTest(node=node):
                with self.assertRaises(ValueError):
                    self.store.rename(node, "新位置")
                with self.assertRaises(ValueError):
                    self.store.move(node, target)
                with self.assertRaises(ValueError):
                    self.store.delete(node)
                self.assertTrue(node.exists())
                self.assertTrue(marker.exists())
        self.assertEqual(self.store.trash_items(), [])
        # The enclosing workspace's own metadata must not block normal operations.
        self.write(".git/config", "main repository")
        self.store.create("子页面", target)
        renamed = self.store.rename(target, "正常操作").path
        self.store.delete(renamed)
        self.assertEqual(self.store.restore(self.store.trash_items()[0].id).path, renamed)

    def test_never_follow_a_paired_or_nested_directory_link(self):
        page = self.write("README.md", "page")
        external = self.write(self.base / "outside/untouched.md", "data")
        link = self.root / "README"
        try:
            link.symlink_to(external.parent, target_is_directory=True)
        except OSError:
            import _winapi
            _winapi.CreateJunction(str(external.parent), str(link))
        self.assertEqual(self.store.search("untouched"), [])
        with self.assertRaises(ValueError):
            self.store.rename(page, "wrong")
        with self.assertRaises(ValueError):
            self.store.delete(page)
        group = self.root / "group"
        group.mkdir()
        link.rename(group / "link")
        with self.assertRaises(ValueError):
            self.store.move(group, page)
        self.assertTrue(page.is_file())
        self.assertEqual(external.read_text(), "data")
