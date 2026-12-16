#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安装向导 GUI —— 深色极简风格，自绘界面（Pillow 合成 + GDI 位图输出，纯 ctypes）。

设计
----
    ┌──────────────────────────────────────────────────────────┐
    │  [icon] Tracker Battery Tools  v1.3.7   [中][EN][日][한] × │
    │                                                          │
    │  ┌────┐  Tracker Battery Tools                            │
    │  │icon│  监控 SteamVR 追踪器电量，并控制基站电源。             │
    │  └────┘                                                  │
    │  ────────────────────────────────────────────────────────│
    │  安装位置                                                  │
    │  ┌──────────────────────────────────────────[ 浏览… ]┐   │
    │  └───────────────────────────────────────────────────┘   │
    │  ☑ 创建桌面快捷方式        ☑ 创建开始菜单快捷方式            │
    │  ▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬▬                  │
    │  正在写入主程序…                                   42%    │
    │  Tracker Battery Tools · v1.3.7        [取消] [ 安装 ]     │
    └──────────────────────────────────────────────────────────┘

功能与原版一致：四语言（默认英文，写入注册表记忆）、默认安装到
%LOCALAPPDATA%\\TrackerBattery（沿用旧安装位置）、浏览文件夹、两个快捷方式
开关、进度与步骤提示、运行中检测并关闭、后台线程安装、完成提示启动、
失败提示日志、窗口拖动 / Enter 安装 / Esc 取消。

实现要点
--------
* 界面外观全部由 Pillow 在 2x 超采样画布上绘制，再用 StretchDIBits 贴到窗口；
  悬停 / 按下 / 禁用 / 模态弹窗都是同一套状态机重新出图。
* 路径输入仍是原生 EDIT 子控件（支持输入法、粘贴、选区、Ctrl+A），只是去掉
  边框并改成深色背景，盖在自绘输入框上；模态弹窗时隐藏它，由画布补绘路径。
* 窗口无系统标题栏（WS_POPUP），Win11 用 DWMWA_WINDOW_CORNER_PREFERENCE 圆角，
  旧系统退回 SetWindowRgn 圆角；CS_DROPSHADOW 提供投影。
* 历史坑：旧版用 SHBrowseForFolderW 却没声明 restype，ctypes 默认按 32 位
  c_long 返回，64 位下 PIDL 指针被截断；本文件所有 API 都显式声明签名。
