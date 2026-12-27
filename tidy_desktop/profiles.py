"""本地分类方案。匹配文件时只使用传入的路径和元数据。"""

import json
import os
import re
import unicodedata
from dataclasses import asdict, dataclass
from datetime import date, datetime
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Optional, Sequence, Union

from .files import config_dir, eligible, require_directory
from .rules import DEFAULT_RULES, Rules, is_ignored, is_valid_folder, match_rule


@dataclass(frozen=True)
class Condition:
    field: str
    value: str


@dataclass(frozen=True)
class Group:
    mode: str
    children: tuple


@dataclass(frozen=True)
class SmartRule:
    folder: str
    when: Group


@dataclass(frozen=True)
class Profile:
    name: str
    rules: Rules
    keywords: tuple[tuple[str, str], ...] = ()
    sizes: tuple[tuple[int, str], ...] = ()
    archive: str = "none"
    exclude_files: tuple[str, ...] = ()
    exclude_folders: tuple[str, ...] = ()
    smart: tuple[SmartRule, ...] = ()


TICKET = SmartRule("财务/票据", Group("all", (
    Group("any", (Condition("name", "发票"), Condition("name", "报销单"))),
    Condition("suffix", ".pdf"),
)))
PRESETS = (
    Profile("默认分类", DEFAULT_RULES),
    Profile("年月归档", DEFAULT_RULES, archive="year_month"),
    Profile("票据归档", {}, smart=(TICKET,), archive="year_month"),
)


def _key(text: str) -> str:
    return unicodedata.normalize("NFC", text.casefold())


def _text(value: str, label: str) -> str:
    if (not isinstance(value, str) or not value.strip()
            or any(c in "/\\:" or unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in value)):
        raise ValueError(f"{label}不能为空，也不能包含路径分隔符或控制字符")
    return unicodedata.normalize("NFC", value)


def _folder(name: str) -> str:
    if not is_valid_folder(name):
        raise ValueError(f"分类文件夹名称无效 {name!r}")
    return name


def _segments(folder: str) -> tuple[str, ...]:
    if not isinstance(folder, str) or folder.count("/") > 2:
        raise ValueError("智能分类目录最多支持 3 层，用 / 分隔")
    return tuple(_folder(part) for part in folder.split("/"))


def _protected(name: str) -> str:
    # 允许保护 .git 等点开头的现有目录，但不能将它们用作分类目录。
    if isinstance(name, str) and name.startswith(".") and is_valid_folder("_" + name):
        return name
    return _folder(name)


def _suffix(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"\.?[\w+#-]+(?:\.[\w+#-]+)*", value):
        raise ValueError(f"扩展名无效 {value!r}")
    return "." + value.removeprefix(".").casefold()


def _sequence(values, label):
    if not isinstance(values, (list, tuple)):
        raise ValueError(f"{label}必须是列表")
    return values


def _pairs(values, label):
    for pair in _sequence(values, label):
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            raise ValueError(f"{label}必须由匹配条件和分类文件夹组成")
        yield pair[0], _folder(pair[1])


def _unique(values, label):
    keys = [_key(v) if isinstance(v, str) else v for v in values]
    if len(set(keys)) != len(keys):
        raise ValueError(f"{label}重复")


def _rules(raw: Rules) -> Rules:
    if not isinstance(raw, dict):
        raise ValueError("扩展名规则必须是分类与扩展名列表组成的对象")
    rules = {}
    for folder, items in raw.items():
        _folder(folder)
        if not _sequence(items, "扩展名"):
            raise ValueError(f"「{folder}」的扩展名列表不能为空")
        rules[folder] = tuple(_suffix(item) for item in items)
    _unique(rules, "分类文件夹名称")
    _unique((s for group in rules.values() for s in group), "扩展名")
    return rules


def _record(cls, value):
    """从 JSON 对象或编辑器记录中取得同一种结构，拒绝多余字段。"""
    if isinstance(value, cls):
        return value
    if isinstance(value, dict):
        try:
            return cls(**value)
        except TypeError as exc:
            raise ValueError("分类方案字段缺失或无效") from exc
    raise ValueError("分类方案格式无效")


