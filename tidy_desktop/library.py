"""管理内置方案和本机方案。切换方案只重新预览，不执行整理。"""

from dataclasses import replace
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import profiles
from .editor import ARCHIVE, ProfileEditor
from .profiles import PRESETS, Profile
from .rules import load_rules
from .smart_editor import describe, format_bytes
from .widgets import FONT


def summary(profile):
    yield "修改日期归档    " + ARCHIVE[profile.archive]
    for rule in profile.smart:
        yield f"{describe(rule.when)}  →  {rule.folder}"
    for word, folder in profile.keywords:
        yield f"文件名包含「{word}」  →  {folder}"
    for size, folder in profile.sizes:
        yield f"文件大小 ≥ {' '.join(format_bytes(size))}  →  {folder}"
    for folder, ext in profile.rules.items():
        yield f"{folder}     {'   '.join(ext)}"
    if profile.exclude_files:
        yield "保留文件    " + "、".join(profile.exclude_files)
    if profile.exclude_folders:
        yield "保护目录    " + "、".join(profile.exclude_folders)


class Library:
    def __init__(self, parent, ui, current, on_change):
        self.ui, self.on_change = ui, on_change
        self.options = profiles.available()
        self.active = current if current in self.options else PRESETS[0]
        self.view = view = ui.dialog(parent, "实验方案  ·  管理分类规则", 810, 560)
        view.minsize(735, 435)
        view.protocol("WM_DELETE_WINDOW", self.close)
        view.bind("<Escape>", lambda _: self.close())
        top = tk.Frame(view, bg=ui.paper)
        top.pack(fill="x")
        ui.label(top, "分类方案", 19, bold=True).pack(side="left")
        self.choice = ttk.Combobox(top, state="readonly", width=19, font=(FONT, -14))
        self.choice.pack(side="left", padx=12)
        self.choice.bind("<<ComboboxSelected>>", lambda _: self.update())
        ui.button(top, "新建方案", self.new, True).pack(side="right")
        ui.button(top, "复制并编辑", self.copy).pack(side="right", padx=8)
        ui.button(top, "导入扩展名", self.import_rules).pack(side="right")
        self.note = ui.label(view, "", 13, ui.muted)
        self.note.pack(anchor="w", pady=(12, 16))
        footer = tk.Frame(view, bg=ui.paper)
        footer.pack(side="bottom", fill="x", pady=(15, 0))
        self.edit_button = ui.button(footer, "编辑", self.edit)
        self.edit_button.pack(side="left")
        self.remove_button = ui.button(footer, "删除方案", self.remove)
        self.remove_button.pack(side="left", padx=8)
        ui.button(footer, "使用此方案", self.use, True).pack(side="right")
        ui.button(footer, "关闭", self.close).pack(side="right", padx=10)
        scroll = ttk.Scrollbar(view)
        scroll.pack(side="right", fill="y")
        self.details = tk.Text(view, bg=ui.soft, fg=ui.ink, bd=0, padx=15, pady=13,
                               font=(FONT, -14), wrap="char", spacing3=10,
                               yscrollcommand=scroll.set)
        scroll.config(command=self.details.yview)
        self.details.pack(fill="both", expand=True)
        self.select(self.active)

    @property
    def selected(self):
        return self.options[self.choice.current()]

    def select(self, profile):
        self.choice.config(values=[p.name for p in self.options])
        self.choice.current(self.options.index(profile))
        self.update()

    def update(self):
        builtin = self.selected in PRESETS
        state = "disabled" if builtin else "normal"
        self.edit_button.config(state=state)
        self.remove_button.config(state=state)
        note = "内置方案可复制后修改。" if builtin else "本机方案仅保存在当前用户的配置目录。"
        self.note.config(text=note + "  按智能规则、关键词、大小、扩展名的顺序匹配。")
        self.details.config(state="normal")
        self.details.delete("1.0", "end")
        self.details.insert("1.0", "\n".join(summary(self.selected)))
        self.details.config(state="disabled")

    def persist(self, target, original=None):
        if profiles.available() != self.options:
            raise ValueError("其他窗口已更改方案，请重新打开管理窗口")
        saved = list(self.options[len(PRESETS):])
        if original is None:
            saved.append(target)
        elif target is None:
            saved.remove(original)
        else:
            saved[saved.index(original)] = target
        profiles.save_profiles(profiles.default_path(), saved)
        self.options = PRESETS + tuple(saved)
        self.active = target or (PRESETS[0] if self.active == original else self.active)
        self.select(self.active)
        return True

    def new(self):
        return ProfileEditor(self.view, self.ui, Profile("", {}), self.persist)

    def copy(self):
        draft = replace(self.selected, name=self.selected.name + " 副本")
        return ProfileEditor(self.view, self.ui, draft, self.persist)

    def edit(self):
        current = self.selected
        if current not in PRESETS:
            return ProfileEditor(self.view, self.ui, current, lambda p: self.persist(p, current))

    def import_rules(self):
        file = filedialog.askopenfilename(parent=self.view, title="导入 UTF-8 扩展名规则",
                                          filetypes=[("JSON", "*.json")])
        if file:
            path = Path(file)
            try:
                rules = load_rules(path)
            except (OSError, ValueError) as exc:
                messagebox.showerror("规则无效", str(exc), parent=self.view)
                return
            draft = Profile(path.stem, rules, exclude_files=(path.name,))
            return ProfileEditor(self.view, self.ui, draft, self.persist)

    def remove(self):
        current = self.selected
        if current not in PRESETS and messagebox.askyesno(
                "删除分类方案", f"删除本机方案「{current.name}」？文件和整理记录不会改变。",
                parent=self.view, default="no"):
            try:
                self.persist(None, current)
            except (OSError, ValueError) as exc:
                messagebox.showerror("删除失败", str(exc), parent=self.view)

    def use(self):
        self.active = self.selected
        self.close()

    def close(self):
        self.view.destroy()
        self.on_change(self.options, self.active)
