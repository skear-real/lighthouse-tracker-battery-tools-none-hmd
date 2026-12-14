#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装向导 GUI —— 纯 ctypes 直调 user32 的原生窗口（不依赖 tkinter）。

界面（单窗口，不用连点消息框）：

    ┌──────────────────────────────────────────────────────┐
    │  Tracker Battery Tools   [中文][English][日本語][한국어] │
    │  实时监控 SteamVR 追踪器电量，并可管理基站电源            │
    │                                                      │
    │  安装位置： [ C:\\Users\\…\\TrackerBattery ]  [浏览…]        │
    │                                                      │
    │  ☑ 创建桌面快捷方式                                     │
    │  ☑ 创建开始菜单快捷方式                                  │
    │                                                      │
    │  [■■■■■■■■■■■■□□□□□□□□□□]                            │
    │  正在写入主程序…                                        │
    │                                [ 取消 ]  [ 安装 ]       │
    └──────────────────────────────────────────────────────┘

语言：中文 / English / 日本語 / 한국어，**默认英文**，选择记在
`HKCU\\Software\\TrackerBattery\\SetupLang`，下次运行沿用。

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

from setup import APP_EXE, APP_NAME, run_install

# ------------------------------------------------------------------ 文案
LANGS = ("en", "zh", "ja", "ko")
LANG_LABEL = {"en": "English", "zh": "中文", "ja": "日本語", "ko": "한국어"}

