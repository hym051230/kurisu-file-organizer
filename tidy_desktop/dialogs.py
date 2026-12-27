"""整理历史、分类占用和异常明细。"""

from collections import defaultdict
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk

from .widgets import FONT, category_color, fit_columns, size_text, table


def local_time(seconds, seconds_visible=False):
    try:
        dt = datetime.fromtimestamp(seconds)
        return dt.strftime("%Y-%m-%d %H:%M:%S" if seconds_visible else "%Y-%m-%d %H:%M")
    except (OSError, OverflowError, ValueError):
        return "时间未知"


def issues(parent, ui, title, errors):
    view = ui.dialog(parent, "异常文件清单", 740, 450)
    ui.label(view, f"{title}    ·    {len(errors)} 项", 17, bold=True).pack(anchor="w")
    ui.label(view, "请检查文件是否被占用、已修改或无法访问，解决后可以重新预览。",
             13, ui.muted).pack(anchor="w", pady=(6, 14))
    ui.button(view, "关闭", view.destroy).pack(side="bottom", anchor="e", pady=(12, 0))
    scroll = ttk.Scrollbar(view)
    scroll.pack(side="right", fill="y")
    text = tk.Text(view, bg=ui.soft, fg=ui.ink, wrap="word", font=(FONT, -14),
                   padx=12, pady=10, bd=0, spacing3=6, yscrollcommand=scroll.set)
    scroll.config(command=text.yview)
    text.pack(fill="both", expand=True)
    for i, error in enumerate(errors, 1):
        text.insert("end", f"{i}.  {error}\n")
    text.configure(state="disabled")


def totals(items):
    groups = defaultdict(lambda: [0, 0])
    for item in items:
        folder = item.target.relative_to(item.source.parent).parts[0]
        groups[folder][0] += 1
        groups[folder][1] += item.stamp[2]
    return sorted(groups.items(), key=lambda p: (-p[1][1], p[0]))


def statistics(parent, ui, items):
    view = ui.dialog(parent, "分析报告  ·  文件占用", 700, 510)
    size = sum(item.stamp[2] for item in items)
    ui.label(view, f"待整理文件    {len(items)} 个    ·    {size_text(size)}",
             18, bold=True).pack(anchor="w")
    ui.label(view, "按目标分类统计预览中的全部文件，移动不会释放磁盘空间。",
             13, ui.muted).pack(anchor="w", pady=(5, 14))
    ui.button(view, "关闭", view.destroy).pack(side="bottom", anchor="e", pady=(12, 0))
    scroll = ttk.Scrollbar(view)
    scroll.pack(side="right", fill="y")
    groups = totals(items)
    chart = tk.Canvas(view, bg=ui.paper, highlightthickness=0, yscrollcommand=scroll.set)
    chart.pack(fill="both", expand=True)
    scroll.config(command=chart.yview)

    def draw(event):
        chart.delete("all")
        chart.configure(scrollregion=(0, 0, event.width, 60 * len(groups)))
        for n, (name, (count, amount)) in enumerate(groups):
            y, w = n * 60, event.width - 16
            percent = amount / size if size else 0
            chart.create_text(0, y+15, text=f"{name[:20]}   ·   {count} 个",
                              fill=ui.ink, font=(FONT, -14), anchor="w")
            chart.create_text(w, y+15, text=f"{size_text(amount)}    {percent:.1%}",
                              fill=ui.muted, font=(FONT, -14), anchor="e")
            chart.create_rectangle(0, y+33, w, y+42, fill=ui.soft, width=0)
            if percent:
                chart.create_rectangle(0, y+33, max(1, w*percent), y+42,
                                       fill=category_color(name), width=0)

    chart.bind("<Configure>", draw)
    chart.bind("<MouseWheel>", lambda event: chart.yview_scroll(-1 if event.delta > 0 else 1, "units"))


class HistoryDialog:
    """只显示尚可撤销的记录。提交时传入与界面一致的批次和文件快照。"""

    def __init__(self, parent, ui, batches, restore):
        self.view = view = ui.dialog(parent, "世界线记录  ·  选择性撤销", 840, 540)
        self.restore = restore
        self.batches = batches
        self.checked = set()
        top = tk.Frame(view, bg=ui.paper)
        top.pack(fill="x", pady=(0, 12))
        ui.label(top, "整理批次", 17, bold=True).pack(side="left")
        self.picker = ttk.Combobox(top, state="readonly", width=36, font=(FONT, -14),
                                   values=[f"#{i}   {local_time(b.timestamp, True)}  ·  {len(b.items)} 个文件"
                                           for i, b in enumerate(batches, 1)])
        self.picker.pack(side="left", padx=15)
        self.picker.current(0)
        self.picker.bind("<<ComboboxSelected>>", self.load)
        ui.button(top, "全选 / 清空", self.select_all).pack(side="right")
        footer = tk.Frame(view, bg=ui.paper)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        self.confirm = ui.button(footer, "撤销所选", self.submit, True)
        self.confirm.pack(side="right")
        ui.button(footer, "取消", view.destroy).pack(side="right", padx=10)
        ui.label(footer, "只还原选中的文件，原位置被占用时会跳过。",
                 13, ui.muted).pack(side="left")
        self.tree = table(view, [("选择", 60), ("当前位置", 330), ("还原为", 250), ("大小", 100)])
        self.tree.bind("<ButtonRelease-1>", self.click)
        self.tree.bind("<space>", lambda _: self.toggle(self.tree.focus()))
        self.load()

    def load(self, _event=None):
        self.batch = self.batches[self.picker.current()]
        self.checked.clear()
        self.tree.delete(*self.tree.get_children())
        current, original = [], []
        for n, item in enumerate(self.batch.items):
            current.append(item.target.relative_to(item.source.parent).as_posix())
            original.append(item.source.name)
            self.tree.insert("", "end", iid=str(n), values=(
                "  —", current[-1], original[-1], size_text(item.stamp[2])))
        fit_columns(self.tree, 当前位置=current, 还原为=original)
        self.update()

    def click(self, event):
        if self.tree.identify_region(event.x, event.y) == "cell":
            self.toggle(self.tree.identify_row(event.y))

    def toggle(self, row):
        if row:
            self.checked.symmetric_difference_update({int(row)})
            self.update()

    def select_all(self):
        size = len(self.batch.items)
        self.checked = set(range(size)) if len(self.checked) < size else set()
        self.update()

    def update(self):
        for n in range(len(self.batch.items)):
            self.tree.set(str(n), "选择", "  ✓" if n in self.checked else "  —")
        self.confirm.config(text=f"撤销所选 ({len(self.checked)})",
                            state="normal" if self.checked else "disabled")

    def submit(self):
        selected = tuple(self.batch.items[i] for i in sorted(self.checked))
        if selected and messagebox.askokcancel("确认撤销", f"将 {len(selected)} 个文件还原到原位置？",
                                               parent=self.view, default="cancel"):
            self.view.destroy()
            self.restore(self.batch.id, selected)
