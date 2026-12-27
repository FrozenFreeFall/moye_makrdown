import os
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication, QToolButton

from main import AppWindow


class ShortcutHintTests(unittest.TestCase):
    def test_changed_and_cleared_keys_update_their_hints(self):
        app = QApplication.instance() or QApplication([])
        with TemporaryDirectory() as root:
            win = AppWindow(root)
            try:
                actions = {action.text(): action for action in win.actions()}
                actions["保存"].setShortcut("Ctrl+Alt+U")
                save = next(b for b in win.header.findChildren(QToolButton) if b.property("art") == "save")
                self.assertEqual(save.toolTip(), "保存  Ctrl+Alt+U")
                self.assertEqual(save.accessibleName(), save.toolTip())
                actions["保存"].setShortcuts([])
                self.assertEqual(save.toolTip(), "保存")
                self.assertEqual(save.accessibleName(), "保存")

                back = next(b for b in win.tabstrip.findChildren(QToolButton) if b.text() == "‹")
                self.assertEqual(back.toolTip(), "后退  Alt+←")
                actions["后退"].setShortcut("F10")
                self.assertEqual(back.toolTip(), "后退  F10")
                actions["替换"].setShortcuts([])
                self.assertEqual(win.find.toggle.toolTip(), "显示或隐藏替换栏")
                self.assertEqual(win.find.previous.toolTip(), "上一个 (Shift+Enter)")

                field = win.sidebar.library.search
                actions["搜索知识库"].setShortcut("Ctrl+Alt+W")
                self.assertEqual(field.placeholderText(), "搜索标题和正文   Ctrl+Alt+W")
                actions["搜索知识库"].setShortcuts([])
                self.assertEqual(field.placeholderText(), "搜索标题和正文")
                win.workspace.status("正在刷新")
                actions["版本管理"].setShortcut("F11")
                self.assertEqual(win.git_status.toolTip(), "正在刷新")
                self.assertEqual(win.sidebar.tabs[3].toolTip(), "版本管理  F11")
            finally:
                win.close()
                win.deleteLater()
                app.processEvents()
