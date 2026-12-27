"""按文件名分类。规则只指定扩展名和当前目录下的一级文件夹。"""

import json
import re
import unicodedata
from pathlib import Path
from typing import Optional

Rules = dict[str, tuple[str, ...]]
DEFAULT_RULES: Rules = {
    "图片": (".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".heic",
           ".heif", ".avif", ".ico", ".tif", ".tiff", ".raw", ".dng", ".psd"),
    "文档": (".pdf", ".doc", ".docx", ".odt", ".rtf", ".txt", ".md", ".wps"),
    "表格": (".xls", ".xlsx", ".xlsm", ".ods", ".csv", ".tsv", ".et"),
    "演示": (".ppt", ".pptx", ".pps", ".ppsx", ".odp", ".dps"),
    "音频": (".mp3", ".m4a", ".flac", ".wav", ".ogg", ".aac", ".wma", ".opus"),
    "视频": (".mp4", ".mov", ".avi", ".mkv", ".wmv", ".webm", ".m4v", ".flv", ".mpg"),
    "压缩包": (".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz", ".tgz",
             ".tar.gz", ".tar.bz2", ".tar.xz", ".zst"),
    "代码": (".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".java", ".go",
           ".rs", ".c", ".cpp", ".cs", ".h", ".php", ".sh", ".ps1", ".sql"),
    "电子书": (".epub", ".mobi", ".azw", ".azw3", ".fb2"),
    "安装包": (".exe", ".msi", ".msix", ".dmg", ".pkg", ".deb", ".rpm", ".apk"),
    "字体": (".otf", ".ttf", ".ttc", ".woff", ".woff2"),
}

_SYSTEM_NAMES = {
    "desktop.ini", "thumbs.db", "ehthumbs.db", "icon\r", "autorun.inf",
    "boot.ini", "bootmgr", "ntuser.ini", "ntuser.dat",
}
_IGNORED_ENDINGS = (
    ".lnk", ".url", ".webloc", ".desktop", ".appref-ms", ".sys",
    ".crdownload", ".part", ".partial", ".download", ".opdownload", ".filepart",
    ".aria2", ".td", ".xltd", ".tmp", ".temp", ".swp", ".swo", ".lock", "~",
)
_DEVICE = re.compile(r"con|prn|aux|nul|conin\$|conout\$|clock\$|(?:com|lpt)[0-9¹²³]")


def is_ignored(filename: str) -> bool:
    name = filename.casefold()
    return (
        name.startswith((".", "~$", "ntuser.dat."))
        or name in _SYSTEM_NAMES
        or name.endswith(_IGNORED_ENDINGS)
        or (name.startswith("#") and name.endswith("#"))
    )


def match_rule(filename: str, rules: Rules) -> tuple[Optional[str], str]:
    """多条规则命中时优先使用最长的扩展名，例如 .tar.gz 优先于 .gz。"""
    if is_ignored(filename):
        return None, ""
    name = filename.casefold()
    best, matched = None, ""
    for folder, extensions in rules.items():
        for extension in extensions:
            suffix = extension.casefold()
            if not suffix.startswith("."):
                suffix = "." + suffix
            if len(suffix) > len(matched) and name.endswith(suffix):
                best, matched = folder, suffix
    return best, matched


def classify(filename: str, rules: Rules = DEFAULT_RULES) -> Optional[str]:
    return match_rule(filename, rules)[0]


def is_valid_folder(name: str) -> bool:
    """仅接受普通目录名，排除路径、隐藏目录和 Windows 设备别名。"""
    if not isinstance(name, str) or not name or name != name.strip():
        return False
    if name.startswith(".") or name.endswith("."):
        return False
    if any(c in '<>:"/\\|?*' or unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in name):
        return False
    stem = name.partition(".")[0].rstrip().casefold()
    return not _DEVICE.fullmatch(stem) and len(name.encode("utf-8")) <= 255


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    # json.loads 默认静默保留最后一个同名键。
    result = {}
    seen = set()
    for folder, extensions in pairs:
        if not is_valid_folder(folder):
            raise ValueError(f"分类文件夹名称无效 {folder!r}")
        key = unicodedata.normalize("NFC", folder.casefold())
        if key in seen:
            raise ValueError(f"分类文件夹名称重复 {folder!r}")
        seen.add(key)
        result[folder] = extensions
    return result


def load_rules(path: Path) -> Rules:
    """读取替换默认规则的 UTF-8 JSON 对象，保留文件读取错误。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_unique_object)
    except UnicodeDecodeError as exc:
        raise ValueError("规则文件必须使用 UTF-8 编码") from exc
    except RecursionError as exc:
        raise ValueError("规则文件的 JSON 嵌套过深") from exc
    except json.JSONDecodeError as exc:
        raise ValueError(f"规则文件第 {exc.lineno} 行第 {exc.colno} 列的 JSON 格式有误") from exc
    if not isinstance(data, dict) or not data:
        raise ValueError("规则必须是包含至少一个分类的 JSON 对象")
    rules = {}
    seen = set()
    for folder, extensions in data.items():
        if not isinstance(extensions, list) or not extensions:
            raise ValueError(f"请为「{folder}」提供非空的扩展名列表")
        suffixes = []
        for item in extensions:
            if not isinstance(item, str) or not re.fullmatch(r"\.?[\w+#-]+(?:\.[\w+#-]+)*", item):
                raise ValueError(f"「{folder}」中的扩展名无效 {item!r}")
            suffix = "." + item.removeprefix(".").casefold()
            if suffix in seen:
                raise ValueError(f"扩展名重复 {suffix!r}")
            seen.add(suffix)
            suffixes.append(suffix)
        rules[folder] = tuple(suffixes)
    return rules
