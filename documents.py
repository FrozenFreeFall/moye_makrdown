"""One editable QTextDocument, undo stack and crash-recovery lock per tab."""
from dataclasses import dataclass, field
import json
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QLockFile, QSignalBlocker, Qt, QTimer
from PySide6.QtGui import QAction, QTextDocument, QTextCursor
from PySide6.QtWidgets import (
    QApplication, QFrame, QInputDialog, QLabel, QMenu, QMessageBox, QTabBar,
)

from editor import SourceEdit
from guide import GUIDE, GUIDE_NAME
from highlight import MarkdownHighlighter
from render import Reader
from storage import Document, write_draft
from ui import column, row, tool


@dataclass(eq=False)
class Tab:
    doc: Document
    buffer: QTextDocument
    highlighter: MarkdownHighlighter
    draft: Path
    lock: QLockFile
    assets: set = field(default_factory=set)
    dirty: bool = False
    pinned: bool = False
    mode: int = 0
    cursor: int = 0
    anchor: int = 0
    scroll: int = 0
    identity: str = field(default_factory=lambda: uuid4().hex)

    def text(self):
        return self.buffer.toRawText().replace("\u2029", "\n")

    def name(self):
        return self.doc.path.name if self.doc.path else (GUIDE_NAME if self.doc.text == GUIDE else "未命名.md")


