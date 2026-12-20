"""安装向导：和主程序是同一个 exe，双击未安装状态下就进这里。

安装时把「自己」复制到安装目录，所以程序只有一个文件，安装 / 卸载 / 运行
三种身份都在同一个 exe 里，不需要额外的 Setup.exe 或 Uninstall.exe。
"""
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox

from . import installer_common as c

W, H = 620, 548
PAD = 30


# ------------------------------------------------------------------ 安装逻辑
def payload_exe() -> str:
    """要安装的主程序。

    专用安装器：包内带了 payload\\便携翻译器.exe，用它。
    单文件版（安装/运行合一）：包里没有 payload，就把自己复制过去。
    """
    bundled = c.resource_path(os.path.join("payload", c.APP_EXE_NAME))
    if os.path.exists(bundled):
        return bundled
    return os.path.abspath(sys.executable)


def do_install(install_dir: str, make_desktop: bool, make_menu: bool,
               cb=lambda pct, msg: None) -> None:
    src = payload_exe()
    install_dir = os.path.abspath(install_dir)
    dst = os.path.join(install_dir, c.APP_EXE_NAME)

    cb(6, "创建安装目录…")
    os.makedirs(install_dir, exist_ok=True)

    cb(24, "关闭正在运行的旧版本…")
    if os.path.exists(dst) and os.path.normcase(src) != os.path.normcase(dst):
        c.kill_running()

    cb(40, "复制主程序…")
    if os.path.normcase(src) != os.path.normcase(dst):
        shutil.copy2(src, dst)

    cb(62, "创建桌面快捷方式…")
    if make_desktop:
        c.create_shortcut(c.desktop_lnk(), dst, install_dir, dst + ",0")
    else:
        c.remove_shortcut(c.desktop_lnk())

    cb(78, "创建开始菜单快捷方式…")
    if make_menu:
        c.create_shortcut(c.start_menu_lnk(), dst, install_dir, dst + ",0")
    else:
        c.remove_shortcut(c.start_menu_lnk())

    cb(90, "注册到 Windows 应用列表…")
    c.write_uninstall_registry(install_dir, c.dir_size_kb(install_dir))

    cb(100, "安装完成")


