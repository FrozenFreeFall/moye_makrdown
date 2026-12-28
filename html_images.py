"""Render HTML pictures without letting QTextDocument resolve arbitrary URLs."""
from __future__ import annotations

from collections import OrderedDict
from html import escape
from ipaddress import ip_address
import os
from pathlib import Path
import re
from urllib.parse import quote, unquote

from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QObject, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QImageReader, QPainter, QPainterPath, QPen
from PySide6.QtNetwork import QHostInfo, QNetworkAccessManager, QNetworkProxy, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QMessageBox
from shiboken6 import isValid

from html_styles import styled_attrs


_LIMIT = QSize(2048, 3072)
_DOWNLOAD = 16 * 1024**2
_FORMATS = {"png", "jpg", "jpeg", "gif", "bmp", "webp"}


def _public(address):
    try:
        ip = ip_address(address)
    except ValueError:
        return False
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not getattr(ip, "is_site_local", False))


def _target(src, base):
    """Return a local filename or a validated HTTP(S) URL. Do not touch the file here."""
    src = src.strip()
    if not src or len(src) > 8192 or any(ord(c) < 32 for c in src):
        return None
    if re.match(r"https?://", src, re.I):
        url = QUrl(src, QUrl.StrictMode)
        host = url.host().rstrip(".").lower()
        if (not url.isValid() or not host or "@" in url.authority() or "%" in host
                or host.endswith((".local", ".localhost", ".internal", ".localdomain"))
                or host == "localhost" or url.port() not in (-1, 80, 443)):
            return None
        if ":" in host or re.fullmatch(r"[\d.]+", host):
            if not _public(host):
                return None
        elif "." not in host:
            return None
        return url.toString(QUrl.FullyEncoded | QUrl.RemoveFragment)
    name = unquote(re.split("[?#]", src, maxsplit=1)[0]).replace("\\", "/")
    if (not name or name.startswith("//") or any(ord(c) < 32 for c in name)
            or ":" in re.sub(r"^[a-zA-Z]:/", "", name)):
        return None
    try:
        # An unsaved buffer has no relative resource directory. Never silently
        # use Markleaf's installation directory as a document's base.
        path = Path(name)
        if base is None and not path.is_absolute():
            return None
        path = Path(os.path.abspath(path if base is None else base / path))
        if (path.suffix[1:].lower() not in _FORMATS or str(path).startswith(("//", "\\\\"))
                or (hasattr(os.path, "isreserved") and os.path.isreserved(path))):
            return None
        if os.name == "nt":
            from ctypes import windll
            if windll.kernel32.GetDriveTypeW(path.anchor) == 4:  # Mapped network share
                return None
        return path
    except (OSError, ValueError):
        return None


def _read_local(path):
    # Reject reparse points before walking into a junction to a different drive.
    from render import local_image
    try:
        for item in (*reversed(path.parents), path):
            if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
                return None
        return local_image(quote(path.name), path.parent, _LIMIT)
    except (ValueError, OSError):
        return None


def _decode(data):
    """Accept a bounded raster only. Never send SVG/HTML through a resource loader."""
    header = bytes(data.left(12))
    if not (header.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"BM"))
            or (header.startswith(b"RIFF") and header[8:] == b"WEBP")):
        return None
    buffer = QBuffer(data)
    buffer.open(QIODevice.ReadOnly)
    kind = QImageReader.imageFormat(buffer)
    if bytes(kind).decode("ascii", "ignore") not in _FORMATS:
        return None
    reader = QImageReader(buffer, kind)
    reader.setAutoDetectImageFormat(False)
    reader.setAutoTransform(True)
    size = reader.size()
    if size.isEmpty() or size.width() * size.height() > 40_000_000:
        return None
    reader.setScaledSize(size.boundedTo(size.scaled(_LIMIT, Qt.KeepAspectRatio)))
    image = reader.read()
    return None if image.isNull() else image


def _request(url, address):
    # Connect to the checked address, not a second DNS lookup. Keep TLS peer
    # validation and the HTTP virtual host bound to the original server name.
    pinned = QUrl(url)
    pinned.setHost(address)
    request = QNetworkRequest(pinned)
    request.setPeerVerifyName(url.host())
    request.setRawHeader(b"Host", url.authority(QUrl.FullyEncoded).encode("ascii"))
    request.setRawHeader(b"Accept-Encoding", b"identity")
    request.setTransferTimeout(15000)
    attr = QNetworkRequest.Attribute
    request.setAttribute(attr.Http2AllowedAttribute, False)
    request.setAttribute(attr.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy)
    for key in (attr.CookieLoadControlAttribute, attr.CookieSaveControlAttribute,
                attr.AuthenticationReuseAttribute):
        request.setAttribute(key, QNetworkRequest.Manual)
    return request


