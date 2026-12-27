"""编辑单个分类方案。在用户确认前，所有更改都保存在窗口中。"""

import re
import tkinter as tk
from tkinter import messagebox, ttk

from .profiles import Profile, validate
from .smart_editor import UNITS, SmartEditor, describe, format_bytes, parse_bytes
from .widgets import FONT, fit_columns, table


ARCHIVE = {
    "none": "不按日期归档",
    "year": "年   ·   2026",
    "month": "年月   ·   2026-03",
    "year_month": "年 / 月   ·   2026 / 03",
}
SECTIONS = {
    "smart": ("智能规则", "匹配条件", "可组合多项条件，按列表顺序匹配。目标目录最多支持三级。"),
    "keywords": ("关键词", "文件名包含", "按列表顺序匹配文件名中的文字，不区分大小写。"),
    "sizes": ("文件大小", "大小下限（含）", "包含下限，自动从大到小匹配。1 MB 等于 1,024 KB。"),
    "rules": ("扩展名", "扩展名", "不区分大小写。多段扩展名优先，例如 .tar.gz 优先于 .gz。"),
}


def _close(window, previous):
    window.destroy()
    if previous is not None and previous.winfo_exists():
        previous.grab_set()


class _RowEditor:
    """添加或编辑一行简单规则。"""

    def __init__(self, parent, ui, key, row, on_save):
        self.key, self.on_save = key, on_save
        self.previous = parent.grab_current()
        title = ("添加" if row is None else "编辑") + SECTIONS[key][0] + "规则"
        win = self.window = ui.dialog(parent, title, 530, 286)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda _: self.cancel())

        folder, value, unit = "", "", "MB"
        if row is not None:
            if key == "rules":
                folder, value = row[0], ", ".join(row[1])
            elif key == "sizes":
                folder = row[1]
                value, unit = format_bytes(row[0])
            else:
                value, folder = row
        self.folder = tk.StringVar(win, folder)
        self.value = tk.StringVar(win, value)
        self.unit = tk.StringVar(win, unit)
        ui.label(win, "目标文件夹", bold=True).pack(anchor="w", pady=(0, 6))
        first = ttk.Entry(win, textvariable=self.folder)
        first.pack(fill="x")
        ui.label(win, SECTIONS[key][1], bold=True).pack(anchor="w", pady=(14, 6))
        line = tk.Frame(win, bg=ui.paper)
        line.pack(fill="x")
        if key == "sizes":
            ttk.Combobox(line, state="readonly", values=tuple(UNITS), width=6,
                         textvariable=self.unit).pack(side="right", padx=(9, 0))
        second = ttk.Entry(line, textvariable=self.value)
        second.pack(fill="x")
        hints = {
            "rules": "用逗号或空格分隔，例如 jpg, png, tar.gz。前面的点可省略。",
            "keywords": "输入一段文字，例如 发票。通配符在这里按普通文字匹配。",
            "sizes": "可输入小数，例如 1.5 MB。换算成字节后须为整数。",
        }
        ui.label(win, hints[key], 13, ui.muted).pack(anchor="w", pady=6)
        actions = tk.Frame(win, bg=ui.paper)
        actions.pack(side="bottom", fill="x")
        ui.button(actions, "确定", self.save, True).pack(side="right")
        ui.button(actions, "取消", self.cancel).pack(side="right", padx=8)
        for entry in (first, second):
            entry.bind("<Return>", lambda _: self.save())
        first.focus_set()

    def save(self):
        folder, value = self.folder.get().strip(), self.value.get().strip()
        try:
            if self.key == "rules":
                row = folder, tuple(filter(None, re.split(r"[,，、;\s；]+", value)))
            elif self.key == "sizes":
                row = parse_bytes(value, self.unit.get()), folder
            else:
                row = value, folder
            self.on_save(row)
        except ValueError as exc:
            messagebox.showerror("请检查规则", str(exc), parent=self.window)
            return
        self.cancel()

    def cancel(self):
        _close(self.window, self.previous)


