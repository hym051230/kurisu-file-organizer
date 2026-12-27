"""仅向本测试创建的隐藏 Tk 窗口发送合成的 WM_DROPFILES 消息。"""

import ctypes as ct
import struct
import sys
import tempfile
import unittest
from ctypes import wintypes as win
from pathlib import Path
from unittest.mock import Mock, patch

from tidy_desktop import drop

try:
    import tkinter as tk
except ImportError:
    tk = None


class DropTests(unittest.TestCase):
    def test_no_platform_support(self):
        with patch.object(sys, "platform", "linux"):
            self.assertFalse(drop.install(None, Mock()))

    def test_invalid_length_or_incomplete_read(self):
        for replies in ([0], [2], [1, 0], [1, 32768], [1, 10, 9]):
            with self.subTest(replies=replies):
                self.assertIsNone(drop._single_path(Mock(side_effect=replies), 1))

    @unittest.skipUnless(sys.platform == "win32" and tk, "需要 Windows 和 Tk")
    def test_shell_drop_and_cleanup(self):
        try:
            window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        window.withdraw()
        child = tk.Button(window)
        child.pack()
        received = []
        try:
            self.assertTrue(drop.install(window, received.append))
            user = ct.WinDLL("user32")
            get_root = drop._api(user, "GetAncestor", win.HWND, win.HWND, win.UINT)
            get_style = drop._api(user, "GetWindowLongW", win.LONG, win.HWND, ct.c_int)
            hwnd = get_root(child.winfo_id(), drop.GA_ROOT)
            self.assertIn(hwnd, drop._hooks)
            self.assertTrue(get_style(hwnd, -20) & 0x10)  # WS_EX_ACCEPTFILES
            with tempfile.TemporaryDirectory() as temp:
                folder = Path(temp) / "整理 样本 📁"
                folder.mkdir()
                sample = folder / "sample.pdf"
                sample.touch()
                for paths in [(), (sample,), (folder, sample), (folder / "missing",)]:
                    self.send_drop(hwnd, *paths)
                window.update()
                self.assertEqual(received, [])
                self.send_drop(hwnd, folder)
                self.assertEqual(received, [])
                window.update()
                self.assertEqual(received, [folder])
                self.assertTrue(sample.exists())
        finally:
            window.destroy()
        self.assertNotIn(hwnd, drop._hooks)

    def send_drop(self, hwnd, *paths):
        # DROPFILES 结构体后紧跟以双 NUL 结尾的 UTF-16 路径列表。
        names = "\0".join(map(str, paths)) + "\0\0"
        payload = struct.pack("<IiiII", 20, 4, 4, 0, 1) + names.encode("utf-16-le")
        kernel = ct.WinDLL("kernel32")
        alloc = drop._api(kernel, "GlobalAlloc", win.HANDLE, win.UINT, ct.c_size_t)
        lock = drop._api(kernel, "GlobalLock", ct.c_void_p, win.HANDLE)
        unlock = drop._api(kernel, "GlobalUnlock", win.BOOL, win.HANDLE)
        free = drop._api(kernel, "GlobalFree", win.HANDLE, win.HANDLE)
        send = drop._api(ct.WinDLL("user32"), "SendMessageW", ct.c_ssize_t,
                         win.HWND, win.UINT, win.WPARAM, win.LPARAM)
        handle = alloc(0x42, len(payload))
        self.assertTrue(handle)
        address = lock(handle)
        if not address:
            free(handle)
            self.fail("无法写入拖放测试数据")
        ct.memmove(address, payload, len(payload))
        unlock(handle)
        send(hwnd, drop.WM_DROPFILES, handle, 0)  # 接收端调用 DragFinish 释放内存。
