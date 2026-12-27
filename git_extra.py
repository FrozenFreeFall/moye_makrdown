"""Local operations for writers. These commands never fetch, pull or push."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QHeaderView,
    QInputDialog, QListWidget, QMessageBox, QPlainTextEdit, QSpinBox,
    QStyledItemDelegate, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
)

from git_diff import ROLE, DiffDialog, background, button, file_item, label
from git_service import Commit, GitError, _revision
from page_store import EXTENSIONS, _ATTACHMENTS, _safe_child


@dataclass
class Report:
    omitted: set[str] = field(default_factory=set)
    issues: list[str] = field(default_factory=list)

    def text(self):
        lines = [f"可补选    {name}" for name in sorted(self.omitted)]
        return "\n".join(lines + self.issues)


def check_attachments(repo, paths):
    """Check the exact selection, without staging or adding files behind the user's back."""
    from knowledge_index import inspect_page

    report = Report()
    if not paths:  # Git merge commits are made strictly from the existing index.
        return report
    selected = {repo.relative(name) for name in paths}
    references = set()
    for name in sorted(selected):
        page = repo.root / name
        if page.suffix.lower() not in EXTENSIONS or not page.is_file():
            continue
        if not _safe_child(page, repo.root):
            continue
        try:
            refs = inspect_page(page, repo.root).refs
        except (OSError, ValueError) as error:
            report.issues.append(f"{name}  无法检查附件  {error}")
            continue
        for ref in refs:
            if ref.target and ref.target.suffix.lower() in EXTENSIONS and not ref.image:
                continue
            if ref.problem or not ref.target or not ref.target.is_file():
                report.issues.append(f"{name} 第 {ref.line+1} 行  {ref.problem or '文件缺失'}  {unquote(ref.raw)}")
                continue
            relative = repo.relative(ref.target)
            if relative not in selected:
                references.add(relative)
    if not references:
        return report
    tracked = set(repo._text("ls-files", "--cached", "-z").split("\0"))
    changes = {c.path: c.status for c in repo.status().changes}
    for name in sorted(references):
        if name not in changes:
            if name not in tracked:
                report.issues.append(f"Git 已忽略或未跟踪    {name}")
        elif changes[name] in ("U", "D"):
            report.issues.append(f"请检查附件状态    {name}")
        elif Path(name).suffix.lower() in _ATTACHMENTS:
            report.omitted.add(name)
        else:
            report.issues.append(f"请手动检查并勾选此类型的附件    {name}")
    return report


def confirm_selection(parent, report, paths):
    if not (report.omitted or report.issues):
        return paths
    box = QMessageBox(parent)
    box.setWindowTitle("提交前检查")
    box.setTextFormat(Qt.TextFormat.PlainText)
    box.setText(f"有 {len(report.omitted)} 个关联附件未勾选，另有 {len(report.issues)} 处需要检查。")
    lines = report.text().splitlines()
    box.setInformativeText("\n".join(lines[:6]) + ("\n… 点击详细信息查看全部" if len(lines) > 6 else ""))
    if len(lines) > 6:
        box.setDetailedText(report.text())
    include = box.addButton("补选附件并提交", QMessageBox.AcceptRole) if report.omitted else None
    skip = box.addButton("仅提交原选择", QMessageBox.ActionRole)
    cancel = box.addButton("返回检查", QMessageBox.RejectRole)
    box.setDefaultButton(cancel)
    box.setEscapeButton(cancel)
    box.exec()
    if include and box.clickedButton() == include:
        return sorted(set(paths) | report.omitted)
    return paths if box.clickedButton() == skip else []


def local_branches(repo):
    active = repo._text("symbolic-ref", "-q", "HEAD", allowed=(1,)).removeprefix("refs/heads/")
    names = repo._text("for-each-ref", "--format=%(refname:lstrip=2)", "refs/heads").splitlines()
    return active, names


