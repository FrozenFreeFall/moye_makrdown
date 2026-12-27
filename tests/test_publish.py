import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree
from zipfile import ZipFile, ZIP_STORED

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from publish import rich_mime, Styles, install, verify_bundle
from publish_files import export_epub, export_docx, export_png

TEXT = r"""---
title: 私有元数据
---

[TOC]

# 中文测试

==重点== 脚注[^note] [链接](https://example.com)

> [!WARNING]
> 留意

## 记录

| 甲 | 乙 |
|----|----|
| 编号 | 42 |

- [ ] 未完成
- [x] 完成

$$\frac{a}{b}$$

![配图](asset.png)

[^note]: 来源
"""


class PublishTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        pic = QImage(100, 50, QImage.Format_RGB32)
        pic.fill(0x00AA33)
        pic.save(str(self.base / "asset.png"))

    def test_epub_contains_nav_manifest_and_images(self):
        dest = self.base / "test.epub"
        export_epub(dest, TEXT, self.base, "标题 & 中文")
        with ZipFile(dest) as book:
            mime = book.infolist()[0]
            self.assertEqual(mime.compress_type, ZIP_STORED)
            self.assertEqual(book.read(mime), b"application/epub+zip")
            for name in book.namelist():
                if name.endswith(("xml", "xhtml", "opf")):
                    ElementTree.fromstring(book.read(name))
            text = book.read("OEBPS/article.xhtml").decode()
            self.assertNotIn("data:image", text)
            self.assertNotIn("私有元数据", text)
            self.assertIn("☑", text)
            self.assertIn("images/p1.png", text)
            self.assertIn("article.xhtml#记录", book.read("OEBPS/nav.xhtml").decode())

    def test_export_backends(self):
        self.assertTrue(verify_bundle())

    def test_docx_editable_content(self):
        from docx import Document
        dest = self.base / "test.docx"
        export_docx(dest, TEXT, self.base, "测试")
        doc = Document(dest)
        self.assertEqual(doc.core_properties.title, "测试")
        self.assertEqual(len(doc.inline_shapes), 2)
        self.assertEqual(doc.tables[0].cell(1, 1).text, "42")
        self.assertTrue(any(p.text == "中文测试" and p.style.name == "Heading 1" for p in doc.paragraphs))
        self.assertTrue(any("☑" in p.text for p in doc.paragraphs))

    def test_png_and_rich_copy(self):
        dest = self.base / "export.png"
        export_png(dest, TEXT, self.base, "标题")
        output = QImage(str(dest))
        self.assertEqual(output.width(), 900)
        self.assertGreater(output.height(), 400)
        mime = rich_mime(TEXT, self.base, "h1 {color:#16695b;}")
        self.assertEqual(mime.text(), TEXT)
        self.assertIn("data:image/png;base64", mime.html())
        self.assertIn("h1 {color:#16695b;}", mime.html())

    def test_styles_dialog_and_output(self):
        from main import AppWindow
        w = AppWindow(self.base / "settings")
        self.addCleanup(w.deleteLater)
        self.addCleanup(w.close)
        ctl = getattr(w, "publishing", None) or install(w)
        ctl.numbers(True)
        self.assertTrue(w.reader.numbers)
        d = Styles(ctl)
        d.theme.setCurrentText("清墨")
        d.edit.setPlainText("p { line-height: 160%; }")
        d.accept()
        self.assertIn("160%", ctl.css)
        out = self.base / "test.epub"
        with patch("publish.QFileDialog.getSaveFileName", return_value=(str(out), "")), \
                patch("publish.QMessageBox.information"), \
                patch("publish.QMessageBox.warning") as warning:
            ctl.output("epub")
            warning.assert_not_called()
        self.assertTrue(out.is_file())