def _condition(raw) -> Condition:
    item = _record(Condition, raw)
    field, value = item.field, item.value
    if field == "name":
        value = _text(value, "文件名关键词")
    elif field == "suffix":
        value = _suffix(value)
    elif field in ("min_size", "max_size"):
        if not isinstance(value, str) or not re.fullmatch("[0-9]+", value):
            raise ValueError("文件大小必须是非负整数字符串，单位为字节")
        value = value.lstrip("0") or "0"
    elif field in ("before", "after"):
        try:
            if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
                raise ValueError
        except ValueError as exc:
            raise ValueError("请使用 YYYY-MM-DD 格式的有效日期") from exc
    else:
        raise ValueError("未知的智能分类条件")
    return Condition(field, value)


def _group(raw, depth: int = 1) -> Group:
    if depth > 5:
        raise ValueError("条件组最多嵌套 5 层")
    group = _record(Group, raw)
    if group.mode not in ("all", "any"):
        raise ValueError("条件组必须选择全部满足或任一满足")
    if not _sequence(group.children, "条件组"):
        raise ValueError("条件组不能为空")
    children = []
    for value in group.children:
        if isinstance(value, Group) or (isinstance(value, dict) and "mode" in value):
            children.append(_group(value, depth + 1))
        else:
            children.append(_condition(value))
    return Group(group.mode, tuple(children))


def _smart(raw) -> SmartRule:
    rule = _record(SmartRule, raw)
    _segments(rule.folder)
    return SmartRule(rule.folder, _group(rule.when))


def validate(profile: Profile) -> Profile:
    """在预览和保存前规范化一次，保留关键词的先后顺序。"""
    if not isinstance(profile, Profile):
        raise ValueError("分类方案格式无效")
    name = _text(profile.name, "方案名称").strip()
    rules = _rules(profile.rules)
    keywords = tuple((_text(word, "关键词"), folder)
                     for word, folder in _pairs(profile.keywords, "关键词规则"))
    _unique((word for word, _ in keywords), "关键词")
    sizes = tuple(_pairs(profile.sizes, "大小规则"))
    if any(type(limit) is not int or limit < 0 for limit, _ in sizes):
        raise ValueError("大小下限必须是非负整数，单位为字节")
    _unique((limit for limit, _ in sizes), "大小下限")
    smart = tuple(_smart(v) for v in _sequence(profile.smart, "智能分类规则"))
    if not (rules or keywords or sizes or smart):
        raise ValueError("请至少设置一条分类规则")
    if profile.archive not in ("none", "year", "month", "year_month"):
        raise ValueError("日期归档方式无效")
    files = tuple(_text(v, "排除文件名") for v in _sequence(profile.exclude_files, "排除文件名"))
    folders = tuple(_protected(v) for v in _sequence(profile.exclude_folders, "排除文件夹"))
    _unique(files, "排除文件名")
    _unique(folders, "排除文件夹")
    return Profile(name, rules, keywords, tuple(sorted(sizes, reverse=True)),
                   profile.archive, files, folders, smart)