I18N: dict[str, dict[str, str]] = {
    "en": {
        "win_title": "Tracker Battery Tools Setup",
        "subtitle": "Monitor SteamVR tracker (VIVE / Tundra) battery levels and "
                    "control base station power.",
        "lbl_path": "Install location:",
        "browse": "Browse…",
        "chk_desktop": "Create a desktop shortcut",
        "chk_startmenu": "Create a Start Menu shortcut",
        "status_ready": "Click Install to begin. Installing into your user "
                        "folder needs no admin rights.",
        "btn_install": "Install",
        "btn_installing": "Installing…",
        "btn_cancel": "Cancel",
        "btn_done": "Finish",
        "status_prepare": "Preparing…",
        "status_done": "Installation complete",
        "browse_title": "Choose the install folder",
        "err_no_path": "Please enter an install location first.",
        "err_root": "The install location cannot be a drive root. "
                    "Please pick a folder.",
        "err_unwritable": "This location is not writable:\n{path}\n\n{err}\n\n"
                          "Please choose another folder "
                          "(for example one under your user folder).",
        "ask_close": "Tracker Battery Tools is currently running.\n\n"
                     "Close it now and continue the installation?",
        "done_ask": "Installation complete!\n\nInstalled to:\n{path}\n\n"
                    "Launch it now?",
        "launch_failed": "Could not launch the app:\n{err}\n\n"
                         "Please start it manually:\n{path}",
        "log_hint": "Log: %TEMP%\\tracker_installer.log",
        "p_read": "Reading installation files…",
        "p_mkdir": "Creating install folder…",
        "p_copy": "Copying program files…",
        "p_icon": "Writing icon…",
        "p_uninstaller": "Writing uninstaller…",
        "p_registry": "Registering uninstall info…",
        "p_desktop": "Creating desktop shortcut…",
        "p_startmenu": "Creating Start Menu shortcut…",
        "p_autostart": "Enabling autostart…",
        "p_finish": "Finishing…",
        "p_failed": "Installation failed",
    },
    "zh": {
        "win_title": "Tracker Battery Tools 安装程序",
        "subtitle": "实时监控 SteamVR 追踪器（VIVE / Tundra）电量，并可管理基站电源。",
        "lbl_path": "安装位置：",
        "browse": "浏览…",
        "chk_desktop": "创建桌面快捷方式",
        "chk_startmenu": "创建开始菜单快捷方式",
        "status_ready": "点击「安装」开始，装到用户目录无需管理员权限。",
        "btn_install": "安装",
        "btn_installing": "安装中…",
        "btn_cancel": "取消",
        "btn_done": "完成",
        "status_prepare": "准备安装…",
        "status_done": "安装完成",
        "browse_title": "选择安装位置（可直接在下方输入框粘贴路径）",
        "err_no_path": "请先填写安装位置。",
        "err_root": "安装位置不能是磁盘根目录，请选择一个文件夹。",
        "err_unwritable": "这个位置无法写入：\n{path}\n\n{err}\n\n"
                          "请换一个目录（例如用户目录下的文件夹）。",
        "ask_close": "检测到程序正在运行，安装前需要先关闭它。\n\n"
                     "是否立即关闭并继续安装？",
        "done_ask": "安装完成！\n\n安装位置：\n{path}\n\n现在就启动它吗？",
        "launch_failed": "启动失败：\n{err}\n\n请手动运行：\n{path}",
        "log_hint": "日志：%TEMP%\\tracker_installer.log",
        "p_read": "读取安装内容…",
        "p_mkdir": "创建安装目录…",
        "p_copy": "写入主程序…",
        "p_icon": "写入图标…",
        "p_uninstaller": "写入卸载器…",
        "p_registry": "注册卸载信息…",
        "p_desktop": "创建桌面快捷方式…",
        "p_startmenu": "创建开始菜单快捷方式…",
        "p_autostart": "设置开机自启…",
        "p_finish": "完成…",
        "p_failed": "安装失败",
    },
    "ja": {
        "win_title": "Tracker Battery Tools セットアップ",
        "subtitle": "SteamVR トラッカーの残量を表示し、"
                    "ベースステーションの電源も操作できます。",
        "lbl_path": "インストール先：",
        "browse": "参照…",
        "chk_desktop": "デスクトップにショートカットを作成",
        "chk_startmenu": "スタートメニューにショートカットを作成",
        "status_ready": "「インストール」をクリックしてください。"
                        "ユーザーフォルダーなら管理者権限は不要です。",
        "btn_install": "インストール",
        "btn_installing": "インストール中…",
        "btn_cancel": "キャンセル",
        "btn_done": "完了",
        "status_prepare": "準備中…",
        "status_done": "インストール完了",
        "browse_title": "インストール先のフォルダーを選択",
        "err_no_path": "インストール先を入力してください。",
        "err_root": "ドライブのルートにはインストールできません。"
                    "フォルダーを選択してください。",
        "err_unwritable": "この場所には書き込めません：\n{path}\n\n{err}\n\n"
                          "別のフォルダー（ユーザーフォルダーなど）を"
                          "選択してください。",
        "ask_close": "Tracker Battery Tools が実行中です。\n\n"
                     "終了してインストールを続けますか？",
        "done_ask": "インストールが完了しました。\n\nインストール先：\n{path}"
                    "\n\n今すぐ起動しますか？",
        "launch_failed": "起動できませんでした：\n{err}\n\n"
                         "手動で実行してください：\n{path}",
        "log_hint": "ログ：%TEMP%\\tracker_installer.log",
        "p_read": "ファイルを読み込み中…",
        "p_mkdir": "フォルダーを作成中…",
        "p_copy": "プログラムを書き込み中…",
        "p_icon": "アイコンを書き込み中…",
        "p_uninstaller": "アンインストーラーを書き込み中…",
        "p_registry": "アンインストール情報を登録中…",
        "p_desktop": "デスクトップにショートカットを作成中…",
        "p_startmenu": "スタートメニューにショートカットを作成中…",
        "p_autostart": "自動起動を設定中…",
        "p_finish": "完了処理中…",
        "p_failed": "インストールに失敗しました",
    },
    "ko": {
        "win_title": "Tracker Battery Tools 설치 프로그램",
        "subtitle": "SteamVR 트래커(VIVE / Tundra) 배터리 잔량을 표시하고 "
                    "베이스 스테이션 전원을 제어합니다.",
        "lbl_path": "설치 위치:",
        "browse": "찾아보기…",
        "chk_desktop": "바탕 화면 바로 가기 만들기",
        "chk_startmenu": "시작 메뉴 바로 가기 만들기",
        "status_ready": "「설치」를 클릭하세요. 사용자 폴더에는 관리자 권한이 "
                        "필요 없습니다.",
        "btn_install": "설치",
        "btn_installing": "설치 중…",
        "btn_cancel": "취소",
        "btn_done": "완료",
        "status_prepare": "준비 중…",
        "status_done": "설치 완료",
        "browse_title": "설치할 폴더 선택",
        "err_no_path": "설치 위치를 입력하세요.",
        "err_root": "드라이브 루트에는 설치할 수 없습니다. 폴더를 선택하세요.",
        "err_unwritable": "이 위치에 쓸 수 없습니다:\n{path}\n\n{err}\n\n"
                          "다른 폴더(예: 사용자 폴더)를 선택하세요.",
        "ask_close": "Tracker Battery Tools가 실행 중입니다.\n\n"
                     "종료하고 설치를 계속할까요?",
        "done_ask": "설치가 완료되었습니다!\n\n설치 위치:\n{path}\n\n"
                    "지금 실행할까요?",
        "launch_failed": "실행하지 못했습니다:\n{err}\n\n"
                         "직접 실행하세요:\n{path}",
        "log_hint": "로그: %TEMP%\\tracker_installer.log",
        "p_read": "설치 파일을 읽는 중…",
        "p_mkdir": "설치 폴더를 만드는 중…",
        "p_copy": "프로그램 파일을 쓰는 중…",
        "p_icon": "아이콘을 쓰는 중…",
        "p_uninstaller": "제거 프로그램을 쓰는 중…",
        "p_registry": "제거 정보를 등록하는 중…",
        "p_desktop": "바탕 화면 바로 가기를 만드는 중…",
        "p_startmenu": "시작 메뉴 바로 가기를 만드는 중…",
        "p_autostart": "자동 시작을 설정하는 중…",
        "p_finish": "마무리 중…",
        "p_failed": "설치 실패",
    },
}

