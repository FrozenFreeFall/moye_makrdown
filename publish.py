"""本地排版、复制和导出菜单。"""
from functools import partial
from pathlib import Path

from PySide6.QtCore import QMimeData, QTimer
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
    QLabel, QMessageBox, QPlainTextEdit, QPushButton, QTextBrowser,
    QVBoxLayout, QWidget,
)

from branding import APP_NAME
from publish_files import export_docx, export_epub, export_png
from render import _page, export_html, export_pdf, set_qt_page, validate_css


THEMES = {
    f"{APP_NAME} 原色": "",
    "清墨": "h1,h2,h3,p.h1,p.h2,p.h3,a { color:#16695b; }\n"
          "h2,p.h2 { border-bottom:2px solid #b5d9d2; padding-bottom:6px; }\n"
          "blockquote,td.quote { background-color:#eff8f6; border-left:4px solid #2c917e; }",
    "技术蓝": "h1,h2,h3,p.h1,p.h2,p.h3,a { color:#205299; }\n"
            "code { background-color:#f0f4fa; }\n"
            "th { background-color:#e5edf9; }\n"
            "blockquote,td.quote { background-color:#eef5ff; border-left:4px solid #446ab3; }",
    "书卷": 'body { color:#3b342e; font-family:"SimSun",serif; }\n'
          "p { line-height:190%; }\nh1,p.h1 { text-align:center; }\n"
          "h1,h2,h3,p.h1,p.h2,p.h3,a { color:#89442b; }\n"
          "blockquote,td.quote { background-color:#fbf7ef; border-left:4px solid #af7759; }",
    "黑白简印": 'body,h1,h2,h3,p.h1,p.h2,p.h3,a,code { color:#141414; }\n'
             "a { text-decoration:underline; }\n"
             "blockquote,td.quote { background-color:#f6f6f6; border-left:3px solid #333333; }",
}
EXPORTERS = {"docx": ("Word 文档", export_docx), "epub": ("EPUB 电子书", export_epub),
             "png": ("PNG 长图", export_png), "pdf": ("PDF", export_pdf),
             "html": ("独立 HTML", export_html)}


def rich_mime(text, base, css, *, code_theme=None, html_context=None):
    html, _ = _page(text, base, "", css=css, code_theme=code_theme, html_context=html_context)
    mime = QMimeData()
    mime.setHtml(html)
    mime.setText(text)
    return mime


