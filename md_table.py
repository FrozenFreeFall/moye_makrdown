"""GFM tables with source offsets for editing individual cells in place."""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import cache
import re
from unicodedata import combining, east_asian_width

_PIPE = re.compile(r"(?<!\\)\|")
_DIVIDER = re.compile(r"^ {0,3}(?:\|[ \t]*)?:?-+:?[ \t]*(?:\||\r?$)", re.MULTILINE)
_CODE_OR_BREAK = re.compile(
    r"(?<![\\`])(?:\\\\)*(?P<ticks>`+)(?!`).*?(?<!`)(?P=ticks)(?!`)"
    r"|(?<!\\)(?P<slashes>\\*)<br[ \t]*/?>", re.IGNORECASE,
)
_EDGE_SPACE = re.compile(r"^[ \t]+|[ \t]+$")
_EDGE_ENTITY = re.compile(r"^(?:&#32;|&#9;)+|(?:&#32;|&#9;)+$")


def encode_cell(value: str) -> str:
    """Keep a cell on a single Markdown line, including typed edge spaces."""
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if value.startswith((" ", "\t")) or value.endswith((" ", "\t")):
        value = _EDGE_SPACE.sub(
            lambda m: m[0].replace(" ", "&#32;").replace("\t", "&#9;"), value)
    # Otherwise a backslash immediately before a break would escape the tag.
    value = re.sub(r"(?<!\\)(\\*)\n", lambda m: m[1] * 2 + "<br>", value)
    return value.replace("|", r"\|")


