import os
from html import unescape
from pathlib import Path
import re
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from code_syntax import COLORS, MAX_CODE_CHARS, code_spans, language_name
from editor import Editor
from highlight import units
from pygments.token import Comment, Keyword, Name, Number, String
from render import Reader, _highlight


class CodeSyntaxTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.ed = Editor()
        self.ed.apply_style(17, False, False)
        self.addCleanup(self.ed.deleteLater)

    def color(self, row, word):
        block = self.ed.document().findBlockByNumber(row)
        pos = units(block.text().split(word, 1)[0])
        self.assertIn(word, block.text())
        formats = block.layout().formats()
        for span in formats:
            if span.start <= pos < span.start + span.length:
                return span.format.foreground().color().name()
        self.fail(f"{word} has no text format")

    def test_java_kotlin_and_xml_across_modes(self):
        text = """```JaVa
public class Example {
  String title() { return "中文示例"; }
}
// 中文注释
```
~~~kt
fun greet(name: String) = "你好，$name"
val count = 42
~~~
```xml
<TextView android:text="中文示例" />
```"""
        self.ed.load(text)
        for source, dark in [(False, False), (True, True), (False, True)]:
            self.ed.apply_style(18, dark, source)
            for row, word, token in [
                (1, "public", Keyword), (1, "Example", Name.Class), (2, "title", Name.Function),
                (4, "//", Comment), (7, "fun", Keyword), (7, "greet", Name.Function),
                (7, "你好", String), (8, "42", Number), (11, "TextView", Name.Tag),
                (11, "android:text", Name.Attribute), (11, "中文示例", String),
            ]:
                self.assertEqual(self.color(row, word), COLORS[token][dark])
            self.assertEqual(self.ed.markdown(), text)
            self.assertFalse(self.ed.document().isUndoAvailable())

    def test_multiline_tokens_and_emoji(self):
        self.ed.load('~~~~kts\nval text = """行一\n\n😀行三"""; val id = 8\n~~~~\n'
                     '```java\n/* start\npublic class Commented {} */\nclass Active {}\n```')
        self.assertEqual(self.color(3, "行三"), COLORS[String][0])
        self.assertEqual(self.color(3, "val"), COLORS[Keyword][0])
        self.assertEqual(self.color(7, "public"), COLORS[Comment][0])
        self.assertEqual(self.color(8, "class"), COLORS[Keyword][0])
        self.ed.jump(6)
        self.ed.insertPlainText(" */")
        self.assertEqual(self.color(7, "public"), COLORS[Keyword][0])
        self.ed.undo()
        self.assertEqual(self.color(7, "public"), COLORS[Comment][0])

    def test_move_retag_and_undo(self):
        self.ed.load("正文\n\n```\npublic class Main {}\n```")
        ink = self.ed.highlighter.ink
        self.assertEqual(self.color(3, "public"), ink)
        self.ed.jump(3)
        self.ed.set_code_language("java")
        self.assertEqual(self.color(3, "public"), COLORS[Keyword][0])
        self.ed.moveCursor(QTextCursor.MoveOperation.Start)
        self.ed.insertPlainText("多一行\n")
        self.assertEqual(self.color(4, "public"), COLORS[Keyword][0])
        self.ed.jump(4)
        self.ed.set_code_language("xml")
        self.assertEqual(self.color(4, "public"), ink)
        self.ed.undo()
        self.assertEqual(self.color(4, "public"), COLORS[Keyword][0])
        self.ed.undo()
        self.assertEqual(self.color(3, "public"), COLORS[Keyword][0])
        self.ed.undo()
        self.assertEqual(self.color(3, "public"), ink)

    def test_aliases_and_verbatim_export(self):
        for alias in ("KOTLIN", "Kt", "kts", "gradle.kts", "language-kotlin"):
            self.assertEqual(language_name(alias + " title=示例"), "kotlin")
        code = '<View id="a &amp; b">😀</View>\n<!-- final -->'
        for alias in ("xml", "axml", "xaml", "android-xml"):
            html = _highlight(code, alias, False)
            self.assertIn(COLORS[Name.Tag][0], html)
            self.assertIn(COLORS[Name.Attribute][0], html)
            self.assertNotIn("<View", html)
            self.assertEqual(unescape(re.sub("<[^>]*>", "", html)), code)
        for alias in ("", "text", "not-a-language"):
            self.assertFalse(code_spans(code, alias))
            self.assertEqual(unescape(_highlight(code, alias, False)), code)
        self.assertFalse(code_spans("class X {}" * (MAX_CODE_CHARS // 10 + 1), "java"))

    def test_reader_colors_match_editor(self):
        reader = Reader()
        self.addCleanup(reader.deleteLater)
        for dark in (False, True):
            reader.display('```xml\n<App name="中文示例" />\n```\n\n```kt\nfun hello() = 42\n```',
                           Path.cwd(), dark, 17)
            for word, token in [("App", Name.Tag), ("name", Name.Attribute),
                                ("中文示例", String), ("hello", Name.Function), ("42", Number)]:
                cursor = reader.document().find(word)
                self.assertFalse(cursor.isNull())
                color = cursor.charFormat().foreground().color().name()
                self.assertEqual(color, COLORS[token][dark])
