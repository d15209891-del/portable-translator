# -*- mode: python ; coding: utf-8 -*-
"""专用安装程序打包：只含安装向导 + 主程序 payload。

产物：便携翻译器-Setup.exe（约 33MB），双击直接进安装界面。
"""

hidden = [
    "app",
    "app.installer_common",
    "app.setup_wizard",
]

a = Analysis(
    ["installer_entry.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("assets/icon.ico", "assets"),
        ("assets/icon.png", "assets"),
        ("dist/便携翻译器.exe", "payload"),
    ],
    hiddenimports=hidden,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["PIL", "PIL.Image", "requests", "urllib3", "certifi"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="便携翻译器-Setup",
    icon="assets/icon.ico",
    version="version_setup.txt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)