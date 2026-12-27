"""每个目录各自保存撤销记录。只写入相对名称和文件元数据。"""

import json
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional, Sequence

from .files import Item, destination, eligible, require_directory, validate_item
from .rules import is_valid_folder

HISTORY = ".tidy-desktop"
_BATCH = re.compile(r"batch-[0-9]{20}\.json")


@contextmanager
def session(root: Path, create: bool, *, read_only: bool = False):
    """同一时间只允许一个进程修改该目录，进程异常退出后系统释放锁。"""
    directory = root / HISTORY
    if create:
        directory.mkdir(mode=0o700, exist_ok=True)
    try:
        require_directory(directory)
    except FileNotFoundError:
        if create:
            raise
        yield None
        return

    lock = directory / "lock"
    try:
        if not eligible(lock.lstat()):
            raise ValueError("无效的整理锁文件")
    except FileNotFoundError:
        if read_only:
            # 浏览从别处复制的记录时，也不创建锁文件。
            yield directory
            return
    with lock.open("rb" if read_only else "a+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise OSError("无法锁定目录，请检查是否正在整理") from exc
        yield directory


def batches(directory: Optional[Path]) -> list[Path]:
    if directory is None:
        return []
    return sorted((p for p in directory.iterdir() if _BATCH.fullmatch(p.name)), reverse=True)


def latest(directory: Path) -> Optional[Path]:
    return next(iter(batches(directory)), None)


def new_batch(directory: Path) -> Path:
    # 即使本机时间被调回，也让最新一次操作排在最后。
    previous = latest(directory)
    counter = int(previous.stem[6:]) + 1 if previous else 0
    if counter >= 10 ** 20:
        raise ValueError("撤销记录编号超出范围，请检查历史记录")
    return directory / f"batch-{max(counter, time.time_ns()):020d}.json"


def _check_batch(batch: Path) -> None:
    if batch.parent.name != HISTORY or not _BATCH.fullmatch(batch.name):
        raise ValueError("无效的撤销记录路径")
    require_directory(batch.parent.parent)
    require_directory(batch.parent)


def save(batch: Path, items: Sequence[Item]) -> None:
    """首次移动前写入完整计划，后续更新仅保留尚可撤销的项目。"""
    _check_batch(batch)
    if not items:
        batch.unlink(missing_ok=True)
        return
    rows = []
    for item in items:
        parts = item.target.parent.relative_to(batch.parent.parent).parts
        # 一级分类保留原有格式，多级分类以数组记录，避免平台分隔符差异。
        folder = parts[0] if len(parts) == 1 else parts
        rows.append([item.source.name, folder, item.target.name, item.stamp])
    temporary = NamedTemporaryFile(dir=batch.parent, mode="w", encoding="utf-8", delete=False)
    path = Path(temporary.name)
    try:
        with temporary as f:
            json.dump(rows, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        path.replace(batch)
    finally:
        path.unlink(missing_ok=True)


def read(batch: Path) -> list[Item]:
    _check_batch(batch)
    if not eligible(batch.lstat()):
        raise ValueError("撤销记录必须是普通文件")
    root = batch.parent.parent
    items = []
    try:
        rows = json.loads(batch.read_text(encoding="utf-8"))
        if not isinstance(rows, list) or not rows:
            raise ValueError
        sources, targets = set(), set()
        for row in rows:
            if not isinstance(row, list):
                raise ValueError
            source, folder, target, stamp = row
            if (not is_valid_folder(source) or not is_valid_folder(target)
                    or not isinstance(stamp, list) or len(stamp) != 4
                    or not all(type(n) is int for n in stamp)
                    or not 0 <= stamp[2] < 2 ** 63):
                raise ValueError
            parent = destination(root, (folder,) if isinstance(folder, str) else folder)
            item = Item(root / source, parent / target, tuple(stamp))
            validate_item(root, item)
            if item.source in sources or item.target in targets:
                raise ValueError
            sources.add(item.source)
            targets.add(item.target)
            items.append(item)
    except (TypeError, ValueError, RecursionError) as exc:
        raise ValueError("撤销记录损坏或路径无效，已停止撤销") from exc
    return items
