"""专用安装程序入口。

这个 exe 只干一件事：打开安装向导。
双击它一定进安装界面，不会先去判断「这是程序本体还是安装器」。

- Setup.exe /S            静默安装到默认目录
- Setup.exe /S /D=目录    静默安装到指定目录
"""
import os
import sys
import ctypes
import traceback
from tkinter import messagebox


def _enable_dpi():
    """安装向导自身的 DPI 感知：不开的话 150% 屏幕上整个窗口是糊的。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _main():
    _enable_dpi()
    args = [a.lower() for a in sys.argv[1:]]
    from app.setup_wizard import run_installer, silent_install

    if "/s" in args:
        sys.exit(silent_install(sys.argv[1:]))

    run_installer()


def main():
    try:
        _main()
    except Exception:  # noqa: BLE001
        err = traceback.format_exc()
        try:
            messagebox.showerror("安装程序启动失败", err)
        except Exception:
            print(err)


if __name__ == "__main__":
    main()