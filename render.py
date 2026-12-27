"""共用 Markdown 解析和排版，阅读、HTML 和 PDF 均可完全离线使用。"""

from __future__ import annotations

from base64 import b64encode
from html import escape
from pathlib import Path
import re
from urllib.parse import unquote

from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from PySide6.QtCore import QBuffer, QIODevice, QMarginsF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices, QImage, QImageReader, QPageLayout, QPageSize, QPdfWriter,
    QTextCursor, QTextDocument, QTextFormat,
)
from PySide6.QtWidgets import QApplication, QFrame, QTextBrowser, QToolTip

from code_syntax import code_spans
from rich_md import configure, index_headings, picture
from storage import atomic_write


_CELL_BREAK = re.compile(r"<br[ \t]*/?>", re.IGNORECASE)
IMAGE_WIDTH = re.compile(r"(?<!\S)width=([1-9][0-9]{0,3})(?:px)?(?=\s|$)", re.IGNORECASE)


def image_width(title):
    """Read an optional width hint from the standard Markdown title string."""
    match = IMAGE_WIDTH.search(title or "")
    return min(4096, int(match[1])) if match else None


def _table_breaks(state):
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


def parser(*, page=False) -> MarkdownIt:
    options = {"html": False, "breaks": True, "tasklists": True}
    md = MarkdownIt("commonmark", options, renderer_cls=_Renderer if page else RendererHTML)
    md.enable(["table", "strikethrough"])
    md.core.ruler.before("text_join", "table_breaks", _table_breaks)
    return configure(md)


def _highlight(code: str, language: str, dark: bool) -> str:
    result = []
    last = 0
    for start, end, colors in code_spans(code, language):
        result.append(escape(code[last:start]))
        result.append(f'<span style="color:{colors[dark]}">{escape(code[start:end])}</span>')
        last = end
    result.append(escape(code[last:]))
    return "".join(result)


def local_image(src: str, base: Path, limit: QSize) -> QImage | None:
    """仅读取文档目录内的位图，不向外部地址发请求。"""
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
        if not size.isValid() or size.width() * size.height() > 40_000_000:
            return None
        reader.setScaledSize(size.boundedTo(size.scaled(
            limit, Qt.AspectRatioMode.KeepAspectRatio,
        )))
        image = reader.read()
    except (OSError, ValueError, RuntimeError):
        return None
    return None if image.isNull() else image


def _image(src: str, base: Path, max_width: int, requested=None) -> tuple[str, int] | None:
    image = local_image(src, base, QSize(2048, 3072))
    if image is None:
        return None
    png = QBuffer()
    png.open(QIODevice.OpenModeFlag.WriteOnly)
    if image.isNull() or not image.save(png, "PNG"):
        return None
    data = b64encode(png.data()).decode("ascii")
    display_width = min(max_width, requested or image.width(),
                        round(1.35 * max_width * image.width() / image.height()))
    return f"data:image/png;base64,{data}", max(1, display_width)


class _Renderer(RendererHTML):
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
                (url.isValid() and url.scheme() in ("https", "http") and url.host())):
            token.attrs.pop("href", None)
        return self.renderToken(tokens, idx, options, env)

    def image(self, tokens, idx, options, env):
        token = tokens[idx]
        src = token.attrGet("src") or ""
        image = _image(src, env["base"], env["width"], image_width(token.attrGet("title")))
        if image is None:
            alt = self.renderInlineAsText(token.children, options, env)
            return f'<span class="missing">〔图片 · {escape(alt or "未加载")}〕</span>'
        data, width = image
        token.attrSet("src", data)
        token.attrSet("width", str(width))
        return super().image(tokens, idx, options, env)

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

    def _code_panel(self, html, env, code):
        if not env["qt"]:
            return html
        html = html.replace("\n</code>", "</code>")
        header = ""
        if env.get("snippets") is not None:
            idx = len(env["snippets"])
            env["snippets"].append(code)
            header = f'<p align="right"><a href="moye-copy:{idx}">复制代码</a></p>'
            if env["numbers"]:
                width = len(str(len(code.splitlines())))
                number = iter(range(1, len(code) + 2))
                html = re.sub(r'(<code(?: [^>]*)?>|\n)(?!</pre>|$)', lambda m:
                    m[0] + f'<span style="color:#829395">{next(number):>{width}}  </span>', html)
        return ('<table width="100%" cellspacing="0" cellpadding="12"><tr><td class="code">'
                + header + html + '</td></tr></table>\n')

    def fence(self, tokens, idx, options, env):
        token = tokens[idx]
        if token.info.strip().lower() == "mermaid":
            image = picture("mermaid", token.content, env)
            if image:
                return f'<p class="diagram" align="center">{image}</p>\n'
            return ('<p class="missing">Mermaid 图表未能绘制，已保留下方源码。</p>'
                    + self._code_panel(super().fence(tokens, idx, options, env), env, token.content))
        return self._code_panel(super().fence(tokens, idx, options, env), env, token.content)

    def code_block(self, tokens, idx, options, env):
        return self._code_panel(super().code_block(tokens, idx, options, env), env, tokens[idx].content)


