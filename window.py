"""Window layout, keyboard commands and views shared by all documents."""
from bisect import bisect_right
from functools import partial
import re

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication, QFrame, QLabel, QMainWindow, QMenuBar, QMessageBox, QSizePolicy, QStackedWidget,
    QToolButton, QWidget,
)

from editor import Editor
from findbar import FindBar
from icons import icon
from render import Reader, parser
from ui import Sidebar, column, recolor, row, stylesheet, tool


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.dark = settings.value("dark", False, type=bool)
        self.size_px = max(12, min(32, settings.value("size", 17, type=int)))
        self.mode = 0
        self.focus_mode = False
        self.sidebar_on = settings.value("sidebar", True, type=bool)
        self.headings = []
        self.markdown_parser = parser()
        self.setWindowIcon(icon("logo", size=64))
        self.editor = Editor()
        self.reader = Reader()
        self.sidebar = Sidebar()
        self.sidebar.jump.connect(self.navigate)
        self.sidebar.create.connect(self.new)
        self.sidebar.choose.connect(self.choose_folder)
        self.sidebar.picked.connect(self.open_file)
        self.sidebar.theme.connect(self.toggle_theme)
        self.sidebar.help.connect(self.guide)

        central = QWidget()
        self.setCentralWidget(central)
        layout = row(central)
        layout.addWidget(self.sidebar)
        body = QWidget()
        layout.addWidget(body, 1)
        main = column(body)
        self.header = self._make_header()
        main.addWidget(self.header)
        self.find = FindBar(self.editor)
        main.addWidget(self.find)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.editor)
        self.pages.addWidget(self.reader)
        main.addWidget(self.pages, 1)
        self.footer = self._make_footer()
        main.addWidget(self.footer)
        self._menus()
        self.editor.cursorPositionChanged.connect(self.position_changed)
        self.editor.tables.activeChanged.connect(self.position_changed)
        self.editor.zoomRequested.connect(self.zoom)
        self.update_theme()
        self._layout_state()
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1200, int(screen.width()*.89)), min(860, int(screen.height()*.88)))
        if settings.contains("window"):
            self.restoreGeometry(settings.value("window"))

    def _make_header(self):
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(56)
        bar = row(header, (13, 0, 16, 0), 4)
        bar.addWidget(tool("panel", "显示或隐藏侧栏  Ctrl+Shift+L", self.toggle_sidebar))
        self.menus = QMenuBar()
        self.menus.setNativeMenuBar(False)
        self.menus.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        bar.addWidget(self.menus, 1, Qt.AlignmentFlag.AlignVCenter)
        bar.addWidget(tool("save", "保存  Ctrl+S", self.save))
        bar.addWidget(tool("find", "查找  Ctrl+F", self.open_find))
        bar.addSpacing(6)
        segment = QFrame()
        segment.setObjectName("modes")
        buttons = row(segment, (3, 3, 3, 3), 1)
        self.mode_buttons = []
        for index, (art, title, tip) in enumerate([
            ("edit", "编辑", "即时排版"), ("source", "源码", "切换源码  Ctrl+/"),
            ("read", "阅读", "切换阅读  Ctrl+Shift+R"),
        ]):
            b = tool(art, tip, partial(self.set_mode, index), " " + title, True, 16)
            b.setChecked(index == 0)
            self.mode_buttons.append(b)
            buttons.addWidget(b)
        bar.addWidget(segment, 0, Qt.AlignmentFlag.AlignVCenter)
        return header

    def _make_footer(self):
        footer = QFrame()
        footer.setFixedHeight(38)
        footer.setObjectName("footer")
        bar = row(footer, (19, 0, 12, 0), 18)
        self.doc_label = QLabel()
        self.doc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.doc_label.setMinimumWidth(35)
        self.count = QLabel()
        self.position = QLabel()
        self.encoding = QLabel()
        self.scale = tool(None, "恢复默认字号", lambda: self.zoom(0))
        bar.addWidget(self.doc_label, 1)
        for label in (self.count, self.position, self.encoding, self.scale):
            bar.addWidget(label)
        bar.addWidget(tool("focus", "专注模式  F8", self.toggle_focus, size=16))
        return footer

    def _menus(self):
        def command(label, shortcut, handler, *, editable=False):
            action = QAction(label, self)
            if shortcut:
                action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(lambda: handler())
            # Window-owned actions keep their shortcuts even when the bar is hidden.
            self.addAction(action)
            menu.addAction(action)
            if editable:
                self.edit_actions.append(action)
            return action

        self.edit_actions = []
        ed = self.editor
        menu = self.menus.addMenu("文件")
        command("新建", "Ctrl+N", self.new)
        command("打开…", "Ctrl+O", self.open_file)
        command("打开文件夹…", "Ctrl+Shift+O", self.choose_folder)
        self.recent_menu = menu.addMenu("最近打开")
        menu.addSeparator()
        command("保存", "Ctrl+S", self.save)
        command("另存为…", "Ctrl+Shift+S", partial(self.save, True))
        menu.addSeparator()
        command("导出为 PDF…", "Ctrl+P", partial(self.export, "pdf"))
        command("导出为 HTML…", None, partial(self.export, "html"))
        menu.addSeparator()
        command("退出", "Ctrl+Q", self.close)
        menu = self.menus.addMenu("编辑")
        for title, key, func in [
            ("撤销", "Ctrl+Z", ed.undo), ("重做", "Ctrl+Y", ed.redo),
            ("剪切", "Ctrl+X", ed.cut), ("复制", "Ctrl+C", ed.copy),
            ("粘贴", "Ctrl+V", ed.paste), ("全选", "Ctrl+A", ed.selectAll),
        ]:
            # Let Qt route standard shortcuts to the focused control (including find fields).
            menu.addAction(title + "\t" + key, lambda checked=False, fn=func: self._edit_menu(fn))
        menu.addSeparator()
        command("查找", "Ctrl+F", self.open_find)
        command("替换", "Ctrl+H", partial(self.open_find, True))
        menu = self.menus.addMenu("段落")
        for n in range(7):
            command(f"{n} 级标题" if n else "正文", f"Ctrl+{n}",
                    partial(ed.blocks, "#" * n + " " if n else ""), editable=True)
        menu.addSeparator()
        for name, key, prefix in [
            ("有序列表", "Ctrl+Shift+7", "1. "), ("无序列表", "Ctrl+Shift+8", "- "),
            ("任务列表", "Ctrl+Shift+X", "- [ ] "), ("引用", "Ctrl+Shift+Q", "> "),
        ]:
            command(name, key, partial(ed.blocks, prefix), editable=True)
        menu.addSeparator()
        command("代码块", "Ctrl+Shift+K", ed.code_block, editable=True)
        self.edit_actions.append(ed.add_language_menu(menu).menuAction())
        command("表格…", "Ctrl+T", ed.tables.open_picker, editable=True)
        command("分隔线", None, partial(ed.insert_block, "---\n"), editable=True)
        menu = self.menus.addMenu("格式")
        for label, key, token in [
            ("加粗", "Ctrl+B", "**"), ("斜体", "Ctrl+I", "*"),
            ("删除线", "Alt+Shift+5", "~~"), ("行内代码", "Ctrl+`", "`"),
        ]:
            command(label, key, partial(ed.wrap, token), editable=True)
        command("链接", "Ctrl+K", partial(ed.wrap, "[", "](https://)", "链接文字"), editable=True)
        command("图片…", "Ctrl+Shift+I", self.insert_image, editable=True)
        menu = self.menus.addMenu("视图")
        command("切换侧栏", "Ctrl+Shift+L", self.toggle_sidebar)
        command("切换源码模式", "Ctrl+/", lambda: self.set_mode(0 if self.mode == 1 else 1))
        command("切换阅读模式", "Ctrl+Shift+R", lambda: self.set_mode(0 if self.mode == 2 else 2))
        command("专注模式", "F8", self.toggle_focus)
        command("切换明暗主题", "Ctrl+Shift+D", self.toggle_theme)
        menu.addSeparator()
        command("放大", "Ctrl+=", partial(self.zoom, 1)).setShortcuts(["Ctrl+=", "Ctrl++"])
        command("缩小", "Ctrl+-", partial(self.zoom, -1))
        command("默认字号", None, partial(self.zoom, 0))
        menu = self.menus.addMenu("帮助")
        command("使用指南", "F1", self.guide)
        command("关于墨页", None, lambda: QMessageBox.about(
            self, "关于墨页", "墨页  1.0\n\n本地 Markdown 编辑器\n使用 Python、PySide6、markdown-it-py 和 Pygments 构建。"))

    def _edit_menu(self, func):
        if self.editor.tables.current and func.__name__ in ("copy", "cut", "paste", "selectAll"):
            getattr(self.editor.tables.current.cell, func.__name__)()
        elif self.mode == 2:
            if func.__name__ in ("copy", "selectAll"):
                getattr(self.reader, func.__name__)()
        else:
            func()

    def open_find(self, replace=False):
        self.editor.tables.to_source()
        if self.mode == 2:
            self.set_mode(0)
        self.find.open_search(replace)

    def position_changed(self):
        grid = self.editor.tables.current
        if grid:
            line = grid.model.start
            self.position.setText(f"表格  第 {grid.row+1} 行，{grid.col+1} 列")
        else:
            cursor = self.editor.textCursor()
            line = cursor.blockNumber()
            self.position.setText(f"第 {line+1} 行，{cursor.columnNumber()+1} 列")
        if self.headings and self.mode != 2:
            active = max(0, bisect_right(self.headings, line, key=lambda h: h[0])-1)
            if self.sidebar.outline.currentRow() != active:
                self.sidebar.outline.setCurrentRow(active)

    def analyze(self):
        text = self.editor.markdown()
        characters = len(re.findall(r"[^\W_]", text))
        self.count.setText(f"{characters:,} 字")
        headings = []
        tokens = self.markdown_parser.parse(text)
        for i, token in enumerate(tokens):
            if token.type == "heading_open":
                label = "".join(t.content for t in tokens[i+1].children).strip()
                headings.append((token.map[0], int(token.tag[1]), label or "未命名标题"))
        if headings != self.headings:
            self.headings = headings
            self.sidebar.headings(headings)
        self.position_changed()

    def navigate(self, index):
        if 0 <= index < len(self.headings):
            if self.mode == 2:
                self.reader.jump(index)
            else:
                self.editor.jump(self.headings[index][0])

    def _layout_state(self):
        self.sidebar.setVisible(self.sidebar_on and not self.focus_mode)
        self.header.setVisible(not self.focus_mode)
        self.footer.setVisible(not self.focus_mode)
        QTimer.singleShot(0, self._resize_paper)

    def _resize_paper(self):
        width = self.pages.width()
        gap = max(22, min(66, width // 14), (width - 790) // 2)
        for button in self.mode_buttons:
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if width < 735 else
                                      Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        for widget in (self.reader, self.editor):
            widget.setViewportMargins(gap, 32 if self.height() >= 650 else 18, gap - 8, 16)
        if hasattr(self, "doc"):
            self.update_label()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "pages"):
            self._resize_paper()

    def toggle_sidebar(self):
        self.sidebar_on = not self.sidebar_on
        self._layout_state()

    def toggle_focus(self):
        self.focus_mode = not self.focus_mode
        self._layout_state()
        self.pages.currentWidget().setFocus()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            if self.find.isVisible():
                self.find.dismiss()
                return
            if self.focus_mode:
                self.toggle_focus()
                return
            if self.mode == 2:
                self.set_mode(0)
                return
        super().keyPressEvent(event)

    def toggle_theme(self):
        self.dark = not self.dark
        self.update_theme()

    def update_theme(self):
        self.setStyleSheet(stylesheet(self.dark))
        self.sidebar.setProperty("dark", self.dark)
        self.sidebar.art.setProperty("dark", self.dark)
        self.sidebar.art.update()
        self.sidebar.theme_button.setProperty("art", "sun" if self.dark else "moon")
        self.sidebar.theme_button.setText(" 浅色模式" if self.dark else " 深色模式")
        for button in self.findChildren(QToolButton):
            recolor(button, self.dark)
        self.refresh_page()

    def zoom(self, step):
        self.size_px = max(12, min(32, self.size_px + step)) if step else 17
        self.refresh_page()

    def refresh_page(self):
        self.scale.setText(f"{round(self.size_px/17*100)}%")
        self.editor.apply_style(self.size_px, self.dark, self.mode == 1)
        if self.mode == 2:
            scroll = self.reader.verticalScrollBar()
            ratio = scroll.value() / max(1, scroll.maximum())
            self.reader.display(self.editor.markdown(), self.base(), self.dark, self.size_px)
            scroll.setValue(round(ratio * scroll.maximum()))

    def set_mode(self, mode):
        self.editor.tables.to_source()
        old = self.pages.currentWidget().verticalScrollBar()
        ratio = old.value() / max(old.maximum(), 1)
        if mode == 2:
            self.find.reset()
        self.mode = mode
        self.position.setVisible(mode != 2)
        self.pages.setCurrentIndex(1 if mode == 2 else 0)
        for i, b in enumerate(self.mode_buttons):
            b.setChecked(i == mode)
            recolor(b, self.dark)
        for action in self.edit_actions:
            action.setEnabled(mode != 2)
        self.refresh_page()
        page = self.pages.currentWidget()
        scroll = page.verticalScrollBar()
        scroll.setValue(round(ratio * scroll.maximum()))
        page.setFocus()
