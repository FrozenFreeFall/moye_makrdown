"""Local, browsable backup copies. A restore always creates a new folder."""
from datetime import datetime
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFileDialog, QMessageBox, QProgressDialog

from page_store import PageStore, _unsafe, _walk, _title


def copy_library(source, parent, name, notify=None):
    source, parent = Path(source).resolve(strict=True), Path(parent).resolve(strict=True)
    if parent.is_relative_to(source):
        raise ValueError("请在原知识库之外选择存放位置。")
    target = parent / _title(name, False)
    if target.exists() or _unsafe(target):
        raise ValueError("目标目录已存在，请换一个名称。")
    store = PageStore(source)
    store.trash_items()
    trash = store.private / "trash"
    if _unsafe(trash):
        raise ValueError("回收站不能使用链接。")
    def entries():
        yield from _walk(source)
        if store.meta.is_file():
            yield store.meta
        if trash.is_dir():
            yield from _walk(trash)
    with TemporaryDirectory(dir=parent, prefix=".moye-copy-") as temp:
        staging = Path(temp) / "data"
        for path in entries():
            if notify:
                notify(path)
            dest = staging / path.relative_to(source)
            if _unsafe(path):
                raise ValueError(f"文件已变为链接，已停止复制：{path}")
            if path.is_dir():
                dest.mkdir(parents=True, exist_ok=True)
            elif path.is_file():
                dest.parent.mkdir(parents=True, exist_ok=True)
                stamp = path.stat()
                shutil.copy2(path, dest)
                now = path.stat()
                if (now.st_size, now.st_mtime_ns) != (stamp.st_size, stamp.st_mtime_ns):
                    raise ValueError(f"复制期间文件发生变化，请重试：{path.name}")
        PageStore(staging).trash_items()
        if target.exists() or _unsafe(target):
            raise ValueError("复制期间目标目录已被占用。")
        staging.rename(target)
    return target


def start(w, restore):
    from PySide6.QtWidgets import QInputDialog
    try:
        if restore:
            folder = QFileDialog.getExistingDirectory(w, "选择备份的知识库文件夹")
            if not folder:
                return
            source = Path(folder)
        else:
            if not w.workspace.store:
                w.workspace.choose_library()
            if not w.workspace.store or not w.workspace.save_before_change():
                return
            source = w.workspace.store.root
        name = "恢复" if restore else "备份"
        dest = QFileDialog.getExistingDirectory(w, f"选择{name}位置，将在其中新建目录", str(source.parent))
        if not dest:
            return
        title, ok = QInputDialog.getText(w, name + "知识库",
            "复制可见文稿、普通附件、收藏、排序及回收站。跳过 Git 数据、隐藏文件、链接和开发依赖目录。\n新目录名",
            text=source.name + "-" + name + datetime.now().strftime("-%Y%m%d-%H%M%S"))
        if not ok:
            return
        progress = QProgressDialog("正在复制知识库…", "取消", 0, 0, w)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(400)
        from time import monotonic
        last = monotonic()
        def update(path):
            nonlocal last
            now = monotonic()
            if now-last >= .15:
                from PySide6.QtWidgets import QApplication
                progress.setLabelText("正在复制 " + path.name)
                progress.show()
                QApplication.processEvents()
                last = now
                if progress.wasCanceled():
                    raise InterruptedError
        try:
            target = copy_library(source, Path(dest), title, update)
        finally:
            progress.close()
            progress.deleteLater()
        if restore:
            w.workspace.set_root(target)
        QMessageBox.information(w, name + "完成", str(target))
    except InterruptedError:
        return
    except (ValueError, OSError) as e:
        QMessageBox.warning(w, "无法复制知识库", str(e))
