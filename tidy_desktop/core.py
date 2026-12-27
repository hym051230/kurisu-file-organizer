"""只扫描用户选择的目录第一层，预览阶段不写入磁盘。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import history
from .files import (
    Item, check_source, eligible, move, numbered, require_directory,
    stamp_of, validate_item,
)
from .rules import DEFAULT_RULES, Rules, is_valid_folder, match_rule


@dataclass(frozen=True)
class Plan:
    root: Path
    items: tuple[Item, ...]
    skipped: int
    errors: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    moved: tuple[Item, ...]
    skipped: int
    errors: tuple[str, ...]


def _root(path: Path) -> Path:
    require_directory(path)
    root = path.resolve(strict=True)
    package = Path(__file__).resolve().parent
    if root == root.parent or root in (package, package.parent):
        raise ValueError("请选择具体的资料文件夹，不能整理磁盘根目录或工具自身")
    return root


def _message(source: Path, error: Exception) -> str:
    if isinstance(error, FileExistsError):
        reason = "目标位置已被占用，未覆盖"
    elif isinstance(error, FileNotFoundError):
        reason = "文件或目录已不存在"
    elif isinstance(error, PermissionError):
        reason = "权限不足或文件正在使用"
    elif isinstance(error, OSError):
        reason = error.strerror or str(error)
    else:
        reason = str(error)
    return f"{source.name} · {reason}"


def _occupied(folder: Path) -> set[str]:
    try:
        require_directory(folder)
    except FileNotFoundError:
        return set()
    return {file.name.casefold() for file in folder.iterdir()}


def preview(root: Path, rules: Rules = DEFAULT_RULES, *,
            exclude: Optional[Path] = None) -> Plan:
    root = _root(root)
    exclude = exclude.resolve() if exclude is not None else None
    items, errors = [], []
    reserved = {}
    skipped = 0
    for path in sorted(root.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        try:
            folder, suffix = match_rule(path.name, rules)
            if not folder or path == exclude or not eligible(info := path.lstat()):
                skipped += 1
                continue
            if not is_valid_folder(folder):
                raise ValueError("无效的分类目录")
            dest = root / folder
            if dest not in reserved:
                reserved[dest] = _occupied(dest)
            taken = reserved[dest]
            name, index = path.name, 0
            while name.casefold() in taken:
                index += 1
                name = numbered(path.name, index, suffix)
            item = Item(path, dest / name, stamp_of(info))
            validate_item(root, item)
            taken.add(name.casefold())
            items.append(item)
        except (OSError, ValueError) as exc:
            errors.append(_message(path, exc))
    return Plan(root, tuple(items), skipped, tuple(errors))


def apply_plan(plan: Plan) -> Report:
    """执行界面里展示的确切计划，任何一项失败都不会覆盖或重命名其他文件。"""
    root = _root(plan.root)
    moved, errors = [], list(plan.errors)
    if not plan.items:
        return Report((), plan.skipped, plan.errors)
    with history.session(root, create=True) as directory:
        batch = history.new_batch(directory)
        for item in plan.items:
            validate_item(root, item)
        history.save(batch, plan.items)
        for item in plan.items:
            try:
                item.target.parent.mkdir(exist_ok=True)
                require_directory(item.target.parent)
                move(item)
                moved.append(item)
            except (OSError, ValueError) as exc:
                errors.append(_message(item.source, exc))
        if len(moved) < len(plan.items):
            try:
                history.save(batch, moved)
            except OSError:
                errors.append("无法更新撤销记录，已保留完整计划")
    return Report(tuple(moved), plan.skipped, tuple(errors))


def undo_last(root: Path) -> Report:
    """只撤销最近一批，失败项留在原记录中，解决冲突后可以重试。"""
    root = _root(root)
    moved, remaining, errors = [], [], []
    with history.session(root, create=False) as directory:
        batch = history.latest(directory) if directory else None
        if batch is None:
            return Report((), 0, ())
        for item in history.read(batch):
            try:
                # 上次操作可能被中断，原文件仍在原位时无需再移动。
                try:
                    check_source(item)
                except (FileNotFoundError, ValueError):
                    pass
                else:
                    continue
                require_directory(item.target.parent)
                reverse = item.reverse()
                move(reverse)
                moved.append(reverse)
            except (OSError, ValueError) as exc:
                remaining.append(item)
                errors.append(_message(item.target, exc))
        try:
            history.save(batch, remaining)
        except OSError:
            errors.append("无法更新撤销记录，请检查目录权限")
    return Report(tuple(moved), 0, tuple(errors))
