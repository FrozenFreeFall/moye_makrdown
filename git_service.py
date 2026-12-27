"""Synchronous Git operations for one knowledge base. Call from a worker thread."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess
from urllib.parse import urlsplit

from branding import APP_NAME
from storage import _decode, _normalize, atomic_write


class GitError(RuntimeError):
    """A user-visible error reported by the Git panel."""


@dataclass(frozen=True)
class Change:
    path: str
    status: str
    old_path: str = ""


@dataclass(frozen=True)
class Status:
    branch: str
    ahead: int
    behind: int
    changes: list[Change]
    merging: bool
    upstream: str


@dataclass(frozen=True)
class Commit:
    hash: str
    author: str
    date: str
    message: str
    added: int
    deleted: int
    path: str


def _private(path):
    return any(part.casefold() in {".git", ".moye"} for part in Path(path).parts)


def _redact(message):
    # Existing repositories may already have credentials embedded in their URL.
    result = re.sub(r"(?i)(https?://)[^/\s]+@", r"\1", message)
    result = re.sub(r"(?i)(ssh://[^/:\s]+):[^/\s]*@", r"\1@", result)
    return re.sub(r"(?i)((?:https?|ssh)://\S+?)\?[^\s]*", r"\1", result)


def _remote(url):
    url = str(url).strip()
    if not url or url.startswith("-") or any(c in url for c in "\r\n\0"):
        raise GitError("请输入远程仓库地址。")
    if Path(url).is_absolute():
        return url
    if re.fullmatch(r"[\w.-]+@[\w.-]+:(?!:).+", url):
        return url
    try:
        parts = urlsplit(url)
        if parts.password or (parts.scheme != "ssh" and parts.username) or parts.query or parts.fragment:
            raise GitError("请移除网址中的凭证和参数，改用系统 Git 凭证管理器或 SSH 密钥。")
        if parts.path and (parts.scheme == "file" or (parts.scheme in ("https", "ssh") and parts.hostname)):
            return url
    except ValueError:
        pass
    raise GitError("请使用 HTTPS、SSH 仓库地址，或本地仓库的绝对路径。")


def _revision(ref):
    if not re.fullmatch(r"(HEAD|[a-fA-F0-9]{4,64})(\^|~\d+)?", ref):
        raise GitError("无效的版本标识。")
    return ref


def _paths(paths):
    return b"".join(path.encode("utf-8") + b"\0" for path in paths)


class GitService:
    def __init__(self, root):
        self._original_root = Path(root).absolute()
        self.root = self._original_root.resolve()

    @staticmethod
    def available():
        return shutil.which("git") is not None

    def _run(self, *args, data=None, allowed=(), network=False, cwd=None) -> bytes:
        # Never let a missing knowledge-base repository silently select its parent.
        if cwd is None and not (self.root / ".git").exists():
            raise GitError("请先在知识库根目录初始化 Git 仓库。")
        git = shutil.which("git")
        if not git:
            raise GitError(f"未找到 Git。请安装 Git 并重新启动 {APP_NAME}。")
        env = os.environ.copy()
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR",
                    "GIT_OBJECT_DIRECTORY", "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE"):
            env.pop(key, None)
        env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never", GIT_ASKPASS="",
                   GIT_MERGE_AUTOEDIT="no", GIT_ALLOW_PROTOCOL="https:ssh:file", LC_ALL="C")
        env.setdefault("GIT_SSH_COMMAND", "ssh -o BatchMode=yes")
        cmd = [git, "--no-pager", "--literal-pathspecs", "-c", "core.quotepath=false",
               "-c", "core.longpaths=true", "-c", "core.fsmonitor=false", *args]
        try:
            result = subprocess.run(
                cmd, cwd=cwd or self.root, env=env, input=data or b"", capture_output=True,
                timeout=120 if network else 30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as error:
            raise GitError("Git 操作超时，请检查仓库和网络后刷新状态。") from error
        except (OSError, ValueError) as error:
            raise GitError(f"无法运行 Git。{error}") from error
        if result.returncode and result.returncode not in allowed:
            detail = _redact((result.stderr or result.stdout).decode("utf-8", "replace").strip())
            if b"CONFLICT" in result.stdout:
                raise GitError("合并存在冲突。请在版本管理中逐个解决并提交，或取消合并。")
            if "Author identity unknown" in detail:
                raise GitError("请在 Git 设置中填写提交者的姓名和邮箱。")
            if "non-fast-forward" in detail or "fetch first" in detail:
                raise GitError("远程已有新版本，请先拉取或同步。")
            if "Authentication failed" in detail or "prompts disabled" in detail:
                raise GitError("认证失败，请配置系统 Git 凭证管理器或 SSH 密钥后重试。")
            raise GitError(detail[-2000:] or f"Git 操作失败（退出码 {result.returncode}）。")
        return result.stdout

    def _text(self, *args, **kwargs):
        return self._run(*args, **kwargs).decode("utf-8", "replace").rstrip("\n")

    def relative(self, path):
        """Validate a document or asset path and return its literal Git pathname."""
        path = Path(path)
        if not path.is_absolute():
            path = self.root / path
        try:
            # Windows can pass a short 8.3 root, e.g. via TEMP or an Explorer shortcut.
            base = self.root if path.is_relative_to(self.root) else self._original_root
            relative = path.relative_to(base)
            resolved = path.resolve().relative_to(self.root)
        except (OSError, ValueError, RuntimeError) as error:
            raise GitError("请选择当前知识库内的文件。") from error
        if (not relative.parts or _private(relative) or relative != resolved
                or any(c in str(relative) for c in "\r\n\0")):
            raise GitError("不能操作私有目录、外部链接或无效路径。")
        return relative.as_posix()

    def is_repo(self):
        if not self.available() or not (self.root / ".git").exists():
            return False
        try:
            return Path(self._text("rev-parse", "--show-toplevel")).resolve() == self.root
        except GitError:
            return False

    def _branch_name(self, branch):
        if not branch or branch.startswith("-") or branch == "HEAD":
            raise GitError("请输入有效的 Git 分支名。")
        self._run("check-ref-format", f"refs/heads/{branch}", cwd=self.root.parent)
        return branch

    def init(self, branch="main"):
        self.root.mkdir(parents=True, exist_ok=True)
        self._run("init", "-b", self._branch_name(branch), cwd=self.root)

    def clone(self, url, branch=""):
        if self.root.exists() and (not self.root.is_dir() or any(self.root.iterdir())):
            raise GitError("克隆目标必须是空目录。")
        self.root.parent.mkdir(parents=True, exist_ok=True)
        options = ["-b", self._branch_name(branch)] if branch else []
        self._run("clone", *options, "--", _remote(url), str(self.root),
                  cwd=self.root.parent, network=True)

    def config(self):
        config = self._text("config", "--null", "--get-regexp",
                            r"^(user\.(name|email)|remote\.origin\.url)$", allowed=(1,))
        values = {}
        for entry in config.split("\0"):
            key, _, value = entry.partition("\n")
            if key in ("user.name", "user.email", "remote.origin.url"):
                values[key] = value
        return dict(name=values.get("user.name", ""), email=values.get("user.email", ""),
                    remote=_redact(values.get("remote.origin.url", "")),
                    branch=self._text("symbolic-ref", "--short", "-q", "HEAD", allowed=(1,)))

    def configure(self, name, email, remote):
        remote = _remote(remote) if remote and str(remote).strip() else ""
        for key, value in (("user.name", name.strip()), ("user.email", email.strip())):
            if value:
                self._run("config", "--local", key, value)
            else:
                self._run("config", "--local", "--unset-all", key, allowed=(5,))
        exists = "origin" in self._text("remote").splitlines()
        if remote:
            self._run("remote", "set-url" if exists else "add", "origin", remote)
        elif exists:
            self._run("remote", "remove", "origin")

    def test_remote(self, url=""):
        url = _remote(url or self.config()["remote"])
        cwd = self.root if self.root.is_dir() else self.root.parent
        self._run("ls-remote", "--", url, "HEAD", cwd=cwd, network=True)

    def branches(self):
        refs = self._text("for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes/origin")
        if not refs:
            return self._text("symbolic-ref", "--short", "-q", "HEAD", allowed=(1,)).splitlines()
        return sorted({ref.removeprefix("refs/heads/").removeprefix("refs/remotes/origin/")
                       for ref in refs.splitlines() if ref != "refs/remotes/origin/HEAD"})

    def _clean(self):
        status = self.status()
        if status.merging or status.changes:
            raise GitError("请先提交本地更改并完成冲突处理，再执行此操作。")
        return status.branch

    def switch(self, branch):
        self._branch_name(branch)
        if not self._has_head():
            self._run("branch", "-m", branch)
        elif branch == self._clean():
            return
        elif branch in self.branches():
            self._run("switch", branch)
        else:
            self._run("switch", "-c", branch)

    def _has_head(self):
        return bool(self._run("rev-parse", "--verify", "--quiet", "HEAD", allowed=(1,)))

    def status(self):
        return self._snapshot()[0]

    def _snapshot(self):
        raw = self._text("--no-optional-locks", "status", "--porcelain=v2", "-z", "--branch", "--ahead-behind",
                         "--renames", "--untracked-files=all", "--ignore-submodules=all")
        branch = upstream = ""
        ahead = behind = 0
        changes = {}
        deleted = {}
        untracked = []
        records = iter(raw.split("\0"))
        for record in records:
            if record.startswith("# branch.head "):
                branch = record.removeprefix("# branch.head ")
            elif record.startswith("# branch.upstream "):
                upstream = record.removeprefix("# branch.upstream ")
            elif record.startswith("# branch.ab "):
                ahead, behind = map(abs, map(int, record.split()[2:]))
            elif record.startswith("? "):
                path = record[2:]
                if _private(path) or path.endswith("/"):
                    continue
                if path in changes:
                    changes[path] = Change(path, "M")
                else:
                    changes[path] = Change(path, "A")
                    untracked.append(path)
            elif record.startswith(("1 ", "2 ", "u ")):
                kind = record[0]
                parts = record.split(" ", {"1": 8, "2": 9, "u": 10}[kind])
                path, flags = parts[-1], parts[1]
                old = next(records) if kind == "2" else ""
                if _private(path) or _private(old):
                    continue
                code = "U" if kind == "u" else next((s for s in "DRA" if s in flags), "M")
                changes[path] = Change(path, code, old)
                if flags == ".D":
                    deleted[parts[6]] = path
        # Git does not normally pair untracked files with unstaged deletions.
        if deleted and untracked:
            candidates = [name for name in untracked if "\n" not in name and not (self.root / name).is_symlink()]
            data = "".join(name + "\n" for name in candidates).encode()
            try:
                hashes = self._text("hash-object", "--stdin-paths", data=data).splitlines()
            except GitError:
                # A file may disappear between status and hashing. Keep the original A/D entries.
                hashes = []
            for name, digest in zip(candidates, hashes):
                old = deleted.pop(digest, None)
                if old and changes[old].status == "D":
                    del changes[old]
                    changes[name] = Change(name, "R", old)
        git_dir = self.root / ".git"
        if git_dir.is_file():
            git_dir = Path(self._text("rev-parse", "--absolute-git-dir"))
        status = Status(branch, ahead, behind, list(changes.values()),
                        (git_dir / "MERGE_HEAD").exists(), upstream)
        return status, set(untracked)

    def commit(self, message, paths=None):
        """Commit selected working files without including unrelated staged work."""
        if not message.strip():
            raise GitError("请输入提交说明。")
        status, untracked = self._snapshot()
        if any(change.status == "U" for change in status.changes):
            raise GitError("请先解决全部冲突。")
        if status.merging:
            if paths is not None:
                raise GitError("合并必须整体提交。")
            staged = self._text("diff", "--cached", "--name-only", "-z").split("\0")
            if any(_private(name) for name in staged):
                raise GitError("合并包含私有数据，请检查 .moye 目录。")
            self._run("commit", "-m", message.strip())
        else:
            if isinstance(paths, (str, Path)):
                paths = [paths]
            wanted = None if paths is None else {self.relative(path) for path in paths}
            selected = [c for c in status.changes
                        if wanted is None or c.path in wanted or c.old_path in wanted]
            if not selected:
                return ""
            names = [self.relative(path) for c in selected for path in (c.path, c.old_path) if path]
            new = untracked.intersection(names)
            # Null-delimited stdin also avoids the Windows command line length limit.
            options = ("--pathspec-from-file=-", "--pathspec-file-nul")
            try:
                if new:
                    self._run("add", "--intent-to-add", *options, data=_paths(new))
                self._run("commit", "--only", "-m", message.strip(), *options, data=_paths(names))
            except GitError:
                # Undo only our own intent entries, never pre-staged changes, actual
                # file contents, or changes staged by a hook during the failed commit.
                if new:
                    intent = self._text("diff", "--name-only", "--diff-filter=A", "-z", "--")
                    pending = new.intersection(intent.split("\0"))
                    if pending:
                        self._run("reset", "-q", *options, data=_paths(pending))
                raise
        return self._text("rev-parse", "HEAD")

    def history(self, path=None, limit=100):
        current = self.relative(path) if path is not None else ""
        if not self._has_head():
            return []
        args = ["log", f"--max-count={int(limit)}", "--format=%x00%H%x00%an%x00%ad%x00%s",
                "--date=format-local:%Y-%m-%d %H:%M:%S", "--numstat", "-z", "--no-textconv",
                "--no-ext-diff", "--diff-merges=first-parent", "--find-renames"]
        if current:
            args.extend(["--follow", "--", current])
        # Each header starts with an extra NUL. A rename's stat is followed by two paths.
        fields = iter(self._text(*args).split("\0")[:-1])
        commits = []
        meta = None
        added = deleted = 0
        for field in fields:
            if not field:
                if meta:
                    commits.append(Commit(*meta, added, deleted, item_path))
                meta = [next(fields) for _ in range(4)]
                item_path, added, deleted = current, 0, 0
                continue
            plus, minus, name = field.lstrip("\n").split("\t", 2)
            if not name:
                old, new = next(fields), next(fields)
                if current == new:
                    current = old
            added += int(plus) if plus.isdigit() else 0
            deleted += int(minus) if minus.isdigit() else 0
        if meta:
            commits.append(Commit(*meta, added, deleted, item_path))
        return commits

    def changes_at(self, revision):
        data = self._text("show", "--format=", "--diff-merges=first-parent", "--name-status",
                          "-z", "--find-renames", _revision(revision), "--")
        fields = iter(data.split("\0")[:-1])
        result = []
        for status in fields:
            old = next(fields) if status.startswith(("R", "C")) else ""
            path = next(fields)
            if not (_private(path) or _private(old)):
                result.append(Change(path, status[0], old))
        return result

    def read_bytes(self, path, revision="HEAD"):
        query = f"{_revision(revision)}:{self.relative(path)}\n".encode()
        info, _, data = self._run("cat-file", "--batch", data=query).partition(b"\n")
        if info.endswith(b" missing"):
            return None
        if b" blob " not in info:
            raise GitError("该路径不是文件。")
        return data[:-1]

    def read(self, path, revision="HEAD"):
        data = self.read_bytes(path, revision)
        if data is None:
            return ""
        try:
            text, _ = _decode(data)
        except UnicodeError as error:
            raise GitError("此版本不是受支持的文本文件。") from error
        if "\0" in text:
            raise GitError("无法预览二进制文件。")
        return _normalize(text)

    def restore(self, path, revision, old_path=None):
        data = self.read_bytes(old_path or path, revision)
        if data is None:
            raise GitError("此版本中没有该文件。")
        target = self.root / self.relative(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(target, data)

    def _network_branch(self):
        branch = self._text("symbolic-ref", "--short", "-q", "HEAD", allowed=(1,))
        if not branch:
            raise GitError("请先切换到本地分支。")
        if not self._text("config", "--get", "remote.origin.url", allowed=(1,)):
            raise GitError("请先在 Git 设置中配置远程仓库。")
        return f"refs/heads/{branch}"

    def push(self):
        ref = self._network_branch()
        if not self._has_head():
            raise GitError("请先创建本地提交。")
        if self.status().merging:
            raise GitError("请先完成或取消合并。")
        self._run("push", "--set-upstream", "origin", f"{ref}:{ref}", network=True)

    def pull(self):
        self._clean()
        ref = self._network_branch()
        self._run("pull", "--no-rebase", "--no-edit", "origin", ref, network=True)

    def sync(self):
        self._clean()
        ref = self._network_branch()
        if self._run("ls-remote", "--heads", "origin", ref, network=True):
            self.pull()
        self.push()

    def resolve(self, path, choice="manual"):
        name = self.relative(path)
        stages = self._text("ls-files", "--unmerged", "-z", "--", name).split("\0")
        sides = {f.split("\t", 1)[0].split()[-1] for f in stages if f}
        if not sides:
            raise GitError("此文件没有待处理的冲突。")
        if choice in ("ours", "theirs"):
            if ("2" if choice == "ours" else "3") not in sides:
                self._run("rm", "-f", "--", name)
                return
            self._run("checkout", "--" + choice, "--", name)
        elif choice == "manual":
            target = self.root / name
            if target.is_file() and re.search(rb"(?m)^(?:<{7,}|>{7,}|\|{7,}|={7,})(?:\s|$)", target.read_bytes()):
                raise GitError("文稿中仍有冲突标记，请编辑并保存后再标记为已解决。")
        else:
            raise GitError("未知的冲突处理方式。")
        self._run("add", "-A", "--", name)

    def abort_merge(self):
        self._run("merge", "--abort")
