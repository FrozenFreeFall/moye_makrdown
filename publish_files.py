"""Local document export. Shared HTML input keeps equations and diagrams consistent."""
from __future__ import annotations

from base64 import b64decode
from datetime import datetime, timezone
from html import escape
from io import BytesIO
import math
import re
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QColor, QImage, QPainter, QTextDocument

from render import _page, set_qt_page
from storage import atomic_write


def _parts(text, base, title, css="", *, code_theme=None, html_context=None):
    from lxml import etree

    document, _ = _page(text, base, title, css=css, code_theme=code_theme, html_context=html_context)
    body = document.split("<body>", 1)[1].rsplit("</body>", 1)[0]
    styles = document.split("<style>", 1)[1].split("</style>", 1)[0]
    # Only the renderer’s sanitized XHTML fragment is parsed here.
    body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "\uFFFD", body)
    body = re.sub(r"<input\b[^>]*>", lambda m:
                  "<span>☑</span>" if "checked=" in m[0] else "<span>☐</span>", body)
    try:
        root = etree.fromstring(("<article>" + body + "</article>").encode(),
                                etree.XMLParser(resolve_entities=False, no_network=True,
                                                huge_tree=True))
    except etree.XMLSyntaxError as err:
        raise ValueError(f"文稿包含无法导出的字符（第 {err.lineno} 行）。") from err
    return root, styles


def _png(node):
    src = node.get("src", "")
    if not src.startswith("data:image/png;base64,"):
        raise ValueError("仅能导出本地图片。")
    return b64decode(src.partition(",")[2], validate=True)


def export_png(dest, text, base, title, *, css="", width=900, code_theme=None, html_context=None):
    """Rasterize with the same Qt layout as the reader, with an allocation limit."""
    if not 480 <= width <= 2048:
        raise ValueError("长图宽度应在 480 至 2048 像素之间。")
    margin = round(width * .055)
    page, _ = _page(text, base, title, size=20, qt_width=width - margin * 2, css=css,
                    code_theme=code_theme, html_context=html_context, interactive=False)
    doc = QTextDocument()
    doc.setDocumentMargin(margin)
    set_qt_page(doc, page)
    doc.setTextWidth(width)
    size = doc.size()
    width = max(width, math.ceil(size.width()))
    height = math.ceil(size.height())
    if width * height > 40_000_000 or max(width, height) > 32000:
        raise ValueError("排版超过长图尺寸上限，请按章节拆分，或改为导出 PDF。")
    image = QImage(width, height, QImage.Format_RGB32)
    if image.isNull():
        raise OSError("没有足够内存生成长图。")
    image.fill(QColor("white"))
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        doc.drawContents(painter)
    data = QBuffer()
    data.open(QIODevice.WriteOnly)
    if not image.save(data, "PNG"):
        raise OSError("长图生成失败。")
    atomic_write(dest, bytes(data.data()))


