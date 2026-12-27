"""Preview code themes using the same renderer as the reading view."""
from pathlib import Path

from pygments.token import Keyword, String
from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel, QListWidget,
    QListWidgetItem, QPushButton, QVBoxLayout,
)

from code_themes import THEMES, resolve_theme
from icons import icon
from render import Reader


SAMPLES = {
    "Kotlin": """data class Note(
    val title: String,
    val pinned: Boolean = false
)

fun main() {
    val first = Note("旅行计划", true)
    val notes = listOf(first, Note("阅读清单"))
    // 显示置顶笔记的标题
    notes.take(2).filter { it.pinned }
        .forEach { println(it.title) }
}""",
    "Java": """// 为笔记标题添加前缀
public class Note {
    private final String title;

    public Note(String title) {
        this.title = title;
    }

    @Override
    public String toString() {
        return "笔记 · " + title;
    }
}""",
    "XML": """<?xml version="1.0" encoding="utf-8"?>
<!-- 笔记列表 -->
<notebook name="旅行计划">
    <note id="1" pinned="true">
        <title>出发前的准备</title>
        <tag>清单</tag>
    </note>
    <note id="2">
        <title>沿途风景</title>
        <tag>照片</tag>
    </note>
</notebook>""",
    "Python": '''# 取出最新的几篇笔记
def recent(notes, limit=3):
    """按时间倒序返回标题。"""
    for title in reversed(notes[-limit:]):
        yield f"笔记 · {title}"


titles = ["旅行计划", "沿途风景"]
for name in recent(titles):
    print(name)''',
    "JavaScript": """// 按关键词查找笔记
const notes = [
    { id: 1, title: "旅行计划" },
    { id: 2, title: "阅读清单" }
];

function search(query) {
    return notes.filter(note =>
        note.title.includes(query)
    );
}

console.log(search("旅行"));""",
}


def _swatch(theme):
    image = QPixmap(60, 44)
    image.setDevicePixelRatio(2)
    image.fill(Qt.transparent)
    with QPainter(image) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor(theme.border))
        painter.setBrush(QColor(theme.background))
        painter.drawRoundedRect(1, 1, 28, 20, 4, 4)
        painter.fillRect(6, 6, 7, 2, QColor(theme.colors[Keyword]))
        painter.fillRect(15, 6, 8, 2, QColor(theme.foreground))
        painter.fillRect(9, 10, 11, 2, QColor(theme.colors[String]))
        painter.fillRect(6, 14, 9, 2, QColor(theme.accent))
    icon = QIcon(image)
    icon.addPixmap(image, QIcon.Selected)
    return icon