# ------------------------------------------------------------------ 界面
class SetupWizard:
    def __init__(self, root: tk.Tk, launch_app=None):
        self.root = root
        self.launch_app = launch_app
        self.busy = False
        self.done = False
        self.installed_dir = ""

        root.title(f"{c.APP_NAME} 安装程序")
        root.resizable(False, False)
        root.configure(bg="white")
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        ico = c.resource_path(os.path.join("assets", "icon.ico"))
        if os.path.exists(ico):
            try:
                root.iconbitmap(ico)
            except tk.TclError:
                pass

        self.dir_var = tk.StringVar(
            value=c.read_installed_dir() or c.default_install_dir())
        self.desktop_var = tk.BooleanVar(value=True)
        self.menu_var = tk.BooleanVar(value=True)
        self.run_var = tk.BooleanVar(value=True)

        self._banner()
        self._body()
        self._footer()

        # 尺寸跟着内容走：150% 缩放下字体会放大，写死的 620×548 会把
        # 底部的「安装 / 取消」直接切掉，用户就点不了了
        root.update_idletasks()
        w = max(W, root.winfo_reqwidth())
        h = max(H, root.winfo_reqheight())
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{min(w, int(sw * 0.92))}x{min(h, int(sh * 0.92))}")

    # ---------------------------------------------------------- 顶部横幅
    def _banner(self):
        cv = tk.Canvas(self.root, height=92, highlightthickness=0, bd=0)
        cv.pack(fill="x")
        self._banner_cv = cv
        # 窗口宽度按内容自适应后可能大于设计宽度，渐变要跟着重画，
        # 否则右侧会留一条白边
        cv.bind("<Configure>", lambda e: self._paint_banner(e.width))

        self._icon_img = c.load_banner_icon(52)
        if self._icon_img is not None:
            cv.create_image(26, 46, image=self._icon_img, anchor="w")

        cv.create_text(96, 34, text=c.APP_NAME, anchor="w", fill="white",
                       font=("Microsoft YaHei UI", 17, "bold"))
        cv.create_text(97, 62, text=f"安装程序  ·  版本 {c.APP_VERSION}",
                       anchor="w", fill="#e0f2fe",
                       font=("Microsoft YaHei UI", 9))
        self._paint_banner(W)

    def _paint_banner(self, width):
        cv = self._banner_cv
        cv.delete("grad")
        c.gradient(cv, max(int(width), 1), 92, c.ACCENT, c.ACCENT_END, tag="grad")
        cv.tag_lower("grad")

    # ---------------------------------------------------------- 主体
    def _body(self):
        body = tk.Frame(self.root, bg="white")
        body.pack(fill="x", padx=PAD, pady=(20, 0))

        tk.Label(body, text="选择安装位置", bg="white", fg=c.TXT,
                 font=("Microsoft YaHei UI", 10, "bold")).pack(anchor="w")

        row = tk.Frame(body, bg="white")
        row.pack(fill="x", pady=(8, 4))
        self.entry = tk.Entry(row, textvariable=self.dir_var,
                              font=("Microsoft YaHei UI", 9), relief="solid",
                              bd=1, bg="#f9fafb", fg=c.TXT)
        self.entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.browse_btn = tk.Button(
            row, text="浏览…", command=self._browse, relief="flat",
            bg="#e5e7eb", fg=c.TXT, activebackground="#d1d5db",
            font=("Microsoft YaHei UI", 9), bd=0, padx=14, cursor="hand2")
        self.browse_btn.pack(side="left", padx=(8, 0), ipady=5)

        tk.Label(body, text="安装到当前用户目录，不需要管理员权限。",
                 bg="white", fg=c.SUB,
                 font=("Microsoft YaHei UI", 8)).pack(anchor="w")

        opts = tk.Frame(body, bg="white")
        opts.pack(fill="x", pady=(14, 0))
        for text, var in (("创建桌面快捷方式", self.desktop_var),
                          ("创建开始菜单快捷方式", self.menu_var),
                          ("安装完成后立即启动", self.run_var)):
            tk.Checkbutton(opts, text=text, variable=var, bg="white", fg=c.TXT,
                           activebackground="white", selectcolor="white",
                           font=("Microsoft YaHei UI", 9),
                           cursor="hand2").pack(anchor="w", pady=1)

        card = tk.Frame(body, bg="#f8fafc", highlightbackground=c.LINE,
                        highlightthickness=1)
        card.pack(fill="x", pady=(16, 0))
        tk.Label(card, text="包含内容", bg="#f8fafc", fg=c.TXT, anchor="w",
                 font=("Microsoft YaHei UI", 9, "bold")).pack(
            anchor="w", padx=14, pady=(10, 4))
        tk.Label(
            card,
            text="· 本地桌面程序，不依赖浏览器和运行环境\n"
                 "· 中 / 日 / 英 互译，源语言支持自动检测\n"
                 "· 屏幕实时翻译：框选游戏文字区，译文浮在选区上方\n"
                 "· 设置、历史、缓存都保存在安装目录的 data 文件夹",
            bg="#f8fafc", fg=c.SUB, anchor="w", justify="left",
            font=("Microsoft YaHei UI", 8)).pack(
            anchor="w", padx=14, pady=(0, 10))

    # ---------------------------------------------------------- 底部
    def _footer(self):
        foot = tk.Frame(self.root, bg="white")
        foot.pack(fill="x", side="bottom", padx=PAD, pady=(0, 22))

        self.bar = c.ProgressBar(foot, width=W - PAD * 2)
        self.bar.pack(fill="none", pady=(0, 8))

        tk.Frame(foot, bg=c.LINE, height=1).pack(fill="x", pady=(0, 10))

        row = tk.Frame(foot, bg="white")
        row.pack(fill="x")

        self.status = tk.Label(row, text="准备就绪", bg="white", fg=c.SUB,
                               font=("Microsoft YaHei UI", 9))
        self.status.pack(side="left")

        # 便携用法：不安装，直接把当前 exe 当程序运行
        if self.launch_app:
            link = tk.Label(row, text="│ 不安装，直接运行", bg="white",
                            fg="#0284c7", cursor="hand2",
                            font=("Microsoft YaHei UI", 8, "underline"))
            link.pack(side="left", padx=(10, 0))
            link.bind("<Button-1>", lambda e: self._run_portable())

        self.primary = tk.Button(
            row, text="安装", command=self._on_primary, relief="flat",
            bg=c.ACCENT, fg="white", activebackground="#0284c7",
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
    def _browse(self):
        if self.busy:
            return
        path = filedialog.askdirectory(title="选择安装位置",
                                       initialdir=self.dir_var.get() or None)
        if path:
            self.dir_var.set(os.path.normpath(path))

    def _set_progress(self, pct, msg):
        self.bar.set(pct)
        self.status.config(text=msg)

    def _run_portable(self):
        if self.busy:
            return
        launcher = self.launch_app
        self.root.destroy()
        if launcher:
            launcher()

    def _on_primary(self):
        if self.busy:
            return
        if self.done:
            self._launch_and_exit()
            return

        target = self.dir_var.get().strip().strip('"')
        if not target:
            messagebox.showwarning("提示", "请先选择安装位置", parent=self.root)
            return
        target = os.path.abspath(target)

        exe = os.path.join(target, c.APP_EXE_NAME)
        if os.path.exists(exe):
            if not messagebox.askyesno(
                    "已存在",
                    f"该目录下已有 {c.APP_EXE_NAME}，是否覆盖安装？\n\n{target}",
                    parent=self.root):
                return

        self.busy = True
        self.installed_dir = target
        self.primary.config(state="disabled", bg="#93c5fd")
        self.entry.config(state="disabled")
        self.browse_btn.config(state="disabled")
        self.cancel.config(text="停止")
        self._set_progress(2, "开始安装…")

        threading.Thread(target=self._work, args=(target,), daemon=True).start()

    def _work(self, target):
        def cb(pct, msg):
            self.root.after(0, self._set_progress, pct, msg)
        try:
            do_install(target, self.desktop_var.get(), self.menu_var.get(), cb)
        except PermissionError:
            self._set_progress(0, "安装失败：文件被占用")
            self.root.after(0, self._fail,
                            "目标文件正在被使用，请先关闭正在运行的便携翻译器再试一次。")
            return
        except Exception as e:  # noqa: BLE001
            self.root.after(0, self._fail, str(e))
            return
        self.root.after(0, self._finish)

    def _finish(self):
        self.busy = False
        self.done = True
        self._set_progress(100, "安装完成")
        self.primary.config(text="完成", state="normal", bg=c.ACCENT)
        self.cancel.config(text="取消")
        self.status.config(text="安装完成，可在「设置 → 应用」中卸载")

    def _fail(self, msg):
        self.busy = False
        self._set_progress(0, "安装失败")
        self.primary.config(state="normal", bg=c.ACCENT)
        self.entry.config(state="normal")
        self.browse_btn.config(state="normal")
        self.cancel.config(text="取消")
        messagebox.showerror("安装失败", msg, parent=self.root)

    def _launch_and_exit(self):
        exe = os.path.join(self.installed_dir, c.APP_EXE_NAME)
        if self.run_var.get() and os.path.exists(exe):
            try:
                subprocess.Popen([exe], cwd=self.installed_dir)
            except OSError:
                pass
        self.root.destroy()

    def _on_close(self):
        if self.busy:
            if not messagebox.askyesno("确认", "安装正在进行，确定要退出吗？",
                                       parent=self.root):
                return
        elif self.done:
            self._launch_and_exit()
            return
        self.root.destroy()


# ------------------------------------------------------------------ 入口
def run_installer(launch_app=None):
    root = tk.Tk()
    SetupWizard(root, launch_app=launch_app)
    root.mainloop()


def silent_install(argv) -> int:
    target = ""
    for a in argv:
        if a.upper().startswith("/D="):
            target = a[3:]
    target = target or c.default_install_dir()
    try:
        do_install(target, True, True)
    except Exception:
        return 1
    return 0