class Styles(QDialog):
    def __init__(self, owner):
        super().__init__(owner.win)
        self.owner = owner
        self.setWindowTitle("本地导出排版")
        self.resize(900, 600)
        layout = QHBoxLayout(self)
        form = QWidget()
        form.setMaximumWidth(340)
        controls = QVBoxLayout(form)
        controls.addWidget(QLabel("排版主题"))
        self.theme = QComboBox()
        self.theme.addItems(list(THEMES))
        self.theme.setCurrentText(owner.theme)
        controls.addWidget(self.theme)
        controls.addWidget(QLabel("附加 CSS"))
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("h2, p.h2 { color: #16695b; }\np { line-height: 180%; }")
        self.edit.setPlainText(owner.extra)
        controls.addWidget(self.edit, 1)
        load = QPushButton("从本地 CSS 文件载入…")
        load.clicked.connect(self.load_css)
        controls.addWidget(load)
        self.notice = QLabel()
        self.notice.setWordWrap(True)
        controls.addWidget(self.notice)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.save_button = buttons.button(QDialogButtonBox.Save)
        controls.addWidget(buttons)
        layout.addWidget(form)
        self.preview = QTextBrowser()
        self.preview.setOpenLinks(False)
        self.preview.setStyleSheet("QTextBrowser{background:white;color:#303a3c;padding:16px}")
        layout.addWidget(self.preview, 1)
        self.timer = QTimer(self, singleShot=True, interval=300)
        self.timer.timeout.connect(self.refresh)
        self.edit.textChanged.connect(self.timer.start)
        self.theme.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def load_css(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择 UTF-8 样式文件", "", "样式表 (*.css)")
        if not path:
            return
        try:
            if Path(path).stat().st_size > 120000:
                raise ValueError("请选择小于 120 KB 的 CSS。")
            self.edit.setPlainText(Path(path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, "无法载入样式", str(err))

    def refresh(self):
        css = THEMES[self.theme.currentText()] + "\n" + self.edit.toPlainText()
        try:
            w = self.owner.win
            page, _ = _page(w.editor.markdown(), w.base(), "", qt_width=max(240, self.width() - 420),
                            css=css, code_theme=w.code_theme, html_context=w.editor.html_context,
                            interactive=False)
            set_qt_page(self.preview, page)
            self.notice.setText("用于本菜单的富文本、PDF、HTML、长图和电子书。"
                                "Word 使用可编辑的文档样式。预览仅支持部分 CSS。")
            self.save_button.setEnabled(True)
            return True
        except ValueError as err:
            self.notice.setText(str(err))
            self.save_button.setEnabled(False)
            return False

    def accept(self):
        if self.refresh():
            self.owner.theme = self.theme.currentText()
            self.owner.extra = self.edit.toPlainText()
            self.owner.win.settings.setValue("output/theme", self.owner.theme)
            self.owner.win.settings.setValue("output/css", self.owner.extra)
            super().accept()


class Publishing:
    def __init__(self, win):
        self.win = win
        self.theme = win.settings.value("output/theme", next(iter(THEMES)), type=str)
        self.extra = win.settings.value("output/css", "", type=str)
        if self.theme not in THEMES:
            self.theme = next(iter(THEMES))
        try:
            validate_css(self.css)
        except ValueError:
            self.extra = ""
        menu = win.menus.addMenu("导出")
        menu.addAction("排版主题与 CSS…", self.styles)
        menu.addAction("复制为富文本", self.copy)
        menu.addSeparator()
        for key, (name, _) in EXPORTERS.items():
            menu.addAction(f"导出为 {name}…", partial(self.output, key))
        menu.addSeparator()
        self.number_action = menu.addAction("阅读与预览显示代码行号")
        self.number_action.setCheckable(True)
        # Prefer the reader setting, falling back to an existing editor preference.
        legacy = win.settings.value("codeNumbers", False, type=bool)
        self.number_action.setChecked(win.settings.value("output/numbers", legacy, type=bool))
        self.numbers(self.number_action.isChecked(), refresh=False)
        self.number_action.toggled.connect(self.numbers)

    @property
    def css(self):
        return THEMES[self.theme] + "\n" + self.extra

    def numbers(self, enabled, refresh=True):
        if self.number_action.isChecked() != enabled:
            self.number_action.setChecked(enabled)
            return
        self.win.reader.numbers = enabled
        if hasattr(self.win, "tabs"):
            self.win.tabs.reader.numbers = enabled
        if refresh:
            self.win.settings.setValue("output/numbers", enabled)
            self.win.refresh_page()

    def styles(self):
        dialog = Styles(self)
        dialog.exec()
        dialog.deleteLater()

    def copy(self):
        w = self.win
        text = w.editor.textCursor().selection().toPlainText() if (
            w.mode != 2 and w.editor.textCursor().hasSelection()) else w.editor.markdown()
        QApplication.clipboard().setMimeData(rich_mime(
            text, w.base(), self.css, code_theme=w.code_theme, html_context=w.editor.html_context))
        w.workspace.status("已复制富文本")

    def output(self, kind):
        w = self.win
        name, export = EXPORTERS[kind]
        title = Path(w.name()).stem
        path, _ = QFileDialog.getSaveFileName(w, f"导出为 {name}", str(w.folder() / f"{title}.{kind}"),
                                              f"{name} (*.{kind})")
        if not path:
            return
        try:
            target = Path(path).resolve()
            if target.suffix.lower() != "." + kind or target == w.doc.path or w.tabs.find(target):
                raise ValueError(f"请选择新的 .{kind} 文件名。")
            options = {} if kind == "docx" else {"code_theme": w.code_theme}
            export(target, w.editor.markdown(), w.base(), title, css=self.css,
                   html_context=w.editor.html_context, **options)
            QMessageBox.information(w, "导出完成", f"文稿已保存到\n{target}")
        except Exception as err:
            QMessageBox.warning(w, "导出失败", str(err) or name)


def install(win):
    return Publishing(win)


def verify_bundle():
    """Run after QApplication creation to check frozen data, codecs and native extensions."""
    import sys
    from tempfile import TemporaryDirectory
    from zipfile import ZipFile
    from pygments.token import Keyword
    from code_themes import THEMES as code_themes

    source = "# 文稿\n\n[TOC]\n\n$$\\frac{a}{b}$$\n"
    source += "\n~~~kt\nfun hello() = 42\n~~~\n"
    source += '\n<details open><summary>混排</summary><mark>预览</mark></details>\n'
    theme = code_themes["darcula"]
    diagrams = sys.version_info >= (3, 12)
    if diagrams:
        source += "\n~~~mermaid\nflowchart LR\nA[开始] --> B[结束]\n~~~\n"
    with TemporaryDirectory() as directory:
        folder = Path(directory)
        for kind, (_, export) in EXPORTERS.items():
            options = {} if kind == "docx" else {"code_theme": theme}
            export(folder / ("check." + kind), source, folder, "验证", **options)
        html = (folder / "check.html").read_text(encoding="utf8")
        if '<mark>预览</mark>' not in html or '<details open="open">' not in html:
            raise RuntimeError("HTML 混排未能加载。")
        if f'color:{theme.colors[Keyword]}">fun</span>' not in html or theme.background not in html:
            raise RuntimeError("代码主题或 Kotlin 高亮未能加载。")
        expected = 1 + int(diagrams)
        if html.count("data:image/png;base64,") != expected:
            raise RuntimeError("未加载数学公式字体或 Mermaid 渲染器。")
        for kind, prefix in (("epub", "OEBPS/images/"), ("docx", "word/media/")):
            with ZipFile(folder / ("check." + kind)) as archive:
                if archive.testzip() or sum(p.startswith(prefix) for p in archive.namelist()) != expected:
                    raise RuntimeError(f"{kind} 导出缺少图表。")
        for kind, signature in (("png", b"\x89PNG"), ("pdf", b"%PDF")):
            if not (folder / ("check." + kind)).read_bytes().startswith(signature):
                raise RuntimeError(f"{kind} 导出失败。")
    return True

