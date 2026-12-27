"""助手图片只从本机加载。辉光管与文件图标由控件绘制。"""

import os
from pathlib import Path
import struct
import tkinter as tk
from tempfile import NamedTemporaryFile

from .files import eligible, require_directory


def config_dir():
    windows = os.name == "nt"
    config = os.environ.get("LOCALAPPDATA" if windows else "XDG_CONFIG_HOME")
    if config and Path(config).is_absolute():
        base = Path(config)
    else:
        base = Path.home() / ("AppData/Local" if windows else ".config")
    return base / "KurisuAssistant"


def picture(master, path, install=False):
    """只接受常规 PNG。按比例显示，保存时不改变原图或记录源路径。"""
    require_directory(path.parent)
    info = path.lstat()
    if not eligible(info) or info.st_size > 24 * 1024 * 1024:
        raise ValueError("请选择 24 MB 以内的 PNG 文件")
    data = path.read_bytes()
    if (len(data) < 24 or not data.startswith(b"\x89PNG\r\n\x1a\n")
            or max(struct.unpack(">II", data[16:24])) > 6000):
        raise ValueError("请选择宽和高不超过 6000 像素的 PNG 图片")
    photo = tk.PhotoImage(master=master, data=data, format="png")
    if install:
        dest = config_dir() / "portrait.png"
        dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        require_directory(dest.parent)
        with NamedTemporaryFile(dir=dest.parent, delete=False) as stream:
            temp = Path(stream.name)
            try:
                stream.write(data)
                stream.close()
                temp.replace(dest)
            finally:
                stream.close()
                temp.unlink(missing_ok=True)
    return photo


def scaled(photo, width, height):
    step = max(1, (photo.width()+width-1)//width, (photo.height()+height-1)//height)
    return photo.subsample(step, step)


def meter(parent):
    """静态世界线装饰，和实际整理进度分开显示。"""
    canvas = tk.Canvas(parent, bg="#271f25", width=192, height=46, highlightthickness=0)
    for n, digit in enumerate("1.048596"):
        x = 5 + n * 23
        canvas.create_rectangle(x, 4, x+20, 39, fill="#45282a", outline="#754035")
        for y in (9, 18, 27, 36):
            canvas.create_line(x+2, y, x+19, y, fill="#623432")
        canvas.create_text(x+10, 22, text=digit, font=("Consolas", -25, "bold"), fill="#ffb667")
        canvas.create_rectangle(x+2, 40, x+18, 41, fill="#b55b38", outline="")
    return canvas


def file_icon(master, color, kind):
    """彩色文件图标，按类型显示不同符号。"""
    image = tk.PhotoImage(master=master, width=21, height=21)
    image.put(color, to=(2, 1, 14, 20))
    for x in range(14, 19):
        image.put(color, to=(x, x-12, x+1, 20))
    glyphs = {
        "图片": ("     #  ", "        ", "  #   # ", " ### ###", "########"),
        "视频": ("  #     ", "  ###   ", "  ##### ", "  ###   ", "  #     "),
        "音频": ("   #### ", "   #  # ", "   #  # ", " ### ## ", " ###    "),
        "代码": ("  #  #  ", " #    # ", "#      #", " #    # ", "  #  #  "),
        "表格": ("########", "#  #   #", "########", "#  #   #", "########"),
        "压缩包": ("  ##    ", "    ##  ", "  ##    ", "    ##  ", "  ####  "),
    }
    default = ("########", "        ", "########", "        ", "#####   ")
    for y, row in enumerate(glyphs.get(kind, default)):
        for x, bit in enumerate(row):
            if bit == "#":
                image.put("#ffffff", (6+x, 10+y))
    return image
