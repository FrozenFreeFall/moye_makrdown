"""A single plain-text buffer with switchable inline and source views."""
from html import escape
from math import ceil
import re
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QRectF, QSignalBlocker, Qt, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import (
    QColor, QContextMenuEvent, QFont, QFontMetricsF, QKeySequence, QPainter, QPainterPath, QPen,
    QTextBlockFormat, QTextCursor,
)
from PySide6.QtWidgets import QApplication, QInputDialog, QTextEdit, QToolTip

from background import background
from code_syntax import CODE_LANGUAGES, CODE_PADDING, language_name, number_prefix
from highlight import FENCE, HEADING, MONO, PREFIX, RULE, MarkdownHighlighter, MarkupIndex, in_fence, units
from highlight import with_image_width
from html_preview import EMPTY_ANCHOR
from md_table import find_tables
from render import image_display_size, preview_width
from table_controller import TableController
from toc_preview import TocPreview

Move = QTextCursor.MoveOperation
KEEP = QTextCursor.MoveMode.KeepAnchor
KEY = Qt.Key
CTRL = Qt.KeyboardModifier.ControlModifier
SHIFT = Qt.KeyboardModifier.ShiftModifier
IMAGE_TYPES = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


class SourceEdit(QTextEdit):
    """Paint fenced code in both the main buffer and the secondary source pane."""

    highlighter = None

    def paintEvent(self, event):
        # Draw below Qt's selection, input method and text, including empty lines.
        if self.highlighter:
            with QPainter(self.viewport()) as painter:
                self._paint_blocks(painter)
        super().paintEvent(event)
        # Use the final layout, since revealing Markdown can move the clicked text.
        if self.highlighter and self.hasFocus() and not self.isReadOnly():
            cursor = self.textCursor()
            if not cursor.hasSelection() and not cursor.block().layout().preeditAreaText():
                caret = self.cursorRect()
                if (self.highlighter.toc(cursor.blockNumber(), cursor.block().text())
                        or self.highlighter.html.visible(cursor.blockNumber())):
                    caret.setHeight(self.fontMetrics().height())
                if caret.right() >= self.viewport().width():
                    caret.moveRight(self.viewport().width() - 1)
                palette = self.highlighter.code_theme if in_fence(cursor.block()) else self.highlighter
                with QPainter(self.viewport()) as painter:
                    painter.fillRect(caret, QColor(palette.accent))

    def visible_blocks(self, width):
        """Use the same row bounds for the code background and line number margin."""
        layout = self.document().documentLayout()
        scroll = self.verticalScrollBar().value()
        block = self.cursorForPosition(QPoint(0, 0)).block()
        # The last few pixels of the previous row can be visible in the line gap.
        previous = block.previous()
        if previous.isValid() and previous.isVisible() and in_fence(previous):
            block = previous
        while block.isValid():
            if block.isVisible():
                rect = layout.blockBoundingRect(block).translated(0, -scroll)
                band = None
                if in_fence(block):
                    fmt = block.blockFormat()
                    gap = (round(fmt.lineHeight()) if fmt.lineHeightType() ==
                           QTextBlockFormat.LineDistanceHeight.value else 0)
                    band = QRect(0, round(rect.top()) - gap // 2, width,
                                 round(rect.bottom()) - round(rect.top()) + gap)
                if (band or rect).top() > self.viewport().height():
                    break
                if (band or rect).bottom() >= 0:
                    yield block, rect, band
            block = block.next()

    def _paint_blocks(self, painter):
        # Antialiased edges leave seams between adjacent rows at fractional DPI.
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        color = QColor(self.highlighter.code_theme.background)
        for _, _, band in self.visible_blocks(self.viewport().width()):
            if band:
                painter.fillRect(band, color)


