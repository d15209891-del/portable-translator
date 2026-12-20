"""安装 / 卸载共用工具：路径、注册表、快捷方式、延迟删除。

全部操作都在当前用户范围内（HKCU + %LOCALAPPDATA%），不需要管理员权限。
"""
import os
import subprocess
import sys
import tempfile
import time
import winreg

APP_NAME = "便携翻译器"
APP_EXE_NAME = "便携翻译器.exe"      # 安装后的文件名（也是本 exe 的文件名）
APP_KEY = "PortableTranslator"
APP_VERSION = "1.0.0"
PUBLISHER = "PortableTranslator"

UNINSTALL_SUBKEY = (
    r"Software\Microsoft\Windows\CurrentVersion\Uninstall\PortableTranslator")

CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
NO_WINDOW_FLAGS = CREATE_NO_WINDOW | DETACHED_PROCESS

# 界面配色
ACCENT = "#0ea5e9"
ACCENT_END = "#6366f1"
DANGER = "#ef4444"
DANGER_END = "#f97316"
TXT = "#111827"
SUB = "#6b7280"
LINE = "#e5e7eb"


# ------------------------------------------------------------------ 路径
def resource_path(rel: str) -> str:
    """打包后从 _MEIPASS 取；源码运行时在 app/ 与项目根目录里找。"""
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return os.path.join(base, rel)
    here = os.path.dirname(os.path.abspath(__file__))
    for root in (here, os.path.dirname(here)):
        p = os.path.join(root, rel)
        if os.path.exists(p):
            return p
    return os.path.join(here, rel)


def default_install_dir() -> str:
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(base, "Programs", APP_KEY)


def _shell_folder(value_name: str) -> str:
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion"
                r"\Explorer\User Shell Folders") as k:
            v, _ = winreg.QueryValueEx(k, value_name)
            path = os.path.expandvars(v)
            if path:
                return path
    except OSError:
        pass
    return ""


def desktop_dir() -> str:
    return _shell_folder("Desktop") or os.path.join(os.path.expanduser("~"), "Desktop")


def start_menu_dir() -> str:
    return _shell_folder("Programs") or os.path.join(
        os.environ.get("APPDATA", ""),
        r"Microsoft\Windows\Start Menu\Programs")


def desktop_lnk() -> str:
    return os.path.join(desktop_dir(), f"{APP_NAME}.lnk")


def start_menu_lnk() -> str:
    return os.path.join(start_menu_dir(), f"{APP_NAME}.lnk")


def dir_size_kb(path: str) -> int:
    total = 0
    for root, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return max(1, total // 1024)


# ------------------------------------------------------------------ 注册表
def read_installed_dir() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_SUBKEY) as k:
            v, _ = winreg.QueryValueEx(k, "InstallLocation")
            return v or ""
    except OSError:
        return ""


def read_installed_version() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, UNINSTALL_SUBKEY) as k:
            v, _ = winreg.QueryValueEx(k, "DisplayVersion")
            return v or ""
    except OSError:
        return ""


def is_running_installed_copy() -> bool:
    """当前 exe 是否正从安装目录运行（是则应直接当主程序启动）。"""
    d = read_installed_dir()
    if not d:
        return False
    try:
        cur = os.path.normcase(os.path.abspath(sys.executable))
        target = os.path.normcase(
            os.path.abspath(os.path.join(d, os.path.basename(sys.executable))))
        return cur == target
    except OSError:
        return False


def write_uninstall_registry(install_dir: str, size_kb: int = 0) -> None:
    """写入卸载项：写完立刻出现在 设置→应用 与 程序和功能 列表里。"""
    exe = os.path.join(install_dir, APP_EXE_NAME)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, UNINSTALL_SUBKEY, 0,
                            winreg.KEY_WRITE) as k:
        winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
        winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
        winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, PUBLISHER)
        winreg.SetValueEx(k, "InstallLocation", 0, winreg.REG_SZ, install_dir)
        winreg.SetValueEx(k, "DisplayIcon", 0, winreg.REG_SZ, exe + ",0")
        # 卸载也由这个 exe 完成：带 --uninstall 参数即进入卸载界面
        winreg.SetValueEx(k, "UninstallString", 0, winreg.REG_SZ,
                          f'"{exe}" --uninstall')
        winreg.SetValueEx(k, "QuietUninstallString", 0, winreg.REG_SZ,
                          f'"{exe}" --uninstall /S')
        winreg.SetValueEx(k, "InstallDate", 0, winreg.REG_SZ, time.strftime("%Y%m%d"))
        winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, int(size_kb))
        # 告诉系统：本程序没有「修改」「修复」按钮，只保留「卸载」
        winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
        winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)


def remove_uninstall_registry() -> None:
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, UNINSTALL_SUBKEY)
    except OSError:
        pass


# ------------------------------------------------------------------ 快捷方式
def create_shortcut(lnk_path: str, target: str, workdir: str,
                    icon: str = "", desc: str = "") -> None:
    os.makedirs(os.path.dirname(lnk_path), exist_ok=True)
    script = (
        "$ws = New-Object -ComObject WScript.Shell\n"
        f'$s = $ws.CreateShortcut("{lnk_path}")\n'
        f'$s.TargetPath = "{target}"\n'
        f'$s.WorkingDirectory = "{workdir}"\n'
        f'$s.Description = "{desc or APP_NAME}"\n'
    )
    if icon:
        script += f'$s.IconLocation = "{icon}"\n'
    script += "$s.Save()\n"

    fd, ps1 = tempfile.mkstemp(suffix=".ps1")
    os.close(fd)
    try:
        with open(ps1, "w", encoding="utf-8-sig") as f:
            f.write(script)
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-File", ps1],
            capture_output=True, creationflags=CREATE_NO_WINDOW)
    finally:
        try:
            os.remove(ps1)
        except OSError:
            pass


