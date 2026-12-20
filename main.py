"""便携翻译器入口。

同一个 exe 三种身份：
1. 已安装目录里双击        → 正常启动翻译器
2. 安装目录以外双击        → 打开安装向导（下载完直接双击就是安装界面）
3. 带 --uninstall 参数     → 打开卸载界面（Windows 应用列表点「卸载」走这里）

其他参数：
    --portable        跳过安装判断，直接运行（便携用法）
    /S                静默安装
    /D=目录           静默安装到指定目录
    --uninstall /S    静默卸载
"""
import ctypes
import os
import sys
import traceback

from tkinter import messagebox


def _enable_dpi():
    """让选区坐标与截屏物理像素对齐，避免高 DPI 屏幕下错位。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _launch_app():
    _enable_dpi()
    from app.gui import run
    run()


def _main():
    # 安装/卸载向导也要开 DPI 感知，否则 150% 缩放下整个窗口会被系统
    # 位图拉伸，看起来发虚（这一步必须在创建任何 Tk 窗口之前）
    _enable_dpi()
    args = [a.lower() for a in sys.argv[1:]]

    try:
        from app import installer_common as ic
    except Exception:  # noqa: BLE001
        # 安装模块异常时至少保证主程序可用
        _launch_app()
        return

    # 1) 卸载
    if "--uninstall" in args or "/uninstall" in args:
        from app.uninstall_wizard import run_uninstall
        run_uninstall(silent="/s" in args)
        return

    # 2) 已在安装目录里 → 直接当主程序跑（便携模式同理）
    if ic.is_running_installed_copy() or "--portable" in args:
        _launch_app()
        return

    # 3) 静默安装
    if "/s" in args:
        from app.setup_wizard import silent_install
        sys.exit(silent_install(sys.argv[1:]))

    # 4) 默认：打开安装向导
    from app.setup_wizard import run_installer
    run_installer(launch_app=_launch_app)


def main():
    try:
        _main()
    except Exception:  # noqa: BLE001
        err = traceback.format_exc()
        try:
            messagebox.showerror("启动失败", err)
        except Exception:
            print(err)


if __name__ == "__main__":
    main()