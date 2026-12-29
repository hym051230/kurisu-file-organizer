"""Windows 回收站适配器。仅允许本地固定磁盘上的显式回收操作。"""

import ctypes as c
import os
from pathlib import Path
import stat
import sys
from uuid import UUID

from .files import eligible, require_directory, stamp_of

_PTR, _DWORD, _HR = c.c_void_p, c.c_uint32, c.c_int32
_IUNKNOWN = UUID("00000000-0000-0000-c000-000000000046").bytes_le
_ISINK = UUID("04b0f1a7-9490-44bc-96e1-4296a31252e2").bytes_le
_OPERATION = UUID("3ad05575-8857-4850-9277-11b85bdb8e09").bytes_le
_IOPERATION = UUID("947aab5f-0a5c-4c13-b4d6-4bf7836fc9f8").bytes_le
_ITEM = UUID("43826d1e-e718-42ee-bc55-a1e261c37bfe").bytes_le

# FOFX_RECYCLEONDELETE | FOFX_ADDUNDORECORD | FOFX_EARLYFAILURE
# FOF_NOERRORUI | FOF_NO_CONNECTED_ELEMENTS | FOF_WANTNUKEWARNING | FOF_SILENT
_FLAGS = 0x80000 | 0x20000000 | 0x100000 | 0x400 | 0x2000 | 0x4000 | 4
_RECYCLE = 0x80  # TSF_DELETE_RECYCLE_IF_POSSIBLE
_ABORT = -2147467260  # E_ABORT


def supported():
    return sys.platform == "win32" and sys.getwindowsversion()[:2] >= (6, 2)


def _checked(hr):
    if hr < 0:
        raise OSError(f"Windows 未完成回收操作（0x{hr & 0xffffffff:08X}）")


def _method(obj, slot, *types):
    # IUnknown 及 IFileOperation 的 COM 虚表。每个方法的第一个参数为 this。
    table = c.cast(obj, c.POINTER(c.POINTER(_PTR))).contents
    return c.WINFUNCTYPE(_HR, _PTR, *types)(table[slot])


def _stamp(path):
    if not path.is_absolute() or not path.name or path.drive.startswith("\\") or ".." in path.parts:
        raise ValueError("只支持本机绝对路径")
    for parent in reversed(path.parents):
        require_directory(parent)
    info = path.lstat()
    if stat.S_ISDIR(info.st_mode):
        require_directory(path)
        with os.scandir(path) as entries:
            if next(entries, None):
                raise ValueError("文件夹已不为空")
    elif not eligible(info) or info.st_nlink != 1:
        raise ValueError("文件类型或硬链接状态已变化")
    return stamp_of(info)


class _Guard:
    """通过 IFileOperationProgressSink 在 Shell 操作前再次确认回收标志。"""

    def __init__(self, path, stamp):
        self.path = path
        self.stamp = stamp
        self.refs = 1
        self.approved = self.recycled = False
        self.reason = ""

    def before(self, _, flags, item):
        try:
            if not flags & _RECYCLE or self.approved:
                raise ValueError("系统未确认可移入回收站，已阻止操作")
            if _stamp(self.path) != self.stamp:
                raise ValueError("文件已变化，已阻止操作")
            self.approved = True
            return 0
        except Exception as exc:
            self.reason = str(exc)
            return _ABORT

    def after(self, _, flags, item, status, recycled):
        self.recycled = self.approved and status == 0 and bool(recycled)
        return 0

    def _query(self, this, iid, out):
        if c.string_at(iid, 16) in (_IUNKNOWN, _ISINK):
            out[0] = this
            self.refs += 1
            return 0
        out[0] = None
        return -2147467262  # E_NOINTERFACE

    def _add(self, _):
        self.refs += 1
        return self.refs

    def _release(self, _):
        self.refs -= 1
        return self.refs

    def pointer(self):
        # 保留完整的回调表和函数对象，直到操作对象被释放。仅 Delete 回调允许执行。
        def callback(count, fn=None):
            return c.WINFUNCTYPE(_HR, _PTR, *([_PTR] * count))(fn or (lambda *_: 0))

        def refuse(*_):
            return _ABORT

        self.callbacks = [
            c.WINFUNCTYPE(_HR, _PTR, _PTR, c.POINTER(_PTR))(self._query),
            callback(0, self._add), callback(0, self._release),
            callback(0), callback(1),                         # Start / Finish
            callback(3, refuse), callback(5),                 # Rename
            callback(4, refuse), callback(6),                 # Move
            callback(4, refuse), callback(6),                 # Copy
            c.WINFUNCTYPE(_HR, _PTR, _DWORD, _PTR)(self.before),
            c.WINFUNCTYPE(_HR, _PTR, _DWORD, _PTR, _HR, _PTR)(self.after),
            callback(3, refuse), callback(7),                 # New
            callback(2), callback(0), callback(0), callback(0),
        ]
        self.table = (_PTR * len(self.callbacks))(*(c.cast(fn, _PTR) for fn in self.callbacks))
        self.instance = _PTR(c.addressof(self.table))
        return c.byref(self.instance)


def _perform(operation):
    _checked(_method(operation, 21)(operation))  # PerformOperations
    aborted = c.c_int32()
    _checked(_method(operation, 22, _PTR)(operation, c.byref(aborted)))
    if aborted.value:
        raise OSError("回收操作已取消")


def _submit(path: Path, guard: _Guard):
    shell, ole = c.WinDLL("shell32"), c.WinDLL("ole32")
    create = ole.CoCreateInstance
    create.argtypes = (_PTR, _PTR, _DWORD, _PTR, _PTR)
    parse = shell.SHCreateItemFromParsingName
    parse.argtypes = (c.c_wchar_p, _PTR, _PTR, _PTR)
    operation, item = _PTR(), _PTR()
    _checked(ole.CoInitializeEx(None, 2))  # COINIT_APARTMENTTHREADED
    try:
        _checked(create(_OPERATION, None, 1, _IOPERATION, c.byref(operation)))
        _checked(parse(str(path), None, _ITEM, c.byref(item)))
        _checked(_method(operation, 5, _DWORD)(operation, _FLAGS))
        _checked(_method(operation, 18, _PTR, _PTR)(operation, item, guard.pointer()))
        _perform(operation)
    finally:
        for obj in (operation, item):
            if obj.value:
                _method(obj, 2)(obj)
        ole.CoUninitialize()


def send(path: Path):
    """单项送往回收站，失败时绝不调用 unlink、rmdir 或其他删除接口。"""
    if not supported():
        raise OSError("当前系统不支持 Windows 回收站")
    stamp = _stamp(path)
    drive_type = c.WinDLL("kernel32").GetDriveTypeW
    drive_type.argtypes = (c.c_wchar_p,)
    if drive_type(path.anchor) != 3:  # DRIVE_FIXED
        raise OSError("仅支持本机固定磁盘上的回收站")
    guard = _Guard(path, stamp)
    try:
        _submit(path, guard)
    except OSError as exc:
        if guard.reason:
            raise OSError(guard.reason) from exc
        raise
    if not guard.recycled:
        raise OSError(guard.reason or "未收到系统回收确认，请检查原位置和回收站")
