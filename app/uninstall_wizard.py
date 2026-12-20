"""卸载界面：由 设置→应用→卸载 调用（命令行带 --uninstall）。

和主程序是同一个 exe，所以卸载完成后要靠 cmd 延迟删除自己所在目录。
"""
import os
import sys
import threading
import tkinter as tk
from tkinter import messagebox

from . import installer_common as c

W, H = 620, 404
PAD = 30


# ------------------------------------------------------------------ 卸载逻辑
def resolve_install_dir() -> str:
    """优先读注册表；没有则用当前 exe 所在目录。"""
    d = c.read_installed_dir()
    if d and os.path.isdir(d):
        return d
    return os.path.dirname(os.path.abspath(sys.executable))


def do_uninstall(install_dir: str, keep_data: bool,
                 cb=lambda pct, msg: None) -> None:
    install_dir = os.path.abspath(install_dir)

    cb(8, "关闭正在运行的程序…")
    c.kill_running()

    cb(28, "删除快捷方式…")
    c.remove_shortcut(c.desktop_lnk())
    c.remove_shortcut(c.start_menu_lnk())

    cb(48, "从 Windows 应用列表移除…")
    c.remove_uninstall_registry()

    cb(70, "删除程序文件…")
    c.schedule_delete(install_dir, keep_data)

    cb(100, "卸载完成")


