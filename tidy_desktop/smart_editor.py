"""智能分类规则的可视化编辑器。草稿只保存在窗口中。"""

import re
import tkinter as tk
from decimal import Decimal
from tkinter import messagebox, ttk

from .profiles import Condition, Group, Profile, SmartRule, TICKET, validate

FONT = ("Microsoft YaHei UI", -14)
MODES = {"all": "全部满足  ·  AND", "any": "任一满足  ·  OR"}
FIELDS = {
    "name": "文件名包含", "suffix": "扩展名为",
    "min_size": "文件大小 ≥", "max_size": "文件大小 ≤",
    "before": "修改日期早于", "after": "修改日期不早于",
}
UNITS = {"B": 1, "KB": 1024, "MB": 1024**2, "GB": 1024**3, "TB": 1024**4}
SIZES = ("min_size", "max_size")
HINTS = {
    "all": "组内所有条件都成立时才匹配。选中一组后，可在其中添加条件或子组。",
    "any": "组内至少一个条件成立就匹配。选中一组后，可在其中添加条件或子组。",
    "name": "输入文件名中的一段文字，例如「报销单」。匹配时忽略大小写。",
    "suffix": "输入一个扩展名，例如 .pdf 或 .tar.gz。匹配时忽略大小写。",
    "before": "输入日期，例如 2026-01-01。匹配这一天之前修改的文件，不含当天。",
    "after": "输入日期，例如 2026-01-01。匹配这一天及之后修改的文件。",
}
EXAMPLE = TICKET


def parse_bytes(text: str, unit: str) -> int:
    """精确换算，不对阈值进行四舍五入。"""
    text = text.strip()
    if unit not in UNITS or len(text) > 40 or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        raise ValueError("请输入非负的文件大小，例如 1.5 MB")
    numerator, denominator = Decimal(text).as_integer_ratio()
    size, remainder = divmod(numerator * UNITS[unit], denominator)
    if remainder:
        raise ValueError("文件大小换算后必须是整数字节，请调整数值或单位")
    return size


