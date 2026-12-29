"""可选的 Windows 托盘和登录启动。导入模块不创建图标，也不写入注册表。"""

import ctypes as ct
import sys
from ctypes import wintypes as win
from pathlib import Path

from . import TITLE
from .drop import GA_ROOT, WM_NCDESTROY, _api

_RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
_ENTRY = "KurisuFileOrganizer"


def _command():
    interpreter = Path(sys.executable).with_name("pythonw.exe")
    script = Path(__file__).resolve().parents[1] / f"{TITLE.replace(' · ', ' - ')}.pyw"
    if not interpreter.is_file() or not script.is_file():
        raise OSError("找不到 pythonw.exe 或程序启动文件")
    command = f'"{interpreter}" "{script}" --background'
    if len(command.encode("utf-16-le")) > 518:
        raise OSError("登录启动命令过长，请将程序放在较短的路径下")
    return command


def startup_enabled() -> bool:
    """只识别本套程序注册的启动命令，不接管其他副本。"""
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN, 0, winreg.KEY_QUERY_VALUE) as key:
            return winreg.QueryValueEx(key, _ENTRY) == (_command(), winreg.REG_SZ)
    except OSError:
        return False


def set_startup(enabled: bool) -> None:
    """仅在用户明确切换登录启动时调用。仅修改当前用户的一个值。"""
    if sys.platform != "win32":
        raise OSError("仅 Windows 支持登录启动")
    import winreg
    command = _command()
    access = winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE
    open_key = winreg.CreateKeyEx if enabled else winreg.OpenKey
    try:
        handle = open_key(winreg.HKEY_CURRENT_USER, _RUN, 0, access)
    except FileNotFoundError:
        if enabled:
            raise
        return
    with handle as key:
        try:
            value = winreg.QueryValueEx(key, _ENTRY)
        except FileNotFoundError:
            if enabled:
                winreg.SetValueEx(key, _ENTRY, 0, winreg.REG_SZ, command)
            return
        if value != (command, winreg.REG_SZ):
            raise OSError("已有其他程序或副本使用此启动项，未更改")
        if not enabled:
            winreg.DeleteValue(key, _ENTRY)


class _Icon(ct.Structure):
    """NOTIFYICONDATAW，布局随原生指针宽度调整。"""
    _fields_ = [
        ("cbSize", win.DWORD), ("hWnd", win.HWND), ("uID", win.UINT),
        ("uFlags", win.UINT), ("uCallbackMessage", win.UINT), ("hIcon", win.HICON),
        ("szTip", win.WCHAR * 128), ("dwState", win.DWORD), ("dwStateMask", win.DWORD),
        ("szInfo", win.WCHAR * 256), ("uTimeout", win.UINT), ("szInfoTitle", win.WCHAR * 64),
        ("dwInfoFlags", win.DWORD), ("guidItem", ct.c_ubyte * 16), ("hBalloonIcon", win.HICON),
    ]


NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
WM_TRAY, ICON_ID = 0x8000 + 0x41, 0x4B41
WM_LBUTTONDBLCLK, WM_RBUTTONUP, NIN_BALLOONUSERCLICK = 0x203, 0x205, 0x405
_hooks = {}  # Windows 不持有 Python 对象引用，原生窗口销毁前不能释放回调。


def _clip(text, units):
    """按 UTF-16 码元数截断，避免截断代理对，并为终止符留位。"""
    return text.encode("utf-16-le")[:2*(units-1)].decode("utf-16-le", "ignore")


