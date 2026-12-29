"""Extra Markdown syntax. Diagrams and equations are local bitmaps in every output."""
from __future__ import annotations

from base64 import b64encode
from functools import lru_cache
from html import escape
import math
import re

from PySide6.QtCore import QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer


_ALERTS = {"NOTE": "说明", "TIP": "提示", "IMPORTANT": "重要", "WARNING": "警告", "CAUTION": "注意"}
MARK = re.compile(r"(?<!=)==(?P<marked>[^=\n](?:(?!==)[^\n])*)(?<![=\\])==(?!=)")
MARK_PAPER, MARK_INK = "#ffe793", "#463811"
TOC_LINE = re.compile(r" {0,3}(?:\[toc\]|\[\[toc\]\])[ \t]*", re.I)


def _toc_block(state, line, end, silent):
    # A marker on its own line can interrupt prose without requiring blank lines.
    start = state.bMarks[line] + state.tShift[line]
    if (state.is_code_block(line) or not state.src.startswith("[", start)
            or not TOC_LINE.fullmatch(state.src, start, state.eMarks[line])):
        return False
    if not silent:
        state.line = line + 1
        token = state.push("moye_toc", "", 0)
        token.map = [line, state.line]
    return True


def configure(md):
    from mdit_py_plugins.dollarmath import dollarmath_plugin
    from mdit_py_plugins.footnote import footnote_plugin
    from mdit_py_plugins.front_matter import front_matter_plugin
    from mdit_py_plugins.subscript import sub_plugin
    from mdit_py_plugins.superscript import superscript_plugin

    md.options["alerts"] = True
    md.use(footnote_plugin, inline=False).use(superscript_plugin).use(sub_plugin)
    md.use(dollarmath_plugin, allow_space=False, allow_labels=False, double_inline=True)
    md.use(front_matter_plugin)
    # A horizontal divider above an ordinary chapter must not hide the chapter.
    original = md.block.ruler.getRules("")[0]

    def metadata(state, line, end, silent):
        if line or not re.match(r"---[ \t]*\n(?:[ \t]*(?:#.*)?\n)*[^\s:#][^:\n]{0,100}:[ \t\n]", state.src):
            return False
        return original(state, line, end, silent)

    md.block.ruler.at("front_matter", metadata)
    md.block.ruler.before("paragraph", "moye_toc", _toc_block, {"alt": ["paragraph"]})
    md.core.ruler.before("text_join", "moye_inline", _enhance)
    md.renderer.rules.update(math_inline=_math, math_inline_double=_math, math_block=_math,
                             moye_toc=_toc)
    return md


def _enhance(state):
    from markdown_it.token import Token

    for i, token in enumerate(state.tokens):
        if token.type == "alert_open":
            title = state.tokens[i + 2]
            title.children[0].content = _ALERTS.get(token.meta["kind"], title.content)
        if token.type != "inline" or not token.children:
            continue
        if "==" not in token.content:
            continue
        children = []
        for child in token.children:
            if child.type != "text" or "==" not in child.content:
                children.append(child)
                continue
            last = 0
            for m in MARK.finditer(child.content):
                children.extend((Token("text", "", 0, content=child.content[last:m.start()]),
                                 Token("mark_open", "span", 1, attrs={"class": "highlight"}),
                                 Token("text", "", 0, content=m["marked"]),
                                 Token("mark_close", "span", -1)))
                last = m.end()
            children.append(Token("text", "", 0, content=child.content[last:]))
        token.children = children


def heading_title(tokens, i):
    """Share visible heading text between the sidebar, local index and the TOC."""
    from html_markup import label
    token = tokens[i]
    if token.type == "html_block":
        return token.meta.get("heading", "")
    inline = tokens[i + 1]
    parts = []
    for child in inline.children or ():
        if child.type == "html_inline":
            node = child.meta["element"]
            if node.tag != "comment":
                parts.append(node.attrs.get("alt", "") if node.tag == "img" else label(node.inner))
        elif child.nesting == 0:
            parts.append(child.content)
    return "".join(parts).strip()


def index_headings(tokens, env):
    anchors, headings = {}, []
    for i, token in enumerate(tokens):
        if token.type != "heading_open" and "heading" not in token.meta:
            continue
        title = heading_title(tokens, i)
        stem = re.sub(r"[^\w -]", "", title).lower().replace(" ", "-") or "section"
        if token.type == "html_block":
            requested = token.meta["element"].attrs.get("id", "")
            if re.fullmatch(r"[\w.:-]{1,128}", requested):
                stem = requested
        key = stem
        suffix = anchors.get(stem, 1)
        while key in anchors:
            key = f"{stem}-{suffix}"
            suffix += 1
        anchors[stem] = suffix
        anchors.setdefault(key, 1)
        token.attrSet("id", key)
        headings.append((int(token.tag[1]), key, title))
    env["anchors"], env["headings"] = anchors, headings


