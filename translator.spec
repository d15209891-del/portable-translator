# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：单文件、窗口模式、绿色便携
hidden = [
    "app",
    "app.config",
    "app.service",
    "app.ocr",
    "app.overlay",
    "app.gui",
    "app.engines",
    "app.engines.base",
    "app.engines.google",
    "app.engines.mymemory",
    "app.engines.deepl",
    "app.engines.openai_compat",
    "app.engines.doubao",
    "app.engines.baidu",
    "app.engines.offline_cache",
    "app.engines.auto_chain",
    "app.langdetect",
    "app.installer_common",
    "app.setup_wizard",
    "app.uninstall_wizard",
    "PIL.ImageGrab",
    "PIL.ImageOps",
    "PIL.ImageEnhance",
]

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("assets/icon.ico", "assets"),
        ("assets/icon.png", "assets"),
        ("app/ocr_winrt.ps1", "app"),
    ],
    hiddenimports=hidden,
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="便携翻译器",
    icon="assets/icon.ico",
    version="version_app.txt",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=False,          # 窗口程序，不弹黑控制台
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
