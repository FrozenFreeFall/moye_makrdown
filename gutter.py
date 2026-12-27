"""Margin controls for paragraph moves, code line numbers and heading folds."""
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget, QFrame


class Margin(QWidget):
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
        self.ed.textChanged.connect(self.update)
        self.place()

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Move, QEvent.Resize, QEvent.Show):
            self.place()
        return False

    def place(self):
        viewport = self.ed.viewport()
        width = min(42, viewport.x())
        self.setGeometry(viewport.x()-width, viewport.y(), width, viewport.height())
        self.raise_()

    def paintEvent(self, event):
        self.actions.clear()
        editor = self.ed
        current = editor.textCursor().blockNumber()
        headings = {n: i for i, (n, _, _) in enumerate(self.owner.w.headings)}
        theme = editor.highlighter.code_theme
        numbers = self.owner.numbers.isChecked()
        with QPainter(self) as p:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            font = p.font()
            font.setPixelSize(12)
            p.setFont(font)
            for block, rect, band in editor.visible_blocks(self.width()):
                row = block.blockNumber()
                y = int(rect.top()) + min(20, max(10, int(rect.height()/2)))
                if band:
                    if not numbers:
                        band.setLeft(max(0, self.width() - 6))
                    p.fillRect(band, QColor(theme.background))
                    if numbers:
                        p.fillRect(self.width() - 6, band.top(), 1, band.height(), QColor(theme.border))
                    if not numbers or block.userState() <= 0:
                        continue
                    if number := editor.highlighter.code_number(row):
                        p.setPen(QColor(theme.accent if row in (self.hover, current) else theme.muted))
                        p.drawText(0, y-10, self.width()-7, 20, Qt.AlignCenter, str(number))
                    continue
                if row in headings and block.next().isValid():
                    marker, op = ("⌄" if block.next().isVisible() else "›"), "fold"
                elif row in (self.hover, current) and block.text().strip():
                    marker, op = "⠿", "move"
                else:
                    continue
                p.setPen(QColor(editor.highlighter.accent if self.hover == row else editor.highlighter.muted))
                p.drawText(0, y-10, self.width()-3, 20, Qt.AlignCenter, marker)
                self.actions.append((y, row, op))

    def hit(self, event):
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
