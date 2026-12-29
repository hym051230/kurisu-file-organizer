"""红莉栖助手。选择或拖入目录只会预览，整理和撤销都需要确认。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import gc
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import TITLE, __version__, art, dialogs, drop, profiles, tasks
from .background import Background
from .core import apply_plan, list_history, preview, undo_batch, undo_last
from .library import Library
from .space import SpacePanel
from .smart_editor import describe
from .widgets import FONT, THEMES, Style, category_color, fit_columns, size_text, system_dark, table


class Organizer:
    def __init__(self, window):
        # 多次打开界面时，旧 Tk 控件的引用环必须在主线程、文件线程启动前回收。
        gc.collect()
        self.window = window
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.folder = self.plan = None
        try:
            self.options = profiles.available()
        except (OSError, ValueError):
            self.options = profiles.PRESETS
        self.profile = self.options[0]
        self.checked = set()
        self.sort_key, self.descending = "文件名", False
        self.theme = THEMES[0]
        self.errors = ()
        self.quote = 0
        self.photo = None
        try:
            self.photo = art.picture(window, art.config_dir() / "portrait.png")
        except (OSError, ValueError, tk.TclError):
            pass
        window.title(f"{TITLE}    v{__version__}")
        height = min(770, max(635, window.winfo_screenheight() - 95))
        window.geometry(f"1060x{height}")
        window.minsize(900, 625)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<F5>", lambda _: self.refresh())
        self.drag = drop.install(window, self.open_folder)
        self.runtime = Background(self)
        self.build()
        self.timer = window.after(2500, self.check_theme)

    def check_theme(self):
        if (self.theme == THEMES[0] and not self.busy and not self.runtime.modal()
                and system_dark() != self.ui.dark):
            self.build()
        self.timer = self.window.after(2500, self.check_theme)

    def change_theme(self, _event=None):
        self.theme = self.theme_box.get()
        self.build()

    def build(self):
        for widget in self.window.winfo_children():
            widget.destroy()
        dark = system_dark() if self.theme == THEMES[0] else self.theme == "深色"
        self.ui = ui = Style(self.window, dark)
        self.icons = {}
        header = tk.Frame(self.window, bg=ui.paper, padx=22, pady=12)
        header.pack(fill="x")
        if self.photo:
            self.avatar = art.scaled(self.photo, 48, 50)
            tk.Label(header, image=self.avatar, bg=ui.paper, bd=0).pack(side="left", padx=(0, 12))
        else:
            tk.Label(header, text="004", font=("Consolas", -18, "bold"), fg=ui.accent,
                     bg=ui.tint, padx=9, pady=8).pack(side="left", padx=(0, 12))
        ui.label(header, "红莉栖助手", 21, bold=True).pack(side="left")
        ui.label(header, f"电脑文件整理工具   /   v{__version__}", 13, ui.muted).pack(side="left", padx=14)
        self.theme_box = ttk.Combobox(header, state="readonly", values=THEMES,
                                      width=9, font=(FONT, -13))
        self.theme_box.set(self.theme)
        self.theme_box.pack(side="right")
        self.theme_box.bind("<<ComboboxSelected>>", self.change_theme)
        self.photo_button = ui.button(header, "更换助手图片" if self.photo else "设置助手图片",
                                      self.change_photo)
        self.photo_button.pack(side="right", padx=10)
        self.rule_button = ui.button(header, "管理方案", self.show_rules)
        self.rule_button.pack(side="right")
        self.profile_box = ttk.Combobox(header, state="readonly", font=(FONT, -14), width=13,
                                        values=[p.name for p in self.options])
        self.profile_box.current(self.options.index(self.profile))
        self.profile_box.bind("<<ComboboxSelected>>", self.switch_profile)
        self.profile_box.pack(side="right", padx=(4, 8))
        ui.label(header, "方案", 13, ui.muted).pack(side="right")
        tk.Frame(self.window, bg=ui.edge, height=1).pack(fill="x")
        self.toolbar = tk.Frame(self.window, bg=ui.bg, padx=23, pady=8)
        self.toolbar.pack(fill="x")
        self.auto_button = ui.button(self.toolbar, "自动整理", self.show_tasks)
        self.auto_button.pack(side="left")
        self.space_button = ui.button(self.toolbar, "空间管理", self.show_space)
        self.space_button.pack(side="left", padx=(8, 0))
        self.auto_status = ui.label(self.toolbar, "", 13, ui.muted)
        self.auto_status.pack(side="left", padx=14)
        self.tray_button = ui.button(self.toolbar, "收至托盘", self.runtime.hide)
        if os.name == "nt":
            self.tray_button.pack(side="right")
        self.pause_button = ui.button(self.toolbar, "暂停全部", self.runtime.toggle)
        self.update_background()
        self.body = tk.Frame(self.window, bg=ui.bg)
        self.body.pack(expand=True, fill="both", padx=23, pady=(2, 15))
        self._build_welcome()
        self._build_preview()
        if self.folder:
            self.show_workspace()
            if self.plan:
                self.render()
        self._buttons()

    def update_background(self):
        rt = self.runtime
        status = "未启用自动任务"
        if rt.problem:
            status = "自动整理不可用，请打开任务中心查看原因"
        elif rt.count:
            status = f"{rt.count} 个任务" + ("已暂停" if rt.paused else "运行中")
            if rt.last:
                status += "    /    " + rt.last
        self.auto_status.config(text=status, fg=self.ui.warning if rt.problem else self.ui.muted)
        if rt.count and not rt.problem:
            self.pause_button.config(text="恢复全部" if rt.paused else "暂停全部")
            self.pause_button.pack(side="right", padx=8)
        else:
            self.pause_button.pack_forget()
        panel = getattr(self, "task_panel", None)
        if panel and panel.window.winfo_exists():
            panel.buttons()

    def show_tasks(self):
        self.task_panel = tasks.TaskPanel(self)

    def show_space(self):
        if not self.busy and not self.runtime.modal():
            self.runtime.stop.set()
            self.space = SpacePanel(self)

    def change_photo(self):
        path = filedialog.askopenfilename(parent=self.window, title="选择本机助手图片",
                                           filetypes=[("PNG 图片", "*.png")])
        if path:
            try:
                self.photo = art.picture(self.window, Path(path), install=True)
            except (ValueError, OSError, tk.TclError):
                messagebox.showerror("图片无法加载", "请选择可读取的 PNG，边长不超过 6000 像素，"
                                      "大小不超过 24 MB。", parent=self.window)
            else:
                self.build()

    def _build_welcome(self):
        ui = self.ui
        self.welcome = tk.Frame(self.body, bg=ui.bg)
        self.welcome.pack(fill="both", expand=True)
        bottom = tk.Frame(self.welcome, bg=ui.bg)
        bottom.pack(side="bottom", fill="x", pady=(14, 0))
        ui.label(bottom, "●  本机运行     /     整理只移动第一层文件     /     不覆盖已有文件", 13,
                 ui.muted).pack(side="left")
        ui.label(bottom, "FUTURE GADGET LAB   ·   No.004", 12, ui.muted).pack(side="right")
        panel = ui.card(self.welcome)
        panel.pack(fill="both", expand=True)
        left = tk.Frame(panel, bg="#211f23", width=445)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        if self.photo:
            self.poster = tk.Label(left, bg="#211f23", bd=0)
            self.poster.pack(expand=True, fill="both")
            self.poster.bind("<Configure>", self._resize_poster)
        else:
            badge = tk.Frame(left, bg="#211f23")
            badge.place(relx=.5, rely=.5, anchor="center")
            ui.label(badge, "LAB  MEM  /  004", 15, "#ffb46a", True).pack()
            art.meter(badge).pack(pady=25)
            ui.label(badge, "牧濑红莉栖", 24, "#fff6ec", True).pack()
            ui.label(badge, "选择本机 PNG 图片，自定义助手封面", 13, "#c7b9b5").pack(pady=14)
            ui.button(badge, "设置助手图片", self.change_photo).pack()
        right = tk.Frame(panel, bg=ui.paper)
        right.pack(fill="both", expand=True)
        center = tk.Frame(right, bg=ui.paper)
        center.place(relx=.5, rely=.5, anchor="center")
        if self.photo:
            art.meter(center).pack(anchor="w", pady=(0, 22))
        ui.label(center, "LAB MEM 004    /    MAKISE KURISU", 13, ui.accent, True).pack(anchor="w")
        ui.label(center, "今天整理哪个文件夹？", 26, bold=True).pack(anchor="w", pady=(10, 9))
        self.aside = ui.label(center, "", 14, ui.muted, justify="left", wraplength=345,
                              cursor="hand2", height=2, anchor="w")
        self.aside.pack(anchor="w")
        self.aside.bind("<Button-1>", lambda _: self.say(self.quote + 1))
        self.say(self.quote)
        self.pick = ui.button(center, "选择文件夹    →", self.choose, True)
        self.pick.config(width=29, pady=12)
        self.pick.pack(anchor="w", pady=(25, 12), fill="x")
        desc = "也可以拖入一个文件夹，先检查预览再移动。" if self.drag else "先检查预览，确认后才会移动文件。"
        ui.label(center, desc, 13, ui.muted).pack(anchor="w")
        tk.Frame(center, height=1, bg=ui.edge).pack(fill="x", pady=21)
        ui.label(center, "嵌套分类     ·     日期归档     ·     逐项撤销",
                 13, ui.muted).pack(anchor="w")

    def _resize_poster(self, event):
        self.cover = art.scaled(self.photo, max(1, event.width), max(1, event.height))
        self.poster.config(image=self.cover)

    def say(self, n):
        lines = ("先看实验结果，再决定要不要移动。\n这才是严谨的做法。", "才、才不是特意来帮你的。\n整理完记得检查世界线记录。", "就算没有时间机器，\n也能从整理历史里把文件还原。")
        self.quote = n % len(lines)
        self.aside.config(text=lines[self.quote])

    def _build_preview(self):
        ui = self.ui
        self.workspace = tk.Frame(self.body, bg=ui.bg)
        pathbar = tk.Frame(self.workspace, bg=ui.bg)
        pathbar.pack(fill="x", pady=(0, 13))
        ui.button(pathbar, "首页", self.home).pack(side="left")
        self.change = ui.button(pathbar, "更换文件夹", self.choose)
        self.change.pack(side="right")
        self.reload = ui.button(pathbar, "重新预览", self.refresh)
        self.reload.pack(side="right", padx=10)
        self.location = tk.StringVar(self.window)
        self.path_field = tk.Entry(pathbar, textvariable=self.location, state="readonly",
                                   readonlybackground=ui.bg, fg=ui.ink, bd=0, font=(FONT, -15))
        self.path_field.pack(side="left", fill="x", expand=True, padx=14)
        footer = tk.Frame(self.workspace, bg=ui.bg)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        self.history_button = ui.button(footer, "世界线记录 · 整理历史", self.browse)
        self.history_button.pack(side="left")
        self.undo_button = ui.button(footer, "撤销上次整理", self.undo)
        self.undo_button.pack(side="left", padx=8)
        self.apply_button = ui.button(footer, "整理所选", self.apply, True)
        self.apply_button.pack(side="right")
        self.status = ui.label(footer, "", 13, ui.muted)
        self.status.pack(side="right", padx=12)
        self.progress = ttk.Progressbar(self.workspace, mode="indeterminate")
        card = self.card = ui.card(self.workspace)
        card.pack(fill="both", expand=True)
        bar = tk.Frame(card, bg=ui.paper, padx=14, pady=10)
        bar.pack(fill="x")
        ui.label(bar, "整理预览", 17, bold=True).pack(side="left")
        self.summary = ui.label(bar, "", 13, ui.muted)
        self.summary.pack(side="left", padx=12)
        self.select_button = ui.button(bar, "全选", self.select_all)
        self.select_button.pack(side="right")
        self.stats_button = ui.button(bar, "空间统计", self.stats)
        self.stats_button.pack(side="right", padx=8)
        self.error_button = ui.button(bar, "异常清单", self.show_errors)
        self.chart = tk.Canvas(card, bg=ui.paper, height=6, highlightthickness=0)
        self.chart.pack(fill="x", padx=16, pady=(0, 12))
        self.chart.bind("<Configure>", lambda _: self.chart_draw())
        self.tree = table(card, [("选择", 53), ("文件名", 200), ("大小", 100),
                                 ("修改时间", 155), ("分类", 110), ("目标文件名", 210)], icons=True)
        self.tree.tag_configure("rename", foreground=ui.warning)
        self.tree.tag_configure("off", foreground=ui.muted)
        self.tree.bind("<ButtonRelease-1>", self._click)
        self.tree.bind("<Button-3>", lambda e: self.explain(self.tree.identify_row(e.y)))
        self.tree.bind("<Return>", lambda _: self.explain(self.tree.focus()))
        self.tree.bind("<space>", lambda _: self.toggle(self.tree.focus()))
        self.tree.bind("<Control-a>", lambda _: self.select_all())
        self.hint = ui.label(card, "", 15, ui.muted)
        for key in ("文件名", "大小", "修改时间", "分类"):
            self.tree.heading(key, command=lambda column=key: self.sort(column))

    def choose(self):
        selected = filedialog.askdirectory(parent=self.window, title="选择要整理的文件夹",
                                           mustexist=True)
        if selected:
            self.open_folder(Path(selected))

    def home(self):
        if not self.busy:
            self.folder = self.plan = None
            self.checked.clear()
            self.errors = ()
            self.build()

    def open_folder(self, path):
        if self.busy or self.runtime.modal():
            return
        self.folder = path
        self.errors = ()
        self.show_workspace()
        self.refresh()

    def show_workspace(self):
        self.welcome.pack_forget()
        self.workspace.pack(fill="both", expand=True)
        self.location.set(str(self.folder))
        self.path_field.xview_moveto(1)

    def refresh(self, keep_errors=False):
        if not self.folder or self.busy or self.runtime.modal():
            return
        if not keep_errors:
            self.errors = ()
        self.plan = None
        self.checked.clear()
        self.tree.delete(*self.tree.get_children())
        self.hint.place(relx=.5, rely=.59, anchor="center")
        self.hint.config(text="正在读取文件名…")
        self.summary.config(text="")
        self._run("正在预览", self._scan, self._display)

    def _scan(self):
        return preview(self.folder, profile=self.profile)

    def _run(self, text, operation, done):
        self.runtime.stop.set()
        gc.collect()
        self.busy = True
        self.status.config(text=text)
        self._buttons()
        self.latest_progress = None
        self.progress.config(mode="indeterminate", value=0)
        self.progress.pack(before=self.card, side="bottom", fill="x")
        self.progress.start(15)
        task = self.worker.submit(operation)

        def poll():
            if not task.done():
                if self.latest_progress:
                    n, total = self.latest_progress
                    self.progress.stop()
                    self.progress.config(mode="determinate", maximum=total, value=n)
                    self.status.config(text=f"{text}   {n} / {total}")
                self.window.after(45, poll)
                return
            self.progress.stop()
            self.progress.pack_forget()
            self.busy = False
            try:
                result = task.result()
            except (OSError, ValueError) as exc:
                if not self.plan:
                    self.hint.config(text="无法读取，请更换文件夹或重试")
                messagebox.showerror("操作未完成", str(exc), parent=self.window)
            else:
                done(result)
            finally:
                self._buttons()

        self.window.after(30, poll)

    def report_progress(self, n, total):
        # 工作线程只更新数据，窗口由 Tk 主线程刷新。
        self.latest_progress = (n, total)

    def _display(self, plan):
        self.plan = plan
        self.folder = plan.root
        self.checked = set(range(len(plan.items)))
        self.errors = tuple(dict.fromkeys(self.errors + plan.errors))
        self.render()

    def render(self):
        items = self.plan.items
        renamed = sum(i.source.name != i.target.name for i in items)
        self.summary.config(text=f"{len(items)} 个文件   ·   跳过 {self.plan.skipped} 项   ·   重名 {renamed} 项")
        if not items:
            self.hint.place(relx=.5, rely=.59, anchor="center")
            self.hint.config(text="当前规则下没有待整理文件")
        else:
            self.hint.place_forget()
        self.categories = [i.target.parent.relative_to(self.folder).as_posix() for i in items]
        fit_columns(self.tree, 文件名=(i.source.name for i in items),
                    分类=set(self.categories), 目标文件名=(i.target.name for i in items))
        for n, item in enumerate(items):
            kind = self.categories[n].split("/")[0]
            if kind not in self.icons:
                self.icons[kind] = art.file_icon(self.window, category_color(kind), kind)
            self.tree.insert("", "end", iid=str(n), image=self.icons[kind], values=(
                "  ✓" if n in self.checked else "  —", item.source.name, size_text(item.stamp[2]),
                dialogs.local_time(item.mtime_ns / 1e9), self.categories[n], item.target.name,
            ), tags=self._tags(n))
        self.reorder()
        self.chart_draw()

    def sort(self, key):
        if self.plan and not self.busy:
            self.descending = not self.descending if key == self.sort_key else key in ("大小", "修改时间")
            self.sort_key = key
            self.reorder()

    def reorder(self):
        items = self.plan.items
        keys = {"文件名": lambda n: items[n].source.name.casefold(),
                "大小": lambda n: items[n].stamp[2],
                "修改时间": lambda n: items[n].mtime_ns,
                "分类": lambda n: self.categories[n].casefold()}
        for key in keys:
            arrow = (" ↓" if self.descending else " ↑") if key == self.sort_key else ""
            self.tree.heading(key, text=key+arrow)
        order = sorted(range(len(items)), key=keys[self.sort_key], reverse=self.descending)
        self.tree.set_children("", *map(str, order))

    def chart_draw(self):
        self.chart.delete("all")
        if not self.plan:
            return
        groups = dialogs.totals(self.plan.items)
        size = sum(amount for name, (count, amount) in groups)
        x = 0
        for name, (_, amount) in groups:
            end = x + self.chart.winfo_width() * amount / (size or 1)
            if amount:
                self.chart.create_rectangle(x, 0, end, 6, width=0, fill=category_color(name))
            x = end

    def stats(self):
        dialogs.statistics(self.window, self.ui, self.plan.items)

    def explain(self, row):
        """使用预览快照解释规则，不重新读取或移动任何文件。"""
        if not row or not self.plan or self.busy:
            return
        item = self.plan.items[int(row)]
        match = profiles.decide(self.profile, item.source, item.stamp[2], item.mtime_ns)
        if not match:
            return
        rule = match.reason
        reason = describe(rule.when) if isinstance(rule, profiles.SmartRule) else rule
        note = "为避免同名覆盖，已为目标文件编号。" if item.source.name != item.target.name else ""
        target = item.target.relative_to(self.folder).as_posix()
        messagebox.showinfo("D-Mail  ·  分类依据",
                            f"{item.source.name}    /    {size_text(item.stamp[2])}\n"
                            f"修改时间   {dialogs.local_time(item.mtime_ns / 1e9)}\n\n"
                            f"方案   {self.profile.name}\n{reason}\n\n"
                            f"预计移至   {target}\n{note}", parent=self.window)

    def show_errors(self):
        dialogs.issues(self.window, self.ui, "需要处理的项目", self.errors)

    def _buttons(self):
        state = "disabled" if self.busy else "normal"
        for control in (self.change, self.reload, self.rule_button, self.undo_button,
                        self.history_button, self.photo_button, self.error_button,
                        self.auto_button, self.tray_button, self.space_button):
            control.config(state=state)
        self.profile_box.config(state="disabled" if self.busy else "readonly")
        self.theme_box.config(state="disabled" if self.busy else "readonly")
        active = self.plan and self.plan.items and not self.busy
        count = len(self.checked)
        self.apply_button.config(state="normal" if active and count else "disabled",
                                 text=f"整理所选  ({count})" if count else "整理所选")
        self.select_button.config(state="normal" if active else "disabled",
                                  text="取消全选" if active and count == len(self.plan.items) else "全选")
        self.stats_button.config(state="normal" if active else "disabled")
        if self.errors:
            self.error_button.config(text=f"异常清单 ({len(self.errors)})", fg=self.ui.warning)
            self.error_button.pack(side="right")
        else:
            self.error_button.pack_forget()
        if not self.busy:
            self.status.config(text="单击勾选   ·   右键查看分类依据   ·   橙色为重名编号" if active else "")

    def _tags(self, n):
        item = self.plan.items[n]
        if n not in self.checked:
            return ("off",)
        return ("rename",) if item.source.name != item.target.name else ()

    def _mark(self, n):
        self.tree.set(str(n), "选择", "  ✓" if n in self.checked else "  —")
        self.tree.item(str(n), tags=self._tags(n))

    def _click(self, event):
        if self.tree.identify_region(event.x, event.y) in ("cell", "tree"):
            self.toggle(self.tree.identify_row(event.y))

    def toggle(self, row):
        if not row or self.busy:
            return
        n = int(row)
        self.checked.symmetric_difference_update({n})
        self._mark(n)
        self._buttons()

    def select_all(self):
        if not self.plan or self.busy:
            return
        count = len(self.plan.items)
        self.checked = set() if len(self.checked) == count else set(range(count))
        for n in range(count):
            self._mark(n)
        self._buttons()

    def apply(self):
        if self.busy or not self.plan or not self.checked:
            return
        items = tuple(self.plan.items[n] for n in sorted(self.checked))
        if messagebox.askokcancel("确认整理", f"将 {len(items)} 个文件移入当前目录下的分类文件夹。\n"
                                  f"{self.folder}\n\n不会覆盖已有文件。是否继续？",
                                  parent=self.window, default="cancel"):
            plan = replace(self.plan, items=items, errors=())
            self._run("正在整理…", lambda: apply_plan(plan, self.report_progress),
                      lambda result: self._finished("整理", result))

    def undo(self):
        if self.busy or not self.folder:
            return
        if messagebox.askokcancel("确认撤销", f"撤销此目录最近一批整理？\n{self.folder}\n\n"
                                  "已修改或原位置被占用的文件会留在原处。",
                                  parent=self.window, default="cancel"):
            self._run("正在撤销…", lambda: undo_last(self.folder, self.report_progress),
                      lambda result: self._finished("撤销", result))

    def _finished(self, action, report):
        if action in ("撤销", "还原") and report.moved:
            self.runtime.engine.restored(report.moved)
        message = f"已{action} {len(report.moved)} 个文件"
        if report.errors:
            self.errors = report.errors
            messagebox.showwarning(message, f"{len(report.errors)} 项未完成。请查看预览上方的异常清单。",
                                   parent=self.window)
        else:
            messagebox.showinfo(action, message if report.moved else "没有可撤销的记录。",
                                parent=self.window)
        self.refresh(keep_errors=True)

    def browse(self):
        self._run("正在读取世界线记录", lambda: list_history(self.folder), self._history)

    def _history(self, batches):
        if not batches:
            messagebox.showinfo("整理历史", "还没有可撤销的整理记录。", parent=self.window)
            return
        self.history = dialogs.HistoryDialog(self.window, self.ui, batches, self._restore)

    def _restore(self, batch_id, selected):
        self._run("正在还原文件", lambda: undo_batch(self.folder, batch_id, selected,
                                                    self.report_progress),
                  lambda result: self._finished("还原", result))

    def switch_profile(self, _event=None):
        self.profile = self.options[self.profile_box.current()]
        self.refresh()

    def select_profile(self, options, current):
        changed = self.profile != current
        self.options, self.profile = options, current
        self.profile_box.configure(values=[p.name for p in options])
        self.profile_box.current(options.index(current))
        if changed:
            self.refresh()

    def show_rules(self):
        try:
            self.library = Library(self.window, self.ui, self.profile, self.select_profile)
        except (ValueError, OSError) as exc:
            messagebox.showerror("无法读取本机方案", str(exc), parent=self.window)

    def close(self):
        if self.busy:
            self.status.config(text="请等待当前操作完成")
            return
        if not self.runtime.close():
            self.auto_status.config(text="正在停止自动整理…")
            return
        self.window.after_cancel(self.timer)
        self.worker.shutdown(wait=True)
        self.runtime = None
        self.window.update_idletasks()
        self.window.destroy()


def main(background=False):
    root = tk.Tk()
    if background:
        root.withdraw()
    app = Organizer(root)
    app.runtime.start(minimized=background)
    root.mainloop()
