"""Source ranges and offline equation previews for the plain-text editor."""
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage

from render import parser
from rich_md import render_png


@dataclass(frozen=True)
class Formula:
    first: int
    last: int
    source: str
    # Python offsets including the delimiters. Standalone equations occupy whole rows.
    start: int | None = None
    end: int | None = None

    def preview(self, size, dark):
        return _preview(self.source, self.start is None, size, dark)


@lru_cache(maxsize=48)
def _preview(source, display, size, dark):
    bitmap = render_png("math" if display else "inline", source, size, dark)
    if bitmap is None:
        return None
    png, width, height = bitmap
    image = QImage.fromData(png, "PNG")
    if image.isNull():
        return None
    max_w, max_h = (960, 360) if display else (420, 100)
    scale = min(1, max_w / width, max_h / height)
    if scale < 1:
        image = image.scaled(max_w * 2, max_h * 2, Qt.KeepAspectRatio, Qt.SmoothTransformation)
    return image, width * scale, height * scale


@lru_cache(maxsize=1)
def _editor_parser():
    md = parser()
    # Inline tokens normally have no source coordinates. Record them while the
    # existing dollar rule consumes the input, before escapes and markup disappear.
    ruler = md.inline.ruler
    dollar = ruler.getRules()[ruler.get_active_rules().index("math_inline")]

    def positioned(state, silent):
        start = state.pos
        matched = dollar(state, silent)
        if matched and not silent:
            state.tokens[-1].meta["span"] = start, state.pos
        return matched

    ruler.at("math_inline", positioned)
    return md


@lru_cache(maxsize=128)
def _inline_spans(text):
    md = _editor_parser()
    tokens = md.inline.parse(text, md, {}, [])
    return tuple((*t.meta["span"], t.content.strip(), t.markup)
                 for t in tokens if "span" in t.meta)


def find_formulas(text):
    """Index whole display spans and inline runs, excluding code and metadata."""
    rows = {}
    if text.count("$") < 2:
        return rows
    lines = text.split("\n")
    tokens = []
    md = _editor_parser()
    md.block.parse(text, md, {}, tokens)
    for i, token in enumerate(tokens):
        if not token.map:
            continue
        first, stop = token.map
        if token.type == "math_block" and token.level == 0 and "$$" not in token.content:
            formula = Formula(first, stop - 1, token.content.strip())
            for row in range(first, stop):
                rows[row] = [formula]
        elif (token.type == "inline" and "$" in token.content
              and tokens[i - 1].type not in ("th_open", "td_open")):
            # Use the actual buffer lines to retain indentation, list and heading prefixes.
            raw = "\n".join(lines[first:stop])
            if len(raw) > 12000:
                continue
            offset, row = 0, first
            for a, b, source, marker in _inline_spans(raw):
                row += raw.count("\n", offset, a)
                offset = a
                last = row + raw.count("\n", a, b)
                left = a - raw.rfind("\n", 0, a) - 1
                right = b - raw.rfind("\n", 0, b) - 1
                # A display block immediately after prose is parsed as double inline.
                if marker == "$$" and not lines[row][:left].strip() and not lines[last][right:].strip():
                    formula = Formula(row, last, source)
                    for n in range(row, last + 1):
                        rows[n] = [formula]
                elif row == last:
                    rows.setdefault(row, []).append(Formula(row, row, source, left, right))
    return rows
