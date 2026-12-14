#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装向导 GUI —— 纯 ctypes 直调 user32 的原生窗口（不依赖 tkinter）。

界面（单窗口，不用连点消息框）：

    ┌────────────────────────────────────────────────┐
    │  安装 Tracker Battery Tools  1.1.0              │
    │  实时监控 SteamVR 追踪器电量，并可管理基站电源     │
    │                                                │
    │  安装位置： [ C:\\Users\\…\\TrackerBattery ] [浏览…] │
    │                                                │
    │  ☑ 创建桌面快捷方式                             │
    │  ☑ 创建开始菜单快捷方式                          │
    │                                                │
    │  [■■■■■■■■■■■■□□□□□□□□□□]                      │
    │  正在写入主程序…                                │
    │                          [ 取消 ]  [ 安装 ]     │
    └────────────────────────────────────────────────┘

历史坑：旧版用 `SHBrowseForFolderW` 却没声明 restype，ctypes 默认按 32 位
`c_long` 返回，64 位下 PIDL 指针被截断，`SHGetPathFromIDListW` 必然失败，
表现为「选完目录却直接取消安装」。本文件所有 API 都显式声明了 argtypes/restype。
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import traceback
import winreg
from ctypes import wintypes
from pathlib import Path

from setup import APP_EXE, APP_NAME, APP_VERSION, run_install

# ------------------------------------------------------------------ Win32 基础
user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
comctl32 = ctypes.WinDLL("comctl32", use_last_error=True)
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # 需要 last_error 判断占用

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)

LRESULT = ctypes.c_ssize_t


def _sig(dll, name, restype, *argtypes):
    """显式声明签名。不声明的话 64 位下 HWND/指针会被截断成 32 位。"""
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


# --- user32
RegisterClassExW = _sig(user32, "RegisterClassExW", ctypes.c_ushort,
                        ctypes.c_void_p)
CreateWindowExW = _sig(user32, "CreateWindowExW", wintypes.HWND,
                       wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                       wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, wintypes.HWND,
                       wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p)
DefWindowProcW = _sig(user32, "DefWindowProcW", LRESULT,
                      wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                      wintypes.LPARAM)
SendMessageW = _sig(user32, "SendMessageW", LRESULT,
                    wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                    wintypes.LPARAM)
PostMessageW = _sig(user32, "PostMessageW", wintypes.BOOL,
                    wintypes.HWND, wintypes.UINT, wintypes.WPARAM,
                    wintypes.LPARAM)
SetWindowTextW = _sig(user32, "SetWindowTextW", wintypes.BOOL,
                      wintypes.HWND, wintypes.LPCWSTR)