class _Native:
    def __init__(self):
        user, controls, shell = ct.WinDLL("user32"), ct.WinDLL("comctl32"), ct.WinDLL("shell32")
        args = (win.HWND, win.UINT, win.WPARAM, win.LPARAM)
        self.proc = ct.WINFUNCTYPE(ct.c_ssize_t, *args, ct.c_size_t, ct.c_size_t)
        self.attach = _api(controls, "SetWindowSubclass", win.BOOL, win.HWND,
                           self.proc, ct.c_size_t, ct.c_size_t)
        self.remove = _api(controls, "RemoveWindowSubclass", win.BOOL, win.HWND,
                           self.proc, ct.c_size_t)
        self.forward = _api(controls, "DefSubclassProc", ct.c_ssize_t, *args)
        self.root = _api(user, "GetAncestor", win.HWND, win.HWND, win.UINT)
        self.icon = _api(shell, "Shell_NotifyIconW", win.BOOL, win.DWORD, ct.POINTER(_Icon))
        register = _api(user, "RegisterWindowMessageW", win.UINT, win.LPCWSTR)
        self.restart = register("TaskbarCreated")
        load = _api(user, "LoadIconW", win.HICON, win.HINSTANCE, ct.c_void_p)
        self.image = load(None, 32512)  # Windows 共享的应用图标，无需自行销毁。
        self.create = _api(user, "CreatePopupMenu", win.HMENU)
        self.append = _api(user, "AppendMenuW", win.BOOL, win.HMENU, win.UINT,
                           ct.c_size_t, win.LPCWSTR)
        self.destroy = _api(user, "DestroyMenu", win.BOOL, win.HMENU)
        self.cursor = _api(user, "GetCursorPos", win.BOOL, ct.POINTER(win.POINT))
        self.foreground = _api(user, "SetForegroundWindow", win.BOOL, win.HWND)
        self.track = _api(user, "TrackPopupMenu", win.UINT, win.HMENU, win.UINT,
                          ct.c_int, ct.c_int, ct.c_int, win.HWND, ct.c_void_p)
        self.post = _api(user, "PostMessageW", win.BOOL, *args)

    def menu(self, hwnd, paused):
        point = win.POINT()
        menu = self.create()
        if not menu:
            return 0
        try:
            self.append(menu, 0, 1, "打开红莉栖助手")
            self.append(menu, 0, 2, "恢复自动整理" if paused else "暂停自动整理")
            self.append(menu, 0x800, 0, None)
            self.append(menu, 0, 3, "退出")
            if not self.cursor(ct.byref(point)):
                return 0
            self.foreground(hwnd)
            # TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON，避免与 Tk 菜单编号冲突。
            result = self.track(menu, 0x182, point.x, point.y, 0, hwnd, None)
            self.post(hwnd, 0, 0, 0)
            return result
        finally:
            self.destroy(menu)


class Tray:
    """所有入口和回调均在 Tk 主线程运行。关闭后忽略排队中的事件。"""

    def __init__(self, window, on_open, on_pause, on_quit):
        self.window = window
        self.actions = {1: on_open, 2: on_pause, 3: on_quit}
        self.paused = False
        self.hwnd = None

    def install(self) -> bool:
        if self.hwnd:
            return True
        if sys.platform != "win32":
            return False
        import tkinter as tk
        try:
            native = self.native = _Native()
            self.window.update_idletasks()
            hwnd = native.root(self.window.winfo_id(), GA_ROOT)
            if not hwnd or hwnd in _hooks or not native.image or not native.restart:
                return False
            self.callback = native.proc(self._dispatch)
            if not native.attach(hwnd, self.callback, ICON_ID, 0):
                return False
            self.hwnd = hwnd
            _hooks[hwnd] = self
            if self._add():
                return True
        except (OSError, AttributeError, tk.TclError):
            pass
        self.close()
        return False

    def _data(self, flags):
        data = _Icon(cbSize=ct.sizeof(_Icon), hWnd=self.hwnd, uID=ICON_ID, uFlags=flags)
        data.szTip = TITLE + ("（已暂停）" if self.paused else "")
        return data

    def _add(self):
        data = self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP)
        data.uCallbackMessage = WM_TRAY
        data.hIcon = self.native.image
        return bool(self.native.icon(NIM_ADD, ct.byref(data)))

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if self.hwnd:
            self.native.icon(NIM_MODIFY, ct.byref(self._data(NIF_TIP)))

    def notify(self, title: str, text: str) -> bool:
        if not self.hwnd:
            return False
        data = self._data(NIF_INFO)
        data.dwInfoFlags = 0x81  # 信息提示，尊重 Windows 的免打扰设置。
        data.szInfoTitle = _clip(title, 64)
        data.szInfo = _clip(text, 256)
        return bool(self.native.icon(NIM_MODIFY, ct.byref(data)))

    def _deliver(self, message):
        if not self.hwnd:
            return
        if message == self.native.restart:
            if self._add():
                return
            # 资源管理器重启后若不能恢复图标，不把用户困在隐藏窗口中。
            self.close()
            self.actions[1]()
            return
        if message == WM_RBUTTONUP:
            command = self.native.menu(self.hwnd, self.paused)
        else:
            command = 1
        if command in self.actions:
            self.actions[command]()

    def _dispatch(self, hwnd, message, wp, lp, key, data):
        if message == WM_NCDESTROY:
            self.close()
            _hooks.pop(hwnd, None)
        elif self.hwnd and message == WM_TRAY and wp == ICON_ID:
            if lp in (WM_LBUTTONDBLCLK, WM_RBUTTONUP, NIN_BALLOONUSERCLICK):
                self.window.after_idle(self._deliver, lp)
            return 0
        elif self.hwnd and message == self.native.restart:
            self.window.after_idle(self._deliver, message)
        return self.native.forward(hwnd, message, wp, lp)

    def close(self) -> None:
        if self.hwnd:
            hwnd, data = self.hwnd, self._data(0)
            self.hwnd = None
            self.native.icon(NIM_DELETE, ct.byref(data))
            if self.native.remove(hwnd, self.callback, ICON_ID):
                _hooks.pop(hwnd, None)
