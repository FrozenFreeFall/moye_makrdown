"""共用 Markdown 解析和排版，阅读、HTML 和 PDF 均可完全离线使用。"""

from __future__ import annotations

from base64 import b64encode
from functools import cache, lru_cache
from html import escape
from pathlib import Path
import re
from urllib.parse import unquote

from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QPoint, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QFontMetricsF, QImage, QImageIOHandler, QImageReader, QPageLayout, QPageSize, QPdfWriter,
    QTextBlockFormat, QTextCursor, QTextDocument, QTextFormat,
)
from PySide6.QtWidgets import QApplication, QFrame, QTextBrowser, QToolTip
from shiboken6 import isValid

from background import background
from code_syntax import CODE_FAMILIES, CODE_PADDING, code_font_size, code_tokens, language_label, number_prefix
from html_context import HtmlContext, mail_url, web_url
from code_themes import CodeTheme, resolve_theme
from rich_md import MARK_INK, MARK_PAPER, configure, index_headings, picture
from storage import atomic_write


_CELL_BREAK = re.compile(r"<br[ \t]*/?>", re.IGNORECASE)
IMAGE_WIDTH = re.compile(r"(?<!\S)width=([1-9][0-9]{0,3})(?:px)?(?=\s|$)", re.IGNORECASE)
MARKDOWN_IMAGE_LIMIT = QSize(2048, 3072)


def preview_width(view) -> int:
    """Reserve the scrollbar once, whether or not the document currently needs it."""
    # Using the live viewport can make a near-fitting image alternate between
    # two heights as the scrollbar appears and disappears.
    inset = max(20, view.verticalScrollBar().sizeHint().width())
    return max(1, view.maximumViewportSize().width() - inset)


def image_display_size(original, max_width: int, requested=None) -> QSize:
    """Fit a Markdown image to the column, allowing enlargement only by request."""
    ratio = original.width() / original.height()
    width = min(max_width, requested or original.width(), round(1.35 * max_width * ratio))
    width = max(1, int(width))
    return QSize(width, max(1, round(width / ratio)))


def image_width(title):
    """Read an optional width hint from the standard Markdown title string."""
    match = IMAGE_WIDTH.search(title or "")
    return min(4096, int(match[1])) if match else None


def _table_breaks(state):
    from markdown_it.token import Token

    # 在 text_join 合并反斜线转义和实体之前，只识别表格里的普通文本。
    for i, token in enumerate(state.tokens):
        if token.type not in ("th_open", "td_open"):
            continue
        cell = state.tokens[i + 1]
        if "<" not in cell.content and "&#32;" not in cell.content:
            continue
        children = []
        for part in cell.children:
            if part.type == "text_special" and part.markup == "&#32;":
                part.content = "\u00a0"  # 防止导出时单元格两端的空格被折叠。
            if part.type != "text" or "<" not in part.content:
                children.append(part)
                continue
            for n, text in enumerate(_CELL_BREAK.split(part.content)):
                if n:
                    children.append(Token("hardbreak", "br", 0, level=part.level))
                if text:
                    children.append(Token("text", "", 0, content=text, level=part.level))
        cell.children = children


@cache
def _page_renderer():
    from markdown_it.renderer import RendererHTML

    class PageRenderer(_PageRules, RendererHTML):
        pass

    return PageRenderer


def parser(*, page=False):
    from markdown_it import MarkdownIt
    from markdown_it.renderer import RendererHTML
    from mdit_py_plugins.deflist import deflist_plugin
    from mdit_py_plugins.gfm_autolink import gfm_autolink_plugin
    from html_markup import install as install_html

    options = {"html": True, "breaks": True, "tasklists": True}
    md = MarkdownIt("commonmark", options, renderer_cls=_page_renderer() if page else RendererHTML)
    md.enable(["table", "strikethrough"])
    md.core.ruler.before("text_join", "table_breaks", _table_breaks)
    md.use(gfm_autolink_plugin).use(deflist_plugin)
    install_html(md)
    return configure(md)


