import importlib.util
import os
from pathlib import Path
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from render import _page, Reader, parser, validate_css


class RichMarkdownTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def body(self, text):
        return _page(text, Path.cwd(), "")[0].split("<body>")[1]

    def test_inline_and_block_extensions_preserve_code(self):
        body = self.body("""---
title: hidden
tags: [x]
---

[TOC]

# 标题

## 标题

> [!WARNING]
> 注意

==高亮== H~2~O x^2^ ~~删除~~ 文字[^n]

~~~text
==escaped== $x$ [TOC]
~~~

[^n]: 来源
""")
        for expected in ('href="#标题"', 'href="#标题-1"', 'id="标题-1"',
                         '<sub>2</sub>', '<sup>2</sup>', '<s>删除</s>',
                         'class="highlight">高亮', "警告", 'href="#fn1"', "来源",
                         "==escaped== $x$ [TOC]"):
            self.assertIn(expected, body)
        self.assertNotIn("hidden", body)
        self.assertIn("正文", self.body("---\n正文\n---\n"))
        self.assertEqual(parser().parse("---\ntitle: Hi\n---\n# Hello")[1].map, [3, 4])

    def test_inline_and_block_math_without_html(self):
        body = self.body(r"这是 $x^2$" + "\n\n" + r"$$\sqrt{1+\frac{a}{b}}$$")
        self.assertEqual(body.count("data:image/png;base64,"), 2)
        self.assertNotIn("<svg", body)
        self.assertNotIn("<script", self.body(r'$\href{<script>}{x}$'))

    @unittest.skipUnless(importlib.util.find_spec("mermaid_rs"), "No native Mermaid wheel")
    def test_diagram_kinds(self):
        for diagram in ("flowchart LR\n A[申请] --> B{审核}\n B --> |通过| C[结束]",
                        "sequenceDiagram\n Alice->>Bob: 你好\n Bob-->>Alice: 收到"):
            body = self.body(f"~~~mermaid\n{diagram}\n~~~")
            self.assertIn('class="mermaid"', body)
            self.assertIn("data:image/png;base64,", body)
            self.assertNotIn("<svg", body)

    def test_css_rules(self):
        validate_css("h1 {color:#16695b}")
        for unsafe in ("@import 'a';", "x {background:url(https://example.org)}",
                       "</style><script>", "h2 {"):
            with self.assertRaises(ValueError):
                validate_css(unsafe)

    def test_malformed_display_math_and_untrusted_links(self):
        body = self.body(r"""$$\input{data.txt}$$

[bad](moye-copy:0) [bad](file:///C:/temp/unsafe)

~~~py
<a href="moye-copy:0">copy</a>
~~~
""")
        self.assertNotIn('href="moye-copy:', body)
        self.assertNotIn('href="file:', body)
        self.assertNotIn('data:image', body)
        self.assertIn('&lt;a href=', body)
        self.assertIn(r'\input{data.txt}', body)

    def test_reader_copy_uses_original_code(self):
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        reader.numbers = True
        code = "def hello():\n    return '中文'\n"
        reader.display("~~~py\n" + code + "~~~", Path.cwd(), False, 17)
        self.assertIn("复制代码", reader.toPlainText())
        self.assertRegex(reader.toPlainText(), r"2\s+return")
        with patch("render.QApplication.clipboard") as clipboard, patch("render.QToolTip.showText"):
            reader._open_link(QUrl("moye-copy:0"))
            clipboard.return_value.setText.assert_called_once_with(code)
        reader.display("下一页", Path.cwd(), False, 17)
        self.assertFalse(reader._snippets)

