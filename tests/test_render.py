from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication

from render import Reader, export_html, export_pdf


class RenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name) / "中文路径"
        self.base.mkdir()

    def html(self, text):
        dest = self.base / "导出.html"
        export_html(dest, text, self.base, "<测试>")
        return dest.read_text(encoding="utf-8")

    def test_typography(self):
        content = """# 文档

> **引用**

| 甲 | 乙 |
| --- | --- |
| 示例 | ~~删除~~ |

- [x] 完成

```python
print(1)
```

```nolang
<保留>
```
"""
        page = self.html(content)
        for markup in ('<strong>引用</strong>', '<s>删除</s>', '<table>', 'checked=""',
                       '<span style="color:', '&lt;保留&gt;', '&lt;测试&gt;'):
            self.assertIn(markup, page)

    def test_no_external_content(self):
        source = """<script>bad()</script>

![远程](https://example.org/pixel.png)
[本地](file:///c:/untrusted)
[按钮](custom:launch)
[链接](https://example.org/)
"""
        page = self.html(source)
        self.assertIn("&lt;script&gt;bad()", page)
        self.assertNotIn("<script>", page)
        self.assertNotIn("<img", page)
        self.assertNotIn('href="file:', page)
        self.assertNotIn('href="custom:', page)
        self.assertIn('href="https://example.org/"', page)

    def test_relative_image(self):
        pic = QImage(20, 20, QImage.Format.Format_RGB32)
        pic.fill(0)
        self.assertTrue(pic.save(str(self.base / "取景 图.png")))
        self.assertTrue(pic.save(str(self.base.parent / "上层.png")))
        page = self.html("![](<取景 图.png>) ![](../上层.png)")
        self.assertEqual(page.count('src="data:image/png;base64,'), 1)
        self.assertNotIn("上层.png", page)

    def test_prepared_reader_tokens_are_consumed_once_and_never_apply_to_an_edit(self):
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        text = "# 导读\n\n[说明][ref]\n\n[ref]: https://example.com/\n\n~~~py\nprint(1)\n~~~"
        with patch("render.background") as submit:
            reader.prepare(text)
            _, parse, ready, _ = submit.call_args.args
            ready(parse())
            with patch("render._parse_page", side_effect=AssertionError("Repeated parse")):
                reader.display(text, self.base, False, 17)
            self.assertEqual(reader._anchors, ["导读"])
            self.assertEqual(reader._snippets, ["print(1)\n"])
            self.assertEqual(reader.document().find("说明").charFormat().anchorHref(), "https://example.com/")
            reader.prepare(text)
            _, parse, ready, _ = submit.call_args.args
            reader.display("# 更新", self.base, False, 17)
            ready(parse())
            self.assertEqual(reader._anchors, ["更新"])
            self.assertFalse(reader._snippets)
            self.assertNotIn("导读", reader.toPlainText())

    def test_reader_private_images_stay_out_of_export_and_reject_nonlocal_paths(self):
        image = QImage(24, 12, QImage.Format_RGB32)
        image.fill(0)
        self.assertTrue(image.save(str(self.base / "ok.png")))
        self.assertTrue(image.save(str(self.base.parent / "outside.png")))
        text = ("![图](ok.png)\n\n" * 4 + "![外部](../outside.png) ![远程](https://example.org/p.png)")
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.display(text, self.base, False, 17)
        self.assertEqual(reader.toPlainText().count("\ufffc"), 4)
        self.assertIn("图片 · 外部", reader.toPlainText())
        self.assertIn("图片 · 远程", reader.toPlainText())
        html = self.html(text)
        self.assertNotIn("markleaf-picture:", html)
        self.assertEqual(html.count('src="data:image/png;base64,'), 4)

    def test_outline_and_task_list(self):
        reader = Reader()
        self.addCleanup(reader.close)
        reader.resize(420, 170)
        reader.show()
        reader.display(("# 标题\n\n- [x] 一\n- [ ] 二\n\n" + "正文\n" * 20) * 3,
                       self.base, True, 17)
        self.app.processEvents()
        self.assertIn("☑", reader.toPlainText())
        self.assertIn("☐", reader.toPlainText())
        reader.jump(1)
        first = reader.verticalScrollBar().value()
        self.assertGreater(first, 0)
        reader.jump(2)
        self.assertGreater(reader.verticalScrollBar().value(), first)

    def test_multipage_pdf(self):
        dest = self.base / "输出.pdf"
        export_pdf(dest, "## 章节\n\n一段中文。\n\n" * 48, self.base, "测试")
        data = dest.read_bytes()
        self.assertTrue(data.startswith(b"%PDF-"))
        self.assertTrue(data.rstrip().endswith(b"%%EOF"))
        self.assertGreater(data.count(b"/Type /Page\n"), 1)
