"""Resize a merged HTML cell without rewriting unrelated markup."""
from dataclasses import dataclass
import re

from markdown_it.common.html_re import HTML_TAG_RE

from html_edit import _attribute
from html_markup import _NAME, _attrs, _pairs


_INVALID = "表格结构不完整或过于复杂，请检查行列数和单元格的合并范围。"


@dataclass(frozen=True)
class _Cell:
    row: int
    col: int
    height: int
    width: int
    start: int
    body: int
    close: int
    end: int


def _parts(source, pairs, start, end, allowed):
    """Yield only direct children, leaving whitespace and comments in place."""
    while token := HTML_TAG_RE.search(source, start, end):
        if source[start:token.start()].strip():
            raise ValueError(_INVALID)
        if token[0].startswith("<!--"):
            start = token.end()
            continue
        tag = _NAME.match(token[0])
        if not tag or tag[1] or tag[2].lower() not in allowed or token.start() not in pairs:
            raise ValueError(_INVALID)
        close, start = pairs[token.start()]
        if start > end:
            raise ValueError(_INVALID)
        yield tag[2].lower(), token.start(), token.end(), close, start
    if source[start:end].strip():
        raise ValueError(_INVALID)


def _rows(source, pairs):
    tables = list(_parts(source, pairs, 0, len(source), {"table"}))
    if len(tables) != 1:
        raise ValueError(_INVALID)
    _, _, start, end, _ = tables[0]
    allowed = {"tr", "thead", "tbody", "tfoot", "caption"}
    for tag, group, body, close, _ in _parts(source, pairs, start, end, allowed):
        if tag == "tr":
            yield 0, body, close
        elif tag != "caption":
            for _, _, first, last, _ in _parts(source, pairs, body, close, {"tr"}):
                yield group, first, last


def _span(attrs, name, limit):
    value = attrs.get(name, "1").strip()
    if not re.fullmatch("[0-9]{1,3}", value) or not 1 <= int(value) <= limit:
        raise ValueError(_INVALID)
    return int(value)


def _grid(source, cell_start):
    pairs = _pairs(source)
    rows = list(_rows(source, pairs))
    if not 1 <= len(rows) <= 5000:
        raise ValueError(_INVALID)
    grid = [{} for _ in rows]
    target = None
    for r, (section, start, end) in enumerate(rows):
        col = 0
        for _, left, body, close, right in _parts(source, pairs, start, end, {"td", "th"}):
            if re.search(r"</?(?:table|tr|td|th|thead|tbody|tfoot)\b", source[body:close], re.I):
                raise ValueError(_INVALID)
            attrs = _attrs(source[left:body])
            height, width = _span(attrs, "rowspan", 256), _span(attrs, "colspan", 128)
            while col in grid[r]:
                col += 1
            if r + height > len(rows) or col + width > 256 or len(rows) * (col + width) > 50000:
                raise ValueError(_INVALID)
            cell = _Cell(r, col, height, width, left, body, close, right)
            if left == cell_start:
                target = cell
            for y in range(r, r + height):
                for x in range(col, col + width):
                    if rows[y][0] != section or x in grid[y]:
                        raise ValueError(_INVALID)
                    grid[y][x] = cell
            col += width
    if not target or any(row.keys() != grid[0].keys() for row in grid):
        raise ValueError(_INVALID)
    return rows, grid, target


def _content(source, cell):
    text = source[cell.body:cell.close]
    if not text.strip():
        return ""
    # The td/th wrapper goes away. Retain its presentation around its content.
    opening = source[cell.start:cell.body]
    if _attrs(opening).keys() - {"rowspan", "colspan"}:
        opening = _attribute(_attribute(opening, "rowspan", ""), "colspan", "")
        return _NAME.sub("<span", opening, count=1) + text + "</span>"
    return text


def change_span(source: str, cell_start: int, prop: str, count: int) -> tuple[str, int]:
    """Grow right/down or restore vacant cells. All edits start at or after the target."""
    if (prop not in ("colspan", "rowspan") or not isinstance(count, int)
            or not 1 <= count <= (128 if prop == "colspan" else 256)):
        raise ValueError("请输入有效的跨行或跨列数量。")
    rows, grid, cell = _grid(source, cell_start)
    height = count if prop == "rowspan" else cell.height
    width = count if prop == "colspan" else cell.width
    if height == cell.height and width == cell.width:
        return source, cell_start
    bottom, right = cell.row + height, cell.col + width
    if bottom > len(rows) or right > len(grid[0]):
        raise ValueError("合并范围超出表格，请先增加行或列。")
    if any(rows[y][0] != rows[cell.row][0] for y in range(cell.row, bottom)):
        raise ValueError("合并范围不能跨越表头、表格主体或表尾。")
    opening = source[cell.start:cell.body]
    replacement = _attribute(opening, prop, str(count) if count > 1 else "")
    edits = [(cell.start, cell.body, replacement)]
    if height > cell.height or width > cell.width:
        covered = {grid[y][x] for y in range(cell.row, bottom) for x in range(cell.col, right)}
        covered.remove(cell)
        contents = []
        for other in sorted(covered, key=lambda c: c.start):
            if (other.row < cell.row or other.col < cell.col
                    or other.row + other.height > bottom or other.col + other.width > right):
                raise ValueError("合并范围只覆盖了另一单元格的一部分，请先拆分该单元格。")
            if text := _content(source, other):
                contents.append(text)
            edits.append((other.start, other.end, ""))
        if contents:
            prefix = "<br />" if source[cell.body:cell.close].strip() else ""
            edits.append((cell.close, cell.close, prefix + "<br />".join(contents)))
    else:
        tag = opening[1:3]
        for y in range(cell.row, cell.row + cell.height):
            vacant = cell.width - width if y < bottom else cell.width
            if vacant:
                pos = min((c.start for c in grid[y].values() if c.row == y and c.col > cell.col),
                          default=rows[y][2])
                edits.append((pos, pos, f"<{tag}></{tag}>" * vacant))
    parts, pos = [], 0
    for start, end, value in sorted(edits):
        parts.extend((source[pos:start], value))
        pos = end
    return "".join(parts) + source[pos:], cell_start
