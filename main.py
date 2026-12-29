"""Route file launches before loading the editor and its optional tools."""
from pathlib import Path
import sys

from early_open import forward_if_running, profile_directory

# Frozen builds run the same check in a runtime hook, before PyInstaller loads Qt.
if __name__ == "__main__" and not getattr(sys, "frozen", False) and forward_if_running(sys.argv[1:]):
    sys.exit(0)

from PySide6.QtCore import QLibraryInfo, QSettings, QStandardPaths, Qt, QTranslator
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QMessageBox

from branding import APP_NAME, APP_VERSION
from instances import route_launch
from startup_dialog import single_instance_enabled


def __getattr__(name):
    # Keep the public 'from main import AppWindow' API lazy for secondary launches.
    if name == "AppWindow":
        from app_window import AppWindow
        return AppWindow
    raise AttributeError(name)


def _single_instance(data):
    settings = QSettings(str(data / "settings.ini"), QSettings.Format.IniFormat)
    return single_instance_enabled(settings)


def _launch_windows(data, paths, *, single=None):
    from app_window import AppWindow

    if single is None:
        single = _single_instance(data)
    if not single or not paths:
        return [AppWindow(data, path) for path in paths or [None]]
    # Pass the first path at construction so an explicit open never restores
    # the previous session. All remaining files use normal tab deduplication.
    window = AppWindow(data, paths[0])
    for path in paths[1:]:
        window.open_file(Path(path))
    return [window]


def _data_directory():
    current = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
    return profile_directory(current)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    if sys.argv[1:] == ["--self-test"]:
        import tempfile
        import traceback
        from app_window import AppWindow
        import publish
        try:
            with tempfile.TemporaryDirectory() as root:
                window = AppWindow(Path(root))
                listener = route_launch(Path(root), [], True)
                listener.close()
                window.new()
                window.editor.insertPlainText("# 本地测试")
                window.editor.undo()
                if window.editor.markdown():
                    raise RuntimeError("编辑器自检失败")
                window.close()
                window.deleteLater()
            from spelling import dictionary
            if "hello" not in dictionary():
                raise RuntimeError("本地词典缺失")
            publish.verify_bundle()
            return 0
        except Exception:
            if sys.stderr:
                traceback.print_exc()
            return 1
    data = _data_directory()
    server = None
    try:
        # Qt can replace characters outside the Windows code page with '?'.
        paths = sys.argv[1:]
        single = _single_instance(data)
        server = route_launch(data, paths, single)
        if server is None:
            return 0
        app.setStyle("Fusion")
        font = QFont("Microsoft YaHei UI") if sys.platform == "win32" else app.font()
        font.setPixelSize(14)
        app.setFont(font)
        translator = QTranslator()
        if translator.load("qtbase_zh_CN", QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)):
            app.installTranslator(translator)
        windows = _launch_windows(data, paths, single=single)
    except OSError as error:
        if server is not None:
            server.close()
        QMessageBox.critical(None, f"{APP_NAME} 无法启动", str(error))
        return 1
    if sys.platform == "win32":
        from md_association import first_run
        first_run(windows[0].settings)
    for window in windows:
        window.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        window.show()
        window.editor.setFocus()
    server.attach(windows)
    app.aboutToQuit.connect(server.close)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
