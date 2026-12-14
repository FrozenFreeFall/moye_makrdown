"""Markdown 文档读写。内存中的正文统一使用 LF，磁盘格式由 Document 记录。"""

from __future__ import annotations

import codecs
from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile


class ExternalChangeError(OSError):
    """保存时发现原文件已被修改或删除。"""


# UTF-32 LE 的前两个字节与 UTF-16 LE 相同，先匹配较长的标记。
_BOMS = {
    "utf-32-le": codecs.BOM_UTF32_LE,
    "utf-32-be": codecs.BOM_UTF32_BE,
    "utf-16-le": codecs.BOM_UTF16_LE,
    "utf-16-be": codecs.BOM_UTF16_BE,
    "utf-8-sig": codecs.BOM_UTF8,
}
_NEWLINES = ("\r\n", "\n", "\r")


def _decode(data: bytes) -> tuple[str, str]:
    for encoding, bom in _BOMS.items():
        if data.startswith(bom):
            if encoding == "utf-8-sig":
                return data.decode(encoding), encoding
            return data[len(bom):].decode(encoding), encoding
    try:
        return data.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return data.decode("gb18030"), "gb18030"


def _normalize(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def atomic_write(path: Path, data: bytes) -> None:
    """在同一目录写完再替换目标，失败时保留原文件。"""
    target = Path(path).resolve()
    stream = NamedTemporaryFile(dir=target.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:  # Windows 上必须在替换前关闭文件。
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if os.name == "posix" and target.exists():
            temporary.chmod(target.stat().st_mode & 0o777)
        os.replace(temporary, target)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


@dataclass
class Document:
    text: str = ""
    path: Path | None = None
    encoding: str = "utf-8"
    newline: str = "\n"
    _digest: str | None = field(default=None, repr=False)

    @classmethod
    def load(cls, path: Path) -> Document:
        path = Path(path).resolve()
        data = path.read_bytes()
        raw, encoding = _decode(data)
        if "\x00" in raw or re.search(r"[\x01-\x08\x0e-\x1f]{3}", raw):
            raise ValueError("此文件可能是二进制文件，无法作为 Markdown 文本打开。")
        crlf = raw.count("\r\n")
        counts = (crlf, raw.count("\n") - crlf, raw.count("\r") - crlf)
        newline = _NEWLINES[counts.index(max(counts))] if any(counts) else "\n"
        return cls(_normalize(raw), path, encoding, newline, hashlib.sha256(data).hexdigest())

    def save(self, path: Path, text: str, *, force: bool = False) -> None:
        """覆盖原文档时检查内容指纹，另存为时改用不带 BOM 的 UTF-8。"""
        target = Path(path).resolve()
        original = target == self.path
        encoding = self.encoding if original else "utf-8"
        text = _normalize(text)
        data = text.replace("\n", self.newline).encode(encoding)
        if encoding in _BOMS and encoding != "utf-8-sig":
            data = _BOMS[encoding] + data
        if original and self._digest and not force:
            try:
                current = hashlib.sha256(target.read_bytes()).hexdigest()
            except FileNotFoundError as exc:
                raise ExternalChangeError("原文件已被删除或移动。") from exc
            if current != self._digest:
                raise ExternalChangeError("原文件已被其他程序修改。")
            if text == self.text:  # 保留未编辑文件的混合换行等原始字节。
                return
        atomic_write(target, data)
        self.path = target
        self.text = text
        self.encoding = encoding
        self._digest = hashlib.sha256(data).hexdigest()


def write_draft(path: Path, doc: Document, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = {
        "version": 1,
        "path": str(doc.path) if doc.path else None,
        "encoding": doc.encoding,
        "newline": doc.newline,
        "digest": doc._digest,
        "baseline": doc.text,
        "text": text,
    }
    atomic_write(path, json.dumps(draft, ensure_ascii=False).encode("utf-8"))


def read_draft(path: Path) -> tuple[Document, str]:
    """恢复时保留打开文件时的指纹，以便发现程序退出期间的外部修改。"""
    draft = json.loads(Path(path).read_text(encoding="utf-8"))
    if not (
        isinstance(draft, dict)
        and draft.get("version") == 1
        and isinstance(draft.get("text"), str)
        and isinstance(draft.get("baseline"), str)
        and draft.get("encoding") in (*_BOMS, "utf-8", "gb18030")
        and draft.get("newline") in _NEWLINES
        and "path" in draft and "digest" in draft
    ):
        raise ValueError("草稿格式不正确。")
    source, digest = draft["path"], draft["digest"]
    if source is not None or digest is not None:
        if not (isinstance(source, str) and Path(source).is_absolute()
                and isinstance(digest, str) and re.fullmatch("[a-f0-9]{64}", digest)):
            raise ValueError("草稿的原文件信息不完整。")
    doc = Document(draft["baseline"], Path(source) if source else None,
                   draft["encoding"], draft["newline"], digest)
    return doc, draft["text"]
