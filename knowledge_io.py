"""Transactional knowledge-base operations built on PageStore's edit journal."""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime
import hashlib
import os
from pathlib import Path
import re
import stat
from tempfile import NamedTemporaryFile, TemporaryDirectory
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

from knowledge_index import Index, frontmatter, inspect_page
from page_links import rewrite_links
from page_store import EXTENSIONS, _ATTACHMENTS, _IMAGES, _safe_child, _title, _unsafe
from storage import Document


MAX_FILES = 5000
MAX_ENTRY = 256 * 1024**2
MAX_TOTAL = 1024**3


def archive_plan(index, pages):
    """Only include explicitly selected pages and the assets they actually refer to."""
    files = set(pages)
    issues = []
    for path in pages:
        for ref in index.pages[path].refs:
            problem = ref.problem
            if ref.target and ref.target in index.assets:
                files.add(ref.target)
            elif ref.target and ref.target not in files and not problem:
                problem = "未选关联页面" if ref.target in index.pages else "不支持的附件"
            if problem:
                issues.append(f"{index.relative(path)} · {ref.line+1} 行 · {problem} · {ref.raw}")
    return list(dict.fromkeys(pages)) + sorted(files.difference(pages)), issues


def _member(name):
    parts = name.split("/")
    if len(parts) > 64 or any(_title(p, False) != p or p.endswith(".") for p in parts):
        raise ValueError(f"压缩包中的路径不安全：{name}")
    return Path(*parts)


def make_archive(root, files, target, progress=None):
    """Preserve relative paths, bytes and encodings. Never include metadata or unrelated files."""
    target = Path(target).absolute()
    root = Path(root)
    if not files or len(files) > MAX_FILES:
        raise ValueError(f"请选取 1 至 {MAX_FILES} 个文件。")
    if target.suffix.lower() != ".zip" or target in files or _unsafe(target):
        raise ValueError("请选择不与原始文件重名的 ZIP 路径。")
    total = 0
    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with ZipFile(temporary, "w", compression=ZIP_DEFLATED) as archive:
            for path in files:
                if progress:
                    progress(path)
                if (not _safe_child(path, root) or not path.is_file() or
                        path.suffix.lower() not in _ATTACHMENTS.union(EXTENSIONS)):
                    raise ValueError(f"无效文件：{path}")
                size = path.stat().st_size
                total += size
                if size > MAX_ENTRY or total > MAX_TOTAL:
                    raise ValueError("单个文件不能超过 256 MB，图文包总大小不能超过 1 GB。")
                name = path.relative_to(root).as_posix()
                _member(name)
                archive.write(path, name)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def unpack_archive(store, archive_path, progress=None):
    """Validate the entire archive, extract in isolation, then install under a fresh folder."""
    source = Path(archive_path)
    with TemporaryDirectory() as sandbox, ZipFile(source) as archive:
        names, members = set(), {}
        total = 0
        if len(archive.infolist()) > MAX_FILES:
            raise ValueError(f"图文包条目不能超过 {MAX_FILES} 个。")
        for info in archive.infolist():
            if info.orig_filename != info.filename or "\\" in info.filename:
                raise ValueError("图文包内包含异常路径。")
            name = info.filename.removesuffix("/")
            part = _member(name)
            kind = stat.S_IFMT(info.external_attr >> 16)
            expected = stat.S_IFDIR if info.is_dir() else stat.S_IFREG
            if (name.casefold() in names or kind not in (0, expected)
                    or info.flag_bits & 1 or info.compress_type not in (ZIP_DEFLATED, ZIP_STORED)):
                raise ValueError(f"重复、加密或不支持的项目：{name}")
            names.add(name.casefold())
            if info.is_dir():
                continue
            if part.suffix.lower() not in _ATTACHMENTS.union(EXTENSIONS):
                raise ValueError(f"不支持此附件类型：{part}")
            total += info.file_size
            if info.file_size > MAX_ENTRY or total > MAX_TOTAL:
                raise ValueError("压缩包展开后超过限制（单文件 256 MB，合计 1 GB）。")
            members[part] = info
        pages = [p for p in members if p.suffix.lower() in EXTENSIONS]
        if not pages:
            raise ValueError("压缩包中没有可导入的 Markdown 页面。")
        for part, info in members.items():
            if progress:
                progress(part)
            dest = Path(sandbox) / part
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(info) as src, dest.open("xb") as out:
                size = 0
                while chunk := src.read(1024 * 1024):
                    size += len(chunk)
                    if size > info.file_size:
                        raise ValueError("压缩包大小与清单不一致。")
                    out.write(chunk)
            if part.suffix.lower() in EXTENSIONS:
                Document.load(dest)
        with store._edit() as edit:
            folder = store._available(store.root, _title(source.stem, False), "", unique=True)
            for part in members:
                if not _safe_child(folder / part, store.root):
                    raise ValueError("导入路径不可用。")
                edit.create(folder / part, source=Path(sandbox) / part)
            # Entry order is the chosen page order. Preserve it in the receiving library.
            for position, part in enumerate(pages):
                page = folder / part
                edit.result.paths.append(page)
                edit.state["order"][store._key(page)] = position
                for parent in part.parents:
                    if parent != Path("."):
                        edit.state["order"].setdefault(store._key(folder / parent), position)
            return edit.result