def export_epub(dest, text, base, title, *, css="", code_theme=None, html_context=None):
    from lxml import etree

    article, styles = _parts(text, base, title, css, code_theme=code_theme, html_context=html_context)
    title = escape(title)
    ident = "urn:uuid:" + str(uuid4())
    modified = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    sections = ['<li><a href="article.xhtml">' + title + '</a></li>']
    for heading in article.iter("h1", "h2", "h3", "h4", "h5", "h6"):
        ref = escape(heading.get("id", ""))
        label = escape("".join(heading.itertext()).strip()) or title
        sections.append(f'<li><a href="article.xhtml#{ref}">{label}</a></li>')
    container = ('<?xml version="1.0" encoding="UTF-8"?>'
                 '<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">'
                 '<rootfiles><rootfile full-path="OEBPS/book.opf" '
                 'media-type="application/oebps-package+xml"/></rootfiles></container>')
    prefix = ('<?xml version="1.0" encoding="UTF-8"?>'
              '<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="zh-CN" '
              'xmlns:epub="http://www.idpf.org/2007/ops"><head>'
              f'<title>{title}</title><link rel="stylesheet" href="book.css" type="text/css"/>'
              '</head><body>')
    nav = (prefix + '<nav epub:type="toc"><h1>目录</h1><ol>' + "".join(sections)
           + '</ol></nav></body></html>')
    buf = BytesIO()
    entries = []
    with ZipFile(buf, "w", ZIP_DEFLATED) as book:
        book.writestr("mimetype", "application/epub+zip", compress_type=ZIP_STORED)
        book.writestr("META-INF/container.xml", container)
        book.writestr("OEBPS/nav.xhtml", nav)
        book.writestr("OEBPS/book.css", styles + "\nbody{padding:0;margin:0;font-size:1em}")
        for index, image in enumerate(article.iter("img")):
            src = f"images/p{index}.png"
            book.writestr("OEBPS/" + src, _png(image))
            image.set("src", src)
            entries.append(f'<item id="im{index}" href="{src}" media-type="image/png"/>')
        for node in article.iter():
            align = node.attrib.pop("align", None)
            if align:
                node.set("style", (node.get("style", "") + f";text-align:{align}").lstrip(";"))
            node.attrib.pop("target", None)
        article_xml = etree.tostring(article, encoding="unicode", method="xml")
        book.writestr("OEBPS/article.xhtml", prefix + article_xml + "</body></html>")
        book.writestr("OEBPS/book.opf", f'''<?xml version="1.0" encoding="UTF-8"?>
<package version="3.0" unique-identifier="identifier" xmlns="http://www.idpf.org/2007/opf">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
<dc:identifier id="identifier">{ident}</dc:identifier><dc:title>{title}</dc:title>
<dc:language>zh-CN</dc:language><meta property="dcterms:modified">{modified}</meta>
</metadata><manifest>
<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>
<item id="article" href="article.xhtml" media-type="application/xhtml+xml"/>
<item id="css" href="book.css" media-type="text/css"/>
{"".join(entries)}
</manifest><spine><itemref idref="article"/></spine></package>''')
    atomic_write(dest, buf.getvalue())


