"""Presentation-only Markdown formatting. The QTextDocument always contains source."""
import re
from bisect import bisect_right
from contextlib import contextmanager
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QTimer
from PySide6.QtGui import QColor, QFont, QSyntaxHighlighter, QTextBlockUserData, QTextCharFormat

from code_syntax import CODE_FAMILIES, MAX_CODE_CHARS, code_font_size, code_tokens, language_name
from code_themes import resolve_theme
from html_preview import EMPTY_ANCHOR, HtmlPreviews, anchor_spacer, find_html, spacer_pixels
from math_preview import find_formulas
from render import (IMAGE_WIDTH, MARKDOWN_IMAGE_LIMIT, image_display_size, image_width,
                    local_image, local_image_size)
from rich_md import MARK, MARK_INK, MARK_PAPER, TOC_LINE

HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
RULE = re.compile(r"^ {0,3}(?:-(?: *-){2,}|\*(?: *\*){2,}|_(?: *_){2,}) *$")
PREFIX = re.compile(
    r"^(?P<space>[ \t]*)(?:(?P<quote>>(?:[ \t]*>)*)|"
    r"(?P<num>\d{1,9})(?P<dot>[.)])|(?P<bullet>[-+*])(?:[ \t]+\[(?P<task>[ xX])\])?)[ \t]+"
)
_POSSIBLE_MARKUP = re.compile(r"^[ \t]*(?:[-+>#|]|\d{1,9}[.)])|[`*_~^=\[]")
INLINE = re.compile(
    r"(?<!\\)(?:"
    r"(?P<code>`+)(?P<literal>[^`\n]+?)(?P=code)|"
    r"(?P<link>!?\[)(?P<label>[^\]\n]*)\]\((?P<url>[^)\n]+)\)|"
    r"(?P<bold>\*\*|__)(?P<strong>\S(?:.*?\S)?)(?P=bold)|"
    r"(?P<del>~~)(?P<deleted>\S(?:.*?\S)?)(?P=del)|"
    r"(?P<em>\*|(?<!\w)_)(?P<italic>[^\s*_](?:[^*_]*?[^\s*_])?)(?P=em))"
)
# Work inside plain text runs so these markers cannot consume code or link targets.
# Escaped characters and footnote references are literal. As in the reader, a
# space inside a script needs a backslash.
_DECORATION = re.compile(
    r"\\.|\[\^[^\]\s]+\]|" + MARK.pattern + r"|"
    r"~{2,}|~(?P<sub>(?:\\.|[^~\\\s])+)~|"
    r"\^(?P<sup>(?:\\.|[^^\\\s])+)\^"
)
MONO = ["Cascadia Mono", "Consolas", "Microsoft YaHei UI"]
PICTURE = re.compile(
    r"""^ {0,3}!\[(?:\\.|[^\]\\])*\]\((?:<([^>]+)>|([^\s]+?))"""
    r"""(?P<attr>[ \t]+(?P<quote>["'])(?P<title>(?:\\.|(?!(?P=quote))[^\\])*)(?P=quote))?"""
    r"""(?P<end>[ \t]*\)[ \t]*)$""")


def with_image_width(line, width):
    """Only change the presentation hint, preserving the alt text, title and path."""
    match = PICTURE.fullmatch(line)
    if not match:
        return line
    title = match["title"] or ""
    value = f"width={width}" if width else ""
    if not match["attr"]:
        pos = match.start("end")
        return line[:pos] + f' "{value}"' + line[pos:] if value else line
    updated = (IMAGE_WIDTH.sub(value, title) if IMAGE_WIDTH.search(title)
               else (title + " " + value)).strip()
    if not updated:
        return line[:match.start("attr")] + line[match.end("attr"):]
    return line[:match.start("title")] + updated + line[match.end("title"):]


def units(text):
    """Qt indexes UTF-16 code units, Python indexes Unicode code points."""
    return len(text.encode("utf-16-le", errors="surrogatepass")) // 2


def in_fence(block):
    return block.previous().userState() > 0 or block.userState() > 0


def next_state(line, previous):
    # The sign bit is reserved by Qt. Encode marker length and kind instead.
    match = FENCE.match(line)
    if not match:
        return max(previous, 0)
    marker, tail = match.groups()
    style = int(marker[0] == "~")
    if previous > 0:
        if previous % 2 == style and len(marker) >= previous // 2 and not tail.strip():
            return 0
        return previous
    if not style and "`" in tail:
        return 0
    return len(marker) * 2 + style


class _CodeStyle(QTextBlockUserData):
    """Keep spans attached to the Qt block when prose above it moves."""

    def __init__(self, spans):
        super().__init__()
        self.spans = spans


