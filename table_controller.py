"""Synchronize in-place grid widgets with one undoable Markdown document."""
from functools import lru_cache
from math import ceil

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QFont, QFontMetricsF, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox, QTextEdit

from highlight import units
from md_table import Table, alignment_edit, encode_cell, find_tables
from table_tools import SizePicker
from table_view import COMMANDS, TableGrid

KEEP = QTextCursor.MoveMode.KeepAnchor


class TableController(QObject):
    activeChanged = Signal()

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.views = []
        self._parsed_text = ""
        self.current = None
        self.picker = None
        self.busy = False
        self.refresh = QTimer(self, singleShot=True, interval=0)
        self.refresh.timeout.connect(self.sync)
        editor.edited.connect(self.schedule)
        editor.selectionChanged.connect(self.selection)
        editor.viewport().installEventFilter(self)
        QApplication.instance().focusChanged.connect(self._focus_changed)

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Resize and self.views:
            self.schedule()
        return False

    def schedule(self):
        if not self.busy and not self.editor.highlighter.source:
            self.refresh.start()

    def _focus_changed(self, old, new):
        if (self.current and not self.busy and new is not None
                and new.window() == self.editor.window()):
            if new == self.editor or (not self.current.isAncestorOf(new)
                                      and new.focusPolicy() == Qt.StrongFocus
                                      and not QApplication.activePopupWidget()):
                self.leave()

    def leave(self):
        if self.current:
            grid, self.current = self.current, None
            grid.deactivate()
            self.activeChanged.emit()
            self.schedule()

    def reset(self):
        self.refresh.stop()
        self.current = None
        for view in self.views:
            view.hide()
            view.deleteLater()
        self.views.clear()
        self._parsed_text = ""
        self.editor.highlighter.table_pixels.clear()

    def sync(self, *, initial=False, tables=None):
        """Read Markdown changes, including paste, search/replace, undo and redo."""
        if self.busy or self.editor._loading:
            return
        self.refresh.stop()
        self.busy = True
        try:
            # Resizing and style changes need new row heights, but the
            # Markdown ranges and cell contents are still valid.
            text = "" if self.editor.highlighter.source else self.editor.markdown()
            if text != self._parsed_text:
                self._sync_views(text, tables)
            self._layout(initial=initial)
        finally:
            self.busy = False
        self.position()
        self.selection()

    def _sync_views(self, text, tables):
        if tables is None:
            tables = find_tables(text) if text else []
        lines = text.split("\n") if tables else []
        while len(self.views) > len(tables):
            view = self.views.pop()
            if self.current == view:
                self.current = None
            view.hide()
            view.deleteLater()
        for i, table in enumerate(tables):
            if i == len(self.views):
                self.views.append(TableGrid(self))
            view = self.views[i]
            view.model = table
            view.raw = "\n".join(lines[table.start:table.end])
        self._parsed_text = text if tables else ""

    def _layout(self, *, initial=False):
        ed = self.editor
        hl = ed.highlighter
        pixels = {}
        width = max(1, ed.viewport().width())
        for view in self.views:
            sizes = view.configure(view.model, view.raw, width)
            for n, height in enumerate(sizes, view.model.start):
                pixels[n] = self._font_pixels(height, ed.line_distance)
        old, hl.table_pixels = hl.table_pixels, pixels
        if initial or old.keys() != pixels.keys():
            # A table may have become prose, or moved past a code fence.
            hl.rehighlight()
        elif old != pixels:
            # Finish Qt's pending width reflow before invalidating individual
            # table rows. Otherwise later paragraphs can be left with no lines.
            ed.document().documentLayout().documentSize()
            with hl.batch_layout():
                for n, px in pixels.items():
                    if old[n] != px:
                        hl.rehighlightBlock(ed.document().findBlockByNumber(n))
        if self.views:
            doc = ed.document()
            layout = doc.documentLayout()
            layout.documentSize()
            for view in self.views:
                start, end = view.model.start, view.model.end
                rect = layout.blockBoundingRect
                top = round(rect(doc.findBlockByNumber(start)).top())
                offsets = [round(rect(doc.findBlockByNumber(n)).top()) - top
                           for n in range(start+1, end)]
                last = rect(doc.findBlockByNumber(end-1))
                offsets.append(round(last.bottom()) - top)
                view.place(top - ed.verticalScrollBar().value(), width, offsets)

    @staticmethod
    @lru_cache(maxsize=256)
    def _font_pixels(height, distance=5):
        # The editor adds space between text blocks. Reserve the rest with a
        # transparent glyph instead of mutating block formats and undo history.
        font = QFont("Microsoft YaHei")
        font.setPixelSize(100)
        px = max(1, ceil((height-distance) * 100 / QFontMetricsF(font).height()))
        font.setPixelSize(px)
        if QFontMetricsF(font).height() < height - distance:
            px += 1
        return px

    def position(self):
        if self.busy:
            return
        doc = self.editor.document()
        for grid in self.views:
            b = doc.findBlockByNumber(grid.model.start)
            grid.setVisible(b.isValid() and b.isVisible())
            if b.isValid():
                y = doc.documentLayout().blockBoundingRect(b).top()
                grid.move(0, round(y) - self.editor.verticalScrollBar().value())
                grid.reposition()

    def selection(self):
        if self.busy:
            return
        c = self.editor.textCursor()
        for grid in self.views:
            matches = set()
            if c.hasSelection() and not grid.active:
                base = self._start(grid)
                a, b = c.selectionStart()-base, c.selectionEnd()-base
                if a < units(grid.raw) and b > 0:
                    # Convert only the two endpoints, even on a large selection.
                    data = grid.raw.encode("utf-16-le")
                    a, b = (len(data[:max(0, x)*2].decode("utf-16-le", errors="ignore"))
                            for x in (a, b))
                    for r in range(grid.model.rows):
                        for col in range(grid.model.cols):
                            span = grid.model.source_span(r, col)
                            if span and span[0] < b and span[1] > a:
                                matches.add((r, col))
            if grid.highlighted != matches:
                grid.highlighted = matches
                grid.update()

    def _start(self, grid):
        return self.editor.document().findBlockByNumber(grid.model.start).position()

    def at_cursor(self):
        n = self.editor.textCursor().blockNumber()
        return next((v for v in self.views if v.model.start <= n < v.model.end), None)

    def activate(self, grid, row, col, *, end=False):
        if self.current and self.current is not grid:
            self.leave()
        self.current = grid
        grid.row = max(0, min(row, grid.model.rows-1))
        grid.col = max(0, min(col, grid.model.cols-1))
        self.busy = True
        try:
            self._layout()
        finally:
            self.busy = False
        grid.cell.setFocus()
        grid.cell.moveCursor(QTextCursor.End if end else QTextCursor.Start)
        grid.ensure_cell()
        self.activeChanged.emit()

    def from_cursor(self):
        """Enter a grid when keyboard navigation reaches its underlying text."""
        c = self.editor.textCursor()
        grid = self.at_cursor()
        if not grid or c.hasSelection() or self.current:
            return False
        r = max(0, c.blockNumber()-grid.model.start-1)
        relative = c.position()-self._start(grid)
        col = 0
        for i in range(grid.model.cols):
            span = grid.model.source_span(r, i)
            if span and units(grid.raw[:span[0]]) <= relative:
                col = i
        self.activate(grid, r, col)
        return True

    def to_source(self):
        grid = self.current
        if not grid:
            return
        span = grid.model.source_span(grid.row, grid.col)
        pos = self._start(grid)
        if span:
            pos += units(grid.raw[:span[0]])
            offset = grid.cell.textCursor().position()
            value = grid.model.cells[grid.row][grid.col]
            prefix = value.encode("utf-16-le")[:offset*2].decode("utf-16-le", errors="ignore")
            encoded = encode_cell(prefix+"x")[:-1] if prefix != value else encode_cell(prefix)
            pos += min(units(encoded), units(grid.raw[span[0]:span[1]]))
        self.leave()
        c = self.editor.textCursor()
        c.setPosition(pos)
        self.editor.setTextCursor(c)

    def exit_grid(self, direction, *, create=True):
        model = self.current.model
        target = model.end if direction > 0 else model.start-1
        self.leave()
        ed = self.editor
        block = ed.document().findBlockByNumber(target)
        if block.isValid():
            c = QTextCursor(block)
            if direction < 0:
                c.movePosition(QTextCursor.EndOfBlock)
        elif create:
            c = QTextCursor(ed.document())
            if direction > 0:
                c.movePosition(QTextCursor.End)
            c.insertText("\n")
            if direction < 0:
                c.setPosition(0)
        else:
            # Dismissing a table at EOF should never mark the document dirty.
            c = QTextCursor(ed.document())
            if model.start:
                c = QTextCursor(ed.document().findBlockByNumber(model.start-1))
                c.movePosition(QTextCursor.EndOfBlock)
            else:
                c.movePosition(QTextCursor.End)
        ed.setTextCursor(c)
        ed.setFocus()
        ed.ensureCursorVisible()

    def step(self, dr, dc):
        g = self.current
        r, c = g.row+dr, g.col+dc
        if r < 0 or r >= g.model.rows:
            self.exit_grid(dr)
        elif 0 <= c < g.model.cols:
            self.activate(g, r, c, end=dc < 0)

    def tab(self, delta):
        g = self.current
        r, c = divmod(g.row*g.model.cols + g.col + delta, g.model.cols)
        if r < 0:
            self.exit_grid(-1)
        elif r == g.model.rows:
            g.model.insert_row(r)
            self.replace_table(r, 0)
        else:
            self.activate(g, r, c, end=delta < 0)

    def open_picker(self):
        if self.at_cursor() and not self.current:
            self.from_cursor()
        if self.current:
            self.current.tools.grid_button.click()
            return
        if self.picker is not None:
            self.picker.deleteLater()
        self.picker = SizePicker(self.editor, 3, 3, self.editor.highlighter.dark)
        self.picker.chosen.connect(self.insert)
        point = self.editor.viewport().mapToGlobal(self.editor.cursorRect().bottomLeft())
        self.picker.popup(point)

    def insert(self, rows, cols):
        ed = self.editor
        c = ed.textCursor()
        a, b = c.selectionStart(), c.selectionEnd()
        first, last = ed.document().findBlock(a), ed.document().findBlock(b)
        # Two consecutive pipe tables need a blank line between them.
        prefix = "\n" if first.previous().text() else ""
        if a > first.position():
            prefix = "\n\n"
        suffix = "\n\n" if b < last.position()+last.length()-1 else "\n"
        start = first.blockNumber() + prefix.count("\n")
        value = Table.empty(rows, cols).markdown()
        self._write(a, b, prefix+value+suffix)
        grid = next((v for v in self.views if v.model.start == start), None)
        if grid:
            self.activate(grid, 0, 0)
        else:
            c.setPosition(a+len(prefix)+2)
            ed.setTextCursor(c)
            ed.setFocus()

    def _write(self, a, b, value):
        ed = self.editor
        c = QTextCursor(ed.document())
        c.setPosition(a)
        c.setPosition(b, KEEP)
        if c.selectedText().replace("\u2029", "\n") == value:
            return
        self.busy = True
        try:
            c.beginEditBlock()
            c.insertText(value)
            c.endEditBlock()
        finally:
            self.busy = False
        self.sync()

    def edit_cell(self, value):
        if self.busy or not self.current:
            return
        g = self.current
        r, c = g.row, g.col
        if g.model.cells[r][c] == value:
            return
        span = g.model.source_span(r, c)
        raw = encode_cell(value)
        base = self._start(g)
        # Preserve existing spacing where possible. At an exposed left edge
        # a heading, list or quote marker could otherwise consume the table.
        exposed = span and c == 0 and not g.raw[:span[0]].rsplit("\n", 1)[-1].strip()
        if span and value and not exposed and not raw.endswith("\\"):
            a, b = span
            self._write(base + units(g.raw[:a]), base + units(g.raw[:b]), raw)
        else:
            g.model.cells[r][c] = value
            self._write(base, base + units(g.raw), g.model.markdown())
        if self.current:
            self.current.ensure_cell()

    def replace_table(self, row, col, pretty=False):
        grid = self.current
        a = self._start(grid)
        self._write(a, a+units(grid.raw), grid.model.markdown(pretty=pretty))
        if grid in self.views:
            self.activate(grid, row, col)

    def resize_table(self, rows, cols):
        g = self.current
        if not g or (rows, cols) == (g.model.rows, g.model.cols):
            return
        if g.model.would_lose_data(rows, cols):
            result = QMessageBox.question(self.editor, "缩小表格",
                "缩小表格会移除范围外的内容。确定继续吗？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if result != QMessageBox.Yes:
                g.cell.setFocus()
                return
            if self.current is not g:
                return
        g.model.resize(rows, cols)
        self.replace_table(g.row, g.col)

    def align(self, alignment):
        g = self.current
        if not g or g.model.alignments[g.col] == alignment:
            return
        # Only the divider changes. Reusing the live cell keeps its cursor
        # and selection intact while sync() redraws the column and header.
        divider = self.editor.document().findBlockByNumber(g.model.start + 1)
        start, end, marker = alignment_edit(divider.text(), g.col, alignment)
        self._write(divider.position() + start, divider.position() + end, marker)
        g.ensure_cell()

    def menu(self, point):
        if not self.current:
            return
        g = self.current
        disabled = {"row_up": g.row == 0, "row_down": g.row == g.model.rows-1,
                    "col_left": g.col == 0, "col_right": g.col == g.model.cols-1,
                    "delete_row": g.model.rows == 1, "delete_col": g.model.cols == 1}
        menu = QMenu(g)
        for item in COMMANDS:
            if not item:
                menu.addSeparator()
                continue
            cmd, title, key = item
            action = menu.addAction(title + ("\t"+key if key else ""))
            action.setData(cmd)
            action.setEnabled(not disabled.get(cmd))
        if html := getattr(self.editor.window(), "html_menu", None):
            menu.addSeparator()
            menu.addMenu(html)
        if point == g.tools.more_button.mapToGlobal(QPoint(0, g.tools.more_button.height())):
            point = point - QPoint(menu.sizeHint().width()-g.tools.more_button.width(), 0)
        action = menu.exec(point)
        if action and action.data():
            self.command(action.data())
        menu.deleteLater()

    def command(self, name):
        g = self.current
        if not g:
            return
        r, c, table = g.row, g.col, g.model
        if name == "copy":
            QApplication.clipboard().setText(g.raw)
            return
        if name == "delete":
            a, length = self._start(g), units(g.raw)
            self.leave()
            self._write(a, a+length, "")
            cursor = self.editor.textCursor()
            cursor.setPosition(a)
            self.editor.setTextCursor(cursor)
            self.editor.setFocus()
            return
        if name in ("row_above", "row_below"):
            r += int(name == "row_below")
            table.insert_row(r)
        elif name in ("col_before", "col_after"):
            c += int(name == "col_after")
            table.insert_col(c)
        elif name in ("row_up", "row_down"):
            delta = 1 if name == "row_down" else -1
            if not 0 <= r+delta < table.rows:
                return
            table.move_row(r, delta)
            r += delta
        elif name in ("col_left", "col_right"):
            delta = 1 if name == "col_right" else -1
            if not 0 <= c+delta < table.cols:
                return
            table.move_col(c, delta)
            c += delta
        elif name == "delete_row" and table.rows > 1:
            table.delete_row(r)
        elif name == "delete_col" and table.cols > 1:
            table.delete_col(c)
        elif name != "format":
            return
        self.replace_table(r, c, pretty=name == "format")

    def history(self, redo):
        g = self.current
        count = len(self.views)
        self.busy = True
        try:
            (QTextEdit.redo if redo else QTextEdit.undo)(self.editor)
        finally:
            self.busy = False
        self.sync()
        # Undoing insertion can reuse the widget for the next table. Do not
        # move text input into an unrelated table in that case.
        if g and len(self.views) == count and g in self.views:
            self.activate(g, g.row, g.col, end=True)
        else:
            self.leave()
            self.editor.setFocus()
