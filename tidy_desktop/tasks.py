"""本机自动整理任务的创建、查看、启用与暂停。"""

from dataclasses import replace
import os
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import automation, profiles, windows
from .widgets import FONT, table, fit_columns


MODES = {"watch": "监听新文件", "daily": "每天", "weekly": "每周"}
DAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def schedule(task):
    if task.mode == "watch":
        return "监听新文件"
    prefix = "每天" if task.mode == "daily" else DAYS[task.weekday]
    return f"{prefix}  {task.hour:02d}:{task.minute:02d}"


class TaskEditor:
    def __init__(self, panel, index=None):
        self.panel, self.index = panel, index
        app, ui = panel.app, panel.app.ui
        self.previous = panel.runtime.tasks[index] if index is not None else None
        win = self.window = ui.dialog(panel.window, "编辑自动整理任务", 620, 438)
        win.bind("<Escape>", lambda _: self.close())
        win.protocol("WM_DELETE_WINDOW", self.close)
        task = self.previous
        initial = task.folder if task else app.folder
        self.path = tk.StringVar(win, str(initial) if initial else "")
        ui.label(win, "目标文件夹", 15, bold=True).pack(anchor="w")
        line = tk.Frame(win, bg=ui.paper)
        line.pack(fill="x", pady=(6, 13))
        ui.button(line, "选择…", self.choose).pack(side="right", padx=(9, 0))
        ttk.Entry(line, textvariable=self.path, font=(FONT, -14)).pack(fill="x", pady=4)
        ui.label(win, "分类方案", 15, bold=True).pack(anchor="w")
        self.profile = ttk.Combobox(win, state="readonly", values=[p.name for p in app.options])
        self.profile.set(task.profile if task else app.profile.name)
        self.profile.pack(fill="x", pady=(6, 13))
        ui.label(win, "触发方式与本地时间", 15, bold=True).pack(anchor="w")
        timing = tk.Frame(win, bg=ui.paper)
        timing.pack(fill="x", pady=(6, 10))
        self.mode = ttk.Combobox(timing, state="readonly", values=list(MODES.values()), width=14)
        self.mode.current(list(MODES).index(task.mode) if task else 0)
        self.mode.pack(side="left")
        self.day = ttk.Combobox(timing, state="readonly", values=DAYS, width=7)
        self.day.current(task.weekday if task else 0)
        self.day.pack(side="left", padx=10)
        self.hour = ttk.Spinbox(timing, from_=0, to=23, width=4, format="%02.0f")
        self.hour.set(f"{task.hour:02}" if task else "09")
        self.hour.pack(side="left")
        ui.label(timing, "时").pack(side="left", padx=6)
        self.minute = ttk.Spinbox(timing, from_=0, to=59, width=4, format="%02.0f")
        self.minute.set(f"{task.minute:02}" if task else "00")
        self.minute.pack(side="left")
        ui.label(timing, "分").pack(side="left", padx=6)
        self.hint = ui.label(win, "", 13, ui.muted, justify="left", wraplength=540)
        self.hint.pack(anchor="w")
        self.mode.bind("<<ComboboxSelected>>", lambda _: self.sync())
        self.sync()
        bottom = tk.Frame(win, bg=ui.paper)
        bottom.pack(side="bottom", fill="x")
        self.enabled = tk.BooleanVar(win, bool(task and task.enabled))
        tk.Checkbutton(bottom, text="启用并允许自动移动文件", variable=self.enabled,
                       font=(FONT, -14), fg=ui.ink, bg=ui.paper, activebackground=ui.paper,
                       activeforeground=ui.ink, selectcolor=ui.paper).pack(side="left")
        ui.button(bottom, "保存任务", self.save, True).pack(side="right")
        ui.button(bottom, "取消", self.close).pack(side="right", padx=8)

    def choose(self):
        folder = filedialog.askdirectory(parent=self.window, title="选择要自动整理的目录", mustexist=True)
        if folder:
            self.path.set(folder)

    def sync(self):
        index = self.mode.current()
        self.day.config(state="readonly" if index == 2 else "disabled")
        for field in (self.hour, self.minute):
            field.config(state="normal" if index else "disabled")
        text = ("首次监听只登记现状。新增或修改的文件稳定至少 30 秒后才会移动。"
                if not index else "到达设定时间后检查第一层文件，稳定至少 30 秒再整理。请保持程序运行。")
        self.hint.config(text=text)

    def save(self):
        try:
            try:
                hour, minute = int(self.hour.get()), int(self.minute.get())
            except ValueError as exc:
                raise ValueError("请填写有效的小时与分钟") from exc
            folder = Path(self.path.get())
            if not folder.is_absolute() or not folder.is_dir():
                raise ValueError("请选择存在的文件夹")
            task = automation.Task(folder=folder, profile=self.profile.get(),
                                   mode=list(MODES)[self.mode.current()], hour=hour,
                                   minute=minute, weekday=self.day.current(),
                                   enabled=self.enabled.get())
            if self.panel.change(task, self.index, self.window):
                self.close()
        except (OSError, ValueError) as exc:
            messagebox.showerror("任务未保存", str(exc), parent=self.window)

    def close(self):
        self.window.destroy()
        self.panel.window.grab_set()


