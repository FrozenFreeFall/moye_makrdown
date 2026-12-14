"""Controls shared by table insertion and inline table editing."""
from PySide6.QtCore import QPoint, QRect, Qt, Signal
from PySide6.QtGui import QColor, QIntValidator, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QToolButton, QVBoxLayout, QWidget,
)


class _Grid(QWidget):
    hovered = Signal(int, int)
    clicked = Signal(int, int)
    pitch = 24

    def __init__(self, dark):
        super().__init__()
        self.setFixedSize(6 * self.pitch, 10 * self.pitch)
        self.setMouseTracking(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.rows = self.cols = 0
        self.colors = tuple(map(QColor, (
            ("#576764", "#394844", "#75cfba", "#397b70") if dark else
            ("#cdd8d6", "#ebefee", "#16786c", "#76b4a8")
        )))

    def paintEvent(self, event):
        edge, header, selected_header, selected = self.colors
        p = QPainter(self)
        for row in range(10):
            for col in range(6):
                cell = QRect(col * self.pitch + 2, row * self.pitch + 2,
                             self.pitch - 4, self.pitch - 4)
                if row < self.rows and col < self.cols:
                    p.fillRect(cell, selected if row else selected_header)
                else:
                    if row == 0:
                        p.fillRect(cell, header)
                    p.setPen(edge)
                    p.drawRect(cell.adjusted(0, 0, -1, -1))
        p.end()

    def _emit_at(self, event, signal):
        pt = event.position().toPoint()
        if self.rect().contains(pt):
            signal.emit(pt.y() // self.pitch + 1, pt.x() // self.pitch + 1)

    def mouseMoveEvent(self, event):
        self._emit_at(event, self.hovered)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._emit_at(event, self.clicked)


class SizePicker(QFrame):
    """Non-blocking popup. Both the grid and the fields include the header row."""
    chosen = Signal(int, int)
    dismissed = Signal()

    def __init__(self, parent, rows, cols, dark):
        super().__init__(parent, Qt.WindowType.Popup | Qt.WindowType.FramelessWindowHint)
        self.setObjectName("sizePicker")
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_NoMouseReplay)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 18, 14, 14)
        layout.setSpacing(12)
        self.grid = _Grid(dark)
        layout.addWidget(self.grid, alignment=Qt.AlignmentFlag.AlignHCenter)
        divider = QFrame()
        divider.setObjectName("divider")
        divider.setFixedHeight(1)
        layout.addWidget(divider)

        fields = QHBoxLayout()
        fields.setSpacing(5)
        layout.addLayout(fields)
        self.row_input = self._field("行数（含表头）", max(1000, rows))
        self.col_input = self._field("列数", max(100, cols))
        self.confirm = QPushButton("确定")
        self.confirm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.confirm.clicked.connect(self._apply)
        for control in (self.row_input, QLabel("行"), QLabel("×"), self.col_input, QLabel("列")):
            fields.addWidget(control)
        fields.addSpacing(4)
        fields.addWidget(self.confirm)
        self.grid.hovered.connect(self._preview)
        self.grid.clicked.connect(self._choose)
        self._preview(rows, cols)
        bg, line, fg, accent = (("#242c2e", "#4a5657", "#dce3e4", "#75cfba") if dark else
                                 ("#ffffff", "#d9e1df", "#303a3c", "#16786c"))
        self._paper, self._border = QColor(bg), QColor(line)
        self.setStyleSheet(f"""
            QFrame#divider {{ background:{line}; }}
            QLabel, QLineEdit {{ color:{fg}; }}
            QLineEdit {{ padding:4px; background:{bg}; border:1px solid {line}; border-radius:4px; }}
            QLineEdit:focus {{ border-color:{accent}; }}
            QPushButton {{ background:{accent}; color:{bg}; border:none; padding:5px 10px; border-radius:4px; }}
            QPushButton:disabled {{ background:{line}; }}
        """)
        self.setFixedSize(self.sizeHint())

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setBrush(self._paper)
        p.setPen(self._border)
        p.drawRoundedRect(self.rect().adjusted(0, 0, -1, -1), 8, 8)
        p.end()

    def _field(self, label, limit):
        field = QLineEdit()
        field.setAlignment(Qt.AlignmentFlag.AlignCenter)
        field.setFixedWidth(48)
        field.setAccessibleName(label)
        field.setToolTip(f"{label}  1–{limit}")
        field.setValidator(QIntValidator(1, limit, field))
        field.setMaxLength(len(str(limit)))
        field.textChanged.connect(self._sync)
        return field

    def popup(self, global_point: QPoint):
        screen = QApplication.screenAt(global_point) or self.screen()
        area = screen.availableGeometry()
        x, y = global_point.x(), global_point.y()
        if y + self.height() > area.bottom() + 1:
            y -= self.height() + 36
        x = max(area.left(), min(x, area.right() - self.width() + 1))
        y = max(area.top(), min(y, area.bottom() - self.height() + 1))
        self.move(x, y)
        self.show()
        self.row_input.setFocus()
        self.row_input.selectAll()

    def _preview(self, rows, cols):
        self.row_input.setText(str(rows))
        self.col_input.setText(str(cols))

    def _sync(self):
        for attr, field in (("rows", self.row_input), ("cols", self.col_input)):
            value = int(field.text()) if field.text().isdecimal() and field.hasAcceptableInput() else 0
            setattr(self.grid, attr, value)
        self.confirm.setEnabled(bool(self.grid.rows and self.grid.cols))
        self.grid.update()

    def _apply(self):
        if self.confirm.isEnabled():
            self._choose(self.grid.rows, self.grid.cols)

    def _choose(self, rows, cols):
        if not self.isVisible():
            return
        self.close()
        self.chosen.emit(rows, cols)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._apply()
        else:
            super().keyPressEvent(event)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.dismissed.emit()


