# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 打包配置（Windows onedir 便携版）。

构建：python tools/build_windows.py
产物：dist/DouYinCollector/DouYinCollector.exe
"""

import os

from PyInstaller.utils.hooks import collect_all

ROOT = os.path.abspath(os.getcwd())

datas = []
binaries = []
hiddenimports = []

# 这些包有的带数据文件（jieba 词典、playwright driver、ffmpeg），
# 有的带原生扩展（ctranslate2/av/tokenizers），逐个 collect 最稳。
PACKAGES = [
    "faster_whisper",
    "ctranslate2",
    "av",
    "tokenizers",
    "huggingface_hub",
    "jieba",
    "playwright",
    "openai",
    "cryptography",
    "PIL",
    "imageio_ffmpeg",
    "openpyxl",
    "requests",
]

for package in PACKAGES:
    try:
        pkg_datas, pkg_binaries, pkg_hidden = collect_all(package)
    except Exception as exc:  # noqa: BLE001 - 缺可选包不该阻断构建
        print(f"[spec] collect_all({package}) 跳过：{exc}")
        continue
    datas += pkg_datas
    binaries += pkg_binaries
    hiddenimports += pkg_hidden

# 签名器：bdms.js + sign_server.js + node_modules 必须跟着走，
# 否则打包版能扫码登录，但抓作品/评论时会报“签名件不存在”。
datas.append((os.path.join(ROOT, "utils", "bdms"), os.path.join("utils", "bdms")))

hiddenimports += [
    "playwright._impl._driver",
    "playwright.sync_api",
    "PIL._tkinter_finder",
    "sqlite3",
    "tkinter",
    "tkinter.filedialog",
    "tkinter.messagebox",
    "tkinter.ttk",
]

a = Analysis(
    ["main.py"],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "pytest",
        "matplotlib",
        "torch",
        "tensorflow",
        "scipy",
        "pandas",
        "IPython",
        "notebook",
        "PyQt5",
        "PySide6",
    ],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="DouYinCollector",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="DouYinCollector",
)