class _Section:
    def __init__(self, book, ui, key, rows):
        self.key, self.ui, self.rows = key, ui, list(rows)
        self.frame = tk.Frame(book, bg=ui.paper, padx=12, pady=13)
        title, self.column, hint = SECTIONS[key]
        book.add(self.frame, text=title)
        ui.label(self.frame, hint, 13, ui.muted).pack(anchor="w", pady=(0, 11))
        bar = tk.Frame(self.frame, bg=ui.paper)
        bar.pack(side="bottom", fill="x", pady=(12, 0))
        ui.button(bar, "＋ 添加规则", self.edit).pack(side="left")
        self.edit_btn = ui.button(bar, "编辑", self.edit_selected)
        self.edit_btn.pack(side="left", padx=8)
        self.delete_btn = ui.button(bar, "移除", self.remove)
        self.delete_btn.pack(side="left")
        self.ordered = key in ("smart", "keywords")
        if self.ordered:
            self.down = ui.button(bar, "下移", lambda: self.move(1))
            self.down.pack(side="right")
            self.up = ui.button(bar, "上移", lambda: self.move(-1))
            self.up.pack(side="right", padx=8)
        self.tree = table(self.frame, [("顺序", 60), ("目标文件夹", 170), (self.column, 350)], 5)
        self.tree.bind("<<TreeviewSelect>>", lambda _: self._buttons())
        self.tree.bind("<Return>", lambda _: self.edit_selected())
        self.tree.bind("<Double-1>", self._double_click)
        self.tree.bind("<Delete>", lambda _: self.remove())
        self.empty = ui.label(self.frame, "尚未设置" + title + "规则", 14, ui.muted)
        self.render()

    def _double_click(self, event):
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_region(event.x, event.y) == "cell":
            self.edit(int(row))

    def _values(self, row):
        if self.key == "smart":
            return row.folder, describe(row.when)
        if self.key == "rules":
            return row[0], "   ".join(row[1])
        if self.key == "sizes":
            return row[1], " ".join(format_bytes(row[0]))
        return row[1], row[0]

    def render(self, index=None):
        self.tree.delete(*self.tree.get_children())
        values = [self._values(row) for row in self.rows]
        for n, (folder, text) in enumerate(values):
            self.tree.insert("", "end", iid=str(n), values=(n + 1, folder, text))
        if values:
            self.empty.place_forget()
            fit_columns(self.tree, **{"目标文件夹": [v[0] for v in values],
                                      self.column: [v[1] for v in values]})
            if index is not None:
                row = str(min(index, len(values) - 1))
                self.tree.selection_set(row)
                self.tree.focus(row)
                self.tree.see(row)
        else:
            self.empty.place(in_=self.tree, relx=.5, rely=.6, anchor="center")
        self._buttons()

    def _selected(self):
        rows = self.tree.selection()
        return int(rows[0]) if rows else None

    def _buttons(self):
        n = self._selected()
        state = "normal" if n is not None else "disabled"
        self.edit_btn.config(state=state)
        self.delete_btn.config(state=state)
        if self.ordered:
            self.up.config(state="normal" if n is not None and n > 0 else "disabled")
            last = len(self.rows) - 1
            self.down.config(state="normal" if n is not None and n < last else "disabled")

    def _put(self, index, row):
        rows = self.rows.copy()
        if index is None:
            index = len(rows)
            rows.append(row)
        else:
            rows[index] = row
        # 整组校验可发现重复的扩展名、关键词和大小下限，不污染原草稿。
        if self.key == "rules":
            if len(dict(rows)) != len(rows):
                raise ValueError("文件夹重复，请编辑已有分类")
            profile = validate(Profile("编辑", dict(rows)))
            self.rows = list(profile.rules.items())
        else:
            profile = validate(Profile("编辑", {}, **{self.key: tuple(rows)}))
            self.rows = list(getattr(profile, self.key))
            if self.key == "sizes":
                index = self.rows.index(row)
        self.render(index)
        return True

    def edit(self, index=None):
        row = None if index is None else self.rows[index]
        parent = self.frame.winfo_toplevel()

        def update(value):
            return self._put(index, value)

        if self.key == "smart":
            return SmartEditor(parent, self.ui, update, rule=row)
        return _RowEditor(parent, self.ui, self.key, row, update)

    def edit_selected(self):
        index = self._selected()
        if index is not None:
            return self.edit(index)

    def move(self, step):
        index = self._selected()
        if self.ordered and index is not None and 0 <= index + step < len(self.rows):
            self.rows.insert(index + step, self.rows.pop(index))
            self.render(index + step)

    def remove(self):
        index = self._selected()
        if index is not None:
            self.rows.pop(index)
            self.render(index)


