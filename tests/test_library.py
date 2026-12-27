"""端到端验证分类方案。图片和设置均重定向到本次测试的临时目录。"""

import os
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from tidy_desktop import profiles

try:
    import tkinter as tk
except ImportError:
    tk = None


@unittest.skipIf(tk is None, "需要 Tk")
class LibraryTests(unittest.TestCase):
    def setUp(self):
        from tidy_desktop.gui import Organizer

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.inbox = self.root / "测试"
        self.inbox.mkdir()
        self.config = self.root / "settings" / "profiles.json"
        for name, path in (("tidy_desktop.profiles.default_path", self.config),
                           ("tidy_desktop.art.config_dir", self.config.parent)):
            mocked = patch(name, return_value=path)
            mocked.start()
            self.addCleanup(mocked.stop)
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.window.withdraw()
        self.errors = []
        self.window.report_callback_exception = lambda _, e, tb: self.errors.append(e)
        self.app = Organizer(self.window)
        self.addCleanup(self.app.close)

    def settle(self):
        deadline = time.monotonic() + 10
        self.window.update()
        while self.app.busy:
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.01)
            self.window.update()
        if self.errors:
            raise self.errors[0]

    def test_create_nested_profile_preview_apply_undo(self):
        timestamp = datetime(2025, 2, 3).timestamp()
        for name in ("发票.pdf", "报销单.PDF", "发票.png", "报告.pdf", "草稿发票.pdf"):
            file = self.inbox / name
            file.write_bytes(b"fixture")
            os.utime(file, (timestamp, timestamp))
        app = self.app
        app.open_folder(self.inbox)
        self.settle()
        self.assertEqual(len(app.plan.items), 5)
        app.show_rules()
        editor = app.library.new()
        editor.name.set("项目 A")
        editor.archive.current(3)
        editor.files.insert("end", "草稿*")
        nested = editor.panels["smart"].edit()
        with patch("tkinter.messagebox.askokcancel", return_value=True):
            nested.example()
        nested.folder.set("项目/财务/票据")
        nested.save()
        editor.save()
        self.assertTrue(self.config.is_file())
        app.library.use()
        self.settle()
        self.assertEqual(app.profile, profiles.find("项目 A"))
        dest = self.inbox / "项目/财务/票据/2025/02"
        self.assertFalse(dest.exists())
        self.assertEqual({i.target for i in app.plan.items}, {dest/"发票.pdf", dest/"报销单.PDF"})
        self.assertEqual(set(app.categories), {"项目/财务/票据/2025/02"})
        self.assertFalse(app.progress.winfo_manager())
        with patch("tidy_desktop.gui.messagebox.showinfo") as note:
            app.explain("0")
            text = note.call_args.args[1]
            self.assertIn(" 或 ", text)
            self.assertIn(" 且 ", text)
            self.assertIn("项目/财务/票据/2025/02", text)
        self.assertFalse(dest.exists())
        with patch("tidy_desktop.gui.messagebox") as boxes:
            app.apply()
            self.settle()
            self.assertTrue((dest / "发票.pdf").exists())
            self.assertEqual(len(app.plan.items), 0)
            app.undo()
            self.settle()
            boxes.showwarning.assert_not_called()
        self.assertEqual((self.inbox / "发票.pdf").read_bytes(), b"fixture")
        self.assertEqual(len(app.plan.items), 2)

    def test_switch_copy_rename_and_delete(self):
        app = self.app
        app.show_rules()
        library = app.library
        library.select(profiles.PRESETS[2])
        editor = library.copy()
        editor.name.set("新方案")
        editor.save()
        self.assertEqual(library.selected.name, "新方案")
        editor = library.edit()
        editor.name.set("票据存档")
        editor.save()
        library.use()
        self.assertEqual(app.profile.name, "票据存档")
        app.profile_box.current(1)
        app.switch_profile()
        self.assertEqual(app.profile.name, "年月归档")
        app.show_rules()
        app.library.select(profiles.find("票据存档"))
        with patch("tidy_desktop.library.messagebox.askyesno", return_value=True):
            app.library.remove()
        app.library.close()
        self.assertEqual(profiles.available(), profiles.PRESETS)
        self.assertEqual(app.profile, profiles.PRESETS[1])

    def test_protect_reserved_names_and_concurrent_changes(self):
        self.app.show_rules()
        library = self.app.library
        with self.assertRaises(ValueError):
            library.persist(profiles.PRESETS[0])
        self.assertFalse(self.config.exists())
        other = profiles.Profile("另一窗口", {"图片": (".png",)})
        profiles.save_profiles(self.config, [other])
        with self.assertRaises(ValueError):
            library.persist(profiles.Profile("本窗口", {"文档": (".pdf",)}))
        self.assertEqual(profiles.load_profiles(self.config), (other,))
        library.close()

    def test_invalid_config_is_not_overwritten(self):
        self.config.parent.mkdir()
        self.config.write_bytes(b"not JSON")
        with patch("tidy_desktop.gui.messagebox") as messages:
            self.app.show_rules()
            messages.showerror.assert_called_once()
        self.assertEqual(self.config.read_bytes(), b"not JSON")
