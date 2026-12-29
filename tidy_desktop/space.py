"""空间管理。扫描只读，只有经用户逐项复核的清单才能送入系统回收站。"""

import gc
from pathlib import Path
from threading import Event
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import cleanup, dialogs, recycle_bin
from .widgets import FONT, fit_columns, size_text, table


TABS = {
    "duplicates": ("内容重复", "已逐字节核对。每组至少保留一份，第一项是建议保留的文件。"),
    "similar": ("名称相似", "同名或副本后缀相近，内容可能不同。请逐项判断。"),
    "large": ("大文件", "按大小从高到低排列。大文件也可能是重要资料。"),
    "stale": ("长期未修改", "依据最后修改时间，无法判断上次阅读时间。"),
    "empty": ("空文件夹", "只列出确实为空的文件夹。回收前会再次检查。"),
}


class SpacePanel:
    def __init__(self, app):
        self.app = app
        self.ui = ui = app.ui
        self.window = win = ui.dialog(app.window, "红莉栖助手  ·  空间管理", 990, 680)
        win.minsize(880, 570)
        win.bind("<Escape>", lambda _: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        self.busy = self.changed = False
        self.report = self.pending = None
        self.errors = ()
        self.selected = set()
        self.rows, self.groups = [], {}
        self.key = "duplicates"
        self.folder = app.folder
        self.large = tk.StringVar(win, "100")
        self.days = tk.StringVar(win, "180")
        self.time_basis = tk.StringVar(win, "未修改")
        self.by_access = False
        self.recursive = tk.BooleanVar(win, True)
        self.path = tk.StringVar(win, str(self.folder) if self.folder else "请选择要分析的目录")
        top = tk.Frame(win, bg=ui.paper)
        top.pack(fill="x")
        ui.label(top, "空间管理", 20, bold=True).pack(side="left")
        self.start = ui.button(top, "开始扫描", self.scan, True)
        self.start.pack(side="right")
        self.pick = ui.button(top, "选择目录", self.choose)
        self.pick.pack(side="right", padx=10)
        location = tk.Entry(top, textvariable=self.path, state="readonly", bd=0, fg=ui.ink,
                            readonlybackground=ui.paper, font=(FONT, -14))
        location.pack(side="left", fill="x", expand=True, padx=(18, 6))
        location.xview_moveto(1)
        filters = tk.Frame(win, bg=ui.paper)
        filters.pack(fill="x", pady=(12, 15))
        self.fields = []
        for title, variable, unit in (("大小 ≥", self.large, "MB"), (" ≥", self.days, "天")):
            if variable is self.days:
                self.basis = ttk.Combobox(filters, textvariable=self.time_basis, width=8,
                                          values=("未修改", "未访问"), state="readonly")
                self.basis.pack(side="left")
            ui.label(filters, title).pack(side="left")
            entry = ttk.Entry(filters, textvariable=variable, width=7)
            entry.pack(side="left", padx=7)
            self.fields.append(entry)
            ui.label(filters, unit, 13, ui.muted).pack(side="left", padx=(0, 18))
        recursive = tk.Checkbutton(filters, text="包括子文件夹", variable=self.recursive, bg=ui.paper,
                                   fg=ui.ink, activeforeground=ui.ink, activebackground=ui.paper,
                                   selectcolor=ui.paper, font=(FONT, -14))
        recursive.pack(side="left")
        self.fields.append(recursive)
        ui.label(filters, f"沿用「{app.profile.name}」的排除项", 13, ui.muted).pack(side="right")
        self.metrics = tk.Frame(win, bg=ui.soft, padx=12, pady=12)
        self.metrics.pack(fill="x")
        self.stats = []
        for title in ("已扫描文件", "文件总大小", "内容重复组", "保留每组一份可节省"):
            box = tk.Frame(self.metrics, bg=ui.soft)
            box.pack(side="left", fill="x", expand=True)
            ui.label(box, title, 13, ui.muted).pack(anchor="w")
            metric = ui.label(box, "—", 19, ui.accent if len(self.stats) == 3 else ui.ink, True)
            metric.pack(anchor="w")
            self.stats.append(metric)

        tabs = tk.Frame(win, bg=ui.paper)
        tabs.pack(fill="x", pady=(15, 8))
        self.tabs = {}
        for key, (name, _) in TABS.items():
            widget = ui.button(tabs, name, lambda k=key: self.select_tab(k))
            widget.pack(side="left", padx=(0, 5))
            self.tabs[key] = widget
        self.issues = ui.button(tabs, "异常", self.show_errors)
        self.issues.pack(side="right")

        bottom = tk.Frame(win, bg=ui.paper)
        bottom.pack(side="bottom", fill="x", pady=(12, 0))
        self.copies = ui.button(bottom, "选择重复副本", self.pick_copies)
        self.copies.pack(side="left")
        self.clear = ui.button(bottom, "清空选择", self.unselect)
        self.clear.pack(side="left", padx=8)
        self.submit = ui.button(bottom, "复核回收清单", self.review, True)
        self.submit.pack(side="right")
        self.cancel = ui.button(bottom, "停止", self.stop)
        self.selection = ui.label(bottom, "", 13, ui.muted)
        self.selection.pack(side="right", padx=12)
        self.notice = ui.label(win, "", 13, ui.muted, anchor="w")
        self.notice.pack(fill="x", pady=(0, 8))
        self.bar = ttk.Progressbar(win, maximum=100)
        self.tree = table(win, [("选择", 62), ("组别", 124), ("相对路径", 365),
                                ("大小", 110), ("修改时间", 162)])
        self.tree.tag_configure("keep", foreground=ui.accent)
        self.tree.bind("<ButtonRelease-1>", self.click)
        self.tree.bind("<space>", lambda _: self.toggle_row(self.tree.focus()))
        self.empty = ui.label(win, "", 14, ui.muted)
        self.render()

    def choose(self):
        folder = filedialog.askdirectory(parent=self.window, title="选择要分析的文件夹", mustexist=True)
        if folder:
            self.folder = Path(folder)
            self.path.set(str(self.folder))
            self.report = None
            self.errors = ()
            self.render()

    def scan(self, retain_errors=False):
        if self.busy:
            return
        if not self.folder:
            self.choose()
        if not self.folder:
            return
        numbers = (self.large.get().strip(), self.days.get().strip())
        if any(not n.isdecimal() or len(n) > 12 for n in numbers):
            messagebox.showerror("检查扫描参数", "请输入不超过 12 位的非负整数。", parent=self.window)
            return
        self.by_access = self.time_basis.get() == "未访问"
        options = dict(large_bytes=int(numbers[0]) * 1024**2, stale_days=int(numbers[1]),
                       by_access=self.by_access,
                       recursive=self.recursive.get(), profile=self.app.profile)
        if not retain_errors:
            self.errors = ()
        self.report = None
        self.render()
        self.run(lambda: cleanup.scan(self.folder, **options, progress=self.progress,
                                      stop=self.cancelled.is_set), self.scanned)

    def scanned(self, report):
        self.report = report if not report.cancelled else None
        self.errors = tuple(dict.fromkeys(self.errors + report.errors))
        self.groups = {e: group for group in report.duplicates for e in group}
        self.render()
        if report.cancelled:
            self.notice.config(text="扫描已停止，未对文件执行任何操作。")

    def progress(self, phase, done, total):
        self.latest = phase, done, total

    def run(self, operation, callback):
        gc.collect()
        self.busy = True
        self.cancelled = Event()
        self.latest = ("正在准备", 0, 0)
        self.cancel.pack(side="right")
        self.bar.pack(before=self.tree.master, fill="x", pady=(0, 8))
        self.bar.config(mode="indeterminate")
        self.bar.start(18)
        self.buttons()
        future = self.app.worker.submit(operation)

        def poll():
            phase, done, total = self.latest
            if not future.done():
                if not self.cancelled.is_set():
                    self.notice.config(text=f"{phase}    {done:,}" + (f" / {total:,}" if total else ""))
                if total:
                    self.bar.stop()
                    self.bar.config(mode="determinate", maximum=total, value=done)
                self.window.after(60, poll)
                return
            self.bar.stop()
            self.bar.pack_forget()
            self.cancel.pack_forget()
            self.busy = False
            try:
                result = future.result()
            except Exception as exc:
                self.report = None
                self.render()
                messagebox.showerror("空间管理未完成", str(exc), parent=self.window)
            else:
                callback(result)
            finally:
                self.buttons()

        self.window.after(40, poll)

    def stop(self):
        self.cancelled.set()
        self.notice.config(text="正在停止，已完成的操作会保留…")

    def select_tab(self, key):
        if not self.busy and key != self.key:
            self.key = key
            self.render()

    def render(self):
        report = self.report
        self.selected.clear()
        self.rows = []
        self.tree.delete(*self.tree.get_children())
        values = ("—",) * 4 if not report else (
            f"{report.file_count:,}", size_text(report.total_bytes),
            str(len(report.duplicates)), size_text(report.reclaimable_bytes))
        for metric, value in zip(self.stats, values):
            metric.config(text=value)
        for key, widget in self.tabs.items():
            suffix = f"  {len(getattr(report, key))}" if report else ""
            name = "长期未访问" if self.by_access and key == "stale" else TABS[key][0]
            widget.config(text=name + suffix,
                          fg=self.ui.accent if key == self.key else self.ui.ink)
        access = self.by_access and self.key == "stale"
        self.tree.heading("修改时间", text="最近活动时间" if access else "修改时间")
        self.notice.config(text=TABS[self.key][1] if report else
                           "只读扫描。仅对大小相同的候选文件读取内容，结果不写入磁盘。")
        if report and access:
            self.notice.config(text="取访问和修改日期中较晚者。系统可能延迟或禁用访问时间更新，仅供参考。")
        if report:
            groups = getattr(report, self.key)
            grouped = self.key in ("duplicates", "similar")
            for n, group in enumerate(groups if grouped else (groups,), 1):
                for j, item in enumerate(group):
                    keep = self.key == "duplicates" and j == 0
                    label = f"#{n}" if grouped else "—"
                    if keep:
                        label += "  建议保留"
                    stamp = max(item.access_ns, item.mtime_ns) if access else item.mtime_ns
                    self.tree.insert("", "end", iid=str(len(self.rows)), tags=("keep",) if keep else (),
                                     values=("  —", label, item.path.relative_to(report.root).as_posix(),
                                             "—" if item.is_dir else size_text(item.size),
                                             dialogs.local_time(stamp / 1e9)))
                    self.rows.append(item)
            fit_columns(self.tree, 相对路径=(e.path.relative_to(report.root).as_posix() for e in self.rows))
        if self.rows:
            self.empty.place_forget()
        else:
            self.empty.config(text="此分类下没有匹配项" if report else "选择目录，点击「开始扫描」")
            self.empty.place(in_=self.tree, relx=.5, rely=.6, anchor="center")
        self.buttons()

    def buttons(self):
        state = "disabled" if self.busy else "normal"
        self.basis.config(state="disabled" if self.busy else "readonly")
        for control in (self.pick, self.start, *self.fields, *self.tabs.values()):
            control.config(state=state)
        self.issues.config(text=f"异常  {len(self.errors)}", state=state if self.errors else "disabled")
        self.copies.config(state=state if self.key == "duplicates" and self.rows else "disabled")
        self.clear.config(state=state if self.selected else "disabled")
        self.submit.config(state=state if self.selected and recycle_bin.supported() else "disabled")
        text = f"已选 {len(self.selected)} 项    {size_text(sum(i.size for i in self.selected))}"
        self.selection.config(text=text if recycle_bin.supported() else "当前系统仅支持扫描")

    def click(self, event):
        if self.tree.identify_region(event.x, event.y) == "cell":
            self.toggle_row(self.tree.identify_row(event.y))

    def toggle_row(self, row):
        if row:
            self.toggle(int(row))

    def toggle(self, index):
        if self.busy:
            return
        item = self.rows[index]
        group = self.groups.get(item)
        if item not in self.selected and group and all(e in self.selected or e == item for e in group):
            self.notice.config(text="每组重复文件都必须保留至少一份。请先取消勾选另一份。")
            return
        self.selected.symmetric_difference_update({item})
        self.tree.set(str(index), "选择", "  ✓" if item in self.selected else "  —")
        self.buttons()

    def mark(self):
        for i, item in enumerate(self.rows):
            self.tree.set(str(i), "选择", "  ✓" if item in self.selected else "  —")
        self.buttons()

    def unselect(self):
        self.selected.clear()
        self.mark()

    def pick_copies(self):
        if self.key == "duplicates" and self.report and not self.busy:
            self.selected = {e for group in self.report.duplicates for e in group[1:]}
            self.mark()

    def show_errors(self):
        view = self.ui.dialog(self.window, "未完成的项目", 700, 410)
        def back():
            view.destroy()
            self.window.grab_set()
        view.bind("<Escape>", lambda _: back())
        view.protocol("WM_DELETE_WINDOW", back)
        self.ui.button(view, "关闭", back).pack(side="bottom", anchor="e", pady=(12, 0))
        scroll = ttk.Scrollbar(view)
        scroll.pack(side="right", fill="y")
        text = tk.Text(view, bg=self.ui.soft, fg=self.ui.ink, bd=0, wrap="char",
                       font=(FONT, -14), padx=10, pady=10, yscrollcommand=scroll.set)
        scroll.config(command=text.yview)
        text.pack(fill="both", expand=True)
        text.insert("end", "\n".join(self.errors))
        text.config(state="disabled")

    def review(self):
        if self.busy or not self.selected or not recycle_bin.supported() or self.pending:
            return
        self.pending = tuple(e for e in self.rows if e in self.selected)
        ui = self.ui
        win = self.review_window = ui.dialog(self.window, "复核回收清单", 760, 495)
        win.bind("<Escape>", lambda _: self.cancel_review())
        win.protocol("WM_DELETE_WINDOW", self.cancel_review)
        ui.label(win, f"确认移入 Windows 回收站？    {len(self.pending)} 项",
                 18, bold=True).pack(anchor="w")
        ui.label(win, str(self.report.root), 13, ui.muted, wraplength=610).pack(anchor="w", pady=6)
        ui.label(win, "请核对下列全部路径。此操作需在系统回收站还原，整理历史无法撤销。",
                 13, ui.warning).pack(anchor="w", pady=(0, 10))
        bottom = tk.Frame(win, bg=ui.paper)
        bottom.pack(side="bottom", fill="x", pady=(12, 0))
        ui.button(bottom, "确认移入回收站", self.confirm, True).pack(side="right")
        back = ui.button(bottom, "取消", self.cancel_review)
        back.pack(side="right", padx=8)
        back.focus_set()
        tree = table(win, [("相对路径", 500), ("大小", 115)])
        for entry in self.pending:
            tree.insert("", "end", values=(entry.path.relative_to(self.report.root).as_posix(),
                                          "—" if entry.is_dir else size_text(entry.size)))
        fit_columns(tree, 相对路径=[e.path.relative_to(self.report.root).as_posix() for e in self.pending])

    def cancel_review(self):
        self.pending = None
        self.review_window.destroy()
        self.window.grab_set()

    def confirm(self):
        if not self.pending or self.busy:
            return
        snapshot = self.pending
        self.cancel_review()
        report = self.report
        self.run(lambda: cleanup.recycle(report, snapshot, recycle_bin.send,
                                         progress=self.progress, stop=self.cancelled.is_set),
                 self.recycled)

    def recycled(self, result):
        self.changed |= bool(result.moved)
        self.errors = result.errors
        stop = "已停止。" if result.cancelled else ""
        summary = f"{stop}已移入回收站 {len(result.moved)} 项，未完成 {len(result.errors)} 项。"
        messagebox.showinfo("回收结果", summary, parent=self.window)
        self.scan(retain_errors=True)

    def close(self):
        if self.busy:
            self.stop()
            return
        self.window.destroy()
        self.app.space = None
        self.report = None
        self.rows.clear()
        self.selected.clear()
        self.groups.clear()
        if self.changed and self.app.folder:
            self.app.refresh()
