"""使用隐藏的 Tk 窗口和临时样本验证桌面工作流。"""

import tempfile
import os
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
        self.callback_errors = []
        self.window.report_callback_exception = lambda _, exc, tb: self.callback_errors.append(exc)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        config = patch("tidy_desktop.art.config_dir", return_value=self.root / ".settings")
        config.start()
        self.addCleanup(config.stop)
        self.app = Organizer(self.window)
        self.addCleanup(self.app.close)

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

    def test_sort_and_theme_keep_the_same_file_checked(self, picker, dialogs):
        app = self.app
        one, two = self.root / "a.png", self.root / "b.pdf"
        one.write_bytes(b"x")
        two.write_bytes(b"longer")
        os.utime(one, (1700000000, 1700000000))
        app.open_folder(self.root)
        self.wait_idle()
        app.toggle("1")
        for key in ("大小", "修改时间"):
            app.sort(key)
            self.assertEqual(app.tree.get_children(), ("1", "0"))
        for theme in ("深色", "浅色"):
            app.theme_box.set(theme)
            app.change_theme()
            self.assertEqual(app.ui.dark, theme == "深色")
            self.assertEqual(app.checked, {0})
            self.assertEqual(app.tree.get_children(), ("1", "0"))
        app.apply()
        self.wait_idle()
        self.assertFalse(one.exists())
        self.assertTrue(two.exists())

    def test_history_selects_one_item(self, picker, dialogs):
        for name in ("a.png", "b.pdf"):
            (self.root / name).touch()
        app = self.app
        app.open_folder(self.root)
        self.wait_idle()
        app.apply()
        self.wait_idle()
        app.browse()
        self.wait_idle()
        history = app.history
        history.toggle("1")
        with patch("tidy_desktop.dialogs.messagebox.askokcancel", return_value=True):
            history.submit()
        self.wait_idle()
        self.assertTrue((self.root / "b.pdf").exists())
        self.assertTrue((self.root / "图片" / "a.png").exists())
        app.undo()
        self.wait_idle()
        self.assertTrue((self.root / "a.png").exists())

    def test_picture_is_stored_only_in_config(self, picker, dialogs):
        from tidy_desktop import art

        self.assertIsNone(self.app.photo)
        sample = self.root / "sample.png"
        tk.PhotoImage(master=self.window, width=8, height=10).write(str(sample), format="png")
        picker.askopenfilename.return_value = str(sample)
        self.app.change_photo()
        self.assertEqual(self.app.photo.height(), 10)
        local = art.config_dir() / "portrait.png"
        self.assertEqual(local.read_bytes(), sample.read_bytes())
        sample.write_bytes(b"invalid")
        self.app.change_photo()
        dialogs.showerror.assert_called_once()
        self.assertEqual(art.picture(self.window, local).height(), 10)

    def test_complete_error_list_and_chart(self, picker, dialogs):
        from tidy_desktop import dialogs as views
        (self.root / "demo.pdf").write_bytes(b"sample")
        self.app.open_folder(self.root)
        self.wait_idle()
        self.assertEqual(views.totals(self.app.plan.items), [("文档", [1, 6])])
        self.app.stats()
        self.window.grab_current().destroy()
        self.app.errors = tuple(f"Error {n}" for n in range(25))
        self.app.show_errors()
        view = self.window.grab_current()
        text = next(w for w in view.winfo_children() if isinstance(w, tk.Text))
        self.assertIn("Error 24", text.get("1.0", "end"))
        view.destroy()