def _highlight(code: str, language: str, dark: bool, code_theme: CodeTheme | None = None) -> str:
    theme = code_theme or resolve_theme("default", dark)
    result = []
    last = 0
    for start, end, kind in code_tokens(code, language):
        color = theme.colors[kind]
        if color == theme.foreground:
            continue  # Plain identifiers and operators inherit the block colour.
        result.append(escape(code[last:start]))
        result.append(f'<span style="color:{color}">{escape(code[start:end])}</span>')
        last = end
    result.append(escape(code[last:]))
    return "".join(result)


def _local_reader(src: str, base: Path, limit: QSize) -> QImageReader | None:
    """仅读取文档目录内的位图，不向外部地址发请求。"""
    if base is None:
        return None
    name = unquote(src).replace("\\", "/")
    if not name or ":" in name or name.startswith("/") or ".." in name.split("/"):
        return None
    try:
        if str(base).startswith(("\\\\", "//")):
            return None
        file = (base / name).resolve()
        if not file.is_relative_to(base.resolve()) or file.suffix.lower() not in {
            ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".webp",
        }:
            return None
        if not file.is_file() or file.stat().st_size > 32 * 1024**2:
            return None
        fmt = file.suffix[1:].lower().replace("jpg", "jpeg")
        reader = QImageReader(str(file), fmt.encode("ascii"))
        reader.setAutoDetectImageFormat(False)
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isEmpty() or size.width() * size.height() > 40_000_000:
            return None
        reader.setScaledSize(size.boundedTo(size.scaled(
            limit, Qt.AspectRatioMode.KeepAspectRatio,
        )))
        return reader
    except (OSError, ValueError, RuntimeError):
        return None


def local_image_size(src: str, base: Path, limit: QSize) -> QSize | None:
    """Reserve the same space as read() without decoding the bitmap."""
    reader = _local_reader(src, base, limit)
    if reader is None:
        return None
    size = reader.scaledSize()
    if reader.transformation().value & QImageIOHandler.Transformation.TransformationRotate90.value:
        size.transpose()
    return None if size.isEmpty() else size


def local_image(src: str, base: Path, limit: QSize) -> QImage | None:
    reader = _local_reader(src, base, limit)
    if reader is None:
        return None
    try:
        image = reader.read()
    except (OSError, ValueError, RuntimeError):
        return None
    return None if image.isNull() else image


def _image(src: str, base: Path, max_width: int, requested=None) -> tuple[str, int] | None:
    image = local_image(src, base, MARKDOWN_IMAGE_LIMIT)
    if image is None:
        return None
    png = QBuffer()
    png.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(png, "PNG"):
        return None
    data = b64encode(png.data()).decode("ascii")
    size = image_display_size(image.size(), max_width, requested)
    return f"data:image/png;base64,{data}", size.width()


class _ReaderImages:
    """Give Qt fixed image boxes and decode their pixels only when painted."""
    def __init__(self, base):
        self.base = base
        self.sources = {}
        self.sizes = {}
        self.decode = lru_cache(maxsize=4)(lambda src: local_image(src, base, MARKDOWN_IMAGE_LIMIT))

    def register(self, src, width, requested):
        if src not in self.sizes:
            self.sizes[src] = local_image_size(src, self.base, MARKDOWN_IMAGE_LIMIT)
        size = self.sizes[src]
        if size is None:
            return None
        key = f"markleaf-picture:{len(self.sources)}"
        self.sources[key] = src
        return key, image_display_size(size, width, requested)

    def load(self, url):
        # Only entries issued by this page can request a local file. The
        # decoder rechecks the path and size even if the file has changed.
        if src := self.sources.get(url.toString()):
            return self.decode(src)
        return None

    def refresh(self):
        # Images may have been replaced without touching the Markdown. Reload
        # visible pixels and rebuild the layout only for changed dimensions.
        self.decode.cache_clear()
        return all(local_image_size(src, self.base, MARKDOWN_IMAGE_LIMIT) == size
                   for src, size in self.sizes.items())