def change_branch(repo, operation, name):
    name = repo._branch_name(name.strip())
    active, names = local_branches(repo)
    if operation == "rename":
        if not active:
            raise GitError("请先切换到一个本地分支。")
        repo._run("branch", "-m", name)
        return
    if not repo._has_head():
        raise GitError("请先创建首次提交。")
    repo._clean()
    if operation == "new":
        repo._run("switch", "-c", name)
    elif operation == "switch" and name in names:
        repo._run("switch", "--no-guess", name)
    else:
        raise GitError("该本地分支不存在。")


def name_version(repo, revision, name):
    name = name.strip()
    if not name or name.startswith("-") or name == "HEAD":
        raise GitError("请输入有效的标签名。")
    repo._run("check-ref-format", "refs/tags/" + name)
    repo._run("tag", "--no-sign", "--", name, _revision(revision))


def paragraph_history(repo, path, draft, start, end):
    name = repo.relative(path)
    if not repo._has_head() or repo.read_bytes(name) is None:
        raise GitError("当前分支还没有提交这篇文稿。")
    if repo.read(name) != draft:
        raise GitError("当前正文与最新提交不同，请先提交修改，再追踪所选段落。")
    end = min(end, len(draft.splitlines()))
    if start < 1 or end < start:
        raise GitError("请将光标放在正文段落或选中需要追踪的文字。")
    return repo._text("log", "--max-count=100", "--no-color", "--no-ext-diff", "--no-textconv",
                      "--date=format-local:%Y-%m-%d %H:%M", "--format=%ad    %an    %h%n%s",
                      "-L", f"{start},{end}:{name}", "HEAD")


@dataclass(frozen=True)
class Node:
    commit: Commit
    refs: str
    lane: int
    incoming: bool
    tracks: list[tuple[int, int]]
    parents: list[int]


def graph(repo, limit=300):
    """Compute lanes from child-to-parent edges in topological order."""
    raw = repo._text("log", "--all", "--topo-order", "--date=format-local:%Y-%m-%d %H:%M",
                     "--decorate=short", f"--max-count={int(limit)}", "-z",
                     "--format=%H%x00%P%x00%an%x00%ad%x00%s%x00%D")
    fields = iter(raw.removesuffix("\0").split("\0")) if raw else iter(())
    nodes, lanes = [], []
    for oid in fields:
        parent_ids = next(fields).split()
        commit = Commit(oid, next(fields), next(fields), next(fields), 0, 0, "")
        refs = next(fields, "")
        incoming = oid in lanes
        lane = lanes.index(oid) if incoming else len(lanes)
        previous = list(lanes)
        if incoming:
            lanes.remove(oid)
        for parent in reversed(parent_ids):
            if parent not in lanes:
                lanes.insert(lane, parent)
        tracks = [(i, lanes.index(key)) for i, key in enumerate(previous) if key != oid]
        nodes.append(Node(commit, refs, lane, incoming, tracks, [lanes.index(p) for p in parent_ids]))
    return nodes


class Lanes(QStyledItemDelegate):
    COLORS = ("#17988a", "#6888df", "#d78242", "#b76cc8", "#7f9f4c")

    def sizeHint(self, option, index):
        return QSize(72, 32)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        node = index.data(ROLE)
        if not node:
            return
        painter.save()
        painter.setClipRect(option.rect)
        painter.setRenderHint(QPainter.Antialiasing)
        rect = option.rect
        top, mid, bottom = rect.top(), rect.center().y(), rect.bottom() + 1

        def x(lane):
            return rect.left()+12+lane*15

        def pen(lane):
            painter.setPen(QPen(QColor(self.COLORS[lane % len(self.COLORS)]), 2))

        for a, b in node.tracks:
            pen(a)
            painter.drawLine(x(a), top, x(a), mid)
            painter.drawLine(x(a), mid, x(b), bottom)
        pen(node.lane)
        if node.incoming:
            painter.drawLine(x(node.lane), top, x(node.lane), mid)
        for lane in node.parents:
            painter.drawLine(x(node.lane), mid, x(lane), bottom)
        painter.setBrush(painter.pen().color())
        painter.drawEllipse(x(node.lane)-4, mid-4, 8, 8)
        painter.restore()