def _confirm(target, parent):
    question = QMessageBox(parent)
    question.setWindowTitle("加载图片")
    question.setIcon(QMessageBox.Question)
    question.setTextFormat(Qt.PlainText)
    question.setText("允许读取文稿目录外的图片？" if isinstance(target, Path)
                     else "允许连接到以下网址加载图片？")
    question.setInformativeText(f"{target}\n\n图片只缓存在内存中，导出时可随文稿一起保存。")
    question.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
    question.setDefaultButton(QMessageBox.No)
    question.button(QMessageBox.Yes).setText("加载")
    question.button(QMessageBox.No).setText("取消")
    return question.exec() == QMessageBox.Yes


class ImageStore(QObject):
    """Only explicit clicks can load external content, never rendering or export."""
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._targets = {}
        self._images = OrderedDict()
        self._loading = set()
        self._failed = set()

    def placeholder(self, target, alt):
        if target in self._loading:
            return f'<span class="missing">〔{alt} · 正在加载〕</span>'
        index = self._targets.setdefault(target, len(self._targets))
        label = "加载失败，点击重试" if target in self._failed else "点击加载图片"
        return f'<a href="markleaf-image:{index}">〔{alt} · {label}〕</a>'

    def activate(self, url, parent):
        if url.scheme() != "markleaf-image":
            return False
        index = url.path()
        if not re.fullmatch(r"[0-9]{1,8}", index) or int(index) >= len(self._targets):
            return True
        target = list(self._targets)[int(index)]
        if target in self._loading or target in self._images or not _confirm(target, parent):
            return True
        if isinstance(target, Path):
            self._finish(target, _read_local(target))
        else:
            self._loading.add(target)
            self.changed.emit()
            QHostInfo.lookupHost(QUrl(target).host(), lambda info: self._resolved(target, info))
        return True

    def _resolved(self, target, info):
        if not isValid(self):
            return  # The tab was closed or replaced while DNS was resolving.
        addresses = [a.toString() for a in info.addresses()]
        if not addresses or not all(_public(a) for a in addresses):
            self._finish(target, None)
            return
        address = next((a for a in addresses if ":" not in a), addresses[0])
        manager = QNetworkAccessManager(self)
        manager.setProxy(QNetworkProxy(QNetworkProxy.NoProxy))
        reply = manager.get(_request(QUrl(target), address))
        reply.setReadBufferSize(128 * 1024)
        timer = QTimer(reply, singleShot=True)
        timer.timeout.connect(reply.abort)
        timer.start(30000)
        data = QByteArray()

        def consume():
            data.append(reply.readAll())
            if data.size() > _DOWNLOAD and not reply.isFinished():
                reply.abort()

        def done():
            timer.stop()
            if not isValid(self):
                return  # The image dialog or tab was closed during the download.
            consume()
            ok = (reply.error() == QNetworkReply.NoError and data.size() <= _DOWNLOAD
                  and reply.attribute(QNetworkRequest.HttpStatusCodeAttribute) == 200)
            manager.deleteLater()
            self._finish(target, _decode(data) if ok else None)

        reply.readyRead.connect(consume)
        reply.finished.connect(done)

    def _finish(self, target, image):
        self._loading.discard(target)
        if image is None:
            self._failed.add(target)
        else:
            self._failed.discard(target)
            self._images[target] = image
            while sum(i.sizeInBytes() for i in self._images.values()) > 64 * 1024**2:
                self._images.popitem(last=False)
        self.changed.emit()


def _candidates(attrs, sources, width, dark):
    """Select a picture source for this viewport, keeping the original img as fallback."""
    for source in (*sources, attrs):
        mime = source.get("type", "").lower()
        if mime and mime not in {"image/" + ext for ext in _FORMATS}:
            continue
        media = source.get("media", "").lower().strip()
        if media and media not in ("all", "screen"):
            check = re.fullmatch(r"\(\s*(max|min)-width:\s*(\d{1,5})px\s*\)", media)
            if check:
                if (width > int(check[2]) if check[1] == "max" else width < int(check[2])):
                    continue
            elif not re.fullmatch(r"\(\s*prefers-color-scheme:\s*" + ("dark" if dark else "light") + r"\s*\)", media):
                continue
        options = []
        for src in source.get("srcset", "").split(",")[:32]:
            match = re.fullmatch(r"(\S+)(?:\s+(\d{1,5}(?:\.\d{1,3})?)(w|x))?", src.strip())
            if match:
                pixels = float(match[2] or 1) * (1 if match[3] == "w" else width)
                options.append((pixels < width, abs(width - pixels), match[1]))
        for _, _, url in sorted(options):
            yield url
        if source.get("src"):
            yield source["src"]


def _pixels(value, reference):
    match = re.fullmatch(r"([0-9.]+)(px|%)?", value or "")
    if match:
        return max(1, round(float(match[1]) * (reference / 100 if match[2] == "%" else 1)))


