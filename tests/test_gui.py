"""使用隐藏的 Tk 窗口和临时样本验证桌面工作流。"""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import tkinter as tk
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "未安装 tkinter")
@patch("tidy_desktop.gui.messagebox")
@patch("tidy_desktop.gui.filedialog")
class OrganizerTests(unittest.TestCase):
    def setUp(self):
        from tidy_desktop.gui import Organizer

        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无法启动 Tk 窗口 {exc}")
        self.window.withdraw()
        self.addCleanup(self.window.destroy)
        self.callback_errors = []
        self.window.report_callback_exception = lambda _, exc, tb: self.callback_errors.append(exc)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.app = Organizer(self.window)
        self.addCleanup(self.app.worker.shutdown)

    def wait_idle(self):
        deadline = time.monotonic() + 8
        while self.app.busy:
            self.window.update()
            if self.callback_errors:
                raise self.callback_errors[0]
            self.assertLess(time.monotonic(), deadline, "界面操作超时")
            time.sleep(0.01)

    def test_select_cancel_apply_then_undo(self, picker, dialogs):
        first, second = self.root / "a.png", self.root / "b.txt"
        first.write_bytes(b"sample")
        second.touch()
        picker.askdirectory.side_effect = ["", str(self.root)]
        app = self.app
        app.choose()
        self.assertIsNone(app.folder)
        app.choose()
        self.wait_idle()
        self.assertEqual(len(app.tree.get_children()), 2)
        app.select_button.invoke()
        self.assertEqual(app.apply_button["state"], "disabled")
        app.toggle("0")
        self.assertEqual(app.checked, {0})

        dialogs.askokcancel.side_effect = [False, True, True]
        app.apply_button.invoke()
        self.wait_idle()
        self.assertCountEqual(self.root.iterdir(), [first, second])
        app.apply_button.invoke()
        self.wait_idle()
        self.assertFalse(first.exists())
        self.assertTrue(second.exists())
        self.assertEqual((self.root / "图片" / first.name).read_bytes(), b"sample")
        self.assertEqual(len(app.tree.get_children()), 1)
        app.undo_button.invoke()
        self.wait_idle()
        self.assertEqual(first.read_bytes(), b"sample")
        self.assertEqual(len(app.tree.get_children()), 2)
        dialogs.showerror.assert_not_called()
        dialogs.showwarning.assert_not_called()

    def test_failed_preview_allows_retry(self, picker, dialogs):
        picker.askdirectory.side_effect = [str(self.root / "missing"), str(self.root)]
        self.app.choose()
        self.wait_idle()
        dialogs.showerror.assert_called_once()
        self.assertEqual(self.app.apply_button["state"], "disabled")
        self.app.change.invoke()
        self.wait_idle()
        self.assertEqual(self.app.plan.items, ())
        self.assertEqual(self.app.apply_button["state"], "disabled")