def _retarget(root, edit, text, origin, dest, copies):
    def translate(target):
        if not _safe_child(target, root):
            return None
        if (target.suffix.lower() not in _IMAGES or target.is_relative_to(dest.parent)
                or not target.is_file()):
            return target
        if target not in copies:
            folder = dest.parent / "assets"
            if not _safe_child(folder, root):
                raise ValueError("附件目录不能指向隐藏路径或链接。")
            local = folder / target.name
            n = 2
            while local.exists() or _unsafe(local):
                local = folder / f"{target.stem} ({n}){target.suffix}"
                n += 1
            edit.create(local, source=target)
            copies[target] = local
        return copies[target]
    return rewrite_links(text, origin, dest, translate)


def _chapter(text, name):
    """Reserve level one for the collection. Ignore literal headings in fences."""
    from markdown_it import MarkdownIt

    lines = text.split("\n")
    headings = [t for t in MarkdownIt("commonmark", {"html": False}).parse(text)
                if t.type == "heading_open" and t.level == 0]
    top = bool(headings and headings[0].map[0] == 0)
    shift = 2 - int(headings[0].tag[1]) if top else 1
    for token in reversed(headings):
        a, b = token.map
        depth = max(2, min(6, int(token.tag[1]) + shift))
        if token.markup in ("-", "="):
            caption = " ".join(s.strip() for s in lines[a:b-1])
            lines[a:b] = ["#" * depth + " " + caption]
        else:
            lines[a] = re.sub(r"^ {0,3}#{1,6}", "#" * depth, lines[a])
    body = "\n".join(lines)
    return body if top else f"## {name}\n\n{body}"


def merge_pages(store, paths, title):
    if len(paths) < 2:
        raise ValueError("请至少选择两个页面。")
    with store._edit() as edit:
        paths = [store._node(p) for p in paths]
        target = store._available(paths[0].parent, _title(title), ".md", unique=True)
        chunks, copies = [], {}
        for path in paths:
            text = Document.load(path).text
            _, start = frontmatter(text)
            text = "\n".join(text.split("\n")[start:]).strip("\n")
            text = _chapter(text, path.stem)
            chunks.append(_retarget(store.root, edit, text, path, target, copies))
        content = f"# {target.stem}\n\n[TOC]\n\n" + "\n\n---\n\n".join(chunks) + "\n"
        edit.create(target, data=content.encode())
        edit.result.paths.append(target)
        return edit.result