_lang = "en"
LANG_KEY = r"Software\TrackerBattery"


def T(key: str, **kw) -> str:
    """取当前语言文案，缺失时回落英文。"""
    table = I18N.get(_lang) or I18N["en"]
    text = table.get(key) or I18N["en"].get(key) or key
    return text.format(**kw) if kw else text


def load_lang() -> str:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, LANG_KEY) as k:
            v, _ = winreg.QueryValueEx(k, "SetupLang")
            if v in LANGS:
                return v
    except Exception:
        pass
    return "en"  # 默认英文


def save_lang(code: str) -> None:
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, LANG_KEY) as k:
            winreg.SetValueEx(k, "SetupLang", 0, winreg.REG_SZ, code)
    except Exception:
        pass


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
GetModuleHandleW = _sig(kernel32, "GetModuleHandleW", wintypes.HMODULE,
                        wintypes.LPCWSTR)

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
WS_BORDER, WS_TABSTOP, WS_GROUP = 0x00800000, 0x00010000, 0x00020000
WS_EX_APPWINDOW = 0x00040000
ES_AUTOHSCROLL = 0x0080
BS_DEFPUSHBUTTON, BS_AUTOCHECKBOX = 0x0001, 0x0003
BS_AUTORADIOBUTTON, BS_PUSHLIKE = 0x0009, 0x1000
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
ID_LANG_BASE = 1050  # 1050..1053 依次对应 LANGS

# 控件句柄 / 字体 / 状态（WndProc 是回调，只能用模块级变量传递）
_h: dict[int, int] = {}
_fonts: list[int] = []
_hwnd_main = 0
_installing = False
_finished = False
_prog_key = ["", ""]     # [进度 key, 失败详情]
_install_dir = ""


# ------------------------------------------------------------------ 小工具
def _msgbox(text: str, flags: int = MB_OK | MB_ICONINFORMATION,
            owner: int | None = None) -> int:
    return MessageBoxW(owner or _hwnd_main, text, T("win_title"), flags)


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
    ids = [ID_PATH, ID_BROWSE, ID_DESKTOP, ID_STARTMENU, ID_INSTALL, ID_CANCEL]
    ids += [ID_LANG_BASE + i for i in range(len(LANGS))]
    for cid in ids:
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


# ------------------------------------------------------------------ 语言
def _apply_lang() -> None:
    """把当前语言刷到所有控件上（不重建控件，只改文本）。"""
    _set_text(_hwnd_main, T("win_title"))
    for key, cid in (("subtitle", ID_SUB), ("lbl_path", ID_LABEL),
                     ("browse", ID_BROWSE), ("chk_desktop", ID_DESKTOP),
                     ("chk_startmenu", ID_STARTMENU)):
        _set_text(_h[cid], T(key))
    if not _installing:
        _set_text(_h[ID_INSTALL],
                  T("btn_done") if _finished else T("btn_install"))
        _set_text(_h[ID_CANCEL], T("btn_cancel"))
        if not _finished:
            _set_text(_h[ID_STATUS], T("status_ready"))


