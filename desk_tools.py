"""Desktop commands. No network or executable extensions."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QAction, QFont, QShortcut, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QDialog, QDialogButtonBox,
    QFontComboBox, QFormLayout, QLineEdit,
    QListWidget, QMenu, QMessageBox, QSpinBox, QVBoxLayout)

from highlight import in_fence
import library_copy
import spelling
from gutter import Margin
from page_store import _walk, EXTENSIONS
from startup_dialog import StartupDialog
from writing import Writing, clipboard_md, replace_all, tsv_table


def move_lines(text, start, stop, before):
    """Move [start,stop) before a zero-based line without changing final LF."""
    lf = text.endswith("\n")
    lines = text.removesuffix("\n").split("\n")
    if not 0 <= start < stop <= len(lines) or start <= before <= stop:
        return text, start
    part = lines[start:stop]
    del lines[start:stop]
    if before > stop:
        before -= len(part)
    before = min(len(lines), max(0, before))
    lines[before:before] = part
    return "\n".join(lines) + ("\n" if lf else ""), before


def choose(w, title, options):
    if not options:
        QMessageBox.information(w, title, "暂无可选项目。")
        return None
    dlg = QDialog(w)
    dlg.resize(620, 450)
    dlg.setWindowTitle(title)
    layout = QVBoxLayout(dlg)
    query = QLineEdit()
    query.setPlaceholderText("输入关键词过滤，按 Enter 打开")
    query.setClearButtonEnabled(True)
    results = QListWidget()
    layout.addWidget(query)
    layout.addWidget(results)
    visible = []
    def search(value):
        matches = value.casefold().split()
        visible[:] = [item for item in options if all(k in item[0].casefold() for k in matches)][:400]
        results.clear()
        results.addItems([entry[0] for entry in visible])
        results.setCurrentRow(0)
    search("")
    query.textChanged.connect(search)
    query.returnPressed.connect(dlg.accept)
    results.itemActivated.connect(dlg.accept)
    for key, step in [(Qt.Key_Up, -1), (Qt.Key_Down, 1)]:
        shortcut = QShortcut(key, dlg)
        shortcut.activated.connect(lambda step=step: results.setCurrentRow(
            (results.currentRow()+step) % max(1, len(visible))))
    if dlg.exec() and results.currentRow() >= 0:
        return visible[results.currentRow()][1]


class DeskTools(QObject):
    def __init__(self, w):
        super().__init__(w)
        self.w, self.ed = w, w.editor
        self.writing = Writing(w)
        self.pop = None
        menus = {a.text(): a.menu() for a in w.menus.actions()}
        self.ed.installEventFilter(self)
        self.ed.cursorPositionChanged.connect(self.center)
        outline = w.sidebar.outline
        outline.setDragDropMode(QListWidget.InternalMove)
        outline.setDefaultDropAction(Qt.MoveAction)
        outline.viewport().installEventFilter(self)
        outline.setContextMenuPolicy(Qt.CustomContextMenu)
        outline.customContextMenuRequested.connect(self.outline_menu)
        def add(group, label, key, command, edit=False):
            a = QAction(label, w)
            a.triggered.connect(lambda checked=False: command())
            if key:
                a.setShortcut(key)
            w.addAction(a)
            menus[group].addAction(a)
            if edit:
                w.edit_actions.append(a)
            return a
        for group in ("文件", "段落", "编辑", "视图", "设置"):
            menus[group].addSeparator()
        add("文件", "快速打开文稿…", "Ctrl+P", self.files)
        add("文件", "从模板新建…", "Ctrl+Shift+N", self.writing.templates)
        add("文件", "保存为模板…", "", self.writing.capture)
        add("知识", "备份整个知识库…", "", lambda: library_copy.start(w, False))
        add("知识", "从备份恢复到新目录…", "", lambda: library_copy.start(w, True))
        add("编辑", "查找命令…", "Ctrl+Shift+A", self.commands)
        add("编辑", "粘贴网页为 Markdown", "Ctrl+Shift+V", self.paste, True)
        add("编辑", "粘贴表格数据", "", lambda: self.paste(True), True)
        add("编辑", "中文排版检查…", "", self.writing.clean)
        add("编辑", "英文拼写检查…", "", lambda: spelling.check(w))
        add("编辑", "切换本行书签", "Ctrl+F2", self.bookmark)
        add("编辑", "查看书签…", "Alt+F2", self.bookmarks)
        add("段落", "折叠或展开章节", "Ctrl+Shift+[", self.fold, True)
        add("段落", "展开全文", "Ctrl+Shift+]", self.ed.unfold, True)
        add("段落", "上移段落", "Ctrl+Shift+Up", lambda: self.shift(-1), True)
        add("段落", "下移段落", "Ctrl+Shift+Down", lambda: self.shift(1), True)
        for key, name, token in [("", "高亮", "=="), ("", "上标", "^"), ("", "下标", "~"), ("", "行内公式", "$")]:
            add("格式", name, key, lambda token=token: self.ed.wrap(token), True)
        add("段落", "目录", "", lambda: self.ed.insert_block("[TOC]"), True)
        add("段落", "流程图", "", lambda: self.ed.code_block("mermaid"), True)
        add("段落", "数学公式", "", lambda: self.ed.insert_block("$$\nx^2 + y^2 = r^2\n$$"), True)
        for label, setting, default in [("打字机模式", "typewriter", False), ("启动时恢复标签", "reopen", True),
                                         ("行首 / 快捷菜单", "slash", True)]:
            action = add("视图", label, "", lambda: None)
            action.setCheckable(True)
            action.setChecked(w.settings.value(setting, default, type=bool))
            action.toggled.connect(lambda on, key=setting: w.settings.setValue(key, on))
        self.numbers = add("视图", "编辑时显示代码行号", "", lambda: None)
        self.numbers.setCheckable(True)
        reader_numbers = w.publishing.number_action
        self.numbers.setChecked(reader_numbers.isChecked())
        self.numbers.toggled.connect(reader_numbers.setChecked)
        reader_numbers.toggled.connect(self.numbers.setChecked)
        self.margin = Margin(self)
        self.margin.widthChanged.connect(w._resize_paper, Qt.QueuedConnection)
        add("设置", "启动设置…", "", lambda: StartupDialog(w).exec())
        add("设置", "字体、行距与版心…", "", self.appearance)
        add("设置", "自定义快捷键…", "", self.keys)

    def center(self):
        if self.ed.hasFocus() and not self.ed._loading and self.w.settings.value("typewriter", False, type=bool):
            scroll = self.ed.verticalScrollBar()
            scroll.setValue(scroll.value() + self.ed.cursorRect().center().y() - self.ed.viewport().height()//2)

    def eventFilter(self, obj, event):
        if obj == self.ed and event.type() == QEvent.KeyPress and event.text() == "/" and not (
                event.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier)):
            c = obj.textCursor()
            if (not c.block().text().strip() and not c.hasSelection() and not in_fence(c.block())
                    and self.w.settings.value("slash", True, type=bool)):
                obj.insertPlainText("/")
                self.slash()
                return True
        if event.type() == QEvent.Drop and obj is not self.ed and event.source() == self.w.sidebar.outline:
            view = self.w.sidebar.outline
            p = event.position().toPoint()
            idx = view.indexAt(p)
            target = idx.row() if idx.isValid() else view.count()
            if idx.isValid() and p.y() > view.visualRect(idx).center().y():
                target += 1
            source = view.currentRow()
            event.ignore()
            self.reorder(source, target)
            return True
        return False

    def slash(self):
        c = self.ed.textCursor()
        t = self.w.tabs.current
        menu = QMenu(self.ed)
        self.pop = menu
        options = [
            ("一级标题", lambda: self.ed.blocks("# ")), ("二级标题", lambda: self.ed.blocks("## ")),
            ("任务", lambda: self.ed.blocks("- [ ] ")), ("表格", self.ed.tables.open_picker),
            ("代码块", self.ed.code_block), ("图片", self.w.insert_image),
            ("页面引用", lambda: self.w.knowledge.link()),
            ("目录", lambda: self.ed.insert_block("[TOC]")),
            ("提示", lambda: self.ed.insert_block("> [!NOTE]\n> 提示内容")),
            ("公式", lambda: self.ed.insert_block("$$\na^2+b^2=c^2\n$$")),
            ("流程图", lambda: self.ed.insert_block("```mermaid\nflowchart TD\n    A[开始] --> B[结束]\n```")),
        ]
        def trigger(fn):
            if self.w.tabs.current == t and c.position() and self.ed._span(c.position()-1, c.position()) == "/":
                c.deletePreviousChar()
                self.ed.setTextCursor(c)
                fn()
        for label, fn in options:
            menu.addAction(label, lambda checked=False, fn=fn: trigger(fn))
        menu.aboutToHide.connect(menu.deleteLater)
        menu.popup(self.ed.viewport().mapToGlobal(self.ed.cursorRect().bottomLeft()))

    def outline_menu(self, point):
        i = self.w.sidebar.outline.indexAt(point).row()
        if i < 0:
            return
        menu = QMenu(self.w)
        menu.addAction("展开或折叠章节", lambda: self.fold(i))
        menu.addAction("上移同级章节", lambda: self.sibling(i, -1))
        menu.addAction("下移同级章节", lambda: self.sibling(i, 1))
        menu.exec(self.w.sidebar.outline.viewport().mapToGlobal(point))

    def section_end(self, index):
        headings = self.w.headings
        return next((j for j in range(index+1, len(headings))
                     if headings[j][1] <= headings[index][1]), len(headings))

    def sibling(self, i, step):
        headings = self.w.headings
        candidates = range(i+1, len(headings)) if step > 0 else range(i-1, -1, -1)
        j = next((n for n in candidates if headings[n][1] <= headings[i][1]), None)
        if j is not None and headings[j][1] == headings[i][1]:
            self.reorder(i, j if step < 0 else self.section_end(j))

    def reorder(self, i, target):
        self.w.analyze()
        headings = self.w.headings
        if 0 <= i < len(headings):
            end = self.section_end(i)
            if i <= target <= end:
                return
            n = len(self.ed.markdown().removesuffix("\n").split("\n"))
            row = lambda j: headings[j][0] if j < len(headings) else n
            self.move(row(i), row(end), row(target))

    def shift(self, step):
        c = self.ed.textCursor()
        start = self.ed.document().findBlock(c.selectionStart()).blockNumber()
        end = self.ed.document().findBlock(max(c.selectionStart(), c.selectionEnd()-1)).blockNumber()+1
        self.move(start, end, start-1 if step < 0 else end+1)

    def move(self, start, stop, before):
        text = self.ed.markdown()
        new, line = move_lines(text, start, stop, before)
        if new != text:
            if self.w.mode == 2:
                self.w.set_mode(0)
            self.ed.unfold()
            replace_all(self.ed, new)
            self.w.analyze()
            self.ed.jump(line)

    def fold(self, i=None):
        if self.w.mode == 2:
            self.w.set_mode(0)
        self.w.analyze()
        headings = self.w.headings
        if i is None:
            row = self.ed.textCursor().blockNumber()
            i = next((n for n in reversed(range(len(headings))) if headings[n][0] <= row), -1)
        if not 0 <= i < len(headings):
            return
        start = headings[i][0] + 1
        j = self.section_end(i)
        end = headings[j][0] if j < len(headings) else self.ed.document().blockCount()
        if start >= end:
            return
        self.ed.jump(start-1)
        self.ed.visibility(start, end, not self.ed.document().findBlockByNumber(start).isVisible())

    def paste(self, table=False):
        try:
            mime = QApplication.clipboard().mimeData()
            if mime:
                content = tsv_table(mime.text()) if table else clipboard_md(mime)
                if content:
                    self.ed.insert_block(content)
        except (ValueError, RuntimeError) as error:
            QMessageBox.warning(self.w, "粘贴失败", str(error))

    def bookmark(self):
        if not self.w.doc.path:
            QMessageBox.information(self.w, "行书签", "请先保存文稿。")
            return
        c = self.ed.textCursor()
        marks = self.w.settings.value("bookmarks", [], type=list)
        prefix = str(self.w.doc.path)+"|"+str(c.blockNumber())+"|"
        saved = [m for m in marks if not m.startswith(prefix)]
        if len(saved) == len(marks):
            saved.insert(0, prefix+c.block().text()[:80])
        self.w.settings.setValue("bookmarks", saved)
        self.w.doc_label.setText("已添加行书签" if len(saved)>len(marks) else "已移除行书签")

    def bookmarks(self):
        options = []
        for mark in self.w.settings.value("bookmarks", [], type=list):
            try:
                name, n, label = mark.split("|", 2)
                options.append((f"{Path(name).name}  ·  第 {int(n)+1} 行    {label}", (Path(name), int(n), label)))
            except ValueError:
                continue
        selected = choose(self.w, "行书签", options)
        if selected:
            path, line, label = selected
            self.w.open_file(path)
            if self.w.doc.path == path:
                self.w.set_mode(0)
                lines = self.ed.markdown().split("\n")
                if line >= len(lines) or not lines[line].startswith(label):
                    line = next((i for i,s in enumerate(lines) if s.startswith(label)), min(line, len(lines)-1))
                self.ed.jump(line)

    def files(self):
        w = self.w
        paths = dict.fromkeys(Path(s) for s in w.recent_paths)
        if w.workspace.store:
            paths.update((p, None) for p in _walk(w.workspace.store.root)
                         if p.suffix.lower() in EXTENSIONS and p.is_file())
        found = choose(w, "快速打开", [(f"{p.name}   ·   {p.parent}", p) for p in paths if p.is_file()])
        if found:
            w.open_file(found)
        elif not paths:
            w.open_file()

    def commands(self):
        def items(menu, path):
            for a in menu.actions():
                if a.menu():
                    yield from items(a.menu(), path + a.text()+" / ")
                elif a.text() and a.isEnabled():
                    yield (path + a.text()+"    "+a.shortcut().toString(), a)
        action = choose(self.w, "查找命令", list(items(self.w.menus, "")))
        if action:
            action.trigger()

    def keys(self):
        from shortcut_dialog import ShortcutDialog
        dialog = ShortcutDialog(self.w)
        dialog.exec()
        dialog.deleteLater()

    def appearance(self):
        w = self.w
        dlg = QDialog(w)
        dlg.setWindowTitle("写作外观")
        form = QFormLayout(dlg)
        font = QFontComboBox()
        font.setCurrentFont(QFont(self.ed.body_family))
        form.addRow("正文字体", font)
        def spinner(label, low, high, current):
            control = QSpinBox()
            control.setRange(low, high)
            control.setValue(current)
            form.addRow(label, control)
            return control
        size = spinner("字号（像素）", 12, 32, w.size_px)
        distance = spinner("额外行距（像素）", 0, 30, self.ed.line_distance)
        width = spinner("版心宽度（像素）", 400, 3000, w.settings.value("paperWidth", 790, type=int))
        checks = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        checks.accepted.connect(dlg.accept)
        checks.rejected.connect(dlg.reject)
        form.addRow(checks)
        if dlg.exec():
            self.ed.body_family = font.currentFont().family()
            w.size_px = size.value()
            w.settings.setValue("bodyFamily", self.ed.body_family)
            w.settings.setValue("paperWidth", width.value())
            if distance.value() != self.ed.line_distance:
                self.ed.line_distance = distance.value()
                w.settings.setValue("leading", distance.value())
                fmt = QTextBlockFormat()
                fmt.setLineHeight(distance.value(), QTextBlockFormat.LineDistanceHeight.value)
                for tab in w.tabs.ordered():
                    c = QTextCursor(tab.buffer)
                    c.select(QTextCursor.Document)
                    c.mergeBlockFormat(fmt)
            w.refresh_page()
            w._resize_paper()
