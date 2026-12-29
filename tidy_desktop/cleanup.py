"""只读空间分析和显式回收。文件内容按块读取，不持久化清单或指纹。"""

import hashlib
import os
import re
import stat
import time
import unicodedata
from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from pathlib import Path
from typing import Callable, Optional, Sequence

from .automation import _SIDECARS, _available
from .files import Stamp, config_dir, eligible, is_link, require_directory, stamp_of
from .profiles import Profile, validate
from .rules import is_ignored, is_valid_folder

Stop = Optional[Callable[[], bool]]
Progress = Optional[Callable[[str, int, int], None]]
_CHUNK = 1024 * 1024


@dataclass(frozen=True)
class Entry:
    path: Path
    stamp: Stamp
    is_dir: bool = False
    # 读取内容可能刷新访问时间，它不属于文件身份。
    access_ns: int = field(default=0, compare=False)

    @property
    def size(self) -> int:
        return 0 if self.is_dir else self.stamp[2]

    @property
    def mtime_ns(self) -> int:
        return self.stamp[3]


Group = tuple[Entry, ...]


@dataclass(frozen=True)
class Analysis:
    root: Path
    duplicates: tuple[Group, ...]
    similar: tuple[Group, ...]
    large: Group
    stale: Group
    empty: Group
    file_count: int
    total_bytes: int
    reclaimable_bytes: int
    errors: tuple[str, ...]
    cancelled: bool
    _root_id: tuple[int, int] = field(repr=False)
    _hashes: dict[Entry, Optional[bytes]] = field(repr=False, compare=False)


@dataclass(frozen=True)
class RecycleResult:
    moved: Group
    errors: tuple[str, ...]
    cancelled: bool


class _Cancelled(Exception):
    pass


def _key(name):
    return unicodedata.normalize("NFC", name.casefold())


_COPY = re.compile(r"(?:[\s_-]+(?:副本|copy)(?:[ -]*[0-9]+)?"
                   r"|\s*[(（\[]\s*(?:副本|copy|[0-9]+)\s*[)）\]])$")


def _similar_key(path):
    stem = _key(path.stem)
    suffix = _key(path.suffix)
    if suffix in (".gz", ".bz2", ".xz", ".zst") and stem.endswith(".tar"):
        stem, suffix = stem[:-4], ".tar" + suffix
    original = stem
    stem = re.sub(r"^(?:copy of |副本\s*[-_]\s*)", "", stem)
    while True:
        trimmed = _COPY.sub("", stem)
        if trimmed == stem:
            return stem or original, suffix
        stem = trimmed


def _visible(info):
    blocked = stat.FILE_ATTRIBUTE_SYSTEM | stat.FILE_ATTRIBUTE_HIDDEN
    return not is_link(info) and not (getattr(info, "st_file_attributes", 0) & blocked)


