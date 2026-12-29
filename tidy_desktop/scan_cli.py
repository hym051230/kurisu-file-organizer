"""只读空间分析命令。输出使用相对路径，不包含文件内容或摘要。"""

import argparse
import json
from pathlib import Path
import sys

from . import cleanup, profiles


def _threshold(text):
    if not text.isdecimal() or len(text) > 18:
        raise argparse.ArgumentTypeError("请输入不超过 18 位的非负整数")
    return int(text)


def _parse(argv):
    parser = argparse.ArgumentParser(
        prog="python -m tidy_desktop", allow_abbrev=False,
        description="只读分析重复文件、名称相似文件、大文件、长期未修改文件和空目录。",
    )
    parser.add_argument("directory", type=Path, metavar="目录")
    parser.add_argument("--scan", action="store_true", required=True, help="分析空间，不移动文件")
    parser.add_argument("--profile", metavar="名称", help="应用指定整理方案的排除项")
    parser.add_argument("--large-mb", type=_threshold, default=100, metavar="MB",
                        help="大文件的大小下限，默认 100 MB（1 MB = 1,048,576 字节）")
    parser.add_argument("--stale-days", type=_threshold, default=180, metavar="天数",
                        help="按上次修改时间计算天数下限，默认 180 天")
    parser.add_argument("--by-access", action="store_true",
                        help="按最后访问和修改中较新的时间判断闲置。部分系统不实时记录访问时间。")
    parser.add_argument("--top-only", action="store_true", help="只检查所选目录的第一层")
    parser.add_argument("--json", action="store_true", help="输出可供脚本读取的 JSON")
    return parser.parse_args(argv)


def _output(report=None, errors=(), cancelled=False):
    def entry(item):
        return dict(path=item.path.relative_to(report.root).as_posix(), size=item.size,
                    mtime_ns=item.mtime_ns, access_ns=item.access_ns, is_dir=item.is_dir)

    data = dict(mode="scan", errors=report.errors if report else errors,
                cancelled=report.cancelled if report else cancelled)
    for key in ("file_count", "total_bytes", "reclaimable_bytes"):
        data[key] = getattr(report, key, 0)
    for key in ("duplicates", "similar"):
        data[key] = [[entry(i) for i in group] for group in getattr(report, key, ())]
    for key in ("large", "stale", "empty"):
        data[key] = [entry(i) for i in getattr(report, key, ())]
    return data


def _text(value):
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in value)


def _display(data, by_access=False):
    if data["cancelled"]:
        print("已取消空间分析，文件未改动。", file=sys.stderr)
        return
    print(f"只读分析   {data['file_count']} 个文件，共 {data['total_bytes']:,} 字节。")
    print(f"每组保留一份，重复文件预计可节省 {data['reclaimable_bytes']:,} 字节。")
    for key, label in (("duplicates", "重复文件"), ("similar", "仅名称相似")):
        for index, group in enumerate(data[key], 1):
            print(f"\n{label}   第 {index} 组")
            for item in group:
                print(f"  {_text(item['path'])}   {item['size']:,} 字节")
    stale_label = "长期未访问且未修改" if by_access else "长期未修改"
    for key, label in (("large", "大文件"), ("stale", stale_label), ("empty", "空文件夹")):
        if data[key]:
            print(f"\n{label}   共 {len(data[key])} 项")
            for item in data[key]:
                size = "" if item["is_dir"] else f"   {item['size']:,} 字节"
                print(f"  {_text(item['path'])}{size}")
    for error in data["errors"]:
        print(f"错误   {_text(error)}", file=sys.stderr)


def main(argv) -> int:
    args = _parse(argv)
    try:
        profile = profiles.find(args.profile) if args.profile is not None else None
        report = cleanup.scan(args.directory, recursive=not args.top_only,
                              large_bytes=args.large_mb * 1024**2, stale_days=args.stale_days,
                              by_access=args.by_access, profile=profile)
        data = _output(report)
    except KeyboardInterrupt:
        data = _output(cancelled=True)
    except OSError as exc:
        data = _output(errors=(exc.strerror or "无法读取目录或方案",))
    except ValueError as exc:
        data = _output(errors=(str(exc),))
    if args.json:
        print(json.dumps(data))
    else:
        _display(data, args.by_access)
    return 130 if data["cancelled"] else int(bool(data["errors"]))
