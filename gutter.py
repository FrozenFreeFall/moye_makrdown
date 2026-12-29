"""Margin controls for paragraph moves, code line numbers and heading folds."""
from math import ceil

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QColor, QFontMetricsF, QPainter
from PySide6.QtWidgets import QWidget, QFrame

from code_syntax import CODE_PADDING, number_prefix


class Margin(QWidget):
    widthChanged = Signal()
    CONTROL_WIDTH = 42

    def __init__(self, owner):
        self.owner, self.ed = owner, owner.ed
        super().__init__(self.ed)
        self.setMouseTracking(True)
        self.actions = []
        self.drag = None
        self.hover = -1
        self.rule = QFrame(self.ed.viewport())
        self.rule.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.rule.setStyleSheet("background:#269d8a;")
        self.rule.hide()
        self.ed.viewport().installEventFilter(self)
        self.ed.verticalScrollBar().valueChanged.connect(self.update)
        self.ed.cursorPositionChanged.connect(self.update)
        self.number_width = 0
        self.ed.textChanged.connect(self.refresh)
        owner.numbers.toggled.connect(self.refresh)
        self.refresh()

    def refresh(self):
        hl = self.ed.highlighter
        enabled = self.owner.numbers.isChecked()
        self.ed.set_code_numbers(enabled)
        count = hl.max_code_lines if enabled and hl.source else 0
        width = 0
        if count:
            metrics = QFontMetricsF(hl.code_text.font())
            width = CODE_PADDING + ceil(metrics.horizontalAdvance(number_prefix(count, count)))
        if width != self.number_width:
            self.number_width = width
            self.widthChanged.emit()
        self.place()
        self.update()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show):
            self.place()
        return False

    def place(self):
        viewport = self.ed.viewport()
        width = min(max(self.CONTROL_WIDTH, self.number_width), viewport.x())
        self.setGeometry(viewport.x()-width, viewport.y(), width, viewport.height())
        self.raise_()

    def paintEvent(self, event):
        self.actions.clear()
        editor = self.ed
        current = editor.textCursor().blockNumber()
        headings = {n: i for i, (n, _, _) in enumerate(self.owner.w.headings)}
        hl = editor.highlighter
        theme = hl.code_theme
        numbers = self.owner.numbers.isChecked()
        code_font = hl.code_text.font()
        metrics = QFontMetricsF(code_font)
        controls = min(self.CONTROL_WIDTH, self.width())
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            font = p.font()
            font.setPixelSize(12)
            for block, rect, band in editor.visible_blocks(self.width()):
                row = block.blockNumber()
                if band:
                    if not hl.source:
                        continue
                    number, count = hl.code_position(row) if numbers else (0, 0)
                    prefix = number_prefix(number, count) if count else ""
                    x = self.width() - metrics.horizontalAdvance(prefix)
                    band.setLeft(max(0, int(x) - CODE_PADDING))
                    p.fillRect(band, QColor(theme.background))
                    if number and block.layout().lineCount():
                        # Only the first visual line of a wrapped paragraph gets a number.
                        line = block.layout().lineAt(0)
                        baseline = rect.top() + line.y() + line.ascent()
                        p.setFont(code_font)
                        p.setPen(QColor(theme.muted))
                        p.drawText(QPointF(x, baseline), prefix)
                    continue
                y = int(rect.top()) + min(20, max(10, int(rect.height()/2)))
                if row in headings and block.next().isValid():
                    marker, op = ("⌄" if block.next().isVisible() else "›"), "fold"
                elif row in (self.hover, current) and block.text().strip():
                    marker, op = "⠿", "move"
                else:
                    continue
                p.setFont(font)
                p.setPen(QColor(hl.accent if self.hover == row else hl.muted))
                p.drawText(self.width()-controls, y-10, controls-3, 20, Qt.AlignCenter, marker)
                self.actions.append((y, row, op))

    def hit(self, event):
        if event.position().x() < self.width() - self.CONTROL_WIDTH:
            return None
        return next(((row, op) for y, row, op in self.actions if abs(event.position().y()-y) <= 10), None)

    def leaveEvent(self, event):
        if not self.drag:
            self.hover = -1
            self.update()

    def mousePressEvent(self, event):
        if event.button() != Qt.LeftButton or not (hit := self.hit(event)):
            return
        row, op = hit
        if op == "fold":
            i = next((idx for idx, (n, _, _) in enumerate(self.owner.w.headings) if n == row), -1)
            self.owner.fold(i)
            self.update()
        else:
            self.drag = (self.ed.document(), row, self.ed.document().revision())
            self.setCursor(Qt.ClosedHandCursor)

    def target(self, event):
        y = int(event.position().y())
        b = self.ed.cursorForPosition(QPoint(1, y)).block()
        r = self.ed.document().documentLayout().blockBoundingRect(b)
        r.translate(0, -self.ed.verticalScrollBar().value())
        below = y > r.center().y()
        return b.blockNumber()+int(below), int(r.bottom() if below else r.top())

    def mouseMoveEvent(self, event):
        if self.drag:
            n, y = self.target(event)
            self.rule.setGeometry(0, y, self.ed.viewport().width(), 2)
            self.rule.show()
            self.rule.raise_()
        else:
            self.hover = self.ed.cursorForPosition(QPoint(0, int(event.position().y()))).blockNumber()
            self.update()
            self.setCursor(Qt.PointingHandCursor)
            self.setToolTip("点击折叠标题，拖动圆点移动段落")

    def mouseReleaseEvent(self, event):
        self.rule.hide()
        if self.drag:
            doc, start, revision = self.drag
            self.drag = None
            self.unsetCursor()
            if doc is self.ed.document() and doc.revision() == revision:
                self.owner.move(start, start+1, self.target(event)[0])
        self.update()
