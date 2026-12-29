"""命令行入口。无参数时启动图形界面。"""

import argparse
import json
import sys
from pathlib import Path

from . import TITLE, __version__, profiles
from .core import apply_plan, preview, undo_last
from .rules import DEFAULT_RULES, load_rules


def _launch_gui(background=False) -> int:
    try:
        import tkinter
    except ImportError:
        print("图形界面需要 tkinter。使用 --help 查看命令行用法。", file=sys.stderr)
        return 1

    from .gui import main

    try:
        main(background=background)
    except tkinter.TclError:
        print("无法打开图形界面。使用 --help 查看命令行用法。", file=sys.stderr)
        return 1
    return 0


def _parse_args(argv):
    parser = argparse.ArgumentParser(
        prog="python -m tidy_desktop",
        description=f"{TITLE}。无参数时打开图形界面，指定目录时默认只预览。",
        epilog="执行后请保留目录中的 .tidy-desktop 撤销记录。自定义规则示例见包内 __init__.py。",
        add_help=False,
        allow_abbrev=False,
    )
    group = parser.add_argument_group("参数")
    group.add_argument("directory", metavar="目录", nargs="?", type=Path, help="只整理该目录的第一层文件")
    mode = group.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="重新扫描并立即移动文件，无确认提示")
    mode.add_argument("--undo", action="store_true", help="撤销该目录最近一次整理")
    mode.add_argument("--list-profiles", action="store_true", help="列出内置和本地分类方案，无需指定目录")
    selection = group.add_mutually_exclusive_group()
    selection.add_argument("--rules", metavar="文件", type=Path, help="用 JSON 文件替换默认分类规则")
    selection.add_argument("--profile", metavar="名称", help="使用指定的内置或本地分类方案")
    group.add_argument("--json", action="store_true", help="以 JSON 输出结果，路径相对于所选目录")
    group.add_argument("--scan", action="store_true", help="只读空间分析，使用 --scan --help 查看参数")
    group.add_argument("--background", action="store_true", help="单独使用，在 Windows 托盘中启动助手")
    group.add_argument("-h", "--help", action="help", help="显示帮助")
    group.add_argument("--version", action="version", version=f"{TITLE} v{__version__}", help="显示版本")
    args = parser.parse_args(argv)
    if args.background:
        parser.error("--background 请单独使用")
    if not args.list_profiles and args.directory is None:
        parser.error("请指定要整理或撤销的目录")
    if (args.undo or args.list_profiles) and (args.rules is not None or args.profile is not None):
        parser.error("撤销或列出方案时不能使用 --rules 或 --profile")
    return args


def _printable(text: str) -> str:
    """避免文件名中的换行、终端转义序列等改变显示内容。"""
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in text)


def _list_profiles(as_json: bool) -> int:
    names, errors = [], []
    try:
        names = [p.name for p in profiles.available()]
    except (OSError, ValueError) as exc:
        errors.append(str(exc))
    if as_json:
        print(json.dumps(dict(mode="list-profiles", profiles=names, errors=errors)))
    else:
        for name in names:
            print(_printable(name))
        for error in errors:
            print(f"错误  {_printable(error)}", file=sys.stderr)
    return int(bool(errors))


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if not argv:
        return _launch_gui()
    if "--scan" in argv:
        from .scan_cli import main as scan_main
        return scan_main(argv)
    if list(argv) == ["--background"]:
        return _launch_gui(background=True)

    args = _parse_args(argv)
    if args.list_profiles:
        return _list_profiles(args.json)
    mode = "undo" if args.undo else "apply" if args.apply else "preview"
    try:
        if args.undo:
            result = undo_last(args.directory)
            root = result.moved[0].target.parent if result.moved else args.directory
        else:
            rules = load_rules(args.rules) if args.rules else DEFAULT_RULES
            profile = profiles.find(args.profile) if args.profile is not None else None
            plan = preview(args.directory, rules=rules, exclude=args.rules, profile=profile)
            root = plan.root
            result = apply_plan(plan) if args.apply else plan
        entries = result.items if mode == "preview" else result.moved
        items = [
            {
                "source": entry.source.relative_to(root).as_posix(),
                "target": entry.target.relative_to(root).as_posix(),
            }
            for entry in entries
        ]
        skipped, errors = result.skipped, result.errors
    except (OSError, ValueError) as exc:
        items, skipped, errors = [], 0, (str(exc),)

    if args.json:
        print(json.dumps(dict(mode=mode, items=items, skipped=skipped, errors=errors)))
    else:
        for item in items:
            print(f"{_printable(item['source'])}  ->  {_printable(item['target'])}")
        for error in errors:
            print(f"错误  {_printable(error)}", file=sys.stderr)
        verb = {"preview": "预计移动", "apply": "已移动", "undo": "已还原"}[mode]
        print(f"{verb} {len(items)} 项，跳过 {skipped} 项，出错 {len(errors)} 项。")
        if mode == "preview" and items:
            print("仅预览，文件未变动。确认后可添加 --apply 执行。")
        if mode == "undo" and not items and not errors:
            print("此目录没有可撤销的整理记录。")
    return int(bool(errors))


if __name__ == "__main__":
    # Windows 重定向输出时的默认编码可能无法表示中文或文件名。
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and not stream.isatty():
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    raise SystemExit(main())
