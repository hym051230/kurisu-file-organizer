"""单线程轮询引擎。只在调用 tick 时工作，不启动服务，也不修改启动项。"""

import json
import os
import stat
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Callable, Optional, Sequence

from . import core, files, history, profiles
from .rules import is_ignored

STABLE_SECONDS = 30
_SIDECARS = (".aria2", ".part", ".crdownload", ".download", ".partial", ".filepart",
             ".opdownload", ".tmp", ".lock", ".td", ".xltd")
_ERRORS = (OSError, ValueError, RuntimeError)


@dataclass(frozen=True)
class Task:
    folder: Path
    profile: str = "默认分类"
    mode: str = "watch"
    hour: int = 9
    minute: int = 0
    weekday: int = 0  # 星期一为 0
    enabled: bool = False


@dataclass(frozen=True)
class Event:
    task: Task
    moved: int
    errors: tuple[str, ...] = ()


def validate_tasks(tasks: Sequence[Task]) -> tuple[Task, ...]:
    """验证配置本身。离线磁盘仍允许用户禁用或移除，实际运行前再检查目录。"""
    tasks = tuple(tasks)
    enabled = []
    config = files.config_dir()
    package = Path(__file__).resolve().parent
    for task in tasks:
        if not isinstance(task, Task) or not isinstance(task.folder, Path):
            raise ValueError("任务需要指定文件夹")
        folder = task.folder
        if (not folder.is_absolute() or folder == folder.parent or ".." in folder.parts
                or folder.drive.startswith("\\") or "\0" in str(folder)
                or folder == config or config in folder.parents
                or folder in (package, package.parent) or package in folder.parents
                or any(p.casefold() in (history.HISTORY, ".git") for p in folder.parts)
                or folder.name.startswith(".")):
            raise ValueError("请选择本地普通资料文件夹，不能使用根目录、隐藏目录或程序目录")
        if not isinstance(task.profile, str) or not task.profile.strip():
            raise ValueError("请选择分类方案")
        if type(task.enabled) is not bool or task.mode not in ("watch", "daily", "weekly"):
            raise ValueError("无效的任务类型或启用状态")
        for value, limit in ((task.hour, 24), (task.minute, 60), (task.weekday, 7)):
            if type(value) is not int or not 0 <= value < limit:
                raise ValueError("请检查执行时间和星期")
        if task.enabled:
            if any(folder == other or folder in other.parents or other in folder.parents
                   for other in enabled):
                raise ValueError("启用的任务不能使用相同或互相包含的文件夹")
            enabled.append(folder)
    return tasks


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("自动整理配置存在重复字段")
    return dict(pairs)


def _read(path, default):
    try:
        files.require_directory(path.parent)
        if not files.eligible(path.lstat()):
            raise ValueError("自动整理配置必须是普通文件")
    except FileNotFoundError:
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise ValueError("自动整理配置已损坏，请检查本机设置") from exc


def _write(path, data):
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    files.require_directory(path.parent)
    try:
        if not files.eligible(path.lstat()):
            raise ValueError("自动整理配置必须是普通文件")
    except FileNotFoundError:
        pass
    temp = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temp_path = Path(temp.name)
    try:
        with temp as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)


def load_tasks(path: Optional[Path] = None) -> tuple[Task, ...]:
    rows = _read(path or files.config_dir() / "tasks.json", [])
    if not isinstance(rows, list):
        raise ValueError("自动整理配置需要任务列表")
    tasks = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) != set(Task.__dataclass_fields__)
                or not isinstance(row["folder"], str)):
            raise ValueError("自动整理任务字段无效")
        row["folder"] = Path(row["folder"])
        tasks.append(Task(**row))
    return validate_tasks(tasks)


def save_tasks(tasks: Sequence[Task], path: Optional[Path] = None) -> None:
    rows = [dict(asdict(t), folder=str(t.folder)) for t in validate_tasks(tasks)]
    _write(path or files.config_dir() / "tasks.json", rows)


@contextmanager
def task_lease(path: Optional[Path] = None):
    """在启用自动整理期间由一个实例持有，关闭句柄自动释放，不删除锁文件。"""
    path = path or files.config_dir() / "automation.lock"
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    try:
        files.require_directory(path.parent)
        if not files.eligible(path.lstat()):
            raise OSError("自动整理锁必须是普通文件")
    except FileNotFoundError:
        pass
    except ValueError as exc:
        raise OSError("自动整理锁目录无效") from exc
    with path.open("a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError("自动整理任务正由其他实例运行") from exc
        yield


def _identity(folder):
    # 逐层检查，避免上级目录被换成指向其他位置的联接。
    for parent in reversed(folder.parents):
        files.require_directory(parent)
    files.require_directory(folder)
    info = folder.lstat()
    if getattr(info, "st_file_attributes", 0) & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM):
        raise ValueError("不自动整理隐藏或系统文件夹")
    return files.stamp_of(info)[:2]


def _scan(folder):
    entries = list(folder.iterdir())
    blocked = {p.stem.casefold() for p in entries if p.suffix.casefold() in _SIDECARS}
    snapshot = {}
    for path in entries:
        if is_ignored(path.name) or path.name.casefold() in blocked:
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if files.eligible(info):
            snapshot[path] = files.stamp_of(info)
    return snapshot


