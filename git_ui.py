"""Optional, per-knowledge-base Git controls. All Git commands run outside the UI thread."""
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import quote

from PySide6.QtCore import Qt, Signal, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QLineEdit, QListWidget, QMenu, QMessageBox, QSizePolicy, QVBoxLayout, QWidget,
)

from branding import APP_NAME
from git_diff import DiffDialog, HistoryDialog, ROLE, background, button, file_item, label
from git_extra import check_attachments, confirm_selection
from git_service import GitError, GitService
from storage import Document


def _bar(layout, *widgets):
    row = QHBoxLayout()
    row.setSpacing(6)
    for control in widgets:
        if control is None:
            row.addStretch()
        else:
            row.addWidget(control)
    layout.addLayout(row)
    return row


def _hint(text):
    hint = label(text, True)
    hint.setWordWrap(True)
    return hint


def _confirm(parent, title, text):
    return QMessageBox.question(parent, title, text, QMessageBox.Yes | QMessageBox.No,
                                QMessageBox.No) == QMessageBox.Yes


class GitSettings(QDialog):
    """Attach an existing repository, create one, change options, or clone into a new folder."""
    def __init__(self, panel, repo, config, branches, clone=False):
        super().__init__(panel)
        self.setWindowTitle("克隆远程仓库" if clone else "Git 设置")
        self.setMinimumWidth(488)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.panel, self.repo, self.clone = panel, repo, clone
        self.original = config
        self.is_new = not (repo.root / ".git").exists()
        self.layout_box = QVBoxLayout(self)
        self.layout_box.setContentsMargins(24, 20, 24, 20)
        self.layout_box.setSpacing(14)
        self.enabled = QCheckBox("启用 Git 版本管理")
        self.enabled.setChecked(clone or self.is_new or panel.enabled_for(repo.root))
        self.enabled.setVisible(not clone)
        self.layout_box.addWidget(self.enabled)
        self.fields = QWidget()
        form = QFormLayout(self.fields)
        form.setContentsMargins(0, 0, 0, 0)
        form.setSpacing(12)
        self.layout_box.addWidget(self.fields)
        self.local = QLineEdit("" if clone else str(repo.root))
        self.local.setReadOnly(not clone)
        self.local.setPlaceholderText("选择空文件夹，或输入新的目录路径")
        folder = QHBoxLayout()
        folder.addWidget(self.local)
        folder.addWidget(button("选择…", self.choose))
        form.addRow("本地仓库", folder)
        if not clone:
            self.name = QLineEdit(config.get("name", ""))
            self.email = QLineEdit(config.get("email", ""))
            self.name.setPlaceholderText("提交记录中显示的姓名")
            self.email.setPlaceholderText("提交记录中显示的邮箱")
            form.addRow("提交者", self.name)
            form.addRow("电子邮箱", self.email)
        self.remote = QLineEdit(config.get("remote", ""))
        self.remote.setPlaceholderText("HTTPS、SSH 或本地仓库路径")
        connect = QHBoxLayout()
        connect.addWidget(self.remote)
        self.test = button("测试连接", self.test_remote)
        connect.addWidget(self.test)
        form.addRow("远程仓库", connect)
        self.auth = _hint("")
        form.addRow("认证方式", self.auth)
        self.remote.textChanged.connect(self._auth)
        self._auth()
        self.branch = QComboBox()
        self.branch.setEditable(True)
        self.branch.addItems(branches)
        self.branch.setCurrentText("" if clone else config.get("branch") or "main")
        self.branch.lineEdit().setPlaceholderText("留空使用远程默认分支" if clone else "选择或输入新分支")
        form.addRow("分支", self.branch)
        self.auto = QCheckBox("保存或移动文稿后自动提交相关文件")
        self.upload = QCheckBox("提交后自动推送分支上所有未上传的提交")
        if not clone:
            self.auto.setChecked(panel.option("auto", repo.root))
            self.upload.setChecked(panel.option("push", repo.root))
            form.addRow("自动操作", self.auto)
            form.addRow("", self.upload)
        self.enabled.toggled.connect(self.fields.setEnabled)
        self.fields.setEnabled(self.enabled.isChecked())
        self.note = _hint("克隆完成后会打开新的知识库。可在 Git 设置中填写提交者信息。" if clone else (
            "启用时会在本地创建仓库。远程地址可留空。" if self.is_new else
            "配置只对本知识库生效。关闭 Git 不会删除本地文件或历史记录。"))
        self.note.setMinimumWidth(410)
        self.layout_box.addWidget(self.note)
        self.apply = button("克隆并打开" if clone else "保存设置", self.save)
        self.apply.setProperty("primary", True)
        _bar(self.layout_box, None, button("取消", self.reject), self.apply)

    def choose(self):
        path = QFileDialog.getExistingDirectory(self, "选择本地仓库", str(self.repo.root))
        if not path:
            return
        if self.clone:
            self.local.setText(path)
        elif Path(path).resolve() != self.repo.root:
            self.reject()
            self.panel.configure(path)

    def _auth(self):
        url = self.remote.text().strip()
        text = "根据地址自动识别。请勿在地址中填写密码或令牌。"
        if url.startswith("https://"):
            text = "HTTPS · 使用系统 Git 凭证管理器中已配置的凭证。"
        elif url.startswith("ssh://") or "@" in url:
            text = "SSH · 使用系统 Git 已配置的密钥或 SSH 代理。"
        elif Path(url).is_absolute() or url.startswith("file://"):
            text = "本地文件系统"
        self.auth.setText(text)
        self.test.setEnabled(bool(url))

    def test_remote(self):
        repo, url = self.repo, self.remote.text().strip()
        self.test.setEnabled(False)
        self.remote.setEnabled(False)
        self.note.setText("正在测试远程仓库…")

        def result(message):
            self.test.setEnabled(True)
            self.remote.setEnabled(True)
            self.note.setText(message)
        background(self, lambda: repo.test_remote(url), lambda _: result("连接成功，可读取远程仓库。"), result)

    def save(self):
        panel, repo = self.panel, self.repo
        url, branch = self.remote.text().strip(), self.branch.currentText().strip()
        if self.clone:
            target = Path(self.local.text().strip())
            if not url or not target.is_absolute():
                self.note.setText("请填写远程地址和克隆目标的完整路径。")
                return
            repo = GitService(target)
            if not panel.guard():
                return
            self.accept()
            panel.run("正在克隆仓库…", lambda: repo.clone(url, branch),
                      lambda _: panel.configured(repo, True, False, False))
            return
        enabled = self.enabled.isChecked()
        auto, push = self.auto.isChecked(), self.upload.isChecked()
        if not enabled:
            self.accept()
            panel.configured(repo, False, False, False)
            return
        if not branch or (push and not url):
            self.note.setText("请输入分支名，自动推送还需填写远程地址。")
            return
        if self.original.get("remote") and not url and not _confirm(
                self, "移除远程仓库", "要移除此仓库的 origin 配置吗？不会删除远程数据。"):
            return
        new = self.is_new
        switch = not new and branch != self.original.get("branch")
        if (switch or panel.root != repo.root) and not panel.guard():
            return
        name, email = self.name.text(), self.email.text()

        def write():
            if new:
                repo.init(branch)
            elif switch:
                repo.switch(branch)
            repo.configure(name, email, url)

        self.accept()
        panel.run("正在保存 Git 设置…", write, lambda _: panel.configured(repo, True, auto, push))


