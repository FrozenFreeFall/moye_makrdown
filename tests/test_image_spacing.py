"""Measure the gap after rendered images instead of relying on CSS text."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor, QImage, QTextCursor
from PySide6.QtWidgets import QApplication

from editor import Editor
from render import Reader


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
            self.assertLess(gap, 110 if markup.startswith("![") else 60)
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

    def test_prose_after_image_keeps_normal_line_spacing(self):
        self.reader.display('<img src="LumaCut-Windows.png">\n\n第一行\n第二行', self.base, False, 17)
        doc = self.reader.document()
        doc.documentLayout().documentSize()
        layout = doc.find("第一行").block().layout()
        self.assertGreaterEqual(layout.lineCount(), 2)
        first, second = layout.lineAt(0), layout.lineAt(1)
        self.assertGreater(second.y() - first.y(), first.height() * 1.2)
