"""In-place table surface. Only the active cell owns a text input widget."""
from bisect import bisect_right
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import (
    QAbstractTextDocumentLayout, QColor, QFont, QFontMetrics, QKeySequence,
    QPainter, QPalette, QPen, QSyntaxHighlighter,
    QTextCharFormat, QTextCursor, QTextDocument, QTextOption,
)
from PySide6.QtWidgets import QScrollBar, QTextEdit, QWidget

from highlight import INLINE, MONO, units
from table_tools import TableTools

K = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier
ALT = Qt.KeyboardModifier.AltModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
KEEP = QTextCursor.MoveMode.KeepAnchor
ALIGN = {"left": Qt.AlignLeft, "center": Qt.AlignHCenter, "right": Qt.AlignRight}
PAD_X, PAD_Y = 11, 8
TOOLS_HEIGHT = 40

# Entries are shared by keyboard handling, the right-click menu and 更多.
COMMANDS = (
    ("row_above", "上方插入行", ""),
    ("row_below", "下方插入行", "Ctrl+Enter"),
    ("col_before", "左侧插入列", ""),
    ("col_after", "右侧插入列", ""),
    None,
    ("row_up", "上移该行", "Alt+↑"),
    ("row_down", "下移该行", "Alt+↓"),
    ("col_left", "左移该列", "Alt+←"),
    ("col_right", "右移该列", "Alt+→"),
    None,
    ("delete_row", "删除行", "Ctrl+Shift+Backspace"),
    ("delete_col", "删除列", ""),
    None,
    ("copy", "复制表格", ""),
    ("format", "格式化表格源码", ""),
    None,
    ("delete", "删除表格", ""),
)


def inline_parts(line, hl):
    """Produce styled runs without interpreting HTML or fetching resources."""
    for m in INLINE.finditer(line):
        fmt = QTextCharFormat()
        if m["code"]:
            group = "literal"
            fmt.setFontFamilies(MONO)
            fmt.setForeground(QColor(hl.literal))
            fmt.setBackground(QColor(hl.paper))
        elif m["link"]:
            group = "label"
            fmt.setFontUnderline(True)
            fmt.setForeground(QColor(hl.accent))
        elif m["bold"]:
            group = "strong"
            fmt.setFontWeight(QFont.Weight.Bold)
        elif m["del"]:
            group = "deleted"
            fmt.setFontStrikeOut(True)
        else:
            group = "italic"
            fmt.setFontItalic(True)
        yield m.start(), *m.span(group), m.end(), fmt


class CellHighlighter(QSyntaxHighlighter):
    """Show inline delimiters softly only in the cell being edited."""
    def __init__(self, cell):
        self.hl = cell.grid.hl
        super().__init__(cell.document())

    def highlightBlock(self, text):
        for start, left, right, end, fmt in inline_parts(text, self.hl):
            a, b, c, d = (units(text[:i]) for i in (start, left, right, end))
            self.setFormat(a, b-a, QColor(self.hl.muted))
            self.setFormat(b, c-b, fmt)
            self.setFormat(c, d-c, QColor(self.hl.muted))


def text_options(doc, font, align):
    doc.setDefaultFont(font)
    doc.setDocumentMargin(0)
    opt = doc.defaultTextOption()
    opt.setAlignment(ALIGN[align])
    opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
    doc.setDefaultTextOption(opt)


