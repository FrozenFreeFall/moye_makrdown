"""Recognize complete HTML fragments in Markdown, then rebuild only supported markup."""
from dataclasses import dataclass
from html import escape, unescape
from html.parser import HTMLParser
from pathlib import Path
import re
from textwrap import dedent
from urllib.parse import quote, unquote

from markdown_it import MarkdownIt
from markdown_it.common.html_re import HTML_TAG_RE
from PySide6.QtCore import QUrl

from html_context import AUDIO, VIDEO, local_media, mail_url, web_url


BLOCK = set("address article aside blockquote center details div dl dt dd figure figcaption footer "
            "h1 h2 h3 h4 h5 h6 header hr img main ol p picture pre section summary table ul video audio".split())
INLINE = set("a abbr b bdi bdo big br cite code del em font i ins kbd mark q s samp small span strike "
             "strong sub sup time tt u var wbr ruby rt rp".split())
STRUCTURE = set("li source caption thead tbody tfoot tr td th".split())
VOID = {"img", "hr", "br", "wbr", "source"}
LITERAL = {"script", "style", "iframe", "svg", "object", "textarea", "template", "math"}
SUPPORTED = BLOCK | INLINE | STRUCTURE | LITERAL
_NAME = re.compile(r"<(/?)([a-zA-Z][a-zA-Z0-9-]*)(?=[\s/>])")
_HEADING = re.compile("h[1-6]")
_MARKDOWN_BLOCK = re.compile(r"(?m)^\s*(?:#{1,6} |[-*+] |\d+\. |~~~|```)")
_LIMIT = 1_000_000
_TITLE = MarkdownIt("commonmark").enable("strikethrough")
_FENCE = re.compile(r"^ {0,3}(```+|~~~+)(.*)$", re.M)


class _Attributes(HTMLParser):
    def handle_starttag(self, tag, attrs):
        self.values = {key: value or "" for key, value in attrs}


def _attrs(opening):
    parser = _Attributes()
    parser.feed(opening)
    return getattr(parser, "values", {})


@dataclass(frozen=True)
class Element:
    tag: str
    attrs: dict
    inner: str
    end: int


def _pairs(text):
    # Index matching delimiters once per parser state. Repeated unfinished
    # tags in a live buffer must not re-scan the rest of the document.
    pending, pairs = {}, {}
    # A literal closing tag in an example fence cannot close its outer div.
    if "```" in text or "~~~" in text:
        opening = None
        masked = list(text)
        for fence in _FENCE.finditer(text):
            if opening is None:
                opening = fence
            elif (fence[1][0] == opening[1][0] and len(fence[1]) >= len(opening[1])
                  and not fence[2].strip()):
                masked[opening.start():fence.end()] = " " * (fence.end() - opening.start())
                opening = None
        text = "".join(masked)
    for token in HTML_TAG_RE.finditer(text):
        name = _NAME.match(token[0])
        if not name or token[0].endswith("/>"):
            continue
        tag = name[2].lower()
        if tag in VOID or tag not in SUPPORTED:
            continue
        stack = pending.setdefault(tag, [])
        if not name[1]:
            stack.append(token.start())
        elif stack:
            pairs[stack.pop()] = (token.start(), token.end())
    return pairs


def _element(text, pos, stop, state=None):
    """Match a single complete element. Bare or malformed tags stay literal text."""
    if pos >= stop or text[pos] != "<":
        return None
    stop = min(stop, pos + _LIMIT)
    if text.startswith("<!--", pos):
        end = text.find("-->", pos + 4, stop)
        return Element("comment", {}, "", end + 3) if end >= 0 else None
    name = _NAME.match(text, pos, stop)
    if not name or name[1] or (tag := name[2].lower()) not in SUPPORTED:
        return None
    first = HTML_TAG_RE.match(text, pos, min(stop, pos + 16384))
    if not first:
        return None
    if tag in VOID or first[0].endswith("/>"):
        return Element(tag, _attrs(first[0]), "", first.end())
    pairs = getattr(state, "_markleaf_pairs", None)
    if pairs is None:
        pairs = _pairs(text)
        if state is not None:
            state._markleaf_pairs = pairs
    if pos in pairs:
        last, end = pairs[pos]
        if end <= stop:
            return Element(tag, _attrs(first[0]), text[first.end():last], end)
    return None


def label(value):
    plain = HTML_TAG_RE.sub("", value)
    tokens = _TITLE.parseInline(plain)[0].children or []
    return "".join(t.content for t in tokens if not t.nesting).strip()