class _PageRules:
    def table_open(self, tokens, idx, options, env):
        if env["qt"]:
            tokens[idx].attrSet("width", "100%")
        return self.renderToken(tokens, idx, options, env)

    def th_open(self, tokens, idx, options, env):
        if env["qt"]:
            # Qt 解析内联 text-align 时会清除样式表设置的单元格边框。
            cell = tokens[idx]
            align = cell.attrs.pop("style", "text-align:left").removeprefix("text-align:")
            cell.attrSet("align", align)
        return self.renderToken(tokens, idx, options, env)

    td_open = th_open

    def heading_open(self, tokens, idx, options, env):
        token = tokens[idx]
        if env["qt"]:
            # Qt 的 h1…h6 标签会覆盖自定义字号。
            token.attrSet("class", token.tag)
            token.tag = tokens[idx + 2].tag = "p"
        return self.renderToken(tokens, idx, options, env)

    def link_open(self, tokens, idx, options, env):
        token = tokens[idx]
        url = QUrl(token.attrGet("href") or "")
        if not (url.toString().startswith("#") or (env["qt"] and _page_link(url)) or
                web_url(token.attrGet("href") or "") or mail_url(token.attrGet("href") or "")):
            token.attrs.pop("href", None)
        return self.renderToken(tokens, idx, options, env)

    def image(self, tokens, idx, options, env):
        token = tokens[idx]
        src = token.attrGet("src") or ""
        requested = image_width(token.attrGet("title"))
        if (pictures := env.get("reader_images")) is not None:
            if item := pictures.register(src, env["width"], requested):
                key, size = item
                token.attrSet("src", key)
                token.attrSet("width", str(size.width()))
                token.attrSet("height", str(size.height()))
                return super().image(tokens, idx, options, env)
        elif image := _image(src, env["base"], env["width"], requested):
            data, width = image
            token.attrSet("src", data)
            token.attrSet("width", str(width))
            return super().image(tokens, idx, options, env)
        alt = self.renderInlineAsText(token.children, options, env)
        return f'<span class="missing">〔图片 · {escape(alt or "未加载")}〕</span>'

    def list_item_open(self, tokens, idx, options, env):
        item = tokens[idx]
        if env["qt"] and "checked" in item.meta:
            mark = "☑" if item.meta["checked"] else "☐"
            return self.renderToken(tokens, idx, options, env) + f'<span class="check">{mark}</span> '
        return super().list_item_open(tokens, idx, options, env)

    def blockquote_open(self, tokens, idx, options, env):
        # QTextDocument 仅支持表格单元格的单侧边框。
        if env["qt"]:
            return '<table width="100%" cellspacing="0" cellpadding="12"><tr><td class="quote">'
        return "<blockquote>"

    def blockquote_close(self, tokens, idx, options, env):
        return "</td></tr></table>\n" if env["qt"] else "</blockquote>\n"

    def alert_open(self, tokens, idx, options, env):
        if env["qt"]:
            classes = tokens[idx].attrGet("class")
            return f'<table width="100%" cellspacing="0" cellpadding="12"><tr><td class="{classes}">'
        return self.renderToken(tokens, idx, options, env)

    def alert_close(self, tokens, idx, options, env):
        return "</td></tr></table>\n" if env["qt"] else self.renderToken(tokens, idx, options, env)

    def _code_panel(self, html, env, token):
        if not env["qt"]:
            return html
        html = html.replace("\n</code>", "</code>")
        table = f'<table width="100%" cellspacing="0" cellpadding="{CODE_PADDING}">'
        if (snippets := env.get("snippets")) is not None:
            # Keep the reader controls out of exports and the clipboard.
            theme = env["code_theme"]
            code = token.content
            idx = len(snippets)
            snippets.append(code)
            label = language_label(token.info)
            if len(label) > 32:
                label = label[:31] + "…"
            table += (f'<tr><td class="code-head">{escape(label)}</td>'
                      f'<td class="code-head" align="right"><a href="moye-copy:{idx}">复制代码</a></td></tr>')
            if env["numbers"] and code:
                lines = code.count("\n") + int(not code.endswith("\n"))
                number = iter(range(1, lines + 1))
                html = re.sub(r'(<code(?: [^>]*)?>|\n)(?!</pre>|$)', lambda m:
                    m[0] + f'<span style="color:{theme.muted}">{number_prefix(next(number), lines)}</span>',
                    html, count=lines)
            table += '<tr><td class="code" colspan="2">'
        else:
            table += '<tr><td class="code">'
        return table + html + '</td></tr></table>\n'

    def fence(self, tokens, idx, options, env):
        token = tokens[idx]
        if token.info.strip().lower() == "mermaid":
            image = picture("mermaid", token.content, env)
            if image:
                return f'<p class="diagram" align="center">{image}</p>\n'
            return ('<p class="missing">Mermaid 图表未能绘制，已保留下方源码。</p>'
                    + self._code_panel(super().fence(tokens, idx, options, env), env, token))
        return self._code_panel(super().fence(tokens, idx, options, env), env, token)

    def code_block(self, tokens, idx, options, env):
        return self._code_panel(super().code_block(tokens, idx, options, env), env, tokens[idx])


