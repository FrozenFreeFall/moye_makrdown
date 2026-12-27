"""本地知识库。A.md 与 A/ 共同表示一页，A/ 内是它的子页面及附件。"""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field
from datetime import datetime
import json
from pathlib import Path
import re
import shutil
import stat
from uuid import uuid4

from PySide6.QtCore import QLockFile

from page_links import rewrite_links
from storage import Document, atomic_write


EXTENSIONS = (".md", ".markdown", ".mdown")
_IGNORED = {"venv", "virtualenv", "__pycache__", "node_modules", "$recycle.bin",
            "system volume information", "thumbs.db", "desktop.ini"}
_IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".svg", ".avif", ".tif", ".tiff"}
_ATTACHMENTS = _IMAGES | {".pdf", ".txt", ".zip", ".docx", ".xlsx", ".pptx", ".mp3", ".mp4"}


@dataclass
class Change:
    paths: list[Path] = field(default_factory=list)
    moved: dict[Path, Path] = field(default_factory=dict)
    deleted: set[Path] = field(default_factory=set)
    changed: set[Path] = field(default_factory=set)

    @property
    def path(self):
        return self.paths[0] if self.paths else None


@dataclass
class TrashItem:
    id: str
    path: Path
    deleted_at: str


def _ignored(name):
    return (name.startswith((".", "~")) or name.casefold() in _IGNORED or
            name.lower().endswith(("~", ".tmp", ".swp", ".bak")))


