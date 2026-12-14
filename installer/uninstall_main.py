#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""卸载器入口 —— 双击运行，或从控制面板「卸载」调用（不依赖 tkinter）。"""
import os
import sys
import ctypes
import shutil
import subprocess
import winreg
from pathlib import Path

APP_NAME = "Tracker Battery Tools"


def confirm() -> bool:
    r = ctypes.windll.user32.MessageBoxW(
        None,
        "确定要卸载 Tracker Battery Tools 吗？\n\n"
        "这将删除程序文件、快捷方式和相关设置。",
        APP_NAME,
        0x24 | 0x4,  # MB_ICONQUESTION | MB_YESNO
    )
    return r == 6  # IDYES


def _rm(p):
    try:
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.exists(p):
            os.remove(p)
    except Exception:
        pass


def main() -> int:
    if not confirm():
        return 0

    install_dir = str(Path(sys.executable).resolve().parent)

    # 1. 结束运行中的进程
    try:
        subprocess.run(["taskkill", "/F", "/IM", "TrackerBattery.exe"],
                       capture_output=True, timeout=15)
    except Exception:
        pass

    # 2. 删快捷方式
    desktop = str(Path.home() / "Desktop")
    programs = str(Path(os.environ.get("APPDATA", str(Path.home()))) /
                   "Microsoft/Windows/Start Menu/Programs")
    for base in (desktop, programs):
        _rm(str(Path(base) / f"{APP_NAME}.lnk"))
        _rm(str(Path(base) / APP_NAME / f"{APP_NAME}.lnk"))
        try:
            p = Path(base) / APP_NAME
            if p.exists() and p.is_dir():
                shutil.rmtree(str(p), ignore_errors=True)
        except Exception:
            pass

    # 3. 删开机自启
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
                winreg.KEY_SET_VALUE) as k:
            try:
                winreg.DeleteValue(k, "TrackerBattery")
            except FileNotFoundError:
                pass
    except Exception:
        pass

    # 4. 删卸载注册表
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TrackerBattery")
    except Exception:
        pass

    # 5. 延迟删除安装目录（避免删掉正在运行的卸载器自身）
    try:
        subprocess.Popen(
            ["cmd", "/c", "ping", "127.0.0.1", "-n", "2", ">nul", "&",
             "rmdir", "/s", "/q", install_dir],
            creationflags=0x08000000, close_fds=True)
    except Exception:
        _rm(install_dir)

    ctypes.windll.user32.MessageBoxW(
        None, "卸载完成。", APP_NAME, 0x40)
    return 0


if __name__ == "__main__":
    sys.exit(main())
