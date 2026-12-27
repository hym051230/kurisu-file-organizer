"""文件系统边界。预览、执行和撤销共用相同的文件身份检查。"""

import os
import re
import stat
from dataclasses import dataclass
from pathlib import Path

from .rules import is_ignored, is_valid_folder

Stamp = tuple[int, int, int, int]


@dataclass(frozen=True)
class Item:
    source: Path
    target: Path
    stamp: Stamp

    @property
    def mtime_ns(self) -> int:
        return self.stamp[3]

    def reverse(self):
        return Item(self.target, self.source, self.stamp)


def is_link(info: os.stat_result) -> bool:
    # Windows 目录联接也是重解析点，is_symlink() 无法覆盖所有情况。
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def require_directory(path: Path) -> None:
    info = path.lstat()
    if is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise ValueError(f"需要普通文件夹，不能是链接或文件「{path.name}」")


def stamp_of(info: os.stat_result) -> Stamp:
    # Windows 旧版 Python 只提供 32 位卷号，新版使用完整卷号。
    device = info.st_dev & 0xFFFFFFFF if os.name == "nt" else info.st_dev
    return device, info.st_ino, info.st_size, info.st_mtime_ns


def eligible(info: os.stat_result) -> bool:
    attributes = getattr(info, "st_file_attributes", 0)
    return (stat.S_ISREG(info.st_mode) and not is_link(info)
            and not attributes & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM))


def numbered(name: str, number: int, suffix: str) -> str:
    # 从原文件名中取后缀，保留原始大小写和多段扩展名。
    parts = name.rsplit(".", suffix.count("."))
    return f"{parts[0]} ({number}).{'.'.join(parts[1:])}"


def validate_item(root: Path, item: Item) -> None:
    """只接受从根目录移入一级分类目录的记录，禁止历史记录指定任意路径。"""
    src, dst = item.source, item.target
    if (src.parent != root or dst.parent.parent != root
            or not is_valid_folder(dst.parent.name) or is_ignored(src.name)
            or any(not is_valid_folder(name) for name in (src.name, dst.name))):
        raise ValueError("不安全的文件名或分类路径")
    if dst.name != src.name:
        markers = re.finditer(r" \([1-9][0-9]*\)(?=\.)", dst.name)
        if not any(dst.name[:m.start()] + dst.name[m.end():] == src.name for m in markers):
            raise ValueError("目标名称与原始文件不符")


def check_source(item: Item) -> None:
    info = item.source.lstat()
    if not eligible(info) or stamp_of(info) != item.stamp:
        raise ValueError("文件已变更，请重新预览")


def move(item: Item) -> None:
    """同一文件系统内移动，目标已存在时必须失败。"""
    check_source(item)
    if os.name == "nt":
        # Windows 上 rename 在目标已存在时引发 FileExistsError。
        item.source.rename(item.target)
    else:
        # POSIX rename 会覆盖已有目标。先独占创建硬链接，再移除原名称。
        os.link(item.source, item.target, follow_symlinks=False)
        check_source(item)
        check_source(item.reverse())
        try:
            item.source.unlink()
        except OSError as exc:
            # 两个名称均予以保留，避免在并发修改时清理错误的文件。
            raise OSError("原名称未移除，请检查两个位置") from exc