def _local_time(mtime_ns: int) -> datetime:
    try:
        return datetime.fromtimestamp(mtime_ns // 1_000_000_000)
    except (ValueError, OSError, OverflowError) as exc:
        raise ValueError("文件修改时间超出可归档范围") from exc


def _match(node, name: str, size: int, mtime_ns: int) -> Optional[str]:
    """未命中返回 None，命中返回所匹配的后缀或空字符串。"""
    if isinstance(node, Group):
        suffix = ""
        for child in node.children:
            result = _match(child, name, size, mtime_ns)
            if node.mode == "any":
                if result is not None:
                    return result
            elif result is None:
                return None
            elif len(result) > len(suffix):
                suffix = result
        return suffix if node.mode == "all" else None
    field, value = node.field, node.value
    if field == "suffix":
        suffix = _key(_suffix(value))
        return suffix if name.endswith(suffix) else None
    if field == "name":
        hit = _key(value) in name
    elif field in ("min_size", "max_size"):
        # 长度优先比较规范化的十进制字符串，避免超长输入的整数转换。
        actual = str(size)
        bound = (len(value), value)
        measured = (len(actual), actual)
        hit = measured >= bound if field == "min_size" else measured <= bound
    else:
        modified = _local_time(mtime_ns).date().isoformat()
        hit = modified < value if field == "before" else modified >= value
    return "" if hit else None


@dataclass(frozen=True)
class Decision:
    parts: tuple[str, ...]
    suffix: str
    reason: Union[SmartRule, str]


def decide(profile: Profile, path: Path, size: int, mtime_ns: int) -> Optional[Decision]:
    """对已校验的方案按排除、智能规则、关键词、大小、扩展名的顺序匹配。"""
    name = _key(path.name)
    if is_ignored(name) or any(fnmatchcase(name, _key(p)) for p in profile.exclude_files):
        return None
    blocked = {_key(folder) for folder in profile.exclude_folders}
    if blocked and any(_key(part) in blocked for part in path.parent.parts):
        return None
    by_ext, matched = match_rule(path.name, profile.rules)
    for rule in profile.smart:
        result = _match(rule.when, name, size, mtime_ns)
        if result is not None:
            parts = _segments(rule.folder)
            matched = max(matched, result, key=len)
            reason = rule
            break
    else:
        for word, folder in profile.keywords:
            if _key(word) in name:
                reason = f"文件名包含「{word}」"
                break
        else:
            for limit, folder in profile.sizes:
                if size >= limit:
                    reason = f"大小达到 {limit:,} 字节的下限"
                    break
            else:
                if by_ext is None:
                    return None
                folder = by_ext
                reason = f"扩展名匹配 {matched}"
        parts = (_folder(folder),)
    if profile.archive != "none":
        when = _local_time(mtime_ns)
        year, month = f"{when.year:04d}", f"{when.month:02d}"
        if profile.archive == "year_month":
            parts += (year, month)
        else:
            parts += (year if profile.archive == "year" else f"{year}-{month}",)
    if any(_key(part) in blocked for part in parts):
        return None
    suffix = path.suffix
    if matched:
        suffix = "." + ".".join(path.name.rsplit(".", matched.count("."))[1:])
    return Decision(parts, suffix, reason)


def route(profile: Profile, path: Path, size: int,
          mtime_ns: int) -> Optional[tuple[tuple[str, ...], str]]:
    result = decide(profile, path, size, mtime_ns)
    return (result.parts, result.suffix) if result else None


def default_path() -> Path:
    """返回当前用户的配置位置，不创建目录。"""
    return config_dir() / "profiles.json"


def _checked(profiles: Sequence[Profile]) -> tuple[Profile, ...]:
    if not isinstance(profiles, Sequence) or isinstance(profiles, (str, bytes)):
        raise ValueError("分类方案必须是列表")
    normalized = tuple(validate(profile) for profile in profiles)
    _unique((profile.name for profile in PRESETS + normalized), "方案名称")
    return normalized


def available() -> tuple[Profile, ...]:
    return PRESETS + load_profiles(default_path())


def find(name: str) -> Profile:
    for profile in available():
        if _key(profile.name) == _key(name.strip()):
            return profile
    raise ValueError(f"找不到分类方案「{name}」")


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("方案文件中存在重复字段")
    return result


def _check_file(path: Path) -> None:
    require_directory(path.parent)
    if not eligible(path.lstat()):
        raise ValueError("方案文件必须是普通文件")


def load_profiles(path: Path) -> tuple[Profile, ...]:
    try:
        _check_file(path)
        rows = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_object)
    except FileNotFoundError:
        return ()
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("方案文件必须是有效的 UTF-8 JSON") from exc
    profiles = [_record(Profile, row) for row in _sequence(rows, "分类方案")]
    return _checked(profiles)


def save_profiles(path: Path, profiles: Sequence[Profile]) -> None:
    """先校验所有方案，再在同一目录写入临时文件并原子替换。"""
    rows = [asdict(profile) for profile in _checked(profiles)]
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        _check_file(path)
    except FileNotFoundError:
        pass
    stream = NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream as f:
            json.dump(rows, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