@lru_cache(maxsize=1)
def _windows_api():
    import ctypes as ct
    from ctypes import wintypes as win

    kernel = ct.WinDLL("kernel32")
    open_file = kernel.CreateFileW
    open_file.argtypes = (win.LPCWSTR, win.DWORD, win.DWORD, win.LPVOID, win.DWORD,
                          win.DWORD, win.HANDLE)
    open_file.restype = win.HANDLE
    kernel.CloseHandle.argtypes = (win.HANDLE,)
    return open_file, kernel.CloseHandle, win.HANDLE(-1).value


def _available(path):
    """补查下载标记。Windows 上还要求现有句柄没有写访问权。"""
    if any(path.with_name(path.name + ext).exists() for ext in _SIDECARS):
        return False
    if os.name != "nt":
        return True
    open_file, close, invalid = _windows_api()
    # 申请读取权限才会执行 Windows 的共享检查。只打开句柄，不读取内容。
    handle = open_file(str(path), 0x0001, 0x1 | 0x4, None, 3, 0x00200000, None)
    if handle == invalid:
        return False
    close(handle)
    return True


@dataclass
class _Sample:
    identity: tuple
    profile: profiles.Profile
    files: dict
    started: float
    day: date
    pending: dict = field(default_factory=dict)

    def watch(self, current, seconds):
        for path in self.files.keys() - current.keys():
            self.pending.pop(path, None)
        for path, stamp in current.items():
            if self.files.get(path) != stamp:
                self.pending[path] = seconds
        self.files = current
        ready = {}
        for path, start in self.pending.items():
            if seconds < start:
                self.pending[path] = seconds
            elif seconds - start >= STABLE_SECONDS:
                ready[path] = current[path]
        return ready


class Engine:
    """调用方在同一工作线程中依次执行 tick 和 reset。"""

    def __init__(self, state_path: Optional[Path] = None):
        self.path = state_path or files.config_dir() / "runs.json"
        self.reset()

    def reset(self):
        """清空内存中的基线，保留磁盘上的定时执行记录。"""
        self.samples = {}
        self.done = {}
        self.errors = {}

    def restored(self, items: Sequence[files.Item]):
        """手动撤销后仅将已还原的文件纳入基线，其他文件继续计时。"""
        for task, sample in self.samples.items():
            for item in items:
                if item.target.parent != task.folder:
                    continue
                sample.pending.pop(item.target, None)
                if task.mode == "watch":
                    sample.files[item.target] = item.stamp
                else:
                    sample.files.pop(item.target, None)

    def retain(self, tasks: Sequence[Task]):
        """停用或移除任务时立刻清理对应基线，即使之后不再轮询。"""
        active = {task for task in tasks if task.enabled}
        for mapping in (self.samples, self.done, self.errors):
            for key in mapping.keys() - active:
                del mapping[key]

    def _claim(self, folder, day):
        # 先持久化再移动。多实例、系统时间回拨或中断都不会重复执行同一批。
        with task_lease(self.path.with_suffix(".lock")):
            dates = _read(self.path, {})
            if not isinstance(dates, dict) or not all(isinstance(v, str) for v in dates.values()):
                raise ValueError("定时任务执行记录损坏")
            key = os.path.normcase(str(folder))
            if key in dates and date.fromisoformat(dates[key]) >= day:
                return False
            dates[key] = day.isoformat()
            _write(self.path, dates)
            return True

    def tick(self, tasks: Sequence[Task], now: datetime,
             stop: Optional[Callable[[], bool]] = None) -> tuple[Event, ...]:
        enabled = [task for task in validate_tasks(tasks) if task.enabled]
        self.retain(enabled)
        events = []
        for task in enabled:
            if stop and stop():
                break
            try:
                event = self._tick(task, now, stop)
            except _ERRORS as exc:
                self.samples.pop(task, None)
                event = Event(task, 0, (str(exc),))
            if event and (event.moved or event.errors != self.errors.get(task, ())):
                events.append(event)
            if event and event.errors:
                self.errors[task] = event.errors
            else:
                self.errors.pop(task, None)
        return tuple(events)

    def _tick(self, task, now, stop):
        watching = task.mode == "watch"
        day, seconds = now.date(), now.timestamp()
        if not watching and (
                (task.mode == "weekly" and day.weekday() != task.weekday)
                or (now.hour, now.minute) < (task.hour, task.minute)
                or self.done.get(task, date.min) >= day):
            return None

        identity = _identity(task.folder)
        profile = profiles.find(task.profile)
        current = _scan(task.folder)
        previous = self.samples.get(task)
        if (not previous or previous.identity != identity or previous.profile != profile
                or not watching and (previous.day != day or seconds < previous.started)):
            self.samples[task] = _Sample(identity, profile, current, seconds, day)
            return None

        if watching:
            ready = previous.watch(current, seconds)
            if not ready:
                return None
        else:
            if seconds - previous.started < STABLE_SECONDS:
                return None
            ready = {p: stamp for p, stamp in current.items() if previous.files.get(p) == stamp}

        plan = core.preview(task.folder, profile=profile) if ready else None
        if _identity(task.folder) != identity or (stop and stop()):
            return None
        if not watching:
            claimed = self._claim(task.folder, day)
            self.done[task] = day
            self.samples.pop(task, None)
            if not claimed or not ready:
                return None
        selected = []
        for item in plan.items:
            if ready.get(item.source) != item.stamp:
                continue
            if _available(item.source):
                selected.append(item)
            elif watching:
                previous.pending[item.source] = seconds
                del ready[item.source]
        if stop and stop():
            return None
        result = core.apply_plan(replace(plan, items=tuple(selected)))
        for path in ready:
            previous.pending.pop(path, None)
        for item in result.moved:
            previous.files.pop(item.source, None)
        return Event(task, len(result.moved), result.errors)
