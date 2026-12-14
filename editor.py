"""A single plain-text buffer with switchable inline and source views."""
import re
from pathlib import Path

from PySide6.QtCore import QPoint, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor, QContextMenuEvent, QFont, QKeySequence, QPainter, QPainterPath, QPen,
    QTextBlockFormat, QTextCursor,
)
from PySide6.QtWidgets import QTextEdit

from code_syntax import language_name
from highlight import FENCE, HEADING, MONO, PREFIX, RULE, MarkdownHighlighter, in_fence, units
from table_controller import TableController

Move = QTextCursor.MoveOperation
KEEP = QTextCursor.MoveMode.KeepAnchor
KEY = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}
CODE_LANGUAGES = (
    ("Java", "java"), ("Kotlin", "kotlin"), ("XML", "xml"), ("纯文本", ""),
    ("Python", "python"), ("JavaScript", "javascript"), ("TypeScript", "typescript"),
    ("JSON", "json"), ("HTML", "html"), ("CSS", "css"), ("SQL", "sql"),
    ("C", "c"), ("C++", "cpp"), ("C#", "csharp"), ("Go", "go"),
    ("Shell", "bash"), ("YAML", "yaml"),
)


class Editor(QTextEdit):
    fileDropped = Signal(object)
    imagePasted = Signal(object)
    zoomRequested = Signal(int)
    edited = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptRichText(False)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setPlaceholderText("开始写作…")
        self.setCursorWidth(2)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.highlighter = MarkdownHighlighter(self.document())
        self._loading = False
        self._boxes = []
        self.tables = TableController(self)
        self.cursorPositionChanged.connect(self.track_cursor)
        self.document().contentsChange.connect(self._contents_changed)

    def _contents_changed(self, position, removed, added):
        if not self._loading and (removed or added):
            self.edited.emit()

    def track_cursor(self):
        if not self._loading:
            self.highlighter.set_active(self.textCursor().blockNumber())

    def apply_style(self, size, dark, source):
        if source and self.tables.current:
            self.tables.to_source()
        hl = self.highlighter
        hl.configure(size, dark)
        hl.source = source
        font = QFont()
        font.setFamilies(MONO if source else ["Microsoft YaHei", "Microsoft YaHei UI", "sans-serif"])
        font.setPixelSize(size)
        self.document().setDefaultFont(font)
        self.setTabStopDistance(size * 2.2)
        hl.rehighlight()
        self.tables.sync()
        self.viewport().update()

    def load(self, text, base=None):
        self.tables.reset()
        self._loading = True
        try:
            self.highlighter.base = base
            self.highlighter.thumbnail.cache_clear()
            self.highlighter.active = -1
            self.setPlainText(text)
            cursor = self.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            fmt = QTextBlockFormat()
            fmt.setLineHeight(5, QTextBlockFormat.LineHeightTypes.LineDistanceHeight.value)
            cursor.mergeBlockFormat(fmt)
            self.document().clearUndoRedoStacks()
            self.highlighter.rehighlight()
            self.document().setModified(False)
            self.verticalScrollBar().setValue(0)
        finally:
            self._loading = False
        self.tables.sync()

    def markdown(self):
        # toPlainText() silently replaces non-breaking spaces with ordinary ones.
        return self.document().toRawText().replace("\u2029", "\n")

    def jump(self, number):
        self.tables.leave()
        block = self.document().findBlockByNumber(number)
        if block.isValid():
            c = QTextCursor(block)
            c.movePosition(Move.EndOfBlock)
            self.setTextCursor(c)
            self.setFocus()
            rect = self.document().documentLayout().blockBoundingRect(block)
            self.verticalScrollBar().setValue(int(rect.top()) - 12)

    def _select(self, begin, end):
        c = self.textCursor()
        c.setPosition(begin)
        c.setPosition(end, KEEP)
        self.setTextCursor(c)
        self.setFocus()

    def wrap(self, left, right=None, placeholder="文字"):
        if right is None:
            right = left
        target = self.tables.current.cell if self.tables.current else self
        c = target.textCursor()
        a, b = c.selectionStart(), c.selectionEnd()
        selected = c.selectedText()
        l, r = units(left), units(right)
        if selected.startswith(left) and selected.endswith(right) and units(selected) >= l + r:
            value = selected[len(left):-len(right)]
            c.insertText(value)
            start, stop = a, a + units(value)
        elif (a >= l and b + r < target.document().characterCount()
              and Editor._span(target, a-l, a) == left and Editor._span(target, b, b+r) == right):
            c.setPosition(a - l)
            c.setPosition(b + r, KEEP)
            c.insertText(selected)
            start, stop = a - l, b - l
        else:
            value = selected or placeholder
            c.insertText(left + value + right)
            start, stop = a + l, a + l + units(value)
        Editor._select(target, start, stop)

    def _span(self, a, b):
        c = self.textCursor()
        c.setPosition(a)
        c.setPosition(b, KEEP)
        return c.selectedText()

    def blocks(self, prefix):
        """Apply a paragraph style as one undoable command."""
        if self.tables.current:
            return
        c = self.textCursor()
        start = self.document().findBlock(c.selectionStart())
        end = self.document().findBlock(max(c.selectionStart(), c.selectionEnd() - 1))
        a = start.position()
        c.setPosition(a)
        c.setPosition(end.position() + end.length() - 1, KEEP)
        lines = c.selectedText().split("\u2029")

        def replace(line, i):
            if prefix == "indent":
                return "    " + line
            if prefix == "outdent":
                return re.sub(r"^(?:\t| {1,4})", "", line)
            if not line and len(lines) > 1:
                return ""
            body = HEADING.sub("", PREFIX.sub("", line, count=1), count=1)
            return (f"{i+1}. " if prefix == "1. " else prefix) + body

        result = "\n".join(replace(line, i) for i, line in enumerate(lines))
        c.insertText(result)
        self._select(a if len(lines) > 1 else c.position(), c.position())

    def insert_block(self, value):
        if self.tables.current:
            self.tables.exit_grid(1)
        c = self.textCursor()
        before = "\n\n" if c.positionInBlock() and not c.hasSelection() else ""
        c.insertText(before + value + "\n")
        self.setTextCursor(c)
        self.setFocus()

    def code_block(self, language=""):
        if self.tables.current:
            self.wrap("`")
            return
        c = self.textCursor()
        value = c.selectedText().replace("\u2029", "\n") or "代码"
        before = "\n" if self.document().findBlock(c.selectionStart()).position() < c.selectionStart() else ""
        longest = max((len(run) for run in re.findall(r"`+", value)), default=0)
        fence = "`" * max(3, longest + 1)
        opening = before + fence + language + "\n"
        start = c.selectionStart() + units(opening)
        c.insertText(opening + value + ("" if value.endswith("\n") else "\n") + fence + "\n")
        self._select(start, start + units(value))

    def _code_opening(self, block=None):
        block = self.textCursor().block() if block is None else block
        if not in_fence(block):
            return None
        while block.previous().userState() > 0:
            block = block.previous()
        return block

    def set_code_language(self, language, block=None):
        if self.tables.current:
            return
        opening = self._code_opening(block)
        if opening is None:
            self.code_block(language)
            return
        # Edit only the language token. A separate cursor keeps selections in
        # the code body anchored to the same text when the token length changes.
        match = FENCE.match(opening.text())
        info = match[2]
        token = re.match(r"\s*(\S*)", info)
        start, end = token.span(1)
        if not language and info[end:].strip():
            language = "text"  # Keep metadata from becoming the new language.
        if token[1] != language:
            cursor = QTextCursor(opening)
            offset = opening.position() + match.start(2)
            cursor.setPosition(offset + units(info[:start]))
            cursor.setPosition(offset + units(info[:end]), KEEP)
            cursor.beginEditBlock()
            cursor.insertText(language)
            cursor.endEditBlock()
        self.setFocus()

    def add_language_menu(self, parent, block=None):
        menu = parent.addMenu("代码块语言")
        for title, language in CODE_LANGUAGES:
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setData(language)

        def sync_language():
            opening = self._code_opening(block)
            current = language_name(FENCE.match(opening.text())[2]) if opening else None
            for action in menu.actions():
                action.setChecked(action.data() == current)

        menu.aboutToShow.connect(sync_language)
        menu.triggered.connect(lambda action: self.set_code_language(action.data(), block))
        return menu

    def contextMenuEvent(self, event):
        cursor = (self.textCursor() if event.reason() == QContextMenuEvent.Reason.Keyboard
                  else self.cursorForPosition(event.pos()))
        if self.isReadOnly() or not in_fence(cursor.block()):
            return super().contextMenuEvent(event)
        menu = self.createStandardContextMenu(event.pos())
        menu.addSeparator()
        self.add_language_menu(menu, cursor.block())
        menu.exec(event.globalPos())
        menu.deleteLater()

    def _continue_line(self, c):
        line = c.block().text()
        if c.hasSelection() or in_fence(c.block()):
            return False
        m = PREFIX.match(line)
        if not m or c.positionInBlock() < m.end() or RULE.fullmatch(line):
            return False
        if not line[m.end():].strip():
            c.movePosition(Move.StartOfBlock)
            c.movePosition(Move.EndOfBlock, KEEP)
            c.removeSelectedText()
        else:
            prefix = m[0]
            if m["num"]:
                prefix = m["space"] + str(int(m["num"]) + 1) + m["dot"] + " "
            elif m["task"]:
                prefix = m["space"] + m["bullet"] + " [ ] "
            c.insertText("\n" + prefix)
        self.setTextCursor(c)
        return True

    def undo(self):
        self.tables.history(False)

    def redo(self):
        self.tables.history(True)

    def scrollContentsBy(self, dx, dy):
        super().scrollContentsBy(dx, dy)
        if hasattr(self, "tables"):
            self.tables.position()

    def keyPressEvent(self, event):
        c = self.textCursor()
        key, mods = event.key(), event.modifiers()
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
            return
        if event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
            return
        if self.tables.views and not mods & CTRL and self.tables.from_cursor():
            self.tables.current.cell.keyPressEvent(event)
            return
        if key in (KEY.Key_Return, KEY.Key_Enter) and mods in (Qt.KeyboardModifier.NoModifier, SHIFT):
            if mods == SHIFT:
                c.insertText("  \n")
                self.setTextCursor(c)
                return
            if self._continue_line(c):
                return
        if key in (KEY.Key_Tab, KEY.Key_Backtab) and not mods & CTRL:
            if key == KEY.Key_Backtab or mods & SHIFT:
                self.blocks("outdent")
            elif c.hasSelection() or PREFIX.match(c.block().text()):
                self.blocks("indent")
            else:
                self.insertPlainText("    ")
            return
        if event.matches(QKeySequence.StandardKey.Paste):
            self.paste()
            return
        super().keyPressEvent(event)
        if key in (KEY.Key_Up, KEY.Key_Down, KEY.Key_Left, KEY.Key_Right) and not mods:
            self.tables.from_cursor()

    def wheelEvent(self, event):
        if event.modifiers() & CTRL:
            self.zoomRequested.emit(1 if event.angleDelta().y() > 0 else -1)
            event.accept()
        else:
            super().wheelEvent(event)

    def canInsertFromMimeData(self, mime):
        return mime.hasText() or mime.hasImage() or mime.hasUrls()

    def insertFromMimeData(self, mime):
        if mime.hasUrls() and mime.urls() and mime.urls()[0].isLocalFile():
            path = Path(mime.urls()[0].toLocalFile())
            if path.suffix.lower() in IMAGE_TYPES:
                self.imagePasted.emit(path)
            else:
                self.fileDropped.emit(path)
        elif mime.hasImage() and not mime.hasText():
            self.imagePasted.emit(mime.imageData())
        elif mime.hasText():
            self.insertPlainText(mime.text())

    def dropEvent(self, event):
        if event.mimeData().hasUrls() or event.mimeData().hasImage():
            self.setTextCursor(self.cursorForPosition(event.position().toPoint()))
            self.insertFromMimeData(event.mimeData())
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
        else:
            super().dropEvent(event)

    def paintEvent(self, event):
        self._boxes = []
        if not self.highlighter.source:
            painter = QPainter(self.viewport())
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_blocks(painter)
            painter.end()
        super().paintEvent(event)
        # Keep the insertion point visible even in Qt's blink-off phase. Use
        # the final layout, since revealing Markdown can move the clicked text.
        if self.hasFocus() and not self.isReadOnly():
            cursor = self.textCursor()
            if not cursor.hasSelection() and not cursor.block().layout().preeditAreaText():
                caret = self.cursorRect()
                if caret.right() >= self.viewport().width():
                    caret.moveRight(self.viewport().width() - 1)
                painter = QPainter(self.viewport())
                painter.fillRect(caret, QColor(self.highlighter.accent))
                painter.end()

    def _paint_blocks(self, p):
        hl = self.highlighter
        layout = self.document().documentLayout()
        scroll = self.verticalScrollBar().value()
        width = self.viewport().width()
        block = self.cursorForPosition(QPoint(0, 0)).block()
        while block.isValid():
            rect = layout.blockBoundingRect(block).translated(0, -scroll)
            if rect.top() > self.viewport().height():
                break
            line = block.text()
            active = block.blockNumber() == hl.active
            m = PREFIX.match(line)
            if in_fence(block):
                p.fillRect(QRectF(0, rect.y()-2, width, rect.height()+6), QColor(hl.paper))
            elif not active and (image := hl.picture(line)) is not None:
                scale = min(1, width / image.width(), rect.height() / image.height())
                destination = QRectF(0, 0, image.width()*scale, image.height()*scale)
                destination.moveCenter(rect.center())
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(destination, image)
            elif not active and RULE.fullmatch(line):
                p.fillRect(QRectF(0, rect.center().y(), width, 1), QColor(hl.muted))
            elif m and not active:
                first = block.layout().lineAt(0)
                x = first.cursorToX(len(m["space"]))[0]
                y = rect.top() + first.y() + first.height()/2
                accent = QColor(hl.accent)
                if m["quote"]:
                    p.fillRect(QRectF(0, rect.top()-8, width, rect.height()+16), QColor(hl.tint))
                    p.fillRect(QRectF(0, rect.top()-8, 3, rect.height()+16), accent)
                elif m["task"]:
                    box = QRectF(x+2, y-7.5, 15, 15)
                    done = m["task"] != " "
                    p.setPen(QPen(accent, 1.4))
                    p.setBrush(accent if done else Qt.BrushStyle.NoBrush)
                    p.drawRoundedRect(box, 3, 3)
                    if done:
                        tick = QPainterPath()
                        tick.moveTo(x+5, y)
                        tick.lineTo(x+8, y+3)
                        tick.lineTo(x+14, y-3)
                        p.setPen(QPen(QColor("white"), 1.8))
                        p.drawPath(tick)
                    self._boxes.append((box.adjusted(-2, -2, 2, 2), block.position()+m.start("task")))
                elif m["bullet"]:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(accent)
                    p.drawEllipse(QRectF(x+3, y-2.5, 5, 5))
            block = block.next()

    def mousePressEvent(self, event):
        self.tables.leave()
        if event.button() == Qt.MouseButton.LeftButton:
            for rect, pos in self._boxes:
                if rect.contains(event.position()) and self._span(pos-1, pos+2).lower() in ("[ ]", "[x]"):
                    c = self.textCursor()
                    c.setPosition(pos)
                    c.movePosition(Move.NextCharacter, KEEP)
                    c.insertText("x" if c.selectedText() == " " else " ")
                    self.viewport().update()
                    event.accept()
                    return
        super().mousePressEvent(event)
        self.track_cursor()