def _size(image, attrs, css, env):
    width = env["width"]
    height = env.get("height") or image.height()
    w = _pixels(attrs.get("width"), width)
    h = _pixels(attrs.get("height"), height)
    ratio = image.width() / image.height()
    w = w or (h * ratio if h else image.width())
    h = h or w / ratio
    max_w = min(width, _pixels(css.get("max-width"), width) or 4096)
    max_h = min(4096, _pixels(css.get("max-height"), height) or 4096)
    scale = min(1, max_w / w, max_h / h)
    return max(1, round(w * scale)), max(1, round(h * scale))


def _frame(image, w, h, css):
    """Qt ignores border-radius and object-fit on images. Paint them into the preview."""
    radius = _pixels(css.get("border-radius", "").split(" ")[0], min(w, h)) or 0
    border = css.get("border", "").split()
    thickness = next((_pixels(v, w) for v in border if v.endswith("px")), 0)
    fit = css.get("object-fit", "fill")
    if not (radius or thickness or fit in ("contain", "cover", "scale-down")):
        return image
    scale = min(2, 3072 / max(w, h))
    dest = QImage(max(1, round(w * scale)), max(1, round(h * scale)), QImage.Format_ARGB32_Premultiplied)
    dest.fill(Qt.transparent)
    with QPainter(dest) as painter:
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.scale(scale, scale)
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, w, h), radius, radius)
        painter.setClipPath(path)
        rect = QRectF(0, 0, w, h)
        if fit in ("cover", "contain", "scale-down"):
            ratio = (max if fit == "cover" else min)(w / image.width(), h / image.height())
            if fit == "scale-down":
                ratio = min(1, ratio)
            iw, ih = image.width() * ratio, image.height() * ratio
            rect = QRectF((w-iw)/2, (h-ih)/2, iw, ih)
        painter.drawImage(rect, image)
        if thickness and "none" not in border:
            color = next((QColor(v) for v in border if QColor.isValidColorName(v)), QColor("#808080"))
            painter.strokePath(path, QPen(color, 2 * thickness))
    return dest


def _embed(image, attrs, env):
    qt = env["qt"]
    # The Qt adapter resolves em/pt to pixels and gives inline CSS precedence.
    layout = styled_attrs("img", attrs, qt=True, size=env.get("size", 17))
    css = dict(x.split(":", 1) for x in layout.get("style", "").split(";") if x)
    w, h = _size(image, layout, css, env)
    center = layout.get("align") == "center" or "auto" in css.get("margin", "").split()
    if qt:
        image = _frame(image, w, h, css)
        out = layout
    else:
        out = styled_attrs("img", attrs, qt=False, size=env.get("size", 17))
        styles = dict(x.split(":", 1) for x in out.get("style", "").split(";") if x)
        for name in ("width", "height"):
            value = layout.get(name, "")
            if value.endswith("%") or (value and name == "height"):
                styles.setdefault(name, value if value.endswith("%") else value + "px")
        # Widths in a standalone document can shrink as the window changes.
        # Avoid fixing the computed pixel height when only a width was given.
        if "height" not in layout:
            styles.setdefault("height", "auto")
        if center:
            styles.update({"display": "block", "margin-left": "auto", "margin-right": "auto"})
        if styles:
            out["style"] = ";".join(f"{k}:{v}" for k, v in styles.items())
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    if not image.save(buf, "PNG"):
        return ""
    out.update(width=str(w), height=str(h), alt=attrs.get("alt", ""))
    attributes = " ".join(f'{k}="{escape(v)}"' for k, v in out.items())
    data = bytes(buf.data().toBase64()).decode("ascii")
    element = f'<img src="data:image/png;base64,{data}" {attributes} />'
    return f'<div align="center">{element}</div>' if center and qt else element


def image_html(attrs: dict[str, str], env: dict, sources=()) -> str:
    """Only raster data or escaped text ever reaches the document's image loader."""
    base = env.get("base")
    folder = Path(os.path.abspath(base)) if base else None
    ctx = env.get("html_context")
    store = ctx.images if ctx is not None else None
    external = None
    for src in _candidates(attrs, sources, env["width"], env.get("dark", False)):
        target = _target(src, folder)
        if target is None:
            continue
        if isinstance(target, Path) and folder is not None and target.is_relative_to(folder):
            image = _read_local(target)
        elif store is not None and target in store._images:
            image = store._images[target]
        else:
            external = external or target
            continue
        if image is not None:
            return _embed(image, attrs, env)
    alt = escape(attrs.get("alt") or "图片")
    if external is not None:
        if store and env["qt"] and env.get("interactive", True):
            return store.placeholder(external, alt)
        if isinstance(external, str) and not env["qt"]:
            return f'<a href="{escape(external)}">〔{alt} · 查看网络图片〕</a>'
    return f'<span class="missing">〔{alt} · 未加载〕</span>'
