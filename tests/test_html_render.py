"""End-to-end safe HTML handling for Qt reading, mixed Markdown and export."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from zipfile import ZipFile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QImage, QTextCharFormat, QTextTable
from PySide6.QtWidgets import QApplication

from html_context import HtmlContext
from main import AppWindow
from publish_files import export_docx, export_epub
from render import Reader, _page, export_html, export_pdf


class HtmlRenderingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.ctx = HtmlContext()
        self.reader = Reader()
        self.addCleanup(self.reader.deleteLater)
        self.addCleanup(self.reader.close)
        self.reader.resize(800, 440)
        image = QImage(800, 400, QImage.Format_RGB32)
        image.fill(Qt.darkGreen)
        self.assertTrue(image.save(str(self.base / "LumaCut-Windows.png")))

    def body(self, text, **kwargs):
        page = _page(text, self.base, "", html_context=self.ctx, **kwargs)[0]
        return page.split("<body>", 1)[1].split("</body>", 1)[0]

    def display(self, text):
        self.reader.display(text, self.base, False, 17, html_context=self.ctx)
        return self.reader.document()

    def test_images_mixed_markup_and_layout(self):
        text = """上文 **重点**

<img src="LumaCut-Windows.png" width="650" alt="软件界面" title="标题" />

<p align="center">
    <img src="LumaCut-Windows.png" width="60%" />
</p>

<figure><picture><source srcset="LumaCut-Windows.png"><img src="none.png" /></picture>
<figcaption>**图一** 图注</figcaption></figure>

![原图](LumaCut-Windows.png)
"""
        qt = self.body(text, qt_width=750)
        self.assertEqual(qt.count('src="data:image/png;base64,'), 4)
        self.assertIn('width="650"', qt)
        self.assertIn('height="325"', qt)
        self.assertIn('width="450"', qt)
        self.assertIn('align="center"', qt)
        self.assertIn('<strong>图一</strong>', qt)
        self.assertIn('title="标题"', qt)
        self.assertIn('alt="软件界面"', qt)
        self.assertIn('width:60%', self.body(text))
        self.assertIn('替代文字', self.body('<img src="404.png" alt="替代文字" />'))

    def test_inline_css_entities_and_literal_code(self):
        text = """<div style="text-align:center"><span style="color:red;font-size:20px;">重要提示</span></div>

<b>粗</b> **混排** <i>斜</i> <u>下划</u> <del>删除</del> <mark>记号</mark> <sub>低</sub><sup>高</sup>
<font color="#ab2411">颜色</font> <q>引文</q><br/>
A&nbsp;&lt;&gt;&amp;<!-- 不显示 -->
<pre><code>&lt;b&gt;**示例**&lt;/b&gt;</code></pre>

`<u>源码</u>`

~~~html
<img src="example.png"/>
~~~"""
        doc = self.display(text)
        fmt = lambda word: doc.find(word).charFormat()
        self.assertEqual(fmt("重要提示").foreground().color().name(), "#ff0000")
        self.assertEqual(fmt("颜色").foreground().color().name(), "#ab2411")
        self.assertTrue(fmt("下划").fontUnderline())
        self.assertTrue(fmt("删除").fontStrikeOut())
        self.assertTrue(fmt("斜").fontItalic())
        self.assertEqual(fmt("低").verticalAlignment(), QTextCharFormat.AlignSubScript)
        self.assertEqual(fmt("高").verticalAlignment(), QTextCharFormat.AlignSuperScript)
        self.assertEqual(fmt("记号").background().color().name(), "#ffe793")
        self.assertIn("A\u00a0<>&", doc.toRawText())
        self.assertNotIn("不显示", doc.toPlainText())
        self.assertIn("<b>**示例**</b>", doc.toPlainText())
        self.assertIn("<u>源码</u>", doc.toPlainText())
        self.assertIn('<img src="example.png"/>', doc.toPlainText())
        self.assertEqual(self.body("甲<br>\n乙").count("<br />"), 1)

    def test_toc_lists_links_and_gfm_extensions(self):
        text = """[TOC]

<h1 id="start">首页</h1>
## 二级 <em>标题</em>
<h2>标题</h2>
<h2>标题</h2>

<ol><li>一</li><li><ul><li>二</li></ul></li></ol>
<blockquote>引用 <kbd>Ctrl</kbd></blockquote>

