"""Per-document state for interactive HTML. No HTML-provided command is executed."""
from hashlib import sha256
from pathlib import Path
import re
from urllib.parse import unquote

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QMessageBox


AUDIO = {".mp3", ".m4a", ".aac", ".ogg", ".wav", ".flac", ".opus"}
VIDEO = {".mp4", ".m4v", ".webm", ".mov", ".ogv", ".mkv", ".avi"}


def web_url(value):
    if any(ord(ch) < 32 for ch in value) or "\\" in value:
        return False
    url = QUrl(value)
    return bool(url.isValid() and url.scheme() in ("http", "https") and url.host()
                and not url.userInfo())


def mail_url(value):
    return bool(re.fullmatch(r"mailto:[A-Za-z0-9_.+-]+@[A-Za-z0-9.-]+\.[a-zA-Z]{2,63}", value))


def local_media(src, base, tag):
    """Only explicit clicks can open a regular media file inside the document folder."""
    path = unquote(src).replace("\\", "/")
    if not base or str(base).startswith(("\\\\", "//")) or not path or ":" in path:
        return None
    if path.startswith("/") or ".." in path.split("/") or "\0" in path:
        return None
    try:
        target = (Path(base) / path).resolve()
        if (target.is_relative_to(Path(base).resolve()) and
                target.suffix.lower() in (AUDIO if tag == "audio" else VIDEO) and target.is_file()):
            return target
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def _key(text):
    return sha256(text.encode("utf-8", "replace")).hexdigest()[:24]


class HtmlContext(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._images = None
        self._expanded = {}
        self._media = {}

    @property
    def images(self):
        if self._images is None:
            from html_images import ImageStore
            self._images = ImageStore(self)
            self._images.changed.connect(self.changed)
        return self._images

    def reset(self):
        if self._images is not None:
            self._images.changed.disconnect(self.changed)
            self._images.deleteLater()
            self._images = None
        self._expanded.clear()
        self._media.clear()

    def disclosure(self, name, default):
        key = _key(name)
        return "markleaf-details:" + key, self._expanded.setdefault(key, default)

    def media(self, tag, src, base):
        key = _key(f"{tag}\n{base}\n{src}")
        self._media[key] = tag, src, base
        return "markleaf-media:" + key

    def activate(self, url, parent):
        scheme, key = url.scheme(), url.path()
        if scheme == "markleaf-details" and key in self._expanded:
            self._expanded[key] = not self._expanded[key]
            self.changed.emit()
        elif scheme == "markleaf-media" and key in self._media:
            tag, src, base = self._media[key]
            if web_url(src):
                target = QUrl(src)
            elif path := local_media(src, base, tag):
                target = QUrl.fromLocalFile(str(path))
            else:
                QMessageBox.information(parent, "无法播放", "请检查文稿目录中的媒体文件是否存在。")
                return True
            if not QDesktopServices.openUrl(target):
                QMessageBox.information(parent, "无法播放", "请检查系统是否已安装对应的播放器。")
        elif scheme == "markleaf-image" and self._images is not None:
            return self._images.activate(url, parent)
        elif web_url(url.toString()) or mail_url(url.toString()):
            QDesktopServices.openUrl(url)
        else:
            return False
        return True