class Tabs:
    def __init__(self, win):
        self.win = win
        self.items = {}
        self.trail, self.forward = [], []
        self.side = None
        self.bar = QTabBar()
        self.bar.setMovable(True)
        self.bar.setExpanding(False)
        self.bar.setTabsClosable(False)
        self.bar.setElideMode(Qt.ElideRight)
        self.bar.setUsesScrollButtons(True)
        self.bar.setDrawBase(False)
        self.bar.setFocusPolicy(Qt.NoFocus)
        strip = row(win.tabstrip, (7, 0, 8, 0), 3)
        strip.addWidget(tool(None, "后退  Alt+←", lambda: self.walk(False), "‹"))
        strip.addWidget(tool(None, "前进  Alt+→", lambda: self.walk(True), "›"))
        strip.addWidget(self.bar, 1)
        strip.addWidget(tool("new", "新建文稿", win.new))
        strip.addWidget(tool(None, "左右实时预览", self.preview, "分屏"))
        strip.addWidget(tool(None, "查找命令  Ctrl+Shift+A", lambda: win.tools.commands(), "命令"))
        self.bar.currentChanged.connect(self.choose)
        self.bar.tabCloseRequested.connect(self.close)
        self.bar.tabBarDoubleClicked.connect(self.close)
        self.bar.setContextMenuPolicy(Qt.CustomContextMenu)
        self.bar.customContextMenuRequested.connect(self.context)
        win.editor.document().setParent(win)
        self.current = Tab(win.doc, win.editor.document(), win.editor.highlighter, win.draft, win.lock)
        self.append(self.current)
        self.panel = QFrame()
        lay = column(self.panel)
        head = QFrame()
        bar = row(head, (12, 2, 10, 2), 4)
        self.title = QLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.title.setMinimumWidth(0)
        bar.addWidget(self.title, 1)
        bar.addWidget(tool(None, "切换右侧文稿", self.split, "换一篇"))
        bar.addWidget(tool(None, "关闭分屏", self.unsplit, "×"))
        lay.addWidget(head)
        self.reader = Reader()
        self.reader.pageRequested.connect(win.workspace.follow_link)
        self.other = SourceEdit()
        self.other.setAcceptRichText(False)
        self.blank = QTextDocument(win)
        self.other.setDocument(self.blank)
        self.other.textChanged.connect(self.side_changed)
        self.other.setViewportMargins(18, 10, 14, 10)
        self.reader.setViewportMargins(18, 10, 14, 10)
        lay.addWidget(self.reader, 1)
        lay.addWidget(self.other, 1)
        self.panel.hide()
        win.splitter.addWidget(self.panel)
        self.timer = QTimer(win, singleShot=True, interval=320)
        self.timer.timeout.connect(self.render)
        self.side_timer = QTimer(win, singleShot=True, interval=900)
        self.side_timer.timeout.connect(self.side_backup)
        win.editor.edited.connect(self.queue_preview)
        win.editor.verticalScrollBar().valueChanged.connect(self.follow)
        win.splitter.splitterMoved.connect(self.queue_preview)
        view = next(a.menu() for a in win.menus.actions() if a.text() == "视图")
        view.addSeparator()
        for label, key, call in [
            ("关闭当前标签", "Ctrl+W", lambda: self.close(self.index(self.current))),
            ("下一标签", "Ctrl+Tab", lambda: self.cycle(1)),
            ("上一标签", "Ctrl+Shift+Tab", lambda: self.cycle(-1)),
            ("保存全部", "Ctrl+Alt+S", self.save_all),
            ("后退", "Alt+Left", lambda: self.walk(False)),
            ("前进", "Alt+Right", lambda: self.walk(True)),
            ("左右实时预览", "F6", self.preview),
            ("并排编辑另一篇…", "F7", self.split),
            ("关闭分屏", "", self.unsplit),
        ]:
            action = QAction(label, win)
            if key:
                action.setShortcut(key)
            action.triggered.connect(lambda checked=False, fn=call: fn())
            if key.startswith("Alt+"):
                win.editor.tables.activeChanged.connect(
                    lambda a=action: a.setEnabled(win.editor.tables.current is None))
            win.addAction(action)
            view.addAction(action)
        self.style()

    def style(self):
        bg, fg, line, active, accent = (
            ("#242c2e", "#bccbca", "#353e41", "#202426", "#75cfba") if self.win.dark else
            ("#f4f7f6", "#526460", "#dee7e4", "#ffffff", "#146f62"))
        self.win.tabstrip.setStyleSheet(f"""
          QFrame#documents {{background:{bg}; border-bottom:1px solid {line};}}
          QTabBar::tab {{padding:7px 10px; min-width:64px; max-width:200px;
             background:{bg}; color:{fg}; border-right:1px solid {line}; border-bottom:2px solid transparent;}}
          QTabBar::tab:selected {{background:{active}; color:{accent}; border-bottom:2px solid {accent};}}
          QTabBar::tab:hover {{color:{accent};}}
        """)
        self.panel.setStyleSheet(f"QTextEdit {{border:0; border-left:1px solid {line};}}")

    def at(self, i):
        return self.items.get(self.bar.tabData(i)) if i >= 0 else None

    def ordered(self):
        return [self.at(i) for i in range(self.bar.count())]

    def index(self, t):
        return self.ordered().index(t)

    def find(self, path):
        return next((t for t in self.items.values() if path and t.doc.path == path), None)

    def append(self, t):
        self.items[t.identity] = t
        with QSignalBlocker(self.bar):
            i = self.bar.addTab(t.name())
            self.bar.setTabData(i, t.identity)
            button = tool(None, "关闭标签", lambda: self.close(self.index(t)), "×")
            button.setFixedSize(20, 20)
            button.setStyleSheet("QToolButton{padding:0;font-size:16px;}")
            self.bar.setTabButton(i, QTabBar.RightSide, button)
        self.label(t)

    def label(self, t):
        i = self.index(t)
        title = ("◆ " if t.pinned else "") + ("● " if t.dirty else "") + t.name()
        self.bar.tabButton(i, QTabBar.RightSide).setVisible(not t.pinned)
        self.bar.setTabText(i, title.replace("&", "&&"))
        self.bar.setTabToolTip(i, str(t.doc.path or t.name()))
        if t is self.side:
            self.title.setText("源码  ·  " + title)

    def sync(self):
        t, w = self.current, self.win
        t.doc, t.dirty = w.doc, w.dirty
        self.label(t)

    def capture(self):
        w, t = self.win, self.current
        w.editor.tables.to_source()
        c = w.editor.textCursor()
        t.doc, t.dirty, t.assets = w.doc, w.dirty, set(w.workspace.pending_assets)
        t.cursor, t.anchor, t.mode = c.position(), c.anchor(), w.mode
        t.scroll = w.pages.currentWidget().verticalScrollBar().value()
        if w.draft_timer.isActive() or w.dirty:
            w.draft_timer.stop()
            w.backup()
        self.label(t)

    def open(self, doc, *, replace_blank=True):
        w = self.win
        if t := self.find(doc.path):
            self.activate(t)
            return t
        if replace_blank and not self.current.pinned and not w.dirty and not w.doc.path and w.doc.text in ("", GUIDE):
            w.load(doc)
            return self.current
        draft = w.data_dir / f"draft-{uuid4().hex}.json"
        lock = QLockFile(str(draft) + ".lock")
        if not lock.tryLock(0):
            raise OSError("无法锁定新标签的草稿。")
        buf = QTextDocument(w)
        buf.setDocumentMargin(0)
        t = Tab(doc, buf, MarkdownHighlighter(buf), draft, lock)
        self.append(t)
        self.activate(t, initial=True)
        return t

    def choose(self, i):
        t = self.at(i)
        if t and t != self.current:
            self.activate(t)
            if t.doc.path:
                self.win.remember()

    def activate(self, t, *, initial=False, track=True):
        if t is self.current:
            return
        old, w = self.current, self.win
        w.editor.finish_load()
        if track:
            self.trail = (self.trail + [old.identity])[-200:]
            self.forward.clear()
        swapping = t is self.side
        if swapping:
            self.unsplit()
        self.capture()
        w.analysis_timer.stop()
        w.find.reset()
        ed = w.editor
        ed.tables.reset()
        ed.document().contentsChange.disconnect(ed._contents_changed)
        self.current = t
        w.doc, w.dirty, w.draft, w.lock = t.doc, t.dirty, t.draft, t.lock
        w.workspace.pending_assets = set(t.assets)
        with QSignalBlocker(self.bar):
            self.bar.setCurrentIndex(self.index(t))
        ed._loading = True
        try:
            ed.highlighter = t.highlighter
            ed.setDocument(t.buffer)
            t.buffer.contentsChange.connect(ed._contents_changed)
        finally:
            ed._loading = False
        if initial:
            w.load(t.doc)
        else:
            if not t.dirty and t.doc.path and t.doc.path.is_file():
                try:
                    fresh = Document.load(t.doc.path)
                    if fresh != t.doc:
                        w.load(fresh)
                except (OSError, ValueError):
                    w.doc_label.setToolTip("磁盘上的文稿不可读，仍保留原稿。")
            self.position(t)
            w.analyze()
            w.update_label()
            w.workspace.document_changed()
        if swapping:
            self.split(old)

    def position(self, t):
        w = self.win
        c = w.editor.textCursor()
        limit = t.buffer.characterCount() - 1
        c.setPosition(min(max(0, t.anchor), limit))
        c.setPosition(min(max(0, t.cursor), limit), QTextCursor.KeepAnchor)
        w.editor.setTextCursor(c)
        w.editor.track_cursor()
        w.set_mode(t.mode)
        w.pages.currentWidget().verticalScrollBar().setValue(t.scroll)

    def walk(self, forward):
        source, dest = (self.forward, self.trail) if forward else (self.trail, self.forward)
        while source:
            t = self.items.get(source.pop())
            if t and t != self.current:
                dest.append(self.current.identity)
                self.activate(t, track=False)
                break

    def cycle(self, delta):
        self.bar.setCurrentIndex((self.bar.currentIndex() + delta) % self.bar.count())

    def context(self, point):
        i = self.bar.tabAt(point)
        t = self.at(i)
        if not t:
            return
        menu = QMenu(self.bar)
        menu.addAction("取消固定" if t.pinned else "固定标签", lambda: self.pin(t))
        if t != self.current:
            menu.addAction("在右侧编辑", lambda: self.split(t))
        menu.addSeparator()
        menu.addAction("关闭", lambda: self.close(i))
        menu.addAction("关闭其他标签", lambda: self.close_many([x for x in self.ordered() if x != t]))
        menu.addAction("关闭右侧标签", lambda: self.close_many(self.ordered()[i+1:]))
        menu.exec(self.bar.mapToGlobal(point))

    def pin(self, t):
        t.pinned = not t.pinned
        self.label(t)
        if t.pinned:
            self.bar.moveTab(self.index(t), 0)

    def close_many(self, tabs):
        for t in reversed(tabs):
            if not t.pinned and not self.close(self.index(t)):
                break

    def close(self, i):
        t = self.at(i)
        if not t or t.pinned:
            return False
        w = self.win
        if t is self.side:
            self.unsplit()
        if t.dirty:
            self.activate(t, track=False)
            if not w.may_leave():
                return False
            t.dirty = w.dirty = False
        if len(self.items) == 1:
            w.load(Document())
            return True
        if t == self.current:
            self.activate(self.at(i-1 if i else 1), track=False)
        self.forget(t)
        return True

    def forget(self, t):
        if t is self.side:
            self.unsplit()
        with QSignalBlocker(self.bar):
            self.bar.removeTab(self.index(t))
        del self.items[t.identity]
        t.buffer.deleteLater()
        self.release(t)

    @staticmethod
    def release(t):
        try:
            t.draft.unlink(missing_ok=True)
        except OSError:
            pass
        t.lock.unlock()

    def has_dirty(self):
        return self.win.dirty or any(t.dirty for t in self.items.values() if t != self.current)

    def save_all(self, *, ask=False, closing=False):
        w, start = self.win, self.current
        self.sync()
        pending = [t for t in self.ordered() if t.dirty]
        if ask and pending:
            names = "\n".join(t.name() for t in pending[:8])
            if QMessageBox.question(w, "保存文稿", f"继续前需保存 {len(pending)} 篇文稿，是否保存？\n{names}",
                                    QMessageBox.Save | QMessageBox.Cancel, QMessageBox.Save) != QMessageBox.Save:
                return False
        with w.workspace.git.batch_saves() as complete:
            for t in pending:
                self.activate(t, track=False)
                if not (w.may_leave() if closing else w.save()):
                    return False
            self.activate(start, track=False)
            complete()
        return True

    def reconcile(self, change):
        for t in list(self.items.values()):
            if t == self.current or t.dirty or not t.doc.path:
                continue
            if t.doc.path in change.deleted:
                self.forget(t)
            elif t.doc.path in change.moved or t.doc.path in change.changed:
                new = change.moved.get(t.doc.path, t.doc.path)
                if new.is_file():
                    self.reload(t, Document.load(new))

    def reload(self, t, doc):
        if t.dirty or t == self.current:
            return
        split = self.side == t
        if split:
            self.unsplit()
        t.doc = doc
        t.highlighter.base = doc.path.parent if doc.path else None
        t.highlighter.clear_images()
        if doc.text != t.text():
            t.buffer.setPlainText(doc.text)
        self.label(t)
        if split:
            self.split(t)

    def persist(self):
        self.capture()
        self.side_timer.stop()
        self.timer.stop()
        if self.side:
            self.side.cursor = self.other.textCursor().position()
            self.side.scroll = self.other.verticalScrollBar().value()
        payload = [dict(path=str(t.doc.path), cursor=t.cursor, scroll=t.scroll, pinned=t.pinned,
                        mode=t.mode, active=t == self.current) for t in self.ordered() if t.doc.path]
        self.win.settings.setValue("session", json.dumps(payload, ensure_ascii=False))
        for t in self.items.values():
            self.release(t)

    def restore(self):
        if not self.win.settings.value("reopen", True, type=bool):
            return False
        try:
            saved = json.loads(self.win.settings.value("session", "[]"))
            if not isinstance(saved, list):
                return False
            active = None
            for state in saved:
                p = Path(state["path"])
                if not p.is_absolute() or not p.is_file() or self.find(p):
                    continue
                try:
                    t = self.open(Document.load(p))
                except (OSError, ValueError):
                    continue
                t.cursor = t.anchor = int(state["cursor"])
                t.scroll, t.pinned = int(state["scroll"]), bool(state["pinned"])
                t.mode = max(0, min(2, int(state["mode"])))
                self.position(t)
                self.label(t)
                if state["active"]:
                    active = t
            if active:
                self.activate(active, track=False)
            self.trail.clear()
            return bool(self.win.doc.path)
        except (ValueError, KeyError, TypeError):
            return bool(self.win.doc.path)

    def preview(self):
        showing = not self.panel.isHidden() and not self.side
        self.unsplit()
        if showing:
            return
        self.win.set_mode(1)
        self.title.setText("实时预览")
        self.other.hide()
        self.reader.show()
        self.show_panel()
        self.render()

    def show_panel(self):
        self.panel.show()
        self.win.splitter.setSizes([self.win.splitter.width()] * 2)
        self.win._resize_paper()

    def split(self, t=None):
        if not t:
            options = [x for x in self.ordered() if x != self.current]
            if not options:
                self.win.open_file()
                options = [x for x in self.ordered() if x != self.current]
                if not options:
                    return
            names = [f"{n+1}. {x.doc.path or x.name()}" for n, x in enumerate(options)]
            choice, ok = QInputDialog.getItem(self.win, "并排编辑", "右侧文稿", names, 0, False)
            if not ok:
                return
            t = options[names.index(choice)]
        if t == self.current:
            return
        self.unsplit()
        t.highlighter.source = True
        t.highlighter.table_pixels.clear()
        t.highlighter.rehighlight()
        self.other.highlighter = t.highlighter
        self.other.setDocument(t.buffer)
        c = self.other.textCursor()
        c.setPosition(min(t.cursor, t.buffer.characterCount()-1))
        self.other.setTextCursor(c)
        self.other.verticalScrollBar().setValue(t.scroll)
        self.side = t
        self.label(t)
        self.reader.hide()
        self.other.show()
        self.show_panel()

    def unsplit(self):
        if self.side:
            self.side_backup()
            t, self.side = self.side, None
            t.cursor = t.anchor = self.other.textCursor().position()
            t.scroll = self.other.verticalScrollBar().value()
            self.other.highlighter = None
            self.other.setDocument(self.blank)
        self.panel.hide()
        self.win._resize_paper()

    def side_changed(self):
        if self.side:
            self.side.dirty = self.side.text() != self.side.doc.text
            self.label(self.side)
            self.side_timer.start()

    def side_backup(self):
        self.side_timer.stop()
        t = self.side
        if t:
            try:
                if t.dirty:
                    write_draft(t.draft, t.doc, t.text())
                else:
                    t.draft.unlink(missing_ok=True)
            except OSError:
                self.title.setText("草稿写入失败，请手动保存")

    def refresh_styles(self):
        w = self.win
        theme = w.code_theme
        # Background buffers keep their own token cache and undo history.
        with QSignalBlocker(self.other):
            for tab in self.items.values():
                hl = tab.highlighter
                if tab is self.current or (hl.code_theme is theme and hl.dark == w.dark
                                           and hl.size == w.size_px):
                    continue
                hl.configure(w.size_px, w.dark, code_theme=theme)
                hl.rehighlight()
        if self.side:
            self.other.viewport().update()
        else:
            self.timer.stop()
            self.render()

    def queue_preview(self, *_):
        if not self.panel.isHidden() and not self.side:
            self.timer.start()

    def render(self):
        if not self.panel.isHidden() and not self.side:
            w = self.win
            self.reader.display(w.editor.markdown(), w.base(), w.dark, w.size_px,
                                code_theme=w.code_theme, html_context=w.editor.html_context)
            self.follow()

    def follow(self, *_):
        if not self.panel.isHidden() and not self.side:
            src, dst = self.win.editor.verticalScrollBar(), self.reader.verticalScrollBar()
            dst.setValue(round(src.value() * dst.maximum() / max(1, src.maximum())))
