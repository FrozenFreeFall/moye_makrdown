"""Build HTML images and media with the same safety and preview rules as the reader."""
from __future__ import annotations

from html import escape
from pathlib import Path
import re
from urllib.parse import unquote

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout,
    QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from html_context import AUDIO, VIDEO, HtmlContext, web_url
from html_images import _FORMATS, _target
from html_markup import _attributes
from html_styles import parse_style, styled_attrs
from icons import icon
from render import Reader
from ui import column


_NAMES = {"img": "图片", "figure": "图片与图注", "picture": "响应式图片",
          "video": "视频", "audio": "音频", "source": "媒体源"}
_EXTENSIONS = {"audio": AUDIO, "video": VIDEO, "source": AUDIO | VIDEO}
_BREAKPOINTS = {"窄屏（≤ 600px）": "(max-width: 600px)", "窄屏（≤ 768px）": "(max-width: 768px)",
                "宽屏（≥ 1024px）": "(min-width: 1024px)", "深色模式": "(prefers-color-scheme: dark)",
                "浅色模式": "(prefers-color-scheme: light)"}


def _choice(options, current=""):
    combo = QComboBox()
    for label, value in options.items():
        combo.addItem(label, value)
    if combo.findData(current) < 0:
        combo.addItem(current, current)
    combo.setCurrentIndex(combo.findData(current))
    return combo


def _length(value, values):
    field = QComboBox()
    field.setEditable(True)
    field.addItems(["", *values])
    field.setInsertPolicy(QComboBox.NoInsert)
    field.setCurrentText(value)
    field.lineEdit().setPlaceholderText("自动")
    return field


def _valid_media(src, kind):
    if web_url(src):
        return True
    name = unquote(src).replace("\\", "/")
    return (not name.startswith("/") and ":" not in name and ".." not in name.split("/")
            and not any(ord(ch) < 32 for ch in name) and Path(name).suffix.lower() in _EXTENSIONS[kind])