class Editor(SourceEdit):
    fileDropped = Signal(object)
    imagePasted = Signal(object)
    zoomRequested = Signal(int)
    edited = Signal()
    commitRequested = Signal()
    layoutReady = Signal()

    def __init__(self):
        super().__init__()
        self.setAcceptRichText(False)
        self.setFrameShape(QTextEdit.Shape.NoFrame)
        self.setPlaceholderText("开始写作…")
        self.setCursorWidth(2)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.document().setDocumentMargin(0)
        self.highlighter = MarkdownHighlighter(self.document())
        self._code_numbers = False
        self._loading = False
        self.layout_pending = False
        self._layout_job = None
        self._boxes = []
        self._pictures = []
        self._equations = []
        self._html_hits = []
        self._preview_resize = QTimer(self, singleShot=True, interval=0)
        self._preview_resize.timeout.connect(self._resize_previews)
        self._toc_links = []
        self._picture_drag = None
        self.viewport().setMouseTracking(True)
        self.body_family = "Microsoft YaHei"
        self.line_distance = 5
        self.tables = TableController(self)
        self.cursorPositionChanged.connect(self.track_cursor)
        self.textChanged.connect(self._sync_code_width)
        self.document().contentsChange.connect(self._contents_changed)

    def _contents_changed(self, position, removed, added):
        if not self._loading and (removed or added):
            self.edited.emit()

    def track_cursor(self):
        if not self._loading and self.highlighter.set_active(self.textCursor().blockNumber()):
            self._preview_changed()

    @property
    def html_context(self):
        return self.highlighter.html.context

    def resizeEvent(self, event):
        super().resizeEvent(event)
        # Changing layout during QTextEdit's scrollbar calculation can cause
        # re-entrant resize events. Coalesce them and use the final width.
        if hasattr(self, "_preview_resize"):
            self._preview_resize.start()

    def _sync_preview_width(self):
        hl = self.highlighter
        width = preview_width(self)
        viewport = max(1, self.viewport().width())
        changed = width != hl.preview_width or (bool(hl.html.rows) and viewport != hl.html.width)
        hl.preview_width, hl.html.width = width, viewport
        return changed

    def _resize_previews(self):
        hl = self.highlighter
        self._sync_code_width()
        if not self._sync_preview_width() or hl.source:
            return
        if hl.html.rows:
            hl.html.refresh()  # Rehighlights the entire document, including pictures.
        else:
            # Only image rows need new spacers in a plain Markdown document.
            doc = self.document()
            cursor = doc.find("![")
            if cursor.isNull():
                return
            with hl.batch_layout():
                while not cursor.isNull():
                    block = cursor.block()
                    hl.rehighlightBlock(block)
                    cursor = doc.find("![", block.position() + block.length())
        self._preview_changed()

    @Slot()
    def _preview_changed(self):
        # Changes to a preview's height also move the table widgets below it.
        self.tables.position()
        self.viewport().update()

    def set_tocs(self, rows, headings):
        """Use the exact source locations already parsed for the sidebar outline."""
        hl = self.highlighter
        old = hl.tocs
        if old.keys() == rows and (not rows or next(iter(old.values())).headings == headings):
            return
        self._toc_links.clear()
        hl.tocs = {row: TocPreview(headings, old[row].page if row in old else 0) for row in rows}
        if hl.source:
            return
        # A moved or removed marker may leave a transparent format on another block.
        if old and old.keys() != rows:
            hl.rehighlight()
        else:
            self.document().documentLayout().documentSize()
            for row in rows:
                hl.rehighlightBlock(self.document().findBlockByNumber(row))
        self.tables.position()
        self.viewport().update()

    def configure_style(self, size, dark, source, code_theme=None):
        if source and self.tables.current:
            self.tables.to_source()
        hl = self.highlighter
        self._toc_links.clear()
        self._html_hits.clear()
        self._sync_preview_width()
        hl.configure(size, dark, code_theme)
        hl.source = source
        font = QFont()
        font.setFamilies(MONO if source else [self.body_family, "Microsoft YaHei UI", "sans-serif"])
        font.setPixelSize(size)
        self.document().setDefaultFont(font)
        self.setTabStopDistance(size * 2.2)

    def apply_style(self, size, dark, source, code_theme=None):
        self.finish_load()
        self.configure_style(size, dark, source, code_theme)
        self.highlighter.rehighlight()
        self.tables.sync()
        self._sync_code_width()
        self.update()

    def load(self, text, base=None, *, progressive=False):
        self._layout_job = None
        self.layout_pending = progressive
        self._end_resize()
        self._pictures.clear()
        self._equations.clear()
        self._html_hits.clear()
        self.highlighter.html.reset()
        self.html_context.changed.connect(self._preview_changed, Qt.UniqueConnection)
        self.highlighter.image_reflow.timeout.connect(self._preview_changed, Qt.UniqueConnection)
        self._sync_preview_width()
        self._toc_links.clear()
        self.highlighter.tocs.clear()
        self.tables.reset()
        self._loading = True
        try:
            self.highlighter.base = base
            self.highlighter.clear_images()
            self.highlighter.active = -1
            # Insertion and changing the line spacing both send contentsChange
            # for the entire buffer. Index and format only the finished text.
            doc = self.document()
            with self.highlighter.batch_layout(), QSignalBlocker(doc):
                self.setPlainText(text)
                cursor = self.textCursor()
                cursor.select(QTextCursor.SelectionType.Document)
                fmt = QTextBlockFormat()
                fmt.setLineHeight(self.line_distance, QTextBlockFormat.LineHeightTypes.LineDistanceHeight.value)
                cursor.mergeBlockFormat(fmt)
                doc.clearUndoRedoStacks()
            if progressive:
                # Include overscan for window restoration and DPI changes.
                self.highlighter.highlight_start(max(64, self.screen().size().height() // self.highlighter.size))
            else:
                self.highlighter.index_markup(self.markdown(), initial=True)
            doc.setModified(False)
        finally:
            self._loading = False
        self._sync_code_width()
        if not progressive:
            self.tables.sync(initial=True)
        self.verticalScrollBar().setValue(0)

    def queue_layout(self):
        if not self.layout_pending or self._layout_job is not None:
            return
        job = self._layout_job = object()

        def start():
            if job is not self._layout_job:
                return
            text = self.markdown()

            def apply(result):
                if job is self._layout_job:
                    # An edit may have overtaken the worker. Never apply stale offsets.
                    self.finish_load(result if text == self.markdown() else None)

            background(self, lambda: (MarkupIndex(text), find_tables(text)), apply, lambda _: apply(None))

        QTimer.singleShot(0, self, start)

    def finish_load(self, prepared=None):
        if not self.layout_pending:
            return
        self.layout_pending = False
        self._layout_job = None
        # A scroll or edit can arrive between the first frame and this turn.
        # Keep the top text position and index the live buffer without replacing it.
        bar = self.verticalScrollBar()
        anchor = self.cursorForPosition(QPoint(0, 0)) if bar.value() else None
        if anchor:
            top = self.cursorRect(anchor).top()
        self._sync_preview_width()
        if prepared is None:
            self.highlighter.index_markup(self.markdown(), initial=True)
            tables = None
        else:
            index, tables = prepared
            self.highlighter.apply_markup(index, initial=True)
        self._sync_code_width()
        self.tables.sync(initial=True, tables=tables)
        self.layoutReady.emit()
        if anchor:
            bar.setValue(bar.value() + self.cursorRect(anchor).top() - top)
        self.viewport().update()

    def markdown(self):
        # toPlainText() silently replaces non-breaking spaces with ordinary ones.
        return self.document().toRawText().replace("\u2029", "\n")

    def jump(self, number):
        self.tables.leave()
        block = self.document().findBlockByNumber(number)
        if block.isValid():
            if not block.isVisible():
                self.unfold()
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
        html = getattr(self.window(), "html_menu", None)
        if (event.reason() == QContextMenuEvent.Reason.Mouse and not self.isReadOnly()
                and not self.highlighter.source):
            for image, grip, block, line in self._pictures:
                if not image.contains(event.pos()) or not block.isValid() or block.text() != line:
                    continue
                menu = self.createStandardContextMenu(event.pos())
                menu.addSeparator()
                resize = menu.addAction("设置图片显示宽度…")
                reset = menu.addAction("恢复图片默认大小")
                if html:
                    menu.addMenu(html)
                action = menu.exec(event.globalPos())
                menu.deleteLater()
                if action == resize:
                    width, ok = QInputDialog.getInt(self, "图片显示宽度", "宽度（像素）",
                                                    max(16, round(image.width())), 16, 4096)
                    if ok:
                        self._set_picture_width(block, line, width)
                elif action == reset:
                    self._set_picture_width(block, line, None)
                return
        cursor = (self.textCursor() if event.reason() == QContextMenuEvent.Reason.Keyboard
                  else self.cursorForPosition(event.pos()))
        code = in_fence(cursor.block())
        if self.isReadOnly() or not (code or html):
            return super().contextMenuEvent(event)
        menu = self.createStandardContextMenu(event.pos())
        menu.addSeparator()
        if code:
            menu.addAction("复制代码", lambda: self.copy_code(cursor.block()))
            self.add_language_menu(menu, cursor.block())
        else:
            if not self.textCursor().hasSelection():
                self.setTextCursor(cursor)
            menu.addMenu(html)
        menu.exec(event.globalPos())
        menu.deleteLater()

    def copy_code(self, block=None):
        opening = self._code_opening(block)
        if opening is None:
            return
        lines = []
        block = opening.next()
        while block.isValid() and block.userState() > 0:
            lines.append(block.text())
            block = block.next()
        QApplication.clipboard().setText("\n".join(lines))

    def visibility(self, start, end, visible):
        doc = self.document()
        b = doc.findBlockByNumber(start)
        while b.isValid() and b.blockNumber() < end:
            b.setVisible(visible)
            b.setLineCount(1 if visible else 0)
            b = b.next()
        doc.markContentsDirty(0, doc.characterCount())
        self.viewport().update()
        self.tables.position()

    def unfold(self):
        self.visibility(0, self.document().blockCount(), True)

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
        if self._picture_drag and key == KEY.Key_Escape:
            self._end_resize()
            return
        if event.matches(QKeySequence.StandardKey.Undo):
            self.undo()
            return
        if event.matches(QKeySequence.StandardKey.Redo):
            self.redo()
            return
        if self.tables.views and not mods & CTRL and self.tables.from_cursor():
            self.tables.current.cell.keyPressEvent(event)
            return
        if key in (KEY.Key_Return, KEY.Key_Enter) and mods == CTRL:
            self.commitRequested.emit()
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
            if ("\t" in mime.text() and "\n" in mime.text().rstrip("\r\n")
                    and not in_fence(self.textCursor().block()) and not self.textCursor().block().text()
                    and ("<table" in mime.html().lower() or "Excel" in mime.html())):
                from writing import tsv_table
                try:
                    self.insertPlainText(tsv_table(mime.text()) + "\n")
                    return
                except ValueError:
                    pass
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
        self._pictures = []
        self._equations = []
        self._html_hits = []
        self._toc_links = []
        super().paintEvent(event)
        self.queue_layout()
        if self._picture_drag:
            _, _, original, _, width = self._picture_drag
            rect = QRectF(0, 0, width, width * original.height() / original.width())
            rect.moveTopLeft(original.topLeft())
            with QPainter(self.viewport()) as painter:
                painter.setPen(QPen(QColor(self.highlighter.accent), 2, Qt.DashLine))
                painter.drawRect(rect)
                badge = QRectF(0, 0, 104, 32)
                badge.moveCenter(rect.center())
                painter.fillRect(badge, QColor("#16695b"))
                painter.setPen(QColor("white"))
                painter.drawText(badge, Qt.AlignCenter, f"{width} px")

    def set_code_numbers(self, enabled):
        if enabled == self._code_numbers:
            return
        self._code_numbers = enabled
        self._sync_code_width()
        self.viewport().update()

    def _sync_code_width(self):
        if self._loading:
            return
        hl = self.highlighter
        mode = QTextEdit.WidgetWidth
        if not hl.source and hl.max_code_columns:
            metrics = QFontMetricsF(hl.code_text.font())
            count = hl.max_code_lines
            inset = 2 * CODE_PADDING
            if self._code_numbers and count:
                inset += ceil(metrics.horizontalAdvance(number_prefix(count, count)))
            width = max(1, self.viewport().width() - inset)
            # QTextEdit wraps before painting our inset. Reserve room only for
            # documents where a code line could extend past the right edge.
            if hl.max_code_columns * metrics.horizontalAdvance("0") > width:
                if self.lineWrapColumnOrWidth() != width:
                    self.setLineWrapColumnOrWidth(width)
                mode = QTextEdit.FixedPixelWidth
        if self.lineWrapMode() != mode:
            self.setLineWrapMode(mode)

    def _paint_code(self, painter, block, rect, band):
        hl = self.highlighter
        painter.fillRect(band, QColor(hl.code_theme.background))
        layout = block.layout()
        if not layout.lineCount():
            return
        number, count = hl.code_position(block.blockNumber())
        indent = CODE_PADDING
        if self._code_numbers and count:
            font = hl.code_text.font()
            prefix = number_prefix(number, count)
            indent += QFontMetricsF(font).horizontalAdvance(prefix)
            if number:
                first = layout.lineAt(0)
                painter.setFont(font)
                painter.setPen(QColor(hl.code_theme.muted))
                baseline = rect.top() + first.y() + first.ascent()
                painter.drawText(QPointF(CODE_PADDING, baseline), prefix)
        # Position the native lines so selection, cursor and mouse hit testing
        # continue to operate on the unchanged source offsets.
        for i in range(layout.lineCount()):
            line = layout.lineAt(i)
            line.setPosition(QPointF(indent, line.y()))

    def _paint_blocks(self, p):
        hl = self.highlighter
        if hl.source:
            return super()._paint_blocks(p)
        scroll = self.verticalScrollBar().value()
        width = self.viewport().width()
        first_visible = None
        for block, rect, band in self.visible_blocks(width):
            row = block.blockNumber()
            if first_visible is None:
                first_visible = row
            if fragment := hl.html.visible(row):
                if row == max(first_visible, fragment.first):
                    self._paint_html(p, fragment, scroll)
                continue
            p.setRenderHint(QPainter.RenderHint.Antialiasing, not band)
            if band:
                self._paint_code(p, block, rect, band)
                continue
            line = block.text()
            if row in hl.html.rows:
                continue
            active = row == hl.active
            m = PREFIX.match(line)
            equations = hl.formulas.get(row, ())
            if toc := hl.toc(row, line):
                self._toc_links.extend((box, row, action) for box, action in toc.paint(p, rect, self))
            elif equations and equations[0].start is None:
                formula = equations[0]
                if row == max(first_visible, formula.first):
                    self._paint_equation(p, formula, scroll)
            elif not active and (picture := hl.picture(line)) is not None:
                image, size = picture
                # Stay inside the old row until a pending resize has reflowed it.
                scale = min(1, width / size.width(), rect.height() / size.height())
                destination = QRectF(rect.left(), rect.top(), size.width()*scale, size.height()*scale)
                p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
                p.drawImage(destination, image)
                if not self.isReadOnly() and destination.width() > 0:
                    grip = QRectF(destination.right()-13, destination.bottom()-13, 13, 13)
                    p.save()
                    p.setBrush(QColor(hl.accent))
                    p.setPen(QPen(QColor("white"), 1.5))
                    p.drawRoundedRect(grip, 3, 3)
                    p.restore()
                    self._pictures.append((destination, grip.adjusted(-3, -3, 3, 3), block, line))
            elif not active and RULE.fullmatch(line):
                p.fillRect(QRectF(0, rect.center().y(), width, 1), QColor(hl.muted))
            elif m and not active and not m["num"]:
                # During reflow even a visible block can have no lines yet.
                # Calling cursorToX on an invalid QTextLine crashes native Qt.
                lines = block.layout()
                first = lines.lineAt(0) if lines.lineCount() else None
                if first is None or not first.isValid():
                    continue
                x = first.cursorToX(len(m["space"]))[0]
                y = rect.top() + first.y() + first.height()/2
                accent = QColor(hl.accent)
                if m["quote"]:
                    top = rect.top() if in_fence(block.previous()) else rect.top() - 8
                    bottom = rect.bottom() if in_fence(block.next()) else rect.bottom() + 8
                    p.fillRect(QRectF(0, top, width, bottom - top), QColor(hl.tint))
                    p.fillRect(QRectF(0, top, 3, bottom - top), accent)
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
            if (equations and equations[0].start is not None and not active
                    and row not in hl.table_pixels):
                self._paint_inline_math(p, block, rect, equations)

    def _paint_html(self, painter, fragment, scroll):
        if EMPTY_ANCHOR.fullmatch(fragment.source):
            return
        doc = self.document()
        first = doc.findBlockByNumber(fragment.first)
        last = doc.findBlockByNumber(fragment.last)
        if not first.isValid() or not last.isValid():
            return
        bounds = doc.documentLayout().blockBoundingRect
        area = bounds(first).united(bounds(last)).translated(0, -scroll)
        layout = self.highlighter.html.layout(fragment)
        if hit := layout.paint(painter, area):
            self._html_hits.append((*hit, fragment, layout.document))
            # Keep the Markdown task checkbox interactive on mixed HTML rows.
            prefix = PREFIX.match(first.text())
            block = layout.document.firstBlock()
            if (prefix and prefix["task"] and block.text().startswith(("☐", "☑"))
                    and block.layout().lineCount()):
                line = block.layout().lineAt(0)
                if line.isValid():
                    x = line.cursorToX(0)[0]
                    width = line.cursorToX(1)[0] - x
                    rect, scale = hit
                    box = QRectF(x * scale, line.y() * scale, width * scale, line.height() * scale)
                    self._boxes.append((box.translated(rect.topLeft()), first.position() + prefix.start("task")))

    def _html_at(self, point):
        for rect, scale, fragment, doc in self._html_hits:
            if rect.contains(point) and self.highlighter.html.visible(fragment.first) is fragment:
                return doc.documentLayout(), (point - rect.topLeft()) / scale, fragment
        return None

    def _html_link(self, point):
        if hit := self._html_at(point):
            layout, local, _ = hit
            return layout.anchorAt(local)
        return ""

    def _quote_cursor(self, point):
        hit = self._html_at(point)
        if not hit or not hit[2].quote:
            return None
        layout, local, fragment = hit
        pos = layout.hitTest(local, Qt.FuzzyHit)
        # Match literal lines in order. Both documents use UTF-16 offsets,
        # even when a source line wraps or includes supplementary characters.
        offset = 0
        for row, line in enumerate(fragment.source.split("\n"), fragment.first):
            prefix = re.match(r"^ {0,3}(?:>[ \t]?)+", line)
            start = prefix.end() if prefix else 0
            body = line[start:].rstrip()
            if not body:
                continue
            match = layout.document().find(body, offset)
            if match.isNull():
                # Rich markup can change the text. Keep Qt's normal click handling.
                return None
            if match.selectionStart() <= pos <= match.selectionEnd():
                block = self.document().findBlockByNumber(row)
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + start + pos - match.selectionStart())
                return cursor
            offset = match.selectionEnd()
        return None

    def viewportEvent(self, event):
        if event.type() == QEvent.ToolTip and hasattr(self, "_html_hits"):
            if hit := self._html_at(event.pos().toPointF()):
                layout, local, _ = hit
                tip = layout.formatAt(local).toCharFormat().toolTip()
                if tip:
                    QToolTip.showText(event.globalPos(), f"<qt>{escape(tip)}</qt>", self.viewport())
                    return True
        return super().viewportEvent(event)

    def _paint_inline_math(self, painter, block, rect, equations):
        hl = self.highlighter
        line = block.text()
        for formula in equations:
            preview = formula.preview(hl.size, hl.dark)
            if not preview:
                continue
            image, w, h = preview
            pos = units(line[:formula.start])
            run = block.layout().lineForTextPosition(pos)
            if run.isValid():
                x = rect.x() + run.cursorToX(pos)[0] + 2
                scale = min(1, max(1, self.viewport().width() - x - 2) / w, run.height() / h)
                y = rect.y() + run.y() + (run.height() - h * scale) / 2
                painter.setRenderHint(QPainter.SmoothPixmapTransform)
                painter.drawImage(QRectF(x, y, w * scale, h * scale), image)

    def _paint_equation(self, painter, formula, scroll):
        hl = self.highlighter
        preview = formula.preview(hl.size, hl.dark)
        if not preview:
            return
        image, width, height = preview
        doc = self.document()
        first = doc.findBlockByNumber(formula.first)
        last = doc.findBlockByNumber(formula.last)
        bounds = doc.documentLayout().blockBoundingRect
        area = bounds(first).united(bounds(last)).translated(0, -scroll)
        editing = formula.first <= hl.active <= formula.last
        if editing:
            # Use spare space next to the editable TeX without obscuring the source.
            used = 0
            block = first
            while block.isValid() and block.blockNumber() <= formula.last:
                used = max(used, block.layout().maximumWidth())
                block = block.next()
            if used + width + 24 > area.width() or height > area.height():
                return
            area.setLeft(max(used + 12, (area.width() - width) / 2))
        scale = min(1, area.width() / width, area.height() / height)
        destination = QRectF(0, 0, width * scale, height * scale)
        destination.moveCenter(area.center())
        painter.setRenderHint(QPainter.SmoothPixmapTransform)
        painter.drawImage(destination, image)
        if not editing:
            self._equations.append((destination, formula))

    def _edit_equation(self, point):
        for rect, formula in self._equations:
            if not rect.contains(point) or formula not in self.highlighter.formulas.get(formula.first, ()):
                continue
            # A click on the centered image would otherwise land after the opening $$.
            block = self.document().findBlockByNumber(formula.first)
            if block.text().strip() == "$$":
                block = block.next()
            text = block.text().rstrip()
            if block.blockNumber() == formula.last:
                text = text[:-2].rstrip()
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + units(text))
            self.setTextCursor(cursor)
            return True
        return False

    def _toc_action(self, point):
        for rect, row, (action, value) in self._toc_links:
            if not rect.contains(point):
                continue
            block = self.document().findBlockByNumber(row)
            toc = self.highlighter.toc(row, block.text()) if block.isValid() else None
            if not toc or not block.isVisible():
                continue
            if action == "jump":
                self.jump(value)
            else:
                toc.page += value
                self.document().documentLayout().documentSize()
                self.highlighter.rehighlightBlock(block)
                self.tables.position()
                self.viewport().update()
            self._toc_links.clear()
            return True
        return False

    def mousePressEvent(self, event):
        self.tables.leave()
        quote_cursor = None
        if event.button() == Qt.MouseButton.LeftButton:
            if not event.modifiers() and (link := self._html_link(event.position())):
                url = QUrl(link)
                if not self.html_context.activate(url, self):
                    reader = getattr(self.window(), "reader", None)
                    if reader and url.isRelative():
                        if not url.path() and url.hasFragment():
                            self.window().set_mode(2)
                        reader._open_link(url)
                event.accept()
                return
            if not event.modifiers() and self._toc_action(event.position()):
                event.accept()
                return
            if not self.isReadOnly() and not self.highlighter.source:
                if not event.modifiers():
                    quote_cursor = self._quote_cursor(event.position())
                if not event.modifiers() and self._edit_equation(event.position()):
                    event.accept()
                    return
                for image, grip, block, line in self._pictures:
                    if grip.contains(event.position()) and block.isValid() and block.text() == line:
                        self._picture_drag = (block, line, image, event.position(), round(image.width()))
                        self.viewport().setCursor(Qt.SizeFDiagCursor)
                        event.accept()
                        return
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
        if quote_cursor is not None:
            self.setTextCursor(quote_cursor)
        self.track_cursor()

    def _set_picture_width(self, block, line, width):
        if (self.isReadOnly() or self.highlighter.source or not block.isValid()
                or block.document() != self.document() or block.text() != line or in_fence(block)):
            return
        updated = with_image_width(line, width)
        if updated != line:
            cursor = QTextCursor(block)
            cursor.movePosition(Move.EndOfBlock, KEEP)
            cursor.beginEditBlock()
            cursor.insertText(updated)
            cursor.endEditBlock()
            self.viewport().update()

    def _end_resize(self):
        if self._picture_drag:
            self._picture_drag = None
            self.viewport().setCursor(Qt.IBeamCursor)
            self.viewport().update()

    def _drag_width(self, position):
        _, _, image, start, _ = self._picture_drag
        dx, dy = position.x() - start.x(), position.y() - start.y()
        # The upper left corner stays fixed while the lower right follows the pointer.
        delta = dx if abs(dx) >= abs(dy) else dy * image.width() / image.height()
        requested = max(16, min(4096, round(image.width() + delta)))
        return image_display_size(image.size(), preview_width(self), requested).width()

    def mouseMoveEvent(self, event):
        if self._picture_drag:
            width = self._drag_width(event.position())
            self._picture_drag = (*self._picture_drag[:4], width)
            self.viewport().update()
            event.accept()
            return
        super().mouseMoveEvent(event)
        if any(grip.contains(event.position()) for _, grip, _, _ in self._pictures):
            self.viewport().setCursor(Qt.SizeFDiagCursor)
        elif (any(rect.contains(event.position()) for rect, _, _ in self._toc_links)
              or self._html_link(event.position())):
            self.viewport().setCursor(Qt.PointingHandCursor)
        elif self.viewport().cursor().shape() in (Qt.SizeFDiagCursor, Qt.PointingHandCursor):
            self.viewport().setCursor(Qt.IBeamCursor)

    def mouseReleaseEvent(self, event):
        if self._picture_drag and event.button() == Qt.LeftButton:
            block, line, image, _, _ = self._picture_drag
            width = self._drag_width(event.position())
            self._end_resize()
            if abs(width - image.width()) >= 2:
                self._set_picture_width(block, line, width)
            event.accept()
            return
        super().mouseReleaseEvent(event)