def _toc(tokens, idx, options, env):
    headings = env.get("headings", ())
    level = min((n for n, _, _ in headings), default=1)
    links = "<br />".join(
        "\u3000" * (n - level) + f'<a href="#{escape(anchor)}">{escape(title)}</a>'
        for n, anchor, title in headings)
    return f"<p><strong>目录</strong><br />{links}</p>\n"


def _math(tokens, idx, options, env):
    token = tokens[idx]
    block = token.type != "math_inline"
    text = token.content.strip()
    graphic = picture("math" if block else "inline", text, env)
    if graphic is None:
        graphic = f'<code>{escape(text)}</code>'
    if block:
        return f'<div class="math" align="center">{graphic}</div>\n'
    return f'<span class="math">{graphic}</span>'


def picture(kind, source, env):
    """No markup produced by third-party renderers is inserted directly into the page."""
    bitmap = render_png(kind, source, env.get("size", 17), env.get("dark", False))
    if bitmap is None:
        return None
    png, width, height = bitmap
    ratio = min(1, env.get("width", 820) / width, 1200 / height)
    alt = "Mermaid" if kind == "mermaid" else source
    return (f'<img class="{kind}" alt="{escape(alt)}" width="{max(1, round(width * ratio))}" '
            f'height="{max(1, round(height * ratio))}" src="data:image/png;base64,{b64encode(png).decode("ascii")}" />')


def render_png(kind, source, size, dark):
    """Share the same validation, high-resolution pixels and logical size across views."""
    if not source or len(source) > (12000 if kind == "mermaid" else 2000):
        return None
    try:
        return _bitmap(kind, source, size, dark)
    except BaseException as exc:
        # PyO3 reports malformed diagrams as PanicException (a BaseException).
        if not isinstance(exc, Exception) and type(exc).__name__ != "PanicException":
            raise
        return None


@lru_cache(maxsize=32)
def _bitmap(kind, source, size, dark):
    from xml.etree import ElementTree

    if kind == "mermaid":
        import mermaid_rs
        if len(source.splitlines()) > 250 or source.count("->") > 350:
            raise ValueError("图表过大")
        svg = mermaid_rs.render(source, rank_spacing=88.0, node_spacing=46.0)
        # The Windows font name in the upstream font list contains literal quotes.
        svg = svg.replace('"Segoe UI"', 'Segoe UI')
        svg = re.sub(r'font-family="[^"]*"', 'font-family="Microsoft YaHei UI"', svg)
    else:
        import ziamath
        # Qt's SVG Tiny renderer handles paths more reliably than SVG2 symbols.
        ziamath.config.svg2 = False
        if re.search(r"\\(?:def|newcommand|renewcommand|include|input|href|url)\b", source):
            raise ValueError("不支持外部资源或自定义宏")
        svg = ziamath.Latex(source, size=size + 2, inline=kind == "inline",
                            color="#e1eeee" if dark else "#263435").svg()
    if len(svg) > 5_000_000 or "<!" in svg.upper():
        raise ValueError("图表格式无效")
    root = ElementTree.fromstring(svg)
    for el in root.iter():
        if el.tag.split("}")[-1].lower() in {"image", "script", "foreignobject", "style", "use"}:
            raise ValueError("图表不能包含外部资源")
        for attr, value in el.attrib.items():
            if attr.lower().endswith("href") or re.search(r"url\(\s*[^#]", value, re.I):
                raise ValueError("图表不能包含外部链接")
    renderer = QSvgRenderer(svg.encode("utf-8"))
    rect = renderer.viewBoxF()
    w, h = rect.width(), rect.height()
    if not renderer.isValid() or not (0 < w < 50000 and 0 < h < 50000):
        raise ValueError("无法绘制")
    scale = min(2, 3072 / w, 4096 / h)
    image = QImage(math.ceil(w * scale), math.ceil(h * scale), QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        renderer.render(painter)
    png = QBuffer()
    png.open(QIODevice.WriteOnly)
    if not image.save(png, "PNG"):
        raise ValueError("图表生成失败")
    return bytes(png.data()), w, h