class MediaDialog(QDialog):
    def __init__(self, parent, kind: str, *, base: Path | None = None,
                 attrs: dict[str, str] | None = None, text: str = ""):
        super().__init__(parent)
        self.kind, self.base = kind, base
        self.image = kind in ("img", "picture", "figure")
        self.dark = getattr(parent, "dark", False)
        self.setWindowTitle("HTML · " + ("编辑" if attrs else "插入") + _NAMES[kind])
        accent, line, panel = (("#75cfba", "#424f51", "#293234") if self.dark else
                               ("#16786c", "#dce6e4", "#f3f7f6"))
        self.setStyleSheet(f"""
            QPlainTextEdit, QTextBrowser {{ border:1px solid {line}; border-radius:5px; padding:5px; }}
            QPlainTextEdit {{ background:{panel}; font-family:Consolas,monospace; }}
            QComboBox QLineEdit {{ border:none; padding:0; }}
            QComboBox::drop-down {{ border:none; width:24px; }}
            QComboBox::down-arrow {{ image:none; }}
            QComboBox QAbstractItemView {{ background:{panel}; }}
            QComboBox:focus {{ border-color:{accent}; }}
            QPushButton {{ min-width:64px; }}
            QPushButton:default {{ color:white; background:#16786c; border-color:#16786c; }}
            QPushButton:default:hover {{ background:#116559; }}
            QPushButton:disabled {{ color:#849593; background:{panel}; border-color:{line}; }}
        """)
        raw = attrs or {}
        self.picture_source = kind == "source" and "srcset" in raw
        self.layout_attrs = styled_attrs("img" if self.image else kind, raw, qt=False, size=17)
        self.styles = parse_style(self.layout_attrs.pop("style", ""))
        if self.image:
            # Round-trip harmless metadata that the preview itself does not need.
            for key in ("class", "loading", "decoding", "sizes"):
                if raw.get(key):
                    self.layout_attrs[key] = raw[key]
            srcset = raw.get("srcset", "")
            if srcset and self._valid_srcset(srcset):
                self.layout_attrs["srcset"] = srcset

        layout = column(self, (20, 18, 20, 16), 12)
        paths = QFormLayout()
        layout.addLayout(paths)
        src = raw.get("srcset" if self.picture_source else "src", "")
        text = text.strip()
        if not src and text and (self._valid_image(text) if self.image else _valid_media(text, kind)):
            src, text = text, ""
        self.src = self._path(paths, "默认图片" if kind == "picture" else "文件地址", src)
        if kind == "picture":
            self.alternate = self._path(paths, "备选图片", "")
        body = QHBoxLayout()
        body.setSpacing(20)
        layout.addLayout(body, 1)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        form.setVerticalSpacing(10)
        body.addLayout(form, 1)

        if kind == "picture":
            self.media = _choice(_BREAKPOINTS, next(iter(_BREAKPOINTS.values())))
            form.addRow("使用备选图", self.media)
        if self.picture_source:
            self.media = _choice({"始终使用": "", **_BREAKPOINTS}, raw.get("media", ""))
            form.addRow("使用条件", self.media)
        if kind == "figure":
            self.caption = QLineEdit(text)
            self.caption.setPlaceholderText("在图片下方显示")
            form.addRow("图注", self.caption)
        if self.image:
            self.alt = QLineEdit(raw.get("alt", text))
            self.alt.setPlaceholderText("图片无法显示时的说明")
            form.addRow("替代文字", self.alt)
        if kind == "source":
            types = ("video/mp4", "video/webm", "video/ogg", "audio/mpeg", "audio/ogg", "audio/wav",
                     "audio/mp4", "audio/flac", "audio/aac")
            if self.picture_source:
                types = ("image/png", "image/jpeg", "image/webp", "image/gif", "image/bmp")
            self.mime = _choice({"自动识别": "", **{s: s for s in types}}, raw.get("type", ""))
            form.addRow("媒体类型", self.mime)
        else:
            self.title = QLineEdit(raw.get("title", "" if self.image else text))
            self.title.setPlaceholderText("鼠标悬停提示" if self.image else "播放链接显示名称")
            form.addRow("标题", self.title)
        if self.image or kind == "video":
            self._dimensions(form)
        if self.image:
            self.align = _choice({"默认": "", "左对齐": "left", "居中": "center", "右对齐": "right"},
                                 self._current("text-align", "align"))
            form.addRow("对齐", self.align)
            border = self.layout_attrs.get("border", "0")
            self.initial_border = self.styles.get("border", "" if border == "0" else border + "px solid #808080")
            self.border = _choice({"无": "", "细灰线": "1px solid #808080", "浅灰线": "2px solid #c1cdca",
                                   "深灰线": "2px solid #526260", "绿色线": "2px solid #16786c"}, self.initial_border)
            form.addRow("边框", self.border)
            self.radius = _length(self.styles.get("border-radius", ""), ["4px", "8px", "12px", "16px", "50%"])
            self.radius.lineEdit().setPlaceholderText("无")
            form.addRow("圆角", self.radius)

        panel = QVBoxLayout()
        body.addLayout(panel, 1)
        if kind != "source":
            self.context = HtmlContext(self)
            self.preview = Reader(self)
            self.preview.setAccessibleName("实时预览")
            self.preview.setMinimumHeight(110)
            panel.addWidget(QLabel("预览"))
            panel.addWidget(self.preview, 2)
        self.code = QPlainTextEdit()
        self.code.setReadOnly(True)
        self.code.setAccessibleName("生成的 HTML")
        self.code.setMinimumHeight(70)
        panel.addWidget(QLabel("HTML"))
        panel.addWidget(self.code, 1)

        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setObjectName("muted")
        footer.addWidget(self.hint, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        footer.addWidget(buttons)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("应用" if attrs else "插入")
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        self.timer = QTimer(self, singleShot=True, interval=180)
        self.timer.timeout.connect(self._preview)
        for edit in self.findChildren(QLineEdit):
            if not isinstance(edit.parent(), QComboBox):
                edit.textChanged.connect(self._update)
        arrow = icon("down", accent, 16).pixmap(16, 16)
        for combo in self.findChildren(QComboBox):
            indicator = QLabel()
            indicator.setPixmap(arrow)
            indicator.setAttribute(Qt.WA_TransparentForMouseEvents)
            bar = QHBoxLayout(combo)
            bar.setContentsMargins(0, 0, 6, 0)
            bar.addWidget(indicator, 0, Qt.AlignRight | Qt.AlignVCenter)
            combo.currentTextChanged.connect(self._update)
        self._update()
        self.src.setFocus()
        self.resize(740 if kind != "source" else 620, 490 if self.image else 312)

    def _current(self, prop, attr):
        return self.styles.get(prop, self.layout_attrs.get(attr, ""))

    def _path(self, form, label, value):
        row = QHBoxLayout()
        edit = QLineEdit(value)
        edit.setAccessibleName(label)
        edit.setMaxLength(8192)
        edit.setPlaceholderText("选择本地文件，或粘贴 HTTP / HTTPS 地址")
        browse = QPushButton("浏览…")
        browse.setAutoDefault(False)
        browse.clicked.connect(lambda: self._browse(edit))
        row.addWidget(edit, 1)
        row.addWidget(browse)
        form.addRow(label, row)
        return edit

    def _browse(self, edit):
        extensions = {"." + ext for ext in _FORMATS} if self.image or self.picture_source else _EXTENSIONS[self.kind]
        pattern = " ".join("*" + ext for ext in sorted(extensions))
        filename, _ = QFileDialog.getOpenFileName(self, "选择文件", str(self.base or ""), f"媒体文件 ({pattern})")
        if filename:
            path = Path(filename)
            if self.base and path.is_relative_to(self.base):
                path = path.relative_to(self.base)
            src = path.as_posix().replace("%", "%25").replace("#", "%23")
            edit.setText(src.replace(" ", "%20").replace(",", "%2C") if self.picture_source else src)

    def _dimensions(self, form):
        self.dimensions = {}
        for key, label in (("width", "宽度"), ("height", "高度")):
            current = self._current(key, key)
            field = _length(current, ["25%", "50%", "60%", "75%", "100%", "320px", "480px", "650px"])
            field.setToolTip("输入像素值或百分比，如 650、650px、60%")
            self.dimensions[key] = field
            form.addRow(label, field)
        width, height = self.dimensions.values()
        self.lock = QCheckBox("保持原始宽高比")
        self.lock.setChecked(not all(field.currentText() not in ("", "auto") for field in (width, height)))
        form.addRow("", self.lock)

        def adjust(field, other):
            if self.lock.isChecked() and field.currentText().strip() not in ("", "auto"):
                other.setCurrentText("")
        width.currentTextChanged.connect(lambda: adjust(width, height))
        height.currentTextChanged.connect(lambda: adjust(height, width))
        self.lock.toggled.connect(lambda: adjust(width, height))

    def _valid_image(self, src):
        # Relative filenames are fine before the first save, but preview never reads from cwd.
        return _target(src, self.base or Path.home()) is not None

    def _valid_srcset(self, value):
        for item in value.split(","):
            match = re.fullmatch(r"(\S+)(?:\s+\d{1,5}(?:\.\d{1,3})?[xw])?", item.strip())
            if not match or not self._valid_image(match[1]):
                return False
        return True

    def _set_layout(self, attrs, styles, prop, attr, value):
        if value == self._current(prop, attr):
            return
        attrs.pop(attr, None)
        styles.pop(prop, None)
        if not value:
            return
        if prop == "text-align":
            attrs[attr] = value
        elif re.fullmatch(r"\d+(?:\.\d+)?(?:px|%)?", value) and styled_attrs(
                self.kind if not self.image else "img", {attr: value}, qt=False, size=17):
            if prop in self.styles:
                styles[prop] = parse_style(f"{prop}:{value}")[prop]
            else:
                attrs[attr] = value.removesuffix("px")
        else:
            raise ValueError("宽高可留空，或输入 1 至 4096 像素、1% 至 100%。")

    def _build(self):
        src = self.src.text().strip()
        if not src:
            raise ValueError("请选择文件或输入地址。")
        if self.picture_source:
            if not self._valid_srcset(src):
                raise ValueError("请输入图片源，文件名中的空格请写为 %20。")
        elif self.image:
            if not self._valid_image(src):
                raise ValueError("请使用 PNG、JPG、GIF、BMP、WebP 图片或公开的 HTTP(S) 地址。")
        elif not _valid_media(src, self.kind):
            raise ValueError("请选择文稿目录内的音视频文件，或输入 HTTP(S) 地址。")
        if self.kind == "source":
            attrs = {"srcset" if self.picture_source else "src": src}
            if self.picture_source and self.media.currentData():
                attrs["media"] = self.media.currentData()
            if mime := self.mime.currentData():
                attrs["type"] = mime
            return "<source" + _attributes(attrs) + " />"

        attrs = {"src": src, **self.layout_attrs}
        styles = self.styles.copy()
        if self.image:
            attrs["alt"] = self.alt.text()
            self._set_layout(attrs, styles, "text-align", "align", self.align.currentData())
            if self.border.currentData() != self.initial_border:
                attrs.pop("border", None)
                styles.pop("border", None)
                if self.border.currentData():
                    styles["border"] = self.border.currentData()
            radius = self.radius.currentText().strip()
            if radius:
                value = parse_style("border-radius:" + radius).get("border-radius")
                if not value or ";" in radius:
                    raise ValueError("圆角可留空，或输入 0 至 256 像素、0% 至 100%。")
                styles["border-radius"] = value
            else:
                styles.pop("border-radius", None)
        if self.image or self.kind == "video":
            for key, field in self.dimensions.items():
                self._set_layout(attrs, styles, key, key, field.currentText().strip().lower())
        if styles:
            attrs["style"] = ";".join(f"{key}:{value}" for key, value in styles.items()) + ";"
        attrs.pop("title", None)
        if title := self.title.text().strip():
            attrs["title"] = title
        if not self.image:
            return f'<{self.kind} controls{_attributes(attrs)}></{self.kind}>'
        image = f"<img{_attributes(attrs)} />"
        if self.kind == "figure":
            caption = escape(self.caption.text() or self.alt.text() or "图片说明")
            return f"<figure>\n  {image}\n  <figcaption>{caption}</figcaption>\n</figure>"
        if self.kind == "picture":
            srcset = self.alternate.text().strip()
            if not self._valid_image(srcset):
                raise ValueError("请选择备选图片，并指定使用条件。")
            srcset = srcset.replace(" ", "%20").replace(",", "%2C")
            source = _attributes({"media": self.media.currentData(), "srcset": srcset})
            return f"<picture>\n  <source{source} />\n  {image}\n</picture>"
        return image

    def _update(self):
        try:
            html = self._build()
        except ValueError as exc:
            self.hint.setText(str(exc))
            html = ""
        else:
            self.hint.setText("将图片源放入 picture 标签内。" if self.picture_source
                              else "将媒体源放入 video 或 audio 标签内。" if self.kind == "source"
                              else "网络图片和文稿目录外的图片需点击后确认加载。" if self.image
                              else "点击播放链接可使用系统播放器打开。")
        self._markup = html
        self.code.setPlainText(html)
        self.ok.setEnabled(bool(html))
        if self.kind != "source":
            self.timer.start()

    def _preview(self):
        self.preview.display(self.markup(), self.base, self.dark, 14, html_context=self.context)

    def markup(self) -> str:
        return self._markup

    def accept(self):
        self._update()
        if self.ok.isEnabled():
            super().accept()
