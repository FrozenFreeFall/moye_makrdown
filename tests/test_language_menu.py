import os
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QTimer
from PySide6.QtGui import QContextMenuEvent, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu

from main import AppWindow
from storage import Document


class LanguageMenuTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.win = AppWindow(temp.name)
        self.ed = self.win.editor
        self.win.show()
        self.app.processEvents()
        paragraph = next(a.menu() for a in self.win.menus.actions() if a.text() == "段落")
        self.languages = next(a.menu() for a in paragraph.actions() if a.text() == "代码块语言")

    def tearDown(self):
        self.win.dirty = False
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def test_insert_and_disable_in_reader(self):
        self.win.new()
        self.languages.actions()[0].trigger()
        self.assertEqual(self.ed.markdown(), "```java\n代码\n```\n")
        self.assertEqual(self.ed.textCursor().selectedText(), "代码")
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), "")
        self.win.set_mode(2)
        self.assertFalse(self.languages.menuAction().isEnabled())
        self.win.set_mode(1)
        self.assertTrue(self.languages.menuAction().isEnabled())

    def test_wrap_selection_and_undo(self):
        body = 'val greeting = "你好，😀"\nprintln(greeting)'
        self.win.load(Document(body))
        self.ed.selectAll()
        self.ed.set_code_language("kotlin")
        self.assertEqual(self.ed.markdown(), f"```kotlin\n{body}\n```\n")
        self.assertEqual(self.ed.textCursor().selectedText().replace("\u2029", "\n"), body)
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), body)

    def test_change_only_language_and_preserve_body_selection(self):
        source = "  ~~~~  kts   title=示例\nval msg = \"你好\"\n~~~\n  ~~~~"
        self.win.load(Document(source))
        start = self.ed.document().findBlockByNumber(1).position() + 4
        self.ed._select(start, start + 3)
        self.languages.aboutToShow.emit()
        self.assertTrue(self.languages.actions()[1].isChecked())
        self.languages.actions()[2].trigger()
        self.assertEqual(self.ed.markdown(), source.replace("kts", "xml"))
        self.assertEqual(self.ed.textCursor().selectedText(), "msg")
        self.ed.set_code_language("kotlin")
        self.assertEqual(self.ed.textCursor().selectedText(), "msg")
        self.ed.undo()
        self.assertEqual(self.ed.markdown(), source.replace("kts", "xml"))
        self.ed.jump(3)
        self.ed.set_code_language("")
        self.assertEqual(self.ed.markdown(), source.replace("kts", "text"))

    def test_choose_language_on_unclosed_or_empty_fence(self):
        self.win.load(Document("```\nhello"))
        self.ed.jump(1)
        self.ed.set_code_language("java")
        self.assertEqual(self.ed.markdown(), "```java\nhello")
        self.ed.set_code_language("")
        self.assertEqual(self.ed.markdown(), "```\nhello")

    def test_right_click_targets_the_clicked_block(self):
        self.win.load(Document("```java\nfirst\n```\n```kt\nsecond\n```"))
        self.ed.jump(1)
        self.app.processEvents()
        second = QTextCursor(self.ed.document().findBlockByNumber(4))
        point = self.ed.cursorRect(second).center()
        event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, point, self.ed.mapToGlobal(point))
        menu = QMenu(self.ed)
        with patch.object(self.ed, "createStandardContextMenu", return_value=menu):
            QTimer.singleShot(0, menu.close)
            self.ed.contextMenuEvent(event)
        language_menu = menu.actions()[-1].menu()
        self.assertEqual(language_menu.title(), "代码块语言")
        language_menu.actions()[2].trigger()
        self.assertEqual(self.ed.markdown(), "```java\nfirst\n```\n```xml\nsecond\n```")
        self.assertEqual(self.ed.textCursor().blockNumber(), 1)