# ------------------------------------------------------------------ 界面
class UninstallWizard:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.busy = False
        self.done = False
        self.install_dir = resolve_install_dir()
        self.version = c.read_installed_version() or c.APP_VERSION

        root.title(f"卸载 {c.APP_NAME}")
        root.resizable(False, False)
        root.configure(bg="white")
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        ico = c.resource_path(os.path.join("assets", "icon.ico"))
        if os.path.exists(ico):
            try:
                root.iconbitmap(ico)
            except tk.TclError:
                pass

        self.keep_var = tk.BooleanVar(value=False)

        self._banner()
        self._body()
        self._footer()

        # 同安装向导：按内容定尺寸，避免高 DPI 下按钮被切掉
        root.update_idletasks()
        w = max(W, root.winfo_reqwidth())
        h = max(H, root.winfo_reqheight())
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{min(w, int(sw * 0.92))}x{min(h, int(sh * 0.92))}")

    def _banner(self):
        cv = tk.Canvas(self.root, height=92, highlightthickness=0, bd=0)
        cv.pack(fill="x")
        self._banner_cv = cv
        cv.bind("<Configure>", lambda e: self._paint_banner(e.width))

        self._icon_img = c.load_banner_icon(52)
        if self._icon_img is not None:
            cv.create_image(26, 46, image=self._icon_img, anchor="w")

        cv.create_text(96, 34, text=f"卸载 {c.APP_NAME}", anchor="w", fill="white",
                       font=("Microsoft YaHei UI", 17, "bold"))
        cv.create_text(97, 62, text=f"版本 {self.version}  ·  从这台电脑移除",
                       anchor="w", fill="#fee2e2",
                       font=("Microsoft YaHei UI", 9))
        self._paint_banner(W)

    def _paint_banner(self, width):
        cv = self._banner_cv
        cv.delete("grad")
        c.gradient(cv, max(int(width), 1), 92, c.DANGER, c.DANGER_END, tag="grad")
        cv.tag_lower("grad")

    def _body(self):
        body = tk.Frame(self.root, bg="white")
        body.pack(fill="x", padx=PAD, pady=(20, 0))

        tk.Label(body, text=f"即将卸载 {c.APP_NAME}", bg="white", fg=c.TXT,
                 font=("Microsoft YaHei UI", 11, "bold")).pack(anchor="w")
        tk.Label(body, text="会删除程序文件、桌面和开始菜单快捷方式，"
                            "并从 Windows 应用列表里移除。",
                 bg="white", fg=c.SUB, justify="left",
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(6, 12))

        tk.Label(body, text="安装位置", bg="white", fg=c.SUB,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")
        tk.Label(body, text=self.install_dir or "（未找到安装目录）",
                 bg="#f9fafb", fg=c.TXT, anchor="w", justify="left",
                 relief="solid", bd=1, wraplength=W - PAD * 2 - 16,
                 font=("Microsoft YaHei UI", 9),
                 padx=8, pady=6).pack(fill="x", pady=(4, 14))

        tk.Checkbutton(
            body, text="保留我的设置和翻译历史（data 文件夹）", variable=self.keep_var,
            bg="white", fg=c.TXT, activebackground="white", selectcolor="white",
            font=("Microsoft YaHei UI", 9), cursor="hand2").pack(anchor="w")

        tk.Label(body, text="卸载前会先关闭正在运行的便携翻译器。",
                 bg="white", fg=c.SUB,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w", pady=(8, 0))

    def _footer(self):
        foot = tk.Frame(self.root, bg="white")
        foot.pack(fill="x", side="bottom", padx=PAD, pady=(0, 22))

        self.bar = c.ProgressBar(foot, width=W - PAD * 2, color=c.DANGER)
        self.bar.pack(fill="none", pady=(0, 8))

        tk.Frame(foot, bg=c.LINE, height=1).pack(fill="x", pady=(0, 10))

        row = tk.Frame(foot, bg="white")
        row.pack(fill="x")

        self.status = tk.Label(row, text="准备就绪", bg="white", fg=c.SUB,
                               font=("Microsoft YaHei UI", 9))
        self.status.pack(side="left")

        self.primary = tk.Button(
            row, text="卸载", command=self._on_primary, relief="flat",
            bg=c.DANGER, fg="white", activebackground="#dc2626",
            activeforeground="white", font=("Microsoft YaHei UI", 10, "bold"),
            bd=0, padx=26, pady=7, cursor="hand2")
        self.primary.pack(side="right", ipady=2)

        self.cancel = tk.Button(
            row, text="取消", command=self._on_close, relief="flat",
            bg="white", fg=c.SUB, activebackground="#f3f4f6",
            font=("Microsoft YaHei UI", 10), bd=0, padx=18, pady=7,
            cursor="hand2")
        self.cancel.pack(side="right", padx=(0, 8), ipady=2)

    # ---------------------------------------------------------- 交互
    def _set_progress(self, pct, msg):
        self.bar.set(pct)
        self.status.config(text=msg)

    def _on_primary(self):
        if self.busy:
            return
        if not os.path.isdir(self.install_dir):
            messagebox.showwarning("提示", "没有找到安装目录，可能已经被删除了。",
                                   parent=self.root)
            return
        if not messagebox.askyesno("确认卸载",
                                   f"确定要从这台电脑卸载 {c.APP_NAME} 吗？",
                                   parent=self.root):
            return

        self.busy = True
        self.primary.config(state="disabled", bg="#fca5a5")
        self.cancel.config(state="disabled")
        self._set_progress(3, "开始卸载…")
        threading.Thread(target=self._work, daemon=True).start()

    def _work(self):
        def cb(pct, msg):
            self.root.after(0, self._set_progress, pct, msg)
        try:
            do_uninstall(self.install_dir, self.keep_var.get(), cb)
        except Exception as e:  # noqa: BLE001
            self.root.after(0, self._fail, str(e))
            return
        self.root.after(0, self._finish)

    def _finish(self):
        self.busy = False
        self.done = True
        msg = "已卸载" if not self.keep_var.get() else "已卸载，data 文件夹已保留"
        self._set_progress(100, msg)
        self.status.config(text=msg)
        self.primary.config(text="完成", state="normal", bg=c.DANGER,
                            command=self.root.destroy)
        self.root.after(1200, self.root.destroy)

    def _fail(self, msg):
        self.busy = False
        self._set_progress(0, "卸载失败")
        self.primary.config(state="normal", bg=c.DANGER)
        self.cancel.config(state="normal")
        messagebox.showerror("卸载失败", msg, parent=self.root)

    def _on_close(self):
        if self.busy:
            return
        self.root.destroy()


# ------------------------------------------------------------------ 入口
def run_uninstall(silent: bool = False):
    if silent:
        code = 0
        try:
            do_uninstall(resolve_install_dir(), keep_data=False)
        except Exception:  # noqa: BLE001
            code = 1
            try:
                import tempfile
                import traceback
                with open(os.path.join(tempfile.gettempdir(), "pt_uninst_err.log"),
                          "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc() + "\n")
            except OSError:
                pass
        # 卸载时程序自己被安排删除，解释器正常收尾会访问已删除的文件，
        # 导致进程退出码变成 1（Windows 会当成卸载失败）。这里直接退出。
        os._exit(code)
    root = tk.Tk()
    UninstallWizard(root)
    root.mainloop()