class GitPanel(QWidget):
    statusChanged = Signal(str)
    repoChanged = Signal()
    cloned = Signal(str)
    fileRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.settings = None
        self.current_document = lambda: (None, "", False)
        self.may_change = lambda: True
        self.replace_text = None
        self.root = self.repo = self.state = None
        self._busy = False
        self._generation = 0
        self._guarding = False
        self._guarded = set()
        self._batch = None
        self._pending = set()
        self._scheduled = set()
        self._schedule = QTimer(self)
        self._schedule.timeout.connect(self.flush_scheduled)
        self._notice = ""
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setStyleSheet("""
            QCheckBox::indicator:unchecked, QListWidget::indicator:unchecked {
                border:1px solid #7d9896; border-radius:3px; }
            QPushButton[primary=true] { color:#fff; background:#16786c; border:1px solid #16786c;
                font-weight:600; }
            QPushButton[primary=true]:hover { background:#0c695c; }
            QPushButton[primary=true]:disabled { color:#9fcec8; }
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 6, 14, 10)
        layout.setSpacing(9)
        self.branch = label("版本管理")
        self.branch.setObjectName("brand")
        _bar(layout, self.branch, None, button("刷新", self.refresh), button("设置", self.configure))
        self.message = _hint("")
        layout.addWidget(self.message)
        self.empty = QWidget()
        actions = QVBoxLayout(self.empty)
        actions.setContentsMargins(0, 8, 0, 0)
        self.setup = button("初始化本地仓库…", self.init_repo)
        self.setup.setProperty("primary", True)
        actions.addWidget(self.setup)
        actions.addWidget(button("克隆远程仓库…", self.clone))
        actions.addStretch()
        layout.addWidget(self.empty, 1)

        self.changes = QWidget()
        body = QVBoxLayout(self.changes)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.select = QCheckBox("全选")
        self.select.clicked.connect(self.check_all)
        self.count = label("", True)
        _bar(body, self.select, self.count, None, button("历史", self.history, "查看整个知识库的提交历史"))
        self.files = QListWidget()
        self.files.setObjectName("gitChanges")
        self.files.setUniformItemSizes(True)
        self.files.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.files.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.files.setMinimumHeight(50)
        self.files.itemChanged.connect(self.checked)
        self.files.itemDoubleClicked.connect(self.inspect)
        self.files.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.files.customContextMenuRequested.connect(self.menu)
        body.addWidget(self.files, 1)
        self.conflicts = QWidget()
        tools = QHBoxLayout(self.conflicts)
        tools.setContentsMargins(0, 0, 0, 0)
        tools.addWidget(button("解决冲突…", self.resolve))
        tools.addWidget(button("取消合并", self.abort))
        body.addWidget(self.conflicts)
        self.description = QLineEdit()
        self.description.setPlaceholderText("提交说明（Ctrl + Enter）")
        body.addWidget(self.description)
        self.submit = button("提交所选文件", self.commit)
        self.submit.setProperty("primary", True)
        body.addWidget(self.submit)
        _bar(body, button("拉取", self.pull), button("推送", self.push), button("同步", self.sync))
        layout.addWidget(self.changes, 1)
        for key in ("Ctrl+Return", "Ctrl+Enter"):
            shortcut = QShortcut(QKeySequence(key), self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(self.commit)
        self.set_root(None)

    @staticmethod
    def _key(root, key):
        return "git/" + quote(str(root), safe="") + "/" + key

    def option(self, key, root=None):
        root = root or self.root
        return bool(self.settings and root and self.settings.value(self._key(root, key), False, type=bool))

    def enabled_for(self, root):
        return not self.option("disabled", root) and (root / ".git").exists()

    def set_root(self, root):
        self._generation += 1
        self.root = Path(root).resolve() if root else None
        self.repo = GitService(self.root) if self.root else None
        self._pending.clear()
        self._scheduled.clear()
        self._notice = ""
        self.reset_timer()
        self.state = None
        self.description.clear()
        self.files.clear()
        self.message.clear()
        self.refresh()

    def inactive(self, message):
        self.state = None
        self.branch.setText("版本管理")
        self.message.setText(message)
        self.setup.setText("启用此仓库…" if self.root and (self.root / ".git").exists()
                           else "初始化本地仓库…")
        self.empty.show()
        self.changes.hide()
        self.statusChanged.emit("")

    def refresh(self):
        if self._busy:
            return
        self._generation += 1
        token = self._generation
        if not GitService.available():
            self.inactive(f"未找到 Git，请安装后重新启动 {APP_NAME}。本地编辑仍然可用。")
        elif not self.root:
            self.inactive("先打开一个知识库，或从远程仓库克隆。")
        elif self.option("disabled"):
            self.inactive("已关闭此知识库的版本管理，可在 Git 设置中重新启用。")
        elif not self.enabled_for(self.root):
            self.inactive("此知识库还没有 Git 仓库。初始化后即可在本地记录版本。")
        else:
            if not self.state:
                self.inactive("正在读取仓库状态…")
            background(self, self.repo.status, lambda state: self.render(state) if token == self._generation else None,
                       lambda error: self.inactive(error) if token == self._generation else None)

    def render(self, state):
        selected = set(self.paths())
        current = self.entry()
        self.state = state
        self.empty.hide()
        self.changes.show()
        self.branch.setText(self.branch.fontMetrics().elidedText(state.branch, Qt.ElideMiddle, 140))
        self.branch.setToolTip(state.branch)
        total = len(state.changes)
        sync = f"↑{state.ahead}  ↓{state.behind}" if state.upstream else "未跟踪远程分支"
        summary = f"{state.branch} · {total} 项 · {sync}"
        self.statusChanged.emit(summary)
        self.files.blockSignals(True)
        self.files.clear()
        for change in state.changes:
            item = file_item(change)
            if not state.merging and change.status != "U":
                item.setCheckState(Qt.Checked if change.path in selected else Qt.Unchecked)
            self.files.addItem(item)
            if current and change.path == current.path:
                self.files.setCurrentItem(item)
        self.files.blockSignals(False)
        self.select.setVisible(not state.merging)
        self.submit.setText("提交合并结果" if state.merging else "提交所选文件")
        self.conflicts.setVisible(state.merging)
        conflicts = any(c.status == "U" for c in state.changes)
        self.submit.setEnabled(not conflicts and (bool(total) or state.merging))
        if state.merging:
            self.message.setText("请先双击冲突文件逐个处理。" if conflicts else "冲突已解决，请提交合并结果。")
        else:
            if not total:
                self._notice = ""
            self.message.setText(self._notice or (("双击对比，右键查看更多操作" if total else "工作区干净") + "  ·  " + sync))
        self.checked()

    def entry(self):
        item = self.files.currentItem()
        return item.data(ROLE) if item else None

    def paths(self):
        return [self.files.item(i).data(ROLE).path for i in range(self.files.count())
                if self.files.item(i).checkState() == Qt.Checked]

    def check_all(self, checked):
        self.files.blockSignals(True)
        for n in range(self.files.count()):
            item = self.files.item(n)
            if item.data(ROLE).status != "U":
                item.setCheckState(Qt.Checked if checked else Qt.Unchecked)
        self.files.blockSignals(False)
        self.checked()

    def checked(self):
        count = len(self.paths())
        if self.state and self.state.merging:
            self.count.setText(f"合并中 · {self.files.count()} 个文件")
        else:
            self.count.setText(f"已选 {count} / {self.files.count()}")
        self.select.setChecked(bool(count) and count == self.files.count())

    def is_busy(self):
        return self._busy or bool(self._pending)

    def guard(self):
        self._guarded.clear()
        self._guarding = True
        try:
            return self.may_change()
        finally:
            self._guarding = False

    @contextmanager
    def batch_saves(self):
        """Keep Save All atomic from Git's perspective, even if one tab cancels."""
        previous, self._batch = self._batch, set()
        successful = False

        def complete():
            nonlocal successful
            successful = True

        try:
            yield complete
        except BaseException:
            successful = False
            raise
        finally:
            saved, self._batch = self._batch, previous
            if saved and successful:
                self.saved(saved)
            elif saved and not self._guarding:
                self.refresh()

    def tab_document(self, target, *, activate=False):
        tabs = getattr(self.window(), "tabs", None)
        tab = tabs.find(target) if tabs else None
        if tab and tab != tabs.current:
            if not activate:
                return tab.doc.path, tab.text(), tab.dirty
            tabs.activate(tab)
        return self.current_document()

    def dirty_selection(self, selected):
        tabs = getattr(self.window(), "tabs", None)
        current, _, dirty = self.current_document()
        paths = [current] if dirty else []
        if tabs:
            paths.extend(t.doc.path for t in tabs.ordered() if t != tabs.current and t.dirty)
        return any(path and path.is_relative_to(self.root) and (
            selected is None or path.relative_to(self.root).as_posix() in selected) for path in paths)

    def changed(self):
        self.repoChanged.emit()
        # Refresh secondary and background tabs after checkout, restore or merge.
        # Never overwrite a buffer the user has started editing while Git was busy.
        tabs = getattr(self.window(), "tabs", None)
        if tabs and self.root:
            for tab in tabs.ordered():
                path = tab.doc.path
                if (tab == tabs.current or tab.dirty or not path or not path.is_relative_to(self.root)):
                    continue
                try:
                    if not path.exists():
                        tabs.forget(tab)
                    elif path.is_file() and path.resolve() == path:
                        fresh = Document.load(path)
                        if fresh != tab.doc:
                            tabs.reload(tab, fresh)
                except (OSError, ValueError):
                    self._notice = "部分已打开的文稿无法重新读取，请检查文件。"
        self.refresh()

    def run(self, note, work, done, failed=None):
        if self._busy:
            return
        self._busy = True
        self._generation += 1
        self.setEnabled(False)
        self.message.setText(note)
        self.statusChanged.emit(note)

        def finish(value=None, error=None):
            self._busy = False
            self.setEnabled(True)
            generation = self._generation
            if error is not None:
                if failed:
                    failed(error)
                else:
                    QMessageBox.warning(self, "Git 操作失败", error)
            else:
                done(value)
            if self._pending:
                self._drain()
            elif not self._busy and self._generation == generation:
                self.refresh()
        background(self, work, finish, lambda error: finish(error=error))

    def _ready(self):
        if self._busy:
            return False
        if not self.repo or not self.enabled_for(self.repo.root):
            self.configure()
            return False
        return True

    def configure(self, folder=None):
        if self._busy:
            return
        folder = folder or self.root or QFileDialog.getExistingDirectory(self, "选择知识库目录")
        if not folder:
            return
        repo = GitService(folder)
        if (repo.root / ".git").exists():
            self.run("正在读取 Git 配置…", lambda: (repo.config(), repo.branches()),
                     lambda values: GitSettings(self, repo, *values).exec())
        else:
            GitSettings(self, repo, {}, []).exec()

    def configured(self, repo, enabled, auto, push):
        if self.settings:
            for key, value in (("disabled", not enabled), ("auto", auto), ("push", push)):
                self.settings.setValue(self._key(repo.root, key), value)
            if auto or not enabled:
                self.settings.setValue(self._key(repo.root, "timed"), False)
            self.settings.sync()
        if self.root != repo.root:
            self.cloned.emit(str(repo.root))
        else:
            self.reset_timer()
            self.changed()

    def init_repo(self):
        self.configure()

    def clone(self):
        if not self._busy:
            GitSettings(self, GitService(self.root or Path.home()), {}, [], clone=True).exec()

    def history(self, path=None):
        if not self._ready():
            return
        try:
            relative = self.repo.relative(path) if path else None
        except GitError as error:
            QMessageBox.warning(self, "版本记录", str(error))
            return
        HistoryDialog(self, relative).exec()

    def diff(self, path=None):
        if not self._ready():
            return
        path = path or self.current_document()[0]
        if not path:
            QMessageBox.information(self, "版本对比", "请先选择已保存的文稿。")
            return
        try:
            relative = self.repo.relative(path)
        except GitError as error:
            QMessageBox.warning(self, "版本对比", str(error))
            return
        old = next((c.old_path for c in self.state.changes if c.path == relative), "") if self.state else ""
        DiffDialog(self, relative, old).exec()

    def inspect(self, item):
        change = item.data(ROLE)
        if change.status == "U":
            self.resolve()
        else:
            self.diff(change.path)

    def menu(self, point):
        item = self.files.itemAt(point)
        if not item:
            return
        self.files.setCurrentItem(item)
        change = self.entry()
        menu = QMenu(self)
        if change.status == "U":
            menu.addAction("解决冲突…", self.resolve)
        if change.status != "D":
            menu.addAction("打开文件", lambda: self.fileRequested.emit(self.root / change.path))
        menu.addAction("对比修改", lambda: self.diff(change.path))
        menu.addAction("版本记录", lambda: self.history(change.old_path or change.path))
        menu.exec(self.files.viewport().mapToGlobal(point))
        menu.deleteLater()

    def commit(self):
        if not self._ready() or not self.state:
            return
        message = self.description.text().strip()
        selected = None if self.state.merging else self.paths()
        if not message or selected == []:
            self.description.setFocus()
            QMessageBox.information(self, "提交", "请填写提交说明，并勾选要提交的文件。")
            return
        if self.dirty_selection(selected):
            QMessageBox.information(self, "提交", "请先保存所选文稿，再提交最新内容。")
            return
        self._commit(message, selected)

    def _commit(self, message, paths, auto=False, local_only=False, after=None):
        repo, upload = self.repo, not local_only and self.option("push")
        self._notice = ""
        self.message.setToolTip("")

        def submitted(revision):
            if not auto:
                self.description.clear()
            if after:
                after()
                return
            if not revision:
                if not auto:
                    QMessageBox.information(self, "提交", "所选文件没有新的改动。")
            elif upload:
                self.run("已提交，正在推送…", repo.push, lambda _: None,
                         lambda error: QMessageBox.warning(self, "本地已提交，推送失败", error))

        def checked(report):
            if auto and (report.issues or report.omitted):
                self._notice = "附件需要检查，已暂停本次自动提交。请勾选文稿后手动提交。"
                self.message.setToolTip(report.text())
                return
            selection = confirm_selection(self, report, paths)
            if selection != []:
                if not auto and self.dirty_selection(selection):
                    QMessageBox.information(self, "提交", "所选文稿有未保存的修改，请先保存。")
                    return
                self.run("正在提交本地版本…", lambda: repo.commit(message, selection), submitted)

        self.run("正在检查关联附件…", lambda: check_attachments(repo, paths), checked)

    def minutes(self):
        value = self.settings.value(self._key(self.root, "minutes"), 15, type=int)
        return max(1, min(1440, value))

    def set_schedule(self, enabled, minutes):
        if enabled:
            self.settings.setValue(self._key(self.root, "auto"), False)
        self.settings.setValue(self._key(self.root, "timed"), enabled)
        self.settings.setValue(self._key(self.root, "minutes"), minutes)
        self.settings.sync()
        self.reset_timer()

    def reset_timer(self):
        self._schedule.stop()
        if (self.root and self.enabled_for(self.root) and self.option("timed")
                and not self.option("auto")):
            self._schedule.start(self.minutes() * 60000)
        else:
            self._scheduled.clear()

    def flush_scheduled(self):
        if (not self._scheduled or self.is_busy() or self._guarding or self._batch is not None
                or not self._schedule.isActive()
                or not self.enabled_for(self.root) or not self.option("timed")
                or self.option("auto") or (self.state and self.state.merging)):
            return
        names, self._scheduled = sorted(self._scheduled), set()
        self._commit(f"定时记录 · {len(names)} 个文件", names, auto=True, local_only=True)

    def saved(self, paths):
        if (not self.root or not self.enabled_for(self.root)
                or not GitService.available()):
            return
        if isinstance(paths, (str, Path)):
            paths = [paths]
        if self._batch is not None:
            self._batch.update(paths)
            return
        if self._guarding:
            self._guarded.update(paths)
            return
        if self.option("auto") or self._schedule.isActive():
            queue = self._scheduled if self._schedule.isActive() else self._pending
            for path in paths:
                try:
                    name = self.repo.relative(path)
                except GitError:
                    continue
                queue.add(name)
        self._drain()

    def _drain(self):
        if self._busy:
            return
        if not self._pending:
            self.refresh()
            return
        paths, self._pending = sorted(self._pending), set()
        if not self.option("auto") or (self.state and self.state.merging):
            self.refresh()
            return
        what = Path(paths[0]).name if len(paths) == 1 else f"{len(paths)} 个文件"
        self._commit("更新 " + what, paths, auto=True)

    def push(self):
        if self._ready():
            self.run("正在推送…", self.repo.push, lambda _: None)

    def pull(self):
        self._update_worktree("正在拉取…", "pull")

    def sync(self):
        self._update_worktree("正在同步…", "sync")

    def _update_worktree(self, text, method, *args):
        if not self._ready() or not self.guard():
            return

        def failed(error):
            self.changed()
            QMessageBox.warning(self, "Git 操作失败", error)
        repo = self.repo

        def run():
            self.run(text, lambda: getattr(repo, method)(*args), lambda _: self.changed(), failed)

        if method in ("pull", "sync") and self._guarded and self.option("auto"):
            # Explicit pull/sync asks to save all tabs; create a single *local* commit first.
            # Do not invoke the legacy post-commit push hook before pulling.
            names = sorted(self._guarded)
            self._commit(f"更新 {len(names)} 个文件", names, auto=True, local_only=True, after=run)
        else:
            run()

    def abort(self):
        if _confirm(self, "取消合并", "取消本次合并并丢弃冲突处理期间的修改？"):
            self._update_worktree("正在取消合并…", "abort_merge")

    def resolve(self):
        change = self.entry()
        if not change or change.status != "U":
            change = next((c for c in self.state.changes if c.status == "U"), None)
        if not change:
            QMessageBox.information(self, "冲突", "冲突已全部解决，请提交合并结果。")
            return
        dialog = QMessageBox(self)
        dialog.setWindowTitle("解决冲突")
        dialog.setTextFormat(Qt.PlainText)
        dialog.setText(change.path)
        dialog.setInformativeText("可手动编辑并保存后标记为已解决，或用一侧版本覆盖此文件。")
        edit = dialog.addButton("编辑", QMessageBox.ActionRole)
        options = {dialog.addButton(title, QMessageBox.ActionRole): key for key, title in
                   (("manual", "标记已解决"), ("ours", "保留本地"), ("theirs", "采用远程"))}
        dialog.addButton(QMessageBox.Cancel)
        dialog.exec()
        clicked = dialog.clickedButton()
        if clicked == edit:
            self.fileRequested.emit(self.root / change.path)
        elif clicked in options:
            choice = options[clicked]
            if choice != "manual" and not _confirm(
                    self, "替换冲突文件", "确定使用所选版本？若该侧已删除文稿，本地文件也将删除。"):
                return
            self._update_worktree("正在处理冲突…", "resolve", change.path, choice)