def decode_cell(raw: str) -> str:
    """Reverse table-specific escapes, leaving inline Markdown untouched."""
    if raw.startswith("&#") or raw.endswith(";"):
        raw = _EDGE_ENTITY.sub(
            lambda m: m[0].replace("&#32;", " ").replace("&#9;", "\t"), raw)
    raw = raw.replace(r"\|", "|")
    if "<br" not in raw.lower():
        return raw

    def decode_break(match):
        if match["ticks"] or len(match["slashes"]) % 2:
            return match[0]  # code span or escaped literal
        return "\\" * (len(match["slashes"]) // 2) + "\n"

    return _CODE_OR_BREAK.sub(decode_break, raw)


def _split(line: str, offset: int) -> list[tuple[str, int]]:
    # markdown-it's escapedSplit treats a pipe immediately preceded by a
    # backslash as data, even if more backslashes precede that one.
    pipes = [m.start() for m in _PIPE.finditer(line)]
    if not pipes:
        return []
    cells = []
    for a, b in zip([-1] + pipes, pipes + [len(line)]):
        segment = line[a + 1:b]
        raw = segment.strip(" \t\r")
        if not raw and (a == -1 or b == len(line)):
            continue  # optional outer pipe
        pad = len(segment) - len(segment.lstrip(" \t")) if raw else (len(segment) + 1) // 2
        cells.append((raw, offset + a + 1 + pad))
    return cells


def _width(text: str) -> int:
    return sum(2 if east_asian_width(c) in "WF" else 1
               for c in text if not combining(c) and c not in "\ufe0f\u200d")


def _alignment_marker(alignment: str, width: int) -> str:
    if alignment not in ("left", "center", "right"):
        raise ValueError(alignment)
    left = "" if alignment == "right" else ":"
    right = "" if alignment == "left" else ":"
    return left + "-" * max(3, width - len(left) - len(right)) + right


def alignment_edit(line: str, col: int, alignment: str) -> tuple[int, int, str]:
    """Return the half-open span and replacement for one divider marker."""
    for index, match in enumerate(re.finditer(r":?-+:?", line)):
        if index == col:
            return match.start(), match.end(), _alignment_marker(alignment, len(match[0]))
    raise IndexError(col)


@dataclass
class Table:
    cells: list[list[str]]
    alignments: list[str]
    start: int = 0
    end: int = 0
    # Each parsed cell retains its original spelling and relative source offset.
    _original: list[list[tuple[str, int] | None]] = field(default_factory=list, repr=False)
    _indent: str = field(default="", repr=False)

    @classmethod
    def empty(cls, rows: int, cols: int) -> Table:
        rows, cols = max(1, rows), max(1, cols)
        return cls([[""] * cols for _ in range(rows)], ["left"] * cols, end=rows + 1)

    @property
    def rows(self) -> int:
        return len(self.cells)

    @property
    def cols(self) -> int:
        return len(self.alignments)

    def source_span(self, row: int, col: int) -> tuple[int, int] | None:
        """Half-open Python offsets from the start of the original header line."""
        if not self._original or not (0 <= row < self.rows and 0 <= col < self.cols):
            return None
        original = self._original[row][col]
        if original is None:
            return None
        raw, start = original
        return start, start + len(raw)

    def would_lose_data(self, rows: int, cols: int) -> bool:
        return any(value for r, cells in enumerate(self.cells) for value in
                   (cells if r >= rows else cells[cols:]))

    def resize(self, rows: int, cols: int) -> None:
        if rows < 1 or cols < 1:
            return
        self.alignments[cols:] = ["left"] * max(0, cols - self.cols)
        for grid, fill in self._grids():
            del grid[rows:]
            for line in grid:
                line[cols:] = [fill] * max(0, cols - len(line))
            grid.extend([fill] * cols for _ in range(rows - len(grid)))

    def _grids(self):
        yield self.cells, ""
        if self._original:
            yield self._original, None

    def insert_row(self, index: int) -> None:
        if 0 <= index <= self.rows:
            for grid, fill in self._grids():
                grid.insert(index, [fill] * self.cols)

    def insert_col(self, index: int) -> None:
        if 0 <= index <= self.cols:
            self.alignments.insert(index, "left")
            for grid, fill in self._grids():
                for line in grid:
                    line.insert(index, fill)

    def delete_row(self, index: int) -> None:
        if self.rows > 1 and 0 <= index < self.rows:
            for grid, _ in self._grids():
                del grid[index]

    def delete_col(self, index: int) -> None:
        if self.cols > 1 and 0 <= index < self.cols:
            del self.alignments[index]
            for grid, _ in self._grids():
                for line in grid:
                    del line[index]

    def move_row(self, index: int, delta: int) -> None:
        dest = index + delta
        if 0 <= index < self.rows and 0 <= dest < self.rows:
            for grid, _ in self._grids():
                grid.insert(dest, grid.pop(index))

    def move_col(self, index: int, delta: int) -> None:
        dest = index + delta
        if 0 <= index < self.cols and 0 <= dest < self.cols:
            self.alignments.insert(dest, self.alignments.pop(index))
            for grid, _ in self._grids():
                for line in grid:
                    line.insert(dest, line.pop(index))

    def _raw_cell(self, row: int, col: int, value: str) -> str:
        original = self._original[row][col] if self._original else None
        if original and decode_cell(original[0]) == value:
            return original[0]
        return encode_cell(value)

    def markdown(self, pretty: bool = False) -> str:
        """Write a Markdown table, optionally lining up pipes in the source."""
        lines = [[self._raw_cell(r, c, v) for c, v in enumerate(line)]
                 for r, line in enumerate(self.cells)]
        divider = []
        for c, align in enumerate(self.alignments):
            if pretty:
                widths = [_width(line[c]) for line in lines]
                marker = _alignment_marker(align, max(widths))
                for line, used in zip(lines, widths):
                    line[c] += " " * (len(marker) - used)
            else:
                marker = _alignment_marker(align, 0)
            divider.append(marker)
        lines.insert(1, divider)
        return "\n".join(self._indent + "| " + " | ".join(line) + " |" for line in lines)


@cache
def _table_parser():
    from markdown_it import MarkdownIt
    from html_markup import install

    md = MarkdownIt("commonmark", {"html": True}).enable("table")
    install(md)
    return md


def find_tables(text: str) -> list[Table]:
    """Find standalone tables. Positions are zero-based, end is exclusive."""
    if "|" not in text or "-" not in text or not _DIVIDER.search(text):
        return []
    lines = text.split("\n")
    tokens = []
    # The block pass alone distinguishes prose, fenced code and nested lists;
    # running the inline parser here would discard source escapes and cost more.
    md = _table_parser()
    md.block.parse(text.replace("\r\n", "\n"), md, {}, tokens)
    tables = []
    for token in tokens:
        if token.type != "table_open" or token.level != 0:
            continue
        start, end = token.map
        header = _split(lines[start], 0)
        separators = lines[start + 1].strip().strip("|").split("|")
        if not header or len(header) != len(separators):
            continue
        alignments = []
        for sep in separators:
            sep = sep.strip()
            alignments.append("left" if not sep.endswith(":") else
                              "center" if sep.startswith(":") else "right")
        original = [header]
        offset = len(lines[start]) + len(lines[start + 1]) + 2
        for row in range(start + 2, end):
            parts = _split(lines[row], offset)
            if not parts or len(parts) > len(header):
                # Markdown-it also consumes ordinary prose without any pipes
                # and truncates surplus cells. Never rewrite such lines.
                break
            original.append(parts + [None] * (len(header) - len(parts)))
            offset += len(lines[row]) + 1
        cells = [[decode_cell(item[0]) if item else "" for item in row] for row in original]
        indent = lines[start][:len(lines[start]) - len(lines[start].lstrip(" "))]
        tables.append(Table(cells, alignments, start, start + len(cells) + 1, original, indent))
    return tables