GetWindowTextW = _sig(user32, "GetWindowTextW", ctypes.c_int,
                      wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
EnableWindow = _sig(user32, "EnableWindow", wintypes.BOOL,
                    wintypes.HWND, wintypes.BOOL)
DestroyWindow = _sig(user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
ShowWindow = _sig(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND,
                  ctypes.c_int)
SetForegroundWindow = _sig(user32, "SetForegroundWindow", wintypes.BOOL,
                           wintypes.HWND)
AdjustWindowRectEx = _sig(user32, "AdjustWindowRectEx", wintypes.BOOL,
                          ctypes.POINTER(wintypes.RECT), wintypes.DWORD,
                          wintypes.BOOL, wintypes.DWORD)
GetSystemMetrics = _sig(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
GetSysColorBrush = _sig(user32, "GetSysColorBrush", wintypes.HBRUSH,
                        ctypes.c_int)
LoadImageW = _sig(user32, "LoadImageW", wintypes.HANDLE,
                  wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                  ctypes.c_int, ctypes.c_int, wintypes.UINT)
LoadCursorW = _sig(user32, "LoadCursorW", wintypes.HANDLE,
                   wintypes.HINSTANCE, ctypes.c_void_p)
MessageBoxW = _sig(user32, "MessageBoxW", ctypes.c_int,
                   wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR,
                   wintypes.UINT)
GetMessageW = _sig(user32, "GetMessageW", ctypes.c_int,
                   ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                   wintypes.UINT, wintypes.UINT)
TranslateMessage = _sig(user32, "TranslateMessage", wintypes.BOOL,
                        ctypes.POINTER(wintypes.MSG))
DispatchMessageW = _sig(user32, "DispatchMessageW", LRESULT,
                        ctypes.POINTER(wintypes.MSG))
PostQuitMessage = _sig(user32, "PostQuitMessage", None, ctypes.c_int)
SetProcessDPIAware = _sig(user32, "SetProcessDPIAware", wintypes.BOOL)
GetModuleHandleW = _sig(ctypes.windll.kernel32, "GetModuleHandleW",
                        wintypes.HMODULE, wintypes.LPCWSTR)

# --- gdi32
CreateFontW = _sig(gdi32, "CreateFontW", wintypes.HANDLE,
                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                   ctypes.c_int, wintypes.DWORD, wintypes.DWORD,
                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                   wintypes.LPCWSTR)
SetBkMode = _sig(gdi32, "SetBkMode", ctypes.c_int, wintypes.HDC, ctypes.c_int)

# --- comctl32
InitCommonControlsEx = _sig(comctl32, "InitCommonControlsEx", wintypes.BOOL,
                            ctypes.c_void_p)

# --- shell32 / ole32（文件夹选择框）
SHBrowseForFolderW = _sig(shell32, "SHBrowseForFolderW", ctypes.c_void_p,
                          ctypes.c_void_p)
SHGetPathFromIDListW = _sig(shell32, "SHGetPathFromIDListW", wintypes.BOOL,
                            ctypes.c_void_p, wintypes.LPWSTR)
CoTaskMemFree = _sig(ole32, "CoTaskMemFree", None, ctypes.c_void_p)
CoInitialize = _sig(ole32, "CoInitialize", ctypes.c_long, ctypes.c_void_p)
CoUninitialize = _sig(ole32, "CoUninitialize", None)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class INITCOMMONCONTROLSEX(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("dwICC", wintypes.DWORD)]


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


# ------------------------------------------------------------------ 常量
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
WM_SETICON = 0x0080
WM_CTLCOLORSTATIC = 0x0138
WM_APP_PROGRESS = 0x8000 + 1
WM_APP_DONE = 0x8000 + 2

WS_CHILD, WS_VISIBLE = 0x40000000, 0x10000000
WS_CAPTION, WS_SYSMENU = 0x00C00000, 0x00080000
WS_BORDER, WS_TABSTOP = 0x00800000, 0x00010000
WS_EX_APPWINDOW = 0x00040000
ES_AUTOHSCROLL = 0x0080
BS_DEFPUSHBUTTON, BS_AUTOCHECKBOX = 0x0001, 0x0003
PBS_SMOOTH = 0x01
BM_SETCHECK, BM_GETCHECK = 0x00F1, 0x00F0
BST_CHECKED = 1
PBM_SETPOS = 0x0402
SW_SHOW = 5
IDC_ARROW = 32512
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40
COLOR_BTNFACE = 15
TRANSPARENT = 1
ICC_PROGRESS_CLASS = 0x20
MB_OK, MB_OKCANCEL, MB_YESNO = 0x0, 0x1, 0x4
MB_ICONERROR, MB_ICONQUESTION = 0x10, 0x20
MB_ICONWARNING, MB_ICONINFORMATION = 0x30, 0x40
IDOK, IDYES = 1, 6
BFFM_INITIALIZED, BFFM_SETSELECTIONW = 1, 0x0400 + 102

# 控件 ID
ID_TITLE, ID_SUB, ID_LABEL = 1001, 1002, 1003
ID_PATH, ID_BROWSE = 1010, 1011
ID_DESKTOP, ID_STARTMENU = 1020, 1021
ID_STATUS, ID_PROGRESS = 1030, 1031
ID_INSTALL, ID_CANCEL = 1040, 1041

APP_TITLE = f"{APP_NAME} 安装程序"

# 控件句柄 / 字体 / 状态（WndProc 是回调，只能用模块级变量传递）
_h: dict[int, int] = {}
_fonts: list[int] = []
_hwnd_main = 0
_installing = False
_prog_text = [""]
_install_dir = ""


# ------------------------------------------------------------------ 小工具
def _msgbox(text: str, flags: int = MB_OK | MB_ICONINFORMATION,
            owner: int | None = None) -> int:
    return MessageBoxW(owner or _hwnd_main, text, APP_TITLE, flags)


def _text_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    GetWindowTextW(hwnd, buf, 1024)
    return buf.value


def _set_text(hwnd: int, text: str) -> None:
    SetWindowTextW(hwnd, text)


def _checked(hwnd: int) -> bool:
    return SendMessageW(hwnd, BM_GETCHECK, 0, 0) == BST_CHECKED


def _set_checked(hwnd: int, on: bool) -> None:
    SendMessageW(hwnd, BM_SETCHECK, BST_CHECKED if on else 0, 0)


def _set_enabled(on: bool) -> None:
    for cid in (ID_PATH, ID_BROWSE, ID_DESKTOP, ID_STARTMENU, ID_INSTALL,
                ID_CANCEL):
        EnableWindow(_h.get(cid, 0), on)


def _icon_path() -> str:
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS) / "payload" / "icon.ico"  # type: ignore[attr-defined]
    else:
        base = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
    return str(base) if base.exists() else ""


def _default_dir() -> str:
    """默认安装位置：已装过就沿用原目录，否则 %LOCALAPPDATA%\\TrackerBattery。

    装到用户目录不需要管理员权限，避免写 Program Files 失败。"""
    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TrackerBattery") as k:
            loc, _ = winreg.QueryValueEx(k, "InstallLocation")
            if loc and Path(loc).parent.exists():
                return str(loc)
    except Exception:
        pass
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return str(Path(local) / "TrackerBattery")
    return str(Path.home() / "AppData" / "Local" / "TrackerBattery")


# ------------------------------------------------------------------ 选目录
def ask_directory(initial: str) -> str | None:
    """弹出 Windows 原生「浏览文件夹」对话框，取消返回 None。"""
    cb_type = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.UINT,
                                 wintypes.LPARAM, wintypes.LPARAM)

    keep = ctypes.c_wchar_p(initial or "")  # 必须活到对话框关闭

    @cb_type
    def _cb(hwnd, msg, lp, data):  # noqa: ARG001
        if msg == BFFM_INITIALIZED and initial:
            SendMessageW(hwnd, BFFM_SETSELECTIONW, 1,
                         ctypes.cast(keep, ctypes.c_void_p).value or 0)
        return 0

    buf = ctypes.create_unicode_buffer(1024)
    bi = BROWSEINFOW()
    bi.hwndOwner = _hwnd_main
    bi.pidlRoot = None
    bi.pszDisplayName = ctypes.cast(buf, wintypes.LPWSTR)
    bi.lpszTitle = "选择安装位置（可直接在下方输入框粘贴路径）"
    # 只显示文件系统目录 + 新式对话框 + 允许手动输入路径
    bi.ulFlags = 0x1 | 0x40 | 0x10
    bi.lpfn = ctypes.cast(_cb, ctypes.c_void_p)
    bi.lParam = 0

    hr = CoInitialize(None)
    try:
        pidl = SHBrowseForFolderW(ctypes.byref(bi))
        if not pidl:
            return None
        ok = SHGetPathFromIDListW(pidl, buf)
        CoTaskMemFree(pidl)
        return buf.value or None if ok else None
    finally:
        if hr in (0, 1):  # S_OK / S_FALSE
            CoUninitialize()


# ------------------------------------------------------------------ 安装流程
def _is_file_locked(path: Path) -> bool:
    """目标 exe 是否正被占用（=程序在运行）。独占打开失败且原因是共享冲突即判定占用。"""
    if not path.exists():
        return False
    CreateFileW = _sig(kernel32, "CreateFileW", wintypes.HANDLE,
                       wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD,
                       wintypes.HANDLE)
    CloseHandle = _sig(kernel32, "CloseHandle", wintypes.BOOL,
                       wintypes.HANDLE)
    h = CreateFileW(str(path), 0x40000000, 0, None, 3, 0, None)  # GENERIC_WRITE
    if h == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
    CloseHandle(h)
    return False


def _start_install() -> None:
    global _installing, _install_dir
    raw = _text_of(_h[ID_PATH]).strip().strip('"').strip()
    if not raw:
        _msgbox("请先填写安装位置。", MB_OK | MB_ICONWARNING)
        return
    target = Path(os.path.expandvars(raw))
    if len(str(target)) < 3:
        _msgbox("安装位置不能是磁盘根目录，请选择一个文件夹。", MB_OK | MB_ICONWARNING)
        return
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write_test"
        probe.write_bytes(b"1")
        probe.unlink()
    except Exception as exc:
        _msgbox(f"这个位置无法写入：\n{target}\n\n{exc}\n\n"
                "请换一个目录（例如用户目录下的文件夹）。",
                MB_OK | MB_ICONERROR)
        return

    # 覆盖安装时目标 exe 可能正被占用（程序还开着），先关掉再装
    if _is_file_locked(target / APP_EXE):
        if _msgbox("检测到程序正在运行，安装前需要先关闭它。\n\n"
                   "是否立即关闭并继续安装？", MB_YESNO | MB_ICONQUESTION) != IDYES:
            return
        subprocess.run(["taskkill", "/F", "/IM", APP_EXE],
                       capture_output=True, timeout=20,
                       creationflags=0x08000000)  # CREATE_NO_WINDOW
        for _ in range(20):
            if not _is_file_locked(target / APP_EXE):
                break
            time.sleep(0.25)

    _install_dir = str(target)
    _installing = True
    _set_enabled(False)
    _set_text(_h[ID_INSTALL], "安装中…")
    _set_text(_h[ID_STATUS], "准备安装…")
    SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, 2, 0)

    threading.Thread(
        target=_worker,
        args=(_install_dir, _checked(_h[ID_DESKTOP]),
              _checked(_h[ID_STARTMENU])),
        daemon=True, name="install-worker").start()