def format_bytes(size: int) -> tuple[str, str]:
    """尽量使用较大单位，同时保证三位小数内可精确表示。"""
    for unit, factor in reversed(UNITS.items()):
        if size >= factor and size * 1000 % factor == 0:
            whole, fraction = divmod(size * 1000 // factor, 1000)
            return f"{whole}.{fraction:03}".rstrip("0").rstrip("."), unit
    return str(size), "B"


def _display_value(node):
    if node.field not in SIZES:
        return node.value, "MB"
    return format_bytes(int(node.value)) if len(node.value) <= 40 else (node.value, "B")


def describe(group: Group) -> str:
    """在方案列表中保留各层逻辑的括号。"""
    parts = []
    for node in group.children:
        if isinstance(node, Group):
            parts.append(f"（{describe(node)}）")
        else:
            value, unit = _display_value(node)
            detail = f"{value} {unit}" if node.field in SIZES else f"「{value}」"
            parts.append(FIELDS[node.field] + detail)
    return (" 且 " if group.mode == "all" else " 或 ").join(parts)


class SmartEditor:
    def __init__(self, parent, ui, on_save, rule=None):
        self.on_save = on_save
        self.previous = parent.grab_current()
        self.window = win = tk.Toplevel(parent, bg=ui.bg, padx=20, pady=16)
        win.transient(parent.winfo_toplevel())
        win.title("智能分类规则")
        win.geometry("760x560")
        win.minsize(680, 490)
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _: self.close())

        header = tk.Frame(win, bg=ui.bg)
        header.pack(fill="x")
        ui.label(header, "智能分类规则", 21, bold=True).pack(side="left")
        ui.button(header, "填入票据示例", self.example).pack(side="right")
        target = tk.Frame(win, bg=ui.bg)
        target.pack(fill="x", pady=(12, 16))
        ui.label(target, "目标文件夹").pack(side="left")
        self.folder = tk.StringVar(win)
        ttk.Entry(target, textvariable=self.folder, font=FONT).pack(
            side="left", fill="x", expand=True, padx=12)
        ui.label(target, "用 / 分隔，最多 3 层", 13, ui.muted).pack(side="right")

        footer = tk.Frame(win, bg=ui.bg)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        ui.button(footer, "保存规则", self.save, True).pack(side="right")
        ui.button(footer, "取消", self.close).pack(side="right", padx=10)
        ui.label(footer, "选中一行即可修改，条件组最多嵌套 5 层。", 13, ui.muted).pack(side="left")

        card = tk.Frame(win, bg=ui.paper, highlightthickness=1, highlightbackground=ui.edge)
        card.pack(fill="both", expand=True)
        bar = tk.Frame(card, bg=ui.paper, padx=14, pady=10)
        bar.pack(fill="x")
        ui.label(bar, "匹配条件", 16, bold=True).pack(side="left")
        self.remove_button = ui.button(bar, "移除", self.remove)
        self.remove_button.pack(side="right")
        self.group_button = ui.button(bar, "添加子组", lambda: self.add(group=True))
        self.group_button.pack(side="right", padx=8)
        ui.button(bar, "添加条件", self.add).pack(side="right")

        edit = tk.Frame(card, bg=ui.soft, padx=14, pady=12)
        edit.pack(side="bottom", fill="x")
        edit.columnconfigure(1, weight=1)
        self.kind = ttk.Combobox(edit, state="readonly", font=FONT, width=18)
        self.kind.grid(row=0, column=0)
        self.kind.bind("<<ComboboxSelected>>", self._update)
        self.value = tk.StringVar(win)
        self.entry = ttk.Entry(edit, textvariable=self.value, font=FONT)
        self.entry.grid(row=0, column=1, sticky="ew", padx=10)
        self.unit = ttk.Combobox(edit, state="readonly", font=FONT, width=6, values=tuple(UNITS))
        self.unit.grid(row=0, column=2)
        self.unit.bind("<<ComboboxSelected>>", self._update)
        self.hint = ui.label(edit, "", 13, ui.muted)
        self.hint.grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.active = ""
        self.value.trace_add("write", self._update)

        self.tree = ttk.Treeview(card, columns=("key", "value", "unit"), show="tree",
                                 displaycolumns=(), selectmode="browse", height=5)
        scroll = ttk.Scrollbar(card, orient="vertical", command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both", expand=True, padx=(10, 0))
        self.tree.tag_configure("group", foreground=ui.accent, font=(*FONT, "bold"))
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self._load(rule or SmartRule("", Group("all", ())))
        win.grab_set()

    def _load(self, rule):
        self.folder.set(rule.folder)
        self.tree.delete(*self.tree.get_children())
        self.root = self._insert("", rule.when)
        self._focus(self.root)

    def _insert(self, parent, node):
        row = self.tree.insert(parent, "end", open=True)
        if isinstance(node, Group):
            self._draw(row, node.mode, "", "MB")
            for child in node.children:
                self._insert(row, child)
        else:
            self._draw(row, node.field, *_display_value(node))
        return row

    def _draw(self, row, key, value, unit):
        if key in MODES:
            title = MODES[key]
        else:
            detail = value.strip() or "待填写"
            title = f"{FIELDS[key]}    {detail}" + (f" {unit}" if key in SIZES else "")
        self.tree.item(row, text=title, values=(key, value, unit),
                       tags=("group",) if key in MODES else ())

    def _focus(self, row):
        self.tree.selection_set(row)
        self.tree.focus(row)
        self.tree.see(row)
        self._select()

    def _select(self, event=None):
        selected = self.tree.selection()
        if not selected or selected[0] == self.active:
            return
        self.active = ""  # 切换输入框时暂停回写，保留上一行的草稿。
        row = selected[0]
        key = self.tree.set(row, "key")
        options = MODES if key in MODES else FIELDS
        self.kind.configure(values=tuple(options.values()))
        self.kind.set(options[key])
        self.unit.set(self.tree.set(row, "unit"))
        self.value.set(self.tree.set(row, "value"))
        self.active = row
        self._update()
        self.remove_button.configure(state="disabled" if row == self.root else "normal")
        self.group_button.configure(state="disabled" if self._depth() >= 5 else "normal")

    def _update(self, *_):
        if not self.active:
            return
        options = MODES if self.tree.set(self.active, "key") in MODES else FIELDS
        key = tuple(options)[self.kind.current()]
        self._draw(self.active, key, self.value.get(), self.unit.get())
        if key in MODES:
            self.entry.grid_remove()
        else:
            self.entry.grid()
        if key in SIZES:
            self.unit.grid()
        else:
            self.unit.grid_remove()
        self.hint.configure(text=HINTS.get(key, "可输入小数。1 MB = 1024 KB，换算后需为整数字节。"))

    def _parent_group(self):
        row = self.active
        return row if self.tree.set(row, "key") in MODES else self.tree.parent(row)

    def _depth(self):
        row, depth = self._parent_group(), 0
        while row:
            row, depth = self.tree.parent(row), depth + 1
        return depth

    def add(self, group=False):
        if group and self._depth() >= 5:
            return
        parent = self._parent_group()
        self.tree.item(parent, open=True)
        self._focus(self._insert(parent, Group("any", ()) if group else Condition("name", "")))
        if not group:
            self.entry.focus_set()

    def remove(self):
        row = self.active
        if row == self.root:
            return
        if self.tree.get_children(row) and not messagebox.askokcancel(
                "移除条件组", "同时移除组内的所有条件？", parent=self.window, default="cancel"):
            return
        self._focus(self.tree.parent(row))
        self.tree.delete(row)

    def example(self):
        if (self.folder.get() or self.tree.get_children(self.root)) and not messagebox.askokcancel(
                "填入票据示例", "用示例替换当前窗口中的目标文件夹和条件？", parent=self.window,
                default="cancel"):
            return
        self._load(EXAMPLE)

    def _build(self, row):
        key = self.tree.set(row, "key")
        if key in MODES:
            return Group(key, tuple(self._build(child) for child in self.tree.get_children(row)))
        text = self.tree.set(row, "value")
        if key in SIZES:
            unit = self.tree.set(row, "unit")
            text = text.strip()
            if unit != "B" or not re.fullmatch("[0-9]+", text):
                text = str(parse_bytes(text, unit))
        return Condition(key, text)

    def save(self):
        try:
            rule = SmartRule(self.folder.get().strip(), self._build(self.root))
            normalized = validate(Profile("智能规则", {}, smart=(rule,)))
            if self.on_save(normalized.smart[0]) is False:
                return
        except ValueError as exc:
            messagebox.showerror("请检查智能规则", str(exc), parent=self.window)
            return
        self.close()

    def close(self):
        self.window.destroy()
        if self.previous and self.previous.winfo_exists():
            self.previous.grab_set()
