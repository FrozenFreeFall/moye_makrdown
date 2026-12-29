"""Shared widgets and colour themes."""
from pathlib import Path

from PySide6.QtCore import QDir, QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QFileSystemModel, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPushButton,
    QStackedWidget, QToolButton, QTreeView, QVBoxLayout, QWidget,
)
from branding import APP_NAME
from icons import icon


def row(parent, margins=(0, 0, 0, 0), spacing=0):
    layout = QHBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def column(parent, margins=(0, 0, 0, 0), spacing=0):
    layout = QVBoxLayout(parent)
    layout.setContentsMargins(*margins)
    layout.setSpacing(spacing)
    return layout


def tool(name, tip, callback, label="", check=False, size=18):
    b = QToolButton()
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setProperty("art", name)
    b.setIconSize(QSize(size, size))
    if label:
        b.setText(label)
        b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    b.setCheckable(check)
    b.clicked.connect(lambda: callback())
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    return b


def recolor(button, dark):
    if name := button.property("art"):
        color = ("#75cfba" if dark else "#16786c") if button.isChecked() else (
            "#c2cecd" if dark else "#526260")
        button.setIcon(icon(name, color, button.iconSize().width()))


class Hills(QWidget):
    """A small riverside vignette at the foot of the sidebar."""
    def __init__(self):
        super().__init__()
        self.setFixedHeight(152)
        self.svg = QSvgRenderer(b"""
        <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 152">
          <defs>
            <linearGradient id="mist" x2="0" y2="1">
              <stop stop-color="#aecfc7"/><stop offset="1" stop-color="#aecfc7" stop-opacity="0"/>
            </linearGradient>
            <linearGradient id="ridge" x2="0" y2="1">
              <stop stop-color="#64a497"/><stop offset="1" stop-color="#98bcb4" stop-opacity=".03"/>
            </linearGradient>
          </defs>
          <circle cx="162" cy="49" r="17" fill="#edb994" opacity=".72"/>
          <path fill="url(#mist)" d="M0 51L18 42Q26 41 34 48L51 55L63 54L76 60L93 63L105 61L121 65L144 58Q149 54 153 57L174 61L197 52L201 54L226 39L240 36V95H0Z"/>
          <path fill="url(#mist)" d="M240 50L222 56L202 68L196 67L172 74L151 77L136 83L111 84L97 90L240 101Z"/>
          <path fill="url(#ridge)" opacity=".74" d="M0 34L14 41L28 54L45 58L58 67L74 70L82 75L104 81L121 83L157 93L0 103Z"/>
          <path fill="url(#ridge)" opacity=".86" d="M240 65L219 77L211 78L201 85L190 88L166 95L147 96L121 102L240 112Z"/>
          <path fill="url(#ridge)" d="M0 66L14 72L22 79L47 85L56 91L75 94L100 104L0 109Z"/>
          <path fill="#6b9b91" opacity=".35" d="M0 108L47 104L71 107L146 108L69 109L86 111L0 110ZM240 112L222 111L228 110L167 109L240 108Z"/>
          <g stroke="#61938a" fill="none" stroke-linecap="round">
            <path d="M75 33Q79 32 82 36Q84 31 90 30M97 23Q100 23 102 26Q104 23 108 23M104 42Q106 42 108 44Q109 41 113 41"/>
            <path opacity=".5" d="M56 120H86M145 125H177M100 128H124M80 137H111M179 114H223M37 115H49M5 124H29M153 134H162"/>
            <path d="M125 116L119 104M127 115L130 105"/>
          </g>
          <path fill="#497c72" d="M106 114Q120 118 145 113L139 118L114 119Z M123 113L126 106L130 113Z"/>
        </svg>""")

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setOpacity(.60 if self.property("dark") else .9)
        self.svg.render(painter)
        painter.end()