def _code_rows(code, language):
    """Split whole-fence tokens into Python offsets local to each text block."""
    rows = {}
    spans = iter(code_tokens(code, language))
    span = next(spans, None)
    offset = 0
    for row, line in enumerate(code.split("\n")):
        limit = offset + len(line)
        while span and span[0] < limit:
            start, end, kind = span
            left, right = max(start, offset), min(end, limit)
            if left < right:
                rows.setdefault(row, []).append((left - offset, right - offset, kind))
            if end > limit:
                break
            span = next(spans, None)
        if not span:
            break
        offset = limit + 1
    return rows


def font_format(px, color, bold=False, mono=False):
    fmt = QTextCharFormat()
    fmt.setFontPointSize(px * 72 / 96)
    fmt.setForeground(QColor(color))
    if bold:
        fmt.setFontWeight(QFont.Weight.Bold)
    if mono:
        fmt.setFontFamilies(MONO)
    return fmt


def _decorated(line, start, end, plain):
    if start >= end:
        return
    if line is None:
        yield start, end, plain
        return
    for match in _DECORATION.finditer(line, start, end):
        if not match.lastgroup:
            continue
        left, right = match.span(match.lastgroup)
        fmt = QTextCharFormat(plain)
        if match.lastgroup == "marked":
            fmt.setBackground(QColor(MARK_PAPER))
            fmt.setForeground(QColor(MARK_INK))
        else:
            align = QTextCharFormat.VerticalAlignment
            fmt.setVerticalAlignment(align.AlignSubScript if match.lastgroup == "sub"
                                     else align.AlignSuperScript)
        if start < match.start():
            yield start, match.start(), plain
        yield match.start(), left, None
        yield left, right, fmt
        yield right, match.end(), None
        start = match.end()
    if start < end:
        yield start, end, plain


def inline_runs(line, hl, start=0, plain=None, size=None, equations=()):
    """Yield source ranges for prose and table cells. None denotes a delimiter."""
    if plain is None:
        plain = QTextCharFormat()
    # Prevent a caret in e.g. $x^2$ from pairing with a later superscript.
    # Keep offsets intact, including when the equation is inside bold text.
    # Source mode keeps literal characters on the normal baseline.
    text = None
    if not hl.source and ("==" in line or "~" in line or "^" in line):
        text = line
    if text and equations:
        chars = list(line)
        for eq in equations:
            if eq.end <= len(line):
                chars[eq.start:eq.end] = "\n" * (eq.end - eq.start)
        text = "".join(chars)
    for m in INLINE.finditer(line, start):
        yield from _decorated(text, start, m.start(), plain)
        start = m.end()
        fmt = QTextCharFormat(plain)
        if m["link"]:
            if not m["label"]:
                yield m.start(), m.end(), font_format(size or hl.size, hl.muted, mono=hl.source)
                continue
            content = "label"
            fmt.setForeground(QColor(hl.accent))
            fmt.setFontUnderline(True)
        elif m["code"]:
            content = "literal"
            if size:
                fmt = font_format(max(11, size - 1), hl.literal, mono=True)
            else:
                fmt.setFontFamilies(MONO)
                fmt.setForeground(QColor(hl.literal))
            fmt.setBackground(QColor(hl.paper))
        elif m["bold"]:
            content = "strong"
            fmt.setFontWeight(QFont.Weight.Bold)
        elif m["del"]:
            content = "deleted"
            fmt.setFontStrikeOut(True)
        else:
            content = "italic"
            fmt.setFontItalic(True)
        left, right = m.span(content)
        yield m.start(), left, None
        if m["code"]:
            yield left, right, fmt
        else:
            yield from _decorated(text, left, right, fmt)
        yield right, m.end(), None
    yield from _decorated(text, start, len(line), plain)


