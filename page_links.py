"""Adjust local Markdown destinations without reformatting the document."""
from functools import cache
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

_DESTINATION = re.compile(
    r"(?<!\\)\[(?:\\.|[^\[\]\\])*\]\([ \t]*|^ {0,3}\[(?:\\.|[^\[\]\\])+\]:[ \t]*"
)
_CODE = re.compile(r"(?<!\\)(`+)(?!`).*?(?<!`)\1(?!`)")
_MARKUP = re.compile(r'^[ \t]*(?:(?:"[^"]*"|\'[^\']*\'|\([^)]*\))[ \t]*)?\)')


def _rewrite_line(line, old, new, resolve):
    from markdown_it.helpers import parseLinkDestination

    code = [match.span() for match in _CODE.finditer(line)] if "`" in line else []
    pieces, start = [], 0
    for match in _DESTINATION.finditer(line):
        if match.start() < start or any(a <= match.start() < b for a, b in code):
            continue
        pos = match.end()
        dest = parseLinkDestination(line, pos, len(line))
        if not dest.ok:
            continue
        if match.group().rstrip().endswith("(") and not _MARKUP.match(line[dest.pos:]):
            continue
        ref, *suffix = re.split(r"(?=[?#])", dest.str, maxsplit=1)
        raw = unquote(ref).replace("\\", "/")
        if not raw or raw.startswith("/") or ":" in raw or "\x00" in raw:
            continue
        target = Path(os.path.normpath(old.parent / raw))
        mapped = resolve(target)
        if mapped is None:
            continue
        relative = Path(os.path.relpath(mapped, new.parent)).as_posix()
        if relative == Path(os.path.normpath(raw)).as_posix():
            continue
        # Keep Unicode names readable, escaping syntax characters and spaces.
        replacement = "".join(quote(c, safe="/") if c.isascii() else c for c in relative)
        replacement += "".join(suffix)
        if line[pos] == "<":
            replacement = "<" + replacement + ">"
        pieces.extend((line[start:pos], replacement))
        start = dest.pos
    return "".join([*pieces, line[start:]])


@cache
def _parser():
    from markdown_it import MarkdownIt
    return MarkdownIt("commonmark", {"html": False}).enable("table")


def rewrite_links(text, old, new, resolve):
    """resolve(old_target) returns an absolute new target, or None to leave it alone."""
    if "](" not in text and "]:" not in text:
        return text
    skip = set()
    for token in _parser().parse(text):
        if token.type in ("fence", "code_block", "html_block") and token.map:
            skip.update(range(*token.map))
    return "".join(
        _rewrite_line(line, old, new, resolve) if i not in skip and "]" in line else line
        for i, line in enumerate(text.splitlines(keepends=True))
    )