def _page(text: str, base: Path, title: str, *, dark=False, size=17, qt_width=0,
          numbers=False, snippets=None, css=""):
    if css:
        validate_css(css)
    md = parser(page=True)
    env = {"base": base, "width": qt_width or 820, "qt": bool(qt_width), "size": size,
           "dark": dark, "snippets": snippets, "numbers": numbers}
    md.options["highlight"] = lambda code, lang, attrs: _highlight(code, lang, dark)
    tokens = md.parse(text, env)
    index_headings(tokens, env)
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
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline'">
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
code,pre {{ font-family:Consolas,monospace; font-size:{max(12,size-1)}px; background-color:{panel}; }}
code {{ color:{accent}; padding:2px 4px; border-radius:4px; }}
pre {{ padding:16px; margin:16px 0; line-height:150%; white-space:pre-wrap; border-radius:8px; }}
pre code {{ color:{ink}; padding:0; }}
table {{ width:100%; border-collapse:collapse; margin:14px 0; }}
th,td {{ border:1px solid {line}; padding:7px 12px; line-height:140%; vertical-align:middle; }}
th {{ background-color:{panel}; font-weight:bold; text-align:left; }}
td.code {{ border:0; padding:12px; background-color:{panel}; }}
td.code pre {{ margin:0; padding:0; }}
td.quote p {{ margin:0; line-height:155%; }}
blockquote,td.quote {{ margin:16px 0; padding:10px 16px; border:0;
    border-left:4px solid {accent}; background-color:{shade}; }}
hr {{ color:{line}; border:0; border-top:1px solid {line}; }}
img {{ max-width:100%; height:auto; }}
.math img {{ vertical-align:middle; }}
p.diagram {{ line-height:110%; margin:12px 0; }}
.highlight {{ background-color:#ffe793; color:#463811; }}
.markdown-alert {{ margin:16px 0; border:0; border-left:4px solid {accent}; padding:6px 18px; background:{shade}; }}
td.markdown-alert p {{ margin:2px 0; line-height:145%; }}
.markdown-alert-title {{ color:{accent}; font-weight:bold; }}
.markdown-alert-warning,.markdown-alert-caution {{ border-left-color:#cc771a; }}
.markdown-alert-warning .markdown-alert-title,.markdown-alert-caution .markdown-alert-title {{ color:#ce7519; }}
{css}
</style></head><body>{body}</body></html>"""
    return page, list(env["anchors"])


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
        self._snippets = []
        self.numbers = False
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.document().setDocumentMargin(0)
        self.setOpenLinks(False)
        self.anchorClicked.connect(self._open_link)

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
        elif url.scheme() in ("http", "https") and url.host():
            QDesktopServices.openUrl(url)

    def display(self, text: str, base: Path, dark: bool, size: int):
        self._snippets.clear()
        page, self._anchors = _page(text, base, "", dark=dark, size=size,
                                    numbers=self.numbers, snippets=self._snippets,
                                    qt_width=max(200, self.viewport().width() - 20))
        self.setHtml(page)
        self.verticalScrollBar().setValue(0)

    def jump(self, index: int):
        if 0 <= index < len(self._anchors):
            self.scrollToAnchor(self._anchors[index])


def export_html(dest: Path, text: str, base: Path, title: str, *, css=""):
    page, _ = _page(text, base, title, css=css)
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


def export_pdf(dest: Path, text: str, base: Path, title: str, *, css=""):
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
    page, _ = _page(text, base, title, size=15, qt_width=writer.width() - 10, css=css)
    document.setHtml(page)
    document.setPageSize(writer.pageLayout().paintRectPixels(96).size())
    _keep_headings(document)
    document.print_(writer)
    del document, writer  # 在读取内存中的字节前完成 PDF 尾部写入。
    buffer.close()
    data = bytes(buffer.data())
    if not data.startswith(b"%PDF") or b"%%EOF" not in data[-1024:]:
        raise OSError("PDF 生成失败。")
    atomic_write(dest, data)
