import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtGui import QTextDocument
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox

from html_structure_dialog import StructureDialog
from render import parser


class StructureDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, kind, **kwargs):
        dlg = StructureDialog(None, kind, **kwargs)
        self.addCleanup(dlg.deleteLater)
        return dlg

    def render(self, dlg):
        doc = QTextDocument()
        doc.setHtml(parser().render(dlg.markup()))
        return doc

    def test_link_escapes_fields_and_rejects_unsafe_destinations(self):
        dlg = self.dialog("a", text="海南 <一> & 二")
        for url in ("", "javascript:alert(1)", "data:text/html,X", "file:///local", "C:/file.exe"):
            dlg.href.setText(url)
            self.assertFalse(dlg.ok.isEnabled())
            self.assertEqual(dlg.markup(), "")
            dlg.accept()
            self.assertNotEqual(dlg.result(), QDialog.Accepted)
        for url in ("#海南", "mailto:me@example.org", "docs/笔记.md#安装", "https://example.org/?a=1&b=2"):
            dlg.href.setText(url)
            self.assertTrue(dlg.ok.isEnabled())
            doc = self.render(dlg)
            self.assertEqual(doc.find("海南").charFormat().anchorHref(), url)
        dlg.title.setText('提示 "一"')
        self.assertEqual(dlg.markup(), '<a href="https://example.org/?a=1&amp;b=2" '
                         'title="提示 &quot;一&quot;">海南 &lt;一&gt; &amp; 二</a>')
        dlg.ok.click()
        self.assertEqual(dlg.result(), QDialog.Accepted)

    def test_edit_link_changes_only_requested_fields_and_keeps_allowed_markup(self):
        attrs = {"href": "https://example.org/", "title": "提示", "style": "color:red;display:none",
                 "id": "go", "onclick": "alert(1)"}
        dlg = self.dialog("a", text="<b>文字</b> &amp; 内容", attrs=attrs)
        self.assertEqual(dlg.href.text(), attrs["href"])
        self.assertEqual(dlg.title.text(), "提示")
        dlg.href.setText("#海南")
        dlg.title.clear()
        self.assertIn("<b>文字</b> &amp; 内容</a>", dlg.markup())
        self.assertIn('style="color:red"', dlg.markup())
        self.assertIn('id="go"', dlg.markup())
        self.assertIn('href="#海南"', dlg.markup())
        self.assertNotIn("onclick", dlg.markup())
        self.assertNotIn("title=", dlg.markup())
        dlg.label.setText("新 & 文字")
        self.assertIn(">新 &amp; 文字</a>", dlg.markup())
        dlg.buttons.button(QDialogButtonBox.Cancel).click()
        self.assertEqual(dlg.result(), QDialog.Rejected)
        self.assertEqual(attrs["title"], "提示")

    def test_anchor_has_a_navigable_id(self):
        dlg = self.dialog("anchor", text="安装 与启动")
        self.assertEqual(dlg.anchor_id.text(), "安装-与启动")
        dlg.anchor_id.setText('bad" x')
        self.assertFalse(dlg.ok.isEnabled())
        dlg.anchor_id.setText("#启动")
        self.assertEqual(dlg.markup(), '<a id="启动">安装 与启动</a>')
        doc = self.render(dlg)
        self.assertIn("启动", doc.find("安").charFormat().anchorNames())

    def test_table_presets_round_trip_through_the_reader(self):
        for kind, height, width in (("table", 1, 1), ("colspan", 1, 2), ("rowspan", 2, 1)):
            with self.subTest(kind=kind):
                dlg = self.dialog(kind, text="海南\n<一>")
                doc = self.render(dlg)
                table = doc.rootFrame().childFrames()[0]
                self.assertEqual((table.rows(), table.columns()), (3, 3))
                cell = table.cellAt(1, 0)
                self.assertEqual((cell.rowSpan(), cell.columnSpan()), (height, width))
                self.assertIn("海南<br />&lt;一&gt;", dlg.markup())
                self.assertIn("标题 1", doc.toPlainText())

    def test_merge_stays_in_bounds_and_outside_the_header(self):
        dlg = self.dialog("table")
        dlg.header.setChecked(False)
        dlg.rows.setValue(4)
        dlg.cols.setValue(5)
        dlg.rowspan.setValue(3)
        dlg.colspan.setValue(4)
        self.assertEqual(dlg.preview.rowSpan(0, 0), 3)
        self.assertEqual(dlg.preview.columnSpan(0, 0), 4)
        self.assertNotIn("<thead>", dlg.markup())
        doc = self.render(dlg)
        grid = doc.rootFrame().childFrames()[0]
        self.assertEqual((grid.rows(), grid.columns()), (4, 5))
        self.assertEqual((grid.cellAt(0, 0).rowSpan(), grid.cellAt(0, 0).columnSpan()), (3, 4))
        dlg.rows.setValue(3)
        dlg.cols.setValue(1)
        dlg.header.setChecked(True)
        self.assertEqual((dlg.rowspan.value(), dlg.colspan.value()), (2, 1))
        self.assertIn('<td rowspan="2">', dlg.markup())
        self.assertNotIn("colspan", dlg.markup())