class Sidebar(QWidget):
    jump = Signal(int)
    picked = Signal(object)
    choose = Signal()
    create = Signal()
    theme = Signal()
    help = Signal()
    collapse = Signal()
    viewChanged = Signal(int)

    def __init__(self):
        super().__init__()
        # Slide a full-width panel behind the left edge without reflowing its trees.
        self.panel = QFrame(self)
        self.panel.setObjectName("sidebar")
        self._fraction = 1.0
        layout = column(self.panel)
        header = QWidget()
        header.setFixedHeight(56)
        top = row(header, (15, 0, 8, 0), 2)
        logo = QLabel()
        logo.setPixmap(icon("logo", size=32).pixmap(27, 27))
        brand = QLabel(APP_NAME)
        brand.setObjectName("brand")
        top.addWidget(logo)
        top.addSpacing(5)
        top.addWidget(brand)
        top.addStretch()
        top.addWidget(tool("open", "打开文件夹  Ctrl+Shift+O", self.choose.emit))
        top.addWidget(tool("new", "新建文稿  Ctrl+N", self.create.emit, size=20))
        self.collapse_button = tool("collapse", "收起侧栏  Ctrl+Shift+L", self.collapse.emit)
        top.addWidget(self.collapse_button)
        layout.addWidget(header)

        tabs = QFrame()
        tabs.setObjectName("tabs")
        line = row(tabs, (8, 3, 8, 3), 0)
        self.tabs = [tool("outline", "显示大纲", lambda: self.switch(0), " 大纲", True, 16),
                     tool("file", "浏览文件", lambda: self.switch(1), " 文件", True, 16),
                     tool("pages", "知识库页面", lambda: self.switch(2), " 页面", True, 16),
                     tool("git", "版本管理  Ctrl+Shift+G", lambda: self.switch(3), " 版本", True, 16)]
        for index in (2, 0, 1, 3):
            line.addWidget(self.tabs[index], 1)
        layout.addWidget(tabs)
        layout.addSpacing(10)

        self.stack = QStackedWidget()
        self.outline = QListWidget()
        self.outline.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.outline.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.outline.itemClicked.connect(lambda item: self.jump.emit(self.outline.row(item)))
        self.stack.addWidget(self.outline)

        self.files = QWidget()
        files = column(self.files, (10, 0, 10, 0), 6)
        self.folder = QPushButton("打开文件夹…")
        self.folder.clicked.connect(self.choose.emit)
        files.addWidget(self.folder)
        self.model = QFileSystemModel(self)
        self.model.setFilter(QDir.Filter.AllDirs | QDir.Filter.Files | QDir.Filter.NoDotAndDotDot)
        self.model.setNameFilters(["*.md", "*.markdown", "*.mdown", "*.txt"])
        self.model.setNameFilterDisables(False)
        self.tree = QTreeView()
        self.tree.setModel(self.model)
        self.tree.setHeaderHidden(True)
        for i in range(1, self.model.columnCount()):
            self.tree.hideColumn(i)
        self.tree.setAnimated(False)
        self.tree.setIndentation(14)
        self.tree.setUniformRowHeights(True)
        self.tree.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.tree.doubleClicked.connect(self._open)
        self.tree.setVisible(False)
        files.addWidget(self.tree, 1)
        self.recent_label = QLabel("  最近打开")
        self.recent_label.setObjectName("muted")
        self.history = QListWidget()
        self.history.setObjectName("history")
        self.history.itemClicked.connect(lambda item: self.picked.emit(Path(item.toolTip())))
        files.addSpacing(8)
        files.addWidget(self.recent_label)
        files.addWidget(self.history, 1)
        self.stack.addWidget(self.files)
        self.empty = QLabel("写下标题后，这里会显示大纲")
        self.empty.setObjectName("muted")
        self.empty.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        self.empty.setContentsMargins(0, 42, 0, 0)
        self.stack.addWidget(self.empty)
        from page_panel import PagePanel
        from git_ui import GitPanel
        self.library = PagePanel()
        self.git = GitPanel()
        self.stack.addWidget(self.library)
        self.stack.addWidget(self.git)
        layout.addWidget(self.stack, 1)
        self.art = Hills()
        layout.addWidget(self.art)
        footer = QWidget()
        footer.setFixedHeight(44)
        bottom = row(footer, (12, 0, 12, 4))
        self.theme_button = tool("moon", "切换主题", self.theme.emit, " 深色模式", size=16)
        bottom.addWidget(self.theme_button)
        bottom.addStretch()
        bottom.addWidget(tool("help", "打开使用指南", self.help.emit, size=17))
        layout.addWidget(footer)
        self.switch(2)

    def _open(self, index):
        if not self.model.isDir(index):
            self.picked.emit(Path(self.model.filePath(index)))

    def set_folder(self, folder, *, show=True):
        self.tree.setRootIndex(self.model.setRootPath(str(folder)))
        self.tree.show()
        self.history.setMaximumHeight(130)
        self.folder.setText(self.fontMetrics().elidedText(folder.name or str(folder), Qt.TextElideMode.ElideMiddle, 174))
        self.folder.setToolTip(str(folder) + "\n点击切换文件夹")
        if show:
            self.switch(1)

    def clear_folder(self):
        self.tree.hide()
        self.folder.setText("打开文件夹…")
        self.folder.setToolTip("")
        self.history.setMaximumHeight(16777215)

    def recent(self, paths):
        self.library.recents = paths
        self.history.clear()
        self.recent_label.setVisible(bool(paths))
        for path in paths:
            item = QListWidgetItem(Path(path).name)
            item.setToolTip(str(path))
            self.history.addItem(item)

    def switch(self, index):
        for n, tab in enumerate(self.tabs):
            tab.setChecked(n == index)
            recolor(tab, bool(self.property("dark")))
        self.panel.setFixedWidth(340 if index == 3 else 280)
        self.set_fraction(self._fraction)
        self.stack.setCurrentWidget((self.outline if self.outline.count() else self.empty,
                                     self.files, self.library, self.git)[index])
        self.art.setVisible(index == 0 and self.height() >= 570)
        self.viewChanged.emit(index)

    def minimumSizeHint(self):
        return self.panel.minimumSizeHint()

    def set_fraction(self, fraction):
        self._fraction = fraction
        width = round(self.panel.width() * fraction)
        self.setFixedWidth(width)
        self.panel.move(width - self.panel.width(), 0)

    def resizeEvent(self, event):
        self.panel.resize(self.panel.width(), self.height())
        self.art.setVisible(self.tabs[0].isChecked() and self.height() >= 570)
        super().resizeEvent(event)

    def headings(self, headings):
        self.outline.clear()
        for _, level, title in headings:
            item = QListWidgetItem("    " * (level-1) + title)
            item.setToolTip(title)
            item.setSizeHint(QSize(0, 35))
            if level == 1:
                font = self.font()
                font.setBold(True)
                item.setFont(font)
            self.outline.addItem(item)
        if self.tabs[0].isChecked():
            self.stack.setCurrentIndex(0 if headings else 2)


