import os
from tempfile import TemporaryDirectory
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import QAbstractAnimation, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main import AppWindow
from storage import Document


class SidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = self.enterContext(TemporaryDirectory())
        self.open_window()
        self.addCleanup(self.close_window)

    def open_window(self):
        self.win = AppWindow(self.root)
        self.win.resize(1120, 780)
        self.win.show()
        self.win.activateWindow()
        self.win.editor.setFocus()
        self.app.processEvents()

    def close_window(self):
        self.win.close()
        self.win.deleteLater()
        self.app.processEvents()

    def assert_sidebar_width(self, width):
        w = self.win
        # Wait for the layout to settle, including when a slide reverses.
        for _ in range(40):
            QTest.qWait(25)
            if (w._sidebar_slide.state() == QAbstractAnimation.State.Stopped
                    and w.sidebar.isVisible() == bool(width)
                    and w.width() - w.splitter.width() == width):
                break
        self.assertEqual(w.width() - w.splitter.width(), width)
        self.assertEqual(w.sidebar.isVisible(), bool(width))
        self.assertEqual(w.sidebar.collapse_button.isVisible(), bool(width))
        self.assertEqual(w.expand_sidebar_button.isVisible(), not width and not w.focus_mode)

    def test_buttons_reclaim_space_and_preserve_outline(self):
        w = self.win
        w.load(Document("".join(f"# Chapter {i}\n" for i in range(60))))
        w.sidebar.switch(0)
        self.assert_sidebar_width(280)
        w.navigate(28)
        self.app.processEvents()
        scroll = w.sidebar.outline.verticalScrollBar().value()
        self.assertGreater(scroll, 0)
        QTest.mouseClick(w.sidebar.collapse_button, Qt.LeftButton)
        self.assert_sidebar_width(0)
        QTest.mouseClick(w.expand_sidebar_button, Qt.LeftButton)
        self.assert_sidebar_width(280)
        self.assertTrue(w.sidebar.tabs[0].isChecked())
        self.assertEqual(w.sidebar.outline.currentRow(), 28)
        self.assertEqual(w.sidebar.outline.verticalScrollBar().value(), scroll)

    def test_switching_tabs_keeps_sidebar_and_editor_widths(self):
        w = self.win
        self.assert_sidebar_width(280)
        editor_width = w.editor.viewport().width()
        for index in (2, 0, 1, 3, 2):
            with self.subTest(tab=w.sidebar.tabs[index].text()):
                QTest.mouseClick(w.sidebar.tabs[index], Qt.LeftButton)
                self.app.processEvents()
                self.assertTrue(w.sidebar.tabs[index].isChecked())
                self.assertEqual(w.sidebar.width(), 280)
                self.assertEqual(w.sidebar.panel.width(), 280)
                self.assertEqual(w.editor.viewport().width(), editor_width)

    def test_shortcut_and_menu_restore_versions_panel(self):
        w = self.win
        w.set_mode(2)
        w.workspace.show(3)
        self.assert_sidebar_width(280)
        QTest.keyClick(w.reader, Qt.Key_L, Qt.ControlModifier | Qt.ShiftModifier)
        self.assert_sidebar_width(0)
        action = next(a for a in w.actions() if a.text() == "切换侧栏")
        action.trigger()
        self.assert_sidebar_width(280)
        self.assertTrue(w.reader.isVisible())
        self.assertTrue(w.sidebar.tabs[3].isChecked())
        action.setShortcut("F11")
        for button in (w.sidebar.collapse_button, w.expand_sidebar_button):
            self.assertIn("F11", button.toolTip())
            self.assertEqual(button.accessibleName(), button.toolTip())

    def test_split_preview_keeps_both_panes_visible(self):
        w = self.win
        w.tabs.preview()
        self.assert_sidebar_width(280)
        before = w.splitter.sizes()
        w.toggle_sidebar()
        self.assert_sidebar_width(0)
        for new, old in zip(w.splitter.sizes(), before):
            self.assertGreater(new, old)
        w.toggle_sidebar()
        self.assert_sidebar_width(280)
        self.assertTrue(w.tabs.reader.isVisible())
        self.assertEqual(w.mode, 1)

    def test_reflow_preserves_reading_position_and_end_of_document(self):
        w = self.win
        w.resize(920, 690)
        w.load(Document(("A paragraph that wraps across multiple lines. " * 10 + "\n") * 30))
        self.assert_sidebar_width(280)
        scroll = w.editor.verticalScrollBar()
        initial = scroll.maximum()
        scroll.setValue(initial // 2)
        paragraph = w.editor.cursorForPosition(QPoint()).blockNumber()
        w.toggle_sidebar()
        self.assert_sidebar_width(0)
        self.assertLess(scroll.maximum(), initial)
        self.assertEqual(w.editor.cursorForPosition(QPoint()).blockNumber(), paragraph)
        scroll.setValue(scroll.maximum())
        w.toggle_sidebar()
        self.assert_sidebar_width(280)
        self.assertEqual(scroll.value(), scroll.maximum())

    def test_focus_mode_temporarily_hides_sidebar_and_reopen_restores_preference(self):
        self.win.toggle_focus()
        self.assert_sidebar_width(0)
        self.assertTrue(self.win.sidebar_on)
        self.win.toggle_focus()
        self.assert_sidebar_width(280)
        self.win.toggle_sidebar()
        self.assert_sidebar_width(0)
        self.close_window()
        self.open_window()
        self.assertFalse(self.win.sidebar_on)
        self.assert_sidebar_width(0)
        self.win.toggle_focus()
        self.assert_sidebar_width(0)
        self.win.toggle_focus()
        self.assert_sidebar_width(0)

    def test_reversing_collapse_and_opening_another_tab(self):
        w = self.win
        slide = w._sidebar_slide
        full_width = w.sidebar.width()
        w.toggle_sidebar()
        slide.setCurrentTime(slide.duration() // 2)
        self.assertTrue(0 < w.sidebar.width() < full_width)
        w.toggle_sidebar()
        self.assert_sidebar_width(280)
        w.toggle_sidebar()
        slide.setCurrentTime(slide.duration() // 2)
        w.workspace.show(3)
        self.assert_sidebar_width(280)
        self.assertTrue(w.sidebar_on)
        self.assertTrue(w.sidebar.tabs[3].isChecked())