class CodeThemeDialog(QDialog):
    applied = Signal(str)

    def __init__(self, theme_id, dark, parent=None):
        super().__init__(parent)
        self.dark = dark
        self.saved = theme_id if theme_id in THEMES else "default"
        self.setWindowTitle("代码主题")
        available = self.screen().availableGeometry()
        self.resize(min(890, available.width() - 48), min(612, available.height() - 80))
        accent, surface, border, muted = (
            ("#75cfba", "#293234", "#424f51", "#a6b5b4") if dark else
            ("#146f62", "#f3f7f6", "#dce6e4", "#637472"))
        self.setStyleSheet(f"""
            QListWidget {{ border:1px solid {border}; border-radius:8px; padding:4px; }}
            QListWidget::item {{ height:34px; padding:0 8px; }}
            QListWidget::item:disabled {{ color:{muted}; background:transparent; }}
            QListWidget::item:selected {{ color:{accent}; }}
            QLabel#title {{ font-weight:bold; font-size:16px; }}
            QLabel#status {{ color:{accent}; background:{surface}; padding:4px 9px;
                             border-radius:5px; font-size:13px; }}
            QComboBox {{ min-width:104px; }}
            QComboBox::drop-down {{ border:none; width:24px; }}
            QComboBox QAbstractItemView {{ background:{surface}; }}
            QPushButton {{ padding:6px 13px; }}
            QPushButton#confirm {{ color:white; background:#16786c; border-color:#16786c; }}
            QPushButton#confirm:hover {{ background:#116559; }}
            QPushButton:disabled {{ color:{muted}; background:{surface}; border-color:{surface}; }}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 16)
        layout.setSpacing(16)
        body = QHBoxLayout()
        body.setSpacing(18)
        layout.addLayout(body, 1)

        self.themes = QListWidget()
        self.themes.setAccessibleName("代码主题")
        self.themes.setIconSize(QSize(30, 22))
        self.themes.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.themes.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.themes.setFixedWidth(248)
        body.addWidget(self.themes)
        self.items = {}
        group = None
        for key, theme in THEMES.items():
            heading = "跟随软件明暗模式" if key == "default" else ("深色主题" if theme.dark else "浅色主题")
            if group != heading:
                group = heading
                label = QListWidgetItem(group, self.themes)
                label.setFlags(Qt.NoItemFlags)
                font = label.font()
                font.setPixelSize(12)
                font.setBold(True)
                label.setFont(font)
            item = QListWidgetItem(_swatch(resolve_theme(key, dark)), theme.name, self.themes)
            item.setData(Qt.UserRole, key)
            self.items[key] = item

        panel = QVBoxLayout()
        panel.setSpacing(12)
        body.addLayout(panel, 1)
        header = QHBoxLayout()
        title = QLabel("实时预览")
        title.setObjectName("title")
        header.addWidget(title, 1)
        header.addWidget(QLabel("示例语言"))
        self.language = QComboBox()
        self.language.setAccessibleName("示例语言")
        self.language.addItems(SAMPLES)
        arrow = QLabel()
        arrow.setPixmap(icon("down", muted, 16).pixmap(16, 16))
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        indicator = QHBoxLayout(self.language)
        indicator.setContentsMargins(0, 0, 8, 0)
        indicator.addWidget(arrow, 0, Qt.AlignRight | Qt.AlignVCenter)
        header.addWidget(self.language)
        panel.addLayout(header)
        self.preview = Reader()
        self.preview.setAccessibleName("代码主题预览")
        self.preview.numbers = True
        panel.addWidget(self.preview, 1)
        info = QHBoxLayout()
        self.status = QLabel()
        self.status.setObjectName("status")
        info.addWidget(self.status)
        self.hint = QLabel()
        self.hint.setObjectName("muted")
        info.addWidget(self.hint, 1)
        panel.addLayout(info)

        footer = QHBoxLayout()
        self.reset = QPushButton("恢复默认")
        footer.addWidget(self.reset)
        footer.addStretch()
        self.cancel = QPushButton("取消")
        self.apply = QPushButton("应用")
        self.ok = QPushButton("确定")
        self.ok.setObjectName("confirm")
        for button in (self.cancel, self.apply, self.ok):
            button.setMinimumWidth(80)
            footer.addWidget(button)
        layout.addLayout(footer)
        self.ok.setDefault(True)
        self.reset.clicked.connect(lambda: self.themes.setCurrentItem(self.items["default"]))
        self.cancel.clicked.connect(self.reject)
        self.apply.clicked.connect(self.save)
        self.ok.clicked.connect(self.accept)
        self.language.currentTextChanged.connect(self.refresh)
        self.themes.currentItemChanged.connect(self.refresh)
        self.themes.setCurrentItem(self.items[self.saved])

    def refresh(self):
        self.selected = self.themes.currentItem().data(Qt.UserRole)
        theme = resolve_theme(self.selected, self.dark)
        language = self.language.currentText()
        sample = f"~~~{language.lower()}\n{SAMPLES[language]}\n~~~"
        self.preview.setStyleSheet(f"""
            QTextBrowser {{ background:{theme.background}; border:1px solid {theme.border};
                           border-radius:8px; }}
            QScrollBar::handle {{ background:{theme.border}; }}
            QScrollBar::handle:hover {{ background:{theme.muted}; }}
        """)
        self.preview.display(sample, Path.cwd(), self.dark, 16, code_theme=theme)
        # The preview contains only one code block. Extend its paper to fill the pane.
        frame = self.preview.document().rootFrame()
        fmt = frame.frameFormat()
        fmt.setBackground(QColor(theme.background))
        frame.setFrameFormat(fmt)
        self.reset.setEnabled(self.selected != "default")
        self.hint.setText("跟随软件切换明暗" if self.selected == "default" else "独立于软件明暗模式")
        self.update_status()

    def update_status(self):
        changed = self.selected != self.saved
        self.status.setText("仅预览" if changed else "已应用")
        self.apply.setEnabled(changed)

    def save(self):
        if self.selected != self.saved:
            self.saved = self.selected
            self.applied.emit(self.saved)
            self.update_status()

    def accept(self):
        self.save()
        super().accept()
