import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QInputMethodEvent, QPainter, QTextCursor, QTextLayout
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox

from guide import GUIDE
from main import AppWindow
from storage import Document, read_draft, write_draft

KEY = Qt.Key
BUTTON = QMessageBox.StandardButton


class EditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setStyle("Fusion")

    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        self.win = AppWindow(self.folder)
        self.editor = self.win.editor
        self.win.resize(1120, 780)
        self.win.show()
        self.win.activateWindow()
        self.editor.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_guide_and_outline(self):
        self.assertEqual(self.editor.markdown(), GUIDE)
        self.assertEqual(self.win.sidebar.outline.count(), 6)
        self.win.navigate(2)
        self.assertEqual(self.editor.textCursor().block().text(), "## 今天的清单")
        self.win.load(Document("# 标题\n~~~py\n# 代码\n~~~\n\n小节\n---"))
        self.assertEqual(self.win.headings, [(0, 1, "标题"), (5, 2, "小节")])

    def test_bulk_load_indexes_and_formats_once(self):
        text = ("# 一段标题\n\n普通文字 😀\n\n" * 500) + "~~~py\nx = 1\n~~~\n"
        hl = self.editor.highlighter
        with patch.object(hl, "index_markup", wraps=hl.index_markup) as index, \
                patch.object(hl, "highlightBlock", wraps=hl.highlightBlock) as highlight:
            self.win.load(Document(text))
            index.assert_called_once()
            self.assertEqual(highlight.call_count, self.editor.document().blockCount())
        self.assertFalse(self.editor.document().isUndoAvailable())
        self.assertEqual(hl.code_number(2001), 1)
        self.editor.insertPlainText("输入")
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), text)
        self.assertFalse(self.win.dirty)

    def test_fast_outline_matches_reader_and_preserves_spelling_tokens(self):
        from render import parser
        from rich_md import heading_title

        md = parser()
        for text in (
                "# 简介\n\n文字 **加粗**\n  ## 第二节 😀\n###\n",
                "# **重点** 和 [链接][ref]\n\n[ref]: page.md\n\n[TOC]",
                "---\ntitle: md\n---\n\n> # 引用\n\n- ## 项目\n\n章节\n===",
                "~~~md\n# 例子\n~~~\n<h2>标题</h2>\n\n# 结尾 ###",
                "引用[^1]\n\n[^1]: ## 脚注标题\n\n# 正文",
        ):
            with self.subTest(text=text):
                tokens = md.parse(text)
                headings = [(t.map[0], int(t.tag[1]), heading_title(tokens, i) or "未命名标题")
                            for i, t in enumerate(tokens) if t.type == "heading_open" or "heading" in t.meta]
                rows = {t.map[0] for t in tokens if t.type == "moye_toc" and t.level == 0}
                self.assertEqual(self.win._outline(text), (headings, rows))
        tokens = self.win.markdown_parser.parse("~~~py\nx = 1\n~~~")
        self.assertEqual(tokens[0].type, "fence")

    def test_reader_reuses_unchanged_picture_page_without_restyling_hidden_editor(self):
        from render import _page

        w = self.win
        path = self.folder / "阅读.md"
        text = "# 原稿\n\n" + "![插图](missing.png)\n\n" * 8 + "~~~py\nprint(1)\n~~~"
        path.write_text(text, encoding="utf-8")
        w.open_file(path)
        with patch("render._page", wraps=_page) as render:
            with patch.object(self.editor, "apply_style", wraps=self.editor.apply_style) as style:
                QTest.mouseClick(w.mode_buttons[2], Qt.LeftButton)
                style.assert_not_called()
            self.assertIn("原稿", w.reader.toPlainText())
            w.set_mode(0)
            w.set_mode(2)
            render.assert_called_once()
            self.assertEqual(w.reader._snippets, ["print(1)\n"])
            w.set_mode(0)
            self.editor.insertPlainText("改动\n\n")
            w.set_mode(2)
            self.assertEqual(render.call_count, 2)
            self.assertIn("改动", w.reader.toPlainText())
        w.set_mode(0)
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), text)
        self.assertFalse(w.dirty)

    def test_switch_preserves_buffer_and_undo(self):
        self.win.new()
        self.editor.insertPlainText("第一行\n😀\u00a0第二行\n")
        self.assertTrue(self.win.dirty)
        for mode in (1, 2, 0):
            self.win.set_mode(mode)
            self.win.toggle_theme()
            self.win.zoom(1)
        self.assertEqual(self.editor.markdown(), "第一行\n😀\u00a0第二行\n")
        self.editor.undo()
        self.assertEqual(self.editor.markdown(), "")
        self.assertFalse(self.win.dirty)
        self.editor.redo()
        self.assertTrue(self.win.dirty)

    def test_live_formats_and_active_line(self):
        self.win.load(Document("# 标题\n\n😀 **文字**\n"))
        block = self.editor.document().firstBlock()
        spans = block.layout().formats()
        self.assertEqual(spans[0].format.foreground().color().alpha(), 0)
        self.editor.jump(0)
        spans = block.layout().formats()
        self.assertEqual(spans[0].format.foreground().color().alpha(), 255)
        self.win.set_mode(1)
        self.assertFalse(self.win.dirty)
        self.assertFalse(self.editor.document().isUndoAvailable())

    def assert_caret(self, visible=True):
        self.app.processEvents()
        viewport = self.editor.viewport()
        rect = self.editor.cursorRect()
        self.assertTrue(viewport.rect().contains(rect.center()))
        image = viewport.grab().toImage()
        scale = image.devicePixelRatio()
        # Sample inside the bar. At 150% its left edge can fall between pixels.
        x = int((rect.left() + rect.width() / 2) * scale)
        color = QColor(self.editor.highlighter.accent)
        pixels = [image.pixelColor(x, round(y * scale))
                  for y in range(rect.top() + 1, rect.bottom())]
        self.assertTrue(pixels)
        self.assertEqual(all(pixel == color for pixel in pixels), visible)

    def test_click_caret_stays_at_the_insertion_point(self):
        self.win.load(Document("# 我的标题\n\n今天开始写作\n\n"))
        for mode, dark, block, offset in [(0, False, 2, 6), (0, True, 0, 4),
                                           (1, True, 2, 2), (1, False, 3, 0)]:
            with self.subTest(mode=mode, dark=dark, block=block):
                self.win.set_mode(mode)
                if self.win.dark != dark:
                    self.win.toggle_theme()
                c = QTextCursor(self.editor.document().findBlockByNumber(block))
                c.setPosition(c.position() + offset)
                point = self.editor.cursorRect(c).center()
                QTest.mouseClick(self.editor.viewport(), Qt.MouseButton.LeftButton, pos=point)
                self.assertEqual(self.editor.textCursor().position(), c.position())
                self.assert_caret()
                if mode == 0 and not dark:
                    QTest.qWait(550)  # Sample both phases of Qt's default blink.
                    self.assert_caret()
                    self.editor.insertPlainText("！")
                    self.assertEqual(self.editor.textCursor().block().text(), "今天开始写作！")
                    self.assert_caret()
                    self.editor.undo()
        self.assertFalse(self.win.dirty)

    def test_caret_respects_selection_focus_and_ime(self):
        self.win.load(Document("输入位置"))
        self.editor.jump(0)
        self.assert_caret()
        self.editor.selectAll()
        self.assert_caret(False)
        self.editor.moveCursor(QTextCursor.MoveOperation.Start)
        self.assert_caret()
        self.win.open_find()
        self.assert_caret(False)
        self.win.find.dismiss()
        self.assert_caret()
        self.app.sendEvent(self.editor, QInputMethodEvent("pin", []))
        self.assert_caret(False)
        self.app.sendEvent(self.editor, QInputMethodEvent())
        self.assert_caret()
        self.assertFalse(self.win.dirty)

    def test_task_marker_waits_for_line_layout(self):
        self.win.load(Document("标题\n- [ ] 待办\n后文"))
        self.app.processEvents()
        ed = self.editor
        self.assertEqual(len(ed._boxes), 1)
        doc = ed.document()
        task = doc.findBlockByNumber(1)
        task.layout().clearLayout()
        ed._boxes.clear()
        image = QImage(ed.viewport().size(), QImage.Format_ARGB32)
        # Fail safely instead of letting an invalid QTextLine crash the test process.
        with patch.object(QTextLayout, "lineAt", side_effect=AssertionError("No lines yet")):
            with QPainter(image) as painter:
                ed._paint_blocks(painter)
        self.assertFalse(ed._boxes)
        doc.markContentsDirty(task.position(), task.length())
        ed.viewport().grab()
        self.assertEqual(len(ed._boxes), 1)

    def test_task_and_list_continuation(self):
        self.win.load(Document("- [ ] 今天\n\n12. 明天"))
        self.app.processEvents()
        box = self.editor._boxes[0][0]
        QTest.mouseClick(self.editor.viewport(), Qt.MouseButton.LeftButton, pos=box.center().toPoint())
        self.assertTrue(self.editor.markdown().startswith("- [x]"))
        self.editor.jump(0)
        QTest.keyClick(self.editor, KEY.Key_Return)
        self.assertEqual(self.editor.textCursor().block().text(), "- [ ] ")
        QTest.keyClick(self.editor, KEY.Key_Return)
        self.assertEqual(self.editor.textCursor().block().text(), "")
        self.editor.moveCursor(QTextCursor.MoveOperation.End)
        QTest.keyClick(self.editor, KEY.Key_Return)
        self.assertTrue(self.editor.markdown().endswith("\n13. "))

    def test_style_commands_and_emoji(self):
        self.win.load(Document("😀文字\n第二行"))
        self.editor._select(2, 4)
        QTest.keyClick(self.editor, KEY.Key_B, Qt.KeyboardModifier.ControlModifier)
        self.assertEqual(self.editor.markdown(), "😀**文字**\n第二行")
        self.editor.wrap("**")
        self.assertEqual(self.editor.markdown(), "😀文字\n第二行")
        self.editor.selectAll()
        self.editor.blocks("1. ")
        self.assertEqual(self.editor.markdown(), "1. 😀文字\n2. 第二行")
        self.editor.undo()
        self.assertFalse(self.win.dirty)

    def test_save_conflict_and_cancel(self):
        self.win.new()
        self.editor.insertPlainText("初稿")
        name = self.folder / "笔记.md"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(name), "")):
            self.assertTrue(self.win.save())
        self.assertEqual(name.read_text(encoding="utf-8"), "初稿")
        self.editor.insertPlainText("修改")
        self.win.backup()
        self.assertEqual(read_draft(self.win.draft)[1], "初稿修改")
        name.write_text("外部", encoding="utf-8")
        with patch.object(QMessageBox, "warning", return_value=BUTTON.Cancel):
            self.assertFalse(self.win.save())
        self.assertEqual(name.read_text(encoding="utf-8"), "外部")
        with patch.object(QMessageBox, "question", return_value=BUTTON.Cancel):
            self.win.new()
            self.assertFalse(self.win.close())
        self.assertEqual(self.editor.markdown(), "初稿修改")
        with patch.object(QMessageBox, "warning", return_value=BUTTON.Yes):
            self.assertTrue(self.win.save())
        self.assertFalse(self.win.draft.exists())

    def test_recover_and_save_image(self):
        md = self.folder / "新建.md"
        md.write_text("内容", encoding="utf-8")
        draft = self.folder / "draft-from-crash.json"
        write_draft(draft, Document.load(md), "草稿\n")
        with patch.object(QMessageBox, "question", return_value=BUTTON.Yes):
            self.assertTrue(self.win.recover())
        self.assertTrue(self.win.dirty)
        self.assertFalse(draft.exists())
        self.assertEqual(self.editor.markdown(), "草稿\n")
        pic = QImage(32, 32, QImage.Format.Format_RGB32)
        pic.fill(0x33aa88)
        self.editor.moveCursor(QTextCursor.MoveOperation.End)
        self.win.insert_image(pic)
        self.assertIn("![图片](<assets/", self.editor.markdown())
        self.assertEqual(len(list((self.folder / "assets").glob("*.png"))), 1)
        self.assertTrue(self.win.save())
        self.win.open_file(md)
        raw = self.editor.markdown()
        self.editor.moveCursor(QTextCursor.MoveOperation.End)
        last = self.editor.document().lastBlock()
        self.assertIsNotNone(self.editor.highlighter.picture(last.text()))
        self.assertEqual(raw, md.read_text(encoding="utf-8"))
        self.win.set_mode(2)
        self.assertIn("data:image/png", self.win.reader.toHtml())

    def test_keyboard_navigation(self):
        ctrl = Qt.KeyboardModifier.ControlModifier
        QTest.keyClick(self.editor, KEY.Key_F8)
        self.assertTrue(self.win.focus_mode)
        QTest.keyClick(self.editor, KEY.Key_Escape)
        self.assertFalse(self.win.focus_mode)
        QTest.keyClick(self.editor, KEY.Key_Slash, ctrl)
        self.assertEqual(self.win.mode, 1)
        QTest.keyClick(self.editor, KEY.Key_F, ctrl)
        self.assertTrue(self.win.find.isVisible())
        QTest.keyClick(self.win.find.query, KEY.Key_Escape)
        self.assertFalse(self.win.find.isVisible())