class Timeline(QDialog):
    def __init__(self, panel):
        super().__init__(panel.window())
        self.panel, self.repo = panel, panel.repo
        self.setWindowTitle("本地提交图与时间轴")
        self.resize(950, 620)
        self.items, self.limit, self.token = [], 300, 0
        layout = QVBoxLayout(self)
        bar = QHBoxLayout()
        self.mode = QComboBox()
        self.mode.addItems(["分支关系", "按日期查看"])
        self.mode.currentIndexChanged.connect(self.fill)
        self.note = label("", True)
        self.more = button("加载更多", self.load)
        self.tag = button("命名此版本…", self.tag_current)
        for w in (self.mode, self.note, self.more, self.tag):
            bar.addWidget(w, 1 if w is self.note else 0)
        layout.addLayout(bar)
        self.tree = QTreeWidget()
        self.tree.setRootIsDecorated(False)
        self.tree.setHeaderLabels(["分支", "提交说明", "分支与标签", "作者", "时间", "版本"])
        self.tree.setItemDelegateForColumn(0, Lanes(self.tree))
        self.tree.header().setSectionResizeMode(1, QHeaderView.Stretch)
        self.tree.setColumnWidth(4, 152)
        self.tree.currentItemChanged.connect(self.changed)
        layout.addWidget(self.tree, 3)
        layout.addWidget(label("本次修改的文件 · 双击查看差异", True))
        self.files = QListWidget()
        self.files.itemDoubleClicked.connect(self.diff)
        layout.addWidget(self.files, 1)
        layout.addWidget(button("关闭", self.accept), 0, Qt.AlignRight)
        self.load()

    def load(self):
        self.more.setEnabled(False)
        self.tag.setEnabled(False)
        self.note.setText("正在读取本地提交…")
        repo, limit = self.repo, self.limit
        background(self, lambda: graph(repo, limit), self.loaded, self.note.setText)

    def loaded(self, nodes):
        self.items = nodes
        self.more.setEnabled(len(nodes) == self.limit)
        self.limit += 300
        self.fill()

    def fill(self):
        self.tree.clear()
        self.files.clear()
        daily = self.mode.currentIndex() == 1
        self.tree.setColumnHidden(0, daily)
        self.tree.setRootIsDecorated(daily)
        self.tree.setColumnWidth(0, 40+15*max((n.lane for n in self.items), default=0))
        days = {}
        for node in (sorted(self.items, key=lambda n: n.commit.date, reverse=True) if daily else self.items):
            commit = node.commit
            parent = self.tree
            if daily:
                day = commit.date[:10]
                if day not in days:
                    days[day] = QTreeWidgetItem(self.tree, ["", day])
                    days[day].setExpanded(True)
                parent = days[day]
            item = QTreeWidgetItem(parent, ["", commit.message, node.refs, commit.author,
                                           commit.date, commit.hash[:9]])
            item.setData(0, ROLE, node)
            item.setToolTip(1, commit.message)
            item.setToolTip(2, node.refs)
        self.note.setText(f"已列出 {len(self.items)} 次提交")
        first = self.tree.topLevelItem(0)
        if first:
            self.tree.setCurrentItem(first.child(0) if daily else first)

    def changed(self, item):
        self.token += 1
        self.files.clear()
        node = item.data(0, ROLE) if item else None
        self.tag.setEnabled(node is not None)
        if not node:
            return
        token, repo, revision = self.token, self.repo, node.commit.hash

        def received(changes):
            if self.token == token:
                for change in changes:
                    self.files.addItem(file_item(change))
        background(self, lambda: repo.changes_at(revision), received, self.note.setText)

    def diff(self, item):
        change = item.data(ROLE)
        commit = self.tree.currentItem().data(0, ROLE).commit
        DiffDialog(self.panel, change.path, change.old_path, commit, parent=self).exec()

    def tag_current(self):
        revision = self.tree.currentItem().data(0, ROLE).commit.hash
        name, ok = QInputDialog.getText(self, "为版本创建本地标签", "名称，例如 初稿、终稿-v2")
        if ok:
            self.tag.setEnabled(False)
            repo = self.repo

            def failed(error):
                self.tag.setEnabled(True)
                QMessageBox.warning(self, "无法创建标签", error)
            background(self, lambda: name_version(repo, revision, name), lambda _: self.load(), failed)