def split_pages(store, path, level):
    from markdown_it import MarkdownIt

    with store._edit() as edit:
        path = store._node(path)
        folder = store._folder(path)
        text = Document.load(path).text
        page = inspect_page(path, store.root, text)
        headings = [h for h in page.headings if h.level == level]
        if not headings:
            raise ValueError(f"这篇文稿中没有 {level} 级标题。")
        rows = text.split("\n")
        _, start = frontmatter(text)
        env = {}
        MarkdownIt("commonmark", {"html": False}).parse("\n".join(rows[start:]), env)
        definitions = [(start + ref["map"][0], start + ref["map"][1])
                       for ref in env.get("references", {}).values()]
        copies = {}
        for n, heading in enumerate(headings):
            stop = headings[n + 1].line if n + 1 < len(headings) else len(rows)
            chunk = "\n".join(rows[heading.line:stop]).strip("\n") + "\n"
            for a, b in definitions:
                if a < heading.line or a >= stop:
                    chunk += "\n" + "\n".join(rows[a:b]) + "\n"
            label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", heading.title)[:80].strip(" .") or "章节"
            name = _title(f"{n+1:02d} {label}", False)
            dest = store._available(folder, name, ".md", unique=True)
            text = _retarget(store.root, edit, chunk, path, dest, copies)
            edit.create(dest, data=text.encode())
            edit.result.paths.append(dest)
        return edit.result


def duplicate_assets(index, progress=None):
    grouped = defaultdict(list)
    for path, size in index.assets.items():
        grouped[size].append(path)
    duplicates = {}
    for group in grouped.values():
        if len(group) < 2:
            continue
        digests = {}
        for path in group:
            if progress:
                progress(path)
            if not _safe_child(path, index.root):
                continue
            with path.open("rb") as fp:
                digest = hashlib.file_digest(fp, "sha256").digest()
            original = digests.setdefault(digest, path)
            if original != path:
                duplicates[original] = original
                duplicates[path] = original
    return duplicates


def _asset(store, path):
    if not (_safe_child(path, store.root) and path.is_file() and path.suffix.lower() in _ATTACHMENTS):
        raise ValueError("不是当前库内的普通附件。")


def rename_asset(store, path, title):
    with store._edit() as edit:
        _asset(store, path)
        dest = path.with_name(_title(title, False) + path.suffix)
        if dest == path:
            raise ValueError("请输入不同的名称。")
        before = Index(store.root)
        if before.errors:
            raise ValueError("有页面无法读取，请先修复再重命名。")
        edit.move(path, dest)
        edit.result.changed.add(dest)
        edit.result.moved[path] = dest
        store._links(edit, {path: dest}, backlinks=True)
        for src, _ in before.incoming[path]:
            if any(ref.target == path for ref in inspect_page(src, store.root).refs):
                raise ValueError("存在未能自动更新的引用，已撤销重命名。")
        return edit.result


def recycle_asset(store, path):
    with store._edit() as edit:
        _asset(store, path)
        index = Index(store.root)
        if index.errors or index.incoming[path]:
            raise ValueError("存在引用或页面无法读取，未移动附件。")
        token = uuid4().hex
        edit.move(path, store._trash_folder(token) / path.name)
        edit.state["trash"][token] = {"path": store._key(path), "asset": True, "favorites": [], "order": {},
                                       "deleted_at": datetime.now().isoformat(timespec="seconds")}
        edit.result.deleted.add(path)
        return edit.result


def restore_asset(store, token):
    with store._edit() as edit:
        record = edit.state["trash"].pop(token, None)
        if not record:
            raise ValueError("该条目已恢复或不存在。")
        path = store.root / record["path"]
        source = store._trash_folder(token) / path.name
        if (path.suffix.lower() not in _ATTACHMENTS or not _safe_child(path, store.root)
                or _unsafe(source) or not source.is_file()):
            raise ValueError("回收站条目不可用。")
        dest = path
        n = 2
        while dest.exists() or _unsafe(dest):
            dest = path.with_name(f"{path.stem} ({n}){path.suffix}")
            n += 1
        edit.move(source, dest)
        edit.result.changed.add(dest)
        return edit.result
