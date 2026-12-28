"""Raster sizing, opt-in loading and isolated export of embedded HTML images."""
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QByteArray, QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QImage, QTextDocument
from PySide6.QtNetwork import QHostAddress, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication

from html_context import HtmlContext
from html_images import image_html


class Reply(QObject):
    readyRead = Signal()
    finished = Signal()

    def __init__(self, data, status):
        super().__init__()
        self.data = QByteArray(data)
        self.status = status
        self.aborted = False

    def setReadBufferSize(self, size):
        self.buffer_size = size

    def readAll(self):
        data, self.data = self.data, QByteArray()
        return data

    def isFinished(self):
        return self.aborted

    def abort(self):
        self.aborted = True
        self.finished.emit()

    def error(self):
        return QNetworkReply.OperationCanceledError if self.aborted else QNetworkReply.NoError

    def attribute(self, key):
        if key == QNetworkRequest.HttpStatusCodeAttribute:
            return self.status


class HtmlImageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name) / "文稿"
        self.root.mkdir()
        self.file = self.root / "LumaCut-Windows.png"
        pic = QImage(800, 400, QImage.Format_RGB32)
        pic.fill(Qt.green)
        self.assertTrue(pic.save(str(self.file)))
        self.context = HtmlContext()
        self.env = dict(base=self.root, width=800, qt=True, html_context=self.context)

    def render(self, src, sources=(), **attrs):
        return image_html(dict(src=src, **attrs), self.env, sources)

    def test_local_picture_tooltip_absolute_path_and_escaped_attributes(self):
        for src in (self.file.name, str(self.file)):
            html = self.render(src, width="650", title="软件界面", alt='截图"><script>',
                               onerror="malicious()", style="background:url(http://bad)")
            self.assertNotIn("<script", html)
            self.assertNotIn("onerror", html)
            self.assertNotIn("url(", html)
            self.assertIn('src="data:image/png;base64,', html)
            document = QTextDocument()
            document.setHtml(html)
            fmt = document.firstBlock().begin().fragment().charFormat().toImageFormat()
            self.assertEqual((fmt.width(), fmt.height(), fmt.toolTip()), (650, 325, "软件界面"))

    def test_size_style_alignment_and_rounded_corners(self):
        attrs = dict(width="750", height="20px", align="center",
                     style="width:60%;height:50%;object-fit:cover;border-radius:12px")
        html = self.render(self.file.name, **attrs)
        self.assertIn('align="center"', html)
        self.assertIn('width="480"', html)
        self.assertIn('height="200"', html)
        blob = re.search('base64,([^"]+)', html)[1]
        image = QImage.fromData(QByteArray.fromBase64(blob.encode("ascii")))
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertEqual(image.pixelColor(100, 100).alpha(), 255)
        self.env["qt"] = False
        html = self.render(self.file.name, **attrs)
        self.assertIn("width:60%;height:50%", html)
        self.assertIn("border-radius:12px", html)
        self.assertIn('width="200"', self.render(self.file.name, height="100px"))
        self.assertIn("width:60%;height:auto", self.render(self.file.name, width="60%"))

    def test_picture_media_srcset_and_fallback(self):
        small = self.root / "窄 屏.png"
        self.assertTrue(QImage(str(self.file)).scaled(200, 100).save(str(small)))
        sources = [dict(srcset="missing.png"), dict(type="image/webp", media="(max-width: 400px)",
                                                   srcset="窄%20屏.png 400w, LumaCut-Windows.png 800w")]
        self.assertIn('width="800"', self.render(self.file.name, sources))
        self.env["width"] = 400
        self.assertIn('width="200"', self.render(self.file.name, sources))
        self.assertIn("缺图", self.render("missing.png", alt="缺图"))

    def test_external_file_uses_per_document_explicit_permission(self):
        external = self.root.parent / "外部.png"
        external.write_bytes(self.file.read_bytes())
        with patch("html_images._read_local", side_effect=AssertionError("Unexpected file access")):
            html = self.render(str(external))
            url = QUrl(re.search('href="([^"]+)"', html)[1])
            with patch("html_images._confirm", return_value=False):
                self.assertTrue(self.context.activate(url, None))
            self.assertNotIn("data:image", self.render("../外部.png"))
        with patch("html_images._confirm", return_value=True):
            self.context.activate(url, None)
        self.env.update(qt=False, interactive=False)
        self.assertIn("data:image", self.render("../外部.png"))
        self.context.reset()
        self.assertNotIn("data:image", self.render(str(external)))

    def test_no_implicit_base_directory_and_no_rich_tooltip(self):
        html = self.render(self.file.name, title='<img src="file:///c:/bad.png">')
        doc = QTextDocument()
        doc.setHtml(html)
        self.assertNotIn("<", doc.firstBlock().begin().fragment().charFormat().toolTip())
        self.env["base"] = None
        with patch("html_images._read_local", side_effect=AssertionError("Implicit file read")):
            self.assertNotIn("markleaf-image", self.render(self.file.name))
            self.assertIn("markleaf-image", self.render(str(self.file)))
            self.assertIn("markleaf-image", self.render("https://example.com/example.png"))

    def test_blocked_targets_have_no_clickable_link(self):
        bad = (r"\\share\picture.png", "%2F%2Fserver%2Fimage.png", "file:///C:/x.png",
               "javascript:alert(1)", "data:image/svg+xml,example", "x.svg", "http://127.1/image",
               "https://[::1]/", "https://user@example.com/p", "https://192.168.1.5/photo")
        for src in bad:
            with self.subTest(src=src):
                html = self.render(src, alt="缺少图片")
                self.assertIn("缺少图片", html)
                self.assertNotIn("<a ", html)
                self.assertNotIn("<img ", html)

    def download(self, response, ip="93.184.215.14"):
        src = "https://example.com/图片.png"
        info = SimpleNamespace(addresses=lambda: [QHostAddress(ip)])
        with (patch("html_images._confirm", return_value=True),
              patch("html_images.QHostInfo.lookupHost") as lookup,
              patch("html_images.QNetworkAccessManager") as manager):
            manager.return_value.get.return_value = response
            url = QUrl(re.search('href="([^"]+)"', self.render(src))[1])
            lookup.assert_not_called()
            self.assertEqual(url.scheme(), "markleaf-image")
            self.assertTrue(self.context.activate(url, None))
            lookup.call_args.args[1](info)
            if not manager.called:
                return
            request = manager.return_value.get.call_args.args[0]
            self.assertEqual(request.url().host(), ip)
            self.assertEqual(request.peerVerifyName(), "example.com")
            self.assertEqual(bytes(request.rawHeader("Host")), b"example.com")
            policy = request.attribute(QNetworkRequest.RedirectPolicyAttribute)
            self.assertEqual(policy, QNetworkRequest.ManualRedirectPolicy)
            response.readyRead.emit()
            if not response.aborted:
                response.finished.emit()
            self.assertFalse(response.findChild(QTimer).isActive())
            return request

    def test_network_image_is_inert_until_clicked_and_embedded_after_load(self):
        changes = []
        self.context.changed.connect(lambda: changes.append(1))
        src = "https://example.com/图片.png"
        html = image_html(dict(src=src), dict(self.env, qt=False))
        self.assertIn('href="https://example.com/', html)
        self.assertNotIn("<img", html)
        self.assertIsNotNone(self.download(Reply(self.file.read_bytes(), 200)))
        self.assertGreaterEqual(len(changes), 2)
        for qt in (True, False):
            self.env["qt"] = qt
            self.assertIn("data:image/png;base64,", self.render(src))

    def test_rejected_dns_redirect_payload_and_size_limit(self):
        src = "https://example.com/图片.png"
        data = self.file.read_bytes()
        self.assertIsNone(self.download(Reply(data, 200), ip="10.0.0.1"))
        for response in (Reply(data, 302), Reply(b"<svg></svg>", 200)):
            self.download(response)
            self.assertNotIn("data:image", self.render(src))
        large = Reply(data, 200)
        with patch("html_images._DOWNLOAD", 128):
            self.download(large)
        self.assertTrue(large.aborted)
        self.assertNotIn("data:image", self.render(src))