class ProfileEditor:
    def __init__(self, parent, ui, initial: Profile, on_save):
        self.on_save = on_save
        self.previous = parent.grab_current()
        height = min(590, max(490, parent.winfo_screenheight() - 105))
        width = min(820, max(680, parent.winfo_screenwidth() - 70))
        win = self.window = ui.dialog(parent, "编辑分类方案", width, height)
        win.minsize(660, 470)
        win.protocol("WM_DELETE_WINDOW", self.cancel)
        win.bind("<Escape>", lambda _: self.cancel())

        bar = tk.Frame(win, bg=ui.paper)
        bar.pack(fill="x")
        self.name = tk.StringVar(win, initial.name)
        ui.label(bar, "方案名称", bold=True).pack(side="left", padx=(0, 10))
        self.archive = ttk.Combobox(bar, state="readonly", values=tuple(ARCHIVE.values()), width=19)
        self.archive.current(tuple(ARCHIVE).index(initial.archive))
        self.archive.pack(side="right")
        ui.label(bar, "按修改日期归档", bold=True).pack(side="right", padx=(20, 10))
        name = ttk.Entry(bar, textvariable=self.name)
        name.pack(fill="x")
        ui.label(win, "先跳过排除项，再按智能规则、关键词、文件大小、扩展名的顺序匹配。命中后停止。",
                 13, ui.muted).pack(anchor="w", pady=(12, 16))

        footer = tk.Frame(win, bg=ui.paper)
        footer.pack(side="bottom", fill="x", pady=(14, 0))
        ui.button(footer, "保存方案", self.save, True).pack(side="right")
        ui.button(footer, "取消", self.cancel).pack(side="right", padx=9)
        ui.label(footer, "保存方案不会移动文件。", 13, ui.muted).pack(side="left")
        self.book = ttk.Notebook(win)
        self.book.pack(fill="both", expand=True)
        self.panels = {}
        for key in SECTIONS:
            rows = initial.rules.items() if key == "rules" else getattr(initial, key)
            self.panels[key] = _Section(self.book, ui, key, rows)
        exclusions = tk.Frame(self.book, bg=ui.paper, padx=12, pady=13)
        self.book.add(exclusions, text="排除项")
        self.files = self._patterns(exclusions, ui, "文件名或通配符",
                                    "每行一项，例如 *.tmp 或 草稿?.pdf", initial.exclude_files)
        self.folders = self._patterns(exclusions, ui, "文件夹名称",
                                      "每行一个名称，保护该目录及其子目录", initial.exclude_folders)
        first = next((p for p in self.panels.values() if p.rows), self.panels["rules"])
        self.book.select(first.frame)
        self.original = self._profile()
        name.focus_set()

    @staticmethod
    def _patterns(parent, ui, title, hint, values):
        area = tk.Frame(parent, bg=ui.paper)
        area.pack(side="left", fill="both", expand=True, padx=6)
        ui.label(area, title, bold=True).pack(anchor="w")
        ui.label(area, hint, 13, ui.muted).pack(anchor="w", pady=(5, 10))
        field = tk.Text(area, font=(FONT, -14), width=22, height=5, wrap="none",
                        bg=ui.paper, fg=ui.ink, insertbackground=ui.ink, undo=True,
                        highlightbackground=ui.edge, highlightcolor=ui.accent,
                        highlightthickness=1, bd=0, padx=8, pady=7, spacing3=5)
        scroll = ttk.Scrollbar(area, command=field.yview)
        scroll.pack(side="right", fill="y")
        field.config(yscrollcommand=scroll.set)
        field.pack(fill="both", expand=True)
        field.insert("1.0", "\n".join(values))
        return field

    def _profile(self):
        def lines(widget):
            return tuple(s.strip() for s in widget.get("1.0", "end-1c").splitlines() if s.strip())

        return Profile(
            self.name.get(), dict(self.panels["rules"].rows),
            keywords=tuple(self.panels["keywords"].rows),
            sizes=tuple(self.panels["sizes"].rows),
            archive=tuple(ARCHIVE)[self.archive.current()],
            exclude_files=lines(self.files), exclude_folders=lines(self.folders),
            smart=tuple(self.panels["smart"].rows),
        )

    def save(self):
        try:
            if self.on_save(validate(self._profile())) is True:
                _close(self.window, self.previous)
        except (ValueError, OSError) as exc:
            messagebox.showerror("方案尚未保存", str(exc), parent=self.window)

    def cancel(self):
        if self._profile() != self.original and not messagebox.askyesno(
                "放弃修改", "方案尚未保存。要放弃本次修改吗？", parent=self.window, default="no"):
            return
        _close(self.window, self.previous)
