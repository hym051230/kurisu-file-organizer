"""连接 Tk 事件循环、文件工作线程和可选的 Windows 托盘。"""

from collections import deque
from datetime import datetime
from threading import Event
from tkinter import messagebox

from . import automation, windows


class Background:
    """所有文件任务与手动整理共用单线程队列。只有主线程更新窗口。"""

    def __init__(self, app):
        self.app = app
        self.window = app.window
        self.tray = windows.Tray(self.window, self.show, self.toggle, self.quit)
        self.installed = False
        self.tasks = ()
        self.paused = False
        self.engine = automation.Engine()
        self.log = deque(maxlen=30)
        self.last = ""
        self.problem = ""
        self.future = self.timer = self.lease = None
        self.stop = Event()
        self.closing = False

    @property
    def count(self):
        return sum(task.enabled for task in self.tasks)

    def _acquire(self):
        if not self.lease:
            lease = automation.task_lease()
            lease.__enter__()
            self.lease = lease

    def _release(self):
        if self.lease:
            self.lease.__exit__(None, None, None)
            self.lease = None

    def start(self, minimized=False):
        try:
            self.tasks = automation.load_tasks()
            if self.count:
                self._acquire()
                self._install()
        except (OSError, ValueError) as exc:
            self.problem = str(exc)
        self.app.update_background()
        if minimized and not self.problem:
            if self._install():
                self.window.withdraw()
            else:
                self.show()
        elif minimized:
            self.show()
        self.timer = self.window.after(200, self.poll)

    def _install(self):
        # Explorer 重启时旧图标可能已失效，隐藏窗口前总是确认安装成功。
        self.installed = self.tray.install()
        if self.installed:
            self.tray.set_paused(self.paused)
        return self.installed

    def hide(self):
        if self._install():
            self.window.withdraw()
            self.tray.notify("红莉栖助手", "双击托盘图标可打开窗口，右键可暂停或退出。")
        else:
            messagebox.showwarning("托盘不可用", "可以最小化主窗口继续运行。", parent=self.window)

    def modal(self):
        # ttk 的下拉列表由 Tcl 创建，没有对应的 Python 控件。此时跳过本次轮询。
        try:
            return self.window.grab_current()
        except KeyError:
            return self.window

    def show(self):
        self.window.deiconify()
        self.window.lift()
        modal = self.modal()
        if modal:
            modal.lift()

    def quit(self):
        if self.app.busy or self.modal():
            self.show()
            return
        self.app.close()

    def toggle(self):
        if not self.count or self.problem:
            return
        self.paused = not self.paused
        if self.paused:
            self.stop.set()
        if self.installed:
            self.tray.set_paused(self.paused)
        self.app.update_background()

    def replace(self, tasks):
        if self.future:
            raise ValueError("正在检查文件，请稍后重试")
        tasks = automation.validate_tasks(tasks)
        # 先获得运行权，再写入启用设置。其他实例不能覆盖正在使用的任务。
        before = self.lease
        self._acquire()
        try:
            if automation.load_tasks() != self.tasks:
                raise ValueError("其他窗口已修改任务，请重新启动助手再编辑")
            automation.save_tasks(tasks)
        except Exception:
            if not before:
                self._release()
            raise
        self.tasks = tasks
        self.engine.retain(tasks)
        self.problem = self.last = ""
        if self.timer:
            self.window.after_cancel(self.timer)
            self.timer = self.window.after(100, self.poll)
        if self.count:
            self._install()
        else:
            self.paused = False
            self.engine.reset()
            if self.installed:
                self.tray.set_paused(False)
            self._release()
        self.app.update_background()

    def _record(self, events):
        for event in events:
            headline = f"移动 {event.moved} 项，异常 {len(event.errors)} 项"
            now = datetime.now().strftime("%H:%M:%S")
            self.last = f"{now}  {headline}"
            self.log.appendleft((self.last, event))
            if self.installed:
                self.tray.notify("红莉栖助手 · 自动整理", headline)
            # 不在用户已有的选择中自动加入新文件。执行前仍会检查文件身份。
            if self.app.folder == event.task.folder and event.moved:
                self.app.status.config(text="该目录已自动整理，请重新预览")

    def poll(self):
        self.timer = None
        panel = getattr(self.app, "task_panel", None)
        modal = self.modal()
        if self.future is not None and self.future.done():
            future, self.future = self.future, None
            try:
                self._record(future.result())
            except Exception as exc:
                self.problem = str(exc) or type(exc).__name__
                if self.installed:
                    self.tray.notify("自动整理已停止", "请打开自动整理面板查看原因。")
            self.app.update_background()
        elif (not self.future and not self.closing and self.count and self.lease
              and not self.paused and not self.problem and not self.app.busy
              and (not modal or panel and modal is panel.window)):
            self.stop = Event()
            self.future = self.app.worker.submit(
                self.engine.tick, self.tasks, datetime.now(), self.stop.is_set)
        if self.closing and not self.future:
            self.app.close()
        else:
            self.timer = self.window.after(150 if self.future else 5000, self.poll)

    def close(self):
        self.closing = True
        self.stop.set()
        if self.future is not None:
            return False
        if self.timer:
            self.window.after_cancel(self.timer)
        if self.installed:
            self.tray.close()
        self.tray = None
        self.app = None
        self._release()
        return True
