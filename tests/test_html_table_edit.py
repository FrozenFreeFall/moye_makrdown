import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication

from html_table_edit import change_span
from render import parser


class HtmlTableEditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def check_grid(self, source, size, pos, span):
        doc = QTextDocument()
        doc.setHtml(parser().render(source))
        grid = doc.rootFrame().childFrames()[0]
        self.assertEqual((grid.rows(), grid.columns()), size)
        cell = grid.cellAt(*pos)
        self.assertEqual((cell.rowSpan(), cell.columnSpan()), span)

    def test_change_header_preserves_surrounding_source_and_formatting(self):
        original = """<table class="表">
  <caption>🌴 海南</caption>
  <thead><tr><th id='keep' style="color:red">项目</th> <!-- 保留 --><th style='font-size:20px'><b>乙</b></th><th>丙</th></tr></thead>
  <tbody><tr><td>甲</td><td>乙</td><td>丙</td></tr></tbody>
</table>"""
        start = original.index("<th ")
        result, offset = change_span(original, start, "colspan", 2)
        self.assertEqual(offset, start)
        self.assertEqual(result, original.replace(
            'style="color:red">项目</th> <!-- 保留 --><th style=\'font-size:20px\'><b>乙</b></th>',
            'style="color:red" colspan="2">项目<br /><span style=\'font-size:20px\'><b>乙</b></span></th> <!-- 保留 -->'))
        self.check_grid(result, (2, 3), (0, 0), (1, 2))
        split, _ = change_span(result, offset, "colspan", 1)
        self.assertIn("<!-- 保留 --><th></th><th>丙</th>", split)
        self.assertIn("<b>乙</b>", split)
        self.check_grid(split, (2, 3), (0, 0), (1, 1))

    def test_combined_merge_and_split_keep_the_grid_and_all_content(self):
        source = ("<table><tr><td rowspan='3'>左</td><td>甲</td><td>乙</td><td>右</td></tr>"
                  "<tr><td>丙</td><td>丁</td><td>右</td></tr>"
                  "<tr><td colspan='2'>戊</td><td>右</td></tr></table>")
        index = source.index("<td>甲")
        for key, n, span in (("colspan", 2, (1, 2)), ("rowspan", 3, (3, 2)),
                             ("colspan", 1, (3, 1)), ("rowspan", 1, (1, 1))):
            source, index = change_span(source, index, key, n)
            self.check_grid(source, (3, 4), (0, 1), span)
        self.assertIn("<td>甲<br />乙<br />丙<br />丁<br />戊</td><td></td><td>右</td>", source)
        self.assertEqual(source.count("<tr><td></td><td></td><td>右</td></tr>"), 2)
        self.assertIn("rowspan='3'", source)

    def test_split_full_width_rowspan_and_ignore_empty_neighbours(self):
        text = '<table><tr><td colspan="2" rowspan="2">甲</td></tr><tr></tr></table>'
        split, start = change_span(text, text.index("<td"), "rowspan", 1)
        self.assertIn("<tr><td></td><td></td></tr>", split)
        self.assertEqual(change_span(split, start, "rowspan", 2)[0], text)
        empty = "<table><tr><td></td><td>甲</td><td> </td></tr></table>"
        self.assertIn('<td colspan="3">甲</td>', change_span(empty, empty.index("<td"), "colspan", 3)[0])

    def test_invalid_edits_never_drop_or_overwrite_cells(self):
        cases = [
            ("<tr><td>甲</td></tr>", "colspan", 2),
            ("<tr><td>甲</td></tr>", "rowspan", 2),
            ("<tr><td>甲</td></tr><tr></tr>", "rowspan", 2),
            ("<tr><td>甲</td><td colspan='2'>乙</td></tr>", "colspan", 2),
            ("<tr><td>甲</td><td>乙</td></tr><tr><td colspan='2'>丙</td></tr>", "rowspan", 2),
            ("<thead><tr><td>甲</td></tr></thead><tbody><tr><td>乙</td></tr></tbody>", "rowspan", 2),
            ("<tr><td>甲</td><td><table><tr><td>乙</td></tr></table></td></tr>", "colspan", 2),
            ("<tr><td>甲</td><td rowspan='2'>乙</td></tr><tr><td colspan='2'>丙</td></tr>", "rowspan", 2),
            ("<tr><td>甲</td><td>乙</tr>", "colspan", 2),
            ("<tr><td>甲</td></tr>", "colspan", 0),
            ("<tr><td>甲</td></tr>", "onclick", 1),
        ]
        for rows, prop, count in cases:
            with self.subTest(rows=rows, prop=prop), self.assertRaises(ValueError):
                table = f"<table>{rows}</table>"
                change_span(table, table.index("<td"), prop, count)