class Extras:
    def __init__(self, win):
        self.win, self.panel = win, win.workspace.git
        menu = next(a.menu() for a in win.menus.actions() if a.text() == "版本")
        menu.addSeparator()
        menu.addAction("提交图、时间轴和版本命名…", self.history)
        menu.addAction("追踪当前段落…", self.trace)
        menu.addAction("本地分支…", self.branches)
        menu.addAction("定时本地提交…", self.schedule)

    def history(self):
        if self.panel._ready():
            dialog = Timeline(self.panel)
            dialog.exec()
            dialog.deleteLater()

    def trace(self):
        if not self.panel._ready():
            return
        path, text, _ = self.panel.current_document()
        if not path:
            QMessageBox.information(self.win, "段落记录", "请打开已提交的文稿。")
            return
        cursor = self.win.editor.textCursor()
        document = self.win.editor.document()
        first = document.findBlock(cursor.selectionStart()).blockNumber()+1
        last = document.findBlock(max(cursor.selectionStart(), cursor.selectionEnd()-1)).blockNumber()+1
        repo = self.panel.repo

        def show(result):
            dialog = QDialog(self.win)
            dialog.setWindowTitle(f"段落记录 · {path.name} · 第 {first} 至 {last} 行")
            dialog.resize(820, 570)
            body = QVBoxLayout(dialog)
            view = QPlainTextEdit()
            view.setReadOnly(True)
            view.setPlainText(result or "暂无修改记录。")
            body.addWidget(view)
            body.addWidget(button("关闭", dialog.accept), 0, Qt.AlignRight)
            dialog.exec()
            dialog.deleteLater()
        self.panel.run("正在追踪段落…", lambda: paragraph_history(repo, path, text, first, last), show)

    def branches(self):
        if self.panel._ready():
            repo = self.panel.repo
            self.panel.run("正在读取本地分支…", lambda: local_branches(repo), self.choose_branch)

    def choose_branch(self, value):
        active, names = value
        dialog = QDialog(self.win)
        dialog.setWindowTitle("管理本地分支")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("当前分支    " + (active or "分离的 HEAD")))
        branch = QComboBox()
        branch.addItems(names)
        branch.setEditable(True)
        branch.setCurrentText(active)
        layout.addWidget(branch)
        layout.addWidget(label("选择已有分支，或输入新分支名。切换前需提交本地修改。", True))
        row = QHBoxLayout()
        operation = []

        def choose(kind):
            operation.append(kind)
            dialog.accept()

        for kind, title in (("switch", "切换"), ("new", "创建并切换"), ("rename", "重命名当前分支")):
            row.addWidget(button(title, lambda k=kind: choose(k)))
        layout.addLayout(row)
        ok = dialog.exec()
        name, repo = branch.currentText(), self.panel.repo
        dialog.deleteLater()
        if ok and operation and self.panel.guard():
            self.panel.run("正在更新分支…", lambda: change_branch(repo, operation[0], name),
                           lambda _: self.panel.changed())

    def schedule(self):
        panel = self.panel
        if not panel._ready():
            return
        dialog = QDialog(self.win)
        dialog.setWindowTitle("定时本地提交")
        layout = QFormLayout(dialog)
        enabled = QCheckBox("启用本知识库的定时提交")
        enabled.setChecked(panel.option("timed"))
        minutes = QSpinBox()
        minutes.setRange(1, 1440)
        minutes.setSuffix(" 分钟")
        minutes.setValue(panel.minutes())
        layout.addRow(enabled)
        layout.addRow("间隔", minutes)
        layout.addRow(label("仅提交启用后本窗口保存的文稿、相关附件和页面操作。\n"
                            "定时提交不会推送。启用后将关闭保存即提交。\n"
                            "关闭窗口或切换知识库前尚未到期的变更仍保留在磁盘，可手动提交。", True))
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(button("取消", dialog.reject))
        row.addWidget(button("确定", dialog.accept))
        layout.addRow(row)
        if dialog.exec():
            panel.set_schedule(enabled.isChecked(), minutes.value())
        dialog.deleteLater()


def install(win):
    return Extras(win)