def _parse_page(text):
    """Pure Markdown pass. The renderer mutates tokens, so consume each result once."""
    md = parser(page=True)
    env = {}
    tokens = md.parse(text, env)
    index_headings(tokens, env)
    return md, tokens, env


def _page(text: str, base: Path, title: str, *, dark=False, size=17, qt_width=0,
          numbers=False, snippets=None, css="", code_theme: CodeTheme | None = None,
          html_context=None, html_key="", interactive=None, standalone=False, reader_images=None,
          parsed=None):
    if css:
        validate_css(css)
    md, tokens, env = parsed or _parse_page(text)
    theme = code_theme or resolve_theme("default", dark)
    env.update(base=base, width=qt_width or 820, qt=bool(qt_width), size=size,
               dark=dark, snippets=snippets, numbers=numbers, code_theme=theme)
    env.update(html_context=html_context, html_key=html_key, html_counts=[0],
               interactive=bool(qt_width and html_context and interactive is not False),
               standalone=standalone, reader_images=reader_images)
    md.options["highlight"] = lambda code, lang, attrs: _highlight(code, lang, dark, theme)
    body = md.renderer.render(tokens, md.options, env)
    ink, paper, accent = (("#dce3e4", "#202426", "#75cfba") if dark else
                          ("#303a3c", "#ffffff", "#16786c"))
    line, panel, shade = (("#435052", "#2a3033", "#263c39") if dark else
                          ("#d9e1e2", "#f4f6f7", "#eff8f6"))
    headings = "".join(f"h{i},p.h{i} {{ font-size:{round(size * ratio)}px; }}"
                       for i, ratio in enumerate([2, 1.56, 1.28, 1.12, 1, .95], 1))
    page = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; media-src 'self' http: https:; style-src 'unsafe-inline'">
<title>{escape(title)}</title>
<style>
body {{ color:{ink}; background-color:{paper}; font-family:"Microsoft YaHei",sans-serif;
    font-size:{size}px; margin:0; line-height:1.8; overflow-wrap:anywhere; }}
{"body { margin:0 auto; max-width:820px; padding:36px 6vw 90px; }" if not qt_width else ""}
p {{ line-height:172%; margin:8px 0; }}
li {{ line-height:155%; margin:2px 0; }}
h1,h2,h3,h4,h5,h6,p.h1,p.h2,p.h3,p.h4,p.h5,p.h6 {{
    margin:24px 0 12px; font-weight:bold; line-height:138%; page-break-after:avoid; }}
{headings}
a,.check {{ color:{accent}; }}
.check {{ font-family:"Segoe UI Symbol"; }}
.task-list-item {{ list-style-type:none; }}
input {{ accent-color:{accent}; }}
.missing {{ color:{accent}; font-style:italic; }}
code,pre {{ font-family:{','.join(CODE_FAMILIES)}; font-size:{code_font_size(size)}px; }}
code {{ color:{accent}; background-color:{panel}; padding:2px 4px; border-radius:4px; }}
pre,pre code {{ color:{theme.foreground}; background-color:{theme.background}; }}
pre {{ padding:16px; margin:16px 0; line-height:150%; white-space:pre-wrap; border-radius:8px; }}
pre code {{ padding:0; }}
table {{ width:100%; border-collapse:collapse; margin:14px 0; }}
th,td {{ border:1px solid {line}; padding:7px 12px; line-height:140%; vertical-align:middle; }}
th {{ background-color:{panel}; font-weight:bold; text-align:left; }}
td.code,td.code-head {{ border:0; padding:{CODE_PADDING}px; background-color:{theme.background}; }}
td.code-head {{ border-bottom:1px solid {theme.border}; padding:7px 12px;
    color:{theme.muted}; font-size:{max(12,size-3)}px; }}
