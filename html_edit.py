"""Source-preserving HTML commands shared by the editor and Markdown table cells."""
from dataclasses import dataclass
from html import escape, unescape
import re

from markdown_it.common.html_re import HTML_TAG_RE, attr_name, attr_value
from PySide6.QtGui import QTextCursor

from highlight import units
from html_markup import BLOCK, INLINE, STRUCTURE, VOID, _NAME, _attrs, _pairs
from html_styles import parse_style, safe_style


_ATTRIBUTE = re.compile(rf"\s+({attr_name})(?:\s*=\s*{attr_value})?")
_CSS_BLOCK = {"text-align", "text-indent", "line-height", "width", "min-width",
              "max-width", "height", "min-height", "max-height", "display"}
_TAGS = INLINE | BLOCK | STRUCTURE
_CODE = {"pre", "code", "kbd", "samp"}
_HEADINGS = {f"h{i}" for i in range(1, 7)}


def _attribute(opening, key, value):
    """Change one attribute, retaining the other attributes and their quoting."""
    new = f' {key}="{escape(value, quote=True)}"' if value else ""

    def replace(match):
        nonlocal new
        if match[1].lower() != key:
            return match[0]
        result, new = new, ""
        return result

    opening = _ATTRIBUTE.sub(replace, opening)
    if new:
        pos = re.search(r"\s*/?>$", opening).start()
        opening = opening[:pos] + new + opening[pos:]
    return opening


@dataclass(frozen=True)
class Tag:
    name: str
    start: int
    end: int
    opening: str
    body: str
    closing: str

    @property
    def attrs(self):
        return _attrs(self.opening)

    @property
    def markup(self):
        return self.opening + self.body + self.closing

    @property
    def inner(self):
        return self.start + units(self.opening), self.end - units(self.closing)


def text_index(source, position):
    """Translate a QTextCursor UTF-16 position to a Python slice index."""
    raw = source.encode("utf-16-le", errors="surrogatepass")
    return len(raw[:position * 2].decode("utf-16-le", errors="surrogatepass"))


def _tags(source, offset, start, end):
    """Find the smallest complete element at the caret or around the selection.

    Only inspect the live preview's fragment. In particular a fenced example
    elsewhere in the document cannot be mistaken for an opening tag.
    """
    a = text_index(source, start - offset)
    b = a if start == end else text_index(source, end - offset)
    pairs = _pairs(source)
    for token in HTML_TAG_RE.finditer(source):
        i, j = token.span()
        if i > a:
            break
        if token[0].startswith("<!--") and token[0].endswith("-->"):
            name, j, k, last = "comment", i + 4, j - 3, j
        elif (match := _NAME.match(token[0])) and not match[1]:
            name = match[2].lower()
            if name in VOID:
                k = last = j
            elif name in _TAGS and i in pairs:
                k, last = pairs[i]
            else:
                continue
        else:
            continue
        if not (i <= a <= b <= last):
            continue
        if a == b == last and name not in VOID:
            continue
        yield Tag(name, offset + units(source[:i]), offset + units(source[:last]),
                  source[i:j], source[j:k], source[k:last])


