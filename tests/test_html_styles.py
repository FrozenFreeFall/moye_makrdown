"""Presentation value validation and compatibility with the editor's Qt renderer."""
from html import escape
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication

from html_styles import safe_style, styled_attrs


class HtmlStylesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def render(self, tag, attrs, wrapper="{}"):
        attrs = styled_attrs(tag, attrs, qt=True, size=16)
        html = " ".join(f'{name}="{escape(value)}"' for name, value in attrs.items())
        doc = QTextDocument()
        doc.setHtml(wrapper.format(f"<{tag} {html}>海南</{tag}>"))
        return doc

    def test_css_colors_size_alignment_and_box_properties(self):
        style = safe_style("""
            Color: RED; font-size:20px; background: rgb(0, 255, 0);
            border: 1px solid #aaa; border-radius: 8px; padding: 4px 0;
            margin: 1em auto; width:60%; height: 140px; text-align:center
        """)
        self.assertEqual(style, "color:red;font-size:20px;background-color:#00ff00;"
                         "border:1px solid #aaa;border-radius:8px;padding:4px 0;"
                         "margin:1em auto;width:60%;height:140px;text-align:center")
        self.assertEqual(safe_style(style), style)
        self.assertEqual(safe_style("color:hsl(240,100%,50%);color:rgba(0, 0, 255, 50%)"),
                         "color:rgba(0,0,255,0.5)")
        self.assertEqual(safe_style("border-bottom:2px dashed rgb(255, 128, 0)"),
                         "border-bottom:2px dashed #ff8000")
        for color in ("#abcd", "#00ff0080", "#112233ff", "rgba(12, 22, 32, 1%)"):
            css = safe_style(f"border:1px solid {color}")
            self.assertTrue(css)
            self.assertEqual(safe_style(css), css)

    def test_unknown_and_unsafe_css_never_reaches_output(self):
        for invalid in (
            "background:url(https://example.com/track.png)", "color:expression(1)",
            "width:calc(40px + 2vw)", "background-image: url(file:///private)",
            "behavior:url(foo)", "content:'<script>'", "color:red!important",
            "color:#fff/*x*/", r"background:u\72l(x)", "font-family:foo\" onclick='x'",
            "margin:-30px", "padding:99999px", "font-size:128em", "font-size:1e4px",
            "line-height:20000", "line-height:40", "color:rgb(260,10,30)", "color:hsl(12,300%,83%)",
            "width:200%", "border:1px solid url(x)", "font-size:NaN", "border-width:333px",
            "position:fixed", "float:left", "display:none", "-qt-user-state:1",
        ):
            with self.subTest(invalid=invalid):
                self.assertEqual(safe_style(f"color:red;{invalid};padding:5px"), "color:red;padding:5px")
        self.assertEqual(safe_style("color:green;" * 1000), "")

    def test_allowlist_is_tag_specific(self):
        attrs = {"src": "x", "href": "x", "onload": "bad()", "id": "标题-1",
                 "title": '名称 "带引号"', "class": "untrusted language-kotlin", "rowspan": "2",
                 "colspan": "3", "type": "i", "start": "12", "value": "3"}
        base = {"id": "标题-1", "title": '名称 "带引号"'}
        for tag, extra in (("span", {}), ("code", {"class": "language-kotlin"}),
                           ("th", {"colspan": "3", "rowspan": "2"}),
                           ("ol", {"type": "i", "start": "12"}), ("li", {"type": "i", "value": "3"})):
            self.assertEqual(styled_attrs(tag, attrs, qt=False, size=17), base | extra)
        self.assertEqual(styled_attrs("td", {"rowspan": "999999", "colspan": "0", "id": "a b",
                                            "style": None}, qt=True, size=17), {})
        self.assertEqual(styled_attrs("table", {"width": "65%", "height": "120px",
                                                "border": "1", "cellpadding": "4"}, qt=False, size=17),
                         {"width": "65%", "height": "120", "border": "1", "cellpadding": "4"})

    def test_qt_typography_and_alpha_channel(self):
        doc = self.render("p", {"style": "font-size:125%;font-weight:700;color:red;"
                           "background-color:#00ff0080;font-style:italic;line-height:1.5;"
                           "text-decoration:underline line-through;text-align:center"})
        cursor = doc.find("海南")
        fmt = cursor.charFormat()
        self.assertEqual(fmt.foreground().color().name(), "#ff0000")
        self.assertEqual(fmt.font().pixelSize(), 20)
        self.assertEqual(fmt.fontWeight(), 700)
        self.assertTrue(fmt.fontItalic() and fmt.fontUnderline() and fmt.fontStrikeOut())
        self.assertTrue(cursor.blockFormat().alignment() & Qt.AlignHCenter)
        self.assertEqual(cursor.blockFormat().lineHeight(), 150)
        r, g, b, a = fmt.background().color().getRgb()
        self.assertEqual((r, g, b), (0, 255, 0))
        self.assertAlmostEqual(a, 128, delta=1)

    def test_qt_tooltip_cannot_be_reinterpreted_as_rich_text(self):
        title = '<img src="https://example.test/track.png">'
        for tag in ("img", "span", "a"):
            qt = styled_attrs(tag, {"title": title}, qt=True, size=17)
            self.assertNotIn("<", qt["title"])
            self.assertEqual(styled_attrs(tag, {"title": title}, qt=False, size=17)["title"], title)

    def test_font_and_css_priority(self):
        doc = self.render("font", {"face": "Microsoft YaHei", "size": "+2", "color": "blue",
                                    "style": "color:red"})
        fmt = doc.find("海南").charFormat()
        self.assertEqual(fmt.font().family(), "Microsoft YaHei")
        self.assertEqual(fmt.font().pixelSize(), 24)
        self.assertEqual(fmt.foreground().color().name(), "#ff0000")

    def test_qt_table_cell_keeps_alignment_background_and_border(self):
        wrapper = "<style>td{{border:1px solid #aaa}}</style><table><tr>{}</tr></table>"
        for value in ("", ";color:blue", ";border:2px dotted #456"):
            doc = self.render("td", {"style": "text-align:right;background:#ffe793" + value}, wrapper)
            cell = doc.rootFrame().childFrames()[0].cellAt(0, 0)
            self.assertTrue(cell.firstCursorPosition().blockFormat().alignment() & Qt.AlignRight)
            fmt = cell.format().toTableCellFormat()
            self.assertGreater(fmt.leftBorder(), 0)
            self.assertEqual(fmt.background().color().name(), "#ffe793")
