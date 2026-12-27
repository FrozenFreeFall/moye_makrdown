"""Width metadata is an undoable document edit. The pixels on disk must stay unchanged."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QImage
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from editor import Editor
from highlight import with_image_width
from render import _page


class PictureResizeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.file = self.base / "图 片.png"
        image = QImage(300, 160, QImage.Format_RGB32)
        image.fill(Qt.green)
        self.assertTrue(image.save(str(self.file)))
        self.original = self.file.read_bytes()
        self.editor = Editor()
        self.addCleanup(self.editor.deleteLater)
        self.addCleanup(self.editor.close)
        self.editor.resize(750, 580)
        self.editor.apply_style(17, False, False)
        self.text = "正文\n![📎 配图](<图 片.png>)\n下文"
        self.editor.load(self.text, self.base)
        self.editor.show()
        self.editor.jump(0)
        self.app.processEvents()

    def test_drag_and_undo(self):
        e = self.editor
        image, grip, _, _ = e._pictures[0]
        position = grip.center().toPoint()
        end = position + QPoint(50, 0)
        self.assertEqual(image.left(), 0)
        expected = round(image.width() + 50)
        QTest.mousePress(e.viewport(), Qt.LeftButton, pos=position)
        QTest.mouseMove(e.viewport(), end)
        self.app.processEvents()
        self.assertEqual(e.markdown(), self.text)
        QTest.mouseRelease(e.viewport(), Qt.LeftButton, pos=end)
        self.app.processEvents()
        result = e.markdown()
        self.assertEqual(result, self.text.replace(">)", f'> "width={expected}")'))
        self.assertAlmostEqual(e._pictures[0][0].width(), expected, delta=1)
        html, _ = _page(result, self.base, "")
        self.assertIn(f'width="{expected}"', html)
        e.undo()
        self.assertEqual(e.markdown(), self.text)
        e.redo()
        self.assertEqual(e.markdown(), result)
        self.assertEqual(self.file.read_bytes(), self.original)

    def test_cancel_and_source_mode(self):
        e = self.editor
        position = e._pictures[0][1].center().toPoint()
        QTest.mousePress(e.viewport(), Qt.LeftButton, pos=position)
        QTest.keyClick(e, Qt.Key_Escape)
        QTest.mouseRelease(e.viewport(), Qt.LeftButton, pos=position + QPoint(-30, 0))
        self.assertEqual(e.markdown(), self.text)
        e.apply_style(17, False, True)
        self.app.processEvents()
        self.assertEqual(e._pictures, [])

    def test_title_and_paths_preserved(self):
        for source in ('![a](a.png)', '![📎](<图 片.png> "原有标题")',
                       "![a](a.png '文字')", "  ![a](<folder/a(1).jpg>)  "):
            updated = with_image_width(source, 320)
            self.assertIn("width=320", updated)
            resized = with_image_width(updated, 200)
            self.assertNotIn("width=320", resized)
            self.assertIn("width=200", resized)
            self.assertEqual(with_image_width(resized, None), source)
        self.assertEqual(with_image_width("正文", 300), "正文")