class MarkupIndex:
    """Parse a text snapshot without touching the live QTextDocument."""
    def __init__(self, text, previous=None):
        self.formulas = find_formulas(text)
        self.html = find_html(text)
        self.fences = {}
        self.blocks = []
        self.max_code_columns = 0
        if "```" not in text and "~~~" not in text:
            return
        lines = text.split("\n")
        state = 0
        for n, line in enumerate(lines):
            if n in self.html or not (match := FENCE.match(line)):
                continue
            old, state = state, next_state(line, state)
            if not old and state:
                start = n + 1
                language = language_name(match[2])
            elif old and not state:
                self._add(lines, start, n, language, previous)
        if state:
            # A final newline creates an extra Qt paragraph, not a line of code.
            self._add(lines, start, len(lines) - int(not lines[-1]), language, previous)

    def _add(self, lines, start, end, language, previous):
        # A cheap upper estimate for wrapping, without measuring every line
        # with Qt on the UI thread. Include the editable language marker.
        for line in lines[start - 1:end]:
            columns = len(line) + 4 * line.count("\t")
            if not line.isascii():
                columns += sum(not char.isascii() for char in line)
            self.max_code_columns = max(self.max_code_columns, columns)
        code = "\n".join(lines[start:end])
        rows = {}
        if language and len(code) <= MAX_CODE_CHARS:
            key = language, code
            rows = self.fences.get(key, previous.get(key) if previous else None)
            if rows is None:
                rows = _code_rows(code, language)
            self.fences[key] = rows
        self.blocks.append((start, end, rows))