def _block(state, line, end, silent):
    pos = state.bMarks[line] + state.tShift[line]
    if pos >= state.eMarks[line] or state.src[pos] != "<" or state.is_code_block(line):
        return False
    node = _element(state.src, pos, state.eMarks[end - 1], state)
    if not node or node.tag not in BLOCK | LITERAL | {"comment"}:
        return False
    last = line + state.src.count("\n", pos, node.end)
    if last >= end or state.src[node.end:state.eMarks[last]].strip():
        return False
    if silent:
        return True
    content = state.src[pos:node.end]
    if last != line and state.level:
        # Blockquotes and list items have per-line prefixes outside the HTML.
        cleaned = state.getLines(line, last + 1, state.blkIndent, False).strip()
        if cleaned != content and (parsed := _element(cleaned, 0, len(cleaned))):
            node, content = parsed, cleaned
    state.line = last + 1
    token = state.push("html_block", node.tag, 0)
    token.content = content
    token.map = [line, state.line]
    token.meta["element"] = node
    if _HEADING.fullmatch(node.tag):
        token.meta["heading"] = label(node.inner)
    return True


def _inline(state, silent):
    if state.src[state.pos] != "<":
        return False
    node = _element(state.src, state.pos, state.posMax, state)
    if not node:
        return False
    if not silent:
        token = state.push("html_inline", node.tag, 0)
        token.content = state.src[state.pos:node.end]
        token.meta["element"] = node
    state.pos = node.end
    return True


def install(md):
    md.block.ruler.at("html_block", _block, {"alt": ["paragraph", "reference", "blockquote"]})
    md.inline.ruler.at("html_inline", _inline)

    def render(tokens, idx, options, env):
        token = tokens[idx]
        node = token.meta.get("element")
        if not node or node.tag in LITERAL or env.get("html_depth", 0) >= 18:
            return escape(token.content)
        if node.tag == "comment":
            return ""
        # Nested Markdown may use its own footnotes. Don't change the outer environment.
        child = dict(env, html_depth=env.get("html_depth", 0) + 1)
        child.pop("footnotes", None)
        child.setdefault("width", 820)
        child.setdefault("qt", False)
        child.setdefault("size", 17)
        child.setdefault("dark", False)
        child.setdefault("base", None)
        if not env.get("html_depth") and token.map:
            child["html_key"] = str(int(env.get("html_key") or 0) + token.map[0])
            child["html_counts"] = [0]
        result = _render(md, node, child, token)
        return result + ("\n" if token.type == "html_block" else "")

    softbreak = md.renderer.rules["softbreak"]

    def break_line(tokens, idx, options, env):
        if idx and tokens[idx - 1].type == "html_inline" and tokens[idx - 1].tag == "br":
            return ""
        return softbreak(tokens, idx, options, env)

    md.renderer.rules.update(html_inline=render, html_block=render, softbreak=break_line)


def _attributes(values):
    return "".join(f' {k}="{escape(str(v), quote=True)}"' for k, v in values.items())


def _children(text, tag):
    for token in HTML_TAG_RE.finditer(text):
        name = _NAME.match(token[0])
        if name and not name[1] and name[2].lower() == tag:
            yield _attrs(token[0])


def _href(raw):
    if not raw or "\\" in raw or any(ord(ch) < 32 for ch in raw):
        return ""
    if raw.startswith("#") or web_url(raw) or mail_url(raw):
        return raw
    url = QUrl(raw)
    path = unquote(url.path())
    if (url.isValid() and url.isRelative() and not url.authority() and not url.hasQuery()
            and not path.startswith(("/", "\\")) and ":" not in path and "\\" not in path
            and path.lower().endswith((".md", ".markdown", ".mdown"))):
        return raw
    return ""


def _media(node, env, attrs):
    tag = node.tag
    sources = [node.attrs, *_children(node.inner, "source")]
    context = env.get("html_context")
    links = []
    for item in sources:
        src = item.get("src", "").strip()
        if not src:
            continue
        if web_url(src):
            target = src
        else:
            name = unquote(src).replace("\\", "/")
            if (name.startswith("/") or ":" in name or ".." in name.split("/") or "\0" in name
                    or Path(name).suffix.lower() not in (AUDIO if tag == "audio" else VIDEO)):
                continue
            target = quote(name, safe="/-._~")
        links.append((src, target))
    title = escape(attrs.get("title") or ("音频" if tag == "audio" else "视频"))
    if not env["qt"] and env.get("standalone") and links:
        sources = "".join(f'<source src="{escape(target)}" />' for _, target in links)
        return (f'<{tag} controls="controls" preload="none"{_attributes(attrs)}>'
                f'{sources}{title}</{tag}>')
    if context is not None and env.get("interactive"):
        for src, _ in links:
            if web_url(src) or local_media(src, env["base"], tag):
                link = context.media(tag, src, env["base"])
                return f'<a href="{link}">▶ 播放{title}</a>'
    name = escape(links[0][0]) if links else "未找到可用的媒体源"
    return f'<span class="missing">〔{title} · {name}〕</span>'


