"""Measure the gap after rendered images instead of relying on CSS text."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from editor import Editor
from render import Reader, local_image


class ImageSpacingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.ink = QColor("#118866")
        image = QImage(650, 430, QImage.Format_RGB32)
        image.fill(self.ink)
        self.assertTrue(image.save(str(self.base / "LumaCut-Windows.png")))
        self.editor = Editor()
        self.editor.apply_style(17, False, False)
        self.reader = Reader()
        for view in (self.editor, self.reader):
            self.addCleanup(view.deleteLater)
            self.addCleanup(view.close)
            view.resize(840, 950)
            view.show()
        self.app.processEvents()

    def check_gap(self, view, markup):
        source = markup + "\n\n## 安装与启动"
        if view is self.editor:
            view.load(source, self.base)
            view.moveCursor(QTextCursor.End)
        else:
            view.display(source, self.base, False, 17)
        self.app.processEvents()

        # Qt's block rectangle can omit the extra leading after the bitmap.
        # Compare the actual painted bottom with the next heading's position.
        image = view.viewport().grab().toImage()
        dpr = image.devicePixelRatio()
        x = image.width() // 2
        rows = [y for y in range(image.height()) if image.pixelColor(x, y) == self.ink]
        self.assertTrue(rows, "Expected the image to be painted")
        bottom = (rows[-1] + 1) / dpr
        doc = view.document()
        heading = doc.find("安装与启动")
        self.assertFalse(heading.isNull())
        top = doc.documentLayout().blockBoundingRect(heading.block()).top()
        gap = top - bottom
        self.assertGreaterEqual(gap, -1, "The heading overlaps the image")
        if view is self.editor:
            self.assertEqual(view.markdown(), source)
            self.assertFalse(doc.isUndoAvailable())
            # The editor keeps the source's empty line and its own line spacing.
            self.assertLess(gap, 60)
        else:
            self.assertLess(gap, 60)
        if 'width="650"' in markup:
            self.assertAlmostEqual(len(rows) / dpr, 430, delta=3)

    def test_image_before_heading(self):
        img = '<img src="LumaCut-Windows.png" width="650" alt="软件界面" />'
        for markup in (img, f'<p align="center">\n{img}\n</p>',
                       f"<picture>{img}</picture>", f'<a href="https://example.org">{img}</a>',
                       '<img src="LumaCut-Windows.png" width="65%">', '![截图](LumaCut-Windows.png)'):
            for view in (self.editor, self.reader):
                with self.subTest(markup=markup, view=type(view).__name__):
                    self.check_gap(view, markup)

    def picture_bounds(self, view):
        bitmap = view.viewport().grab().toImage()
        dpr = bitmap.devicePixelRatio()
        rows = [y for y in range(bitmap.height()) if bitmap.pixelColor(round(4 * dpr), y) == self.ink]
        self.assertTrue(rows, "Expected the image to start at the left edge of the text")
        middle = (rows[0] + rows[-1]) // 2
        columns = [x for x in range(bitmap.width()) if bitmap.pixelColor(x, middle) == self.ink]
        return columns[0] / dpr, rows[0] / dpr, len(columns) / dpr, len(rows) / dpr

    def test_offscreen_picture_reserves_space_without_decoding_until_scroll(self):
        e = self.editor
        source = "正文\n" * 100 + "![配图](LumaCut-Windows.png)\n下文"
        with patch("highlight.local_image", wraps=local_image) as decode:
            e.load(source, self.base)
            self.app.processEvents()
            e.resize(440, 850)
            self.app.processEvents()
            doc = e.document()
            bounds = doc.documentLayout().blockBoundingRect
            image = doc.lastBlock().previous()
            height = doc.size().height()
            below = bounds(doc.lastBlock()).top()
            self.assertGreater(bounds(image).top(), e.viewport().height())
            self.assertGreater(bounds(image).height(), 200)
            decode.assert_not_called()

            bar = e.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.app.processEvents()
            _, _, width, painted = self.picture_bounds(e)
            decode.assert_called_once()
            self.assertAlmostEqual(painted, width * 430 / 650, delta=2)
            self.assertEqual(bounds(doc.lastBlock()).top(), below)
            self.assertEqual(doc.size().height(), height)
            self.assertEqual(e.markdown(), source)
            self.assertFalse(doc.isUndoAvailable())

    def test_reader_defers_offscreen_images_and_keeps_document_height(self):
        r = self.reader
        source = "# 首页\n\n" + "正文\n\n" * 40 + ('![配图](LumaCut-Windows.png "width=320")\n\n' * 10)
        with patch("render.local_image", wraps=local_image) as decode:
            r.display(source, self.base, False, 17)
            self.app.processEvents()
            doc = r.document()
            height = doc.size().height()
            r.viewport().grab()
            decode.assert_not_called()
            bar = r.verticalScrollBar()
            bar.setValue(bar.maximum())
            self.app.processEvents()
            frame = r.viewport().grab().toImage()
            self.assertIn(self.ink, [frame.pixelColor(60, y) for y in range(30, frame.height(), 100)])
            decode.assert_called_once()
            self.assertAlmostEqual(doc.size().height(), height, delta=1)
            self.assertEqual(bar.value(), bar.maximum())
            self.assertEqual(doc.find("\ufffc").charFormat().toImageFormat().width(), 320)

    def test_reader_reuse_checks_image_replacement_and_width(self):
        r = self.reader
        source = ("![图](LumaCut-Windows.png)\n\n" + "正文\n\n" * 50) * 5
        context = self.editor.html_context

        def display():
            r.display(source, self.base, False, 17, html_context=context, reuse=True)
            self.app.processEvents()

        display()
        self.assertAlmostEqual(self.picture_bounds(r)[3], 430, delta=2)
        replacement = QImage(240, 110, QImage.Format_RGB32)
        replacement.fill(self.ink)
        self.assertTrue(replacement.save(str(self.base / "LumaCut-Windows.png")))
        display()
        self.assertAlmostEqual(self.picture_bounds(r)[3], 110, delta=2)
        replacement.fill(QColor("#aa2244"))
        self.assertTrue(replacement.save(str(self.base / "LumaCut-Windows.png")))
        display()
        self.assertEqual(r.viewport().grab().toImage().pixelColor(60, 60), QColor("#aa2244"))

    def test_reader_keeps_heading_after_resizing_an_illustrated_page(self):
        r = self.reader
        source = ("![图](LumaCut-Windows.png)\n\n" * 6 + "# 保持阅读位置\n\n" + "正文\n\n" * 70)
        r.display(source, self.base, False, 17)
        self.app.processEvents()
        r.jump(0)
        cursor = r.document().find("保持阅读位置")
        before = r.cursorRect(cursor).top()
        r.resize(430, 950)
        QTest.qWait(250)
        self.assertAlmostEqual(r.cursorRect(r.document().find("保持阅读位置")).top(), before, delta=2)

    def test_failed_decode_reveals_label_and_releases_reserved_space(self):
        e = self.editor
        source = "上文\n![配图](LumaCut-Windows.png)\n下文"
        # The header is readable, but the pixels cannot be decoded during paint.
        with patch("highlight.local_image", return_value=None) as decode:
            e.load(source, self.base)
            e.viewport().grab()
            self.app.processEvents()
            block = e.document().findBlockByNumber(1)
            bounds = e.document().documentLayout().blockBoundingRect
            self.assertLess(bounds(block).height(), 2 * bounds(block.previous()).height())
            label = block.text().index("配图")
            self.assertTrue(any(span.start <= label < span.start + span.length
                                and span.format.foreground().color().alpha()
                                for span in block.layout().formats()))
            decode.assert_called_once()
            self.assertEqual(e.markdown(), source)
            self.assertFalse(e.document().isUndoAvailable())

        e.load(source, self.base)
        self.app.processEvents()
        self.assertAlmostEqual(self.picture_bounds(e)[3], 430, delta=2)

    def test_reload_refreshes_picture_dimensions_and_pixels(self):
        e = self.editor
        source = "上文\n![配图](LumaCut-Windows.png)\n下文"
        e.load(source, self.base)
        self.app.processEvents()
        self.assertAlmostEqual(self.picture_bounds(e)[3], 430, delta=2)
        self.ink = QColor("#2288bb")
        replacement = QImage(240, 100, QImage.Format_RGB32)
        replacement.fill(self.ink)
        self.assertTrue(replacement.save(str(self.base / "LumaCut-Windows.png")))
        e.load(source, self.base)
        self.app.processEvents()
        _, _, width, height = self.picture_bounds(e)
        self.assertAlmostEqual(width, 240, delta=2)
        self.assertAlmostEqual(height, 100, delta=2)

    def test_large_picture_matches_reader_on_resize(self):
        picture = QImage(1380, 913, QImage.Format_RGB32)
        picture.fill(self.ink)
        self.assertTrue(picture.save(str(self.base / "LumaCut-Windows.png")))
        for markup in ("![轻剪工作区，左侧选素材，中间预览，右侧调属性，底部剪辑多轨时间线](LumaCut-Windows.png)",
                       '<img src="LumaCut-Windows.png" width="100%">'):
            source = "上文\n\n" + markup + "\n\n## 安装与启动"
            self.editor.load(source, self.base)
            self.reader.display(source, self.base, False, 17)
            for width in (790, 360, 1170):
                with self.subTest(markup=markup, width=width):
                    for view in (self.reader, self.editor):
                        view.resize(width, 950)
                    # Decoding a large HTML image can delay the reader's resize timer.
                    for _ in range(200):
                        QTest.qWait(10)
                        if not (self.reader._resize.isActive() or self.editor._preview_resize.isActive()):
                            break
                    else:
                        self.fail("Image previews did not finish resizing")
                    left, top, w, h = self.picture_bounds(self.editor)
                    x, _, rw, rh = self.picture_bounds(self.reader)
                    self.assertAlmostEqual(left, x, delta=1)
                    self.assertAlmostEqual(rw, self.reader.viewport().width() - 20, delta=1)
                    self.assertAlmostEqual(w, rw, delta=1)
                    self.assertAlmostEqual(h, rh, delta=2)
                    self.assertAlmostEqual(h, w * 913 / 1380, delta=2)
                    doc = self.editor.document()
                    bounds = doc.documentLayout().blockBoundingRect
                    above = top - bounds(doc.firstBlock()).bottom()
                    below = bounds(doc.lastBlock()).top() - top - h
                    self.assertTrue(0 <= above < 45, above)
                    self.assertTrue(0 <= below < 45, below)
                    self.assertEqual(self.editor.markdown(), source)
                    self.assertFalse(doc.isUndoAvailable())

    def test_portrait_and_explicit_width_keep_their_aspect_ratio(self):
        picture = QImage(300, 1200, QImage.Format_RGB32)
        picture.fill(self.ink)
        self.assertTrue(picture.save(str(self.base / "portrait.png")))
        self.editor.resize(400, 850)
        for hint, expected in (("", 128), (' "width=90"', 90)):
            with self.subTest(hint=hint):
                self.editor.load(f"正文\n![竖图](portrait.png{hint})\n下文", self.base)
                self.app.processEvents()
                left, _, width, height = self.picture_bounds(self.editor)
                self.assertAlmostEqual(left, 0, delta=1)
                self.assertAlmostEqual(width, expected, delta=1)
                self.assertAlmostEqual(height, expected * 4, delta=2)
                self.assertEqual(self.editor.horizontalScrollBar().maximum(), 0)

    def test_scrollbar_does_not_toggle_image_width(self):
        source = "正文\n\n![图片](LumaCut-Windows.png)\n\n后文"
        for view in (self.editor, self.reader):
            with self.subTest(view=type(view).__name__):
                view.resize(520, 800)
                if view is self.editor:
                    view.load(source, self.base)
                else:
                    view.display(source, self.base, False, 17)
                self.app.processEvents()
                before = self.picture_bounds(view)
                view.resize(520, round(view.document().size().height()) - 3)
                QTest.qWait(180)
                self.assertTrue(view.verticalScrollBar().isVisible())
                self.assertEqual(self.picture_bounds(view), before)
                timer = view._preview_resize if view is self.editor else view._resize
                self.assertFalse(timer.isActive())

    def test_revealing_image_source_repositions_following_table(self):
        source = "正文\n\n![图片](LumaCut-Windows.png)\n\n|标题|\n|---|\n|内容|"
        e = self.editor
        e.load(source, self.base)
        self.app.processEvents()
        table = e.tables.views[0]
        initial = table.y()
        QTest.mouseClick(e.viewport(), Qt.LeftButton, pos=e._pictures[0][0].center().toPoint())
        self.app.processEvents()
        self.assertEqual(e.textCursor().blockNumber(), 2)
        self.assertLess(table.y(), initial - 300)
        e.moveCursor(QTextCursor.Start)
        self.app.processEvents()
        self.assertEqual(table.y(), initial)
        self.assertEqual(e.markdown(), source)
        self.assertFalse(e.document().isUndoAvailable())

    def test_prose_after_image_keeps_normal_line_spacing(self):
        self.reader.display('<img src="LumaCut-Windows.png">\n\n第一行\n第二行', self.base, False, 17)
        doc = self.reader.document()
        doc.documentLayout().documentSize()
        layout = doc.find("第一行").block().layout()
        self.assertGreaterEqual(layout.lineCount(), 2)
        first, second = layout.lineAt(0), layout.lineAt(1)
        self.assertGreater(second.y() - first.y(), first.height() * 1.2)
