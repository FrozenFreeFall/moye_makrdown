import unittest
from unicodedata import east_asian_width

from md_table import Table, alignment_edit, decode_cell, encode_cell, find_tables


class MarkdownTableTests(unittest.TestCase):
    def test_alignment_edit_preserves_unrelated_text(self):
        cases = [
            ("  | ---\t|  :------\t| ---: |  ", 1, "center", "  | ---\t|  :-----:\t| ---: |  "),
            ("---|:---:|---", 0, "right", "---:|:---:|---"),
            ("|---:|:---:|-", 2, "left", "|---:|:---:|:---"),
            (" ---: | --- |-----:|", 2, "left", " ---: | --- |:-----|"),
            ("| - |", 0, "center", "| :---: |"),
            ("  --- ", 0, "right", "  ---: "),
        ]
        for line, col, align, expected in cases:
            with self.subTest(line=line, col=col, align=align):
                a, b, marker = alignment_edit(line, col, align)
                self.assertEqual(line[:a] + marker + line[b:], expected)
                self.assertRegex(line[a:b], r"^:?-+:?$")

    def test_alignment_edit_keeps_formatted_width_and_semantics(self):
        table, = find_tables("部件 | 详细说明\n---|---:\n标题 | 示例")
        header, divider, body = table.markdown(pretty=True).splitlines()
        for alignment in ("center", "left", "right"):
            a, b, marker = alignment_edit(divider, 1, alignment)
            self.assertEqual(len(marker), b - a)
            divider = divider[:a] + marker + divider[b:]
            parsed, = find_tables("\n".join((header, divider, body)))
            self.assertEqual(parsed.cells, table.cells)
            self.assertEqual(parsed.alignments, ["left", alignment])

    def test_only_standalone_tables(self):
        source = (
            "~~~md\n| A | B |\n| - | - |\n~~~\n\n"
            "    | A | B |\n    | - | - |\n\n"
            "> | A | B |\n> | - | - |\n\n"
            "不是表格 | 仍是正文\n\n"
            "甲 | 乙\n:---|---:\n1 | 2\n紧随的正文\n\n"
            "| 独列 |\n| :---: |\n| 行 |\n"
        )
        first, second = find_tables(source)
        self.assertEqual(first.cells, [["甲", "乙"], ["1", "2"]])
        self.assertEqual(first.alignments, ["left", "right"])
        self.assertEqual(second.alignments, ["center"])
        self.assertEqual(source.splitlines()[first.end], "紧随的正文")
        self.assertEqual(second.end - second.start, 3)
        self.assertFalse(find_tables("a | b\n--- | --- | ---"))
        self.assertFalse(find_tables("a | b\n--- | `---`"))

    def test_relative_offsets_preserve_source(self):
        body = "  | 名字 | 备注 |\r\n  | --- | :---: |\r\n  | 😀 | A\\|B<br />X |\r\n  |  |  |"
        table, = find_tables("前文\r\n\r\n" + body)
        self.assertEqual((table.start, table.end), (2, 6))
        self.assertEqual(table.cells[1][1], "A|B\nX")
        for row, col, expected in [(0, 1, "备注"), (1, 0, "😀"), (1, 1, r"A\|B<br />X"), (2, 1, "")]:
            a, b = table.source_span(row, col)
            self.assertEqual(body[a:b], expected)
        table.cells[1][0] = "张三"
        self.assertIn(r"  | 张三 | A\|B<br />X |", table.markdown())

    def test_edge_spaces_pipes_and_breaks(self):
        for value in ["a|b", r"\|", r"\\|", " 甲  ", "  ", "\t", "甲\n乙",
                      "甲\\\n乙", "甲\\\\\n乙", r"\<br>", "`<br>`", "``a`<br>``"]:
            with self.subTest(value=value):
                encoded = encode_cell(value)
                self.assertNotIn("\n", encoded)
                self.assertEqual(decode_cell(encoded), value)
                table = Table.empty(2, 2)
                table.cells[1][0] = value
                parsed, = find_tables(table.markdown())
                self.assertEqual(parsed.cells, table.cells)
        self.assertEqual(decode_cell("`a<br>b`<br/>c<BR />d"), "`a<br>b`\nc\nd")

    def test_short_rows_missing_offsets_and_overflow(self):
        table, = find_tables("a|b|c\n---|---|---\n1|2\n3|4|5|6")
        self.assertEqual(table.cells[1], ["1", "2", ""])
        self.assertIsNone(table.source_span(1, 2))
        self.assertEqual(table.end, 3)  # surplus input must not be silently truncated
        table.cells[1][2] = "补齐"
        self.assertEqual(find_tables(table.markdown())[0].cells[1][2], "补齐")

    def test_writeback_after_clearing_outer_cell_or_typing_backslash(self):
        table, = find_tables("A|B\n---|---\n左|右")
        for row, col, value in [(0, 0, ""), (1, 1, ""), (1, 0, "路径\\"), (0, 1, "|")]:
            table.cells[row][col] = value
            source = table.markdown()
            parsed, = find_tables(source)
            self.assertEqual(parsed.cells, table.cells)
            self.assertEqual((parsed.rows, parsed.cols), (2, 2))
            lo, hi = parsed.source_span(row, col)
            self.assertEqual(source[lo:hi], encode_cell(value))
            table = parsed

    def test_header_and_column_moves(self):
        table, = find_tables("| a | b |\n|:---:|---:|\n|c|x<br />y|")
        table.move_row(1, -1)
        table.move_col(0, 1)
        self.assertEqual(table.cells, [["x\ny", "c"], ["b", "a"]])
        self.assertEqual(table.alignments, ["right", "center"])
        table.insert_row(0)
        table.insert_col(1)
        self.assertEqual(table.alignments, ["right", "left", "center"])
        self.assertIn("| x<br />y |  | c |", table.markdown())
        table.delete_row(0)
        table.delete_col(1)
        self.assertEqual(table.markdown(), "| x<br />y | c |\n| ---: | :---: |\n| b | a |")

    def test_resize_guard_and_empty_tables(self):
        for rows, cols in [(1, 1), (2, 3), (4, 4)]:
            table, = find_tables(Table.empty(rows, cols).markdown())
            self.assertEqual((table.rows, table.cols), (rows, cols))
            self.assertFalse(table.would_lose_data(1, 1))
            table.resize(1, 1)
            table.delete_col(0)
            table.delete_row(0)
            table.insert_row(-1)
            table.insert_col(2)
            table.move_row(0, -1)
            table.move_col(0, 1)
            self.assertEqual(table.cells, [[""]])
            table.resize(3, 3)
            table.cells[2][1] = "保留"
            self.assertTrue(table.would_lose_data(2, 3))
            self.assertTrue(table.would_lose_data(3, 1))
            self.assertFalse(table.would_lose_data(3, 2))
            table.resize(3, 2)
            self.assertEqual(find_tables(table.markdown())[0].cells[2], ["", "保留"])

    def test_formatting_preserves_content_and_width(self):
        table, = find_tables("姓名 | 位置\n---|---:\n王 | West\nAlice | 海南省")
        output = table.markdown(pretty=True)
        widths = [tuple(sum(2 if east_asian_width(c) in "FW" else 1 for c in segment)
                        for segment in row.split("|")) for row in output.splitlines()]
        self.assertEqual(len(set(widths)), 1)
        parsed, = find_tables(output)
        self.assertEqual(parsed.cells, table.cells)
        self.assertEqual(parsed.alignments, table.alignments)
        self.assertEqual(parsed.markdown(pretty=True), output)