def stylesheet(dark):
    if dark:
        bg, side, fg, soft = "#202426", "#242c2e", "#dce3e4", "#a6b5b4"
        line, hover, selected, accent = "#353e41", "#313d3f", "#274841", "#75cfba"
        hint = "#425452"
    else:
        bg, side, fg, soft = "#ffffff", "#f4f7f6", "#303a3c", "#637472"
        line, hover, selected, accent = "#e5eae9", "#eaf0ef", "#dceee9", "#16786c"
        hint = "#c5e5dd"
    return f"""
        QWidget {{ color:{fg}; background:transparent; selection-background-color:{hint}; selection-color:{fg}; }}
        QMainWindow, QDialog, QMenu, QMenuBar, QTextEdit, QTextBrowser,
        QLineEdit, QToolTip, QComboBox {{ background:{bg}; }}
        QFrame#sidebar {{ background:{side}; border-right:1px solid {line}; }}
        QLabel#brand {{ font-size:19px; font-weight:bold; }}
        QFrame#aboutBanner {{ background:{side}; border-bottom:1px solid {line}; }}
        QLabel#aboutName {{ font-size:26px; font-weight:bold; }}
        QLabel#aboutVersion {{ color:{accent}; background:{selected}; font-size:12px;
            padding:2px 7px; border-radius:5px; }}
        QPushButton#website {{ color:{accent}; border:none; padding:2px 0; }}
        QPushButton#website:hover, QPushButton#website:focus {{ text-decoration:underline; }}
        QFrame#aboutFooter {{ border-top:1px solid {line}; }}
        QLabel#muted, #footer QLabel {{ color:{soft}; font-size:13px; }}
        QFrame#header {{ border-bottom:1px solid {line}; }}
        QFrame#footer {{ border-top:1px solid {line}; }}
        QFrame#tabs {{ border-bottom:1px solid {line}; }}
        QMenuBar::item {{ padding:6px 7px; border-radius:5px; }}
        QMenuBar::item:selected, QMenu::item:selected, QToolButton:hover,
        QPushButton:hover, QTreeView::item:hover, QListWidget::item:hover {{ background:{hover}; }}
        QMenu, QToolTip {{ border:1px solid {line}; padding:5px; }}
        QMenu::item {{ padding:6px 30px 6px 24px; border-radius:4px; }}
        QMenu::item:disabled, QToolButton:disabled {{ color:{soft}; }}
        QMenu::separator {{ background:{line}; height:1px; margin:5px 9px; }}
        QToolButton {{ border:none; padding:6px 7px; border-radius:6px; color:{soft}; }}
        QToolButton:checked, QTreeView::item:selected, QListWidget::item:selected {{
            background:{selected}; color:{accent}; }}
        #tabs QToolButton {{ padding:7px 3px; border-radius:0; border-bottom:2px solid transparent; }}
        #tabs QToolButton:checked {{ color:{accent}; border-bottom-color:{accent}; background:transparent; font-weight:bold; }}
        #header QFrame#modes {{ background:{side}; border-radius:7px; }}
        #modes QToolButton {{ font-size:13px; padding:5px 9px; }}
        #modes QToolButton:checked {{ background:{selected}; color:{accent}; }}
        #footer QToolButton, #sidebar > QWidget > QToolButton {{ font-size:13px; }}
        #findBar {{ border-bottom:1px solid {line}; }}
        QFrame#breadcrumbs {{ border-bottom:1px solid {line}; }}
        #breadcrumbs QToolButton, #pagePanel QToolButton {{ padding:5px 6px; font-size:13px; }}
        #pagePanel #pageFilters QToolButton {{ padding:5px 3px; }}
        #pagePanel QToolButton#libraryName {{ font-size:15px; font-weight:bold; color:{fg}; }}
        #pagePanel QToolButton#libraryName::menu-indicator {{ image:none; }}
        #pagePanel QTreeWidget {{ border:none; outline:none; }}
        #pagePanel QTreeWidget::item {{ height:32px; border-radius:5px; }}
        #pagePanel QTreeWidget::item:hover, #pageActions {{ background:{hover}; }}
        #pagePanel QTreeWidget::item:selected {{ background:{selected}; color:{accent}; }}
        #pagePanel QPushButton#newLibrary {{ background:{selected}; color:{accent}; border:none; padding:9px; }}
        QLineEdit, QPushButton, QComboBox {{ border:1px solid {line}; border-radius:5px; padding:5px 9px; }}
        QPushButton:default, QLineEdit:focus {{ border-color:{accent}; }}
        QListWidget, QTreeView, QTextEdit, QTextBrowser {{ border:none; outline:none; }}
        QListWidget {{ padding:2px 10px; }}
        QListWidget#history {{ padding:0; }}
        QListWidget#gitChanges {{ background:{side}; padding:0; }}
        QTreeView::item, QListWidget::item {{ height:32px; padding:0 10px; border-radius:6px; }}
        QTreeView::item {{ padding:0 2px; }}
        QScrollBar:vertical {{ background:transparent; width:9px; margin:0; }}
        QScrollBar:horizontal {{ background:transparent; height:9px; margin:0; }}
        QScrollBar::handle {{ background:{line}; border-radius:4px; min-height:36px; min-width:36px; }}
        QScrollBar::handle:hover {{ background:{soft}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ height:0; width:0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background:none; }}
    """
