"""通过 Windows 消息接收单个文件夹。其他平台保留文件夹选择器。"""

import ctypes as ct
import sys
from ctypes import wintypes as win
from pathlib import Path
from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    import tkinter as tk

WM_DROPFILES = 0x0233
WM_NCDESTROY = 0x0082
GA_ROOT = 2
_hooks = {}  # 原生窗口销毁前，必须保留 Python 回调的强引用。


def _api(library, name, result, *params):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = params
    return function


def _single_path(query, handle):
    if query(handle, 0xFFFFFFFF, None, 0) != 1:
        return None
    length = query(handle, 0, None, 0)
    if not 0 < length <= 32767:
        return None
    buf = ct.create_unicode_buffer(length + 1)
    if query(handle, 0, buf, len(buf)) != length:
        return None
    path = Path(buf.value)
    return path if path.is_absolute() else None


def install(window: "tk.Tk", callback: Callable[[Path], None]) -> bool:
    """拖入一个目录后在 Tk 主线程空闲时调用 callback，不执行文件操作。"""
    if sys.platform != "win32":
        return False
    import tkinter as tk

    try:
        shell, controls = ct.WinDLL("shell32"), ct.WinDLL("comctl32")
        get_root = _api(ct.WinDLL("user32"), "GetAncestor", win.HWND, win.HWND, win.UINT)
        accept = _api(shell, "DragAcceptFiles", None, win.HWND, win.BOOL)
        query = _api(shell, "DragQueryFileW", win.UINT, win.HANDLE, win.UINT,
                     win.LPWSTR, win.UINT)
        finish = _api(shell, "DragFinish", None, win.HANDLE)
        args = (win.HWND, win.UINT, win.WPARAM, win.LPARAM)
        proc_type = ct.WINFUNCTYPE(ct.c_ssize_t, *args, ct.c_size_t, ct.c_size_t)
        attach = _api(controls, "SetWindowSubclass", win.BOOL, win.HWND, proc_type,
                      ct.c_size_t, ct.c_size_t)
        remove = _api(controls, "RemoveWindowSubclass", win.BOOL, win.HWND,
                      proc_type, ct.c_size_t)
        forward = _api(controls, "DefSubclassProc", ct.c_ssize_t, *args)
        window.update_idletasks()
        # Tk 的客户区与外层窗口句柄不同。注册外层以覆盖所有子控件。
        hwnd = get_root(window.winfo_id(), GA_ROOT)
    except (AttributeError, OSError, tk.TclError):
        return False
    if not hwnd or hwnd in _hooks:
        return False

    def deliver(path):
        try:
            if not path.is_dir():
                return
        except (OSError, ValueError):
            return
        callback(path)

    @proc_type
    def dispatch(handle, message, wp, lp, key, data):
        if message == WM_DROPFILES:
            if wp:
                try:
                    path = _single_path(query, wp)
                    if path is not None:
                        window.after_idle(deliver, path)
                except (OSError, ValueError, tk.TclError):
                    pass
                finally:
                    finish(wp)
            return 0
        if message == WM_NCDESTROY:
            accept(handle, False)
            remove(handle, dispatch, key)
            _hooks.pop(handle, None)
        return forward(handle, message, wp, lp)

    if not attach(hwnd, dispatch, 1, 0):
        return False
    _hooks[hwnd] = dispatch
    accept(hwnd, True)
    return True
