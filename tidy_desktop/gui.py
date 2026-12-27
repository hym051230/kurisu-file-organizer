"""中文桌面界面。只有用户选择目录之后才开始预览。"""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox

from .core import apply_plan, preview, undo_last
from .rules import DEFAULT_RULES, load_rules
from .widgets import (
    BG, EDGE, FONT, INK, MUTED, PAPER, TEAL, button, configure_table, fit_columns, folder_art,
    label, table,
)


def size_text(size):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            return f"{size:g} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


class Organizer:
    def __init__(self, window):
        self.window = window
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.busy = False
        self.folder = None
        self.plan = None
        self.rules = DEFAULT_RULES
        self.rule_path = None
        self.checked = set()

        window.title("Tidy Desktop  ·  文件整理")
        window.geometry("940x640")
        window.minsize(760, 510)
        window.config(bg=BG)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<F5>", lambda _: self.refresh())
        configure_table(window)
        header = tk.Frame(window, bg=PAPER, padx=26, pady=15)
        header.pack(fill="x")
        folder_art(header, small=True).pack(side="left")
        label(header, "Tidy Desktop", 21, bold=True).pack(side="left", padx=(10, 16))
        label(header, "文件整理", 15, MUTED).pack(side="left")
        self.rule_button = button(header, "分类规则", self.show_rules)
        self.rule_button.pack(side="right")
        label(header, "●  仅在本机运行", 13, TEAL).pack(side="right", padx=18)
        tk.Frame(window, bg=EDGE, height=1).pack(fill="x")

        self.body = tk.Frame(window, bg=BG)
        self.body.pack(expand=True, fill="both", padx=26, pady=23)
        self.welcome = tk.Frame(self.body, bg=PAPER, highlightthickness=1,
                                highlightbackground=EDGE)
        self.welcome.pack(fill="both", expand=True)
        center = tk.Frame(self.welcome, bg=PAPER)
        center.place(relx=0.5, rely=0.47, anchor="center")
        folder_art(center).pack()
        label(center, "选择要整理的文件夹", 25, bold=True).pack(pady=(14, 8))
        label(center, "按文件类型自动分类，预览确认后再移动。", 15, MUTED).pack()
        button(center, "  选择文件夹…  ", self.choose, True).pack(pady=(23, 0))
        label(self.welcome, "只整理第一层    ·    重名自动编号    ·    支持撤销",
              13, MUTED).pack(side="bottom", pady=24)
        self._build_preview()

    def _build_preview(self):
        self.workspace = tk.Frame(self.body, bg=BG)
        pathbar = tk.Frame(self.workspace, bg=BG)
        pathbar.pack(fill="x", pady=(0, 16))
        self.change = button(pathbar, "更换文件夹", self.choose)
        self.change.pack(side="right")
        self.reload = button(pathbar, "重新预览", self.refresh)
        self.reload.pack(side="right", padx=10)
        label(pathbar, "当前位置", 13, MUTED).pack(side="left", padx=(0, 10))
        self.location = tk.StringVar()
        self.path_field = tk.Entry(pathbar, textvariable=self.location, state="readonly",
                                   readonlybackground=BG, fg=INK, bd=0, font=(FONT, -16))
        self.path_field.pack(side="left", fill="x", expand=True)

        footer = tk.Frame(self.workspace, bg=BG)
        footer.pack(side="bottom", fill="x", pady=(16, 0))
        self.undo_button = button(footer, "撤销上次整理", self.undo)
        self.undo_button.pack(side="left")
        self.apply_button = button(footer, "整理所选", self.apply, True)
        self.apply_button.pack(side="right")
        self.status = label(footer, "", 13, MUTED)
        self.status.pack(side="right", padx=14)

        card = tk.Frame(self.workspace, bg=PAPER, highlightthickness=1,
                        highlightbackground=EDGE)
        card.pack(fill="both", expand=True)
        bar = tk.Frame(card, bg=PAPER, padx=16, pady=12)
        bar.pack(fill="x")
        label(bar, "整理预览", 17, bold=True).pack(side="left")
        self.summary = label(bar, "", 13, MUTED)
        self.summary.pack(side="left", padx=14)
        self.select_button = button(bar, "全选", self.select_all)
        self.select_button.pack(side="right")
        self.tree = table(card, [("选择", 62), ("文件名", 209), ("大小", 103),
                                 ("分类", 110), ("目标文件名", 210)])
        self.tree.tag_configure("rename", foreground="#a55712")
        self.tree.tag_configure("off", foreground="#829193")
        self.tree.bind("<ButtonRelease-1>", self._click)
        self.tree.bind("<space>", lambda _: self.toggle(self.tree.focus()))
        self.tree.bind("<Control-a>", lambda _: self.select_all())
        self.hint = label(card, "", 15, MUTED)

    def choose(self):
        selected = filedialog.askdirectory(parent=self.window, title="选择要整理的文件夹",
                                           mustexist=True)
        if selected:
            self.folder = Path(selected)
            self.welcome.pack_forget()
            self.workspace.pack(fill="both", expand=True)
            self.location.set(str(self.folder))
            self.path_field.xview_moveto(1)
            self.refresh()

    def refresh(self):
        if not self.folder or self.busy:
            return
        self.plan = None
        self.checked.clear()
        self.tree.delete(*self.tree.get_children())
        self.hint.place(relx=0.5, rely=0.59, anchor="center")
        self.hint.config(text="正在读取文件名…")
        self.summary.config(text="")
        self._run("正在预览", lambda: preview(self.folder, self.rules, exclude=self.rule_path),
                  self._display)

    def _run(self, text, operation, done):
        self.busy = True
        self.status.config(text=text)
        self._buttons()
        task = self.worker.submit(operation)

        def poll():
            if not task.done():
                self.window.after(50, poll)
                return
            self.busy = False
            self.status.config(text="")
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

        self.window.after(40, poll)

    def _display(self, plan):
        self.plan = plan
        self.folder = plan.root
        count = len(plan.items)
        renamed = sum(i.source.name != i.target.name for i in plan.items)
        self.checked = set(range(count))
        self.summary.config(text=f"{count} 个文件   ·   跳过 {plan.skipped} 项   ·   重名 {renamed} 项")
        self.hint.config(text="" if count else "当前规则下没有需要移动的文件")
        if count:
            self.hint.place_forget()
        fit_columns(self.tree, 文件名=(i.source.name for i in plan.items),
                    分类={i.target.parent.name for i in plan.items},
                    目标文件名=(i.target.name for i in plan.items))
        for n, item in enumerate(plan.items):
            self.tree.insert("", "end", iid=str(n), values=(
                "  ✓", item.source.name, size_text(item.stamp[2]),
                item.target.parent.name, item.target.name,
            ), tags=self._tags(n))
        if plan.errors:
            self._issues("部分项目无法预览", plan.errors)

    def _buttons(self):
        state = "disabled" if self.busy else "normal"
        for control in (self.change, self.reload, self.rule_button, self.undo_button):
            control.config(state=state)
        active = self.plan and self.plan.items and not self.busy
        count = len(self.checked)
        self.apply_button.config(state="normal" if active and count else "disabled",
                                 text=f"整理所选  ({count})" if count else "整理所选")
        self.select_button.config(state="normal" if active else "disabled",
                                  text="取消全选" if active and count == len(self.plan.items) else "全选")
        if not self.busy:
            self.status.config(text="点击行可切换选择，重名文件将自动编号" if active else "")

    def _tags(self, n):
        item = self.plan.items[n]
        if n not in self.checked:
            return ("off",)
        return ("rename",) if item.source.name != item.target.name else ()

    def _mark(self, n):
        self.tree.set(str(n), "选择", "  ✓" if n in self.checked else "  —")
        self.tree.item(str(n), tags=self._tags(n))

    def _click(self, event):
        if self.tree.identify_region(event.x, event.y) == "cell":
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
            self._run("正在整理…", lambda: apply_plan(plan),
                      lambda result: self._finished("整理", result))

    def undo(self):
        if self.busy or not self.folder:
            return
        if messagebox.askokcancel("确认撤销", f"撤销此目录最近一批整理？\n{self.folder}\n\n"
                                  "已修改或原位置被占用的文件会留在原处。",
                                  parent=self.window, default="cancel"):
            self._run("正在撤销…", lambda: undo_last(self.folder),
                      lambda result: self._finished("撤销", result))

    def _finished(self, action, report):
        message = f"已{action} {len(report.moved)} 个文件"
        if report.errors:
            self._issues(message, report.errors)
        else:
            messagebox.showinfo(action, message if report.moved else "没有可撤销的记录。",
                                parent=self.window)
        self.refresh()

    def _issues(self, title, errors):
        text = "\n".join(errors[:8])
        if len(errors) > 8:
            text += f"\n另有 {len(errors) - 8} 项"
        messagebox.showwarning(title, text, parent=self.window)

    def show_rules(self):
        dialog = tk.Toplevel(self.window, bg=PAPER, padx=22, pady=18)
        dialog.title("分类规则")
        dialog.transient(self.window)
        dialog.geometry("720x510")
        dialog.minsize(520, 420)
        dialog.grab_set()
        name = self.rule_path.name if self.rule_path else "默认规则"
        label(dialog, name, 17, bold=True).pack(anchor="w")
        label(dialog, '导入 UTF-8 JSON 可替换全部规则，例如  {"资料": ["pdf", "txt"]}',
              13, MUTED).pack(anchor="w", pady=(7, 16))
        actions = tk.Frame(dialog, bg=PAPER)
        actions.pack(side="bottom", fill="x", pady=(16, 0))

        def update(use_default):
            path, rules = None, DEFAULT_RULES
            if not use_default:
                file = filedialog.askopenfilename(parent=dialog, title="导入规则",
                                                  filetypes=[("JSON", "*.json")])
                if not file:
                    return
                path = Path(file)
                try:
                    rules = load_rules(path)
                except (ValueError, OSError) as exc:
                    messagebox.showerror("规则无效", str(exc), parent=dialog)
                    return
            self.rules, self.rule_path = rules, path
            self.rule_button.config(text="自定义规则" if path else "分类规则")
            dialog.destroy()
            self.refresh()

        button(actions, "恢复默认", lambda: update(True)).pack(side="left")
        button(actions, "导入规则…", lambda: update(False), True).pack(side="right")
        button(actions, "关闭", dialog.destroy).pack(side="right", padx=10)
        view = table(dialog, [("分类文件夹", 140), ("扩展名", 420)])
        for folder, extensions in self.rules.items():
            view.insert("", "end", values=(folder, "   ".join(extensions)))
        fit_columns(view, 分类文件夹=self.rules, 扩展名=("   ".join(r) for r in self.rules.values()))

    def close(self):
        if self.busy:
            self.status.config(text="请等待当前操作完成")
            return
        self.worker.shutdown(wait=False)
        self.window.destroy()


def main():
    root = tk.Tk()
    Organizer(root)
    root.mainloop()