class HtmlEdit:
    def __init__(self, editor):
        grid = editor.tables.current
        self.target = grid.cell if grid else editor
        cursor = self.target.textCursor()
        self.start, self.end = cursor.selectionStart(), cursor.selectionEnd()
        self.text = cursor.selectedText().replace("\u2029", "\n")
        doc = self.target.document()
        block = doc.findBlock(self.start)
        self.tags = []
        if grid:
            source, offset = doc.toRawText().replace("\u2029", "\n"), 0
        elif fragment := editor.highlighter.html.rows.get(block.blockNumber()):
            source = fragment.source
            offset = doc.findBlockByNumber(fragment.first).position()
        else:
            return
        if self.end <= offset + units(source):
            self.tags = list(_tags(source, offset, self.start, self.end))
            self.tags.reverse()
            if self.tags:
                tag = self.tags[0]
                left, right = tag.inner
                # A command invoked from inside an attribute must never insert
                # markup within the attribute's value or inside a closing tag.
                if (tag.start < self.start < left and self.end <= left
                        or right < self.start < tag.end):
                    self.start = self.end = left if self.start < left else right
                    self.text = ""

    def find(self, *names):
        return next((tag for tag in self.tags if tag.name in names), None)

    @property
    def element(self):
        if not self.tags or self.tags[0].name == "comment":
            return None
        tag = self.tags[0]
        # Partial selections inside a tag get their own wrapper. Other commands
        # (e.g. merge cells) still have access to the enclosing table via find().
        if not self.text or (self.start, self.end) in (
                tag.inner, (tag.start, tag.end), (tag.start, tag.inner[0])):
            return tag
        return None

    def insert(self, markup, *, tag=None, select=None, block=False):
        """Replace a selection or tag as one undo step. Select placeholders in UTF-16."""
        a, b = (tag.start, tag.end) if tag else (self.start, self.end)
        c = self.target.textCursor()
        c.setPosition(a)
        c.setPosition(b, QTextCursor.KeepAnchor)
        if block and not tag and not self.tags:
            if a > c.document().findBlock(a).position():
                markup = "\n" + markup
                if select:
                    select = (select[0] + 1, select[1])
            if c.positionInBlock() < c.block().length() - 1:
                markup += "\n"
        if c.selectedText().replace("\u2029", "\n") != markup:
            c.beginEditBlock()
            c.insertText(markup)
            c.endEditBlock()
        if select:
            index, value = select
            pos = a + units(markup[:index])
            c.setPosition(pos)
            c.setPosition(pos + units(value), QTextCursor.KeepAnchor)
        self.target.setTextCursor(c)
        self.target.setFocus()

    def wrap(self, left, right, placeholder, *, block=False, literal=False):
        body = self.text or placeholder
        if literal:
            body = escape(body, quote=False)
        self.insert(left + body + right, select=(len(left), body), block=block)

    def format(self, name, placeholder="文字"):
        tag = self.element
        if tag and tag.name == name:
            if tag.attrs and name not in {"span", "div"}:
                # Removing emphasis must not discard the element's color or id.
                self._retag(tag, "div" if name in BLOCK else "span")
            else:
                body = unescape(tag.body) if name in _CODE else tag.body
                self.insert(body, tag=tag, select=(0, body))
        elif tag and ((tag.name == "span" and name in INLINE - _CODE)
                      or (tag.name in _HEADINGS | {"p"} and name in _HEADINGS | {"p"})):
            self._retag(tag, name)
        else:
            self.wrap(f"<{name}>", f"</{name}>", placeholder,
                      block=name in BLOCK, literal=name in _CODE)

    def _retag(self, tag, name):
        left = _NAME.sub("<" + name, tag.opening, count=1)
        self.insert(f"{left}{tag.body}</{name}>", tag=tag, select=(len(left), tag.body))

    def attribute(self, tag, name, value):
        left = _attribute(tag.opening, name, value)
        if not value and tag.name == "span" and not _attrs(left):
            self.insert(tag.body, tag=tag, select=(0, tag.body))
            return
        # Change the opening only. In particular don't rewrite entire table
        # bodies or shift the caret to their end when editing a style.
        c = self.target.textCursor()
        c.setPosition(tag.start)
        c.setPosition(tag.start + units(tag.opening), QTextCursor.KeepAnchor)
        c.beginEditBlock()
        c.insertText(left)
        c.endEditBlock()
        delta = units(left) - units(tag.opening)

        def shifted(position):
            if position <= tag.start:
                return position
            return max(tag.start + units(left), position + delta)

        c.setPosition(shifted(self.start))
        c.setPosition(shifted(self.end), QTextCursor.KeepAnchor)
        self.target.setTextCursor(c)
        self.target.setFocus()

    def styles(self):
        tag = self.element
        return parse_style(tag.attrs.get("style", "")) if tag else {}

    def set_styles(self, styles):
        css = safe_style(";".join(f"{k}:{v}" for k, v in styles.items()))
        tag = self.element
        if tag:
            if css or "style" in tag.attrs:
                self.attribute(tag, "style", css + ";" if css else "")
        elif css:
            name = "p" if styles.keys() & _CSS_BLOCK else "span"
            self.wrap(_attribute(f"<{name}>", "style", css + ";"), f"</{name}>", "文字")

    def style(self, key, value):
        styles = self.styles()
        previous = styles.pop(key, None)
        if previous != parse_style(f"{key}:{value}").get(key):
            styles[key] = value
        self.set_styles(styles)

    def comment(self, remove=False):
        tag = self.find("comment")
        if tag:
            if remove:
                body = tag.body
                if body.startswith(" ") and body.endswith(" "):
                    body = body[1:-1]
                self.insert(body, tag=tag, select=(0, body))
        elif not remove and "-->" not in self.text:
            self.wrap("<!-- ", " -->", "注释")

    def listing(self, name):
        items = self.text.splitlines() or (["术语", "说明"] if name == "dl" else ["列表项"])
        if name == "dl" and len(items) % 2:
            items.append("说明")
        lines = [f"<{name}>"]
        for n, item in enumerate(items):
            kind = ("dt" if n % 2 == 0 else "dd") if name == "dl" else "li"
            lines.append(f"  <{kind}>{item}</{kind}>")
        lines.append(f"</{name}>")
        markup = "\n".join(lines)
        self.insert(markup, block=True, select=(markup.index(">", len(lines[0])) + 1, items[0]))
