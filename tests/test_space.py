"""隐藏窗口中验证空间分析。模拟回收站仅在临时目录内移动测试副本。"""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch

from tidy_desktop import cleanup, windows

try:
    import tkinter as tk
    from tkinter import filedialog, messagebox
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "需要 Tk")
class SpaceTests(unittest.TestCase):
    def setUp(self):
        from tidy_desktop import gui, recycle_bin

        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        root = Path(sandbox.name).resolve()
        self.folder, self.holding = root / "收件箱", root / "模拟回收站"
        self.folder.mkdir()
        self.holding.mkdir()
        config = str(root / "settings")
        self.mock(patch.dict(os.environ, LOCALAPPDATA=config, XDG_CONFIG_HOME=config))
        self.mock(patch.object(gui, "system_dark", return_value=False))
        self.mock(patch.object(windows, "Tray"))
        self.mock(patch.object(windows, "startup_enabled", return_value=False))
        self.mock(patch.object(filedialog, "askdirectory", return_value=""))
        self.mock(patch.object(messagebox, "_show", return_value="cancel"))
        for name in ("showerror", "showwarning", "showinfo", "askyesno", "askokcancel"):
            self.mock(patch.object(messagebox, name, return_value=True))
        self.supported = self.mock(patch.object(recycle_bin, "supported", return_value=True))
        self.send = self.mock(patch.object(recycle_bin, "send", side_effect=self.hold))
        self.mock(patch.object(recycle_bin, "_submit", side_effect=AssertionError("禁止调用系统回收站")))
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.window.withdraw()
        self.errors = []
        self.window.report_callback_exception = lambda _, exc, tb: self.errors.append(exc)
        self.app = gui.Organizer(self.window)
        self.addCleanup(self.app.close)
        self.panel = None
        self.addCleanup(self.close_panel)

    def close_panel(self):
        if self.panel and self.panel.window.winfo_exists():
            self.settle()
            self.panel.close()
            self.settle()

    def mock(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def hold(self, path):
        self.assertEqual(path.parent, self.folder)
        self.assertTrue(path.is_file())
        path.rename(self.holding / path.name)
        return True

    def settle(self):
        deadline = time.monotonic() + 10
        while True:
            self.window.update()
            if self.errors:
                raise self.errors[0]
            if not self.app.busy and not (self.panel and self.panel.busy):
                return
            self.assertLess(time.monotonic(), deadline, "空间分析超时")
            time.sleep(.01)

    def open_panel(self):
        self.app.open_folder(self.folder)
        self.settle()
        self.app.show_space()
        self.panel = self.app.space
        self.settle()
        return self.panel

    def scan_copies(self):
        for name in ("一.pdf", "二.pdf", "三.pdf"):
            (self.folder / name).write_bytes(b"same content")
        panel = self.open_panel()
        panel.scan()
        self.settle()
        panel.select_tab("duplicates")
        self.assertEqual(len(panel.rows), 3)
        self.assertFalse(panel.selected)
        self.send.assert_not_called()
        return panel

    def test_scan_filters_sorting_and_selection_per_tab(self):
        (self.folder / "文档.txt").write_bytes(b"original")
        (self.folder / "文档 (1).txt").write_bytes(b"modified")
        (self.folder / "空目录").mkdir()
        nested = self.folder / "子目录"
        nested.mkdir()
        for size in (2, 3):
            (nested / f"{size}.bin").write_bytes(b"x" * (size * 1024**2))
        old = self.folder / "旧照片.jpg"
        old.write_bytes(b"old")
        age = time.time() - 100 * 86400
        os.utime(old, (age, age))
        panel = self.open_panel()
        panel.large.set("1")
        panel.days.set("90")
        panel.recursive.set(False)
        panel.scan()
        self.settle()
        self.assertEqual(panel.report.file_count, 3)
        panel.select_tab("similar")
        self.assertEqual(len(panel.rows), 2)
        panel.toggle(0)
        self.assertEqual(panel.selected, {panel.rows[0]})
        panel.select_tab("stale")
        self.assertFalse(panel.selected)
        self.assertEqual([e.path for e in panel.rows], [old])
        panel.select_tab("empty")
        self.assertEqual([e.path for e in panel.rows], [self.folder / "空目录"])
        panel.recursive.set(True)
        panel.scan()
        self.settle()
        self.assertEqual(panel.report.file_count, 5)
        panel.select_tab("large")
        self.assertEqual([e.path.name for e in panel.rows], ["3.bin", "2.bin"])
        self.send.assert_not_called()

    def test_selection_always_keeps_one_duplicate(self):
        panel = self.scan_copies()
        panel.toggle(0)
        panel.toggle(1)
        before = set(panel.selected)
        self.assertEqual(len(before), 2)
        panel.toggle(2)
        self.assertEqual(panel.selected, before)
        panel.toggle(0)
        panel.toggle(2)
        self.assertEqual(panel.selected, set(panel.rows[1:]))
        self.send.assert_not_called()

    def test_access_option_uses_most_recent_activity(self):
        now = time.time()
        old = now - 250 * 86400
        for name, access in (("recent.txt", now), ("older.txt", old)):
            path = self.folder / name
            path.write_bytes(name.encode())
            os.utime(path, (access, old))
        panel = self.open_panel()
        panel.time_basis.set("未访问")
        panel.scan()
        self.settle()
        panel.select_tab("stale")
        self.assertEqual([item.path.name for item in panel.rows], ["older.txt"])
        self.assertEqual(panel.tree.heading("修改时间", "text"), "最近活动时间")
        self.send.assert_not_called()

    def test_unsupported_system_keeps_scan_read_only(self):
        self.supported.return_value = False
        panel = self.scan_copies()
        panel.pick_copies()
        self.assertEqual(panel.submit["state"], "disabled")
        panel.review()
        self.assertIsNone(panel.pending)
        self.send.assert_not_called()

    def test_cancel_discards_results_and_can_retry(self):
        panel = self.open_panel()
        release = Event()
        scan = cleanup.scan

        def delayed(*args, **kwargs):
            release.wait(timeout=3)
            return scan(*args, **kwargs)

        with patch.object(cleanup, "scan", side_effect=delayed):
            panel.scan()
            panel.stop()
            release.set()
            self.settle()
        self.assertIsNone(panel.report)
        panel.scan()
        self.settle()
        self.assertEqual(panel.report.file_count, 0)
        self.send.assert_not_called()

    def test_review_cancel_then_confirm_and_recount(self):
        panel = self.scan_copies()
        panel.pick_copies()
        self.assertEqual(panel.selected, set(panel.rows[1:]))
        panel.review()
        self.send.assert_not_called()
        panel.cancel_review()
        self.settle()
        self.send.assert_not_called()
        self.assertEqual(len(list(self.folder.iterdir())), 3)
        panel.pick_copies()
        chosen = {item.path for item in panel.selected}
        panel.review()
        panel.confirm()
        self.settle()
        self.assertEqual({call.args[0] for call in self.send.call_args_list}, chosen)
        self.assertEqual(len(list(self.holding.iterdir())), 2)
        self.assertEqual(panel.report.file_count, 1)
        self.assertFalse(panel.report.duplicates)
        self.assertFalse(panel.report.reclaimable_bytes)
        self.assertFalse(panel.selected)
        panel.close()
        self.settle()
        self.assertEqual(len(self.app.plan.items), 1)

    def test_changed_candidate_after_review_is_not_recycled(self):
        panel = self.scan_copies()
        panel.toggle(1)
        candidate = panel.rows[1].path
        panel.review()
        candidate.write_bytes(b"changed since user reviewed the file")
        panel.confirm()
        self.settle()
        self.send.assert_not_called()
        self.assertEqual(candidate.read_bytes(), b"changed since user reviewed the file")

    def test_invalid_thresholds_cannot_start_scan(self):
        panel = self.open_panel()
        with patch.object(cleanup, "scan", wraps=cleanup.scan) as scan:
            for size, days in (("-1", "30"), ("large", "30"), ("1", "-1"), ("1", "two")):
                with self.subTest(size=size, days=days):
                    panel.large.set(size)
                    panel.days.set(days)
                    panel.scan()
                    self.settle()
                    scan.assert_not_called()
        self.send.assert_not_called()
