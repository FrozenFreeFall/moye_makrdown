import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile, ZipInfo
import stat

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPointF, QUrl, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QInputDialog, QMessageBox, QToolTip

import knowledge
from knowledge_index import Index, frontmatter, inspect_page, markdown_link, set_properties
from knowledge_io import (
    archive_plan, duplicate_assets, make_archive, merge_pages, recycle_asset, rename_asset,
    split_pages, unpack_archive,
)
from knowledge_visuals import Picture
from page_store import PageStore


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.root = self.base / "测试笔记"
        self.root.mkdir()
        self.store = PageStore(self.root)

    def write(self, name, data):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data.encode() if isinstance(data, str) else data)
        return path

    def test_dividers_do_not_hide_content(self):
        source = "---\n普通段落\n\n![图](针.png)\n\n---\n# 标题"
        self.assertEqual(frontmatter(source), ({}, 0))
        src = self.write("内容.md", source)
        self.assertEqual(len(inspect_page(src, self.root).refs), 1)

    def test_properties_and_tokens(self):
        text = ('---\ntags:\n  - 技术\n  - 设计\nstatus: 草稿\nother: untouched\n---\n'
                '# 计划\n\n#今天\n\n- [ ] 读书\n  - [x] 复习\n\n'
                '~~~\n## 伪标题\n- [ ] 忽略\n![a](none.png)\n~~~\n'
                '[链接](目录/你好.md#标题)\n![图](assets/丢失.png)\n[外部](../secret.txt)\n'
                '[网页](https://example.org)\n')
        src = self.write("文稿.md", text)
        target = self.write("目录/你好.md", "# 标题")
        index = Index(self.root)
        page = index.pages[src]
        self.assertEqual(page.tags, {"技术", "设计", "今天"})
        self.assertEqual(len(page.headings), 1)
        self.assertEqual(len(page.tasks), 2)
        self.assertIn("- [x] 读书", page.tasks[0].toggle(text))
        self.assertEqual(index.incoming[target][0][0], src)
        self.assertEqual(len(page.refs), 3)
        self.assertEqual(len(list(index.problems())), 2)
        updated = set_properties(text, {"tags": "优化、产品", "status": "已发布", "author": "测试"})
        props, _ = frontmatter(updated)
        self.assertEqual(props["status"], "已发布")
        self.assertEqual(props["tags"], "优化, 产品")
        self.assertIn("other: untouched", updated)
        self.assertIn("# 计划\n", updated)

    def test_roundtrip_preserves_attachments_and_encoding(self):
        src = self.write("开发.md", "[更多](开发/教程.md)\r\n".encode("utf-8-sig"))
        child = self.write("开发/教程.md", "![封面](<配图/图片 1.jpg>)\n\n[文档][a]\n\n[a]: 资料.pdf")
        image = self.write("开发/配图/图片 1.jpg", b"jpeg-data")
        pdf = self.write("开发/资料.pdf", b"pdf-data")
        self.write("开发/不相关.docx", b"private")
        self.write(".git/私有.md", "# 私有")
        index = Index(self.root)
        files, issues = archive_plan(index, [src, child])
        self.assertEqual(issues, [])
        self.assertEqual(set(files), {src, child, image, pdf})
        archive = self.base / "开发.zip"
        make_archive(self.root, files, archive)
        change = unpack_archive(self.store, archive)
        self.assertEqual(len(change.paths), 2)
        self.assertEqual(change.path.parent.name, "开发 (2)")
        for path in files:
            self.assertEqual(path.read_bytes(), (change.path.parent / path.relative_to(self.root)).read_bytes())

    def test_untrusted_archive_is_not_partially_imported(self):
        archive = self.base / "非法.zip"
        for name in ("../outside.md", "/a.md", "C:/data.md", "a:b.md", ".git/a.md",
                     "..\\outside.md", "CON.md", "file.exe", "a/./b.md", "a/../b.md", "first.MD"):
            with self.subTest(name=name):
                with ZipFile(archive, "w") as file:
                    file.writestr("first.md", "正文")
                    file.writestr(name, "非法")
                with self.assertRaises(ValueError):
                    unpack_archive(self.store, archive)
                self.assertEqual(list(self.root.iterdir()), [])
        with ZipFile(archive, "w") as file:
            entry = ZipInfo("link.md")
            entry.external_attr = (stat.S_IFLNK | 0o777) << 16
            file.writestr(entry, b"../x")
        with self.assertRaises(ValueError):
            unpack_archive(self.store, archive)

    def test_split_merge_preserves_original_and_rewrites_images(self):
        original = "# 操作说明\n\n## 第一章\n![图](assets/图.png)\n~~~\n## 示例\n~~~\n## 第二章\n[一](一.md)"
        src = self.write("使用介绍.md", original)
        self.write("assets/图.png", b"image")
        self.write("一.md", "# 一")
        result = split_pages(self.store, src, 2)
        self.assertEqual(len(result.paths), 2)
        self.assertEqual(src.read_text(encoding="utf-8"), original)
        self.assertEqual((src.parent / "使用介绍/assets/图.png").read_bytes(), b"image")
        self.assertIn("../一.md", result.paths[1].read_text(encoding="utf-8"))
        other = self.write("其他/笔记.md", "![另一张](图.png)")
        self.write("其他/图.png", b"other")
        combined = merge_pages(self.store, [src, other], "汇总")
        contents = combined.path.read_text(encoding="utf-8")
        self.assertIn("# 汇总\n\n[TOC]\n\n## 操作说明\n\n### 第一章", contents)
        self.assertIn("~~~\n## 示例\n~~~", contents)
        page = inspect_page(combined.path, self.root)
        self.assertTrue(all(not ref.problem for ref in page.refs))
        self.assertEqual(page.refs[-1].target.read_bytes(), b"other")
        self.assertEqual(src.read_text(encoding="utf-8"), original)

    def test_rename_duplicate_recycle_restore(self):
        src = self.write("教程.md", "![图](assets/a.png)")
        asset = self.write("assets/a.png", b"pixels")
        other = self.write("assets/副本.png", b"pixels")
        groups = duplicate_assets(Index(self.root))
        self.assertEqual(groups[asset], groups[other])
        with self.assertRaises(ValueError):
            recycle_asset(self.store, asset)
        renamed = rename_asset(self.store, asset, "封面 图").moved[asset]
        self.assertTrue(renamed.is_file())
        self.assertEqual(inspect_page(src, self.root).refs[0].target, renamed)
        recycle_asset(self.store, other)
        self.assertFalse(other.exists())
        token = self.store.trash_items()[0].id
        self.write("assets/副本.png", b"new")
        result = self.store.restore(token)
        self.assertIsNone(result.path)
        self.assertEqual(next(iter(result.changed)).read_bytes(), b"pixels")
        self.assertEqual(other.read_bytes(), b"new")

    def test_markdown_link_special_chars(self):
        path = self.write("目录/新建.md", "")
        dest = self.write("目标 #1.md", "# 开始写作")
        link = markdown_link(path, dest, "标题 [A]", "开始写作")
        self.assertIn("%23", link)
        self.assertIn("%20", link)
        self.assertEqual(inspect_page(path, self.root, link).refs[0].target, dest)


class KnowledgeUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from main import AppWindow
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.warning = self.enterContext(patch.object(QMessageBox, "warning"))
        self.win = AppWindow(self.base / "app")
        self.root = self.base / "库"
        self.root.mkdir()
        self.src = self.root / "文章.md"
        self.src.write_text("# 标题\n## 小标题\n\n- [ ] 任务\n\n[链接](附录.md)\n", encoding="utf-8")
        self.dest = self.root / "附录.md"
        self.dest.write_text("# 首页", encoding="utf-8")
        self.win.workspace.set_root(self.root)
        self.win.open_file(self.src)
        self.win.show()
        self.app.processEvents()
        self.controller = self.win.findChild(knowledge.Knowledge) or knowledge.install(self.win)

    def tearDown(self):
        if self.win.dirty:
            self.win.save()
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.warning.assert_not_called()

    def test_catalog_tasks_and_link(self):
        c = self.controller
        index = c.scan()
        self.assertIn(self.src, index.pages)
        task = index.pages[self.src].tasks[0]
        c.task_action((self.src, task, knowledge._task_fields(task)), "toggle")
        self.assertIn("- [x]", self.win.editor.markdown())
        self.win.editor.undo()
        def choose(dialog):
            dialog.selected = self.dest, None
            return True
        with patch.object(knowledge._Listing, "run", choose):
            c.link()
        self.assertIn("[附录](附录.md)", self.win.editor.markdown())
        with patch.object(knowledge._Listing, "exec", return_value=False):
            for action in (c.tasks, c.assets, c.check, c.references, c.catalog):
                action()

    def test_double_bracket_create_link_and_hover(self):
        def new(dialog):
            dialog.find.setText("新目标")
            dialog.refresh()
            dialog.choose("link")
            return True
        with patch.object(knowledge._Listing, "run", new), \
                patch.object(QInputDialog, "getText", return_value=("新目标", True)):
            QTest.keyClicks(self.win.editor, "[[")
            self.app.processEvents()
        self.assertTrue((self.root / "新目标.md").is_file())
        self.assertEqual(self.win.doc.path, self.src)
        self.assertIn("[新目标](新目标.md)", self.win.editor.markdown())
        self.assertNotIn("[[", self.win.editor.markdown())
        with patch.object(QToolTip, "showText") as show:
            self.win.reader.highlighted.emit(QUrl("附录.md"))
            self.assertIn("首页", show.call_args.args[1])
            self.win.reader.highlighted.emit(QUrl("../外部.md"))
            self.assertEqual(show.call_count, 1)

    def test_catalog_combines_dates_and_body(self):
        self.dest.write_text("---\ntags: [领域]\nstatus: 草稿\n---\n# 首页\n\n命中内容\n", encoding="utf-8")
        def choose(dialog):
            dialog.refresh()
            dialog.find.setText("命中")
            for box, _ in dialog.criteria:
                if not box.itemText(0).startswith("创建") or hasattr(self.src.stat(), "st_birthtime"):
                    box.setCurrentIndex(1)
            dialog.refresh()
            self.assertEqual(dialog.count.text(), "1 项")
            self.assertIn("命中内容", dialog.tree.currentItem().text(6))
            dialog.choose("open")
            return True
        with patch.object(knowledge._Listing, "run", choose):
            self.controller.catalog()
        self.assertEqual(self.win.doc.path, self.dest)
        self.assertEqual(self.win.editor.textCursor().blockNumber(), 6)

    def test_thumbnail_grid_and_mosaic_undo(self):
        src = self.root / "测试图.png"
        image = QImage(96, 96, QImage.Format_RGB32)
        image.fill(0xffffff)
        for x in range(10, 72, 2):
            for y in range(10, 72):
                image.setPixel(x, y, 0x000000)
        self.assertTrue(image.save(str(src)))
        def choose(listing):
            listing.refresh()
            listing.switch_grid()
            listing._load_thumbnails()
            thumb = listing.grid.currentItem()
            self.assertIsNotNone(thumb)
            self.assertFalse(thumb.icon().isNull())
            listing.choose("refs")
            self.assertEqual(listing.selected, src)
            return False
        with patch.object(knowledge._Listing, "run", choose):
            self.controller.assets()
        dialog = Picture(self.win, src)
        canvas = dialog.canvas
        canvas.marks.append(("马赛克", "", "", [QPointF(.2, .2), QPointF(.8, .8)]))
        result = QImage.fromData(dialog.encoded())
        self.assertNotEqual(result.pixelColor(32, 32), image.pixelColor(32, 32))
        self.assertEqual(result.pixelColor(2, 2), image.pixelColor(2, 2))
        canvas.undo()
        result = QImage.fromData(dialog.encoded())
        self.assertEqual(result.pixelColor(32, 32), image.pixelColor(32, 32))
        dialog.close()

    def test_image_package_order_follows_manual_order(self):
        self.win.workspace.store.move(self.dest, None, 0)
        index = self.controller.scan()
        def all_pages(dialog):
            listing = dialog.findChild(knowledge.QListWidget)
            for n in range(listing.count()):
                listing.item(n).setCheckState(Qt.Checked)
            return QDialog.Accepted
        with patch.object(QDialog, "exec", all_pages):
            paths = knowledge._choose_pages(self.win, index, "排序测试", self.src)
        self.assertEqual(paths, [self.dest, self.src])
        files, issues = archive_plan(index, paths)
        archive = self.base / "有序.zip"
        make_archive(self.root, files, archive)
        store = self.win.workspace.store
        change = unpack_archive(store, archive)
        self.assertEqual([p.name for p in store.children(change.path.parent)], [self.dest.name, self.src.name])

    def test_picture_annotation_output(self):
        src = self.root / "图.png"
        bitmap = QImage(320, 200, QImage.Format_RGB32)
        bitmap.fill(0xffffff)
        self.assertTrue(bitmap.save(str(src)))
        dialog = Picture(self.win, src)
        dialog.show()
        self.app.processEvents()
        dialog.width_px.setValue(160)
        for tool in ("画框", "箭头", "文字", "画笔"):
            dialog.canvas.marks.append((tool, "#ff0000", "A", [QPointF(.2, .2), QPointF(.7, .8)]))
        for fmt in ("JPEG", "PNG"):
            dialog.format.setCurrentText(fmt)
            edited = QImage.fromData(dialog.encoded())
            self.assertEqual((edited.width(), edited.height()), (160, 100))
            self.assertNotEqual(edited.pixelColor(32, 20).name(), "#ffffff")
        dialog.close()
