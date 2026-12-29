"""Window layout, keyboard commands and views shared by all documents."""
from bisect import bisect_right
from functools import cached_property, partial
import re
import sys

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPoint, Qt, QTimer, QVariantAnimation
from PySide6.QtGui import QAction, QKeySequence, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QFrame, QLabel, QMainWindow, QMenu, QMenuBar, QSizePolicy, QStackedWidget, QSplitter,
    QToolButton, QWidget,
)

from about_dialog import AboutDialog
from branding import ABOUT_TITLE
from code_theme_dialog import CodeThemeDialog
from code_themes import resolve_theme
from edit_shortcuts import EditShortcuts
from editor import Editor
from findbar import FindBar
from icons import icon
from render import Reader, parser
from rich_md import heading_title
from ui import Sidebar, column, recolor, row, stylesheet, tool


# Plain ATX headings need no inline parsing. Fall back to Markdown for block
# contexts (including lists, fences, Setext headings and TOCs) or rich titles.
_COMPLEX_BLOCK = re.compile(r"(?m)^[ \t]*(?:[<>:\[|=+-]|\d+[.)]\s|\*\s|`{3}|~{3}|\$\$)")
_ATX = re.compile(r"(?m)^ {0,3}(#{1,6})(?=[ \t]|$)(.*)$")
_RICH_TITLE = re.compile(r"[\\`*_#\[<&~^=$\x00]")


def _plain_headings(text):
    if _COMPLEX_BLOCK.search(text):
        return None
    headings = []
    row = pos = 0
    for match in _ATX.finditer(text):
        title = match[2].strip()
        if _RICH_TITLE.search(title):
            return None
        row += text.count("\n", pos, match.start())
        pos = match.end()
        headings.append((row, len(match[1]), title or "未命名标题"))
    return headings


def _outline_tokens(state):
    # Keep the block parser's source positions and reference definitions.
    # Footnotes can move headings, so let that plugin see the full document.
    if not state.env.get("outline_only") or "footnotes" in state.env:
        return
    state.tokens = [
        token for i, token in enumerate(state.tokens)
        if token.type in ("heading_open", "heading_close", "moye_toc") or "heading" in token.meta
        or (token.type == "inline" and i and state.tokens[i-1].type == "heading_open")
    ]