[a](https://example.com) <a href="https://example.org">https://example.org</a>
www.example.com test@example.com

术语
: 定义

~~删除线~~ H~2~O x^2^ ==标记=="""
        body = self.body(text)
        for value in ('href="#start"', 'href="#二级-标题"', 'href="#标题-1"', '<ol>', '<ul>', '<li>二</li>',
                      '<blockquote>', '<kbd>Ctrl</kbd>', 'href="mailto:test@example.com"',
                      'href="http://www.example.com"', '<dl>', '<s>删除线</s>', '<sub>2</sub>', '<sup>2</sup>'):
            self.assertIn(value, body)
        self.assertEqual(body.count('href="https://example.org"'), 1)
        self.display(text)
        self.assertEqual(self.reader._anchors, ["start", "二级-标题", "标题", "标题-1"])

    def test_nested_markdown_quotes_fences_and_titles(self):
        text = ("[TOC]\n\n<h2>**标题** 与 <i>说明</i></h2>\n"
                "> <div align='center'>\n> 正文\n> </div>\n\n"
                "<div>\n~~~\n</div>\n~~~\n</div>")
        body = self.body(text)
        self.assertIn('href="#标题-与-说明"', body)
        self.assertIn('<div align="center">正文</div>', body)
        self.assertIn('&lt;/div&gt;', body)

    def test_table_spans_and_markdown_cell_preview(self):
        text = """<table>
<thead><tr><th rowspan="2">项目</th><th colspan="2">比对</th></tr>
<tr><th>A</th><th>B</th></tr></thead>
<tbody><tr><td>海南</td><td>**甲**</td><td><u>乙</u></td></tr></tbody>
</table>"""
        doc = self.display(text)
        table = next(t for t in doc.rootFrame().childFrames() if isinstance(t, QTextTable))
        self.assertEqual((table.rows(), table.columns()), (3, 3))
        self.assertEqual(table.cellAt(0, 0).rowSpan(), 2)
        self.assertEqual(table.cellAt(0, 1).columnSpan(), 2)
        self.assertTrue(doc.find("乙").charFormat().fontUnderline())
        from docx import Document
        word = self.base / "表格.docx"
        export_docx(word, text, self.base, "合并单元格")
        first = Document(word).tables[0]
        self.assertEqual(first.cell(1, 0).text, "项目")
        self.assertEqual(first.cell(0, 2).text, "比对")
        self.assertEqual(first.cell(2, 2).text, "乙")
        file = self.base / "表格.md"
        source = "| 说明 |\n| --- |\n| <u>主文</u> &amp; <kbd>X</kbd> |"
        file.write_text(source, encoding="utf-8")
        win = AppWindow(self.base / "data", file)
        self.addCleanup(win.deleteLater)
        self.addCleanup(win.close)
        grid = win.editor.tables.views[0]
        cell = grid._document(*grid._cell_key(1, 0))
        self.assertEqual(cell.toPlainText(), "主文 & X")
        self.assertTrue(cell.find("主文").charFormat().fontUnderline())
        self.assertEqual(win.editor.markdown(), source)

    def test_disclosures_are_interactive_but_prints_expand(self):
        text = """<details>
<summary>点击这里</summary>

**隐藏内容**

</details>
<details open><summary>默认展开</summary>已经显示</details>"""
        doc = self.display(text)
        self.assertNotIn("隐藏内容", doc.toPlainText())
        self.assertIn("已经显示", doc.toPlainText())
        href = doc.find("点击这里").charFormat().anchorHref()
        self.assertTrue(href.startswith("markleaf-details:"))
        self.reader._open_link(QUrl(href))
        self.assertIn("隐藏内容", doc.toPlainText())
        self.reader._open_link(QUrl(href))
        self.assertNotIn("隐藏内容", doc.toPlainText())
        self.assertIn("隐藏内容", self.body(text, qt_width=700, interactive=False))
        self.assertIn("<details>", self.body(text))

    def test_media_only_plays_on_click_and_never_executes_file(self):
        (self.base / "demo.mp4").write_bytes(b"test")
        text = """<video autoplay><source src="demo.mp4" type="video/mp4"></video>
<audio src="https://example.org/song.mp3"></audio>
<video src="bad.exe"></video>"""
        with patch("html_context.QDesktopServices.openUrl", return_value=True) as launch:
            doc = self.display(text)
            launch.assert_not_called()
            for key in ("视频", "音频"):
                url = QUrl(doc.find("播放" + key).charFormat().anchorHref())
                self.reader._open_link(url)
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(launch.call_args_list[0].args[0].toLocalFile(), (self.base / "demo.mp4").resolve().as_posix())
            self.assertEqual(launch.call_args_list[1].args[0].host(), "example.org")
        html = self.body(text, standalone=True)
        self.assertNotIn("autoplay", html)
        self.assertNotIn("bad.exe", html)
        self.assertIn('<video controls="controls" preload="none"', html)
        self.assertIn('<source src="demo.mp4"', html)
        self.assertIn('<audio controls="controls"', html)

    def test_untrusted_content_never_becomes_active_markup(self):
        text = """<script>alert(1)</script>
<style>p {color:red}</style>
<iframe src="file:///c:/private"></iframe>
<a href="jav&#x61;script:alert(1)" onclick="evil()">点</a>
<img src="https://example.org/image.png" onerror="evil()" />
<span style="background-image:url(http://example.org);color:green;" onmouseover="x">样式</span>
<a href="markleaf-media:0">禁止伪造命令</a>
&lt;img src="evil"&gt;
"""
        for width in (0, 800):
            html = self.body(text, qt_width=width)
            for bad in ("<script", "<iframe", "<style", "javascript:", "onclick=", "onerror=",
                        "onmouseover=", "url(", 'href="markleaf-media:', '<img src="http'):
                self.assertNotIn(bad, html.lower())
            self.assertIn("color:green", html)
            self.assertIn("&lt;img src=", html)
        self.assertNotIn("<b>", self.body("<b>" * 2000))

    def test_all_file_outputs_use_only_processed_images(self):
        source = '<h2>标题</h2>\n<p><img src="LumaCut-Windows.png" width="650"></p>\n<details><summary>说明</summary>正文</details>'
        for suffix, export in (("html", export_html), ("pdf", export_pdf), ("epub", export_epub), ("docx", export_docx)):
            path = self.base / ("输出." + suffix)
            export(path, source, self.base, "", html_context=self.ctx)
            if suffix in ("docx", "epub"):
                with ZipFile(path) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertTrue(any(name.endswith(".png") for name in archive.namelist()))
            elif suffix == "html":
                html = path.read_text(encoding="utf-8")
                self.assertIn("data:image/png;base64,", html)
                self.assertNotIn("markleaf-details:", html)
            else:
                self.assertTrue(path.read_bytes().startswith(b"%PDF-"))