class MarkdownHighlighter(QSyntaxHighlighter):
    def __init__(self, document):
        self.active = -1
        self.source = False
        self.base = None
        self.preview_width = 640
        # Cache only a few reader-resolution bitmaps per open document.
        self.thumbnail = lru_cache(maxsize=4)(
            lambda src: local_image(src, self.base, MARKDOWN_IMAGE_LIMIT))
        self._image_size = lru_cache(maxsize=1024)(
            lambda src: local_image_size(src, self.base, MARKDOWN_IMAGE_LIMIT))
        self._broken_images = set()
        self._fences = {}
        self._code_ranges = []
        self.max_code_lines = 0
        self.max_code_columns = 0
        self._opening_rows = 0
        self.formulas = {}
        self.tocs = {}
        self.table_pixels = {}
        self.configure(17, False)
        super().__init__(document)
        self.image_reflow = QTimer(self, singleShot=True)
        self.image_reflow.timeout.connect(self.rehighlight)
        self.html = HtmlPreviews(self)
        document.contentsChange.connect(self._refresh_markup)

    @contextmanager
    def batch_layout(self):
        """Reflow the document once after a bulk style update, not once per row."""
        doc = self.document()
        enabled = doc.isLayoutEnabled()
        if enabled:
            doc.setLayoutEnabled(False)
        try:
            yield
        finally:
            if enabled:
                doc.setLayoutEnabled(True)

    def rehighlight(self):
        with self.batch_layout():
            super().rehighlight()

    def highlight_start(self, rows):
        """Style the first screen while the rest of the buffer is plain text."""
        self.index_markup("", initial=True)  # Drop ranges from the previous document.
        self._opening_rows = rows
        try:
            self.rehighlight()
        finally:
            self._opening_rows = 0

    def _refresh_markup(self, _position, removed, added):
        if not (removed or added):
            return
        self.index_markup(self.document().toRawText().replace("\u2029", "\n"))

    def index_markup(self, text, *, initial=False):
        self.apply_markup(MarkupIndex(text, self._fences), initial=initial)

    def apply_markup(self, index, *, initial):
        old, self.formulas = self.formulas, index.formulas
        old_html, self.html.rows = self.html.rows, index.html
        if not initial and (not self.source or old_html or self.html.rows):
            # Editing either delimiter can change the presentation of untouched rows.
            for row in old.keys() | self.formulas.keys() | old_html.keys() | self.html.rows.keys():
                if old.get(row) != self.formulas.get(row) or old_html.get(row) != self.html.rows.get(row):
                    block = self.document().findBlockByNumber(row)
                    if block.isValid():
                        self.rehighlightBlock(block)
        self._fences = index.fences
        self._code_ranges = []
        self.max_code_lines = 0
        self.max_code_columns = index.max_code_columns
        for start, end, rows in index.blocks:
            self._format_fence(start, end, rows, initial)

    def code_position(self, row):
        """Return the local line number and block length, including width on delimiters."""
        i = bisect_right(self._code_ranges, row, key=lambda span: span[0])
        if not i:
            return 0, 0
        opening, count = self._code_ranges[i - 1]
        number = row - opening
        return (number if number <= count else 0), count

    def code_number(self, row):
        return self.code_position(row)[0]

    def _format_fence(self, start, end, rows, initial):
        self._code_ranges.append((start - 1, end - start))
        self.max_code_lines = max(self.max_code_lines, end - start)
        # A change to the language or a multiline comment can alter lines
        # beyond the edited one. Repaint only those with different tokens.
        block = self.document().findBlockByNumber(start)
        for i in range(end - start):
            spans = rows.get(i)
            data = block.userData()
            if spans != (data.spans if data else None):
                block.setUserData(_CodeStyle(spans) if spans else None)
                if not initial:
                    self.rehighlightBlock(block)
            block = block.next()

    def clear_images(self):
        self.image_reflow.stop()
        self.thumbnail.cache_clear()
        self._image_size.cache_clear()
        self._broken_images.clear()

    def picture(self, line, *, measure=False):
        match = PICTURE.fullmatch(line) if self.base else None
        if not match:
            return None
        src = match[1] or match[2]
        if src in self._broken_images or (size := self._image_size(src)) is None:
            return None
        image = None if measure else self.thumbnail(src)
        if not measure and image is None:
            # A valid header can mask a truncated bitmap. Restore the Markdown
            # after paint returns, when changing the document layout is safe.
            self._broken_images.add(src)
            self.image_reflow.start()
            return None
        size = image_display_size(size, self.preview_width, image_width(match["title"]))
        return image, size

    def toc(self, row, line):
        if (not self.source and row != self.active and row in self.tocs
                and row not in self.table_pixels and TOC_LINE.fullmatch(line)):
            return self.tocs[row]
        return None

    def configure(self, size, dark, code_theme=None):
        self.size = size
        self.dark = dark
        theme = self.code_theme = code_theme or resolve_theme("default", dark)
        # The document stores token kinds. A palette change only replaces formats.
        font = QFont()
        font.setFamilies(CODE_FAMILIES)
        font.setPixelSize(code_font_size(size))
        self.code_text = QTextCharFormat()
        self.code_text.setFont(font)
        self.code_text.setForeground(QColor(theme.foreground))
        self.code_label = font_format(size - 2, theme.accent, True, True)
        self.code_marker = font_format(size, theme.muted, mono=True)
        self.code_formats = {}
        for kind, color in theme.colors.items():
            fmt = QTextCharFormat(self.code_text)
            fmt.setForeground(QColor(color))
            self.code_formats[kind] = fmt
        self.ink = "#dce3e4" if dark else "#303a3c"
        self.heading = "#eff6f4" if dark else "#1a292b"
        self.accent = "#75cfba" if dark else "#16786c"
        self.muted = "#93a9a6" if dark else "#859492"
        self.quote = "#bbd4cd" if dark else "#496461"
        self.paper = "#30373b" if dark else "#f4f6f7"
        self.tint = "#263c39" if dark else "#edf7f4"
        self.literal = "#ffbc9f" if dark else "#aa4d33"
        self.body_formats = [font_format(size, self.ink, mono=mono) for mono in (False, True)]
        self.marker_formats = [font_format(size, self.muted, mono=mono) for mono in (False, True)]
        self.hidden = font_format(1, "transparent")
        self.hidden.setFontStretch(1)

    def set_active(self, number):
        """Return whether revealing or restoring a preview can move later blocks."""
        if self.active == number:
            return False
        old, self.active = self.active, number
        layout_changed = False
        if not self.source:
            rows = {old, number}
            for n in (old, number):
                for formula in self.formulas.get(n, ()):
                    rows.update(range(formula.first, formula.last + 1))
                if fragment := self.html.rows.get(n):
                    rows.update(range(fragment.first, fragment.last + 1))
            for n in rows:
                if n >= 0:
                    block = self.document().findBlockByNumber(n)
                    if block.isValid():
                        if n in self.tocs or n in self.html.rows or PICTURE.fullmatch(block.text()):
                            layout_changed = True
                        self.rehighlightBlock(block)
        return layout_changed

    def _spacer(self, height, width=0):
        font = QFont("Microsoft YaHei")
        font.setPixelSize(ceil(height))
        font.setStretch(1)
        if width:
            font.setLetterSpacing(QFont.AbsoluteSpacing, width)
        else:
            # A tall transparent glyph must not wrap the rest of the source line.
            font.setLetterSpacing(QFont.PercentageSpacing, 1)
        fmt = QTextCharFormat(self.hidden)
        fmt.setFont(font)
        return fmt

    def highlightBlock(self, line):
        row = self.currentBlock().blockNumber()
        if self._opening_rows and row >= self._opening_rows:
            return
        previous = self.previousBlockState()
        state = 0 if row in self.html.rows else next_state(line, previous)
        self.setCurrentBlockState(state)
        if not line:
            return
        # The grid paints the cells. The underlying text still participates
        # in native undo, save, search, and source-mode editing.
        if not self.source and (px := self.table_pixels.get(row)):
            self.setFormat(0, units(line[0]), self._spacer(px))
            self.setFormat(units(line[0]), units(line[1:]), self.hidden)
            return
        fragment = self.html.visible(row)
        # A standalone target has no visible content. Keep its editable line
        # without constructing a separate HTML document for each unique id.
        if fragment:
            anchor = EMPTY_ANCHOR.fullmatch(fragment.source)
        else:
            anchor = (self._opening_rows and previous <= 0 and row != self.active
                      and EMPTY_ANCHOR.fullmatch(line))
        if fragment or anchor:
            pixels = anchor_spacer(self.size) if anchor else self.html.spacer_pixels(fragment, self.currentBlock())
            self.setFormat(0, units(line), self.hidden)
            self.setFormat(0, units(line[0]), self._spacer(pixels))
            return
        size = self.size
        active = self.source or row == self.active
        plain = self.body_formats[self.source]
        if (previous <= 0 and not state and row not in self.formulas
                and not _POSSIBLE_MARKUP.search(line)):
            self.setFormat(0, units(line), plain)
            return
        delimiter = self.marker_formats[self.source] if active else self.hidden
        # Most lines contain only BMP characters and need no conversion.
        offsets = None
        if len(line) != units(line):
            offsets = [0]
            for char in line:
                offsets.append(offsets[-1] + 1 + (ord(char) > 0xFFFF))

        def paint(start, end, fmt):
            if offsets:
                start, end = offsets[start], offsets[end]
            if end > start:
                self.setFormat(start, end - start, fmt)

        if row in self.html.rows:
            # Editing must expose the entire tag, including Markdown-like
            # punctuation in attributes, paths and literal code.
            paint(0, len(line), plain)
            return

        if previous > 0 or state > 0:
            if (state > 0) != (previous > 0):
                paint(0, len(line), self.code_label)
                paint(0, FENCE.match(line).end(1), self.code_marker if active else self.hidden)
            else:
                paint(0, len(line), self.code_text)
                data = self.currentBlockUserData()
                for left, right, kind in data.spans if data else ():
                    if right <= len(line):
                        paint(left, right, self.code_formats[kind])
            return
        if toc := self.toc(row, line):
            paint(0, len(line), self.hidden)
            paint(0, 1, self._spacer(toc.spacer_pixels(size)))
            return
        equations = self.formulas.get(row, ())
        if equations and equations[0].start is None:
            formula = equations[0]
            if (self.source or formula.first <= self.active <= formula.last
                    or not (preview := formula.preview(size, self.dark))):
                paint(0, len(line), plain)
            else:
                paint(0, len(line), self.hidden)
                if row == formula.first:
                    paint(0, 1, self._spacer(max(size, preview[2])))
            return
        if RULE.fullmatch(line):
            paint(0, len(line), delimiter)
            return
        if not active and (picture := self.picture(line, measure=True)) is not None:
            # A transparent leading glyph reserves height without adding objects
            # or recording a document mutation in the undo stack.
            height = picture[1].height()
            paint(0, 1, self._spacer(max(size, spacer_pixels(height))))
            paint(1, len(line), self.hidden)
            return

        start = 0
        heading = HEADING.match(line)
        prefix = PREFIX.match(line)
        if heading:
            level = len(heading[1])
            if not self.source:
                size = round(size * (2.04, 1.48, 1.26, 1.12, 1.03, 1)[level - 1])
            plain = font_format(size, self.accent if self.source else self.heading, True, self.source)
            start = heading.end()
            paint(0, start, delimiter)
        elif prefix:
            start = prefix.end()
            indent = len(prefix["space"])
            # Quotes and tasks modify their base format, never the shared body style.
            plain = QTextCharFormat(plain)
            if prefix["quote"]:
                plain.setForeground(QColor(self.quote))
            if prefix["task"] in ("x", "X"):
                plain.setFontStrikeOut(True)
                plain.setForeground(QColor(self.muted))
            if active or prefix["num"]:
                paint(indent, start, font_format(size, self.accent, mono=self.source))
            else:
                # Leave room for drawn checkboxes, bullets and quote gutters.
                paint(indent, start, font_format(12 if prefix["task"] else size, "transparent"))
        elif line.startswith("|") and "|" in line[1:]:
            plain = font_format(size - 1, self.ink, mono=True)

        if len(line) > 12000:
            paint(start, len(line), plain)
            return
        for left, right, fmt in inline_runs(line, self, start, plain, size, equations):
            paint(left, right, delimiter if fmt is None else fmt)

        for formula in equations:
            a, b = formula.start, formula.end
            if b > len(line):
                continue  # Qt may highlight the edited line before contentsChange fires.
            preview = None if active else formula.preview(self.size, self.dark)
            if preview:
                _, width, height = preview
                paint(a, a + 1, self._spacer(max(size, height), width + 4))
                paint(a + 1, b, self.hidden)
            else:
                paint(a, b, plain)
