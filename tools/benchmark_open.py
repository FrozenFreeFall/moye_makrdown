"""Measure time to first paint and the frame with full Markdown layout.

Run with the project Python, for example
    python tools/benchmark_open.py README.md --runs 5
Use --source to compare a second checkout with the same interpreter and input.
No real profile, file associations or files are changed.
"""
import os
from pathlib import Path
import sys
from time import perf_counter


def probe(source, profile, filename, start=None):
    sys.path.insert(0, source)
    sys.argv = [sys.argv[0], filename]
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    if start is None and (Path(source) / "early_open.py").is_file():
        from early_open import forward_if_running
        if forward_if_running(sys.argv[1:], Path(profile)):
            return 0
    import main

    main._data_directory = lambda: Path(profile)
    if sys.platform == "win32":
        import md_association
        md_association.first_run = lambda settings: None
    if start is None:
        return main.main()

    import subprocess
    from PySide6.QtCore import QTimer
    from editor import Editor

    original = Editor.paintEvent
    path = Path(filename)
    times = []
    complete = []
    pending = float(start)
    child = None

    def advance(window):
        nonlocal pending, child
        if len(times) == 3:
            window.close()
            return
        tab = window.tabs.current
        if len(times) == 1:
            window.new()
        window.tabs.close(window.tabs.index(tab))
        if len(times) == 1:
            pending = perf_counter()
            window.open_file(path, replace_blank=False)
        else:
            cmd = [sys.executable, "-X", "utf8", __file__, "--probe", source, profile, filename]
            pending = perf_counter()
            child = subprocess.Popen(cmd)
            QTimer.singleShot(20000, window.close)

    def paint(editor, event):
        nonlocal pending
        ready = not getattr(editor, "layout_pending", False)
        original(editor, event)
        now = perf_counter()
        window = editor.window()
        if pending is not None and window.doc.path == path:
            elapsed = (now - pending) * 1000
            if len(times) == len(complete):
                times.append(elapsed)
                assert editor.markdown() == window.doc.text and not window.dirty
            if not ready:
                return
            complete.append(elapsed)
            pending = None
            assert editor.markdown() == window.doc.text and not window.dirty
            QTimer.singleShot(50, lambda: advance(window))

    Editor.paintEvent = paint
    result = main.main()
    if child is None or child.wait(timeout=20) or len(complete) != 3:
        raise RuntimeError("Did not observe all three document paints")
    print(*times, *complete)
    return result


def benchmark():
    import argparse
    from statistics import median
    import subprocess
    from tempfile import TemporaryDirectory

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", type=Path)
    parser.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    path = args.file.resolve(strict=True)
    if not path.is_file() or args.runs < 1:
        parser.error("Provide an existing document and at least one run")
    samples = []
    print(f"{path.name} ({path.stat().st_size:,} bytes), {args.source.resolve()}")
    print("             first paint (ms)              full layout (ms)")
    print("             startup    in-app forwarded   startup    in-app forwarded")
    for run in range(args.runs):
        with TemporaryDirectory() as root:
            cmd = [sys.executable, "-X", "utf8", __file__, "--probe",
                   str(args.source.resolve()), root, str(path)]
            output = subprocess.check_output([*cmd, str(perf_counter())], timeout=90)
            sample = [float(n) for n in output.split()]
            print(f"{run + 1:>10}", *(f"{n:9.1f}" for n in sample), flush=True)
            samples.append(sample)
    print("    median", *(f"{median(ns):9.1f}" for ns in zip(*samples)))


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        sys.exit(probe(*sys.argv[2:]))
    benchmark()
