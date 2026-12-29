"""在隐藏的整理界面中测试任务管理，系统集成全部由模拟对象代替。"""

from concurrent.futures import wait
from datetime import datetime, timedelta
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from tidy_desktop import automation, files, windows

try:
    import tkinter as tk
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "需要 Tk")
class BackgroundTests(unittest.TestCase):
    def setUp(self):
        from tidy_desktop import gui, tasks

        sandbox = TemporaryDirectory()
        self.addCleanup(sandbox.cleanup)
        self.folder = Path(sandbox.name) / "收件箱"
        self.folder.mkdir()
        config = str(self.folder.parent / "settings")
        self.mock(patch.dict(os.environ, LOCALAPPDATA=config, XDG_CONFIG_HOME=config))
        self.mock(patch.object(gui, "system_dark", return_value=False))
        self.tray = self.mock(patch.object(windows, "Tray")).return_value
        self.tray.install.return_value = True
        self.startup = self.mock(patch.object(windows, "startup_enabled", return_value=False))
        self.set_startup = self.mock(patch.object(windows, "set_startup"))
        self.messages = self.mock(patch.object(tasks, "messagebox"))
        self.mock(patch.object(gui, "messagebox"))
        self.mock(patch.object(tasks, "filedialog"))
        self.notice = self.mock(patch("tidy_desktop.background.messagebox"))
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.window.withdraw()
        self.app = gui.Organizer(self.window)
        self.addCleanup(self.app.close)
        self.rt = self.app.runtime
        self.cancel_timer()

    def mock(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def cancel_timer(self):
        if self.rt.timer:
            self.window.after_cancel(self.rt.timer)
            self.rt.timer = None

    def tick(self, seconds):
        """明确推进两次 poll，分别提交任务和读取执行结果，不等待实际日期或轮询间隔。"""
        with patch("tidy_desktop.background.datetime") as clock:
            clock.now.return_value = datetime(2026, 2, 2, 10) + timedelta(seconds=seconds)
            self.rt.poll()
            self.cancel_timer()
            if self.rt.future:
                _, unfinished = wait([self.rt.future], timeout=10)
                self.assertFalse(unfinished)
                self.rt.poll()
                self.cancel_timer()

    def test_task_opt_in_pause_edit_and_remove(self):
        sample = self.folder / "原有文件.pdf"
        sample.touch()
        self.app.show_tasks()
        panel = self.app.task_panel
        editor = panel.new()
        editor.path.set(str(self.folder))
        self.assertFalse(editor.enabled.get())
        editor.save()
        self.assertFalse(automation.load_tasks()[0].enabled)
        self.messages.askokcancel.assert_not_called()
        self.tray.install.assert_not_called()
        self.messages.askokcancel.return_value = False
        panel.toggle_selected()
        self.assertEqual(self.rt.count, 0)
        self.assertFalse(automation.load_tasks()[0].enabled)
        self.messages.askokcancel.return_value = True
        panel.toggle_selected()
        self.assertEqual(self.rt.count, 1)
        self.assertTrue(automation.load_tasks()[0].enabled)
        panel.toggle()
        self.assertTrue(self.rt.paused)
        self.tray.set_paused.assert_called_with(True)
        panel.toggle()
        self.assertFalse(self.rt.paused)
        self.tray.set_paused.assert_called_with(False)
        editor = panel.edit_selected()
        editor.mode.current(2)
        editor.sync()
        editor.hour.set("17")
        editor.minute.set("35")
        editor.day.current(4)
        editor.save()
        task, = automation.load_tasks()
        self.assertEqual((task.mode, task.weekday, task.hour, task.minute), ("weekly", 4, 17, 35))
        self.messages.askyesno.return_value = False
        panel.delete_selected()
        self.assertEqual(self.rt.count, 1)
        self.messages.askyesno.return_value = True
        panel.delete_selected()
        self.assertEqual(automation.load_tasks(), ())
        self.assertIsNone(self.rt.lease)
        self.assertTrue(sample.exists())
        self.set_startup.assert_not_called()
        self.messages.showerror.assert_not_called()
        panel.window.destroy()

    def test_startup_changes_only_after_confirmation(self):
        self.app.show_tasks()
        panel = self.app.task_panel
        self.messages.askyesno.return_value = False
        panel.switch_startup()
        self.set_startup.assert_not_called()
        self.messages.askyesno.return_value = True
        panel.switch_startup()
        self.set_startup.assert_called_once_with(True)
        self.startup.return_value = True
        panel.switch_startup()
        self.set_startup.assert_called_with(False)
        self.set_startup.side_effect = OSError("denied")
        panel.switch_startup()
        self.messages.showerror.assert_called_once()
        panel.window.destroy()

    def test_lease_failure_does_not_change_settings_or_start_worker(self):
        task = automation.Task(self.folder, enabled=True)
        automation.save_tasks((task,))
        with automation.task_lease(), patch.object(self.rt, "show") as show:
            self.rt.start(minimized=True)
            self.cancel_timer()
            show.assert_called_once()
            self.assertTrue(self.rt.problem)
            self.assertIsNone(self.rt.lease)
            with self.assertRaises(OSError):
                self.rt.replace(())
            self.tick(0)
            self.assertIsNone(self.rt.future)
            self.tray.install.assert_not_called()
            self.assertEqual(automation.load_tasks(), (task,))

    def test_unavailable_tray_keeps_window_reachable(self):
        self.tray.install.return_value = False
        with patch.object(self.rt, "show") as show, patch.object(self.window, "withdraw") as hide:
            self.rt.start(minimized=True)
            self.cancel_timer()
            show.assert_called_once()
            self.rt.hide()
            hide.assert_not_called()
            self.notice.showwarning.assert_called_once()
        self.assertFalse(files.config_dir().exists())

    def test_native_combobox_popup_does_not_stop_polling(self):
        self.rt.replace([automation.Task(self.folder, enabled=True)])
        with patch.object(self.window, "grab_current", side_effect=KeyError("popdown")):
            self.rt.poll()
            self.assertIsNone(self.rt.future)
            self.assertTrue(self.rt.timer)
            self.cancel_timer()
        self.tick(0)
        self.assertTrue(self.rt.engine.samples)

    def test_stale_changes_do_not_overwrite_another_instance(self):
        other = automation.Task(self.folder, mode="daily")
        automation.save_tasks((other,))
        with self.assertRaises(ValueError):
            self.rt.replace([automation.Task(self.folder, enabled=True)])
        self.assertEqual(automation.load_tasks(), (other,))
        self.assertIsNone(self.rt.lease)
        self.assertEqual(self.rt.tasks, ())

    def test_editing_suspends_checks_but_viewing_tasks_does_not(self):
        self.rt.replace([automation.Task(self.folder, enabled=True)])
        self.app.show_tasks()
        panel = self.app.task_panel
        with patch.object(self.rt.engine, "tick", return_value=()) as run:
            editor = panel.edit_selected()
            self.tick(0)
            run.assert_not_called()
            editor.close()
            self.tick(5)
            run.assert_called_once()
        panel.window.destroy()

    def test_watch_task_only_moves_after_resume_and_stability(self):
        self.rt.replace([automation.Task(self.folder, enabled=True)])
        self.tick(0)
        sample = self.folder / "测试样本.pdf"
        sample.write_bytes(b"sample")
        self.tick(3)
        self.rt.toggle()
        self.tick(50)
        self.assertTrue(sample.exists())
        self.rt.toggle()
        self.tick(51)
        self.tick(85)
        self.assertFalse(sample.exists())
        self.assertEqual((self.folder / "文档" / sample.name).read_bytes(), b"sample")
        self.assertEqual(self.rt.log[0][1].moved, 1)
        self.tray.notify.assert_called_once()
        message = " ".join(self.tray.notify.call_args.args)
        self.assertNotIn(sample.name, message)
        self.assertNotIn(str(self.folder), message)

    def test_engine_exception_stops_polling_without_leaking_paths(self):
        self.rt.replace([automation.Task(self.folder, enabled=True)])
        sample = "example.pdf"
        with patch.object(self.rt.engine, "tick", side_effect=OSError(sample)) as run:
            self.tick(0)
            self.assertTrue(self.rt.problem)
            self.tick(10)
            run.assert_called_once()
        self.tray.notify.assert_called_once()
        self.assertNotIn(sample, str(self.tray.notify.call_args))