class TaskPanel:
    def __init__(self, app):
        self.app, self.runtime = app, app.runtime
        ui = app.ui
        self.window = win = ui.dialog(app.window, "自动整理  ·  任务中心", 870, 555)
        win.minsize(790, 480)
        top = tk.Frame(win, bg=ui.paper)
        top.pack(fill="x")
        ui.label(top, "自动整理", 20, bold=True).pack(side="left")
        ui.button(top, "＋ 新建任务", self.new, True).pack(side="right")
        self.pause = ui.button(top, "暂停全部", self.toggle)
        self.pause.pack(side="right", padx=10)
        self.hint = ui.label(win, "", 13, ui.muted, justify="left", wraplength=720)
        self.hint.pack(anchor="w", pady=(10, 16))
        bottom = tk.Frame(win, bg=ui.paper)
        bottom.pack(side="bottom", fill="x", pady=(12, 0))
        self.startup = ui.button(bottom, "开机自启", self.switch_startup)
        if os.name == "nt":
            self.startup.pack(side="left")
        ui.button(bottom, "本次运行记录", self.logs).pack(side="left", padx=9)
        ui.button(bottom, "关闭", win.destroy).pack(side="right")
        actions = tk.Frame(win, bg=ui.paper)
        actions.pack(side="bottom", fill="x", pady=(12, 0))
        self.edit = ui.button(actions, "编辑", self.edit_selected)
        self.switch = ui.button(actions, "启用", self.toggle_selected)
        self.remove = ui.button(actions, "移除任务", self.delete_selected)
        for control in (self.edit, self.switch, self.remove):
            control.pack(side="left", padx=(0, 8))
        ui.label(actions, "退出即停止，收至托盘后继续运行。", 13, ui.muted).pack(side="right")
        self.tree = table(win, [("状态", 80), ("文件夹", 386), ("分类方案", 160), ("触发方式", 130)])
        self.tree.bind("<<TreeviewSelect>>", lambda _: self.buttons())
        self.tree.bind("<Double-1>", lambda e: self.edit_selected() if self.tree.identify_row(e.y) else None)
        self.empty = ui.label(win, "尚无自动任务。选中「新建任务」开始设置。", 14, ui.muted)
        self.render()

    def render(self, index=0):
        rt = self.runtime
        self.tree.delete(*self.tree.get_children())
        for n, task in enumerate(rt.tasks):
            self.tree.insert("", "end", iid=str(n), values=(
                "已启用" if task.enabled else "已关闭", str(task.folder), task.profile, schedule(task)))
        if rt.tasks:
            self.empty.place_forget()
            fit_columns(self.tree, 文件夹=[str(t.folder) for t in rt.tasks],
                        分类方案=[t.profile for t in rt.tasks])
            row = str(min(index, len(rt.tasks) - 1))
            self.tree.selection_set(row)
            self.tree.see(row)
        else:
            self.empty.place(in_=self.tree, relx=.5, rely=.55, anchor="center")
        self.buttons()

    def selected(self):
        selection = self.tree.selection()
        return int(selection[0]) if selection else None

    def buttons(self):
        rt, n = self.runtime, self.selected()
        info = ("已暂停至本次退出，可随时恢复。" if rt.paused else
                "只整理指定目录的第一层文件。启用后将按方案自动移动，可在整理历史中撤销。")
        self.hint.config(text=rt.problem or info, fg=self.app.ui.warning if rt.problem else self.app.ui.muted)
        active = n is not None and 0 <= n < len(rt.tasks)
        for control in (self.edit, self.switch, self.remove):
            control.config(state="normal" if active else "disabled")
        self.switch.config(text="停用" if active and rt.tasks[n].enabled else "启用")
        self.pause.config(text="恢复全部" if rt.paused else "暂停全部",
                          state="normal" if rt.count and not rt.problem else "disabled")
        if os.name == "nt":
            self.startup.config(text="关闭开机自启" if windows.startup_enabled() else "开启开机自启")

    def new(self):
        return TaskEditor(self)

    def edit_selected(self):
        n = self.selected()
        if n is not None:
            return TaskEditor(self, n)

    def change(self, task, index, parent):
        if task.enabled:
            profiles.find(task.profile)
            if not messagebox.askokcancel(
                "启用自动移动", f"{task.folder}\n方案   {task.profile}    /    {schedule(task)}\n\n"
                "助手运行时会按规则移动文件，不再逐次确认。是否启用？",
                default="cancel", parent=parent):
                return False
        tasks = list(self.runtime.tasks)
        if index is None:
            index = len(tasks)
            tasks.append(task)
        else:
            tasks[index] = task
        self.runtime.replace(tasks)
        self.render(index)
        return True

    def toggle_selected(self):
        n = self.selected()
        if n is not None:
            task = self.runtime.tasks[n]
            try:
                self.change(replace(task, enabled=not task.enabled), n, self.window)
            except (OSError, ValueError) as exc:
                messagebox.showerror("任务未更新", str(exc), parent=self.window)

    def delete_selected(self):
        n = self.selected()
        if n is not None and messagebox.askyesno(
                "移除任务", "移除该自动任务？文件和历史记录均会保留。",
                default="no", parent=self.window):
            tasks = list(self.runtime.tasks)
            del tasks[n]
            try:
                self.runtime.replace(tasks)
                self.render()
            except (OSError, ValueError) as exc:
                messagebox.showerror("任务未移除", str(exc), parent=self.window)

    def toggle(self):
        self.runtime.toggle()
        self.buttons()

    def switch_startup(self):
        enable = not windows.startup_enabled()
        if enable and not messagebox.askyesno("开机自启", "每次登录 Windows 后在后台启动助手？",
                                               default="no", parent=self.window):
            return
        try:
            windows.set_startup(enable)
        except OSError as exc:
            messagebox.showerror("自启设置失败", str(exc), parent=self.window)
        self.buttons()

    def logs(self):
        ui = self.app.ui
        view = ui.dialog(self.window, "自动整理 · 本次运行记录", 720, 470)
        def close():
            view.destroy()
            self.window.grab_set()
        view.bind("<Escape>", lambda _: close())
        view.protocol("WM_DELETE_WINDOW", close)
        ui.button(view, "关闭", close).pack(side="bottom", anchor="e", pady=(10, 0))
        scroll = ttk.Scrollbar(view)
        scroll.pack(side="right", fill="y")
        area = tk.Text(view, bg=ui.soft, fg=ui.ink, wrap="char", font=(FONT, -14),
                       padx=12, pady=12, bd=0, yscrollcommand=scroll.set)
        scroll.config(command=area.yview)
        area.pack(fill="both", expand=True)
        for label, event in self.runtime.log:
            area.insert("end", f"{label}\n{event.task.folder}\n")
            for error in event.errors:
                area.insert("end", f"  {error}\n")
            area.insert("end", "\n")
        if not self.runtime.log:
            area.insert("end", "还没有自动整理记录。")
        area.config(state="disabled")
