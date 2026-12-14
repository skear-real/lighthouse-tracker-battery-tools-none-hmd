#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装器 GUI 入口 —— 双击运行，用 Windows 原生对话框做安装向导（不依赖 tkinter）。"""
import ctypes
from ctypes import wintypes
import threading
from pathlib import Path

from setup import (APP_NAME, APP_VERSION, run_install)


# ---------------------------------------------------------------- Windows 对话框
def _msgbox(text: str, title: str, flags: int = 0x40) -> int:
    """弹消息框。flags 默认 MB_ICONINFORMATION。返回点击结果。"""
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags)


def _ask_dir(initial: str) -> str | None:
    """用 Windows 原生「浏览文件夹」对话框选目录（ctypes + SHBrowseForFolder，零依赖）。
    取消返回 None。"""
    import ctypes
    from ctypes import wintypes

    shell32 = ctypes.windll.shell32
    ole32 = ctypes.windll.ole32
    user32 = ctypes.windll.user32

    # BFFM 回调：让对话框初始定位到 initial 目录
    BFFM_SETSELECTIONW = 0x0400 + 102  # BFFM_SETSELECTIONW
    _callback = ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.LPARAM, wintypes.LPARAM)

    @_callback
    def _browse_cb(hwnd, msg, lp, data):
        if msg == 1:  # BFFM_INITIALIZED
            user32.SendMessageW(hwnd, BFFM_SETSELECTIONW, 1, initial)
        return 0

    class BROWSEINFOW(ctypes.Structure):
        _fields_ = [
            ("hwndOwner", wintypes.HWND),
            ("pidlRoot", ctypes.c_void_p),
            ("pszDisplayName", wintypes.LPWSTR),
            ("lpszTitle", wintypes.LPCWSTR),
            ("ulFlags", wintypes.UINT),
            ("lpfn", ctypes.c_void_p),
            ("lParam", wintypes.LPARAM),
            ("iImage", ctypes.c_int),
        ]

    buf = ctypes.create_unicode_buffer(260)
    title = "选择 Tracker Battery Tools 的安装目录"
    bi = BROWSEINFOW()
    bi.hwndOwner = 0
    bi.pidlRoot = None
    bi.pszDisplayName = ctypes.cast(buf, wintypes.LPWSTR)
    bi.lpszTitle = title
    # BIF_RETURNONLYFSDIRS(0x1) | BIF_NEWDIALOGSTYLE(0x40) | BIF_EDITBOX(0x10)
    # 新版样式 + 只显示文件系统目录 + 允许手动输入路径
    bi.ulFlags = 0x1 | 0x40 | 0x10
    bi.lpfn = ctypes.cast(_browse_cb, ctypes.c_void_p)
    bi.lParam = 0

    try:
        ole32.CoInitialize(None)
        pidl = shell32.SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            ole32.CoUninitialize()
            return None
        # 把 PIDL 转成路径
        ok = shell32.SHGetPathFromIDListW(pidl, buf)
        # 释放 PIDL
        ole32.CoTaskMemFree(pidl)
        ole32.CoUninitialize()
        if ok:
            return buf.value or None
        return None
    except Exception:
        try:
            ole32.CoUninitialize()
        except Exception:
            pass
        return None


def _default_dir() -> str:
    import os
    # 默认装到用户目录（%LOCALAPPDATA%\TrackerBattery），普通权限即可写，
    # 避免写 C:\Program Files 需要管理员权限导致安装失败。
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return str(Path(local) / "TrackerBattery")
    return str(Path.home() / "AppData" / "Local" / "TrackerBattery")


# ---------------------------------------------------------------- 主流程
def main() -> int:
    # 1. 欢迎
    r = _msgbox(
        f"{APP_NAME}  v{APP_VERSION}\n\n"
        "本向导将把「Tracker Battery Tools」安装到你的电脑。\n\n"
        "该软件用于实时监控 SteamVR 追踪器（VIVE/Tundra）电量，\n"
        "并可管理基站（Lighthouse）的蓝牙电源。\n\n"
        "点击「确定」继续。",
        f"{APP_NAME} 安装向导",
        0x40 | 0x1,  # MB_ICONINFORMATION | MB_OKCANCEL
    )
    if r != 1:  # 1 = IDOK
        return 0

    # 2. 选择安装目录
    install_dir = _default_dir()
    r = _msgbox(
        f"默认安装目录：\n{install_dir}\n\n"
        "点击「是」安装到默认目录，\n"
        "点击「否」浏览并选择其他文件夹。",
        f"{APP_NAME} 安装向导",
        0x24 | 0x4,  # MB_ICONQUESTION | MB_YESNO
    )
    if r == 6:  # 6 = IDYES，用默认目录
        pass
    else:       # IDNO 或其它 → 弹文件夹选择
        chosen = _ask_dir(install_dir)
        if chosen:
            install_dir = chosen
        else:
            return 0

    # 3. 确认快捷方式选项
    r = _msgbox(
        "是否创建桌面和开始菜单快捷方式？\n\n"
        "「是」= 创建快捷方式\n「否」= 仅安装程序文件",
        f"{APP_NAME} 安装向导",
        0x24 | 0x4,  # MB_ICONQUESTION | MB_YESNO
    )
    want_shortcuts = (r == 6)  # 6 = IDYES

    # 4. 执行安装
    progress_lines = []

    def prog(pct: int, text: str):
        progress_lines.append((pct, text))

    ok = run_install(
        install_dir, desktop=want_shortcuts, startmenu=want_shortcuts,
        autostart=False, prog=prog)

    if ok:
        _msgbox(
            f"安装完成！\n\n已安装到：\n{install_dir}\n\n"
            "你可以在开始菜单或桌面找到快捷方式，\n"
            "也可以通过控制面板「添加/删除程序」卸载。",
            f"{APP_NAME} 安装向导",
            0x40,
        )
    else:
        # 取最后一条进度文本作为失败原因
        err = ""
        for _pct, txt in reversed(progress_lines):
            if txt.startswith("安装失败"):
                err = txt
                break
        _msgbox(
            f"安装失败！\n\n原因：{err or '未知错误'}\n\n"
            "可能原因：目标目录无写入权限。\n"
            "请点「取消」重新选择一个可写的目录（如用户目录），\n"
            "或查看日志：%TEMP%\\tracker_installer.log",
            f"{APP_NAME} 安装向导",
            0x10,  # MB_ICONERROR
        )
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
