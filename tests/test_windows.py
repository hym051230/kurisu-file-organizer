"""仅测试模拟的登录启动项与系统托盘，不创建真实图标和系统通知。"""

import ctypes as ct
import sys
import unittest
from ctypes import wintypes as win
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

from tidy_desktop import drop, windows

try:
    import tkinter as tk
except ImportError:
    tk = None


class StartupTests(unittest.TestCase):
    def test_unsupported_system(self):
        with patch.object(sys, "platform", "linux"):
            self.assertFalse(windows.startup_enabled())
            with self.assertRaises(OSError):
                windows.set_startup(True)
            tray = windows.Tray(None, None, None, None)
            self.assertFalse(tray.install())
            self.assertFalse(tray.notify("测试", "消息"))
            tray.close()

    def test_interpreter_and_script_are_quoted(self):
        with patch.object(Path, "is_file", return_value=True):
            cmd = windows._command()
            self.assertTrue(cmd.startswith('"'))
            self.assertIn('pythonw.exe" "', cmd)
            self.assertTrue(cmd.endswith('红莉栖助手 - 电脑文件整理工具.pyw" --background'))
        with patch.object(Path, "is_file", return_value=False), self.assertRaises(OSError):
            windows._command()

    def test_configure_own_entry_only(self):
        reg = MagicMock()
        reg.REG_SZ = 1
        reg.QueryValueEx.side_effect = FileNotFoundError()
        command = '"pythonw.exe" "sample.pyw" --background'
        with patch.object(sys, "platform", "win32"), patch.dict(sys.modules, winreg=reg), \
                patch.object(windows, "_command", return_value=command):
            self.assertFalse(windows.startup_enabled())
            reg.CreateKeyEx.assert_not_called()
            windows.set_startup(False)
            reg.DeleteValue.assert_not_called()
            windows.set_startup(True)
            self.assertEqual(reg.CreateKeyEx.call_args.args[:2], (reg.HKEY_CURRENT_USER, windows._RUN))
            reg.SetValueEx.assert_called_once_with(reg.CreateKeyEx().__enter__(),
                                                   windows._ENTRY, 0, reg.REG_SZ, command)
            reg.QueryValueEx.side_effect = None
            reg.QueryValueEx.return_value = (command, reg.REG_SZ)
            self.assertTrue(windows.startup_enabled())
            windows.set_startup(True)
            reg.SetValueEx.assert_called_once()
            windows.set_startup(False)
            reg.DeleteValue.assert_called_once_with(reg.OpenKey().__enter__(), windows._ENTRY)
            for foreign in (("other", 1), (command, 2)):
                reg.QueryValueEx.return_value = foreign
                self.assertFalse(windows.startup_enabled())
                for enabled in (False, True):
                    with self.assertRaises(OSError):
                        windows.set_startup(enabled)
            reg.SetValueEx.assert_called_once()
            reg.DeleteValue.assert_called_once()


@unittest.skipUnless(sys.platform == "win32" and tk, "需要 Windows 和 Tk")
class TrayTests(unittest.TestCase):
    def setUp(self):
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.window.withdraw()
        self.addCleanup(self.destroy)
        self.actions = [Mock(), Mock(), Mock()]
        self.tray = windows.Tray(self.window, *self.actions)
        self.native = windows._Native()
        self.records = []

        def capture(op, ref):
            # 同步复制参数，绝不把图标或通知发送给资源管理器。
            self.records.append((op, windows._Icon.from_buffer_copy(ref._obj)))
            return True

        self.native.icon = Mock(side_effect=capture)
        self.native.menu = Mock(return_value=0)
        stub = patch.object(windows, "_Native", return_value=self.native)
        stub.start()
        self.addCleanup(stub.stop)
        self.send = windows._api(ct.WinDLL("user32"), "SendMessageW", ct.c_ssize_t,
                                 win.HWND, win.UINT, win.WPARAM, win.LPARAM)

    def destroy(self):
        if self.window:
            self.window.update_idletasks()
            self.window.destroy()

    def test_subclass_works_alongside_drop_and_restarts(self):
        self.assertTrue(drop.install(self.window, Mock()))
        self.assertTrue(self.tray.install())
        self.assertTrue(self.tray.install())
        hwnd = self.tray.hwnd
        self.assertIn(hwnd, drop._hooks)
        self.assertEqual(len(self.records), 1)
        self.assertEqual(self.records[0][0], windows.NIM_ADD)
        self.assertEqual(self.records[0][1].cbSize, 976 if ct.sizeof(ct.c_void_p) == 8 else 956)
        self.tray.set_paused(True)
        self.assertIn("暂停", self.records[-1][1].szTip)
        self.send(hwnd, self.native.restart, 0, 0)
        self.window.update()
        self.assertEqual(self.records[-1][0], windows.NIM_ADD)
        self.assertIn("暂停", self.records[-1][1].szTip)
        self.assertTrue(self.tray.notify("红莉栖" * 50, "🌟" * 200))
        op, data = self.records[-1]
        self.assertEqual(op, windows.NIM_MODIFY)
        self.assertEqual(data.szInfo, "🌟" * 127)
        self.assertEqual(len(data.szInfoTitle), 63)
        self.window.destroy()
        self.window = None
        self.assertNotIn(hwnd, windows._hooks)
        self.assertNotIn(hwnd, drop._hooks)
        self.assertEqual(self.records[-1][0], windows.NIM_DELETE)

    def test_callbacks_deferred_and_close_cancels_pending(self):
        self.assertTrue(self.tray.install())
        hwnd = self.tray.hwnd
        for i, message in enumerate((windows.WM_LBUTTONDBLCLK, windows.WM_RBUTTONUP,
                                     windows.WM_RBUTTONUP)):
            self.native.menu.return_value = i+1
            self.send(hwnd, windows.WM_TRAY, windows.ICON_ID, message)
            self.actions[i].assert_not_called()
            self.window.update()
            self.actions[i].assert_called_once_with()
        self.send(hwnd, windows.WM_TRAY, windows.ICON_ID, windows.NIN_BALLOONUSERCLICK)
        self.tray.close()
        self.tray.close()
        self.window.update()
        self.actions[0].assert_called_once()
        self.assertNotIn(hwnd, windows._hooks)
        self.assertFalse(self.tray.notify("已退出", "不应发送"))

    def test_taskbar_failure_reopens_window(self):
        self.assertTrue(self.tray.install())
        hwnd = self.tray.hwnd
        self.native.icon.side_effect = None
        self.native.icon.return_value = False
        self.send(hwnd, self.native.restart, 0, 0)
        self.window.update()
        self.actions[0].assert_called_once()
        self.assertNotIn(hwnd, windows._hooks)
        self.assertFalse(self.tray.install())
        self.assertNotIn(hwnd, windows._hooks)

    def test_native_menu_without_displaying_it(self):
        api = MagicMock()
        api.track.return_value = 2
        self.assertEqual(type(self.native).menu(api, 42, True), 2)
        self.assertIn("恢复", api.append.call_args_list[1].args[-1])
        api.destroy.assert_called_once()
        api.post.assert_called_once_with(42, 0, 0, 0)
