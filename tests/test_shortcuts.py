"""Exercise shortcut discovery, recording and persistence with isolated settings."""
import os
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main import AppWindow
from shortcut_dialog import ShortcutDialog


class ShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = temp.name
        self.win = self.window()
        self.win.new()
        self.dialog = self.open_dialog()

    def window(self):
        w = AppWindow(self.root)
        w.show()
        w.activateWindow()
        self.app.processEvents()

        def close():
            w.dirty = False
            for tab in w.tabs.ordered():
                tab.dirty = False
            w.close()
            w.deleteLater()
            self.app.processEvents()

        self.addCleanup(close)
        return w

    def open_dialog(self):
        dialog = ShortcutDialog(self.win)
        dialog.open()
        dialog.activateWindow()
        self.app.processEvents()
        self.addCleanup(dialog.reject)
        return dialog

    def command(self, name, group=None, window=None):
        return next(c for c in (window or self.win).keymap.commands
                    if c.name == name and (not group or c.group == group))

    def categories(self):
        nav = self.dialog.nav
        items = (nav.topLevelItem(i) for i in range(nav.topLevelItemCount()))
        return [item.text(0) for item in items if not item.isHidden()]

    def assert_group(self, name):
        d = self.dialog
        self.assertEqual(d.nav.currentItem().text(0), name)
        self.assertTrue(d.nav.currentItem().isSelected())
        self.assertEqual(d.tree.rootIndex(), d.tree.indexFromItem(d.groups[name]))

    def click_group(self, name):
        nav = self.dialog.nav
        item = nav.findItems(name, Qt.MatchExactly)[0]
        nav.scrollToItem(item)
        QTest.mouseClick(nav.viewport(), Qt.LeftButton, pos=nav.visualItemRect(item).center())
        self.app.processEvents()
        self.assert_group(name)

    def wheel(self, delta, phase=Qt.NoScrollPhase):
        viewport = self.dialog.tree.viewport()
        pos = viewport.rect().center()
        event = QWheelEvent(pos, viewport.mapToGlobal(pos), QPoint(), QPoint(0, delta),
                            Qt.NoButton, Qt.NoModifier, phase, False)
        self.app.sendEvent(viewport, event)
        self.app.processEvents()

    def select(self, cmd):
        d = self.dialog
        if d.nav.currentItem().text(0) != cmd.group:
            self.click_group(cmd.group)
        item = d.items[cmd]
        d.tree.setCurrentItem(item)
        d.tree.scrollToItem(item)
        self.app.processEvents()
        return item

    def record(self, cmd, key, mods=Qt.NoModifier):
        d = self.dialog
        item = self.select(cmd)
        pos = d.tree.visualItemRect(item).center()
        pos.setX(d.tree.columnViewportPosition(1) + 20)
        QTest.mouseClick(d.tree.viewport(), Qt.LeftButton, pos=pos)
        QTest.mouseDClick(d.tree.viewport(), Qt.LeftButton, pos=pos)
        self.assertIsNotNone(d.recorder)
        QTest.keyClick(d.recorder, key, mods)
        self.app.processEvents()
        self.assertIsNone(d.recorder)

    def test_menu_groups_and_search(self):
        d = self.dialog
        self.assertEqual([d.tree.headerItem().text(i) for i in range(2)], ["功能名称", "快捷键"])
        self.assertEqual(list(d.groups)[:-1], [a.text() for a in self.win.menus.actions()
                                               if a.text() != "HTML"])
        self.assertNotIn("HTML", d.groups)
        self.assertEqual(len({c.setting for c in d.items}), len(d.items))
        self.assertEqual(d.items[self.command("数学公式")].text(1), "未设置")
        self.assertEqual(d.items[self.command("撤销")].text(1), "Ctrl+Z")
        self.assertIn("Ctrl++", d.items[self.command("放大")].text(1))
        self.assertNotIn("最近打开", {c.name for c in d.items})
        self.assertEqual(self.categories(), list(d.groups))
        self.assert_group("文件")
        d.search.setText("ctrl + s")
        self.assertEqual([c.name for c, i in d.items.items() if not i.isHidden()], ["保存"])
        self.assertEqual(self.categories(), ["文件"])
        self.assertEqual(d.nav.currentItem().text(1), "1")
        d.search.setText("代码块语言 / Kotlin")
        self.assert_group("段落")
        self.assertEqual(d.selected().name, "代码块语言 / Kotlin")
        d.search.clear()
        self.assertEqual(d.selected().name, "代码块语言 / Kotlin")
        self.assertTrue(d.tree.viewport().rect().intersects(d.tree.visualItemRect(d.tree.currentItem())))
        d.search.setText("无此操作")
        self.assertEqual(self.categories(), [])
        self.assertTrue(d.empty.isVisible())
        self.assertFalse(d.clear.isEnabled())
        d.search.clear()
        self.assertFalse(d.empty.isVisible())
        self.assertEqual(self.categories(), list(d.groups))
        self.click_group("编辑")
        self.assertTrue(d.tree.visualItemRect(d.items[self.command("撤销")]).isValid())

    def test_wheel_at_page_edges(self):
        bar = self.dialog.tree.verticalScrollBar()
        self.wheel(120)
        self.assert_group("文件")
        self.click_group("段落")
        bar.setValue(bar.maximum() // 2)
        middle = bar.value()
        self.assertGreater(middle, 0)
        self.wheel(-120)
        self.assert_group("段落")
        self.assertGreater(bar.value(), middle)
        bar.setValue(bar.maximum() - 1)
        self.wheel(-120)
        self.assert_group("段落")
        self.assertEqual(bar.value(), bar.maximum())
        self.wheel(-120)
        self.assert_group("格式")
        self.assertEqual(bar.value(), 0)
        self.wheel(120)
        self.assert_group("段落")
        self.assertEqual(bar.value(), bar.maximum())

    def test_wheel_skips_filtered_groups(self):
        d = self.dialog
        d.search.setText("导出为 PDF")
        self.app.processEvents()
        self.assertEqual(self.categories(), ["文件", "导出"])
        self.assertEqual(d.tree.verticalScrollBar().maximum(), 0)
        self.wheel(-120)
        self.assert_group("导出")
        self.wheel(120)
        self.assert_group("文件")

    def test_short_page_and_last_read_only_group(self):
        d = self.dialog
        self.click_group("帮助")
        bar = d.tree.verticalScrollBar()
        self.assertEqual(bar.maximum(), 0)
        self.wheel(-120, Qt.ScrollMomentum)
        self.assert_group("帮助")
        self.wheel(-120)
        self.assert_group("局部操作")
        self.select(self.command("表格 / 下一单元格"))
        self.assertFalse(d.change.isEnabled())
        self.assertFalse(d.clear.isEnabled())
        QTest.keyClick(d.tree, Qt.Key_Return)
        self.assertIsNone(d.recorder)
        bar.setValue(bar.maximum())
        self.wheel(-120)
        self.assert_group("局部操作")

    def test_collisions_escape_clear_and_enter(self):
        d = self.dialog
        save = self.command("保存")
        for key, mods, name in ((Qt.Key_F, Qt.ControlModifier, "查找"),
                                (Qt.Key_C, Qt.ControlModifier, "复制"),
                                (Qt.Key_Return, Qt.ControlModifier, "提交修改"),
                                (Qt.Key_Up, Qt.AltModifier, "上移该行"),
                                (Qt.Key_F2, Qt.NoModifier, "重命名")):
            with self.subTest(key=key):
                self.record(save, key, mods)
                self.assertIn(name, d.hint.text())
                self.assertEqual(d.pending[save], save.defaults)
        self.record(save, Qt.Key_S)
        self.assertIn("文字输入", d.hint.text())
        self.record(save, Qt.Key_Escape)
        self.assertTrue(d.isVisible())
        self.assertFalse(d.apply.isEnabled())
        self.record(save, Qt.Key_Delete)
        self.assertEqual(d.pending[save], ())
        d.tree.setFocus()
        QTest.keyClick(d.tree, Qt.Key_Return)
        self.assertIsNotNone(d.recorder)
        QTest.keyClick(d.recorder, Qt.Key_J, Qt.ControlModifier | Qt.AltModifier)
        self.assertEqual(d.pending[save], ("Ctrl+Alt+J",))
        self.assertEqual(save.keys(), save.defaults)
        d.modified.click()
        self.assertEqual([c for c, i in d.items.items() if not i.isHidden()], [save])
        d.cancel.click()
        self.assertEqual(save.keys(), save.defaults)
        self.assertFalse(self.win.settings.contains(save.setting))

    def test_apply_cancel_and_persistence(self):
        d = self.dialog
        formula = self.command("数学公式")
        self.record(formula, Qt.Key_F9)
        d.apply.click()
        self.assertTrue(d.isVisible())
        self.assertEqual(formula.keys(), ("F9",))
        self.assertFalse(d.apply.isEnabled())
        d.clear.click()
        d.cancel.click()
        self.win.activateWindow()
        self.win.editor.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.win.editor, Qt.Key_F9)
        self.assertIn("x^2", self.win.editor.markdown())
        self.win.editor.undo()
        other = self.window()
        second = self.command("数学公式", window=other)
        self.assertEqual(second.keys(), ("F9",))
        d = self.dialog = self.open_dialog()
        self.select(formula)
        d.reset.click()
        d.ok.click()
        self.assertEqual(formula.keys(), ())
        self.assertEqual(second.keys(), ())
        self.assertFalse(self.win.settings.contains(formula.setting))

    def test_restore_all_aliases_and_duplicate_names(self):
        d = self.dialog
        zoom = self.command("放大")
        file_pdf = self.command("导出为 PDF", "文件")
        styled_pdf = self.command("导出为 PDF", "导出")
        self.record(styled_pdf, Qt.Key_F9)
        self.select(zoom)
        d.clear.click()
        d.ok.click()
        other = self.window()
        self.assertEqual(self.command("放大", window=other).keys(), ())
        self.assertEqual(self.command("导出为 PDF", "导出", other).keys(), ("F9",))
        self.assertEqual(self.command("导出为 PDF", "文件", other).keys(), file_pdf.defaults)
        d = self.dialog = self.open_dialog()
        d.reset_all.click()
        self.assertEqual(d.pending[zoom], ("Ctrl+=", "Ctrl++"))
        self.assertEqual(d.pending[styled_pdf], ())
        d.ok.click()
        self.assertEqual(zoom.keys(), zoom.defaults)
        self.assertEqual(styled_pdf.keys(), ())
        self.assertFalse(self.win.settings.contains(zoom.setting))

    def test_about_shortcut_survives_rename_and_can_be_reset(self):
        old = "keymap/帮助 %2F 关于墨页"
        self.win.settings.setValue(old, "F9")
        self.win.keymap.load()
        about = self.command("关于 Markleaf", "帮助")
        self.assertEqual(about.keys(), ("F9",))
        self.dialog.reject()
        self.dialog = self.open_dialog()
        self.select(about)
        self.dialog.reset.click()
        self.dialog.ok.click()
        self.assertFalse(self.win.settings.contains(old))
        self.assertEqual(about.keys(), ())

    def test_legacy_override_and_menu_only_action(self):
        self.dialog.reject()
        self.win.settings.setValue("bindings/导出为 PDF…", "Ctrl+Alt+W")
        self.win.keymap.load()
        self.assertEqual(self.command("导出为 PDF", "文件").keys(), ("Ctrl+Alt+W",))
        self.assertEqual(self.command("导出为 PDF", "导出").keys(), ())
        d = self.dialog = self.open_dialog()
        d.reset_all.click()
        command = self.command("阅读与预览显示代码行号")
        self.record(command, Qt.Key_F9)
        d.ok.click()
        self.assertFalse(self.win.settings.contains("bindings/导出为 PDF…"))
        self.win.toggle_focus()
        self.win.activateWindow()
        self.app.processEvents()
        old = command.action.isChecked()
        QTest.keyClick(self.win.editor, Qt.Key_F9)
        self.assertNotEqual(command.action.isChecked(), old)

    def test_language_action_respects_reading_mode(self):
        cmd = self.command("代码块语言 / Kotlin")
        self.record(cmd, Qt.Key_F9)
        self.dialog.ok.click()
        self.win.activateWindow()
        self.win.set_mode(2)
        self.app.processEvents()
        self.assertFalse(cmd.action.isEnabled())
        QTest.keyClick(self.win.reader, Qt.Key_F9)
        self.assertEqual(self.win.editor.markdown(), "")
        self.win.set_mode(0)
        QTest.keyClick(self.win.editor, Qt.Key_F9)
        self.assertIn("kotlin", self.win.editor.markdown())