def _details(md, node, env, attrs):
    text = node.inner.strip()
    summary = _element(text, 0, len(text))
    if summary and summary.tag == "summary":
        title = md.renderInline(summary.inner.strip(), env)
        text = text[summary.end:].strip("\n")
    else:
        title = "详细内容"
    expanded = "open" in node.attrs
    if not env["qt"]:
        flag = ' open="open"' if expanded else ""
        return (f'<details{flag}{_attributes(attrs)}><summary>{title}</summary>'
                f'{md.render(dedent(text), env)}</details>')
    if env.get("interactive"):
        count = env["html_counts"]
        count[0] += 1
        name = f"{env['html_key']}:{count[0]}:{node.inner[:500]}"
        href, expanded = env["html_context"].disclosure(name, expanded)
        icon = "▼" if expanded else "▶"
        title = f'<a href="{href}">{icon} {title}</a>'
    else:
        expanded = True
    return f"<p><b>{title}</b></p>" + (md.render(dedent(text), env) if expanded else "")


def _render(md, node, env, token):
    from html_styles import safe_style, styled_attrs

    tag, raw, body = node.tag, node.attrs, node.inner
    qt = env["qt"]
    if tag in ("img", "picture"):
        from html_images import image_html

        attrs = dict(raw if tag == "img" else next(_children(body, "img"), {}))
        attrs["style"] = safe_style(attrs.get("style", ""))
        sources = list(_children(body, "source")) if tag == "picture" else []
        result = image_html(attrs, env, sources)
        if token.type == "html_block" and not result.startswith("<div"):
            return f"<p>{result}</p>"
        return result
    if tag == "source":
        return ""
    attrs = styled_attrs(tag, raw, qt=qt, size=env["size"])
    if token.attrGet("id"):
        attrs["id"] = token.attrGet("id")
    if tag in ("audio", "video"):
        return _media(node, env, attrs)
    if tag == "details":
        return _details(md, node, env, attrs)
    if tag == "br":
        return "<br />\n"
    if tag in ("hr", "wbr"):
        return f"<{tag}{_attributes(attrs)} />"
    if tag == "a":
        if href := _href(raw.get("href", "")):
            attrs["href"] = href
        if "id" not in attrs and re.fullmatch(r"[\w.-]{1,128}", raw.get("name", "")):
            attrs["id"] = raw["name"]
    if tag == "table":
        if not _bounded_table(body):
            return '<p class="missing">表格过大，请拆分后预览。</p>'
        if qt:
            attrs.setdefault("width", "100%")
    if tag in ("pre", "code", "kbd", "samp"):
        nested = _element(body.strip(), 0, len(body.strip())) if tag == "pre" else None
        if nested and nested.tag == "code" and nested.end == len(body.strip()):
            value = "<code>" + escape(unescape(nested.inner)) + "</code>"
        else:
            value = escape(unescape(body))
    elif tag in ("div", "section", "article", "aside", "blockquote", "li", "dd", "td", "th") and (
            "\n\n" in body or _MARKDOWN_BLOCK.search(body)):
        value = md.render(dedent(body.strip("\n")), env)
    else:
        if tag in ("table", "thead", "tbody", "tfoot", "tr", "ol", "ul", "dl", "figure", "center", "div", "p"):
            body = re.sub(r"(?<=>)[ \t]*\n\s*(?=<)", "", body.strip())
        value = md.renderInline(body, env)
    if tag == "a":
        # Do not wrap a Markdown autolink in a second anchor.
        value = re.sub(r"</?a(?: [^>]*)?>", "", value)
    if tag == "center":
        tag = "div"
        attrs["align"] = "center"
    if tag == "font":
        tag = "span"
    if qt:
        if tag == "mark":
            tag, attrs["class"] = "span", "highlight"
        elif tag in ("del", "strike"):
            tag = "s"
        elif tag == "q":
            tag, value = "span", "“" + value + "”"
        elif tag == "kbd":
            tag = "code"
        elif tag == "figure":
            tag = "div"
            attrs.setdefault("align", "center")
        elif tag in ("figcaption", "caption", "summary"):
            tag = "p"
            attrs.setdefault("align", "center")
            value = "<i>" + value + "</i>"
        elif tag == "blockquote":
            return ('<table width="100%" cellspacing="0" cellpadding="12"><tr><td class="quote">'
                    + value + "</td></tr></table>")
        elif _HEADING.fullmatch(tag):
            tag, attrs["class"] = "p", tag
        elif tag in ("section", "main", "article", "aside", "footer", "header"):
            tag = "div"
    return f'<{tag}{_attributes(attrs)}>{value}</{tag}>'


def _bounded_table(body):
    """Bound the expanded grid before Qt allocates the table's cells."""
    rows = columns = current = height = 0
    for token in HTML_TAG_RE.finditer(body):
        match = _NAME.match(token[0])
        if not match or match[1]:
            continue
        tag = match[2].lower()
        if tag == "tr":
            rows += 1
            current = 0
        elif tag in ("td", "th"):
            attrs = _attrs(token[0])
            dims = [attrs.get(k, "").strip() for k in ("colspan", "rowspan")]
            width, depth = [max(1, int(n)) if re.fullmatch("[0-9]{1,4}", n) else 1 for n in dims]
            current += width
            columns = max(columns, current)
            height = max(height, rows + depth - 1)
            if columns > 256 or height > 5000 or columns * height > 50000:
                return False
    return True
