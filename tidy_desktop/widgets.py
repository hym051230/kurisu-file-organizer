"""整理界面共用的配色与控件。"""

import tkinter as tk
from tkinter import font, ttk

PAPER = "#ffffff"
BG = "#f3f6f6"
INK = "#162e33"
MUTED = "#53696f"
EDGE = "#dce5e5"
TEAL = "#08786c"
MINT = "#e3f4ee"
FONT = "Microsoft YaHei UI"


def label(parent, text, size=14, color=INK, bold=False, **options):
    return tk.Label(parent, text=text, fg=color, bg=parent["bg"], bd=0,
                    font=(FONT, -size, "bold" if bold else "normal"), **options)


def button(parent, text, callback, primary=False):
    normal, hover, fg = (TEAL, "#075e55", PAPER) if primary else ("#ecf1f1", EDGE, INK)
    widget = tk.Button(
        parent, text=text, command=callback, fg=fg, bg=normal, bd=0,
        activebackground=hover, activeforeground=fg, disabledforeground="#91aaa9",
        font=(FONT, -14, "bold" if primary else "normal"), padx=17, pady=8,
        cursor="hand2", relief="flat", highlightthickness=0,
    )
    widget.bind("<Enter>", lambda _: widget.config(bg=hover))
    widget.bind("<Leave>", lambda _: widget.config(bg=normal))
    widget.bind("<Return>", lambda _: widget.invoke())
    return widget


def folder_art(parent, small=False):
    """用画布绘制文件夹标识，不依赖外部图片。"""
    canvas = tk.Canvas(parent, bg=parent["bg"], highlightthickness=0,
                       width=38 if small else 180, height=38 if small else 136)
    if not small:
        canvas.create_oval(14, 2, 166, 130, fill="#edf7f3", outline="")
        canvas.create_oval(32, 111, 150, 121, fill="#cde7df", outline="")
        for x, y, r, color in [(21, 41, 6, "#e59d3b"), (147, 18, 7, TEAL),
                               (166, 85, 4, "#e59d3b")]:
            canvas.create_line(x-r, y, x+r, y, width=3, fill=color)
            canvas.create_line(x, y-r, x, y+r, width=3, fill=color)
    canvas.create_polygon(32, 36, 75, 36, 86, 46, 141, 46, 141, 112, 32, 112,
                          fill="#095c58", tags="logo")
    canvas.create_polygon(47, 56, 58, 20, 121, 34, 108, 83, 42, 83,
                          fill="#ffbe58", tags="logo")
    canvas.create_polygon(62, 38, 121, 25, 135, 85, 74, 95,
                          fill=PAPER, outline="#bdded6", tags="logo")
    for x, y, length in [(76, 46, 33), (78, 54, 22)]:
        canvas.create_line(x, y, x+length, y-length/5, fill="#88cabc", width=3, tags="logo")
    canvas.create_polygon(32, 112, 45, 63, 154, 63, 141, 112,
                          fill="#129786", tags="logo")
    canvas.create_rectangle(75, 73, 106, 78, fill=PAPER, outline="", tags="logo")
    if small:
        canvas.move("logo", -27, 1)
        canvas.scale("logo", 0, 0, 0.29, 0.29)
    return canvas


def configure_table(root):
    style = ttk.Style(root)
    style.theme_use("clam")
    style.configure("Treeview", background=PAPER, fieldbackground=PAPER, foreground=INK,
                    rowheight=39, font=(FONT, -14), borderwidth=0)
    style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
    style.configure("Treeview.Heading", background=BG, foreground=MUTED,
                    font=(FONT, -13), padding=(6, 8), relief="flat", borderwidth=0)
    style.map("Treeview.Heading", background=[("active", EDGE)])
    style.map("Treeview", background=[("selected", MINT)], foreground=[("selected", INK)])


def table(parent, columns, height=7):
    frame = tk.Frame(parent, bg=PAPER)
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=[name for name, _ in columns],
                        height=height, selectmode="browse", show="headings")
    for name, width in columns:
        tree.heading(name, text=name, anchor="w")
        tree.column(name, width=width, minwidth=50, stretch=width > 160, anchor="w")
    frame.grid_rowconfigure(0, weight=1)
    frame.grid_columnconfigure(0, weight=1)
    vertical = ttk.Scrollbar(frame, command=tree.yview, orient="vertical")
    horizontal = ttk.Scrollbar(frame, command=tree.xview, orient="horizontal")
    vertical.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")

    def scroll(first, last):
        horizontal.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            horizontal.grid_remove()
        else:
            horizontal.grid()

    tree.configure(yscrollcommand=vertical.set, xscrollcommand=scroll)
    tree.grid(row=0, column=0, sticky="nsew")
    return tree


def fit_columns(tree, **columns):
    """长文件名和扩展名列表可水平滚动，确认前能看到完整内容。"""
    metrics = font.Font(root=tree, family=FONT, size=-14)
    for name, values in columns.items():
        width = max((metrics.measure(s) for s in values), default=0) + 24
        tree.column(name, minwidth=max(90, width), width=max(110, width))
    tree.xview_moveto(0)