class _Button(QToolButton):
    def __init__(self, symbol, label):
        super().__init__()
        self.symbol = symbol
        self.dark = False
        self.setAccessibleName(label)
        self.setToolTip(label)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFixedSize(64 if symbol == "more" else 32, 30)

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        ink = "#c2cecd" if self.dark else "#526260"
        if self.isChecked():
            ink = "#75cfba" if self.dark else "#16786c"
        p.setPen(QPen(QColor(ink), 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        if self.symbol == "size":
            for y in (7, 17):
                for x in (8, 18):
                    p.drawRect(x, y, 6, 6)
        elif self.symbol == "more":
            p.drawText(QRect(4, 0, 38, 30), Qt.AlignmentFlag.AlignCenter, "更多")
            p.drawLine(45, 13, 49, 17)
            p.drawLine(49, 17, 53, 13)
        else:
            x = {"left": 8, "center": 11, "right": 14}[self.symbol]
            p.drawLine(8, 9, 24, 9)
            p.drawLine(x, 15, x + 10, 15)
            p.drawLine(8, 21, 24, 21)
        p.end()


class TableTools(QWidget):
    resized = Signal(int, int)
    aligned = Signal(str)
    more = Signal(QPoint)

    def __init__(self, parent):
        super().__init__(parent)
        self.setFixedHeight(38)
        self.picker = None
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.setSpacing(2)
        self.grid_button = _Button("size", "调整表格大小")
        self.grid_button.setCheckable(True)
        self.grid_button.clicked.connect(self._open_picker)
        layout.addWidget(self.grid_button)
        group = QButtonGroup(self)
        self.alignment_buttons = {}
        for key, label in (("left", "整列左对齐"), ("center", "整列居中对齐"), ("right", "整列右对齐")):
            button = _Button(key, label)
            button.setCheckable(True)
            group.addButton(button)
            layout.addWidget(button)
            self.alignment_buttons[key] = button
        group.buttonClicked.connect(lambda button: self.aligned.emit(button.symbol))
        layout.addStretch()
        self.more_button = _Button("more", "更多表格操作")
        layout.addWidget(self.more_button)
        self.more_button.clicked.connect(lambda: self.more.emit(
            self.more_button.mapToGlobal(QPoint(0, self.more_button.height()))))
        self.dark = None
        self.configure(3, 3, "left", False)

    def paintEvent(self, event):
        # On tall tables the toolbar stays at the top of the viewport.
        painter = QPainter(self)
        painter.fillRect(event.rect(), QColor("#202426" if self.dark else "#ffffff"))
        painter.end()

    def configure(self, rows: int, cols: int, alignment: str, dark: bool):
        self.rows, self.cols = rows, cols
        self.alignment_buttons.get(alignment, self.alignment_buttons["left"]).setChecked(True)
        if self.dark != dark:
            self.dark = dark
            self.update()
            for button in (self.grid_button, *self.alignment_buttons.values(), self.more_button):
                button.dark = dark
                button.update()

    def _open_picker(self):
        if self.picker is not None:
            self.picker.deleteLater()
        self.picker = SizePicker(self, self.rows, self.cols, self.dark)
        self.picker.chosen.connect(self.resized)
        self.picker.dismissed.connect(lambda: self.grid_button.setChecked(False))
        self.picker.popup(self.grid_button.mapToGlobal(QPoint(0, self.grid_button.height() + 3)))
