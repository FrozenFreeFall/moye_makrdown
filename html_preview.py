"""Display HTML and block quote previews over the unchanged Markdown buffer."""
from dataclasses import dataclass
from functools import lru_cache
from math import ceil
import re
from weakref import proxy

from PySide6.QtCore import QRectF
from PySide6.QtGui import QFont, QFontMetricsF, QTextBlockFormat, QTextDocument

from code_themes import resolve_theme
from html_context import HtmlContext
from render import _page, parser, set_qt_page


@lru_cache(maxsize=1)
def _editor_parser():
    # Preserve original offsets before token normalization collapses
    # newlines in code spans and resolves entities into single characters.
    md = parser()
    ruler = md.inline.ruler
    for name in ("html_inline", "entity"):
        rule = ruler.getRules()[ruler.get_active_rules().index(name)]

        def positioned(state, silent, parse=rule):
            start = state.pos
            matched = parse(state, silent)
            if matched and not silent:
                state.tokens[-1].meta["source_span"] = start, state.pos
            return matched

        ruler.at(name, positioned)
    return md


_CANDIDATE = re.compile(r"<[a-zA-Z!/]|&(?:[a-zA-Z]\w*|#\d+|#[xX][0-9a-fA-F]+);")
_QUOTE = re.compile(r"^ {0,3}>", re.MULTILINE)
EMPTY_ANCHOR = re.compile(r""" {0,3}<a[ \t]+(?:id|name)=(["'])[\w.:-]+\1></a>[ \t]*""", re.I)


@dataclass(frozen=True)
class Fragment:
    first: int
    last: int
    source: str
    quote: bool = False


@lru_cache(maxsize=128)
def _inline_ranges(text):
    """Use the same tokenizer as reading mode, excluding code and escapes."""
    ranges = []
    offset = row = 0
    md = _editor_parser()
    for token in md.inline.parse(text, md, {}, []):
        if span := token.meta.get("source_span"):
            start, stop = span
            row += text.count("\n", offset, start)
            if ranges and ranges[-1][1] == row:
                first = ranges.pop()[0]
            else:
                first = row
            row += text.count("\n", start, stop)
            ranges.append((first, row))
            offset = stop
    return ranges


def find_html(text):
    rows = {}
    if not _CANDIDATE.search(text) and not _QUOTE.search(text):
        return rows
    lines = text.split("\n")
    tokens = []
    md = _editor_parser()
    md.block.parse(text, md, {}, tokens)
    for i, token in enumerate(tokens):
        if not token.map:
            continue
        first, stop = token.map
        if first in rows:
            continue
        quote = token.type == "blockquote_open" and token.level == 0
        if token.type == "html_block" or quote:
            # One preview for the entire quote, including wrapped text, nested
            # blocks and blank lines. The reader owns its padding and border.
            ranges = [(0, stop - first - 1)]
        elif (token.type == "inline" and tokens[i - 1].type not in ("th_open", "td_open")
              and _CANDIDATE.search(token.content)):
            # A paragraph can contain unrelated lines. Keep their live Markdown
            # editing, task checkboxes and inline formula hit targets intact.
            ranges = _inline_ranges(token.content)
        else:
            continue
        for a, b in ranges:
            start, last = first + a, first + b
            fragment = Fragment(start, last, "\n".join(lines[start:last + 1]), quote)
            for row in range(start, last + 1):
                rows[row] = fragment
    return rows


@lru_cache(maxsize=256)
def spacer_pixels(height):
    font = QFont("Microsoft YaHei")
    # QTextDocument includes positive font leading in the transparent spacer.
    font.setStretch(1)
    font.setPixelSize(1000)
    metrics = QFontMetricsF(font)
    spacing = max(1, metrics.height(), metrics.lineSpacing())
    return min(4096, max(1, ceil(height * 1000 / spacing)))


@lru_cache(maxsize=32)
def anchor_spacer(size):
    # Match an empty HTML paragraph without running the page renderer.
    font = QFont("Microsoft YaHei")
    font.setPixelSize(size)
    metrics = QFontMetricsF(font)
    return spacer_pixels(ceil(max(metrics.height(), metrics.lineSpacing())))


class HtmlLayout:
    """A separate QTextDocument keeps rich formatting out of undo and save."""

    def __init__(self, source, key, context, width, preview_width, base, dark, size, theme):
        page, _ = _page(source, base, "", qt_width=preview_width, dark=dark, size=size,
                        code_theme=resolve_theme(theme, dark), html_context=context,
                        html_key=key)
        self.document = doc = QTextDocument()
        doc.setDocumentMargin(0)
        set_qt_page(doc, page)
        doc.setTextWidth(width)
        self.scale = min(1., width / max(1., doc.size().width()))
        self.height = ceil(doc.size().height() * self.scale)

    def paint(self, painter, rect):
        # Constrain exceptionally wide tables and short transient layouts to
        # their own source area without painting over the next paragraph.
        scale = self.scale * min(1., rect.height() / max(1, self.height))
        if scale <= 0:
            return None
        origin = rect.topLeft()
        painter.save()
        painter.translate(origin)
        painter.scale(scale, scale)
        painter.setRenderHint(painter.RenderHint.SmoothPixmapTransform)
        self.document.drawContents(painter)
        painter.restore()
        return QRectF(origin, self.document.size() * scale), scale


class HtmlPreviews:
    def __init__(self, highlighter):
        self.width = 640
        self.rows = {}
        self.hl = proxy(highlighter)
        self.context = HtmlContext(highlighter.document())
        self.context.changed.connect(self.refresh)
        # Keep only a small number of rich documents (including decoded bitmaps).
        # Measurements stay around longer so repainting a long document doesn't
        # need to regenerate all its offscreen images and tables.
        layout = self._layout = lru_cache(maxsize=24)(HtmlLayout)
        self._height = lru_cache(maxsize=1024)(lambda *args: layout(*args).height)

    def reset(self):
        self.rows.clear()
        self.context.reset()
        self.refresh()

    def refresh(self):
        self._layout.cache_clear()
        self._height.cache_clear()
        if self.rows and not self.hl.source:
            self.hl.rehighlight()

    def visible(self, row):
        hl = self.hl
        block = self.rows.get(row)
        if (block and not hl.source and row not in hl.table_pixels
                and not block.first <= hl.active <= block.last):
            return block
        return None

    def _key(self, fragment):
        hl = self.hl
        # Only disclosures need distinct identities for identical fragments.
        key = str(fragment.first) if "<details" in fragment.source.lower() else ""
        return (fragment.source, key, self.context, self.width, hl.preview_width,
                hl.base, hl.dark, hl.size, hl.code_theme.key)

    def layout(self, fragment):
        return self._layout(*self._key(fragment))

    def spacer_pixels(self, fragment, block):
        height = self._height(*self._key(fragment))
        rows = fragment.last - fragment.first + 1
        fmt = block.blockFormat()
        gap = fmt.lineHeight() if fmt.lineHeightType() == QTextBlockFormat.LineDistanceHeight.value else 0
        return spacer_pixels(ceil((height - gap * (rows - 1)) / rows))
