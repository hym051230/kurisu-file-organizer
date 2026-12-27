"""只用隐藏的 Tk 窗口测试方案编辑，不读取用户设置。"""

import unittest
from unittest.mock import Mock, patch

try:
    import tkinter as tk
except ImportError:
    tk = None

from tidy_desktop.profiles import Profile


@unittest.skipIf(tk is None, "未安装 tkinter")
class ProfileEditorTests(unittest.TestCase):
    def setUp(self):
        from tidy_desktop.editor import ProfileEditor
        from tidy_desktop.widgets import Style

        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"无法打开 Tk 窗口 {exc}")
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        dialogs = patch("tidy_desktop.editor.messagebox")
        self.dialogs = dialogs.start()
        self.addCleanup(dialogs.stop)
        self.errors = []
        self.root.report_callback_exception = lambda _, exc, tb: self.errors.append(exc)
        self.root.grab_set()
        self.initial = Profile("资料", {"文档": (".pdf", ".doc")})
        self.save = Mock(return_value=True)
        self.editor = ProfileEditor(self.root, Style(self.root, False), self.initial, self.save)
        self.editor.window.withdraw()
        self.root.update()

    def tearDown(self):
        self.assertEqual(self.errors, [])

    def add(self, key, folder, value):
        modal = self.editor.panels[key].edit()
        modal.window.withdraw()
        modal.folder.set(folder)
        modal.value.set(value)
        modal.save()
        self.root.update()
        return modal

    def test_extension_edits_are_isolated_and_validated(self):
        panel = self.editor.panels["rules"]
        self.add("rules", "图片", "JPG，png .GIF")
        self.assertEqual(panel.rows[-1], ("图片", (".jpg", ".png", ".gif")))
        invalid = self.add("rules", "冲突", "PDF")
        self.dialogs.showerror.assert_called_once()
        self.assertTrue(invalid.window.winfo_exists())
        self.assertEqual(len(panel.rows), 2)
        invalid.cancel()
        self.assertEqual(self.root.grab_current(), self.editor.window)
        update = panel.edit_selected()
        update.window.withdraw()
        update.folder.set("照片")
        update.value.set("jpg")
        update.save()
        self.assertEqual(panel.rows[1], ("照片", (".jpg",)))
        panel.remove()
        self.assertEqual(panel.rows, list(self.initial.rules.items()))
        self.save.assert_not_called()

    def test_keyword_order_size_units_and_exclusions(self):
        self.add("keywords", "书籍", "书")
        self.add("keywords", "账单", "发票")
        self.editor.panels["keywords"].move(-1)
        self.add("sizes", "中", "1.5")
        self.add("sizes", "大", "10")
        modal = self.editor.panels["sizes"].edit_selected()
        modal.window.withdraw()
        self.assertEqual((modal.value.get(), modal.unit.get()), ("10", "MB"))
        modal.unit.set("GB")
        modal.save()
        self.editor.name.set("  自定义  ")
        self.editor.archive.current(3)
        self.editor.files.insert("1.0", "*.dat\n\nIMG_*.JPG")
        self.editor.folders.insert("1.0", "留存\n特殊")
        self.editor.save()
        self.save.assert_called_once_with(Profile(
            "自定义", self.initial.rules, (("发票", "账单"), ("书", "书籍")),
            ((10 * 1024**3, "大"), (1572864, "中")), "year_month",
            ("*.dat", "IMG_*.JPG"), ("留存", "特殊"),
        ))
        self.assertFalse(self.editor.window.winfo_exists())
        self.assertEqual(self.root.grab_current(), self.root)

    def test_nested_rules_add_edit_and_reorder(self):
        panel = self.editor.panels["smart"]
        for folder in ("发票", "工作/发票"):
            modal = panel.edit()
            modal.window.withdraw()
            modal.example()
            modal.folder.set(folder)
            modal.save()
        panel.move(-1)
        change = panel.edit_selected()
        change.window.withdraw()
        self.assertEqual(change.folder.get(), "工作/发票")
        change.folder.set("改名")
        change.save()
        self.editor.save()
        profile = self.save.call_args.args[0]
        self.assertEqual([rule.folder for rule in profile.smart], ["改名", "发票"])
        self.assertEqual(profile.smart[0].when.children[0].mode, "any")

    def test_validation_and_callback_control_dismissal(self):
        self.editor.name.set("")
        self.editor.save()
        self.dialogs.showerror.assert_called_once()
        self.save.assert_not_called()
        self.editor.name.set("新方案")
        self.save.side_effect = [False, OSError("保存失败"), True]
        self.editor.save()
        self.assertTrue(self.editor.window.winfo_exists())
        self.editor.save()
        self.assertEqual(self.dialogs.showerror.call_count, 2)
        self.assertTrue(self.editor.window.winfo_exists())
        self.editor.save()
        self.assertFalse(self.editor.window.winfo_exists())

    def test_discard_requires_confirmation_only_for_edits(self):
        self.editor.name.set("修改过")
        self.dialogs.askyesno.return_value = False
        self.editor.cancel()
        self.assertTrue(self.editor.window.winfo_exists())
        self.editor.name.set(self.initial.name)
        self.editor.cancel()
        self.dialogs.askyesno.assert_called_once()
        self.save.assert_not_called()
        self.assertFalse(self.editor.window.winfo_exists())
