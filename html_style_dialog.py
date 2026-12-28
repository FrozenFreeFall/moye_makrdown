"""Edit inline CSS using the same property grammar as the Markdown renderer."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFontDatabase, QIcon, QPixmap
from PySide6.QtWidgets import (
    QColorDialog, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QTextBrowser, QWidget,
)

from html_images import _embed
from html_markup import _attributes
from html_styles import parse_style, styled_attrs
from icons import icon
from ui import column


_GAPS = ("0", "2px", "4px", "8px", "12px", "16px", "24px", "32px", "1em", "5%")
_SIZES = ("auto", "25%", "50%", "60%", "75%", "100%", "120px", "320px", "480px", "650px")
_BORDERS = ("none", "1px solid #ccc", "2px solid #16786c", "1px dashed #999", "1px dotted #999")
_LINES = ("none", "solid", "dashed", "dotted", "double", "groove", "ridge", "inset", "outset")
_WIDTHS = ("0", "1px", "2px", "3px", "4px", "6px", "8px")
_COLORS = ("#16786c", "#d74747", "#1864ab", "#e67700", "#333333", "#ffffff", "transparent")
_SIDES = (("", ""), ("-top", "上"), ("-right", "右"), ("-bottom", "下"), ("-left", "左"))

# A tuple offers editable suggestions. A mapping gives a closed set of localized choices.
_GROUPS = {
    "字体": [
        ("font-family", "字体", ("Microsoft YaHei", "SimSun", "KaiTi", "Consolas",
                               "sans-serif", "serif", "monospace")),
        ("font-size", "字号", tuple(f"{n}px" for n in (12, 14, 16, 18, 20, 24, 28, 32, 40, 48))),
        ("font-weight", "字重", {"normal": "常规", "bold": "加粗", "lighter": "较细", "bolder": "较粗",
                               **{str(n): str(n) for n in range(100, 1000, 100)}}),
        ("font-style", "字形", {"normal": "常规", "italic": "斜体", "oblique": "倾斜"}),
        ("color", "文字颜色", _COLORS),
        ("background-color", "背景颜色", _COLORS),
        ("text-decoration", "文字装饰", {"none": "无", "underline": "下划线", "line-through": "删除线",
                                      "overline": "上划线", "underline line-through": "下划线和删除线"}),
        ("text-decoration-color", "装饰线颜色", _COLORS),
    ],
    "排版": [
        ("text-align", "水平对齐", {"left": "左对齐", "center": "居中", "right": "右对齐",
                                  "justify": "两端对齐", "start": "起始侧", "end": "结束侧"}),
        ("vertical-align", "垂直对齐", {"top": "顶部", "middle": "居中", "bottom": "底部",
                                      "baseline": "基线", "super": "上标", "sub": "下标",
                                      "text-top": "文字顶部", "text-bottom": "文字底部"}),
        ("line-height", "行高", ("normal", "1", "1.2", "1.5", "1.75", "2", "24px", "32px")),
        ("text-indent", "首行缩进", ("0", "1em", "2em", "3em", "4em")),
        ("letter-spacing", "字间距", _WIDTHS),
        ("word-spacing", "词间距", _WIDTHS),
        ("white-space", "空白处理", {"normal": "常规", "nowrap": "不换行", "pre": "保留空白",
                                   "pre-wrap": "保留空白并换行", "pre-line": "保留换行符"}),
        ("word-break", "单词换行", {"normal": "常规", "break-all": "任意断行", "keep-all": "保持完整",
                                  "break-word": "长单词断行"}),
        ("overflow-wrap", "溢出换行", {"normal": "常规", "anywhere": "任意位置", "break-word": "长单词断行"}),
    ],
    "尺寸": [
        ("width", "宽度", _SIZES), ("height", "高度", _SIZES),
        ("max-width", "最大宽度", _SIZES), ("max-height", "最大高度", _SIZES),
        ("min-width", "最小宽度", _SIZES), ("min-height", "最小高度", _SIZES),
        ("object-fit", "图片缩放", {"contain": "完整显示", "cover": "裁剪填满", "fill": "拉伸填满",
                                  "scale-down": "仅缩小", "none": "原始大小"}),
        ("display", "显示方式", {"block": "块级", "inline-block": "行内块", "inline": "行内"}),
    ],
    "边框": [
        ("border-radius", "圆角", _GAPS + ("50%",)),
        *(("border" + side + suffix, direction + label, choices)
          for side, direction in _SIDES
          for suffix, label, choices in (("", "边框", _BORDERS), ("-style", "边线样式", _LINES),
                                        ("-width", "边线宽度", _WIDTHS), ("-color", "边线颜色", _COLORS))),
    ],
    "间距": [
        *((prop + side, direction + label, choices)
          for prop, label, choices in (("padding", "内边距", _GAPS), ("margin", "外边距", _GAPS + ("auto",)))
          for side, direction in _SIDES),
    ],
    "列表与表格": [
        ("list-style-type", "列表标记", {"disc": "实心圆", "circle": "空心圆", "square": "方块",
                                     "decimal": "数字", "lower-alpha": "小写字母", "upper-alpha": "大写字母",
                                     "lower-roman": "小写罗马数字", "upper-roman": "大写罗马数字", "none": "无"}),
        ("border-collapse", "表格边框", {"collapse": "合并", "separate": "分开"}),
        ("border-spacing", "单元格间距", _GAPS),
    ],
}


def _color(value):
    if value.startswith("rgba("):
        r, g, b, a = value[5:-1].split(",")
        return QColor(int(r), int(g), int(b), round(float(a) * 255))
    return QColor(value)


class _StyleField(QComboBox):
    def wheelEvent(self, event):
        # The longer pages scroll under the pointer. Don't change a value in passing.
        event.ignore()


class StyleDialog(QDialog):
    """Open a category or focus one CSS property. Changes stay local until accepted."""

    def __init__(self, parent, styles: dict[str, str], section: str = "全部"):
        super().__init__(parent)
        self.setWindowTitle("HTML · CSS 样式")
        screen = self.screen().availableGeometry()
        self.resize(min(810, screen.width() - 48), min(540, screen.height() - 80))
        dark = getattr(parent, "dark", False)
        accent, line, panel, error = (("#75cfba", "#424f51", "#293234", "#ff9087") if dark else
                                      ("#16786c", "#dce6e4", "#f3f7f6", "#b43c37"))
        self.setStyleSheet(f"""
            QTabWidget::pane {{ border:1px solid {line}; border-radius:6px; }}
            QTabBar::tab {{ padding:8px 12px; background:transparent; border:none; }}
            QTabBar::tab:selected {{ color:{accent}; border-bottom:2px solid {accent}; }}
            QScrollArea {{ border:none; }}
            QComboBox {{ padding:6px 2px 6px 8px; }}
            QComboBox::drop-down {{ width:24px; border:none; }}
            QComboBox::down-arrow {{ image:none; }}
            QComboBox QAbstractItemView {{ background:{panel}; }}
            QComboBox:focus {{ border-color:{accent}; }}
            QTextBrowser, QPlainTextEdit {{ border:1px solid {line}; padding:6px; border-radius:6px; }}
            QPlainTextEdit {{ background:{panel}; font-family:Consolas,monospace; }}
            QLabel#error {{ color:{error}; }}
            QPushButton#confirm {{ background:#16786c; color:white; border-color:#16786c; }}
            QPushButton#confirm:hover {{ background:#116559; }}
            QPushButton#confirm:disabled {{ background:{panel}; color:{accent}; border-color:{line}; }}
        """)
        layout = column(self, (18, 16, 18, 16), 14)
        body = QHBoxLayout()
        body.setSpacing(16)
        layout.addLayout(body, 1)
        self.tabs = QTabWidget()
        body.addWidget(self.tabs, 3)
        panel = QWidget()
        body.addWidget(panel, 2)
        side = column(panel, spacing=10)
        side.addWidget(QLabel("实时预览"))
        self.preview = QTextBrowser()
        self.preview.setAccessibleName("样式预览")
        side.addWidget(self.preview, 1)
        side.addWidget(QLabel("生成的样式"))
        self.code = QPlainTextEdit()
        self.code.setAccessibleName("生成的样式")
        self.code.setReadOnly(True)
        self.code.setPlaceholderText("未设置样式")
        side.addWidget(self.code, 1)
        tip = QLabel("可选预设或输入数值，留空可移除该项。")
        tip.setObjectName("muted")
        tip.setWordWrap(True)
        side.addWidget(tip)
        footer = QHBoxLayout()
        layout.addLayout(footer)
        self.clear = QPushButton("清除全部")
        self.clear.clicked.connect(self._clear)
        footer.addWidget(self.clear)
        self.error = QLabel()
        self.error.setObjectName("error")
        self.error.setWordWrap(True)
        footer.addWidget(self.error, 1)
        self.cancel = QPushButton("取消")
        self.ok = QPushButton("确定")
        self.ok.setObjectName("confirm")
        self.ok.setDefault(True)
        self.cancel.clicked.connect(self.reject)
        self.ok.clicked.connect(self.accept)
        for button in (self.cancel, self.ok):
            button.setMinimumWidth(80)
            footer.addWidget(button)

        self._styles = parse_style(";".join(f"{k}:{v}" for k, v in styles.items() if ";" not in v))
        self.fields = {}
        self.colors = {}
        self.invalid = {}
        for title, rows in _GROUPS.items():
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            page = QWidget()
            form = QFormLayout(page)
            form.setContentsMargins(16, 16, 16, 16)
            form.setVerticalSpacing(10)
            form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
            for key, label, choices in rows:
                field = self._field(key, label, choices, accent)
                form.addRow(label, field)
            scroll.setWidget(page)
            index = self.tabs.addTab(scroll, title)
            if section == title or any(key == section for key, _, _ in rows):
                self.tabs.setCurrentIndex(index)
        self.initial = self.fields.get(section)
        self.tabs.currentChanged.connect(self._refresh)
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        if self.initial is not None:
            self.initial.setFocus()
            self.tabs.currentWidget().ensureWidgetVisible(self.initial)

    def _field(self, key, label, choices, accent):
        combo = _StyleField()
        combo.setAccessibleName(label)
        combo.setToolTip(key)
        self.fields[key] = combo
        value = self._styles.get(key, "")
        combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(8)
        if isinstance(choices, dict):
            combo.addItem("未设置", "")
            for name, title in choices.items():
                combo.addItem(title, name)
            if value and value not in choices:
                combo.addItem(value, value)
            combo.setCurrentIndex(combo.findData(value))
        else:
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.NoInsert)
            combo.addItems(choices)
            if key == "font-family":
                combo.addItems([f for f in QFontDatabase.families() if f not in choices])
            combo.lineEdit().setPlaceholderText("未设置")
            combo.lineEdit().setClearButtonEnabled(True)
            combo.setCurrentIndex(-1)
            combo.setEditText(value)
        arrow = QLabel()
        arrow.setPixmap(icon("down", accent, 16).pixmap(16, 16))
        arrow.setAttribute(Qt.WA_TransparentForMouseEvents)
        indicator = QHBoxLayout(combo)
        indicator.setContentsMargins(0, 0, 6, 0)
        indicator.addWidget(arrow, 0, Qt.AlignRight | Qt.AlignVCenter)
        combo.currentTextChanged.connect(lambda: self._change(key))
        if choices != _COLORS:
            return combo
        picker = QPushButton("选色")
        picker.setAccessibleName(f"选择{label}")
        picker.setAutoDefault(False)
        picker.clicked.connect(lambda: self._pick(key))
        self.colors[key] = picker
        self._swatch(key)
        row = QHBoxLayout()
        row.addWidget(combo, 1)
        row.addWidget(picker)
        return row

    def _swatch(self, key):
        color = _color(self._styles.get(key, "").split(" ")[0])
        pixmap = QPixmap(16, 16)
        pixmap.fill(color if color.isValid() else Qt.transparent)
        self.colors[key].setIcon(QIcon(pixmap))

    def _pick(self, key):
        color = _color(self._styles.get(key, "").split(" ")[0])
        chosen = QColorDialog.getColor(color if color.isValid() else QColor("#16786c"), self,
                                       self.colors[key].accessibleName(), QColorDialog.ShowAlphaChannel)
        if chosen.isValid():
            alpha = "" if chosen.alpha() == 255 else f"{chosen.alpha():02x}"
            self.fields[key].setEditText(chosen.name() + alpha)

    def _change(self, key):
        field = self.fields[key]
        raw = (field.currentText() if field.isEditable() else field.currentData()).strip()
        self._styles.pop(key, None)
        self.invalid.pop(key, None)
        if raw:
            # Validate one value at a time so a pasted declaration cannot edit another field.
            if ";" not in raw and (safe := parse_style(f"{key}:{raw}")):
                self._styles.update(safe)
            else:
                self.invalid[key] = field.accessibleName()
        field.setStyleSheet("QComboBox { border:1px solid #d74747; }" if key in self.invalid else "")
        if key in self.colors:
            self._swatch(key)
        self._refresh()

    def _refresh(self):
        css = "".join(f"{key}:{value};" for key, value in self._styles.items())
        self.code.setPlainText(css.replace(";", ";\n").rstrip())
        self.clear.setEnabled(bool(css or self.invalid))
        message = ""
        if self.invalid:
            message = f"请检查“{next(iter(self.invalid.values()))}”的值或单位。"
        elif len(css) > 4096:
            message = "样式过长，请减少设置。"
        self.error.setText(message)
        self.ok.setEnabled(not message)
        self.preview.setHtml(self._sample(css))

    def _sample(self, css):
        def attrs(tag):
            return _attributes(styled_attrs(tag, {"style": css}, qt=True, size=16))

        page = self.tabs.tabText(self.tabs.currentIndex())
        if page in ("尺寸", "边框"):
            # Use the reader's image painter with a local sample and bounded viewport.
            logo = icon("logo", size=88).pixmap(88, 88).toImage()
            return _embed(logo, {"style": "max-height:132px;" + css},
                          {"qt": True, "size": 16, "width": 210, "height": 132})
        if page == "列表与表格":
            return (f'<ul{attrs("ul")}><li>海边的清晨</li><li>Markleaf</li></ul>'
                    f'<table border="1"{attrs("table")}><tr><td>日期</td><td>地点</td></tr></table>')
        return f'<p{attrs("p")}>海边的清晨<br>Markleaf · 123</p>'

    def _clear(self):
        for key in (*self._styles, *self.invalid):
            field = self.fields[key]
            if field.isEditable():
                field.clearEditText()
            else:
                field.setCurrentIndex(0)

    def styles(self) -> dict[str, str]:
        return self._styles.copy()

    def accept(self):
        if self.ok.isEnabled():
            super().accept()