def _switch_lang(code: str) -> None:
    global _lang
    if code not in LANGS:
        return
    _lang = code
    save_lang(code)
    _apply_lang()
    # 选中态由 BS_AUTORADIOBUTTON 自己维护，这里再同步一次更稳
    for i, lc in enumerate(LANGS):
        _set_checked(_h[ID_LANG_BASE + i], lc == code)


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
    bi.lpszTitle = T("browse_title")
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
        _msgbox(T("err_no_path"), MB_OK | MB_ICONWARNING)
        return
    target = Path(os.path.expandvars(raw))
    if len(str(target)) < 3:
        _msgbox(T("err_root"), MB_OK | MB_ICONWARNING)
        return
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write_test"
        probe.write_bytes(b"1")
        probe.unlink()
    except Exception as exc:
        _msgbox(T("err_unwritable", path=target, err=exc), MB_OK | MB_ICONERROR)
        return

    # 覆盖安装时目标 exe 可能正被占用（程序还开着），先关掉再装
    if _is_file_locked(target / APP_EXE):
        if _msgbox(T("ask_close"), MB_YESNO | MB_ICONQUESTION) != IDYES:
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
    _set_text(_h[ID_INSTALL], T("btn_installing"))
    _set_text(_h[ID_STATUS], T("status_prepare"))
    SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, 2, 0)

    threading.Thread(
        target=_worker,
        args=(_install_dir, _checked(_h[ID_DESKTOP]),
              _checked(_h[ID_STARTMENU])),
        daemon=True, name="install-worker").start()


def _worker(path: str, desktop: bool, startmenu: bool) -> None:
    def prog(pct: int, key: str, detail: str = "") -> None:
        _prog_key[0], _prog_key[1] = key, detail
        PostMessageW(_hwnd_main, WM_APP_PROGRESS, max(0, min(100, pct)), 0)

    ok = False
    try:
        ok = run_install(path, desktop=desktop, startmenu=startmenu,
                         autostart=False, prog=prog)
    except Exception as exc:  # 兜底：任何异常都要回到 UI 线程报告
        _prog_key[0], _prog_key[1] = "failed", str(exc)
    PostMessageW(_hwnd_main, WM_APP_DONE, 1 if ok else 0, 0)


def _prog_text() -> str:
    key, detail = _prog_key
    if key == "failed":
        sep = "：" if _lang in ("zh", "ja") else ": "
        return f"{T('p_failed')}{sep}{detail}"
    return T("p_" + key) if key else ""


def _on_done(ok: bool) -> None:
    global _installing, _finished
    _installing = False
    SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, 100 if ok else 0, 0)
    if not ok:
        _set_enabled(True)
        _set_text(_h[ID_INSTALL], T("btn_install"))
        _set_text(_h[ID_CANCEL], T("btn_cancel"))
        _set_text(_h[ID_STATUS], _prog_text() or T("p_failed"))
        _msgbox(f"{_prog_text()}\n\n{T('log_hint')}", MB_OK | MB_ICONERROR)
        return

    _finished = True
    _set_text(_h[ID_STATUS], T("status_done"))
    _set_text(_h[ID_INSTALL], T("btn_done"))
    _set_text(_h[ID_CANCEL], T("btn_cancel"))
    exe = str(Path(_install_dir) / APP_EXE)
    if _msgbox(T("done_ask", path=_install_dir),
               MB_YESNO | MB_ICONQUESTION) == IDYES:
        try:
            subprocess.Popen([exe], cwd=_install_dir,
                             creationflags=0x00000008)  # DETACHED_PROCESS
        except Exception as exc:
            _msgbox(T("launch_failed", err=exc, path=exe), MB_OK | MB_ICONERROR)
    DestroyWindow(_hwnd_main)


