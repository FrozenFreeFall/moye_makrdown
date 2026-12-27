"""Rendering parity for the Markdown written by the table editor."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont, QTextTable
from PySide6.QtWidgets import QApplication

from render import Reader, export_html, export_pdf


TABLE = r"""| 名称 | 状态 | 编号 | 备注 |
| :--- | :---: | ---: | --- |
| **校对**<br>*修改* | 已<br/>完成 | 42 | a\|b |
| `x\|y` | 上<BR />下 | 7 | &#32;空格&#32; |
"""


class TableOutputTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def html(self, text):
        dest = self.folder / "表格.html"
        export_html(dest, text, self.folder, "表格")
        return dest.read_text(encoding="utf-8").split("<body>")[1]

    def test_html_alignment_and_markup(self):
        html = self.html(TABLE)
        for align in ("left", "center", "right"):
            self.assertIn(f'<th style="text-align:{align}">', html)
            self.assertIn(f'<td style="text-align:{align}">', html)
        self.assertEqual(html.count("<br />"), 3)
        self.assertIn("<strong>校对</strong><br />\n<em>修改</em>", html)
        self.assertIn("<code>x|y</code>", html)
        self.assertIn("a|b", html)

    def test_only_unescaped_breaks_are_active_and_handlers_are_stripped(self):
        html = self.html(r"""正文<br>保留

| 标题<br>换行 | 内容 |
| --- | --- |
| `<br />` | \<br> |
| &lt;br&gt; | <br onclick="x"> |
| <script>x</script> | 路径\\<br>下一行 |
""")
        self.assertEqual(html.count("<br />"), 4)
        self.assertIn("正文<br />\n保留", html)
        self.assertNotIn("onclick", html)
        self.assertIn("标题<br />\n换行", html)
        self.assertIn("<code>&lt;br /&gt;</code>", html)
        self.assertEqual(html.count("<td>&lt;br&gt;</td>"), 2)
        self.assertIn("路径\\<br />\n下一行", html)
        self.assertNotIn("<br onclick", html)
        self.assertNotIn("<script>", html)

    def test_qt_alignment_borders_and_cell_contents(self):
        reader = Reader()
        self.addCleanup(reader.close)
        for dark in (False, True):
            reader.display(TABLE, self.folder, dark, 17)
            doc = reader.document()
            table = next(f for f in doc.rootFrame().childFrames() if isinstance(f, QTextTable))
            self.assertEqual((table.rows(), table.columns()), (3, 4))
            for col, expected in enumerate((Qt.AlignLeft, Qt.AlignHCenter, Qt.AlignRight, Qt.AlignLeft)):
                for row in range(3):
                    cell = table.cellAt(row, col)
                    cursor = cell.firstCursorPosition()
                    self.assertTrue(cursor.blockFormat().alignment() & expected)
                    fmt = cell.format().toTableCellFormat()
                    self.assertGreater(fmt.topBorder(), 0)
                    self.assertGreater(fmt.leftBorder(), 0)
                    if row == 0:
                        self.assertEqual(cursor.charFormat().fontWeight(), QFont.Weight.Bold)
                        self.assertNotEqual(fmt.background().style(), Qt.NoBrush)
            self.assertIn("校对\u2028修改", doc.toRawText())
            self.assertIn("上\u2028下", doc.toRawText())
            self.assertIn("\u00a0空格\u00a0", doc.toRawText())
            self.assertTrue(doc.find("修改").charFormat().fontItalic())
            self.assertEqual(doc.find("校对").charFormat().fontWeight(), QFont.Weight.Bold)

    def test_pdf_export_of_table(self):
        dest = self.folder / "表格.pdf"
        export_pdf(dest, TABLE, self.folder, "表格")
        self.assertTrue(dest.read_bytes().startswith(b"%PDF-"))