def _worker(path: str, desktop: bool, startmenu: bool) -> None:
    def prog(pct: int, text: str) -> None:
        _prog_text[0] = text
        PostMessageW(_hwnd_main, WM_APP_PROGRESS, max(0, min(100, pct)), 0)

    ok = False
    try:
        ok = run_install(path, desktop=desktop, startmenu=startmenu,
                         autostart=False, prog=prog)
    except Exception as exc:  # 兜底：任何异常都要回到 UI 线程报告
        _prog_text[0] = f"安装失败：{exc}"
    PostMessageW(_hwnd_main, WM_APP_DONE, 1 if ok else 0, 0)


def _on_done(ok: bool) -> None:
    global _installing
    _installing = False
    SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, 100 if ok else 0, 0)
    if not ok:
        _set_enabled(True)
        _set_text(_h[ID_INSTALL], "安装")
        _set_text(_h[ID_STATUS], _prog_text[0] or "安装失败")
        _msgbox(f"{_prog_text[0] or '安装失败'}\n\n"
                "日志：%TEMP%\\tracker_installer.log", MB_OK | MB_ICONERROR)
        return

    _set_text(_h[ID_STATUS], "安装完成")
    _set_text(_h[ID_INSTALL], "完成")
    exe = str(Path(_install_dir) / APP_EXE)
    if _msgbox(f"安装完成！\n\n安装位置：\n{_install_dir}\n\n"
               "现在就启动它吗？", MB_YESNO | MB_ICONQUESTION) == IDYES:
        try:
            subprocess.Popen([exe], cwd=_install_dir,
                             creationflags=0x00000008)  # DETACHED_PROCESS
        except Exception as exc:
            _msgbox(f"启动失败：{exc}\n\n请手动运行：\n{exe}", MB_OK | MB_ICONERROR)
    DestroyWindow(_hwnd_main)


