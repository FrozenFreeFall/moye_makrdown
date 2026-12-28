import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication, QColorDialog, QDialog

from html_style_dialog import StyleDialog
from html_styles import parse_style


class StyleDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, styles=None, section="全部"):
        dialog = StyleDialog(None, styles or {}, section)
        dialog.open()
        self.app.processEvents()
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        return dialog

    def test_edited_property_and_preview_keep_other_values(self):
        styles = {"font-family": "'Microsoft YaHei'", "color": "red", "border": "2px solid #ccc",
                  "text-decoration": "overline underline", "margin": "1em auto"}
        dialog = self.dialog(styles, "font-size")
        self.assertIs(dialog.focusWidget(), dialog.fields["font-size"])
        dialog.fields["font-size"].setEditText("20")
        weight = dialog.fields["font-weight"]
        weight.setCurrentIndex(weight.findData("bold"))
        expected = styles | {"font-size": "20px", "font-weight": "bold"}
        self.assertEqual(dialog.styles(), expected)
        self.assertEqual(parse_style(dialog.code.toPlainText()), expected)
        fmt = dialog.preview.document().find("Markleaf").charFormat()
        self.assertEqual(fmt.foreground().color().name(), "#ff0000")
        self.assertEqual(fmt.font().pixelSize(), 20)
        self.assertTrue(fmt.font().bold())
        dialog.ok.click()
        self.assertEqual(dialog.result(), QDialog.Accepted)
        self.assertNotIn("font-size", styles)

    def test_sections_dimensions_and_clear(self):
        dialog = self.dialog({"width": "60%", "object-fit": "cover"}, "尺寸")
        self.assertEqual(dialog.tabs.tabText(dialog.tabs.currentIndex()), "尺寸")
        self.assertEqual(dialog.fields["object-fit"].currentData(), "cover")
        self.assertIn("\ufffc", dialog.preview.toPlainText())
        dialog.fields["max-width"].setEditText("400")
        dialog.fields["padding-top"].setEditText("4px")
        dialog.fields["width"].clearEditText()
        self.assertEqual(dialog.styles(), {"object-fit": "cover", "max-width": "400px", "padding-top": "4px"})
        dialog.clear.click()
        self.assertEqual(dialog.styles(), {})
        self.assertFalse(dialog.clear.isEnabled())
        self.assertTrue(dialog.ok.isEnabled())

    def test_invalid_input_blocks_accept_and_never_enters_preview(self):
        dialog = self.dialog({"color": "red", "position": "fixed", "height": "auto"}, "line-height")
        self.assertEqual(dialog.tabs.tabText(dialog.tabs.currentIndex()), "排版")
        for value in ("url(file:///x)", "12px;color:blue", "999px", "0.1"):
            dialog.fields["line-height"].setEditText(value)
            self.assertFalse(dialog.ok.isEnabled())
            dialog.accept()
            self.assertTrue(dialog.isVisible())
            self.assertNotIn(value, dialog.code.toPlainText())
            self.assertEqual(dialog.styles(), {"color": "red", "height": "auto"})
        dialog.fields["line-height"].setEditText("1.5")
        self.assertTrue(dialog.ok.isEnabled())
        self.assertEqual(dialog.styles()["line-height"], "1.5")

    def test_color_picker_preserves_alpha_and_cancel_keeps_source(self):
        original = {"border-left-color": "#ff000080"}
        dialog = self.dialog(original, "border-left-color")
        field = dialog.fields["border-left-color"]
        self.assertIs(dialog.focusWidget(), field)
        self.assertEqual(dialog.tabs.tabText(dialog.tabs.currentIndex()), "边框")
        with patch.object(QColorDialog, "getColor", return_value=QColor(0, 0, 255, 64)) as get_color:
            dialog.colors["border-left-color"].click()
            self.assertEqual(get_color.call_args.args[0].getRgb(), (255, 0, 0, 128))
        css = dialog.styles()["border-left-color"]
        self.assertEqual(css, "rgba(0,0,255,0.251)")
        with patch.object(QColorDialog, "getColor", return_value=QColor()):
            dialog.colors["border-left-color"].click()
        self.assertEqual(dialog.styles()["border-left-color"], css)
        dialog.cancel.click()
        self.assertEqual(dialog.result(), QDialog.Rejected)
        self.assertEqual(original, {"border-left-color": "#ff000080"})