def _unsafe(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return bool(stat.S_ISLNK(info.st_mode) or
                getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _visible(path):
    if _ignored(path.name):
        return False
    try:
        info = path.lstat()
    except FileNotFoundError:
        return True
    mask = stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & mask:
        return False
    if stat.S_ISDIR(info.st_mode):
        return not (path / "pyvenv.cfg").is_file()
    return stat.S_ISREG(info.st_mode)


def _safe_child(path, root):
    if not path.is_relative_to(root):
        return False
    for part in path.relative_to(root).parts:
        root = root / part
        if part in (".", "..") or ":" in part or not _visible(root):
            return False
    return True


def _page(path):
    return path.suffix.lower() in EXTENSIONS and path.is_file()


def _walk(path, *, moving=False):
    """Only recurse into ordinary visible directories. Keep non-Markdown files for moves."""
    yield path
    if path.is_dir():
        for child in path.iterdir():
            if _visible(child):
                yield from _walk(child, moving=moving)
            elif moving and (child.name.casefold() in (".git", ".moye")
                             or _unsafe(child) or child.is_dir()):
                # A directory rename would move ignored descendants as well. Do not
                # descend into another project, a junction or a hidden directory.
                raise ValueError(f"目录中包含独立项目、隐藏目录或链接，不能整体移动：{child}")


def _owner(folder):
    for ext in EXTENSIONS:
        page = folder.with_name(folder.name + ext)
        if page.is_file() and _visible(page):
            return page
    return None


def _peers(path):
    """A selected document includes its associated directory, if any."""
    yield path
    if _page(path):
        folder = path.with_suffix("")
        if _visible(folder) and folder.is_dir() and _owner(folder) in (None, path):
            yield folder


def _title(name, page=True):
    if not isinstance(name, str):
        raise ValueError("请输入页面名称。")
    name = name.strip()
    if page and Path(name).suffix.lower() in EXTENSIONS:
        name = name[:-len(Path(name).suffix)]
    if (not name or _ignored(name) or name.endswith((".", " ")) or
            re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or
            re.match(r"^(?:con|prn|aux|nul|com[1-9¹²³]|lpt[1-9¹²³]) *(?:\.|$)", name, re.I)):
        raise ValueError("请使用有效名称，不能包含路径、系统保留名或特殊字符。")
    return name


class _Edit:
    """Journal the inverse of each write until the atomic metadata update succeeds."""
    def __init__(self, undo, cleanup, state):
        self.undo = undo
        self.cleanup = cleanup
        self.state = state
        self.result = Change()

    def mkdir(self, folder):
        if not folder.exists():
            self.mkdir(folder.parent)
            folder.mkdir()
            self.undo.callback(folder.rmdir)

    def create(self, target, source=None, data=b""):
        self.mkdir(target.parent)
        with target.open("xb") as stream:
            self.undo.callback(target.unlink, missing_ok=True)
            if source is None:
                stream.write(data)
            else:
                with source.open("rb") as src:
                    shutil.copyfileobj(src, stream)
        self.result.changed.add(target)

    def move(self, src, dst):
        self.mkdir(dst.parent)
        if src == dst and str(src) != str(dst):  # Case-only rename on Windows.
            temp = src.with_name(".moye-" + uuid4().hex)
            self.move(src, temp)
            self.move(temp, dst)
            return
        if dst.exists() or _unsafe(dst):
            raise FileExistsError(f"目标位置已存在「{dst.name}」。")
        src.rename(dst)
        self.undo.callback(dst.rename, src)

    def update_links(self, doc, text):
        # Keep a byte-for-byte rollback copy, even when a later write fills the disk.
        path = doc.path
        backup = path.with_name(".moye-" + uuid4().hex + ".tmp")
        with ExitStack() as failed:
            with backup.open("xb") as stream:
                failed.callback(backup.unlink, missing_ok=True)
                with path.open("rb") as old:
                    shutil.copyfileobj(old, stream)
            doc.save(path, text)
            failed.pop_all()
        self.cleanup.callback(backup.unlink, missing_ok=True)
        self.undo.callback(backup.replace, path)
        self.result.changed.add(path)


class PageStore:
    def __init__(self, root):
        self.root = Path(root).resolve(strict=True)
        if not self.root.is_dir():
            raise NotADirectoryError(str(root))
        self.private = self.root / ".moye"
        self.meta = self.private / "pages.json"
        self._cache = self._stamp = None

    def _state(self):
        if _unsafe(self.private) or _unsafe(self.meta):
            raise ValueError("知识库数据目录不能使用链接。")
        if not self.meta.exists():
            return {"order": {}, "favorites": [], "trash": {}}
        info = self.meta.stat()
        stamp = info.st_mtime_ns, info.st_size, info.st_ino
        if stamp != self._stamp:
            data = json.loads(self.meta.read_text(encoding="utf-8"))
            if not (isinstance(data, dict) and isinstance(data.get("order"), dict) and
                    isinstance(data.get("favorites"), list) and isinstance(data.get("trash"), dict)
                    and all(isinstance(x, int) for x in data["order"].values())
                    and all(isinstance(x, str) for x in data["favorites"])):
                raise ValueError("知识库元数据损坏，已停止操作。")
            for key, entry in data["trash"].items():
                if not (re.fullmatch("[0-9a-f]{32}", key) and isinstance(entry, dict)
                        and isinstance(entry.get("path"), str) and isinstance(entry.get("deleted_at"), str)
                        and isinstance(entry.get("favorites"), list) and isinstance(entry.get("order"), dict)
                        and all(isinstance(pos, int) for pos in entry["order"].values())):
                    raise ValueError("回收站记录损坏，已停止操作。")
            self._cache, self._stamp = data, stamp
        return self._cache

    @contextmanager
    def _edit(self):
        lock_path = self.private / "pages.lock"
        if _unsafe(self.private) or _unsafe(lock_path):
            raise ValueError("知识库数据目录不能使用链接。")
        self.private.mkdir(exist_ok=True)
        lock = QLockFile(str(lock_path))
        if not lock.tryLock(1000):
            raise OSError("另一窗口正在更新知识库，或知识库不可写。请稍后再试。")
        try:
            state = self._state()
            with ExitStack() as cleanup, ExitStack() as undo:
                edit = _Edit(undo, cleanup, state)
                yield edit
                atomic_write(self.meta, json.dumps(state, ensure_ascii=False, indent=2).encode())
                undo.pop_all()
        finally:
            self._stamp = None
            lock.unlock()

    def _key(self, path):
        return path.relative_to(self.root).as_posix()

    def _node(self, path, *, root=False):
        path = self.root / path
        if path == self.root and root:
            return path
        if (path == self.root or not _safe_child(path, self.root) or
                not (path.is_dir() or _page(path))):
            raise ValueError(f"不是当前知识库中的有效页面或目录：{path}")
        return path

    def _folder(self, parent):
        if parent is None:
            return self.root
        node = self._node(parent, root=True)
        if node.is_dir():
            return node
        folder = node.with_suffix("")
        if not _visible(folder) or (folder.exists() and not folder.is_dir()):
            raise ValueError("同名目录不可用。")
        if _owner(folder) not in (None, node):
            raise ValueError("存在不同扩展名的同名页面，请先区分页面名称。")
        return folder

    def parent(self, path):
        folder = self._node(path, root=True).parent
        if folder == self.root or not folder.is_relative_to(self.root):
            return None
        return _owner(folder) or folder

    def children(self, parent=None):
        folder = self._folder(parent)
        if not folder.exists():
            return []
        items = [x for x in folder.iterdir() if _visible(x)]
        pages = [x for x in items if _page(x)]
        attached = {p.with_suffix("") for p in pages}
        items = pages + [x for x in items if x.is_dir() and x not in attached]
        order = self._state()["order"]
        return sorted(items, key=lambda p: (order.get(self._key(p), 1 << 60), p.name.casefold()))

    def search(self, text):
        needle = text.strip().casefold()
        if not needle:
            return []
        result = []
        for path in _walk(self.root):
            if path == self.root:
                continue
            if path.is_dir():
                if needle in path.name.casefold() and _owner(path) is None:
                    result.append(path)
            elif _page(path):
                if needle in path.stem.casefold():
                    result.append(path)
                    continue
                try:
                    if needle in Document.load(path).text.casefold():
                        result.append(path)
                except (ValueError, OSError):
                    continue
        return sorted(result, key=lambda p: self._key(p).casefold())

    def favorites(self):
        items = []
        for key in self._state()["favorites"]:
            try:
                items.append(self._node(key))
            except (ValueError, OSError):
                continue
        return items

    def is_favorite(self, path):
        return self._key(self.root / path) in self._state()["favorites"]

    def toggle_favorite(self, path):
        with self._edit() as edit:
            key = self._key(self._node(path))
            favorites = edit.state["favorites"]
            if key in favorites:
                favorites.remove(key)
                return False
            favorites.append(key)
            return True

    @staticmethod
    def _available(folder, name, suffix, *, unique=False, exclude=None, reserved=()):
        n = 1
        while True:
            title = name if n == 1 else f"{name} ({n})"
            base = folder / title
            choices = [base] + [folder / (title + ext) for ext in EXTENSIONS]
            if base not in reserved and all(
                    p in (exclude or ()) or (not p.exists() and not _unsafe(p)) for p in choices):
                return folder / (title + suffix)
            if not unique:
                raise FileExistsError(f"此位置已存在「{title}」，请更换名称。")
            n += 1

    def create(self, name, parent=None):
        title = _title(name)
        with self._edit() as edit:
            path = self._available(self._folder(parent), title, ".md")
            edit.create(path, data=f"# {title}\n\n".encode())
            edit.result.paths.append(path)
            return edit.result

    @staticmethod
    def _subtree(path, target, *, moving=False):
        """Map both the page and its directory, including every visible descendant."""
        if moving and _page(path):
            folder = path.with_suffix("")
            if _unsafe(folder) or (folder.is_dir() and not _visible(folder)):
                raise ValueError(f"同名目录是隐藏目录或链接，不能整体移动：{folder}")
        for source in _peers(path):
            dest = target if source == path else target.with_suffix("")
            for child in _walk(source, moving=moving):
                yield child, dest / child.relative_to(source)

    def _relocate(self, edit, path, target):
        if str(path) == str(target):
            return
        mapping = dict(self._subtree(path, target, moving=True))
        for source in list(_peers(path)):
            edit.move(source, mapping[source])
        result = edit.result
        result.moved.update(mapping)
        result.changed.update(p for p in mapping.values() if p.is_file())
        keys = {self._key(k): self._key(v) for k, v in mapping.items()}
        order = edit.state["order"]
        edit.state["order"] = {keys.get(k, k): v for k, v in order.items()}
        if path.parent != target.parent:
            edit.state["order"].pop(self._key(target), None)
        edit.state["favorites"] = [keys.get(k, k) for k in edit.state["favorites"]]
        self._links(edit, mapping, backlinks=True)

    def rename(self, path, name):
        with self._edit() as edit:
            src = self._node(path)
            title = _title(name, _page(src))
            target = self._available(src.parent, title, src.suffix if _page(src) else "",
                                     exclude=list(_peers(src)))
            self._relocate(edit, src, target)
            edit.result.paths.append(target)
            return edit.result

    def move(self, path, parent=None, index=None):
        """Index is the final zero-based position after removing the source row."""
        with self._edit() as edit:
            src = self._node(path)
            folder = self._folder(parent)
            if folder.is_relative_to(src if src.is_dir() else src.with_suffix("")):
                raise ValueError("不能将页面移到自己或自己的子页面中。")
            target = src
            if folder != src.parent:
                target = self._available(folder, src.stem if _page(src) else src.name,
                                         src.suffix if _page(src) else "")
                self._relocate(edit, src, target)
            if index is not None:
                items = [p for p in self.children(parent) if p != target]
                items.insert(max(0, index), target)
                edit.state["order"].update({self._key(p): i for i, p in enumerate(items)})
            edit.result.paths.append(target)
            return edit.result

    def copy(self, path, parent=None):
        src = self._node(path)
        folder = self._folder(parent) if parent is not None else src.parent
        return self._duplicate([src], folder, copying=True)

    def import_paths(self, paths, parent=None):
        sources = {}
        covered, paired = set(), set()
        for item in paths:
            path = Path(item).absolute()
            if (not _visible(path) or not (path.is_dir() or _page(path)) or
                    any(_unsafe(p) or p.name.lower() in (".moye", ".git") for p in path.parents)):
                raise ValueError(f"请选取普通 Markdown 文件或目录：{path}")
            path = path.resolve(strict=True)
            sources[path] = None
            if path.is_dir():
                covered.add(path)
            else:
                paired.update(p for p in _peers(path) if p != path)
        # Selecting both a page and its folder should create exactly one subtree.
        covered.update(paired)
        roots = [p for p in sources if p not in paired and covered.isdisjoint(p.parents)]
        return self._duplicate(roots, self._folder(parent), copying=False)

    def _duplicate(self, roots, folder, copying):
        with self._edit() as edit:
            mapping, reserved, allowed = {}, set(), {}
            for src in roots:
                page = _page(src)
                if folder.is_relative_to(src.with_suffix("") if page else src):
                    raise ValueError("不能将目录导入或复制到其自身之中。")
                title = _title(src.stem if page else src.name, False)
                if copying and folder == src.parent:
                    title += " - 副本"
                target = self._available(folder, title, src.suffix if page else "",
                                         unique=True, reserved=reserved)
                reserved.add(target.with_suffix("") if page else target)
                edit.result.paths.append(target)
                for source, dest in self._subtree(src, target):
                    if not copying and not (source.is_dir() or _page(source)):
                        continue
                    mapping[source] = dest
                    if _page(source):
                        allowed[source] = self.root if copying else (src.parent if page else src)
            if not roots or (not copying and not allowed):
                raise ValueError("所选内容中没有可导入的 Markdown 页面。")
            for src, dst in mapping.items():
                if src.is_dir():
                    edit.mkdir(dst)
                else:
                    edit.create(dst, source=src)
            self._links(edit, mapping, allowed=allowed)
            return edit.result

    def _links(self, edit, mapping, *, backlinks=False, allowed=None):
        """Rewrite internal links and copy referenced assets that would become unreachable."""
        origins = {dst: src for src, dst in mapping.items() if _page(dst)}
        pages = _walk(self.root) if backlinks else origins
        copied = {}
        for new in pages:
            if not _page(new):
                continue
            old = origins.get(new, new)
            try:
                doc = Document.load(new)
            except (ValueError, PermissionError):
                # A binary/unreadable file with a Markdown suffix isn't safe to edit.
                continue

            def resolve(target):
                dest = mapping.get(target, target)
                if old == new and target not in mapping:
                    return None
                if target in mapping and not dest.is_relative_to(self.root):
                    return None
                origin = allowed[old] if allowed else self.root
                if target not in mapping and not _safe_child(target, origin):
                    return None
                ext = dest.suffix.lower()
                if not dest.is_relative_to(self.root):
                    if ext not in _ATTACHMENTS:
                        return None
                elif ext not in _IMAGES or dest.is_relative_to(new.parent):
                    return dest
                if not dest.is_file():
                    return None
                key = (new.parent, dest)
                if key not in copied:
                    # Keep imported subpaths when possible, otherwise use local assets/.
                    local = (target.relative_to(old.parent) if target not in mapping
                             and target.is_relative_to(old.parent)
                             else Path("assets") / target.name)
                    out = new.parent / local
                    if not _safe_child(out, self.root):
                        raise ValueError("附件路径不可用，已取消操作。")
                    n = 2
                    while out.exists():
                        out = out.with_name(f"{target.stem} ({n}){target.suffix}")
                        n += 1
                    edit.create(out, source=dest)
                    copied[key] = out
                return copied[key]

            text = rewrite_links(doc.text, old, new, resolve)
            if text != doc.text:
                edit.update_links(doc, text)

    def delete(self, path):
        with self._edit() as edit:
            src = self._node(path)
            trash_id = uuid4().hex
            folder = self._trash_folder(trash_id)
            keys = set()
            for item, _ in self._subtree(src, folder / src.name, moving=True):
                keys.add(self._key(item))
                if item.is_file():
                    edit.result.deleted.add(item)
            for item in list(_peers(src)):
                edit.move(item, folder / item.name)
            order = edit.state["order"]
            favorites = edit.state["favorites"]
            edit.state["trash"][trash_id] = {
                "path": self._key(src),
                "deleted_at": datetime.now().isoformat(timespec="seconds"),
                "order": {k: order.pop(k) for k in keys if k in order},
                "favorites": [k for k in favorites if k in keys],
            }
            edit.state["favorites"] = [k for k in favorites if k not in keys]
            return edit.result

    def _trash_folder(self, trash_id):
        if not isinstance(trash_id, str) or not re.fullmatch("[0-9a-f]{32}", trash_id):
            raise ValueError("回收站记录无效。")
        folder = self.private / "trash" / trash_id
        if _unsafe(folder.parent) or _unsafe(folder):
            raise ValueError("回收站路径不能使用链接。")
        return folder

    def trash_items(self):
        result = []
        for key, value in self._state()["trash"].items():
            self._trash_folder(key)
            path = self.root / value["path"]
            if path == self.root or not _safe_child(path, self.root):
                raise ValueError("回收站记录无效。")
            result.append(TrashItem(key, path, value["deleted_at"]))
        return result[::-1]

    def restore(self, trash_id):
        if self._state()["trash"].get(trash_id, {}).get("asset") is True:
            # The returned change has no page to open, only a restored attachment.
            from knowledge_io import restore_asset
            return restore_asset(self, trash_id)
        with self._edit() as edit:
            folder = self._trash_folder(trash_id)
            record = edit.state["trash"].pop(trash_id, None)
            if record is None:
                raise ValueError("该页面已不在回收站中。")
            path = self.root / record["path"]
            if path == self.root or not _safe_child(path, self.root):
                raise ValueError("回收站记录无效。")
            src = folder / path.name
            if not _visible(src) or not (src.is_dir() or _page(src)):
                raise ValueError("找不到回收站中的页面。")
            target = self._available(path.parent, path.stem if _page(src) else path.name,
                                     path.suffix if _page(src) else "", unique=True)
            mapping = {path.parent / p.relative_to(folder): dst
                       for p, dst in self._subtree(src, target)}
            for item in list(_peers(src)):
                edit.move(item, mapping[path.parent / item.name])
            for old, new in mapping.items():
                original, current = self._key(old), self._key(new)
                if original in record["favorites"]:
                    edit.state["favorites"].append(current)
                if original in record["order"]:
                    edit.state["order"][current] = record["order"][original]
                if new.is_file():
                    edit.result.changed.add(new)
            if path != target:
                self._links(edit, mapping)
            edit.result.paths.append(target)
        try:
            folder.rmdir()
        except OSError:
            pass
        return edit.result