def _folder_info(path):
    info = path.lstat()
    if not _visible(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError("目录不是可见的普通文件夹")
    return info


def _empty_folder(path):
    with os.scandir(path) as entries:
        return next(entries, None) is None


def _root(path):
    root = Path(os.path.abspath(path))
    if root == root.parent:
        raise ValueError("请选择具体的资料文件夹")
    for folder in reversed(root.parents):
        require_directory(folder)
    _folder_info(root)
    root = root.resolve(strict=True)
    if any(part.startswith(".") for part in root.parts):
        raise ValueError("不能扫描隐藏目录或整理记录目录")
    return root


class _Session:
    def __init__(self, root, stop, progress):
        self.root = root
        self.identity = stamp_of(_folder_info(root))[:2]
        self.stop = stop
        self.progress = progress
        self.errors = []
        self.protected = {config_dir(), Path(__file__).resolve().parents[1]}
        if any(path == root or path in root.parents for path in self.protected):
            raise ValueError("不能扫描工具自身或配置目录")

    def check(self):
        if self.stop and self.stop():
            raise _Cancelled

    def report(self, phase, done, total):
        if self.progress:
            self.progress(phase, done, total)
        self.check()

    def error(self, path, exc):
        reason = exc.strerror if isinstance(exc, OSError) and exc.strerror else str(exc)
        self.errors.append(f"{path.relative_to(self.root)} · {reason}")

    def directory(self, path):
        info = _folder_info(self.root)
        if stamp_of(info)[:2] != self.identity:
            raise ValueError("所选目录已被替换，请重新扫描")
        current = self.root
        for part in path.relative_to(self.root).parts:
            current /= part
            if current in self.protected or not is_valid_folder(part):
                raise ValueError("目录受保护或名称无效")
            info = _folder_info(current)
        return info

    def current(self, item, check_available=False):
        path = item.path
        if not is_valid_folder(path.name) or is_ignored(path.name) or path == self.root:
            raise ValueError("项目受保护")
        if item.is_dir:
            info = self.directory(path)
            if not _empty_folder(path):
                raise ValueError("文件夹已不为空")
        else:
            self.directory(path.parent)
            info = path.lstat()
            if not eligible(info) or info.st_nlink != 1:
                raise ValueError("文件类型或链接已变更")
            if check_available and not _available(path):
                raise ValueError("文件正在下载、写入或无法读取")
        if stamp_of(info) != item.stamp:
            raise ValueError("项目已变更，请重新扫描")

    @contextmanager
    def opened(self, item):
        self.check()
        self.current(item)
        with item.path.open("rb") as stream:
            if stamp_of(os.fstat(stream.fileno())) != item.stamp:
                raise ValueError("文件在打开时已变更")
            yield stream
        self.current(item)

    def digest(self, item):
        digest = hashlib.sha256()
        with self.opened(item) as stream:
            for chunk in iter(lambda: stream.read(_CHUNK), b""):
                self.check()
                digest.update(chunk)
        return digest.digest()

    def identical(self, a, b):
        with self.opened(a) as left, self.opened(b) as right:
            while True:
                self.check()
                chunk = left.read(_CHUNK)
                if chunk != right.read(_CHUNK):
                    return False
                if not chunk:
                    return True

    def collect(self, recursive, profile):
        files, empty = [], []
        patterns = [_key(p) for p in profile.exclude_files] if profile else []
        blocked = {_key(p) for p in profile.exclude_folders} if profile else set()
        if any(_key(part) in blocked for part in self.root.parts):
            raise ValueError("当前目录已被分类方案保护")
        pending = [self.root]
        visited = 0
        self.report("扫描目录", visited, 0)
        while pending:
            self.check()
            folder = pending.pop()
            try:
                info = self.directory(folder)
                if not recursive and folder != self.root:
                    if _empty_folder(folder):
                        empty.append(Entry(folder, stamp_of(info), True, info.st_atime_ns))
                    continue
                nonempty = False
                sidecars, candidates = set(), []
                for path in folder.iterdir():
                    nonempty = True  # 隐藏文件或排除项同样使目录非空。
                    self.check()
                    visited += 1
                    if visited % 64 == 0:
                        self.report("扫描目录", visited, 0)
                    if path.suffix.casefold() in _SIDECARS:
                        sidecars.add(_key(path.stem))
                        continue
                    if (is_ignored(path.name) or not is_valid_folder(path.name)
                            or path in self.protected):
                        continue
                    try:
                        child = path.lstat()
                        if stat.S_ISDIR(child.st_mode):
                            if _visible(child) and _key(path.name) not in blocked:
                                pending.append(path)
                        elif (eligible(child) and child.st_nlink == 1
                              and not any(fnmatchcase(_key(path.name), p) for p in patterns)):
                            candidates.append(Entry(path, stamp_of(child), access_ns=child.st_atime_ns))
                    except (OSError, ValueError) as exc:
                        self.error(path, exc)
                if not nonempty and folder != self.root:
                    empty.append(Entry(folder, stamp_of(info), True, info.st_atime_ns))
                # 下载标记可能排在目标文件之后；Windows 额外排除已有写入句柄的文件。
                for candidate in candidates:
                    self.check()
                    if _key(candidate.path.name) in sidecars:
                        continue
                    try:
                        if os.name != "nt" or _available(candidate.path):
                            files.append(candidate)
                    except OSError as exc:
                        self.error(candidate.path, exc)
            except (OSError, ValueError) as exc:
                self.error(folder, exc)
        return files, empty

    def duplicates(self, files, hashes):
        sizes, buckets = defaultdict(list), defaultdict(list)
        for item in files:
            sizes[item.size].append(item)
        candidates = [f for group in sizes.values() if len(group) > 1 for f in group]
        for n, item in enumerate(candidates):
            self.report("校验内容", n, len(candidates))
            try:
                hashes[item] = self.digest(item)
                buckets[item.size, hashes[item]].append(item)
            except (OSError, ValueError) as exc:
                hashes[item] = None
                self.error(item.path, exc)
        result = []
        groups = [group for group in buckets.values() if len(group) > 1]
        for n, group in enumerate(groups):
            self.report("逐字节比对", n, len(groups))
            verified = []
            for item in group:
                try:
                    for peers in verified:
                        if self.identical(item, peers[0]):
                            peers.append(item)
                            break
                    else:
                        verified.append([item])
                except (OSError, ValueError) as exc:
                    hashes[item] = None
                    self.error(item.path, exc)
            result.extend(tuple(g) for g in verified if len(g) > 1)
        return tuple(sorted(result, key=lambda g: -g[0].size))


def scan(root: Path, *, recursive: bool = True, large_bytes: int = 100 * 1024**2,
         stale_days: int = 180, by_access: bool = False,
         profile: Optional[Profile] = None, stop: Stop = None,
         progress: Progress = None) -> Analysis:
    """以修改时间或访问与修改中较新的时间判断闲置。仅同大小候选项需要读取内容。"""
    if any(type(n) is not int or n < 0 for n in (large_bytes, stale_days)):
        raise ValueError("大小和天数必须是非负整数")
    root = _root(root)
    session = _Session(root, stop, progress)
    cutoff = time.time_ns() - stale_days * 86400 * 10**9
    hashes = {}
    try:
        files, empty = session.collect(recursive, validate(profile) if profile else None)
        files.sort(key=lambda f: (len(f.path.parts), len(f.path.name), f.path))
        duplicates = session.duplicates(files, hashes)
        exact = {item: n for n, group in enumerate(duplicates) for item in group}
        names = defaultdict(list)
        for item in files:
            session.check()
            names[_similar_key(item.path)].append(item)
        # 同组文件已全部证实相同的，不重复列入“名称相似”。
        similar = tuple(tuple(g) for g in names.values() if len(g) > 1
                        and (g[0] not in exact or any(exact.get(i) != exact[g[0]] for i in g)))
        large = sorted((f for f in files if f.size >= large_bytes), key=lambda f: -f.size)
        def last_use(item):
            return max(item.access_ns, item.mtime_ns) if by_access else item.mtime_ns

        stale = sorted((f for f in files if last_use(f) <= cutoff), key=last_use)
        saved = sum((len(g) - 1) * g[0].size for g in duplicates)
        session.report("扫描完成", len(files), len(files))
        return Analysis(root, duplicates, similar, tuple(large), tuple(stale),
                        tuple(sorted(empty, key=lambda f: f.path)), len(files),
                        sum(f.size for f in files), saved, tuple(session.errors), False,
                        session.identity, hashes)
    except _Cancelled:
        return Analysis(root, (), (), (), (), (), 0, 0, 0, tuple(session.errors), True,
                        session.identity, {})


def recycle(analysis: Analysis, selected: Sequence[Entry], send: Callable[[Path], None],
            *, stop: Stop = None, progress: Progress = None) -> RecycleResult:
    """调用方负责确认和系统回收站操作。回收前复核身份，重复组须保留至少一份。"""
    if analysis.cancelled:
        raise ValueError("分析已取消，请重新扫描")
    session = _Session(_root(analysis.root), stop, progress)
    if session.identity != analysis._root_id:
        raise ValueError("所选目录已被替换，请重新扫描")
    selected = tuple(selected)  # 固定确认时的清单，回调不可向其中追加路径。
    chosen = set(selected)
    # 每一组只挑选一次保留项，实际移动每份副本前仍逐一复核保留项。
    keepers = {}
    for group in analysis.duplicates:
        keeper = next((item for item in group if item not in chosen), None)
        keepers.update((item, keeper) for item in group if item in chosen)
    allowed = set(keepers)
    for group in (*analysis.similar, analysis.large, analysis.stale, analysis.empty):
        allowed.update(group)
    if len(chosen) != len(selected) or not chosen.issubset(allowed):
        raise ValueError("存在未扫描或重复选择的项目")
    moved = []
    try:
        for n, item in enumerate(selected):
            session.report("移入回收站", n, len(selected))
            try:
                keeper = keepers.get(item)
                if item in keepers and keeper is None:
                    raise ValueError("重复组需保留至少一份文件")
                session.current(item, check_available=True)
                if item in analysis._hashes:
                    digest = analysis._hashes[item]
                    if digest is None:
                        raise ValueError("上次未能校验此文件，请重新扫描")
                    if session.digest(item) != digest:
                        raise ValueError("文件内容已变更")
                if keeper is not None:
                    if not session.identical(item, keeper):
                        raise ValueError("保留文件内容已改变，请重新扫描")
                    session.current(keeper, check_available=True)
                session.check()
                session.current(item, check_available=True)
                if send(item.path) is False:
                    raise OSError("未移入回收站")
                moved.append(item)
            except (OSError, ValueError) as exc:
                session.error(item.path, exc)
    except _Cancelled:
        return RecycleResult(tuple(moved), tuple(session.errors), True)
    if progress:
        progress("移入回收站", len(selected), len(selected))
    return RecycleResult(tuple(moved), tuple(session.errors), False)