# ------------------------------------------------------------------ 窗口过程
def _wndproc(hwnd, msg, wparam, lparam):
    global _hwnd_main

    if msg == WM_COMMAND:
        cid = wparam & 0xFFFF
        if cid == ID_BROWSE and not _installing:
            chosen = ask_directory(_text_of(_h[ID_PATH]).strip() or _default_dir())
            if chosen:
                _set_text(_h[ID_PATH], str(Path(chosen) / "TrackerBattery")
                          if Path(chosen).name.lower() != "trackerbattery"
                          else chosen)
            return 0
        if cid == ID_INSTALL and not _installing:
            _start_install()
            return 0
        if cid == ID_CANCEL and not _installing:
            DestroyWindow(hwnd)
            return 0
        return 0

    if msg == WM_APP_PROGRESS:
        SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, int(wparam), 0)
        _set_text(_h[ID_STATUS], _prog_text[0])
        return 0

    if msg == WM_APP_DONE:
        _on_done(bool(wparam))
        return 0

    if msg == WM_CTLCOLORSTATIC:
        # 静态文本透明背景，否则会在灰色窗口上画出白底方块
        SetBkMode(wparam, TRANSPARENT)
        return GetSysColorBrush(COLOR_BTNFACE)

    if msg == WM_CLOSE:
        if _installing:
            return 0  # 安装中不许关窗
        DestroyWindow(hwnd)
        return 0

    if msg == WM_DESTROY:
        PostQuitMessage(0)
        return 0

    return DefWindowProcW(hwnd, msg, wparam, lparam)


