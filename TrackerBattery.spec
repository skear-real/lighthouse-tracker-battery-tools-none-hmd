# -*- mode: python ; coding: utf-8 -*-
from PyInstaller.utils.hooks import collect_all

datas = [('ui.html', '.'), ('assets/icon.ico', 'assets'), ('assets/icon.png', 'assets')]
binaries = []
hiddenimports = []
tmp_ret = collect_all('openvr')
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# SteamVR 悬浮面板：vr_overlay.py 是延迟导入的，必须显式声明，否则打包会漏
hiddenimports += ['vr_overlay']
# 悬浮面板用 Pillow 把界面画成 RGBA 位图
for _pkg in ('PIL',):
    try:
        tmp_ret = collect_all(_pkg)
        datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
    except Exception:
        pass

# 基站蓝牙电源控制：bleak（BLE 客户端）+ winrt 后端
for _pkg in ('bleak', 'bleak_winrt'):
    try:
        tmp_ret = collect_all(_pkg)
        datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]
    except Exception:
        pass


a = Analysis(
    ['app.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='TrackerBattery',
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
    icon=['assets/icon.ico'],
)

# onedir 模式：依赖全部收集到 dist/TrackerBattery/ 目录，启动不再解压到临时目录，
# 从根本上消除 onefile 自解压失败导致的 "Failed to start embedded python interpreter"。
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='TrackerBattery',
)