# ------------------------------------------------------------------ 窗口过程
def _wndproc(hwnd, msg, wparam, lparam):
    global _hwnd_main

    if msg == WM_COMMAND:
        cid = wparam & 0xFFFF
        if ID_LANG_BASE <= cid < ID_LANG_BASE + len(LANGS) and not _installing:
            _switch_lang(LANGS[cid - ID_LANG_BASE])
            return 0
        if cid == ID_BROWSE and not _installing:
            chosen = ask_directory(_text_of(_h[ID_PATH]).strip()
                                   or _default_dir())
            if chosen:
                _set_text(_h[ID_PATH], str(Path(chosen) / "TrackerBattery")
                          if Path(chosen).name.lower() != "trackerbattery"
                          else chosen)
            return 0
        if cid == ID_INSTALL and not _installing:
            if _finished:  # 装完按钮变成「完成」
                DestroyWindow(hwnd)
            else:
                _start_install()
            return 0
        if cid == ID_CANCEL and not _installing:
            DestroyWindow(hwnd)
            return 0
        return 0

    if msg == WM_APP_PROGRESS:
        SendMessageW(_h[ID_PROGRESS], PBM_SETPOS, int(wparam), 0)
        _set_text(_h[ID_STATUS], _prog_text())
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
    global _hwnd_main, _lang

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

    _lang = load_lang()

    if not RegisterClassExW(ctypes.byref(wc)):
        _msgbox("窗口注册失败 / window class registration failed",
                MB_OK | MB_ICONERROR)
        return 1

    # 客户区尺寸（96dpi 逻辑值）
    CW, CH = 560, 312
    style = WS_CAPTION | WS_SYSMENU
    rect = wintypes.RECT(0, 0, U(CW), U(CH))
    AdjustWindowRectEx(ctypes.byref(rect), style, False, WS_EX_APPWINDOW)
    win_w, win_h = rect.right - rect.left, rect.bottom - rect.top
    x = (GetSystemMetrics(0) - win_w) // 2
    y = (GetSystemMetrics(1) - win_h) // 3

    hwnd = CreateWindowExW(WS_EX_APPWINDOW, cls, T("win_title"), style, x, y,
                           win_w, win_h, None, None, hinst, None)
    if not hwnd:
        _msgbox("窗口创建失败 / window creation failed", MB_OK | MB_ICONERROR)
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

    # 语言切换：BS_AUTORADIOBUTTON + BS_PUSHLIKE = 分段按钮外观
    lang_w = {"zh": U(54), "en": U(74), "ja": U(64), "ko": U(64)}
    gap = U(4)
    total = sum(lang_w.values()) + gap * (len(LANGS) - 1)
    lx = U(CW) - pad - total
    ly = U(18)
    for i, code in enumerate(LANGS):
        st = WS_TABSTOP | BS_AUTORADIOBUTTON | BS_PUSHLIKE
        if i == 0:
            st |= WS_GROUP
        ctrl("BUTTON", LANG_LABEL[code], ID_LANG_BASE + i, lx, ly,
             lang_w[code], U(26), st)
        _set_checked(_h[ID_LANG_BASE + i], code == _lang)
        lx += lang_w[code] + gap

    ctrl("STATIC", APP_NAME, ID_TITLE, pad, U(18),
         U(CW) - pad * 2 - total - U(12), U(28), 0x0000, f_title)
    ctrl("STATIC", T("subtitle"), ID_SUB, pad, U(52), U(CW) - pad * 2, U(20))
    ctrl("STATIC", T("lbl_path"), ID_LABEL, pad, U(96), U(108), U(22))

    edit_x = pad + U(110)
    browse_w = U(78)
    edit_w = U(CW) - pad * 2 - U(110) - browse_w - U(8)
    ctrl("EDIT", _default_dir(), ID_PATH, edit_x, U(92), edit_w, U(26),
         WS_BORDER | WS_TABSTOP | ES_AUTOHSCROLL)
    ctrl("BUTTON", T("browse"), ID_BROWSE, edit_x + edit_w + U(8), U(91),
         browse_w, U(28), WS_TABSTOP)

    _set_checked(ctrl("BUTTON", T("chk_desktop"), ID_DESKTOP,
                      pad, U(140), U(400), U(24), WS_TABSTOP | BS_AUTOCHECKBOX),
                 True)
    _set_checked(ctrl("BUTTON", T("chk_startmenu"), ID_STARTMENU,
                      pad, U(168), U(400), U(24), WS_TABSTOP | BS_AUTOCHECKBOX),
                 True)

    ctrl("msctls_progress32", "", ID_PROGRESS, pad, U(204),
         U(CW) - pad * 2, U(14), PBS_SMOOTH)
    ctrl("STATIC", T("status_ready"), ID_STATUS, pad, U(228),
         U(CW) - pad * 2, U(20))

    btn_w, btn_h = U(96), U(32)
    ctrl("BUTTON", T("btn_install"), ID_INSTALL,
         U(CW) - pad - btn_w, U(258), btn_w, btn_h,
         WS_TABSTOP | BS_DEFPUSHBUTTON)
    ctrl("BUTTON", T("btn_cancel"), ID_CANCEL,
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
        _msgbox("安装程序启动失败 / setup failed:\n\n"
                + traceback.format_exc()[-1500:], MB_OK | MB_ICONERROR)
        return 1


if __name__ == "__main__":
    sys.exit(main())