td.code-head a {{ color:{theme.accent}; text-decoration:none; }}
td.code pre {{ margin:0; padding:0; }}
td.quote p {{ margin:0; line-height:155%; }}
blockquote,td.quote {{ margin:16px 0; padding:10px 16px; border:0;
    border-left:4px solid {accent}; background-color:{shade}; }}
hr {{ color:{line}; border:0; border-top:1px solid {line}; }}
img,video,audio {{ max-width:100%; }}
figure {{ margin:12px 0; text-align:center; }}
figcaption,caption {{ font-size:95%; text-align:center; }}
details {{ margin:10px 0; padding:8px 12px; border:1px solid {line}; border-radius:6px; }}
summary {{ cursor:pointer; font-weight:bold; color:{accent}; }}
kbd {{ font-family:Consolas,monospace; border:1px solid {line}; padding:2px 5px; background-color:{panel}; border-radius:4px; }}
mark {{ background-color:{MARK_PAPER}; color:{MARK_INK}; }}
dt {{ font-weight:bold; }}
.math img {{ vertical-align:middle; }}
p.diagram {{ line-height:110%; margin:12px 0; }}
.highlight {{ background-color:{MARK_PAPER}; color:{MARK_INK}; }}
.markdown-alert {{ margin:16px 0; border:0; border-left:4px solid {accent}; padding:6px 18px; background:{shade}; }}
td.markdown-alert p {{ margin:2px 0; line-height:145%; }}
.markdown-alert-title {{ color:{accent}; font-weight:bold; }}
.markdown-alert-warning,.markdown-alert-caution {{ border-left-color:#cc771a; }}
.markdown-alert-warning .markdown-alert-title,.markdown-alert-caution .markdown-alert-title {{ color:#ce7519; }}
{css}
</style></head><body>{body}</body></html>"""
    return page, list(env["anchors"])


def set_qt_page(target: QTextBrowser | QTextDocument, page: str):
    """Apply the paragraph's leading to its text, never multiply the image height."""
    target.setHtml(page)
    if "<img " not in page:
        return
    doc = target if isinstance(target, QTextDocument) else target.document()
    # Each setBlockFormat would otherwise reflow the rest of a long page.
    cursor = QTextCursor(doc)
    cursor.beginEditBlock()
    try:
        _image_spacing(doc)
    finally:
        cursor.endEditBlock()


def _image_spacing(doc):
    device = doc.documentLayout().paintDevice()
    pos = 0
    while not (image := doc.find("\ufffc", pos)).isNull():
        block = image.block()
        pos = block.position() + block.length()
        fmt = block.blockFormat()
        if (fmt.lineHeightType() == QTextBlockFormat.ProportionalHeight.value
                and fmt.lineHeight() > 100 and image.charFormat().isImageFormat()):
            # Qt includes inline objects in the line box. A 172% paragraph
            # otherwise reserves 740 px for a 430 px bitmap. Use the same
            # minimum as a text line so wrapped captions keep their spacing.
            metrics = QFontMetricsF(image.charFormat().font(), device)
            minimum = metrics.lineSpacing() * fmt.lineHeight() / 100
            fmt.setLineHeight(minimum, QTextBlockFormat.MinimumHeight.value)
            image.setBlockFormat(fmt)


def validate_css(css: str):
    """User styles are local decorations only, never imports or resource URLs."""
    if len(css) > 30000 or re.search(r"[<>@\\]|/\*|\b(?:url|expression|image-set)\s*\(", css, re.I):
        raise ValueError("样式仅支持本地 CSS 排版规则，请移除链接、导入、注释和 HTML。")
    if css.count("{") != css.count("}"):
        raise ValueError("请检查 CSS 的大括号。")


def _page_link(url):
    return (url.isValid() and url.isRelative() and not url.authority()
            and not url.path().startswith(("/", "\\")) and ":" not in url.path()
            and "\\" not in url.path() and not url.hasQuery()
            and url.path().lower().endswith((".md", ".mdown", ".markdown")))


class Reader(QTextBrowser):
    pageRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._anchors = []
        self._context = None
        self._last_page = None
        self._preparing = self._parsed = None
        self._pictures = None
        self._page_numbers = False
        self._page_width = 0
        self._resize_anchor = None
        self._resize = QTimer(self, singleShot=True, interval=120)
        self._resize.timeout.connect(self._redisplay)
        self._snippets = []
        self.numbers = False
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(0)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open_link)

    def prepare(self, text):
        """Use idle time after a large document opens to prepare its first read."""
        self._preparing, self._parsed = text, None

        def ready(parsed):
            if self._preparing is text:
                self._parsed = parsed

        # A click before completion falls back to the regular synchronous pass.
        background(self, lambda: _parse_page(text), ready, lambda _: ready(None))

    def _open_link(self, url: QUrl):
        if url.scheme() == "moye-copy":
            idx = url.path()
            if re.fullmatch(r"[0-9]{1,8}", idx) and int(idx) < len(self._snippets):
                QApplication.clipboard().setText(self._snippets[int(idx)])
                QToolTip.showText(self.cursor().pos(), "代码已复制", self)
        elif _page_link(url):
            self.pageRequested.emit(url)
        elif url.isRelative() and url.hasFragment():
            self.scrollToAnchor(url.fragment())
        elif self._context is not None and isValid(self._context):
            self._context.activate(url, self)

    def display(self, text: str, base: Path, dark: bool, size: int, *,
                code_theme: CodeTheme | None = None, html_context=None, reuse=False):
        if html_context is None:
            html_context = HtmlContext()
        self._resize.stop()
        self._resize_anchor = None
        parsed = self._parsed if self._preparing == text else None
        self._preparing = self._parsed = None
        page_key = (text, base, dark, size, code_theme)
        width = preview_width(self)
        if (reuse and self._pictures and self._last_page == page_key
                and html_context is self._context and width == self._page_width
                and self.numbers == self._page_numbers
                and not re.search(r"<(?:details|img|picture|audio|video)\b", text, re.I)
                and self._pictures.refresh()):
            self.viewport().update()
            return
        if html_context is not self._context:
            if self._context is not None and isValid(self._context):
                self._context.changed.disconnect(self._redisplay)
            self._context = html_context
            html_context.changed.connect(self._redisplay)
        self._last_page = page_key
        self._page_numbers = self.numbers
        self._snippets.clear()
        self._page_width = width
        # Keep small documents self-contained. Large galleries otherwise pay
        # for PNG compression, base64 and decoding again before the first frame.
        self._pictures = pictures = _ReaderImages(base) if text.count("![") >= 4 else None
        self.document().setResourceProvider(pictures.load if pictures else None)
        page, self._anchors = _page(text, base, "", dark=dark, size=size,
                                    numbers=self.numbers, snippets=self._snippets, code_theme=code_theme,
                                    qt_width=self._page_width,
                                    html_context=html_context, reader_images=pictures, parsed=parsed)
        set_qt_page(self, page)
        self.verticalScrollBar().setValue(0)

    def resizeEvent(self, event):
        resized = event.oldSize().width() != event.size().width()
        if (resized and self._pictures and not self._resize.isActive()
                and self.verticalScrollBar().value() and preview_width(self) != self._page_width):
            # Remember text coordinates before Qt rewraps the paragraphs.
            cursor = self.cursorForPosition(QPoint(0, 0))
            self._resize_anchor = cursor.position(), self.cursorRect(cursor).top()
        super().resizeEvent(event)
        if self._last_page and resized:
            text = self._last_page[0]
            if preview_width(self) == self._page_width:
                self._resize_anchor = None
                self._resize.stop()
            elif "![" in text or re.search(r"<(?:img|picture|table)\b", text, re.I):
                self._resize.start()

    def _redisplay(self):
        if self._last_page and isValid(self._context):
            scroll = self.verticalScrollBar()
            position = scroll.value()
            anchor = self._resize_anchor
            text, base, dark, size, theme = self._last_page
            self.display(text, base, dark, size, code_theme=theme, html_context=self._context)
            if anchor:
                cursor = QTextCursor(self.document())
                cursor.setPosition(min(anchor[0], self.document().characterCount() - 1))
                position = self.cursorRect(cursor).top() - anchor[1]
            scroll.setValue(position)

    def restore_ratio(self, ratio):
        scroll = self.verticalScrollBar()
        extent = scroll.maximum()
        if ratio and self._pictures:
            # Qt initially estimates the height of a long document. Only finish
            # layout immediately if we need to jump into the middle of it.
            extent = max(0, self.document().size().height() - self.viewport().height())
        scroll.setValue(round(ratio * extent))

    def jump(self, index: int):
        if 0 <= index < len(self._anchors):
            self.scrollToAnchor(self._anchors[index])


def export_html(dest: Path, text: str, base: Path, title: str, *, css="",
                code_theme: CodeTheme | None = None, html_context=None):
    page, _ = _page(text, base, title, css=css, code_theme=code_theme, standalone=True,
                    html_context=html_context)
    atomic_write(dest, page.encode("utf-8"))


def _keep_headings(document: QTextDocument):
    """Qt 忽略 CSS 的 page-break-after: avoid，避免让小标题单独留在页末。"""
    rect = document.documentLayout().blockBoundingRect
    height = document.pageSize().height()
    block = document.firstBlock()
    while block.isValid() and block.next().isValid():
        cursor = QTextCursor(block)
        if cursor.charFormat().anchorNames() and rect(block).top() // height < rect(block.next()).top() // height:
            fmt = block.blockFormat()
            fmt.setPageBreakPolicy(QTextFormat.PageBreakFlag.PageBreak_AlwaysBefore)
            cursor.setBlockFormat(fmt)
        block = block.next()


def export_pdf(dest: Path, text: str, base: Path, title: str, *, css="",
               code_theme: CodeTheme | None = None, html_context=None):
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    writer = QPdfWriter(buffer)
    writer.setResolution(96)
    writer.setPageSize(QPageSize(QPageSize.PageSizeId.A4))
    writer.setPageMargins(QMarginsF(19, 18, 19, 18), QPageLayout.Unit.Millimeter)
    writer.setTitle(title)
    document = QTextDocument()
    document.setDocumentMargin(0)
    document.documentLayout().setPaintDevice(writer)
    page, _ = _page(text, base, title, size=15, qt_width=writer.width() - 10, css=css,
                    code_theme=code_theme, html_context=html_context, interactive=False)
    set_qt_page(document, page)
    document.setPageSize(writer.pageLayout().paintRectPixels(96).size())
    _keep_headings(document)
    document.print_(writer)
    del document, writer  # 在读取内存中的字节前完成 PDF 尾部写入。
    buffer.close()
    data = bytes(buffer.data())
    if not data.startswith(b"%PDF") or b"%%EOF" not in data[-1024:]:
        raise OSError("PDF 生成失败。")
    atomic_write(dest, data)
