"""只扫描用户选择的目录第一层，预览阶段不写入磁盘。"""

from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

from . import history, profiles
from .files import (
    Item, check_source, destination, eligible, move, numbered,
    require_directory, require_tree, stamp_of, validate_item,
)
from .rules import DEFAULT_RULES, Rules, is_ignored, match_rule

Progress = Optional[Callable[[int, int], None]]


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


@dataclass(frozen=True)
class Batch:
    id: str
    items: tuple[Item, ...]
    timestamp: float


def _root(path: Path) -> Path:
    require_directory(path)
    root = path.resolve(strict=True)
    if any(p.casefold() == history.HISTORY for p in root.parts):
        raise ValueError("请勿整理撤销记录目录，请选择它的上级文件夹")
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


def _occupied(root: Path, folder: Path) -> set[str]:
    try:
        require_tree(root, folder)
    except FileNotFoundError:
        return set()
    return {file.name.casefold() for file in folder.iterdir()}


def preview(root: Path, rules: Rules = DEFAULT_RULES, *,
            exclude: Optional[Path] = None,
            profile: Optional[profiles.Profile] = None) -> Plan:
    root = _root(root)
    store = profiles.default_path()
    excluded = {store.with_name(name) for name in
                (store.name, "portrait.png", "tasks.json", "runs.json", "automation.lock", "runs.lock")}
    if exclude is not None:
        excluded.add(exclude.resolve())
    if profile is not None:
        profile = profiles.validate(profile)
    items, errors = [], []
    reserved = {}
    skipped = 0
    for path in sorted(root.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        try:
            if path in excluded or is_ignored(path.name) or not eligible(info := path.lstat()):
                skipped += 1
                continue
            if profile is None:
                folder, suffix = match_rule(path.name, rules)
                route = ((folder,), suffix) if folder else None
            else:
                route = profiles.route(profile, path, info.st_size, info.st_mtime_ns)
            if route is None:
                skipped += 1
                continue
            parts, suffix = route
            dest = destination(root, parts)
            if dest not in reserved:
                reserved[dest] = _occupied(root, dest)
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


def apply_plan(plan: Plan, progress: Progress = None) -> Report:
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
        for done, item in enumerate(plan.items, 1):
            try:
                check_source(item)
                require_tree(root, item.target.parent, create=True)
                move(item)
                moved.append(item)
            except (OSError, ValueError) as exc:
                errors.append(_message(item.source, exc))
            if progress is not None:
                progress(done, len(plan.items))
        if len(moved) < len(plan.items):
            try:
                history.save(batch, moved)
            except (OSError, ValueError):
                errors.append("无法更新撤销记录，已保留完整计划")
    return Report(tuple(moved), plan.skipped, tuple(errors))


def list_history(root: Path) -> tuple[Batch, ...]:
    """按新到旧返回仍可撤销的批次，浏览时不创建目录或锁文件。"""
    root = _root(root)
    with history.session(root, create=False, read_only=True) as directory:
        return tuple(
            Batch(path.stem, tuple(history.read(path)), int(path.stem[6:]) / 1e9)
            for path in history.batches(directory)
        )


def undo_last(root: Path, progress: Progress = None) -> Report:
    """撤销最新一批。若没有历史则返回空报告。"""
    return _undo(_root(root), None, None, progress)


def undo_batch(root: Path, batch_id: str, selected: Optional[Sequence[Item]] = None,
               progress: Progress = None) -> Report:
    """撤销指定批次的全部或部分项目。只接受历史记录中原方向的项目。"""
    if not isinstance(batch_id, str) or not batch_id:
        raise ValueError("批次编号无效")
    return _undo(_root(root), batch_id, selected, progress)


def _undo(root: Path, batch_id: Optional[str], selected: Optional[Sequence[Item]],
          progress: Progress) -> Report:
    with history.session(root, create=False) as directory:
        # 只在已验证的批次中查找编号，绝不将外部输入拼接成路径。
        batch = next((p for p in history.batches(directory)
                      if batch_id is None or p.stem == batch_id), None)
        if batch is None:
            if batch_id is not None:
                raise ValueError("找不到该批次，请刷新历史记录")
            return Report((), 0, ())
        items = history.read(batch)
        chosen = set(items if selected is None else selected)
        if selected is not None and (len(chosen) != len(selected) or not chosen.issubset(items)):
            raise ValueError("所选文件重复或记录已变更，请刷新后再试")
        if not chosen:
            return Report((), len(items), ())

        moved, remaining, errors = [], [], []
        done = 0
        for item in items:
            if item not in chosen:
                remaining.append(item)
                continue
            try:
                # 上次操作可能被中断，原文件仍在原位时无需再移动。
                try:
                    check_source(item)
                except (FileNotFoundError, ValueError):
                    pass
                else:
                    continue
                require_tree(root, item.target.parent)
                reverse = item.reverse()
                move(reverse)
                moved.append(reverse)
            except (OSError, ValueError) as exc:
                remaining.append(item)
                errors.append(_message(item.target, exc))
            finally:
                done += 1
                if progress is not None:
                    progress(done, len(chosen))
        try:
            history.save(batch, remaining)
        except (OSError, ValueError):
            errors.append("无法更新撤销记录，请检查目录权限")
    return Report(tuple(moved), len(items) - len(chosen), tuple(errors))
