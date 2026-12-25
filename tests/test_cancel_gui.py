import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

import buildanywhere as ba
try:
    import tkinter as tk
    import gui
except ImportError:
    tk = gui = None


class CancellationTests(unittest.TestCase):
    def test_running_command_can_be_cancelled(self):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            cancel = threading.Event()
            timer = threading.Timer(0.3, cancel.set)
            timer.start()
            try:
                before = time.monotonic()
                r = ba.run_command([sys.executable, '-c', 'import time; time.sleep(20)'],
                                   base, dict(os.environ), 30, base/'out.log', cancel)
                self.assertEqual(r['status'], 'cancelled')
                self.assertLess(time.monotonic()-before, 10)
            finally:
                timer.cancel()
                timer.join()

    def test_cancel_before_suite_never_runs(self):
        with tempfile.TemporaryDirectory() as name:
            source = Path(name)
            cancel = threading.Event()
            cancel.set()
            results = ba.run_suite(source, [sys.executable, '-c', 'raise SystemExit(4)'], list(ba.SCENARIOS),
                                   set(), 10, 1024, None, [], False, cancel)
            self.assertFalse(results['all_passed'])
            self.assertTrue(all(r['status']=='cancelled' for r in results['results']))


@unittest.skipIf(gui is None, 'Tk package not installed')
class GuiInputTests(unittest.TestCase):
    def test_arguments_keep_spaces(self):
        self.assertEqual(gui.command_from_fields('C:/Program Files/python.exe', '-c\nprint("a b")\n'),
                         ['C:/Program Files/python.exe','-c','print("a b")'])
        with self.assertRaises(ValueError):
            gui.command_from_fields('', 'x')

    def test_timeout_validation(self):
        self.assertEqual(gui.positive_number('2.5', 10), 2.5)
        for value in ('0','-1','nan','inf','11'):
            with self.assertRaises(ValueError):
                gui.positive_number(value, 10)

    def test_native_gui_actual_execution_when_display_available(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f'No native display: {exc}')
        try:
            with tempfile.TemporaryDirectory() as name:
                app = gui.App(root)
                app.project.set(name)
                app.program.set(sys.executable)
                app.args.delete('1.0','end')
                app.args.insert('1.0','-c\nprint("gui success")')
                app.trust.set(True)
                app.start()  # actual UI action callback
                deadline = time.monotonic()+15
                while time.monotonic()<deadline and app.report is None:
                    root.update()
                    time.sleep(.02)
                self.assertIsNotNone(app.report)
                self.assertTrue(app.report['all_passed'])
                self.assertEqual(len(app.tree.get_children()), 4)
                self.assertIn('gui success', app.output.get('1.0','end'))
                if app.worker:
                    app.worker.join(2)
        finally:
            root.destroy()


if __name__ == '__main__':
    unittest.main()
