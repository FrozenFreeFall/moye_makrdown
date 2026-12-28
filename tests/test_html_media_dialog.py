"""Round-trip insertions through the same parser used by Markleaf's live previews."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from html_markup import _attrs, _children
from html_media_dialog import MediaDialog
from html_styles import parse_style


class HtmlMediaDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.file = self.base / "界面 #1.png"
        image = QImage(160, 80, QImage.Format_RGB32)
        image.fill(Qt.red)
        self.assertTrue(image.save(str(self.file)))

    def dialog(self, kind="img", **kwargs):
        dialog = MediaDialog(None, kind, base=self.base, **kwargs)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def test_image_picker_relative_path_preview_and_aspect(self):
        dialog = self.dialog(text="软件界面")
        self.assertFalse(dialog.ok.isEnabled())
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.file), "")):
            dialog._browse(dialog.src)
        self.assertEqual(dialog.src.text(), "界面 %231.png")
        width, height = dialog.dimensions.values()
        width.setCurrentText("650px")
        self.assertEqual(_attrs(dialog.markup())["width"], "650")
        height.setCurrentText("25%")
        self.assertNotIn("width", _attrs(dialog.markup()))
        dialog.lock.setChecked(False)
        width.setCurrentText("60%")
        dialog.align.setCurrentText("居中")
        dialog.border.setCurrentText("绿色线")
        dialog.radius.setCurrentText("8px")
        attrs = _attrs(dialog.markup())
        self.assertEqual((attrs["align"], attrs["alt"]), ("center", "软件界面"))
        self.assertEqual((attrs["width"], attrs["height"]), ("60%", "25%"))
        self.assertIn("border:2px solid #16786c", attrs["style"])
        self.assertIn("border-radius:8px", attrs["style"])
        dialog.lock.setChecked(True)
        self.assertNotIn("height", _attrs(dialog.markup()))
        dialog._preview()
        self.assertIn("data:image/png", dialog.preview.toHtml())
        dialog.ok.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)

    def test_edit_image_keeps_unrelated_safe_attributes_and_updates_css(self):
        source = {"src": "a.png", "alt": '截图 "示例"', "align": "right", "id": "photo",
                  "class": "cover", "loading": "lazy", "border": "8", "onerror": "run()",
                  "style": "width:90%;margin:1em;object-fit:cover;background:url(bad)"}
        dialog = self.dialog(attrs=source)
        dialog.title.setText('A & "B"><script>')
        dialog.dimensions["width"].setCurrentText("320px")
        html = dialog.markup()
        attrs = _attrs(html)
        for attr in ("src", "alt", "align", "id", "class", "loading", "border"):
            self.assertEqual(attrs[attr], source[attr])
        self.assertEqual(parse_style(attrs["style"]), {"width": "320px", "margin": "1em", "object-fit": "cover"})
        self.assertEqual(attrs["title"], 'A & "B"><script>')
        self.assertNotIn("onerror", html)
        self.assertNotIn("<script", html)
        self.assertNotIn("url(", html)

    def test_picture_and_figure(self):
        dialog = self.dialog("picture", text="fallback.png")
        self.assertFalse(dialog.ok.isEnabled())
        dialog.alternate.setText("窄 屏.png")
        source = next(_children(dialog.markup(), "source"))
        self.assertEqual(source, {"media": "(max-width: 600px)", "srcset": "窄%20屏.png"})
        self.assertEqual(next(_children(dialog.markup(), "img"))["src"], "fallback.png")
        edit = self.dialog("source", attrs=source)
        self.assertEqual(_attrs(edit.markup()), source)
        edit.src.setText("small.png 1x, large.png 2x")
        self.assertEqual(_attrs(edit.markup())["srcset"], "small.png 1x, large.png 2x")
        edit.src.setText("small.png 1x, javascript:bad.png 2x")
        self.assertFalse(edit.ok.isEnabled())
        figure = self.dialog("figure", text="插图 <script>")
        figure.src.setText("figure.png")
        self.assertIn("<figcaption>插图 &lt;script&gt;</figcaption>", figure.markup())

    def test_unsafe_image_sources_and_invalid_sizes_cannot_be_applied(self):
        dialog = self.dialog()
        for src in ("javascript:a.png", "file:///C:/x.png", "//share/a.png", "x.svg", "https://127.0.0.1/p"):
            dialog.src.setText(src)
            dialog.accept()
            self.assertFalse(dialog.ok.isEnabled(), src)
            self.assertEqual(dialog.markup(), "")
            self.assertNotEqual(dialog.result(), QDialog.Accepted)
        dialog.src.setText("https://example.com/x.png?a=1&b=2")
        with patch("html_images.QHostInfo.lookupHost") as lookup:
            dialog._preview()
            self.assertIn("点击加载图片", dialog.preview.toPlainText())
            lookup.assert_not_called()
        self.assertIn("?a=1&amp;b=2", dialog.markup())
        for size in ("110%", "0", "4097px", '1" onload="x'):
            dialog.dimensions["width"].setCurrentText(size)
            self.assertFalse(dialog.ok.isEnabled(), size)
        dialog.dimensions["width"].setCurrentText("")
        dialog.radius.setCurrentText("8px;color:red")
        self.assertFalse(dialog.ok.isEnabled())

    def test_media_controls_and_source_use_playable_paths(self):
        for tag, name in (("video", "demo.mp4"), ("audio", "demo.mp3")):
            (self.base / name).write_bytes(b"test")
            dialog = self.dialog(tag, text="介绍")
            for bad in ("../" + name, "foo.exe", "javascript:alert(1)"):
                dialog.src.setText(bad)
                self.assertFalse(dialog.ok.isEnabled())
            dialog.src.setText(name)
            self.assertIn(f"<{tag} controls", dialog.markup())
            self.assertNotIn("autoplay", dialog.markup())
            with patch("html_context.QDesktopServices.openUrl") as launch:
                dialog._preview()
                self.assertIn("播放介绍", dialog.preview.toPlainText())
                launch.assert_not_called()
        source = self.dialog("source", text="https://example.com/clip.webm")
        source.mime.setCurrentText("video/webm")
        self.assertEqual(_attrs(source.markup()), {"src": "https://example.com/clip.webm", "type": "video/webm"})
