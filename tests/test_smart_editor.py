import unittest
from unittest.mock import patch

from tidy_desktop.profiles import Condition, Group, SmartRule

try:
    import tkinter as tk
except ImportError:
    tk = None
else:
    from tidy_desktop.smart_editor import (
        EXAMPLE, FIELDS, SmartEditor, describe, format_bytes, parse_bytes,
    )
    from tidy_desktop.widgets import Style


@unittest.skipIf(tk is None, "未安装 tkinter")
class SizeTests(unittest.TestCase):
    def test_exact_conversions(self):
        self.assertEqual(format_bytes(1572864), ("1.5", "MB"))
        for size in (0, 1023, 1024, 1536, 1572864, 1024**3 + 1, 2**63 - 1):
            self.assertEqual(parse_bytes(*format_bytes(size)), size)
        for invalid in ("", "-1", "1e9", "inf", "0.1"):
            with self.assertRaises(ValueError):
                parse_bytes(invalid, "KB")


@unittest.skipIf(tk is None, "未安装 tkinter")
class SmartEditorTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.root.grab_set()
        self.saved = []
        dialogs = patch("tidy_desktop.smart_editor.messagebox")
        self.dialogs = dialogs.start()
        self.addCleanup(dialogs.stop)

    def editor(self, rule=None):
        child = tk.Toplevel(self.root)
        child.withdraw()
        with patch.object(tk, "Toplevel", return_value=child):
            editor = SmartEditor(self.root, Style(self.root, False), self.saved.append, rule)
        self.root.update()
        self.assertIs(self.root.grab_current(), child)
        return editor

    def test_example_save_restores_parent_grab(self):
        editor = self.editor()
        editor.example()
        editor.save()
        self.assertEqual(self.saved, [EXAMPLE])
        self.assertIn("） 且 ", describe(EXAMPLE.when))
        self.assertIs(self.root.grab_current(), self.root)

    def test_edit_group_and_add_size_preserving_other_values(self):
        editor = self.editor(EXAMPLE)
        group, suffix = editor.tree.get_children(editor.root)
        editor._focus(group)
        editor.kind.current(0)
        editor.kind.event_generate("<<ComboboxSelected>>")
        editor.add()
        editor.kind.current(tuple(FIELDS).index("min_size"))
        editor.kind.event_generate("<<ComboboxSelected>>")
        editor.value.set("1.5")
        editor._focus(suffix)
        editor.value.set("PDF")
        self.root.update()
        editor.save()
        nested, extension = self.saved[0].when.children
        self.assertEqual(nested.mode, "all")
        self.assertEqual(nested.children[-1], Condition("min_size", "1572864"))
        self.assertEqual(extension, Condition("suffix", ".pdf"))

    def test_invalid_rule_stays_open_and_can_be_corrected(self):
        bad_date = Condition("before", "2026-02-30")
        editor = self.editor(SmartRule("归档", Group("all", (bad_date,))))
        editor.save()
        self.dialogs.showerror.assert_called_once()
        self.assertFalse(self.saved)
        editor._focus(editor.tree.get_children(editor.root)[0])
        editor.value.set("2026-02-28")
        editor.folder.set("../归档")
        editor.save()
        self.assertFalse(self.saved)
        editor.folder.set("归档/旧版")
        editor.save()
        self.assertEqual(self.saved[0].folder, "归档/旧版")

    def test_depth_limit_remove_and_cancel(self):
        editor = self.editor()
        for _ in range(6):
            editor.add(group=True)
        self.assertEqual(editor._depth(), 5)
        self.assertEqual(editor.group_button["state"], "disabled")
        editor.remove()
        self.assertEqual(editor._depth(), 4)
        editor.close()
        self.assertIs(self.root.grab_current(), self.root)
        self.assertFalse(self.saved)