"""
from __future__ import annotations

import ctypes
import math
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import winreg
from ctypes import wintypes
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from setup import APP_EXE, APP_NAME, APP_VERSION, run_install, log as _setup_log

# ------------------------------------------------------------------ 文案
LANGS = ("en", "zh", "ja", "ko")
LANG_LABEL = {"en": "English", "zh": "中文", "ja": "日本語", "ko": "한국어"}

I18N: dict[str, dict[str, str]] = {
    "en": {
        "win_title": "Tracker Battery Tools Setup",
        "subtitle": "Monitor SteamVR tracker battery levels and control base station power.",
        "lbl_path": "INSTALL LOCATION",
        "browse": "Browse…",
        "chk_desktop": "Create a desktop shortcut",
        "chk_startmenu": "Create a Start Menu shortcut",
        "status_ready": "Pick a folder, then click Install — no admin rights needed.",
        "btn_install": "Install",
        "btn_installing": "Installing…",
        "btn_cancel": "Cancel",
        "btn_done": "Finish",
        "btn_launch": "Launch app",
        "btn_ok": "OK",
        "btn_close_install": "Close & install",
        "status_done": "Installation complete",
        "browse_title": "Choose the install folder",
        "err_title": "Can't continue",
        "err_no_path": "Please enter an install location first.",
        "err_root": "The install location can't be a drive root. Please choose a folder.",
        "err_unwritable": "This location is not writable:\n{path}\n\n{err}\n\n"
                          "Please choose another folder (for example one under your user folder).",
        "ask_close_title": "Close the running app?",
        "ask_close": "Tracker Battery Tools is currently running.\n"
                     "Close it now and continue the installation?",
        "done_msg": "Installed to\n{path}",
        "launch_failed_title": "Couldn't launch",
        "launch_failed": "Could not launch the app:\n{err}\n\nPlease start it manually:\n{path}",
        "log_hint": "Log: %TEMP%\\tracker_installer.log",
        "p_prepare": "Preparing…",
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
        "subtitle": "监控 SteamVR 追踪器电量，并控制基站电源。",
        "lbl_path": "安装位置",
        "browse": "浏览…",
        "chk_desktop": "创建桌面快捷方式",
        "chk_startmenu": "创建开始菜单快捷方式",
        "status_ready": "确认安装位置后点击「安装」，无需管理员权限。",
        "btn_install": "安装",
        "btn_installing": "安装中…",
        "btn_cancel": "取消",
        "btn_done": "完成",
        "btn_launch": "启动应用",
        "btn_ok": "确定",
        "btn_close_install": "关闭并继续",
        "status_done": "安装完成",
        "browse_title": "选择安装位置",
        "err_title": "无法继续",
        "err_no_path": "请先填写安装位置。",
        "err_root": "安装位置不能是磁盘根目录，请选择一个文件夹。",
        "err_unwritable": "这个位置无法写入：\n{path}\n\n{err}\n\n"
                          "请换一个目录（例如用户目录下的文件夹）。",
        "ask_close_title": "关闭正在运行的程序？",
        "ask_close": "检测到 Tracker Battery Tools 正在运行。\n立即关闭并继续安装吗？",
        "done_msg": "已安装到\n{path}",
        "launch_failed_title": "启动失败",
        "launch_failed": "启动失败：\n{err}\n\n请手动运行：\n{path}",
        "log_hint": "日志：%TEMP%\\tracker_installer.log",
        "p_prepare": "准备安装…",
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
        "subtitle": "SteamVR トラッカーの残量表示とベースステーションの電源操作。",
        "lbl_path": "インストール先",
        "browse": "参照…",
        "chk_desktop": "デスクトップにショートカットを作成",
        "chk_startmenu": "スタートメニューにショートカットを作成",
        "status_ready": "インストール先を確認して「インストール」をクリック。管理者権限は不要です。",
        "btn_install": "インストール",
        "btn_installing": "インストール中…",
        "btn_cancel": "キャンセル",
        "btn_done": "完了",
        "btn_launch": "アプリを起動",
        "btn_ok": "OK",
        "btn_close_install": "終了して続行",
        "status_done": "インストール完了",
        "browse_title": "インストール先のフォルダーを選択",
        "err_title": "続行できません",
        "err_no_path": "インストール先を入力してください。",
        "err_root": "ドライブのルートにはインストールできません。フォルダーを選択してください。",
        "err_unwritable": "この場所には書き込めません：\n{path}\n\n{err}\n\n"
                          "別のフォルダー（ユーザーフォルダーなど）を選択してください。",
        "ask_close_title": "実行中のアプリを終了しますか？",
        "ask_close": "Tracker Battery Tools が実行中です。\n終了してインストールを続けますか？",
        "done_msg": "インストール先\n{path}",
        "launch_failed_title": "起動できません",
        "launch_failed": "起動できませんでした：\n{err}\n\n手動で実行してください：\n{path}",
        "log_hint": "ログ：%TEMP%\\tracker_installer.log",
        "p_prepare": "準備中…",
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
        "subtitle": "SteamVR 트래커 배터리 잔량 확인과 베이스 스테이션 전원 제어.",
        "lbl_path": "설치 위치",
        "browse": "찾아보기…",
        "chk_desktop": "바탕 화면 바로 가기 만들기",
        "chk_startmenu": "시작 메뉴 바로 가기 만들기",
        "status_ready": "설치 위치를 확인한 뒤 「설치」를 클릭하세요. 관리자 권한은 필요 없습니다.",
        "btn_install": "설치",
        "btn_installing": "설치 중…",
        "btn_cancel": "취소",
        "btn_done": "완료",
        "btn_launch": "앱 실행",
        "btn_ok": "확인",
        "btn_close_install": "종료 후 계속",
        "status_done": "설치 완료",
        "browse_title": "설치할 폴더 선택",
        "err_title": "계속할 수 없습니다",
        "err_no_path": "설치 위치를 입력하세요.",
        "err_root": "드라이브 루트에는 설치할 수 없습니다. 폴더를 선택하세요.",
        "err_unwritable": "이 위치에 쓸 수 없습니다:\n{path}\n\n{err}\n\n"
                          "다른 폴더(예: 사용자 폴더)를 선택하세요.",
        "ask_close_title": "실행 중인 앱을 종료할까요?",
        "ask_close": "Tracker Battery Tools가 실행 중입니다.\n종료하고 설치를 계속할까요?",
        "done_msg": "설치 위치\n{path}",
        "launch_failed_title": "실행할 수 없습니다",
        "launch_failed": "앱을 실행하지 못했습니다:\n{err}\n\n직접 실행하세요:\n{path}",
        "log_hint": "로그: %TEMP%\\tracker_installer.log",
        "p_prepare": "준비 중…",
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

LANG_KEY = r"Software\TrackerBattery"


def _tr(lang: str, key: str, **kw) -> str:
    table = I18N.get(lang) or I18N["en"]
    text = table.get(key) or I18N["en"].get(key) or key
    return text.format(**kw) if kw else text


def T(key: str, **kw) -> str:
    """当前语言文案。"""
    return _tr(_ui["lang"], key, **kw)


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
ole32 = ctypes.WinDLL("ole32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                             wintypes.WPARAM, wintypes.LPARAM)
LRESULT = ctypes.c_ssize_t


def _sig(dll, name, restype, *argtypes):
    """显式声明签名，避免 64 位下句柄/指针被截断。"""
    fn = getattr(dll, name)
    fn.restype = restype
    fn.argtypes = list(argtypes)
    return fn


RegisterClassExW = _sig(user32, "RegisterClassExW", ctypes.c_ushort, ctypes.c_void_p)
UnregisterClassW = _sig(user32, "UnregisterClassW", wintypes.BOOL,
                        wintypes.LPCWSTR, wintypes.HINSTANCE)
CreateWindowExW = _sig(user32, "CreateWindowExW", wintypes.HWND,
                       wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                       wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                       ctypes.c_int, ctypes.c_int, wintypes.HWND,
                       wintypes.HMENU, wintypes.HINSTANCE, ctypes.c_void_p)
DefWindowProcW = _sig(user32, "DefWindowProcW", LRESULT,
                      wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
SendMessageW = _sig(user32, "SendMessageW", LRESULT,
                    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
PostMessageW = _sig(user32, "PostMessageW", wintypes.BOOL,
                    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
SetWindowTextW = _sig(user32, "SetWindowTextW", wintypes.BOOL,
                      wintypes.HWND, wintypes.LPCWSTR)
GetWindowTextW = _sig(user32, "GetWindowTextW", ctypes.c_int,
                      wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
EnableWindow = _sig(user32, "EnableWindow", wintypes.BOOL, wintypes.HWND, wintypes.BOOL)
DestroyWindow = _sig(user32, "DestroyWindow", wintypes.BOOL, wintypes.HWND)
ShowWindow = _sig(user32, "ShowWindow", wintypes.BOOL, wintypes.HWND, ctypes.c_int)
SetForegroundWindow = _sig(user32, "SetForegroundWindow", wintypes.BOOL, wintypes.HWND)
SetFocus = _sig(user32, "SetFocus", wintypes.HWND, wintypes.HWND)
GetSystemMetrics = _sig(user32, "GetSystemMetrics", ctypes.c_int, ctypes.c_int)
LoadImageW = _sig(user32, "LoadImageW", wintypes.HANDLE,
                  wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                  ctypes.c_int, ctypes.c_int, wintypes.UINT)
LoadCursorW = _sig(user32, "LoadCursorW", wintypes.HANDLE,
                   wintypes.HINSTANCE, ctypes.c_void_p)
SetCursor = _sig(user32, "SetCursor", wintypes.HANDLE, wintypes.HANDLE)
MessageBoxW = _sig(user32, "MessageBoxW", ctypes.c_int,
                   wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT)
GetMessageW = _sig(user32, "GetMessageW", ctypes.c_int,
                   ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                   wintypes.UINT, wintypes.UINT)
TranslateMessage = _sig(user32, "TranslateMessage", wintypes.BOOL,
                        ctypes.POINTER(wintypes.MSG))
DispatchMessageW = _sig(user32, "DispatchMessageW", LRESULT, ctypes.POINTER(wintypes.MSG))
PostQuitMessage = _sig(user32, "PostQuitMessage", None, ctypes.c_int)
SetProcessDPIAware = _sig(user32, "SetProcessDPIAware", wintypes.BOOL)
GetModuleHandleW = _sig(kernel32, "GetModuleHandleW", wintypes.HMODULE, wintypes.LPCWSTR)
InvalidateRect = _sig(user32, "InvalidateRect", wintypes.BOOL,
                      wintypes.HWND, ctypes.c_void_p, wintypes.BOOL)
BeginPaint = _sig(user32, "BeginPaint", wintypes.HDC, wintypes.HWND, ctypes.c_void_p)
EndPaint = _sig(user32, "EndPaint", wintypes.BOOL, wintypes.HWND, ctypes.c_void_p)
SetTimer = _sig(user32, "SetTimer", ctypes.c_size_t, wintypes.HWND,
                ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
KillTimer = _sig(user32, "KillTimer", wintypes.BOOL, wintypes.HWND, ctypes.c_size_t)
SetCapture = _sig(user32, "SetCapture", wintypes.HWND, wintypes.HWND)
GetCapture = _sig(user32, "GetCapture", wintypes.HWND)
ReleaseCapture = _sig(user32, "ReleaseCapture", wintypes.BOOL)
SetWindowRgn = _sig(user32, "SetWindowRgn", ctypes.c_int, wintypes.HWND, wintypes.HANDLE, wintypes.BOOL)
CallWindowProcW = _sig(user32, "CallWindowProcW", LRESULT, ctypes.c_void_p,
                       wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
if hasattr(user32, "SetWindowLongPtrW"):
    SetWindowLongPtrW = _sig(user32, "SetWindowLongPtrW", ctypes.c_void_p,
                             wintypes.HWND, ctypes.c_int, ctypes.c_void_p)
else:  # 32 位兜底
    SetWindowLongPtrW = _sig(user32, "SetWindowLongW", ctypes.c_long,
                             wintypes.HWND, ctypes.c_int, ctypes.c_long)

CreateFontW = _sig(gdi32, "CreateFontW", wintypes.HANDLE,
                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                   ctypes.c_int, wintypes.DWORD, wintypes.DWORD,
                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                   wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR)
DeleteObject = _sig(gdi32, "DeleteObject", wintypes.BOOL, wintypes.HANDLE)
CreateSolidBrush = _sig(gdi32, "CreateSolidBrush", wintypes.HBRUSH, wintypes.DWORD)
CreateRoundRectRgn = _sig(gdi32, "CreateRoundRectRgn", wintypes.HANDLE,
                          ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                          ctypes.c_int, ctypes.c_int)
SetBkColor = _sig(gdi32, "SetBkColor", wintypes.DWORD, wintypes.HDC, wintypes.DWORD)
SetTextColor = _sig(gdi32, "SetTextColor", wintypes.DWORD, wintypes.HDC, wintypes.DWORD)
StretchDIBits = _sig(gdi32, "StretchDIBits", ctypes.c_int, wintypes.HDC,
                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                     ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.UINT, wintypes.DWORD)

# --- shell32 / ole32（文件夹选择框）
SHBrowseForFolderW = _sig(shell32, "SHBrowseForFolderW", ctypes.c_void_p, ctypes.c_void_p)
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


class TRACKMOUSEEVENT(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("hwndTrack", wintypes.HWND), ("dwHoverTime", wintypes.DWORD)]


class PAINTSTRUCT(ctypes.Structure):
    _fields_ = [("hdc", wintypes.HDC), ("fErase", wintypes.BOOL),
                ("rcPaint", wintypes.RECT), ("fRestore", wintypes.BOOL),
                ("fIncUpdate", wintypes.BOOL),
                ("rgbReserved", ctypes.c_byte * 32)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long),
                ("biHeight", ctypes.c_long), ("biPlanes", wintypes.WORD),
                ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD),
                ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long),
                ("biClrUsed", wintypes.DWORD),
                ("biClrImportant", wintypes.DWORD)]


# ------------------------------------------------------------------ 常量
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_PAINT = 0x000F
WM_ERASEBKGND = 0x0014
WM_SETCURSOR = 0x0020
WM_KEYDOWN = 0x0100
WM_CHAR = 0x0102
WM_TIMER = 0x0113
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_MOUSELEAVE = 0x02A3
WM_CTLCOLOREDIT = 0x0133
WM_NCLBUTTONDOWN = 0x00A1
WM_APP_PROGRESS = 0x8000 + 1
WM_APP_DONE = 0x8000 + 2

WS_POPUP = 0x80000000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_CLIPCHILDREN = 0x02000000
WS_TABSTOP = 0x00010000
WS_EX_APPWINDOW = 0x00040000
ES_AUTOHSCROLL = 0x0080
CS_HREDRAW, CS_VREDRAW, CS_DROPSHADOW = 0x0002, 0x0001, 0x00020000
SW_SHOW = 5
SW_HIDE = 0
VK_RETURN, VK_ESCAPE = 0x0D, 0x1B
TME_LEAVE = 0x00000002
HTCLIENT, HTCAPTION = 1, 2
IDC_ARROW, IDC_HAND = 32512, 32649
ID_PATH = 1010
EM_SETSEL = 0x00B1
EM_SETMARGINS = 0x00D3
WM_SETFONT = 0x0030
GWLP_WNDPROC = -4
TIMER_ANIM = 1
BFFM_INITIALIZED, BFFM_SETSELECTIONW = 1, 0x0400 + 102

MB_OK, MB_ICONERROR = 0x0, 0x10

# 输入框配色（COLORREF = R | G<<8 | B<<16）
EDIT_BG_RGB = (17, 20, 28)
EDIT_FG_RGB = (236, 240, 247)
EDIT_BG = EDIT_BG_RGB[0] | (EDIT_BG_RGB[1] << 8) | (EDIT_BG_RGB[2] << 16)
EDIT_FG = EDIT_FG_RGB[0] | (EDIT_FG_RGB[1] << 8) | (EDIT_FG_RGB[2] << 16)

# ------------------------------------------------------------------ 界面尺寸（逻辑像素）
W, H = 640, 432
PAD = 28.0
SS = 2.0                      # 超采样倍率（自绘画布）
R_WIN = 16.0

FIELD_X, FIELD_Y, FIELD_W, FIELD_H = PAD, 206.0, W - PAD * 2, 46.0
EDIT_X, EDIT_Y, EDIT_H = 42.0, 217.0, 24.0
BROWSE_Y, BROWSE_H = 214.0, 30.0
OPT_CY = 281.0
TRACK_Y = 314.0
STATUS_Y = 342.0
BTN_Y, BTN_H = 364.0, 38.0
MIN_W = 4.0

# ------------------------------------------------------------------ 全局状态
_scale = 1.0
_win_w, _win_h = W, H
_hwnd_main = 0
_edit_hwnd = 0
_edit_font_h = 0
_edit_brush = 0
_frame_data: bytes | None = None
_hits: list[tuple[str, tuple[float, float, float, float]]] = []
_timer_on = False
_install_dir = ""
_prog_key = ["", ""]
_cursor_arrow = 0
_cursor_hand = 0

_ui = {
    "lang": "en",
    "screen": "idle",          # idle / installing / done
    "modal": None,
    "hover": None,
    "pressed": None,
    "focus_field": False,
    "chk_desktop": True,
    "chk_startmenu": True,
    "pct_target": 0.0,
    "pct_shown": 0.0,
    "pending_modal": None,
    "fail_text": "",
}


def _invalidate(hwnd: int | None = None) -> None:
    global _frame_data
    _frame_data = None
    h = hwnd or _hwnd_main
    if h:
        InvalidateRect(h, None, False)


def _msgbox_fallback(text: str, flags: int = MB_OK | MB_ICONERROR) -> int:
    return MessageBoxW(_hwnd_main, text, "Tracker Battery Tools Setup", flags)


# ------------------------------------------------------------------ 基础工具
def _lparam_xy(lp: int) -> tuple[int, int]:
    return ctypes.c_short(lp & 0xFFFF).value, ctypes.c_short((lp >> 16) & 0xFFFF).value


def _text_of(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(2048)
    GetWindowTextW(hwnd, buf, 2048)
    return buf.value


def _icon_path() -> str:
    if getattr(sys, "frozen", False):
        base = Path(sys._MEIPASS) / "payload" / "icon.ico"  # type: ignore[attr-defined]
    else:
        base = Path(__file__).resolve().parent.parent / "assets" / "icon.ico"
    return str(base) if base.exists() else ""


def _default_dir() -> str:
    """默认安装位置：已装过就沿用原目录，否则 %LOCALAPPDATA%\\TrackerBattery。"""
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
    bi.lpszTitle = T("browse_title")
    bi.ulFlags = 0x1 | 0x40 | 0x10  # 文件系统目录 + 新式对话框 + 可输入路径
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
        if hr in (0, 1):
            CoUninitialize()


# ================================================================== 渲染：字体
FONT_DIR = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")

# (字体文件, ttc 索引)
_FONT_TABLE: dict[str, dict[str, tuple[str, int]]] = {
    "en": {"reg": ("segoeui.ttf", 0), "semi": ("seguisb.ttf", 0), "bold": ("segoeuib.ttf", 0)},
    "zh": {"reg": ("msyh.ttc", 1), "semi": ("msyhbd.ttc", 1), "bold": ("msyhbd.ttc", 1)},
    "ja": {"reg": ("YuGothM.ttc", 1), "semi": ("YuGothB.ttc", 1), "bold": ("YuGothB.ttc", 1)},
    "ko": {"reg": ("malgun.ttf", 0), "semi": ("malgunbd.ttf", 0), "bold": ("malgunbd.ttf", 0)},
}
_WEIGHT_NAME = {"reg": "Regular", "semi": "SemiBold", "bold": "Bold", "light": "Light"}


@lru_cache(maxsize=None)
def _font_px(fam: str, weight: str, size_px: int):
    if fam == "latin":
        f = ImageFont.truetype(os.path.join(FONT_DIR, "bahnschrift.ttf"), size_px)
        try:
            f.set_variation_by_name(_WEIGHT_NAME.get(weight, "Regular"))
        except Exception:
            pass
        return f
    w = weight if weight in ("reg", "semi", "bold") else "reg"
    entry = (_FONT_TABLE.get(fam) or _FONT_TABLE["en"]).get(w) or ("segoeui.ttf", 0)
    f = ImageFont.truetype(os.path.join(FONT_DIR, entry[0]), size_px, index=entry[1])
    return f


def _fam_of(ch: str, lang: str) -> str:
    if ch == "\\" and lang == "ja":
        return "en"  # Yu Gothic 会把反斜杠画成 ¥，路径用 Segoe UI 更准确
    o = ord(ch)
    if 0xAC00 <= o <= 0xD7AF or 0x1100 <= o <= 0x11FF or 0x3130 <= o <= 0x318F:
        return "ko"
    if 0x3040 <= o <= 0x30FF or 0x31F0 <= o <= 0x31FF or 0xFF66 <= o <= 0xFF9F:
        return "ja"
    if 0x4E00 <= o <= 0x9FFF or 0x3400 <= o <= 0x4DBF or 0xF900 <= o <= 0xFAFF:
        return "ja" if lang == "ja" else "zh"
    return lang if lang in _FONT_TABLE else "en"


def _fnt(ch: str, lang: str, weight: str, px: float, latin: bool = False):
    fam = "latin" if latin else _fam_of(ch, lang)
    return _font_px(fam, weight, int(round(px * SS)))


def _text_w(s: str, lang: str, weight: str, px: float, tracking: float = 0.0,
            latin: bool = False) -> float:
    if not s:
        return 0.0
    total = 0.0
    for ch in s:
        total += _fnt(ch, lang, weight, px, latin).getlength(ch)
    if tracking:
        total += tracking * (len(s) - 1) * SS
    return total / SS


def _text(d, x: float, y: float, s: str, lang: str, weight: str, px: float,
          fill, anchor: str = "l", tracking: float = 0.0, latin: bool = False) -> None:
    """y 是基线；anchor: l / c / r。按字符选择字体，实现 CJK/拉丁/任意路径混排。"""
    if not s:
        return
    X, Y = x * SS, y * SS
    if tracking or anchor != "l":
        w = _text_w(s, lang, weight, px, tracking, latin) * SS
        if anchor == "c":
            X -= w / 2
        elif anchor == "r":
            X -= w
    pen = X
    tr = tracking * SS
    for ch in s:
        f = _fnt(ch, lang, weight, px, latin)
        d.text((pen, Y), ch, font=f, fill=fill, anchor="ls")
        pen += f.getlength(ch) + tr


_TOK = re.compile(
    r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]|"
    r"[^\s\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]+|\s+")


def _wrap(s: str, lang: str, weight: str, px: float, maxw: float) -> list[str]:
    """按显式换行 + 宽度折行（CJK 逐字可断，拉丁按词断，超长路径逐字断）。"""
    out: list[str] = []
    for para in s.split("\n"):
        if not para:
            out.append("")
            continue
        line = ""
        for tok in _TOK.findall(para):
            if tok.isspace():
                if line and not line.endswith(" "):
                    line += " "
                continue
            cand = line + tok
            if _text_w(cand, lang, weight, px) <= maxw:
                line = cand
                continue
            if line.strip():
                out.append(line.rstrip())
                line = ""
            if _text_w(tok, lang, weight, px) <= maxw:
                line = tok
            else:
                for ch in tok:
                    if line and _text_w(line + ch, lang, weight, px) > maxw:
                        out.append(line)
                        line = ch
                    else:
                        line += ch
        out.append(line.rstrip())
    return out


def _clip_text(s: str, lang: str, weight: str, px: float, maxw: float) -> str:
    if _text_w(s, lang, weight, px) <= maxw:
        return s
    s2 = s
    while s2 and _text_w(s2 + "…", lang, weight, px) > maxw:
        s2 = s2[:-1]
    return s2 + "…" if s2 else ""


# ================================================================== 渲染：图形
def _vgrad(w: int, h: int, top, bot) -> Image.Image:
    mask = Image.linear_gradient("L").resize((w, h))
    a = Image.new("RGB", (w, h), tuple(top[:3]))
    b = Image.new("RGB", (w, h), tuple(bot[:3]))
    return Image.composite(b, a, mask)


def _hgrad(w: int, h: int, c1, c2) -> Image.Image:
    w = max(1, int(w))
    h = max(1, int(h))
    strip = Image.new("RGB", (256, 1))
    px = strip.load()
    for i in range(256):
        t = i / 255.0
        px[i, 0] = tuple(int(round(c1[k] + (c2[k] - c1[k]) * t)) for k in range(3))
    return strip.resize((w, h), Image.BILINEAR)


@lru_cache(maxsize=None)
def _glow_mask(n: int, q: int) -> Image.Image:
    """圆形软衰减遮罩（边缘严格为 0，避免贴图出现方形边界）；q = strength*1000。"""
    res = 96
    strength = q / 1000.0
    vals = []
    for j in range(res):
        dy = (j + 0.5) / res * 2.0 - 1.0
        for i in range(res):
            dx = (i + 0.5) / res * 2.0 - 1.0
            d = math.sqrt(dx * dx + dy * dy)
            a = 1.0 - d
            a = a * a if a > 0.0 else 0.0
            vals.append(int(round(255.0 * strength * a)))
    m = Image.new("L", (res, res))
    m.putdata(vals)
    return m.resize((n, n), Image.BICUBIC)


def _glow(img: Image.Image, cx: float, cy: float, r: float, color, strength: float) -> None:
    n = max(8, int(round(r * 2 * SS)))
    a = _glow_mask(n, int(round(strength * 1000)))
    layer = Image.new("RGBA", (n, n), tuple(color) + (0,))
    layer.putalpha(a)
    img.paste(layer, (int(round(cx * SS - n / 2)), int(round(cy * SS - n / 2))), layer)


@lru_cache(maxsize=None)
def _icon_src(size_px: int):
    path = _icon_path()
    if not path or not os.path.exists(path):
        return None
    try:
        im = Image.open(path).convert("RGBA")
        return im.resize((size_px, size_px), Image.LANCZOS)
    except Exception:
        return None


def _paste_icon(img: Image.Image, x: float, y: float, size: float) -> None:
    im = _icon_src(int(round(size * SS)))
    if im is not None:
        img.paste(im, (int(round(x * SS)), int(round(y * SS))), im)


def _rounded_image(size: tuple[int, int], radius: float, top, bot) -> tuple[Image.Image, Image.Image]:
    w, h = size
    grad = _vgrad(w, h, top, bot)
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius, fill=255)
    return grad, mask


def _draw_primary_button(img, d, rect, label: str, lang: str, enabled: bool = True,
                         hover: bool = False, pressed: bool = False, size: float = 13.5) -> None:
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    r = 11.0 * SS
    if enabled:
        if pressed:
            top, bot = (22, 118, 236), (8, 106, 224)
        elif hover:
            top, bot = (92, 178, 255), (26, 140, 255)
        else:
            top, bot = (64, 160, 255), (10, 124, 250)
        gw, gh = int(round(w * SS)), int(round(h * SS))
        grad, mask = _rounded_image((gw, gh), r, top, bot)
        img.paste(grad, (int(round(x0 * SS)), int(round(y0 * SS))), mask)
        d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS, y1 * SS), radius=r,
                            outline=(255, 255, 255, 54), width=max(1, int(round(1.0 * SS))))
        _text(d, (x0 + x1) / 2, (y0 + y1) / 2 + 4.7 + (0.8 if pressed else 0.0),
              label, lang, "semi", size, (255, 255, 255, 255), anchor="c")
    else:
        d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS, y1 * SS), radius=r,
                            fill=(255, 255, 255, 14), outline=(255, 255, 255, 18),
                            width=max(1, int(round(1.0 * SS))))
        _text(d, (x0 + x1) / 2, (y0 + y1) / 2 + 4.7, label, lang, "semi", size,
              (255, 255, 255, 88), anchor="c")


def _draw_ghost_button(d, rect, label: str, lang: str, enabled: bool = True,
                       hover: bool = False, pressed: bool = False, size: float = 13.5) -> None:
    x0, y0, x1, y1 = rect
    r = 11.0 * SS
    if enabled:
        fill = (255, 255, 255, 26) if (hover or pressed) else (255, 255, 255, 12)
        d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS, y1 * SS), radius=r,
                            fill=fill, outline=(255, 255, 255, 22), width=max(1, int(round(1.0 * SS))))
        col = (240, 245, 252, 255) if hover else (205, 214, 229, 255)
        _text(d, (x0 + x1) / 2, (y0 + y1) / 2 + 4.7 + (0.8 if pressed else 0.0),
              label, lang, "semi", size, col, anchor="c")
    else:
        d.rounded_rectangle((x0 * SS, y0 * SS, x1 * SS, y1 * SS), radius=r,
                            fill=(255, 255, 255, 6), outline=(255, 255, 255, 12),
                            width=max(1, int(round(1.0 * SS))))
        _text(d, (x0 + x1) / 2, (y0 + y1) / 2 + 4.7, label, lang, "semi", size,
              (255, 255, 255, 70), anchor="c")


# ================================================================== 布局 / 合成
_BROWSE_W: float | None = None


def _browse_width() -> float:
    global _BROWSE_W
    if _BROWSE_W is None:
        _BROWSE_W = max(_text_w(_tr(l, "browse"), l, "semi", 12.0) for l in LANGS) + 30.0
    return _BROWSE_W


def _edit_rect_logical() -> tuple[float, float, float, float]:
    browse_x0 = W - PAD - 8.0 - _browse_width()
    edit_w = (browse_x0 - 10.0) - EDIT_X
    return (EDIT_X, EDIT_Y, edit_w, EDIT_H)


def _background() -> Image.Image:
    w, h = int(round(W * SS)), int(round(H * SS))
    img = _vgrad(w, h, (9, 11, 17), (12, 15, 23))
    _glow(img, 70, 18, 430, (36, 90, 255), 0.30)
    _glow(img, 618, 440, 420, (92, 62, 255), 0.20)
    _glow(img, 560, 90, 240, (18, 132, 255), 0.06)
    return img


def _status_style(lang: str) -> tuple[str, tuple[int, int, int, int]]:
    screen = _ui["screen"]
    if screen == "done":
        return _tr(lang, "status_done"), (122, 228, 154, 255)
    if screen == "installing":
        return _prog_text(), (146, 158, 180, 255)
    if _ui["fail_text"]:
        return _ui["fail_text"], (255, 128, 120, 255)
    return _tr(lang, "status_ready"), (140, 152, 173, 255)


def _prog_text() -> str:
    key, detail = _prog_key
    if key == "failed":
        return T("p_failed")
    return T("p_" + key) if key else ""


def _compose() -> Image.Image:
    global _hits
    lang = _ui["lang"]
    screen = _ui["screen"]
    installing = screen == "installing"
    modal = _ui["modal"]
    base_hits_ok = (modal is None) and (not installing)
    hover, pressed = _ui["hover"], _ui["pressed"]

    img = _background()
    d = ImageDraw.Draw(img, "RGBA")
    hits: list[tuple[str, tuple[float, float, float, float]]] = []

    # ---------------- 顶栏：小图标 + 名称 + 版本 + 语言分段 + 关闭
    _paste_icon(img, 28, 20, 20)
    _text(d, 56, 34, APP_NAME, "en", "semi", 14.0, (233, 239, 248, 255), tracking=0.2, latin=True)
    tw = _text_w(APP_NAME, "en", "semi", 14.0, 0.2, latin=True)
    _text(d, 56 + tw + 8, 34, f"v{APP_VERSION}", "en", "reg", 11.0,
          (92, 104, 124, 255), latin=True)

    # 关闭按钮
    close_rect = (W - PAD - 28.0, 16.0, W - PAD, 44.0)
    close_hov = base_hits_ok and hover == "close"
    close_pres = base_hits_ok and pressed == "close"
    if base_hits_ok and (close_hov or close_pres):
        d.rounded_rectangle((close_rect[0] * SS, close_rect[1] * SS, close_rect[2] * SS, close_rect[3] * SS),
                            radius=9 * SS, fill=(255, 255, 255, 30 if close_hov else 44))
    cx, cy = (close_rect[0] + close_rect[2]) / 2, (close_rect[1] + close_rect[3]) / 2
    cc = (238, 243, 251, 255) if close_hov else (133, 146, 168, 255 if not installing else 70)
    for dx, dy in ((-1, -1), (1, 1)):
        pass
    d.line(((cx - 4.5) * SS, (cy - 4.5) * SS, (cx + 4.5) * SS, (cy + 4.5) * SS),
           fill=cc, width=max(1, int(round(1.7 * SS))))
    d.line(((cx + 4.5) * SS, (cy - 4.5) * SS, (cx - 4.5) * SS, (cy + 4.5) * SS),
           fill=cc, width=max(1, int(round(1.7 * SS))))
    if base_hits_ok:
        hits.append(("close", close_rect))

    # 语言分段胶囊
    pill_h, pad_c, gap = 28.0, 3.0, 2.0
    pill_ws = [max(40.0, _text_w(LANG_LABEL[c], c, "semi", 11.5) + 24.0) for c in LANGS]
    total_w = sum(pill_ws) + gap * (len(LANGS) - 1) + pad_c * 2
    lang_x = (close_rect[0] - 10.0) - total_w
    lang_y = 16.0
    d.rounded_rectangle((lang_x * SS, lang_y * SS, (lang_x + total_w) * SS, (lang_y + pill_h) * SS),
                        radius=14 * SS, fill=(255, 255, 255, 10),
                        outline=(255, 255, 255, 16), width=max(1, int(round(1.0 * SS))))
    px_ = lang_x + pad_c
    for i, code in enumerate(LANGS):
        w_ = pill_ws[i]
        rect = (px_, lang_y + pad_c, px_ + w_, lang_y + pill_h - pad_c)
        active = code == lang
        hid = f"lang:{code}"
        hov = base_hits_ok and hover == hid
        pres = base_hits_ok and pressed == hid
        if active:
            d.rounded_rectangle((rect[0] * SS, rect[1] * SS, rect[2] * SS, rect[3] * SS),
                                radius=11 * SS, fill=(255, 255, 255, 38),
                                outline=(255, 255, 255, 26), width=max(1, int(round(0.8 * SS))))
        elif hov:
            d.rounded_rectangle((rect[0] * SS, rect[1] * SS, rect[2] * SS, rect[3] * SS),
                                radius=11 * SS, fill=(255, 255, 255, 38 if pres else 20))
        if installing:
            fg = (255, 255, 255, 60) if active else (255, 255, 255, 40)
        elif active:
            fg = (245, 248, 254, 255)
        elif hov:
            fg = (208, 217, 232, 255)
        else:
            fg = (140, 152, 173, 255)
        _text(d, (rect[0] + rect[2]) / 2, (rect[1] + rect[3]) / 2 + 4.1, LANG_LABEL[code],
              code, "semi", 11.5, fg, anchor="c")
        if base_hits_ok:
            hits.append((hid, rect))
        px_ += w_ + gap

    # ---------------- Hero
    _glow(img, 62, 104, 98, (44, 108, 255), 0.34)
    _paste_icon(img, 28, 72, 64)
    _text(d, 108, 101, APP_NAME, "en", "semi", 29.0, (244, 247, 252, 255),
          tracking=0.2, latin=True)
    sub_lines = _wrap(_tr(lang, "subtitle"), lang, "reg", 13.0, 486.0)[:2]
    for i, ln in enumerate(sub_lines):
        _text(d, 108, 131 + i * 19, ln, lang, "reg", 13.0, (146, 157, 178, 255))

    # 分隔线
    d.line((PAD * SS, 172 * SS, (W - PAD) * SS, 172 * SS), fill=(255, 255, 255, 16),
           width=max(1, int(round(0.8 * SS))))

    # ---------------- 安装位置
    _text(d, PAD, 194, _tr(lang, "lbl_path"), lang, "semi", 11.0, (112, 124, 146, 255),
          tracking=1.2)

    focus = bool(_ui["focus_field"]) and (not installing) and (modal is None)
    if focus:
        d.rounded_rectangle(((FIELD_X - 2.5) * SS, (FIELD_Y - 2.5) * SS,
                             (FIELD_X + FIELD_W + 2.5) * SS, (FIELD_Y + FIELD_H + 2.5) * SS),
                            radius=14.5 * SS, fill=(10, 132, 255, 24))
    d.rounded_rectangle((FIELD_X * SS, FIELD_Y * SS, (FIELD_X + FIELD_W) * SS, (FIELD_Y + FIELD_H) * SS),
                        radius=12 * SS, fill=(17, 20, 28, 255),
                        outline=(64, 150, 255, 225) if focus else (255, 255, 255, 28),
                        width=max(1, int(round((1.5 if focus else 1.0) * SS))))

    # 浏览按钮（输入框右侧）
    bw_ = _browse_width()
    b_rect = (W - PAD - 8.0 - bw_, BROWSE_Y, W - PAD - 8.0, BROWSE_Y + BROWSE_H)
    b_hov = base_hits_ok and hover == "browse"
    b_pres = base_hits_ok and pressed == "browse"
    if base_hits_ok:
        d.rounded_rectangle((b_rect[0] * SS, b_rect[1] * SS, b_rect[2] * SS, b_rect[3] * SS),
                            radius=9 * SS,
                            fill=(255, 255, 255, 44 if b_pres else (28 if b_hov else 14)),
                            outline=(255, 255, 255, 22), width=max(1, int(round(1.0 * SS))))
        b_col = (232, 239, 250, 255) if b_hov else (206, 215, 230, 255)
    else:
        d.rounded_rectangle((b_rect[0] * SS, b_rect[1] * SS, b_rect[2] * SS, b_rect[3] * SS),
                            radius=9 * SS, fill=(255, 255, 255, 8),
                            outline=(255, 255, 255, 12), width=max(1, int(round(1.0 * SS))))
        b_col = (255, 255, 255, 76)
    _text(d, (b_rect[0] + b_rect[2]) / 2, (b_rect[1] + b_rect[3]) / 2 + 4.1,
          _tr(lang, "browse"), lang, "semi", 12.0, b_col, anchor="c")
    if base_hits_ok:
        hits.append(("browse", b_rect))

    # 画布上同步绘制路径文字：原生 EDIT 可见时该区域被 WS_CLIPCHILDREN 裁掉，
    # EDIT 隐藏（模态弹窗）时由它顶上，保证调暗后内容仍可见。
    ex, ey, ew, eh = _edit_rect_logical()
    path_txt = _clip_text(_text_of(_edit_hwnd) if _edit_hwnd else _default_dir(),
                          lang, "reg", 13.2, ew - 4)
    _text(d, ex, ey + eh / 2 + 4.4, path_txt, lang, "reg", 13.2, EDIT_FG_RGB + (255,))
    if base_hits_ok:
        hits.append(("field", (FIELD_X, FIELD_Y, FIELD_X + FIELD_W, FIELD_Y + FIELD_H)))

    # ---------------- 两个勾选项（左右并排）
    opt_keys = ("chk_desktop", "chk_startmenu")
    opt_txts = [_tr(lang, k) for k in opt_keys]
    tws = [_text_w(t_, lang, "reg", 13.0) for t_ in opt_txts]
    x2 = 316.0
    second_w = 28.0 + tws[1] + 6.0
    if x2 + second_w > W - PAD:
        x2 = max(PAD + 28.0 + tws[0] + 24.0, W - PAD - second_w)
    xs = [PAD, x2]
    for key, txt, tw_, x0 in zip(opt_keys, opt_txts, tws, xs):
        checked = bool(_ui[key])
        hov = base_hits_ok and hover == key
        pres = base_hits_ok and pressed == key
        bx0, by0 = x0, OPT_CY - 9.0
        box = (bx0, by0, bx0 + 18.0, by0 + 18.0)
        r_box = 5.5 * SS
        if checked:
            if base_hits_ok:
                gw, gh = int(round(18 * SS)), int(round(18 * SS))
                top = (80, 170, 255) if hov and not pres else ((56, 150, 255) if not pres else (44, 134, 240))
                grad, mask = _rounded_image((gw, gh), r_box, top, (10, 124, 250))
                img.paste(grad, (int(round(bx0 * SS)), int(round(by0 * SS))), mask)
                d.rounded_rectangle((box[0] * SS, box[1] * SS, box[2] * SS, box[3] * SS),
                                    radius=r_box, outline=(255, 255, 255, 50),
                                    width=max(1, int(round(0.9 * SS))))
                pts = [((bx0 + 4.6) * SS, (by0 + 9.2) * SS),
                       ((bx0 + 7.7) * SS, (by0 + 12.3) * SS),
                       ((bx0 + 13.5) * SS, (by0 + 5.9) * SS)]
                d.line(pts, fill=(255, 255, 255, 255), width=max(1, int(round(2.1 * SS))), joint="curve")
            else:  # 安装中禁用：灰色勾选
                d.rounded_rectangle((box[0] * SS, box[1] * SS, box[2] * SS, box[3] * SS),
                                    radius=r_box, fill=(255, 255, 255, 34))
                pts = [((bx0 + 4.6) * SS, (by0 + 9.2) * SS),
                       ((bx0 + 7.7) * SS, (by0 + 12.3) * SS),
                       ((bx0 + 13.5) * SS, (by0 + 5.9) * SS)]
                d.line(pts, fill=(235, 242, 252, 165), width=max(1, int(round(2.1 * SS))), joint="curve")
        else:
            fill = (255, 255, 255, 18 if hov else 9) if base_hits_ok else (255, 255, 255, 6)
            outline = (255, 255, 255, 92 if hov else 52) if base_hits_ok else (255, 255, 255, 28)
            d.rounded_rectangle((box[0] * SS, box[1] * SS, box[2] * SS, box[3] * SS),
                                radius=r_box, fill=fill, outline=outline,
                                width=max(1, int(round(1.4 * SS))))
        lcol = (211, 219, 233, 255) if base_hits_ok else (255, 255, 255, 92)
        if hov and base_hits_ok:
            lcol = (233, 239, 249, 255)
        _text(d, x0 + 28.0, OPT_CY + 4.5, txt, lang, "reg", 13.0, lcol)
        if base_hits_ok:
            hits.append((key, (x0 - 6.0, OPT_CY - 14.0, x0 + 28.0 + tw_ + 6.0, OPT_CY + 14.0)))

    # ---------------- 进度
    pct = float(_ui["pct_shown"])
    d.rounded_rectangle((PAD * SS, TRACK_Y * SS, (W - PAD) * SS, (TRACK_Y + 6) * SS),
                        radius=3 * SS, fill=(255, 255, 255, 20))
    if pct > 0.05:
        bw = max(6.0, (W - PAD * 2) * min(pct, 100.0) / 100.0)
        bw_px = max(12, int(round(bw * SS)))
        bh_px = int(round(6 * SS))
        if screen == "done":
            grad = _hgrad(bw_px, bh_px, (48, 209, 88), (126, 236, 154))
        else:
            grad = _hgrad(bw_px, bh_px, (38, 140, 255), (122, 202, 255))
        mask = Image.new("L", (bw_px, bh_px), 0)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw_px - 1, bh_px - 1),
                                               radius=bh_px // 2, fill=255)
        img.paste(grad, (int(round(PAD * SS)), int(round(TRACK_Y * SS))), mask)

    st_txt, st_col = _status_style(lang)
    _text(d, PAD, STATUS_Y, _clip_text(st_txt, lang, "reg", 12.2, 470.0),
          lang, "reg", 12.2, st_col)

    if screen in ("installing", "done"):
        pct_col = (122, 228, 154, 255) if screen == "done" else (150, 163, 186, 255)
        _text(d, W - PAD, STATUS_Y, f"{int(round(pct))}%", "en", "reg", 12.5,
              pct_col, anchor="r", latin=True)

    # ---------------- 底栏按钮
    labels = {k: _tr(lang, k) for k in ("btn_install", "btn_installing", "btn_done", "btn_cancel")}
    prim_w = max(_text_w(labels["btn_install"], lang, "semi", 13.5),
                 _text_w(labels["btn_installing"], lang, "semi", 13.5),
                 _text_w(labels["btn_done"], lang, "semi", 13.5)) + 46.0
    prim_w = max(112.0, prim_w)
    prim_x = W - PAD - prim_w
    prim_rect = (prim_x, BTN_Y, W - PAD, BTN_Y + BTN_H)
    cancel_w = max(84.0, _text_w(labels["btn_cancel"], lang, "semi", 13.5) + 36.0)
    cancel_rect = (prim_x - 10.0 - cancel_w, BTN_Y, prim_x - 10.0, BTN_Y + BTN_H)

    idle = screen == "idle"
    prim_text = {"idle": labels["btn_install"], "installing": labels["btn_installing"],
                 "done": labels["btn_done"]}[screen]
    _draw_ghost_button(d, cancel_rect, labels["btn_cancel"], lang, enabled=idle,
                       hover=(hover == "cancel"), pressed=(pressed == "cancel"))
    _draw_primary_button(img, d, prim_rect, prim_text, lang, enabled=idle,
                         hover=(hover == "install"), pressed=(pressed == "install"))
    if idle and base_hits_ok:
        hits.append(("cancel", cancel_rect))
        hits.append(("install", prim_rect))

    # 左下角小字
    _text(d, PAD, 388, f"{APP_NAME}  ·  v{APP_VERSION}", lang, "reg", 10.5,
          (84, 97, 120, 255), tracking=0.2)

    # 窗口描边（圆角由系统裁切；旧系统走 region）
    d.rounded_rectangle((0.5 * SS, 0.5 * SS, (W - 0.5) * SS, (H - 0.5) * SS),
                        radius=R_WIN * SS, outline=(255, 255, 255, 30),
                        width=max(1, int(round(1.0 * SS))))

    # ---------------- 模态弹窗
    if modal is not None:
        _draw_modal(img, d, modal, lang, hits)

    _hits = hits
    return img


# ================================================================== 模态弹窗绘制
_TONES = {
    "question": ((10, 132, 255), (108, 178, 255), "?"),
    "warn": ((255, 159, 10), (255, 190, 100), "!"),
    "error": ((255, 69, 58), (255, 128, 120), "!"),
    "success": ((48, 209, 88), (126, 232, 156), "check"),
}


def _draw_modal(img: Image.Image, d, modal: dict, lang: str,
                hits: list[tuple[str, tuple[float, float, float, float]]]) -> None:
    img.paste((4, 6, 10), (0, 0), Image.new("L", img.size, 150))

    cw = 420.0
    cx0 = (W - cw) / 2.0
    content_w = cw - 56.0
    line_h = 20.5
    msg = modal.get("msg") or ""
    lines = _wrap(msg, lang, "reg", 12.8, content_w) if msg else []
    if lines:
        btn_top_rel = (129 + (len(lines) - 1) * line_h) + 26
    else:
        btn_top_rel = 100 + 26
    card_h = btn_top_rel + 36 + 24
    y0 = (H - card_h) / 2.0 - 4.0

    # 投影（只处理卡片周边区域，避免整幅模糊）
    mg = 60.0
    bx0 = max(0, int((cx0 - mg) * SS))
    by0 = max(0, int((y0 + 8 - mg) * SS))
    bx1 = min(img.width, int((cx0 + cw + mg) * SS))
    by1 = min(img.height, int((y0 + card_h + 8 + mg) * SS))
    if bx1 > bx0 and by1 > by0:
        sh = Image.new("L", (bx1 - bx0, by1 - by0), 0)
        ImageDraw.Draw(sh).rounded_rectangle(
            (cx0 * SS - bx0, (y0 + 8) * SS - by0, (cx0 + cw) * SS - bx0, (y0 + card_h + 8) * SS - by0),
            radius=18 * SS, fill=150)
        sh = sh.filter(ImageFilter.GaussianBlur(15 * SS))
        img.paste((0, 0, 0), (bx0, by0), sh)

    d.rounded_rectangle((cx0 * SS, y0 * SS, (cx0 + cw) * SS, (y0 + card_h) * SS),
                        radius=18 * SS, fill=(21, 25, 35, 255),
                        outline=(255, 255, 255, 30), width=max(1, int(round(1.1 * SS))))

    # 图标圆
    tone = modal.get("tone", "question")
    col, glyph_col, glyph = _TONES.get(tone, _TONES["question"])
    cx, cy, r = W / 2.0, y0 + 49.0, 23.0
    d.ellipse(((cx - r) * SS, (cy - r) * SS, (cx + r) * SS, (cy + r) * SS),
              fill=col + (36,), outline=col + (120,), width=max(1, int(round(1.4 * SS))))
    if glyph == "check":
        pts = [((cx - 9.0) * SS, (cy + 0.6) * SS), ((cx - 2.6) * SS, (cy + 7.0) * SS),
               ((cx + 9.4) * SS, (cy - 6.4) * SS)]
        d.line(pts, fill=glyph_col + (255,), width=max(1, int(round(2.8 * SS))), joint="curve")
    else:
        _text(d, cx, cy + 8.6, glyph, "en", "semi", 25.0, glyph_col + (255,), anchor="c", latin=True)

    # 标题 / 正文
    _text(d, W / 2.0, y0 + 100, modal["title"], lang, "semi", 18.0,
          (240, 245, 252, 255), anchor="c")
    for i, ln in enumerate(lines):
        _text(d, W / 2.0, y0 + 129 + i * line_h, ln, lang, "reg", 12.8,
              (165, 176, 194, 255), anchor="c")

    # 按钮（右对齐）
    bx = cx0 + cw - 24.0
    btn_top = y0 + btn_top_rel
    for bi in range(len(modal["buttons"]) - 1, -1, -1):
        b = modal["buttons"][bi]
        bw = max(84.0, _text_w(b["label"], lang, "semi", 13.0) + 34.0)
        rect = (bx - bw, btn_top, bx, btn_top + 36.0)
        hid = f"mb:{bi}"
        hov = _ui["hover"] == hid
        pres = _ui["pressed"] == hid
        if b.get("primary"):
            _draw_primary_button(img, d, rect, b["label"], lang, True, hov, pres, size=13.0)
        else:
            _draw_ghost_button(d, rect, b["label"], lang, True, hov, pres, size=13.0)
        hits.append((hid, rect))
        bx -= bw + 10.0


# ================================================================== 模态构造与操作
def _mk_modal(tone: str, title: str, msg: str, buttons: list[dict], after: str | None = None) -> dict:
    primary = None
    ghost = None
    for b in buttons:
        if b.get("primary") and primary is None:
            primary = b["id"]
        if (not b.get("primary")) and ghost is None:
            ghost = b["id"]
    default = primary or (buttons[-1]["id"] if buttons else None)
    esc = ghost or default
    return {"tone": tone, "title": title, "msg": msg, "buttons": buttons,
            "default": default, "esc": esc, "after": after}


def _btn_ok(lang: str | None = None) -> dict:
    return {"id": "m_ok", "label": _tr(lang or _ui["lang"], "btn_ok"), "primary": True}


def _error_modal(tone: str, title: str, msg: str, after: str | None = None) -> dict:
    return _mk_modal(tone, title, msg, [_btn_ok()], after=after)


def _modal_done(path: str) -> dict:
    lang = _ui["lang"]
    return _mk_modal("success", _tr(lang, "status_done"),
                     _tr(lang, "done_msg", path=path),
                     [{"id": "m_finish", "label": _tr(lang, "btn_done"), "primary": False},
                      {"id": "m_launch", "label": _tr(lang, "btn_launch"), "primary": True}])


def _sync_edit() -> None:
    """模态/安装中隐藏原生 EDIT（画布同步补绘路径文字，避免禁用态的白色系统底）；
    其余时候显示并可用。"""
    if not _edit_hwnd:
        return
    show = _ui["modal"] is None and _ui["screen"] != "installing"
    if show:
        ShowWindow(_edit_hwnd, SW_SHOW)
        EnableWindow(_edit_hwnd, True)
    else:
        ShowWindow(_edit_hwnd, SW_HIDE)


def _open_modal(modal: dict) -> None:
    _ui["modal"] = modal
    _ui["hover"] = None
    _ui["pressed"] = None
    _sync_edit()
    SetFocus(_hwnd_main)
    _invalidate(_hwnd_main)


def _apply_edit_font() -> None:
    global _edit_font_h
    if not _edit_hwnd:
        return
    family = {"en": "Segoe UI", "zh": "Microsoft YaHei UI",
              "ja": "Yu Gothic UI", "ko": "Malgun Gothic"}.get(_ui["lang"], "Segoe UI")
    h = CreateFontW(-int(round(14.2 * _scale)), 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 5, 0, family)
    SendMessageW(_edit_hwnd, WM_SETFONT, h, 1)
    old = _edit_font_h
    _edit_font_h = h
    if old:
        DeleteObject(old)


def _switch_lang(code: str) -> None:
    if code not in LANGS or _ui["screen"] == "installing" or _ui["modal"] is not None:
        return
    if code == _ui["lang"]:
        return
    _ui["lang"] = code
    save_lang(code)
    SetWindowTextW(_hwnd_main, T("win_title"))
    _apply_edit_font()
    _invalidate(_hwnd_main)


# ================================================================== 安装流程
def _is_file_locked(path: Path) -> bool:
    """目标 exe 是否正被占用（=程序在运行）。"""
    if not path.exists():
        return False
    CreateFileW = _sig(kernel32, "CreateFileW", wintypes.HANDLE,
                       wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                       ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    CloseHandle = _sig(kernel32, "CloseHandle", wintypes.BOOL, wintypes.HANDLE)
    h = CreateFileW(str(path), 0x40000000, 0, None, 3, 0, None)
    if h == ctypes.c_void_p(-1).value:
        return ctypes.get_last_error() == 32  # ERROR_SHARING_VIOLATION
    CloseHandle(h)
    return False


def _begin_install(path: str) -> None:
    global _install_dir
    _install_dir = path
    _ui["screen"] = "installing"
    _ui["modal"] = None
    _ui["hover"] = None
    _ui["pressed"] = None
    _ui["pct_target"] = 2.0
    _ui["pct_shown"] = 0.0
    _ui["pending_modal"] = None
    _ui["fail_text"] = ""
    _prog_key[0], _prog_key[1] = "prepare", ""
    _sync_edit()
    SetFocus(_hwnd_main)
    desktop = bool(_ui["chk_desktop"])
    startmenu = bool(_ui["chk_startmenu"])
    _ensure_timer()
    threading.Thread(target=_worker, args=(path, desktop, startmenu),
                     daemon=True, name="install-worker").start()
    _invalidate(_hwnd_main)


def _worker(path: str, desktop: bool, startmenu: bool) -> None:
    def prog(pct: int, key: str, detail: str = "") -> None:
        _prog_key[0], _prog_key[1] = key, detail
        _ui["pct_target"] = float(max(0, min(100, int(pct))))
        PostMessageW(_hwnd_main, WM_APP_PROGRESS, max(0, min(100, int(pct))), 0)

    ok = False
    try:
        ok = run_install(path, desktop=desktop, startmenu=startmenu,
                         autostart=False, prog=prog)
    except Exception as exc:  # 兜底：任何异常都要回到 UI 线程报告
        _prog_key[0], _prog_key[1] = "failed", str(exc)
        _ui["pct_target"] = 0.0
    PostMessageW(_hwnd_main, WM_APP_DONE, 1 if ok else 0, 0)


def _ensure_timer() -> None:
    global _timer_on
    if not _timer_on and _hwnd_main:
        SetTimer(_hwnd_main, TIMER_ANIM, 16, None)
        _timer_on = True


def _stop_timer() -> None:
    global _timer_on
    if _timer_on and _hwnd_main:
        KillTimer(_hwnd_main, TIMER_ANIM)
        _timer_on = False


def _tick_anim() -> None:
    target = float(_ui["pct_target"])
    shown = float(_ui["pct_shown"])
    if abs(target - shown) < 0.3:
        _ui["pct_shown"] = target
        settled = True
    else:
        step = (target - shown) * 0.26
        if abs(step) < 0.35:
            step = 0.35 if target > shown else -0.35
        _ui["pct_shown"] = shown + step
        settled = False
    _invalidate(_hwnd_main)
    if settled:
        pending = _ui.get("pending_modal")
        if pending == "done":
            _ui["pending_modal"] = None
            _stop_timer()
            _open_modal(_modal_done(_install_dir))
        else:
            _stop_timer()


def _on_progress(pct: int) -> None:
    _ui["pct_target"] = float(max(0, min(100, int(pct))))
    _ensure_timer()
    _invalidate(_hwnd_main)


def _on_install_done(ok: bool) -> None:
    hwnd = _hwnd_main
    if ok:
        _ui["screen"] = "done"
        _ui["pct_target"] = 100.0
        _ui["pending_modal"] = "done"
        _ensure_timer()
        _sync_edit()
        _invalidate(hwnd)
        return
    _ui["screen"] = "idle"
    _ui["pending_modal"] = None
    _ui["pct_target"] = 0.0
    _ui["pct_shown"] = 0.0
    _ui["fail_text"] = T("p_failed")
    detail = _prog_key[1]
    msg = (detail + "\n\n" + T("log_hint")) if detail else T("log_hint")
    _sync_edit()
    _open_modal(_error_modal("error", T("p_failed"), msg))


def _start_install() -> None:
    _ui["fail_text"] = ""
    raw = _text_of(_edit_hwnd).strip().strip('"').strip()
    if not raw:
        _open_modal(_error_modal("warn", T("err_title"), T("err_no_path")))
        return
    target = Path(os.path.expandvars(raw))
    if len(str(target)) < 3:
        _open_modal(_error_modal("warn", T("err_title"), T("err_root")))
        return
    try:
        target.mkdir(parents=True, exist_ok=True)
        probe = target / ".write_test"
        probe.write_bytes(b"1")
        probe.unlink()
    except Exception as exc:
        _open_modal(_error_modal("warn", T("err_title"),
                                 T("err_unwritable", path=target, err=exc)))
        return
    if _is_file_locked(target / APP_EXE):
        m = _mk_modal("question", T("ask_close_title"), T("ask_close"),
                      [{"id": "m_cancel", "label": T("btn_cancel"), "primary": False},
                       {"id": "m_yes_close", "label": T("btn_close_install"), "primary": True}])
        m["path"] = str(target)
        _open_modal(m)
        return
    _begin_install(str(target))


def _browse_click() -> None:
    cur = _text_of(_edit_hwnd).strip().strip('"').strip() or _default_dir()
    chosen = ask_directory(cur)
    if chosen:
        p = Path(chosen)
        final = chosen if p.name.lower() == "trackerbattery" else str(p / "TrackerBattery")
        SetWindowTextW(_edit_hwnd, final)
        _ui["fail_text"] = ""
        _invalidate(_hwnd_main)


def _modal_action(action: str | None) -> None:
    hwnd = _hwnd_main
    m = _ui["modal"]
    if not m or not action:
        return
    if action == "m_ok":
        after = m.get("after")
        _ui["modal"] = None
        _sync_edit()
        if after == "destroy":
            DestroyWindow(hwnd)
            return
        if _edit_hwnd and _ui["screen"] != "installing":
            SetFocus(_edit_hwnd)
        _invalidate(hwnd)
        return
    if action == "m_cancel":
        _ui["modal"] = None
        _sync_edit()
        if _edit_hwnd and _ui["screen"] != "installing":
            SetFocus(_edit_hwnd)
        _invalidate(hwnd)
        return
    if action == "m_yes_close":
        path = m.get("path") or ""
        _ui["modal"] = None
        _sync_edit()
        _invalidate(hwnd)
        if path:
            try:
                subprocess.run(["taskkill", "/F", "/IM", APP_EXE],
                               capture_output=True, timeout=20, creationflags=0x08000000)
            except Exception:
                pass
            tgt = Path(path)
            for _ in range(24):
                if not _is_file_locked(tgt / APP_EXE):
                    break
                time.sleep(0.25)
            _begin_install(path)
        return
    if action == "m_finish":
        DestroyWindow(hwnd)
        return
    if action == "m_launch":
        _ui["modal"] = None
        _sync_edit()
        exe = str(Path(_install_dir) / APP_EXE)
        try:
            subprocess.Popen([exe], cwd=_install_dir, creationflags=0x00000008)
        except Exception as exc:
            _open_modal(_error_modal("error", T("launch_failed_title"),
                                     T("launch_failed", err=exc, path=exe), after="destroy"))
            return
        DestroyWindow(hwnd)
        return


# ================================================================== 交互
def _hit_at(x: float, y: float) -> str | None:
    for hid, (x0, y0, x1, y1) in _hits:
        if x0 <= x <= x1 and y0 <= y <= y1:
            return hid
    return None


def _click(hid: str | None) -> None:
    if not hid:
        return
    if hid.startswith("mb:"):
        m = _ui["modal"]
        if not m:
            return
        try:
            i = int(hid.split(":")[1])
            action = m["buttons"][i]["id"]
        except Exception:
            return
        _modal_action(action)
        return
    if hid.startswith("lang:"):
        _switch_lang(hid.split(":", 1)[1])
        return
    if hid == "close":
        if _ui["screen"] != "installing" and _ui["modal"] is None:
            DestroyWindow(_hwnd_main)
        return
    if hid == "cancel":
        if _ui["screen"] == "idle" and _ui["modal"] is None:
            DestroyWindow(_hwnd_main)
        return
    if hid == "browse":
        if _ui["screen"] != "installing" and _ui["modal"] is None:
            _browse_click()
        return
    if hid in ("chk_desktop", "chk_startmenu"):
        if _ui["screen"] != "installing" and _ui["modal"] is None:
            _ui[hid] = not _ui[hid]
            _invalidate(_hwnd_main)
        return
    if hid == "field":
        if _ui["screen"] != "installing" and _ui["modal"] is None and _edit_hwnd:
            SetFocus(_edit_hwnd)
        return
    if hid == "install":
        if _ui["screen"] == "idle" and _ui["modal"] is None:
            _start_install()
        return


def _on_enter() -> None:
    m = _ui["modal"]
    if m:
        _modal_action(m.get("default"))
        return
    if _ui["screen"] == "idle":
        _start_install()


def _on_escape() -> None:
    m = _ui["modal"]
    if m:
        _modal_action(m.get("esc"))
        return
    if _ui["screen"] == "idle":
        DestroyWindow(_hwnd_main)


# ---------- EDIT 子类：Enter / Esc 透传，焦点状态刷新输入框描边
def _edit_subclass(hwnd, msg, wparam, lparam):
    if msg == WM_KEYDOWN:
        if wparam == VK_RETURN:
            _on_enter()
            return 0
        if wparam == VK_ESCAPE:
            _on_escape()
            return 0
    elif msg == WM_CHAR and wparam in (13, 27):
        return 0
    elif msg == 0x0007:  # WM_SETFOCUS
        _ui["focus_field"] = True
        _invalidate(_hwnd_main)
    elif msg == 0x0008:  # WM_KILLFOCUS
        _ui["focus_field"] = False
        _invalidate(_hwnd_main)
    return CallWindowProcW(_old_edit_proc, hwnd, msg, wparam, lparam)


_edit_subclass_ref = WNDPROC(_edit_subclass)
_old_edit_proc: int | None = None


# ================================================================== 窗口过程
def _paint(hdc) -> None:
    global _frame_data
    if _frame_data is None:
        _frame_data = _frame_bytes()
    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = _win_w
    bmi.biHeight = -_win_h
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB
    StretchDIBits(hdc, 0, 0, _win_w, _win_h, 0, 0, _win_w, _win_h,
                  _frame_data, ctypes.byref(bmi), 0, 0x00CC0020)  # SRCCOPY


def _frame_bytes() -> bytes:
    img = _compose()
    phys = img.resize((_win_w, _win_h), Image.LANCZOS)
    return phys.tobytes("raw", "BGRX")


def _update_hover(x_phys: int, y_phys: int) -> None:
    hid = _hit_at(x_phys / _scale, y_phys / _scale)
    if hid != _ui["hover"]:
        _ui["hover"] = hid
        _invalidate(_hwnd_main)


def _wndproc(hwnd, msg, wparam, lparam):
    global _hwnd_main, _frame_data, _timer_on

    if msg == WM_PAINT:
        ps = PAINTSTRUCT()
        hdc = BeginPaint(hwnd, ctypes.byref(ps))
        if hdc:
            _paint(hdc)
        EndPaint(hwnd, ctypes.byref(ps))
        return 0

    if msg == WM_ERASEBKGND:
        return 1

    if msg == WM_MOUSEMOVE:
        x, y = _lparam_xy(lparam)
        _update_hover(x, y)
        tme = TRACKMOUSEEVENT()
        tme.cbSize = ctypes.sizeof(TRACKMOUSEEVENT)
        tme.dwFlags = TME_LEAVE
        tme.hwndTrack = hwnd
        user32.TrackMouseEvent(ctypes.byref(tme))
        return 0

    if msg == WM_MOUSELEAVE:
        if _ui["hover"] is not None:
            _ui["hover"] = None
            _invalidate(hwnd)
        return 0

    if msg == WM_SETCURSOR:
        if (lparam & 0xFFFF) == HTCLIENT:
            hid = _ui["hover"]
            hcur = _cursor_hand if (hid and hid not in ("field",)) else _cursor_arrow
            SetCursor(hcur)
            return 1
        return DefWindowProcW(hwnd, msg, wparam, lparam)

    if msg == WM_LBUTTONDOWN:
        x, y = _lparam_xy(lparam)
        lx, ly = x / _scale, y / _scale
        hid = _hit_at(lx, ly)
        if hid:
            _ui["pressed"] = hid
            SetCapture(hwnd)
            _invalidate(hwnd)
        else:
            SetFocus(hwnd)
            # 顶部/主视觉空白处可拖动窗口
            if _ui["modal"] is None and ly < 170 and _ui["screen"] != "installing":
                ReleaseCapture()
                SendMessageW(hwnd, WM_NCLBUTTONDOWN, HTCAPTION, 0)
        return 0

    if msg == WM_LBUTTONUP:
        pressed = _ui["pressed"]
        if pressed:
            _ui["pressed"] = None
            if GetCapture() == hwnd:
                ReleaseCapture()
            x, y = _lparam_xy(lparam)
            hit = _hit_at(x / _scale, y / _scale)
            _invalidate(hwnd)
            if hit == pressed:
                _click(pressed)
        return 0

    if msg == 0x0215:  # WM_CAPTURECHANGED
        if _ui["pressed"] is not None:
            _ui["pressed"] = None
            _invalidate(hwnd)
        return 0

    if msg == WM_KEYDOWN:
        if wparam == VK_RETURN:
            _on_enter()
            return 0
        if wparam == VK_ESCAPE:
            _on_escape()
            return 0
        return 0

    if msg == WM_TIMER:
        if wparam == TIMER_ANIM:
            _tick_anim()
        return 0

    if msg == WM_APP_PROGRESS:
        _on_progress(int(wparam))
        return 0

    if msg == WM_APP_DONE:
        _on_install_done(bool(wparam))
        return 0

    if msg in (WM_CTLCOLOREDIT, 0x0138):  # WM_CTLCOLOREDIT / WM_CTLCOLORSTATIC
        SetBkColor(wparam, EDIT_BG)
        SetTextColor(wparam, EDIT_FG)
        return _edit_brush

    if msg == WM_CLOSE:
        if _ui["screen"] == "installing" or _ui["modal"] is not None:
            return 0  # 安装中 / 弹窗未决时不许关窗
        DestroyWindow(hwnd)
        return 0

    if msg == WM_DESTROY:
        if _timer_on:
            KillTimer(hwnd, TIMER_ANIM)
            _timer_on = False
        try:
            UnregisterClassW("TrackerBatterySetupWnd", GetModuleHandleW(None))
        except Exception:
            pass
        PostQuitMessage(0)
        return 0

    return DefWindowProcW(hwnd, msg, wparam, lparam)


_wndproc_ref = WNDPROC(_wndproc)


# ================================================================== DPI / 窗口创建
def _init_dpi() -> int:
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
        try:
            fn = user32.GetDpiForSystem
            fn.restype = wintypes.UINT
            fn.argtypes = []
            dpi = fn() or 96
        except Exception:
            dpi = 96
    return dpi


def _run_window() -> int:
    global _hwnd_main, _win_w, _win_h, _scale
    global _edit_hwnd, _edit_brush, _cursor_arrow, _cursor_hand
    global _old_edit_proc, _frame_data

    dpi = _init_dpi()
    _scale = dpi / 96.0
    _win_w = int(round(W * _scale))
    _win_h = int(round(H * _scale))

    hinst = GetModuleHandleW(None)
    cls = "TrackerBatterySetupWnd"
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = CS_HREDRAW | CS_VREDRAW | CS_DROPSHADOW
    wc.lpfnWndProc = _wndproc_ref
    wc.hInstance = hinst
    wc.hCursor = LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
    wc.hbrBackground = None
    wc.lpszClassName = cls
    ico = _icon_path()
    if ico:
        wc.hIcon = LoadImageW(None, ico, 1, 0, 0, 0x10 | 0x40)  # IMAGE_ICON|LR_LOADFROMFILE|LR_DEFAULTSIZE
        wc.hIconSm = LoadImageW(None, ico, 1, int(round(16 * _scale)), int(round(16 * _scale)),
                                0x10 | 0x40)

    _cursor_arrow = LoadCursorW(None, ctypes.c_void_p(IDC_ARROW))
    _cursor_hand = LoadCursorW(None, ctypes.c_void_p(IDC_HAND))
    _edit_brush = CreateSolidBrush(EDIT_BG)

    # 初始状态
    _ui["lang"] = load_lang()
    _ui["screen"] = "idle"
    _ui["modal"] = None
    _ui["hover"] = None
    _ui["pressed"] = None
    _ui["focus_field"] = False
    _ui["chk_desktop"] = True
    _ui["chk_startmenu"] = True
    _ui["pct_target"] = 0.0
    _ui["pct_shown"] = 0.0
    _ui["pending_modal"] = None
    _ui["fail_text"] = ""
    _prog_key[0], _prog_key[1] = "", ""

    if not RegisterClassExW(ctypes.byref(wc)) and ctypes.get_last_error() != 1410:
        # 1410 = ERROR_CLASS_ALREADY_EXISTS（同进程重复运行不会发生，兜底忽略）
        _msgbox_fallback("窗口注册失败 / window class registration failed")
        return 1

    x = (GetSystemMetrics(0) - _win_w) // 2
    y = (GetSystemMetrics(1) - _win_h) // 3
    hwnd = CreateWindowExW(WS_EX_APPWINDOW, cls, T("win_title"),
                           WS_POPUP | WS_CLIPCHILDREN, x, y, _win_w, _win_h,
                           None, None, hinst, None)
    if not hwnd:
        _msgbox_fallback("窗口创建失败 / window creation failed")
        return 1
    _hwnd_main = hwnd

    # 原生路径输入框（无边框，深色背景走 WM_CTLCOLOREDIT）
    ex, ey, ew, eh = _edit_rect_logical()
    edit = CreateWindowExW(0, "EDIT", _default_dir(),
                           WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
                           int(round(ex * _scale)), int(round(ey * _scale)),
                           int(round(ew * _scale)), int(round(eh * _scale)),
                           hwnd, wintypes.HMENU(ID_PATH), hinst, None)
    _edit_hwnd = edit
    _apply_edit_font()
    SendMessageW(edit, EM_SETMARGINS, 3, int(round(2 * _scale)) << 16)
    try:
        _old_edit_proc = SetWindowLongPtrW(edit, GWLP_WNDPROC,
                                           ctypes.cast(_edit_subclass_ref, ctypes.c_void_p))
    except Exception:
        _old_edit_proc = None
    if _old_edit_proc is None:
        # 子类化失败也不影响功能（只是输入框内 Enter/Esc 不生效）
        _old_edit_proc = 0

    # Win11 圆角；失败（Win10 等）用 region 裁圆角
    rounded = False
    try:
        dwmapi = ctypes.WinDLL("dwmapi")
        pref = ctypes.c_int(2)  # DWMWCP_ROUND
        dwmapi.DwmSetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD,
                                                 ctypes.c_void_p, wintypes.DWORD]
        dwmapi.DwmSetWindowAttribute.restype = ctypes.c_long
        hr = dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
        rounded = (hr == 0)
    except Exception:
        rounded = False
    if not rounded:
        try:
            rr = int(round(2 * R_WIN * _scale))
            hrgn = CreateRoundRectRgn(0, 0, _win_w + 1, _win_h + 1, rr, rr)
            SetWindowRgn(hwnd, hrgn, True)
        except Exception:
            pass

    _frame_data = None
    ShowWindow(hwnd, SW_SHOW)
    SetForegroundWindow(hwnd)
    if edit:
        SetFocus(edit)
        SendMessageW(edit, EM_SETSEL, 0, -1)  # 全选，方便直接粘贴新路径

    msg = wintypes.MSG()
    while True:
        r = GetMessageW(ctypes.byref(msg), None, 0, 0)
        if r <= 0:
            break
        TranslateMessage(ctypes.byref(msg))
        DispatchMessageW(ctypes.byref(msg))
    return 0


def _kill_app() -> None:
    """结束运行中的主程序（含 daemon），释放 _internal 里的文件锁。"""
    try:
        subprocess.run(["taskkill", "/F", "/IM", "TrackerBattery.exe"],
                       capture_output=True, timeout=20)
    except Exception:
        pass
    time.sleep(0.6)  # 等进程真正退出、句柄释放


def _run_silent(argv: list) -> int:
    """静默覆盖安装：主程序「软件内更新」调用，不弹任何窗口。

    参数：/S 触发；/D=<目录> 指定覆盖目标（缺省从注册表读原安装位置）。
    """
    target = ""
    for a in argv:
        if a[:3].upper() == "/D=" and len(a) > 3:
            target = a[3:]
    if not target:
        target = _default_dir()

    _kill_app()

    def prog(pct: int, key: str, detail: str = "") -> None:
        if key == "failed":
            _setup_log(f"silent install failed: {detail}")

    try:
        ok = run_install(target, desktop=False, startmenu=False,
                         autostart=False, prog=prog)
    except Exception as exc:
        _setup_log(f"silent install exception: {exc}")
        ok = False

    if ok:
        exe = str(Path(target) / APP_EXE)
        try:
            subprocess.Popen([exe], cwd=target, creationflags=0x00000008)
        except Exception as exc:
            _setup_log(f"silent relaunch failed: {exc}")
    return 0 if ok else 1


def main() -> int:
    argv = sys.argv[1:]
    if "/S" in argv or "--silent" in argv:
        return _run_silent(argv)
    try:
        return _run_window()
    except Exception:
        try:
            _msgbox_fallback("安装程序启动失败 / setup failed:\n\n"
                             + traceback.format_exc()[-1500:])
        except Exception:
            pass
        return 1


if __name__ == "__main__":
    sys.exit(main())
