"""Exercise the real entry point in independent processes with an isolated profile."""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest


def _probe():
    # Only a process that creates windows will enter the GUI event loop.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    root = Path(sys.argv.pop(1))
    role = sys.argv.pop(1)
    if sys.platform == "win32" and role in ("forward", "multiple"):
        from early_open import forward_if_running
        accepted = forward_if_running(sys.argv[1:], root / "data")
        if accepted != (role == "forward") or "PySide6" in sys.modules:
            raise AssertionError("The lightweight client did not respect the current launch mode")
        if accepted:
            return 0

    import main
    from PySide6.QtCore import QTimer

    main._data_directory = lambda: root / "data"
    if sys.platform == "win32":
        import md_association
        md_association.first_run = lambda settings: None

    class ObservedApp(main.QApplication):
        def exec(self):
            windows = [w for w in self.topLevelWidgets() if isinstance(w, main.AppWindow)]
            if role == "resident":
                windows[0].editor.insertPlainText("draft-")
                windows[0].showMinimized()
            previous = None

            def observe():
                nonlocal previous
                state = [dict(active=w.name(), minimized=w.isMinimized(),
                              tabs=[(t.name(), t.text()) for t in w.tabs.ordered()])
                         for w in self.topLevelWidgets() if isinstance(w, main.AppWindow)]
                if state != previous:
                    (root / role).write_text(json.dumps(state), encoding="ascii")
                    previous = state
                if role != "resident" or (root / "stop").exists():
                    self.exit()

            timer = QTimer(self)
            timer.timeout.connect(observe)
            timer.start(50)
            return super().exec()

    main.QApplication = ObservedApp
    return main.main()


class LaunchIntegrationTests(unittest.TestCase):
    def test_secondary_launches_restore_forward_and_respect_mode_change(self):
        from PySide6.QtCore import QSettings

        with TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            work = root / "另一目录"
            work.mkdir()
            first = root / "one.md"
            second = root / "two.md"
            third = work / "笔记 😀.md"
            for path in (first, second, third):
                path.write_text(path.stem, encoding="utf-8")
            command = [sys.executable, "-X", "utf8", str(Path(__file__).resolve()), "--probe", str(root)]
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            owner = subprocess.Popen([*command, "resident", first.name, second.name], cwd=root, env=env)

            def wait_for(predicate):
                deadline = monotonic() + 30
                state = None
                while monotonic() < deadline:
                    self.assertIsNone(owner.poll(), "The first instance exited unexpectedly")
                    try:
                        windows = json.loads((root / "resident").read_text(encoding="ascii"))
                        self.assertEqual(len(windows), 1, "Expected one window with multiple tabs")
                        state = windows[0]
                        if predicate(state):
                            return state
                    except (FileNotFoundError, json.JSONDecodeError):
                        pass  # The app is starting up or writing a new snapshot.
                    sleep(.05)
                self.fail(f"Timed out waiting for the first window, last state: {state}")

            def launch(role, *paths):
                subprocess.run([*command, role, *paths], cwd=work, env=env, check=True, timeout=30)
                report = root / role
                return json.loads(report.read_text(encoding="ascii")) if report.exists() else []

            try:
                before = wait_for(lambda s: s["minimized"])
                self.assertEqual([t[0] for t in before["tabs"]], [first.name, second.name])
                self.assertEqual(launch("activate"), [])
                restored = wait_for(lambda s: not s["minimized"])
                self.assertEqual(restored["tabs"], before["tabs"])

                self.assertEqual(launch("forward", third.name, first), [])
                after = wait_for(lambda s: len(s["tabs"]) == 3 and s["active"] == first.name)
                self.assertEqual(after["tabs"], before["tabs"] + [[third.name, third.stem]])
                self.assertTrue(any(text.startswith("draft-") for _, text in after["tabs"]))

                settings = QSettings(str(root / "data" / "settings.ini"), QSettings.IniFormat)
                settings.setValue("singleInstance", False)
                settings.sync()
                independent = launch("multiple", first, third.name)
                self.assertCountEqual([w["active"] for w in independent], [first.name, third.name])
                self.assertTrue(all(len(w["tabs"]) == 1 for w in independent))

                settings.setValue("singleInstance", True)
                settings.sync()
                self.assertEqual(launch("single", second), [])
                final = wait_for(lambda s: s["active"] == second.name)
                self.assertEqual(final["tabs"], after["tabs"])
                self.assertEqual(second.read_text(encoding="utf-8"), second.stem)
            finally:
                (root / "stop").touch()
                try:
                    owner.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    owner.kill()
                    owner.wait()
            self.assertEqual(owner.returncode, 0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--probe"]:
        del sys.argv[1]
        sys.exit(_probe())
    unittest.main()
