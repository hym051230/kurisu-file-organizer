"""红莉栖助手的主题与共用控件。"""

import os
import tkinter as tk
from tkinter import font, ttk

FONT = "Microsoft YaHei UI"
THEMES = ("跟随系统", "浅色", "深色")
TYPES = ("图片", "文档", "表格", "演示", "音频", "视频", "压缩包", "代码", "电子书", "安装包", "字体")
COLORS = ("#a064b7", "#487ed5", "#318a79", "#d66648", "#b95588", "#7a65cb",
          "#c3872d", "#36859d", "#a67552", "#6b82aa", "#76823c")


def system_dark():
    if os.name == "nt":
        import winreg

        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
                return winreg.QueryValueEx(settings, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return os.environ.get("GTK_THEME", "").lower().endswith("dark")


def size_text(size):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


def category_color(category):
    n = TYPES.index(category) if category in TYPES else sum(map(ord, category))
    return COLORS[n % len(COLORS)]


class Style:
    def __init__(self, window, dark):
        self.dark = dark
        self.bg = "#19191f" if dark else "#f5f3f2"
        self.paper = "#24252c" if dark else "#ffffff"
        self.ink = "#f7f1ee" if dark else "#2d2630"
        self.muted = "#bdb9c2" if dark else "#706a74"
        self.edge = "#40414c" if dark else "#e3dedd"
        self.accent = "#ff9c99" if dark else "#aa3545"
        self.soft = "#34353e" if dark else "#f2eff0"
        self.tint = "#472d38" if dark else "#fcebea"
        self.warning = "#ffc076" if dark else "#975112"
        window.config(bg=self.bg)
        style = ttk.Style(window)
        if style.theme_use() != "clam":
            style.theme_use("clam")
        style.configure(".", background=self.paper, foreground=self.ink, font=(FONT, -14),
                        bordercolor=self.edge, arrowcolor=self.ink, lightcolor=self.edge,
                        darkcolor=self.edge, fieldbackground=self.paper)
        style.configure("Treeview", rowheight=36, borderwidth=0, background=self.paper,
                        foreground=self.ink, fieldbackground=self.paper)
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        style.configure("Treeview.Heading", background=self.soft, foreground=self.muted,
                        font=(FONT, -13), padding=(5, 8), relief="flat", borderwidth=0)
        style.map("Treeview.Heading", background=[("active", self.edge)])
        style.map("Treeview", background=[("selected", self.tint)], foreground=[("selected", self.ink)])
        for name in ("TCombobox", "TEntry", "TSpinbox"):
            style.configure(name, padding=5, insertcolor=self.ink)
            style.map(name, fieldbackground=[("readonly", self.soft)],
                      selectforeground=[("readonly", self.ink)], foreground=[("readonly", self.ink)],
                      selectbackground=[("readonly", self.soft)], background=[("readonly", self.soft)])
        for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            style.configure(name, background=self.edge, troughcolor=self.soft, arrowsize=13)
        style.configure("Horizontal.TProgressbar", troughcolor=self.soft, background="#cc5761",
                        borderwidth=0, thickness=6, lightcolor="#cc5761", darkcolor="#cc5761")
        style.configure("TNotebook", background=self.paper, borderwidth=0)
        style.configure("TNotebook.Tab", background=self.soft, padding=(14, 8))
        style.map("TNotebook.Tab", background=[("selected", self.tint)],
                  foreground=[("selected", self.accent)])
        window.option_add("*TCombobox*Listbox.background", self.paper)
        window.option_add("*TCombobox*Listbox.foreground", self.ink)
        window.option_add("*TCombobox*Listbox.selectBackground", "#a93848")
        window.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")

    def label(self, parent, text, size=14, color=None, bold=False, **options):
        return tk.Label(parent, text=text, fg=color or self.ink, bg=parent["bg"], bd=0,
                        font=(FONT, -size, "bold" if bold else "normal"), **options)

    def button(self, parent, text, callback, primary=False):
        bg, hover, fg = (("#b33847", "#952739", "#ffffff") if primary
                         else (self.soft, self.edge, self.ink))
        btn = tk.Button(parent, text=text, command=callback, fg=fg, bg=bg, bd=0, padx=14, pady=7,
                        activebackground=hover, activeforeground=fg, disabledforeground="#aa939c",
                        font=(FONT, -14, "bold" if primary else "normal"), cursor="hand2",
                        relief="flat", highlightthickness=0)
        btn.bind("<Enter>", lambda _: btn.config(bg=hover))
        btn.bind("<Leave>", lambda _: btn.config(bg=bg))
        btn.bind("<Return>", lambda _: btn.invoke())
        return btn

    def card(self, parent, **options):
        return tk.Frame(parent, bg=self.paper, highlightthickness=1,
                        highlightbackground=self.edge, **options)

    def dialog(self, parent, title, width=760, height=510):
        view = tk.Toplevel(parent, bg=self.paper, padx=20, pady=18)
        view.title(title)
        view.transient(parent)
        view.geometry(f"{width}x{height}")
        view.minsize(min(650, width), min(430, height))
        view.grab_set()
        view.bind("<Escape>", lambda _: view.destroy())
        return view


def table(parent, columns, height=7, icons=False):
    frame = tk.Frame(parent, bg=parent["bg"])
    frame.pack(fill="both", expand=True)
    tree = ttk.Treeview(frame, columns=[name for name, _ in columns], height=height,
                        selectmode="browse", show="tree headings" if icons else "headings")
    if icons:
        tree.column("#0", width=48, minwidth=48, stretch=False)
    for name, width in columns:
        tree.heading(name, text=name, anchor="w")
        tree.column(name, width=width, minwidth=45, stretch=width >= 160, anchor="w")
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
    metrics = font.Font(root=tree, family=FONT, size=-14)
    for name, values in columns.items():
        width = max((metrics.measure(s) for s in values), default=0) + 24
        tree.column(name, minwidth=max(90, width), width=max(120, width))
    tree.xview_moveto(0)
