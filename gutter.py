"""Margin controls for paragraph moves, code line numbers and heading folds."""
from PySide6.QtCore import QEvent, QPoint, Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget, QFrame

from highlight import in_fence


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
        doc = editor.document()
        current = editor.textCursor().blockNumber()
        block = editor.cursorForPosition(QPoint(0, 0)).block()
        headings = {n: i for i, (n, _, _) in enumerate(self.owner.w.headings)}
        offset = editor.verticalScrollBar().value()
        geometry = doc.documentLayout().blockBoundingRect
        number = 0
        with QPainter(self) as p:
            font = p.font()
            font.setPixelSize(12)
            p.setFont(font)
            while block.isValid():
                if block.isVisible():
                    rect = geometry(block).translated(0, -offset)
                    if rect.top() >= self.height():
                        break
                    row = block.blockNumber()
                    y = int(rect.top()) + min(20, max(10, int(rect.height()/2)))
                    marker, op = "", None
                    if row in headings and block.next().isValid():
                        marker = "⌄" if block.next().isVisible() else "›"
                        op = "fold"
                    elif in_fence(block) and block.previous().userState() > 0 and block.userState() > 0:
                        if number == 0:
                            previous = block.previous()
                            while previous.isValid() and previous.previous().userState() > 0:
                                number += 1
                                previous = previous.previous()
                        number += 1
                        marker = str(number) if self.owner.numbers.isChecked() else ""
                    else:
                        number = 0
                        if row in (self.hover, current) and block.text().strip() and not in_fence(block):
                            marker, op = "⠿", "move"
                    if marker:
                        p.setPen(QColor(editor.highlighter.accent if self.hover == row else editor.highlighter.muted))
                        p.drawText(0, y-10, self.width()-3, 20, Qt.AlignCenter, marker)
                        if op:
                            self.actions.append((y, row, op))
                block = block.next()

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
