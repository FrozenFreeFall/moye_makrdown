"""Extract portable metadata and references from ordinary Markdown, without a database."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

from render import parser
from rich_md import index_headings

from page_store import EXTENSIONS, _ATTACHMENTS, _safe_child, _walk
from storage import Document


_KNOWN = {"tags": "tags", "tag": "tags", "标签": "tags", "status": "status",
          "状态": "status", "author": "author", "作者": "author", "date": "date", "日期": "date"}
_FIELD = re.compile(r"^([\w.-]+):(?:\s+(.*))?$")
_TAG = re.compile(r"(?<![\w/#])#([\w][\w/-]*)")
_BOX = re.compile(r"^(?:[ \t]*>[ \t]*)*[ \t]*(?:[-*+]|\d+[.)])[ \t]+\[([ xX])\](?:\s+|$)")


def frontmatter(text):
    """Read simple key/value and list fields. Keep unknown YAML intact."""
    lines = text.split("\n")
    if not re.match(r"---[ \t]*\n(?:[ \t]*(?:#.*)?\n)*[^\s:#][^:\n]{0,100}:[ \t\n]", text):
        return {}, 0
    end = next((i for i, row in enumerate(lines[1:], 1) if row.rstrip() in ("---", "...")), 0)
    if not end:
        return {}, 0
    result = {}
    for i in range(1, end):
        match = _FIELD.match(lines[i])
        if not match:
            continue
        name, raw = match.groups()
        key = _KNOWN.get(name.lower(), name)
        if not raw:
            items = []
            for j in range(i + 1, end):
                item = re.match(r"^\s*-\s+(.+)$", lines[j])
                if not item:
                    break
                items.append(item.group(1).strip(" '\""))
            result[key] = ", ".join(items)
        else:
            try:
                val = json.loads(raw)
            except ValueError:
                val = raw.strip(" []'\"")
            if isinstance(val, list):
                val = ", ".join(str(item) for item in val)
            result[key] = str(val)
    return result, end + 1


def set_properties(text, updates):
    """Only rewrite fields explicitly edited by the user. Never discard nested YAML."""
    _, end = frontmatter(text)
    source = text.split("\n")
    header = source[1:end-1] if end else []
    for key, value in updates.items():
        if not re.fullmatch(r"[\w.-]+", key):
            raise ValueError("属性名只能含文字、数字、下划线、点和连字符。")
        found = []
        for n, line in enumerate(header):
            match = _FIELD.match(line)
            if match and _KNOWN.get(match[1].lower(), match[1]) == key:
                found.append(n)
        if len(found) > 1:
            raise ValueError(f"存在多个「{key}」字段，请先在源码中整理。")
        pos = found[0] if found else len(header)
        stop = pos
        if found:
            stop += 1
            while stop < len(header) and re.match(r"^\s*-\s+\S", header[stop]):
                stop += 1
            if stop < len(header) and re.match(r"^\s+\S", header[stop]):
                raise ValueError(f"请在源码中修改嵌套属性「{key}」。")
        value = value.strip()
        if key == "tags":
            value = split_tags(value)
        header[pos:stop] = [key + ": " + json.dumps(value, ensure_ascii=False)] if value else []
    body = "\n".join(source[end:])
    return "---\n" + "\n".join(header) + "\n---\n" + body if header else body


def split_tags(value):
    return list(dict.fromkeys(t.strip("#'\"") for t in re.split(r"[,，、;；\s]+", value)
                              if t.strip("#'\"")))


@dataclass(frozen=True)
class Reference:
    line: int
    raw: str
    target: Path | None
    problem: str = ""
    image: bool = False


@dataclass(frozen=True)
class Heading:
    line: int
    level: int
    title: str
    anchor: str


@dataclass(frozen=True)
class Task:
    line: int
    checked: bool
    label: str
    original: str

    def toggle(self, text):
        rows = text.split("\n")
        if self.line >= len(rows) or rows[self.line] != self.original:
            raise ValueError("此任务已变化，请重新打开任务列表。")
        pos = _BOX.match(self.original).start(1)
        rows[self.line] = self.original[:pos] + (" " if self.checked else "x") + self.original[pos + 1:]
        return "\n".join(rows)


@dataclass
class Page:
    path: Path
    properties: dict = field(default_factory=dict)
    tags: set = field(default_factory=set)
    headings: list[Heading] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    refs: list[Reference] = field(default_factory=list)


def _reference(line, raw, path, root, image):
    if not raw or raw.startswith("#") or re.match(r"^(?:https?|mailto|tel|data):", raw, re.I):
        return None
    name = unquote(re.split("[?#]", raw, maxsplit=1)[0]).replace("\\", "/")
    if not name:
        return None
    try:
        if name.startswith("/") or ":" in name or "\0" in name:
            return Reference(line, raw, None, "非相对路径", image)
        dest = Path(os.path.normpath(path.parent / name))
        if not _safe_child(dest, root):
            return Reference(line, raw, None, "超出知识库或指向受限目录", image)
        if not dest.is_file():
            return Reference(line, raw, dest, "找不到文件", image)
        if image and (".." in name.split("/") or dest.suffix.lower() not in
                      {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}):
            return Reference(line, raw, dest, "图片路径或格式无法预览", True)
        return Reference(line, raw, dest, image=image)
    except (OSError, ValueError):
        return Reference(line, raw, None, "路径不可用", image)


def inspect_page(path, root, text=None, *, reader=None):
    """Lightweight snapshot of links, headings and tasks. Line numbers are zero based."""
    path, root = Path(path), Path(root)
    if text is None:
        if not _safe_child(path, root):
            raise ValueError("页面超出知识库。")
        text = Document.load(path).text
    props, _ = frontmatter(text)
    page = Page(path, props, set(split_tags(props.get("tags", ""))))
    rows = text.split("\n")
    tokens = (reader or parser()).parse(text)
    env = {}
    index_headings(tokens, env)
    headings = iter(env["headings"])
    for token in tokens:
        if not token.map:
            continue
        line = token.map[0]
        if token.type == "heading_open" or "heading" in token.meta:
            level, anchor, title = next(headings)
            page.headings.append(Heading(line, level, title or "无标题", anchor))
        if token.type == "list_item_open":
            box = _BOX.match(rows[line])
            if box:
                page.tasks.append(Task(line, box[1] != " ", rows[line][box.end():], rows[line]))
        if token.type != "inline":
            continue
        for child in token.children or ():
            if child.type in ("softbreak", "hardbreak"):
                line += 1
            elif child.type == "text":
                page.tags.update(_TAG.findall(child.content))
            elif child.type in ("link_open", "image"):
                image = child.type == "image"
                raw = child.attrGet("src" if image else "href") or ""
                ref = _reference(line, raw, path, root, image)
                if ref:
                    page.refs.append(ref)
    return page


def markdown_link(source, target, label="", anchor="", image=False):
    name = Path(os.path.relpath(target, source.parent)).as_posix()
    rel = "".join(quote(c, safe="/") if c.isascii() else c for c in name)
    name = label or target.stem
    name = re.sub(r"([\\\[\]])", r"\\\1", name.replace("\n", " "))
    return ("!" if image else "") + f"[{name}]({rel}" + ("#" + anchor if anchor else "") + ")"


class Index:
    """Per-command index. No writes to user files or cache invalidation on Git pulls."""
    def __init__(self, root, active=None, text=None, progress=None, overrides=None, *, contents=False, only=None):
        self.root = Path(root)
        self.pages = {}
        self.assets = {}
        self.incoming = defaultdict(list)
        self.errors = []
        self.contents = {}
        reader = parser()
        if only:
            def standalone():
                yield only
                folder = only.with_suffix("")
                if _safe_child(folder, self.root) and folder.is_dir():
                    yield from _walk(folder)
            files = standalone()
        else:
            files = _walk(self.root)
        for path in files:
            if progress:
                progress(path)
            try:
                ext = path.suffix.lower()
                if ext in EXTENSIONS and path.is_file():
                    body = text if path == active else (overrides or {}).get(path)
                    if body is None:
                        body = Document.load(path).text
                    page = inspect_page(path, self.root, body, reader=reader)
                    if contents:
                        self.contents[path] = body
                    self.pages[path] = page
                    for ref in page.refs:
                        if ref.target is not None:
                            self.incoming[ref.target].append((path, ref))
                            if only and ref.target.suffix.lower() in _ATTACHMENTS and ref.target.is_file():
                                self.assets[ref.target] = ref.target.stat().st_size
                elif ext in _ATTACHMENTS and path.is_file():
                    self.assets[path] = path.stat().st_size
            except (ValueError, OSError, RecursionError) as err:
                self.errors.append((path, str(err)))

    def relative(self, path):
        return path.relative_to(self.root).as_posix()

    def problems(self):
        for path, reason in self.errors:
            yield path, 0, "无法读取", reason
        for path, page in self.pages.items():
            for ref in page.refs:
                if ref.problem:
                    yield path, ref.line, ref.problem, unquote(ref.raw)
                elif ref.target in self.pages and "#" in ref.raw:
                    anchor = unquote(ref.raw.split("#", 1)[1])
                    if anchor and anchor not in {h.anchor for h in self.pages[ref.target].headings}:
                        yield path, ref.line, "标题不存在", unquote(ref.raw)
        for path, size in self.assets.items():
            if path not in self.incoming:
                yield path, None, "未发现引用", f"{size:,} 字节"
            if size > 32 * 1024**2:
                yield path, None, "大附件", f"{size / 1024**2:.1f} MB"