def export_docx(dest, text, base, title, *, css="", html_context=None):
    """Build real paragraphs, headings, lists, links, images and editable tables."""
    from docx import Document
    from docx.enum.text import WD_COLOR_INDEX
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.shared import Cm, Pt, RGBColor

    tree, _ = _parts(text, base, title, html_context=html_context)
    result = Document()
    result.core_properties.title = title[:250]
    section = result.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.3)
    normal = result.styles["Normal"]
    normal.font.name, normal.font.size = "Calibri", Pt(11)
    normal._element.rPr.rFonts.set(qn("w:eastAsia"), "Microsoft YaHei")
    normal.paragraph_format.line_spacing = 1.38
    bookmarks = {node.get("id"): i for i, node in enumerate(tree.iter()) if node.get("id")}

    def inline(node, paragraph, styles=(), limit=610):
        tag = node.tag
        if tag == "img":
            data = _png(node)
            image = QImage.fromData(data)
            width = min(float(node.get("width", "500")), limit,
                        770 * image.width() / max(image.height(), 1))
            paragraph.add_run().add_picture(BytesIO(data), width=Pt(width * .75))
            return
        if tag == "br":
            paragraph.add_run().add_break()
            return
        if tag == "a" and node.get("href"):
            href = node.get("href")
            target = bookmarks.get(href[1:]) if href.startswith("#") else None
            if target is not None or href.startswith(("http://", "https://")):
                link = OxmlElement("w:hyperlink")
                if target is not None:
                    link.set(qn("w:anchor"), f"moye{target}")
                else:
                    link.set(qn("r:id"), paragraph.part.relate_to(
                        href, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
                run = paragraph.add_run("".join(node.itertext()))
                run.font.color.rgb = RGBColor.from_string("16786C")
                run.underline = True
                link.append(run._r)
                paragraph._p.append(link)
                return
        styles = styles + (tag, node.get("class"))
        anchor = bookmarks.get(node.get("id"))
        if anchor is not None:
            mark = OxmlElement("w:bookmarkStart")
            mark.set(qn("w:id"), str(anchor))
            mark.set(qn("w:name"), f"moye{anchor}")
            paragraph._p.append(mark)

        def write(value):
            if not value:
                return
            run = paragraph.add_run(value)
            if "strong" in styles or "b" in styles or "th" in styles or "markdown-alert-title" in styles:
                run.bold = True
            if "em" in styles or "i" in styles:
                run.italic = True
            if "u" in styles or "ins" in styles:
                run.underline = True
            if "s" in styles or "del" in styles or "strike" in styles:
                run.font.strike = True
            if "code" in styles or "kbd" in styles:
                run.font.name, run.font.size = "Consolas", Pt(10)
            if "sup" in styles:
                run.font.superscript = True
            if "sub" in styles:
                run.font.subscript = True
            if "highlight" in styles or "mark" in styles:
                run.font.highlight_color = WD_COLOR_INDEX.YELLOW
            color = re.search(r"color:\s*#([A-Fa-f0-9]{6})", node.get("style", ""))
            if color:
                run.font.color.rgb = RGBColor.from_string(color[1])

        write(node.text)
        for child in node:
            if child.tag not in ("ul", "ol", "table"):
                inline(child, paragraph, styles, limit)
            write(child.tail.lstrip("\n") if child.tail and child.tag == "br" else child.tail)
        if anchor is not None:
            end = OxmlElement("w:bookmarkEnd")
            end.set(qn("w:id"), str(anchor))
            paragraph._p.append(end)

    def block(node, quote=False, ordered=False, depth=0):
        tag = node.tag
        if tag == "table":
            rows = node.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr")
            # Locate unoccupied cells before merging, since later rows can
            # start part way across the grid beneath a rowspan.
            occupied, placements = set(), []
            cols = 0
            for i, row in enumerate(rows):
                j = 0
                for cell in row.iterchildren("td", "th"):
                    height = min(len(rows) - i, int(cell.get("rowspan", "1")))
                    width = int(cell.get("colspan", "1"))
                    while any((i, x) in occupied for x in range(j, j + width)):
                        j += 1
                    if (j + width) * len(rows) > 50000:
                        raise ValueError("Word 表格过大，请拆分表格后导出。")
                    placements.append((cell, i, j, height, width))
                    occupied.update((y, x) for y in range(i + 1, i + height)
                                    for x in range(j, j + width))
                    j += width
                    cols = max(cols, j)
            if not cols:
                return
            table = result.add_table(rows=len(rows), cols=cols)
            table.style = "Table Grid"
            for cell, i, j, height, width in placements:
                dest = table.cell(i, j)
                if width > 1 or height > 1:
                    dest = dest.merge(table.cell(i + height - 1, j + width - 1))
                p = dest.paragraphs[0]
                align = cell.get("align") or cell.get("style", "")
                p.alignment = 1 if "center" in align else 2 if "right" in align else 0
                inline(cell, p, limit=max(40, 600 * width / cols))
            return
        if tag in ("article", "section", "blockquote", "ul", "ol", "figure", "details", "dl") or (
                tag == "div" and node.get("class") != "math" and not (node.text or "").strip()
                and not any((child.tail or "").strip() for child in node)):
            for child in node:
                block(child, quote or tag == "blockquote", tag == "ol", depth)
            return
        if tag == "hr":
            result.add_paragraph("—" * 12)
            return
        if re.fullmatch("h[1-6]", tag):
            p = result.add_heading(level=int(tag[1]))
        elif tag == "li":
            p = result.add_paragraph(style="List Number" if ordered else "List Bullet")
            p.paragraph_format.left_indent = Cm(.7 + min(depth, 6) * .5)
        else:
            p = result.add_paragraph(style="Quote" if quote else "Normal")
        if node.get("align") == "center":
            p.alignment = 1
        if tag == "pre":
            p.paragraph_format.line_spacing = 1.1
            p.paragraph_format.left_indent = Cm(.4)
        inline(node, p)
        for child in node:
            if child.tag in ("ul", "ol", "table"):
                block(child, quote, depth=depth + 1)

    block(tree)
    out = BytesIO()
    result.save(out)
    atomic_write(dest, out.getvalue())