def remove_shortcut(lnk_path: str) -> None:
    try:
        os.remove(lnk_path)
    except OSError:
        pass


# ------------------------------------------------------------------ 进程与删除
def _iter_windows_processes():
    """枚举 (pid, 父pid, 映像名)。用 Win32 API，避免依赖 wmic / psutil。

    为什么不能直接用 taskkill 按映像名过滤：程序用 PyInstaller 打包成单文件，
    运行时其实是「父进程（引导器）+ 子进程（真身）」两个同名进程。
    只按 PID 排除自己，会把父进程一起杀掉，卸载进程的退出码就变成了 1，
    Windows 会以为卸载失败。
    """
    import ctypes
    from ctypes import wintypes

    class PROCESSENTRY32(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_char * 260),
        ]

    k32 = ctypes.windll.kernel32
    snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snap == wintypes.HANDLE(-1).value:
        return []
    out = []
    entry = PROCESSENTRY32()
    entry.dwSize = ctypes.sizeof(PROCESSENTRY32)
    try:
        if not k32.Process32First(snap, ctypes.byref(entry)):
            return []
        while True:
            out.append((int(entry.th32ProcessID),
                        int(entry.th32ParentProcessID),
                        entry.szExeFile.decode("mbcs", errors="replace")))
            if not k32.Process32Next(snap, ctypes.byref(entry)):
                break
    finally:
        k32.CloseHandle(snap)
    return out


def kill_running() -> None:
    """关掉其它正在运行的实例（覆盖安装 / 卸载前调用）。

    主程序、卸载程序和 PyInstaller 的引导父进程同名，必须把「自己」和
    「父进程」都排除，否则会杀掉自己的引导器，卸载退出码变成 1。
    """
    me = os.getpid()
    try:
        procs = _iter_windows_processes()
    except Exception:  # noqa: BLE001
        procs = []
    if not procs:
        try:
            subprocess.run(
                ["taskkill", "/f",
                 "/fi", f"IMAGENAME eq {APP_EXE_NAME}",
                 "/fi", f"PID ne {me}"],
                capture_output=True, creationflags=CREATE_NO_WINDOW)
        except OSError:
            pass
        return

    parent = next((ppid for pid, ppid, _ in procs if pid == me), 0)
    target = APP_EXE_NAME.lower()
    for pid, _ppid, name in procs:
        if name.lower() != target or pid in (me, parent):
            continue
        try:
            subprocess.run(["taskkill", "/f", "/pid", str(pid)],
                           capture_output=True, creationflags=CREATE_NO_WINDOW)
        except OSError:
            pass


def schedule_delete(install_dir: str, keep_data: bool) -> None:
    """把自己所在目录交给 cmd 延迟删除（否则运行中的 exe 删不掉自己）。"""
    bat = os.path.join(tempfile.gettempdir(),
                       f"pt_uninstall_{os.getpid()}.bat")
    lines = ["@echo off",
             "ping -n 4 127.0.0.1 >nul"]
    if keep_data:
        lines.append(f'del /f /q "{os.path.join(install_dir, APP_EXE_NAME)}" 2>nul')
    else:
        lines.append(f'rmdir /s /q "{install_dir}" 2>nul')
    lines.append('del /f /q "%~f0"')
    with open(bat, "w", encoding="gbk", errors="replace") as f:
        f.write("\r\n".join(lines) + "\r\n")
    subprocess.Popen(["cmd", "/c", bat], creationflags=NO_WINDOW_FLAGS,
                     close_fds=True)


# ------------------------------------------------------------------ 画界面用
def load_banner_icon(size: int = 52):
    """用 Tk 原生 PhotoImage 读 PNG（不引入 Pillow），按整数倍缩小。"""
    import tkinter as tk
    png = resource_path(os.path.join("assets", "icon.png"))
    if not os.path.exists(png):
        return None
    try:
        img = tk.PhotoImage(file=png)
        factor = max(1, round(img.width() / size))
        if factor > 1:
            img = img.subsample(factor, factor)
        return img
    except Exception:
        return None


def gradient(canvas, w: int, h: int, c1: str, c2: str, tag: str = "") -> None:
    """在 Canvas 上画水平渐变横幅。tag 用于窗口变宽时重绘（先删后画）。"""
    r1, g1, b1 = int(c1[1:3], 16), int(c1[3:5], 16), int(c1[5:7], 16)
    r2, g2, b2 = int(c2[1:3], 16), int(c2[3:5], 16), int(c2[5:7], 16)
    for x in range(w):
        t = x / max(w - 1, 1)
        color = "#%02x%02x%02x" % (
            int(r1 + (r2 - r1) * t),
            int(g1 + (g2 - g1) * t),
            int(b1 + (b2 - b1) * t))
        canvas.create_line(x, 0, x, h, fill=color, tags=tag)


class ProgressBar:
    """扁平进度条：浅灰底 + 彩色填充。"""

    def __init__(self, parent, width: int = 540, height: int = 6,
                 color: str = ACCENT):
        import tkinter as tk
        self.color = color
        self.width = width
        self.height = height
        self.canvas = tk.Canvas(parent, width=width, height=height,
                                bg=LINE, highlightthickness=0, bd=0)
        self._bar = self.canvas.create_rectangle(0, 0, 0, height,
                                                 fill=color, width=0)

    def pack(self, **kw):
        self.canvas.pack(**kw)
        return self

    def set(self, pct: float) -> None:
        pct = max(0.0, min(100.0, pct))
        self.canvas.coords(self._bar, 0, 0, self.width * pct / 100.0, self.height)