class CellEdit(QTextEdit):
    def __init__(self, grid):
        super().__init__(grid)
        self.grid = grid
        self.setAcceptRichText(False)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setUndoRedoEnabled(False)  # Undo belongs to the Markdown document.
        self.setCursorWidth(2)
        self.setStyleSheet("QTextEdit { border: none; padding: 0; background: transparent; }")
        self.highlighter = CellHighlighter(self)
        self.textChanged.connect(self._edited)
        self.hide()

    def _edited(self):
        if not self.grid.loading and self.grid.active:
            value = self.document().toRawText().replace("\u2029", "\n")
            self.grid.controller.edit_cell(value)

    def paintEvent(self, event):
        super().paintEvent(event)
        c = self.textCursor()
        if self.hasFocus() and not c.hasSelection() and not c.block().layout().preeditAreaText():
            p = QPainter(self.viewport())
            rect = self.cursorRect()
            if rect.right() >= self.viewport().width():
                rect.moveRight(self.viewport().width()-1)
            p.fillRect(rect, QColor(self.grid.hl.accent))
            p.end()

    def contextMenuEvent(self, event):
        self.grid.controller.menu(event.globalPos())

    def canInsertFromMimeData(self, mime):
        return mime.hasText() or mime.hasImage()

    def insertFromMimeData(self, mime):
        if mime.hasText():
            self.insertPlainText(mime.text())
        elif mime.hasImage():
            self.grid.controller.editor.imagePasted.emit(mime.imageData())

    def wheelEvent(self, event):
        self.grid.wheelEvent(event)

    def keyPressEvent(self, event):
        key, mods = event.key(), event.modifiers()
        ctrl = self.grid.controller
        if event.matches(QKeySequence.StandardKey.Undo):
            ctrl.history(False)
        elif event.matches(QKeySequence.StandardKey.Redo) or (key == K.Key_Y and mods == CTRL):
            ctrl.history(True)
        elif key == K.Key_Escape:
            ctrl.exit_grid(1, create=False)
        elif key in (K.Key_Tab, K.Key_Backtab):
            ctrl.tab(-1 if key == K.Key_Backtab or mods & SHIFT else 1)
        elif key in (K.Key_Return, K.Key_Enter):
            if mods & CTRL:
                ctrl.command("row_below")
            elif mods & SHIFT:
                self.insertPlainText("\n")
            else:
                ctrl.step(1, 0)
        elif key == K.Key_Backspace and mods == CTRL | SHIFT:
            ctrl.command("delete_row")
        elif key in (K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right) and mods == ALT:
            ctrl.command({K.Key_Up: "row_up", K.Key_Down: "row_down",
                          K.Key_Left: "col_left", K.Key_Right: "col_right"}[key])
        elif not mods and key in (K.Key_Up, K.Key_Down, K.Key_Left, K.Key_Right):
            c = self.textCursor()
            if key == K.Key_Left and c.atStart() and not c.hasSelection():
                ctrl.step(0, -1)
            elif key == K.Key_Right and c.atEnd() and not c.hasSelection():
                ctrl.step(0, 1)
            elif key in (K.Key_Up, K.Key_Down) and not c.movePosition(
                    QTextCursor.Up if key == K.Key_Up else QTextCursor.Down):
                ctrl.step(-1 if key == K.Key_Up else 1, 0)
            else:
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)


