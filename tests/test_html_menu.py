"""Exercise HTML menu commands through the actual Markdown buffer and its Qt views."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QContextMenuEvent, QImage
from PySide6.QtWidgets import QApplication, QInputDialog, QMenu

from highlight import units
from html_markup import LITERAL, _attrs, _element
from main import AppWindow
from storage import Document


class HtmlMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.win = AppWindow(self.root)
        self.win.show()
        self.ed = self.win.editor
        self.app.processEvents()

    def tearDown(self):
        self.win.dirty = False
        for tab in self.win.tabs.ordered():
            tab.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def action(self, path):
        menu = self.win.html_menu
        for label in path.split("/"):
            action = next(a for a in menu.actions() if a.text().startswith(label))
            menu = action.menu()
        return action

    def trigger(self, path, dialog=None):
        # An assertion inside a Qt callback must not leave a modal loop running.
        errors = []
        if dialog:
            def fill():
                form = self.app.activeModalWidget()
                try:
                    dialog(form)
                    self.assertFalse(form.isVisible())
                except Exception as error:
                    errors.append(error)
                    form.reject()
            QTimer.singleShot(0, fill)
        self.action(path).trigger()
        if errors:
            raise errors[0]

    def select(self, text):
        source = self.ed.markdown()
        start = units(source[:source.index(text)])
        self.ed._select(start, start + units(text))

    def test_one_menu_unbound_commands_compact_context_and_reader(self):
        menu = self.win.html_menu
        titles = [a.text() for a in self.win.menus.actions()]
        n = titles.index("HTML")
        self.assertEqual(titles[n-1:n+2], ["格式", "HTML", "视图"])
        self.assertNotIn("CSS 样式", titles)
        self.assertIn(menu.menuAction(), self.win.compact_menu.menu().actions())
        self.assertNotIn("HTML", {cmd.group for cmd in self.win.keymap.commands})

        def actions(root):
            for action in root.actions():
                yield action
                if action.menu():
                    yield from actions(action.menu())

        self.assertFalse(any(a.shortcuts() for a in actions(menu)))
        self.win.new()
        self.ed.insertPlainText("海南")
        self.ed.selectAll()
        context = QMenu(self.ed)
        point = self.ed.cursorRect().center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, self.ed.mapToGlobal(point))
        with patch.object(self.ed, "createStandardContextMenu", return_value=context):
            QTimer.singleShot(0, context.close)
            self.ed.contextMenuEvent(event)
        self.assertIs(context.actions()[-1].menu(), menu)
        with patch("desk_tools.choose", return_value=None) as choose:
            self.win.tools.commands()
            options = dict(choose.call_args.args[-1])
            self.assertTrue(any(s.startswith("HTML / CSS 样式 / 文字颜色 / 红色") for s in options))
            self.win.set_mode(2)
            self.assertFalse(menu.menuAction().isEnabled())
            self.assertFalse(self.action("文字格式/加粗").isEnabled())
            self.win.tools.commands()
            self.assertFalse(any(s.startswith("HTML /") for s, _ in choose.call_args.args[-1]))
        self.win.set_mode(1)
        self.assertTrue(menu.menuAction().isEnabled())
        self.trigger("文字格式/加粗")
        self.assertEqual(self.ed.markdown(), "<strong>海南</strong>")

    def test_quick_insertions_produce_supported_markup_and_undo_in_one_step(self):
        self.win.new()

        def visit(menu):
            for action in menu.actions():
                if action.menu():
                    yield from visit(action.menu())
                elif (not action.isSeparator() and not action.text().endswith("…")
                      and action.text() not in {"清除样式", "取消注释"}):
                    yield action

        for action in visit(self.win.html_menu):
            with self.subTest(title=action.text()):
                action.trigger()
                source = self.ed.markdown()
                if source.startswith("&"):
                    self.assertRegex(source, r"^&[a-z]+;$")
                else:
                    element = _element(source, 0, len(source))
                    self.assertIsNotNone(element)
                    self.assertNotIn(element.tag, LITERAL)
                    self.assertEqual(element.end, len(source))
                self.ed.undo()
                self.assertEqual(self.ed.markdown(), "")

    def test_chained_styles_and_toggle_keep_unicode_selection_and_history(self):
        self.win.load(Document("🌴 海南🌊，**混排**"))
        self.select("海南🌊")
        self.trigger("文字格式/加粗")
        self.trigger("CSS 样式/文字颜色/红色")
        red = '🌴 <strong style="color:red;">海南🌊</strong>，**混排**'
        self.assertEqual(self.ed.markdown(), red)
        self.trigger("CSS 样式/字号/20px")
        self.assertEqual(self.ed.markdown(), red.replace("red;", "red;font-size:20px;"))
        self.assertEqual(self.ed.textCursor().selectedText(), "海南🌊")
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), red)
        self.ed.redo()
        self.select("海南🌊")
        self.trigger("文字格式/加粗")
        self.assertIn('<span style="color:red;font-size:20px;">海南🌊</span>', self.ed.markdown())
        self.trigger("CSS 样式/清除样式")
        self.assertEqual(self.ed.markdown(), self.win.doc.text)

    def test_custom_style_roundtrip_preserves_quoted_attributes_and_body(self):
        original = """<p title='x style="y" > z' id="one" style='color:blue;'>中文 &amp; **Markdown**</p>"""
        self.win.load(Document(original))
        self.select("中文 &amp; **Markdown**")
        self.trigger("CSS 样式/自定义样式", lambda d: d.reject())
        self.assertEqual(self.ed.markdown(), original)
        self.assertFalse(self.ed.document().isUndoAvailable())

        def configure(form):
            self.assertEqual(form.styles(), {"color": "blue"})
            form.fields["font-size"].setEditText("20px")
            form.fields["padding-left"].setEditText("4")
            form.accept()

        self.trigger("CSS 样式/内边距/左内边距", configure)
        self.assertEqual(self.ed.markdown(), original.replace("style='color:blue;'",
                         'style="color:blue;font-size:20px;padding-left:4px;"'))
        self.trigger("CSS 样式/清除样式")
        self.assertEqual(self.ed.markdown(), original.replace(" style='color:blue;'", ""))

    def test_nested_partial_selection_and_markdown_table_cell(self):
        self.win.load(Document("<div>\n<p>一二三</p>\n</div>"))
        self.select("二")
        self.trigger("CSS 样式/背景颜色/黄色")
        self.trigger("CSS 样式/字号/18px")
        self.assertEqual(self.ed.markdown(),
                         '<div>\n<p>一<span style="background-color:yellow;font-size:18px;">二</span>三</p>\n</div>')
        source = "| 甲 | 乙 |\n| --- | --- |\n| 海南 | 测试 |"
        self.win.load(Document(source))
        grid = self.ed.tables.views[0]
        self.ed.tables.activate(grid, 1, 0)
        grid.cell.selectAll()
        self.trigger("文字格式/下标")
        self.trigger("CSS 样式/文字颜色/绿色")
        self.assertEqual(self.ed.markdown(), source.replace("海南", '<sub style="color:green;">海南</sub>'))
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), source.replace("海南", "<sub>海南</sub>"))

    def test_empty_placeholders_lists_details_code_and_entities(self):
        self.win.new()
        self.trigger("标题/2 级")
        self.assertEqual(self.ed.textCursor().selectedText(), "标题")
        self.trigger("标题/4 级")
        self.assertEqual(self.ed.markdown(), "<h4>标题</h4>")
        self.win.load(Document("海南\n乐东"))
        self.ed.selectAll()
        self.trigger("列表/无序")
        self.assertEqual(self.ed.markdown(), "<ul>\n  <li>海南</li>\n  <li>乐东</li>\n</ul>")
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), "海南\n乐东")
        self.ed.selectAll()
        self.trigger("折叠内容/默认展开")
        self.assertIn("<details open>\n<summary>详细内容</summary>\n海南\n乐东\n</details>", self.ed.markdown())
        self.win.load(Document("if (a < b && c)"))
        self.ed.selectAll()
        self.trigger("代码/代码块")
        self.assertEqual(self.ed.markdown(), "<pre><code>if (a &lt; b &amp;&amp; c)</code></pre>")
        self.win.load(Document("测试"))
        self.ed.selectAll()
        self.trigger("注释/插入")
        self.assertEqual(self.ed.markdown(), "<!-- 测试 -->")
        self.trigger("注释/取消")
        self.assertEqual(self.ed.markdown(), "测试")
        self.ed._select(2, 2)
        self.trigger("特殊字符/不换行")
        self.trigger("特殊字符/和号")
        self.assertEqual(self.ed.markdown(), "测试&nbsp;&amp;")

    def test_image_dialog_relative_path_css_existing_image_save_and_read(self):
        path = self.root / "demo.md"
        path.write_text("软件界面\n\n下一段", encoding="utf-8")
        image = QImage(800, 400, QImage.Format_RGB32)
        image.fill(Qt.darkGreen)
        image.save(str(self.root / "LumaCut-Windows.png"))
        self.win.load(Document.load(path))
        self.select("软件界面")

        def image_form(form):
            self.assertEqual(form.base, self.root)
            self.assertEqual(form.alt.text(), "软件界面")
            form.src.setText("LumaCut-Windows.png")
            form.dimensions["width"].setEditText("650")
            form.accept()

        self.trigger("图片/插入", image_form)
        self.trigger("CSS 样式/图片样式/完整显示")
        self.ed._select(5, 5)

        def resize(form):
            self.assertEqual(form.dimensions["width"].currentText(), "650")
            form.dimensions["width"].setEditText("60%")
            form.accept()

        self.trigger("图片/插入", resize)
        text = self.ed.markdown()
        self.assertEqual(text.count("<img "), 1)
        attrs = _attrs(text.splitlines()[0])
        self.assertEqual((attrs["alt"], attrs["width"], attrs["style"]), ("软件界面", "60%", "object-fit:contain;"))
        self.assertTrue(text.endswith("/>\n\n下一段"))
        self.win.save()
        self.assertEqual(Document.load(path).text, text)
        self.win.load(Document.load(path))
        self.ed.jump(2)
        live = self.ed.highlighter.html
        self.assertIn("data:image/png", live.layout(live.visible(0)).document.toHtml())
        self.win.set_mode(2)
        self.assertIn("data:image/png", self.win.reader.toHtml())

    def test_link_and_table_dialog_insertion(self):
        self.win.load(Document("海南"))
        self.ed.selectAll()

        def link(form):
            form.href.setText("https://example.com/?a=1&b=2")
            form.accept()

        self.trigger("超链接/插入", link)
        self.trigger("CSS 样式/文字颜色/蓝色")
        self.assertEqual(self.ed.markdown(),
                         '<a href="https://example.com/?a=1&amp;b=2" style="color:blue;">海南</a>')
        self.win.load(Document())
        self.trigger("表格/合并列", lambda form: form.accept())
        self.assertEqual(self.ed.textCursor().selectedText(), "内容")
        table = self.ed.markdown()
        self.assertIn('<td colspan="2">内容</td>', table)
        with patch.object(QInputDialog, "getInt", return_value=(2, True)):
            self.trigger("表格/合并行")
        self.assertIn('rowspan="2"', self.ed.markdown())
        self.assertEqual(self.ed.markdown().count("<td"), table.count("<td") - 2)
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), table)