_wndproc_ref = WNDPROC(_wndproc)  # 必须保住引用，否则回调会被 GC


# ------------------------------------------------------------------ 建界面
def _mk_font(pt: int, dpi: int, bold: bool = False) -> int:
    h = CreateFontW(-int(round(pt * dpi / 72.0)), 0, 0, 0,
                    700 if bold else 400, 0, 0, 0, 1, 0, 0, 5, 0,
                    "Microsoft YaHei UI")
    _fonts.append(h)
    return h


def _run_window() -> int:
    global _hwnd_main

    # DPI 感知：不做的话高分屏下整窗被拉伸模糊
    dpi = 96
    try:
        shcore = ctypes.WinDLL("shcore")
        shcore.SetProcessDpiAwareness.argtypes = [ctypes.c_int]
        shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
        dpi = _sig(user32, "GetDpiForSystem", wintypes.UINT)() or 96
    except Exception:
        try:
            SetProcessDPIAware()
        except Exception:
            pass
    s = dpi / 96.0

    def U(v: float) -> int:  # 逻辑像素 → 物理像素
        return int(round(v * s))

    icc = INITCOMMONCONTROLSEX(ctypes.sizeof(INITCOMMONCONTROLSEX),
                               ICC_PROGRESS_CLASS)
    InitCommonControlsEx(ctypes.byref(icc))

    hinst = GetModuleHandleW(None)
    cls = "TrackerBatterySetupWnd"
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = 0x0003  # CS_HREDRAW | CS_VREDRAW
    wc.lpfnWndProc = _wndproc_ref
    wc.hInstance = hinst
    wc.hCursor = LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
    wc.hbrBackground = GetSysColorBrush(COLOR_BTNFACE)
    wc.lpszClassName = cls
    ico = _icon_path()
    if ico:
        wc.hIcon = LoadImageW(None, ico, IMAGE_ICON, 0, 0,
                              LR_LOADFROMFILE | LR_DEFAULTSIZE)
        wc.hIconSm = LoadImageW(None, ico, IMAGE_ICON, U(16), U(16),
                                LR_LOADFROMFILE)
    if not RegisterClassExW(ctypes.byref(wc)):
        _msgbox("窗口注册失败，安装程序无法启动。", MB_OK | MB_ICONERROR)
        return 1

    # 客户区尺寸（96dpi 逻辑值）
    CW, CH = 560, 312
    style = WS_CAPTION | WS_SYSMENU
    rect = wintypes.RECT(0, 0, U(CW), U(CH))
    AdjustWindowRectEx(ctypes.byref(rect), style, False, WS_EX_APPWINDOW)
    win_w, win_h = rect.right - rect.left, rect.bottom - rect.top
    x = (GetSystemMetrics(0) - win_w) // 2
    y = (GetSystemMetrics(1) - win_h) // 3

    hwnd = CreateWindowExW(WS_EX_APPWINDOW, cls, APP_TITLE, style, x, y,
                           win_w, win_h, None, None, hinst, None)
    if not hwnd:
        _msgbox("窗口创建失败，安装程序无法启动。", MB_OK | MB_ICONERROR)
        return 1
    _hwnd_main = hwnd

    f_title = _mk_font(13, dpi, bold=True)
    f_body = _mk_font(9, dpi)

    pad = U(24)

    def ctrl(cls_name, text, cid, cx, cy, cw, ch, st=0, font=f_body):
        h = CreateWindowExW(0, cls_name, text, WS_CHILD | WS_VISIBLE | st,
                            cx, cy, cw, ch, hwnd, wintypes.HMENU(cid), hinst,
                            None)
        _h[cid] = h
        if font:
            SendMessageW(h, WM_SETFONT, font, 1)
        return h

    ctrl("STATIC", f"安装 {APP_NAME}  {APP_VERSION}", ID_TITLE,
         pad, U(18), U(CW - 48), U(28), 0x0000, f_title)
    ctrl("STATIC", "实时监控 SteamVR 追踪器（VIVE / Tundra）电量，并可管理基站电源。",
         ID_SUB, pad, U(50), U(CW - 48), U(20))
    ctrl("STATIC", "安装位置：", ID_LABEL, pad, U(96), U(78), U(22))

    edit_x = pad + U(80)
    browse_w = U(78)
    edit_w = U(CW) - pad * 2 - U(80) - browse_w - U(8)
    ctrl("EDIT", _default_dir(), ID_PATH, edit_x, U(92), edit_w, U(26),
         WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL)
    ctrl("BUTTON", "浏览…", ID_BROWSE, edit_x + edit_w + U(8), U(91),
         browse_w, U(28), WS_TABSTOP)

    _set_checked(ctrl("BUTTON", "创建桌面快捷方式", ID_DESKTOP,
                      pad, U(140), U(260), U(24), WS_TABSTOP | BS_AUTOCHECKBOX),
                 True)
    _set_checked(ctrl("BUTTON", "创建开始菜单快捷方式", ID_STARTMENU,
                      pad, U(168), U(300), U(24), WS_TABSTOP | BS_AUTOCHECKBOX),
                 True)

    ctrl("msctls_progress32", "", ID_PROGRESS, pad, U(204),
         U(CW) - pad * 2, U(14), PBS_SMOOTH)
    ctrl("STATIC", "点击「安装」开始，装到用户目录无需管理员权限。", ID_STATUS,
         pad, U(228), U(CW - 48), U(20))

    btn_w, btn_h = U(96), U(32)
    ctrl("BUTTON", "安装", ID_INSTALL,
         U(CW) - pad - btn_w, U(258), btn_w, btn_h,
         WS_TABSTOP | BS_DEFPUSHBUTTON)
    ctrl("BUTTON", "取消", ID_CANCEL,
         U(CW) - pad - btn_w - U(8) - U(88), U(258), U(88), btn_h, WS_TABSTOP)

    # 让回车触发默认按钮、Tab 顺序自然（按钮已带 WS_TABSTOP）
    ShowWindow(hwnd, SW_SHOW)
    SetForegroundWindow(hwnd)
    SendMessageW(_h[ID_PATH], 0x00B1, 0, -1)  # EM_SETSEL 全选，方便直接粘贴

    msg = wintypes.MSG()
    while True:
        r = GetMessageW(ctypes.byref(msg), None, 0, 0)
        if r <= 0:
            break
        TranslateMessage(ctypes.byref(msg))
        DispatchMessageW(ctypes.byref(msg))
    return 0


def main() -> int:
    try:
        return _run_window()
    except Exception:
        _msgbox("安装程序启动失败：\n\n" + traceback.format_exc()[-1500:],
                MB_OK | MB_ICONERROR)
        return 1


if __name__ == "__main__":
    sys.exit(main())
