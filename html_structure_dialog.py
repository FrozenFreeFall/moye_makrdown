"""HTML links, named anchors and rectangular tables for the editor."""
from html import escape, unescape
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QHeaderView, QLabel,
    QLineEdit, QSpinBox, QTableWidget, QTableWidgetItem,
)

from html_markup import _attributes, _href
from html_styles import styled_attrs
from ui import column


_TITLES = {"a": "超链接", "anchor": "页面锚点", "table": "插入表格",
           "colspan": "合并列", "rowspan": "合并行"}


class StructureDialog(QDialog):
    def __init__(self, parent, kind: str, *, text: str = "", attrs: dict[str, str] | None = None):
        super().__init__(parent)
        self.kind, self.text, self.attrs = kind, text, attrs
        self.setWindowTitle("HTML · " + _TITLES[kind])
        self.setMinimumWidth(440)
        dark = getattr(parent, "dark", False)
        line, surface = ("#485655", "#293234") if dark else ("#d9e1df", "#f4f7f6")
        self.setStyleSheet(f"""
            QPushButton {{ min-width:64px; }}
            QPushButton:default {{ color:white; background:#16786c; border-color:#16786c; }}
            QPushButton:disabled {{ color:#829591; background:{surface}; border-color:{line}; }}
            QSpinBox {{ padding:4px 8px; background:{surface}; }}
            QCheckBox::indicator:unchecked {{ border:1px solid #829591; border-radius:3px;
                                             width:12px; height:12px; }}
            QTableWidget {{ border:1px solid {line}; gridline-color:{line}; background:{surface}; }}
        """)
        layout = column(self, (22, 20, 22, 18), 14)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = self.buttons.button(QDialogButtonBox.Ok)
        self.ok.setText("确定" if attrs is not None else "插入")
        self.buttons.button(QDialogButtonBox.Cancel).setText("取消")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        if kind in ("a", "anchor"):
            self._link_fields(layout)
        else:
            self._table_fields(layout)
        layout.addWidget(self.buttons)

    def _link_fields(self, layout):
        attrs = self.attrs or {}
        fields = QFormLayout()
        fields.setSpacing(12)
        layout.addLayout(fields)
        self.label = QLineEdit()
        self.label.setMaxLength(max(32767, len(self.text) * 2))
        self.label.setText(unescape(self.text) if self.attrs is not None else self.text)
        if self.kind == "a":
            self.href = QLineEdit(attrs.get("href", _href(self.text.strip())))
            self.href.setPlaceholderText("https://example.com")
            self.label.setPlaceholderText("留空时显示链接地址")
            fields.addRow("链接地址", self.href)
            self.href.textChanged.connect(self._validate)
            hint = "支持网址、mailto: 邮箱、相对 Markdown 文件路径和 #锚点。"
        else:
            suggestion = re.sub(r"[^\w.:-]+", "-", self.label.text().strip()).strip("-")[:128]
            self.anchor_id = QLineEdit(attrs.get("id") or attrs.get("name") or suggestion)
            self.anchor_id.setPlaceholderText("例如 install")
            self.label.setPlaceholderText("可选，留空只插入定位标记")
            fields.addRow("锚点名称", self.anchor_id)
            self.anchor_id.textChanged.connect(self._validate)
            hint = "名称支持中英文、数字及「_ . : -」。用 #名称 跳转。"
        fields.addRow("显示文字", self.label)
        self.title = QLineEdit(attrs.get("title", ""))
        self.title.setPlaceholderText("可选")
        self.title.setMaxLength(1024)
        fields.addRow("悬停提示", self.title)
        note = QLabel(hint)
        note.setWordWrap(True)
        note.setObjectName("muted")
        layout.addWidget(note)
        self._validate()

    def _destination(self):
        if self.kind == "a":
            return _href(self.href.text().strip())
        value = self.anchor_id.text().strip().removeprefix("#")
        return value if re.fullmatch(r"[\w.:-]{1,128}", value) else ""

    def _validate(self):
        self.ok.setEnabled(bool(self._destination()))

    def _link_markup(self):
        value = self._destination()
        if not value:
            return ""
        raw = self.attrs or {}
        attrs = styled_attrs("a", raw, qt=False, size=17)
        attrs.pop("title", None)
        if self.kind == "a":
            if "id" not in attrs and re.fullmatch(r"[\w.-]{1,128}", raw.get("name", "")):
                attrs["name"] = raw["name"]
            attrs["href"] = value
        else:
            attrs["id"] = value
            if href := _href(raw.get("href", "")):
                attrs["href"] = href
        if title := self.title.text().strip():
            attrs["title"] = title
        # Preserve nested formatting when editing only the link's properties.
        if self.attrs is not None and self.label.text() == unescape(self.text):
            body = self.text
        else:
            body = escape(self.label.text() or attrs.get("href", ""), quote=False)
        return f"<a{_attributes(attrs)}>{body}</a>"

    def _table_fields(self, layout):
        fields = QGridLayout()
        fields.setSpacing(12)
        layout.addLayout(fields)

        def spin(row, col, label, limit, value):
            box = QSpinBox()
            box.setAccessibleName(label)
            box.setRange(1, limit)
            box.setValue(value)
            fields.addWidget(QLabel(label), row, col)
            fields.addWidget(box, row, col + 1)
            fields.setColumnStretch(col + 1, 1)
            return box

        self.rows = spin(0, 0, "总行数", 256, 3)
        self.cols = spin(0, 2, "列数", 128, 3)
        self.header = QCheckBox("首行作为表头")
        self.header.setChecked(True)
        fields.addWidget(self.header, 1, 0, 1, 4)
        self.rowspan = spin(2, 0, "合并行数", 256, 2 if self.kind == "rowspan" else 1)
        self.colspan = spin(2, 2, "合并列数", 128, 2 if self.kind == "colspan" else 1)
        hint = QLabel("从第一个数据单元格开始合并。下方预览前 5 行、6 列。")
        hint.setObjectName("muted")
        layout.addWidget(hint)
        self.preview = QTableWidget()
        self.preview.setAccessibleName("表格预览")
        self.preview.setEditTriggers(QTableWidget.NoEditTriggers)
        self.preview.setSelectionMode(QTableWidget.NoSelection)
        self.preview.setFocusPolicy(Qt.NoFocus)
        self.preview.setFixedHeight(152)
        for header in (self.preview.horizontalHeader(), self.preview.verticalHeader()):
            header.hide()
            header.setSectionResizeMode(QHeaderView.Stretch)
        layout.addWidget(self.preview)
        for field in (self.rows, self.cols, self.rowspan, self.colspan):
            field.valueChanged.connect(self._refresh)
        self.header.toggled.connect(self._refresh)
        self._refresh()

    def _refresh(self):
        first = int(self.header.isChecked())
        self.rows.setMinimum(first + 1)
        self.rowspan.setMaximum(self.rows.value() - first)
        self.colspan.setMaximum(self.cols.value())
        grid = self.preview
        grid.clearSpans()
        grid.clearContents()
        grid.setRowCount(min(5, self.rows.value()))
        grid.setColumnCount(min(6, self.cols.value()))
        if first:
            for col in range(grid.columnCount()):
                item = QTableWidgetItem(f"标题 {col + 1}")
                item.setTextAlignment(Qt.AlignCenter)
                grid.setItem(0, col, item)
        height = min(self.rowspan.value(), grid.rowCount() - first)
        width = min(self.colspan.value(), grid.columnCount())
        if height > 1 or width > 1:
            grid.setSpan(first, 0, height, width)
        grid.setItem(first, 0, QTableWidgetItem(self.text[:50] or "内容"))

    def _table_markup(self):
        cols = self.cols.value()
        height, width = self.rowspan.value(), self.colspan.value()
        spans = {key: n for key, n in (("rowspan", height), ("colspan", width)) if n > 1}
        body = escape(self.text or "内容", quote=False).replace("\n", "<br />")
        lines = ["<table>"]
        if self.header.isChecked():
            titles = "".join(f"<th>标题 {n + 1}</th>" for n in range(cols))
            lines.append(f"  <thead><tr>{titles}</tr></thead>")
        lines.append("  <tbody>")
        for row in range(self.rows.value() - int(self.header.isChecked())):
            cells = f"<td{_attributes(spans)}>{body}</td>" if row == 0 else ""
            cells += "<td></td>" * (cols - width if row < height else cols)
            lines.append(f"    <tr>{cells}</tr>")
        lines.extend(["  </tbody>", "</table>"])
        return "\n".join(lines)

    def markup(self) -> str:
        return self._link_markup() if self.kind in ("a", "anchor") else self._table_markup()

    def accept(self):
        if self.ok.isEnabled():
            super().accept()