class Window(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.dark = settings.value("dark", False, type=bool)
        saved_theme = settings.value("codeTheme", "default", type=str)
        self.code_theme_id = resolve_theme(saved_theme, self.dark).key
        self.size_px = max(12, min(32, settings.value("size", 17, type=int)))
        self.mode = 0
        self.focus_mode = False
        self.sidebar_on = settings.value("sidebar", True, type=bool)
        self.headings = []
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
        self.sidebar.collapse.connect(self.toggle_sidebar)
        self._sidebar_slide = QVariantAnimation(self)
        self._sidebar_slide.setDuration(200)
        self._sidebar_slide.setEasingCurve(QEasingCurve.Type.InOutCubic)
        self._sidebar_slide.setStartValue(0.0)
        self._sidebar_slide.setEndValue(1.0)
        self._sidebar_slide.valueChanged.connect(self._slide_sidebar)
        self._sidebar_anchors = []
        self._sidebar_slide.finished.connect(self._sidebar_anchors.clear)

        central = QWidget()
        self.setCentralWidget(central)
        layout = row(central)
        layout.addWidget(self.sidebar)
        body = QWidget()
        layout.addWidget(body, 1)
        main = column(body)
        self.header = self._make_header()
        main.addWidget(self.header)
        self.tabstrip = QFrame()
        self.tabstrip.setObjectName("documents")
        main.addWidget(self.tabstrip)
        self.breadcrumbs = QFrame()
        self.breadcrumbs.setObjectName("breadcrumbs")
        self.crumbs = row(self.breadcrumbs, (16, 1, 12, 3), 3)
        self.breadcrumbs.hide()
        main.addWidget(self.breadcrumbs)
        self.find = FindBar(self.editor)
        main.addWidget(self.find)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.editor)
        self.pages.addWidget(self.reader)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.addWidget(self.pages)
        self.splitter.splitterMoved.connect(self._resize_paper)
        main.addWidget(self.splitter, 1)
        self.footer = self._make_footer()
        main.addWidget(self.footer)
        self._menus()
        compact = QMenu(self.compact_menu)
        compact.addActions(self.menus.actions())
        self.compact_menu.setMenu(compact)
        self.sidebar.viewChanged.connect(lambda _: QTimer.singleShot(0, self._resize_paper))
        self.editor.cursorPositionChanged.connect(self.position_changed)
        self.editor.tables.activeChanged.connect(self.position_changed)
        self.editor.zoomRequested.connect(self.zoom)
        self._layout_state()
        screen = QApplication.primaryScreen().availableGeometry()
        self.resize(min(1200, int(screen.width()*.89)), min(860, int(screen.height()*.88)))
        if settings.contains("window"):
            self.restoreGeometry(settings.value("window"))

    def _make_header(self):
        header = QFrame()
        header.setObjectName("header")
        header.setFixedHeight(56)
        bar = row(header, spacing=4)
        self.expand_sidebar_button = tool("expand", "展开侧栏  Ctrl+Shift+L", self.toggle_sidebar)
        bar.addWidget(self.expand_sidebar_button)
        self.menus = QMenuBar()
        self.menus.setNativeMenuBar(False)
        self.menus.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.compact_menu = QToolButton()
        self.compact_menu.setText("菜单")
        self.compact_menu.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.compact_menu.hide()
        bar.addWidget(self.compact_menu)
        bar.addWidget(self.menus, 1, Qt.AlignmentFlag.AlignVCenter)
        bar.addStretch(0)
        bar.addWidget(tool("save", "保存  Ctrl+S", self.save_focused))
        bar.addWidget(tool("find", "查找  Ctrl+F", self.open_find))
        bar.addSpacing(6)
        segment = QFrame()
        segment.setObjectName("modes")
        segment.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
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
        bar = row(footer, (14, 0, 10, 0), 13)
        self.doc_label = QLabel()
        self.doc_label.setTextFormat(Qt.TextFormat.PlainText)
        self.doc_label.setMinimumWidth(35)
        self.count = QLabel()
        self.position = QLabel()
        self.encoding = QLabel()
        self.scale = tool(None, "恢复默认字号", lambda: self.zoom(0))
        bar.addWidget(self.doc_label, 1)
        self.git_status = tool("git", "版本管理  Ctrl+Shift+G", lambda: self.workspace.show(3),
                               " Git", size=15)
        self.git_status.hide()
        bar.addWidget(self.git_status)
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
        command("新建知识库…", None, lambda: self.workspace.action("newLibrary"))
        command("打开知识库…", "Ctrl+Alt+O", lambda: self.workspace.action("openLibrary"))
        command("新建页面…", "Ctrl+Alt+N", lambda: self.workspace.action("new"))
        command("新建子页面…", None, lambda: self.workspace.action("child", self.doc.path))
        command("导入 Markdown 文件…", None, lambda: self.workspace.action("import"))
        command("导入文件夹…", None, lambda: self.workspace.action("importDir"))
        menu.addSeparator()
        command("保存", "Ctrl+S", self.save_focused)
        command("另存为…", "Ctrl+Shift+S", partial(self.save, True))
        menu.addSeparator()
        command("导出为 PDF…", "Ctrl+Alt+P", partial(self.export, "pdf"))
        command("导出为 HTML…", None, partial(self.export, "html"))
        command("导出为 Markdown…", None, partial(self.export, "md"))
        menu.addSeparator()
        command("退出", "Ctrl+Q", self.close)
        menu = self.menus.addMenu("编辑")
        self.edit_shortcuts = EditShortcuts(self, command)
        menu.addSeparator()
        command("查找", "Ctrl+F", self.open_find)
        command("替换", "Ctrl+H", partial(self.open_find, True))
        command("搜索知识库", "Ctrl+Shift+F", lambda: self.workspace.action("search"))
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
        command("代码主题…", None, self.choose_code_theme)
        menu.addSeparator()
        command("放大", "Ctrl+=", partial(self.zoom, 1)).setShortcuts(["Ctrl+=", "Ctrl++"])
        command("缩小", "Ctrl+-", partial(self.zoom, -1))
        command("默认字号", None, partial(self.zoom, 0))
        menu.addSeparator()
        command("知识库页面", None, lambda: self.workspace.show(2))
        command("刷新知识库", "F5", lambda: self.workspace.action("refresh"))
        menu = self.menus.addMenu("版本")
        command("版本管理", "Ctrl+Shift+G", lambda: self.workspace.show(3))
        command("当前文稿的修改…", None, lambda: self.workspace.action("diff", self.doc.path))
        command("当前文稿的历史…", None, lambda: self.workspace.action("history", self.doc.path))
        command("仓库历史…", None, lambda: self.workspace.git.history())
        menu.addSeparator()
        command("提交修改…", None, lambda: self.workspace.git_command("commit"))
        command("拉取", None, lambda: self.workspace.git_command("pull"))
        command("推送", "Ctrl+Shift+P", lambda: self.workspace.git_command("push"))
        command("同步", None, lambda: self.workspace.git_command("sync"))
        menu.addSeparator()
        command("初始化仓库…", None, lambda: self.workspace.git_command("init_repo"))
        command("克隆仓库…", None, lambda: self.workspace.action("clone"))
        menu = self.menus.addMenu("设置")
        command("Git 设置…", None, lambda: self.workspace.git_command("configure"))
        if sys.platform == "win32":
            from association_dialog import AssociationDialog
            command(".md 文件关联…", None, lambda: AssociationDialog(self).exec())
        menu = self.menus.addMenu("帮助")
        command("使用指南", "F1", self.guide)
        command(ABOUT_TITLE, None, lambda: AboutDialog(self).exec())

    def open_find(self, replace=False):
        self.editor.tables.to_source()
        if self.mode == 2:
            self.set_mode(0)
        self.editor.unfold()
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

    @cached_property
    def markdown_parser(self):
        md = parser()
        md.core.ruler.after("block", "outline", _outline_tokens)
        return md

    def _outline(self, text):
        toc_rows = set()
        headings = _plain_headings(text)
        if headings is not None:
            return headings, toc_rows
        headings = []
        tokens = self.markdown_parser.parse(text, {"outline_only": True})
        for i, token in enumerate(tokens):
            if token.type == "heading_open" or "heading" in token.meta:
                label = heading_title(tokens, i)
                headings.append((token.map[0], int(token.tag[1]), label or "未命名标题"))
            elif token.type == "moye_toc" and token.level == 0:
                toc_rows.add(token.map[0])
        return headings, toc_rows

    def analyze(self):
        text = self.editor.markdown()
        characters = len(re.findall(r"[^\W_]", text))
        self.count.setText(f"{characters:,} 字")
        headings, toc_rows = ([], set()) if self.editor.layout_pending else self._outline(text)
        self.editor.set_tocs(toc_rows, headings)
        if headings != self.headings:
            self.headings = headings
            self.sidebar.headings(headings)
        self.position_changed()
        if hasattr(self, "tools"):
            self.tools.margin.refresh()

    def navigate(self, index):
        if 0 <= index < len(self.headings):
            if self.mode == 2:
                self.reader.jump(index)
            else:
                self.editor.jump(self.headings[index][0])

    def _set_sidebar_fraction(self, fraction):
        self.sidebar.set_fraction(fraction)
        self.sidebar.setVisible(fraction > 0)
        self.expand_sidebar_button.setVisible(fraction == 0)
        # Ease the menu into place before the expand button takes up its space.
        bar = self.header.layout()
        button_space = self.expand_sidebar_button.sizeHint().width() + bar.spacing()
        gap = round(button_space * (1 - fraction)) if fraction else 0
        bar.setContentsMargins(13 + gap, 0, 16, 0)

    def _slide_sidebar(self, fraction):
        self._set_sidebar_fraction(fraction)
        self.centralWidget().layout().activate()
        self._resize_paper()
        for view, cursor, top in self._sidebar_anchors:
            if view.isVisible() and cursor.document() is view.document():
                bar = view.verticalScrollBar()
                bar.setValue(bar.value() + view.cursorRect(cursor).top() - top)

    def _layout_state(self):
        # Startup, focus mode and direct navigation must apply immediately.
        self._sidebar_slide.stop()
        self._sidebar_anchors.clear()
        self._set_sidebar_fraction(1.0 if self.sidebar_on and not self.focus_mode else 0.0)
        self.header.setVisible(not self.focus_mode)
        self.tabstrip.setVisible(not self.focus_mode)
        self.breadcrumbs.setVisible(not self.focus_mode and self.crumbs.count() > 0)
        self.footer.setVisible(not self.focus_mode)
        QTimer.singleShot(0, self._resize_paper)

    def _resize_paper(self):
        width = self.pages.width()
        gap = max(27, min(66, width // 14), (width - self.settings.value("paperWidth", 790, type=int)) // 2)
        width = self.header.width()
        menu_width = self.menus.sizeHint().width()
        self.menus.setVisible(width >= menu_width + 280)
        self.compact_menu.setVisible(width < menu_width + 280)
        for button in self.mode_buttons:
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if width < menu_width + 410 else
                                      Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        top = 32 if self.height() >= 650 else 18
        numbers = self.tools.margin.number_width if hasattr(self, "tools") else 0
        self.reader.setViewportMargins(gap, top, gap - 8, 16)
        self.editor.setViewportMargins(max(gap, numbers), top, gap - 8, 16)
        if hasattr(self, "doc"):
            self.update_label()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "pages"):
            self._resize_paper()

    def toggle_sidebar(self):
        if self.focus_mode:
            return
        self.sidebar_on = not self.sidebar_on
        if not self.isVisible():
            self._layout_state()
            return
        if not self.sidebar_on and self.sidebar.isAncestorOf(self.focusWidget()):
            self.pages.currentWidget().setFocus()
        # Anchor visible text, since Qt estimates scrollbar ranges during reflow.
        if self._sidebar_slide.state() == QAbstractAnimation.State.Stopped:
            for view in (self.pages.currentWidget(), self.tabs.other, self.tabs.reader):
                bar = view.verticalScrollBar()
                if view.isVisible() and bar.value():
                    cursor = view.cursorForPosition(QPoint(0, 0))
                    if bar.value() == bar.maximum():
                        cursor.movePosition(QTextCursor.MoveOperation.End)
                    self._sidebar_anchors.append((view, cursor, view.cursorRect(cursor).top()))
        direction = QAbstractAnimation.Direction
        self._sidebar_slide.setDirection(direction.Forward if self.sidebar_on else direction.Backward)
        self._sidebar_slide.start()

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

    @property
    def code_theme(self):
        return resolve_theme(self.code_theme_id, self.dark)

    def choose_code_theme(self):
        dialog = CodeThemeDialog(self.code_theme_id, self.dark, self)
        dialog.applied.connect(self.set_code_theme)
        dialog.exec()
        dialog.deleteLater()

    def set_code_theme(self, theme_id):
        key = resolve_theme(theme_id, self.dark).key
        self.settings.setValue("codeTheme", key)
        self.settings.sync()
        # Explorer can open several documents in separate windows in this app.
        for window in QApplication.topLevelWidgets():
            if (isinstance(window, Window) and window.settings.fileName() == self.settings.fileName()
                    and window.code_theme_id != key):
                window.code_theme_id = key
                window.refresh_page()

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
        if hasattr(self, "tabs"):
            self.tabs.style()

    def zoom(self, step):
        self.size_px = max(12, min(32, self.size_px + step)) if step else 17
        self.refresh_page()

    def refresh_page(self):
        self.scale.setText(f"{round(self.size_px/17*100)}%")
        self.editor.apply_style(self.size_px, self.dark, self.mode == 1, code_theme=self.code_theme)
        if hasattr(self, "tools"):
            self.tools.margin.refresh()
        if hasattr(self, "tabs"):
            self.tabs.refresh_styles()
        if self.mode == 2:
            scroll = self.reader.verticalScrollBar()
            ratio = scroll.value() / max(1, scroll.maximum())
            self._display_reader()
            self.reader.restore_ratio(ratio)

    def _display_reader(self, *, reuse=False):
        self.reader.display(self.editor.markdown(), self.base(), self.dark, self.size_px,
                            code_theme=self.code_theme, html_context=self.editor.html_context,
                            reuse=reuse)

    def _select_mode(self, mode):
        self.mode = mode
        self.position.setVisible(mode != 2)
        self.pages.setCurrentIndex(1 if mode == 2 else 0)
        for i, b in enumerate(self.mode_buttons):
            b.setChecked(i == mode)
            recolor(b, self.dark)
        for action in self.edit_actions:
            action.setEnabled(mode != 2)

    def set_mode(self, mode):
        self.editor.tables.to_source()
        old = self.pages.currentWidget().verticalScrollBar()
        ratio = old.value() / max(old.maximum(), 1)
        if mode == 2:
            self.find.reset()
        self._select_mode(mode)
        if mode == 2:
            # A view switch doesn't change the style of the now hidden editor.
            self.editor.queue_layout()
            self._display_reader(reuse=True)
            self.reader.restore_ratio(ratio)
        else:
            self.refresh_page()
            scroll = self.editor.verticalScrollBar()
            scroll.setValue(round(ratio * scroll.maximum()))
        self.pages.currentWidget().setFocus()
