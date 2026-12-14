# -*- mode: python ; coding: utf-8 -*-
# 安装器打包：内嵌 onedir 主程序文件夹 + 图标，产出 TrackerBattery-Setup.exe
from pathlib import Path

# 主程序是 onedir 结构（整个文件夹），安装时把文件夹内容解压到目标目录
payload_dir = Path('..').resolve() / 'dist' / 'TrackerBattery'
payload_ico = Path('..').resolve() / 'assets' / 'icon.ico'
payload_uni = Path('..').resolve() / 'installer' / 'dist' / 'uninstall.exe'

# datas 用 (源, 目标) 形式：把 onedir 文件夹整体打进 payload/app/
# PyInstaller 会自动递归收集目录内所有文件
datas = [
    (str(payload_dir), 'payload/app'),
    (str(payload_ico), 'payload'),
    (str(payload_uni), 'payload'),
]

a = Analysis(
    ['installer_main.py'],
    pathex=['.'],
    binaries=[],
    datas=datas,
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['openvr', 'bleak', 'bleak_winrt', 'numpy', 'pandas'],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='TrackerBattery-Setup',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=[str(Path('..').resolve() / 'assets' / 'icon.ico')],
)