class TableGrid(QWidget):
    """A grid anchored to the source range. The document scrolls vertically."""
    def __init__(self, controller):
        super().__init__(controller.editor.viewport())
        self.controller = controller
        self.hl = controller.editor.highlighter
        self.model = None
        self.raw = ""
        self.row = self.col = 0
        self.loading = False
        self.drag_anchor = None
        self.highlighted = set()
        self.setCursor(Qt.IBeamCursor)
        self.tools = TableTools(self)
        self.tools.setCursor(Qt.ArrowCursor)
        self.tools.hide()
        self.tools.more.connect(controller.menu)
        self.tools.resized.connect(controller.resize_table)
        self.tools.aligned.connect(controller.align)
        self.cell = CellEdit(self)
        # A press on a NoFocus tool button otherwise gives focus to the
        # outer QTextEdit, deactivating the table before clicked is delivered.
        self.tools.setFocusPolicy(Qt.ClickFocus)
        self.tools.setFocusProxy(self.cell)
        self.bar = QScrollBar(Qt.Horizontal, self)
        self.bar.setCursor(Qt.ArrowCursor)
        self.bar.valueChanged.connect(self.reposition)
        self.bar.hide()
        self._document = lru_cache(maxsize=384)(self._cell_document)
        # Keep measurements longer than the much heavier text documents.
        # Reflow then only needs to lay out changed or newly visible cells.
        self._height = lru_cache(maxsize=8192)(
            lambda *args: ceil(self._document(*args).size().height()))
        self._style = None

    @property
    def active(self):
        return self.controller.current is self

    def _cell_document(self, value, header, align, width):
        doc = QTextDocument()
        text_options(doc, self.fonts[header], align)
        cursor = QTextCursor(doc)
        for i, line in enumerate(value.split("\n")):
            if i:
                cursor.insertBlock()
            tail = 0
            for start, left, right, end, fmt in inline_parts(line, self.hl):
                cursor.insertText(line[tail:start], QTextCharFormat())
                cursor.insertText(line[left:right], fmt)
                tail = end
            cursor.insertText(line[tail:], QTextCharFormat())
        doc.setTextWidth(width)
        return doc

    def _cell_key(self, r, c):
        return (self.model.cells[r][c], r == 0, self.model.alignments[c],
                self.xs[c+1] - self.xs[c] - 2*PAD_X)

    def configure(self, model, raw, width):
        """Calculate row heights before reserving their space in QTextEdit."""
        self.loading = True
        try:
            self.model, self.raw = model, raw
            self.row, self.col = min(self.row, model.rows-1), min(self.col, model.cols-1)
            style = (self.hl.size, self.hl.dark)
            if style != self._style:
                self._style = style
                self._document.cache_clear()
                self._height.cache_clear()
                body = QFont("Microsoft YaHei")
                body.setPixelSize(max(12, self.hl.size-1))
                head = QFont(body)
                head.setBold(True)
                self.fonts = (body, head)
                self.line_height = max(QFontMetrics(f).height() for f in self.fonts)
                self.background = QColor("#202426" if self.hl.dark else "#ffffff")
                self.border = QColor("#46504f" if self.hl.dark else "#d5deda")
                self.bar.setStyleSheet("QScrollBar:horizontal { background: "
                                       + self.background.name() + "; }")
                self.cell.highlighter.rehighlight()
            total = max(width, model.cols * max(88, self.hl.size*5))
            self.xs = [round(c*total/model.cols) for c in range(model.cols+1)]
            self.bar.setRange(0, total-width)
            self.bar.setPageStep(width)
            self.bar.setVisible(total > width)
            self.bar_height = 14 if total > width else 0
            if self.active:
                self._sync_cell()
            self.heights = []
            for r, values in enumerate(model.cells):
                height = self.line_height
                for c, value in enumerate(values):
                    if self.active and (r, c) == (self.row, self.col):
                        height = max(height, ceil(self.cell.document().size().height()))
                    elif value:
                        height = max(height, self._height(*self._cell_key(r, c)))
                self.heights.append(height + 2*PAD_Y + 2)
            # The final block's bounding rectangle excludes its line distance.
            self.heights[-1] += self.bar_height + 5
            return [TOOLS_HEIGHT] + self.heights
        finally:
            self.loading = False

    def _sync_cell(self):
        r, c = self.row, self.col
        doc = self.cell.document()
        text_options(doc, self.fonts[r == 0], self.model.alignments[c])
        value = self.model.cells[r][c]
        if value != doc.toRawText().replace("\u2029", "\n"):
            self.cell.setPlainText(value)
        width = self.xs[c+1] - self.xs[c] - 2*PAD_X
        self.cell.resize(width, self.cell.height())
        doc.setTextWidth(width)
        self.tools.configure(self.model.rows, self.model.cols, self.model.alignments[c], self.hl.dark)

    def place(self, top, width, offsets):
        self.ys = offsets
        self.ys[-1] -= self.bar_height
        self.setGeometry(0, top, width, self.ys[-1] + self.bar_height)
        self.reposition()
        self.show()

    def reposition(self):
        if self.loading or not hasattr(self, "ys"):
            return
        # Keep the controls within reach while scrolling through a tall table.
        pinned = max(0, -self.y())
        self.tools.setGeometry(0, min(pinned, self.height()-TOOLS_HEIGHT), self.width(), 38)
        self.bar.setGeometry(0, min(self.ys[-1], self.parentWidget().height()-self.y()
                                   - self.bar_height), self.width(), self.bar_height)
        if self.active:
            rect = self.rect_for(self.row, self.col)
            self.cell.setGeometry(rect.adjusted(PAD_X, PAD_Y, -PAD_X, -PAD_Y))
            self.cell.show()
            self.tools.raise_()
            self.bar.raise_()
        self.tools.setVisible(self.active)
        self.update()

    def deactivate(self):
        self.drag_anchor = None
        self.cell.hide()
        self.tools.hide()
        self.update()

    def rect_for(self, row, col):
        return QRect(self.xs[col] - self.bar.value(), self.ys[row],
                     self.xs[col+1]-self.xs[col], self.ys[row+1]-self.ys[row])

    def at(self, point):
        row = bisect_right(self.ys, point.y()) - 1
        col = bisect_right(self.xs, point.x()+self.bar.value()) - 1
        if 0 <= row < self.model.rows and 0 <= col < self.model.cols:
            return row, col
        return None

    def ensure_cell(self):
        rect = self.rect_for(self.row, self.col)
        if rect.left() < 0:
            self.bar.setValue(self.xs[self.col])
        elif rect.right() >= self.width():
            self.bar.setValue(self.xs[self.col+1]-self.width())
        scroll = self.controller.editor.verticalScrollBar()
        height = self.parentWidget().height()
        y = self.y() + rect.top()
        bottom = y + rect.height() + self.bar_height
        if rect.height() > height-TOOLS_HEIGHT:
            y += self.cell.cursorRect().y()
            bottom = y + self.cell.cursorRect().height() + 2*PAD_Y + self.bar_height
        if y < TOOLS_HEIGHT:
            scroll.setValue(scroll.value() + y-TOOLS_HEIGHT)
        elif bottom > height:
            scroll.setValue(scroll.value() + bottom-height)

    def paintEvent(self, event):
        if not self.model or not hasattr(self, "ys"):
            return
        p = QPainter(self)
        dirty = event.rect()
        p.fillRect(dirty, self.background)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette.setColor(QPalette.Text, QColor(self.hl.ink))
        before = max(0, bisect_right(self.ys, dirty.top()) - 1)
        after = min(self.model.rows, bisect_right(self.ys, dirty.bottom()))
        for r in range(before, after):
            for c in range(self.model.cols):
                rect = self.rect_for(r, c)
                if not rect.intersects(dirty):
                    continue
                if (r, c) in self.highlighted:
                    p.fillRect(rect, QColor(self.hl.tint))
                elif r == 0:
                    p.fillRect(rect, QColor(self.hl.paper))
                if self.active and (r, c) == (self.row, self.col):
                    continue
                if self.model.cells[r][c]:
                    doc = self._document(*self._cell_key(r, c))
                    p.save()
                    p.setClipRect(rect)
                    p.translate(rect.x()+PAD_X, rect.y()+PAD_Y)
                    doc.documentLayout().draw(p, context)
                    p.restore()
        p.setPen(self.border)
        for y in self.ys:
            p.drawLine(0, min(y, self.ys[-1]-1), self.width()-1, min(y, self.ys[-1]-1))
        for x in self.xs:
            left = min(x, self.xs[-1]-1) - self.bar.value()
            p.drawLine(left, self.ys[0], left, self.ys[-1]-1)
        if self.active:
            p.setPen(QPen(QColor(self.hl.accent), 2))
            p.drawRect(self.rect_for(self.row, self.col).adjusted(1, 1, -1, -1))
        p.end()

    def mousePressEvent(self, event):
        at = self.at(event.position().toPoint())
        if at is None:
            return
        self.controller.activate(self, *at)
        point = self.cell.viewport().mapFromGlobal(event.globalPosition().toPoint())
        cursor = self.cell.cursorForPosition(point)
        self.cell.setTextCursor(cursor)
        if event.button() == Qt.LeftButton:
            self.drag_anchor = cursor.position()

    def mouseMoveEvent(self, event):
        if self.drag_anchor is not None and (event.buttons() & Qt.LeftButton):
            local = self.cell.viewport().mapFromGlobal(event.globalPosition().toPoint())
            cursor = self.cell.cursorForPosition(local)
            end = cursor.position()
            cursor.setPosition(self.drag_anchor)
            cursor.setPosition(end, KEEP)
            self.cell.setTextCursor(cursor)

    def mouseReleaseEvent(self, event):
        self.drag_anchor = None

    def contextMenuEvent(self, event):
        at = self.at(event.pos())
        if at is not None:
            self.controller.activate(self, *at)
            self.controller.menu(event.globalPos())

    def wheelEvent(self, event):
        if event.modifiers() & SHIFT and self.bar.maximum():
            self.bar.setValue(self.bar.value() - event.angleDelta().y())
            event.accept()
        else:
            self.controller.editor.wheelEvent(event)
