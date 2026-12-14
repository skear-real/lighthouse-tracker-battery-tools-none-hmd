#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tracker Battery Tools —— 自解压安装程序

双击运行后：
  1. 弹出安装向导（选择安装目录、是否创建桌面/开始菜单快捷方式）
  2. 解压主程序 TrackerBattery.exe + 图标到目标目录
  3. 创建快捷方式
  4. 写入卸载注册表（控制面板「添加/删除程序」可见，附卸载器）
  5. 可选：开机自启（随 SteamVR 监听可后续在软件内开启）

主程序以字节数据内嵌在本安装器里（由打包脚本注入），
因此整个安装器就是一个单文件 exe，拷到任意 Windows 电脑双击即可安装。
"""
from __future__ import annotations

import os
import sys
import json
import shutil
import tempfile
import subprocess
import threading
import winreg
from pathlib import Path

APP_NAME = "Tracker Battery Tools"
APP_EXE = "TrackerBattery.exe"
APP_VERSION = "1.1.0"
APP_PUBLISHER = "TrackerBattery"
APP_GUID = "{8F1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D}"

# 安装器是 GUI 程序（windowed），没有控制台；日志写到临时目录方便排查。
_LOG = Path(tempfile.gettempdir()) / "tracker_installer.log"


def log(msg: str) -> None:
    try:
        with _LOG.open("a", encoding="utf-8") as f:
            f.write(msg + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 内嵌资源
# 打包脚本会在运行时把主程序字节注入到 sys._MEIPASS 下的文件里。
def _resource_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).resolve().parent


def load_embedded() -> tuple[Path, bytes, bytes]:
    """返回 (app_dir, ico_bytes, uninstaller_bytes)。

    app_dir 是内嵌的 onedir 主程序文件夹（payload/app/），含 TrackerBattery.exe
    和 _internal/ 依赖目录。"""
    rd = _resource_dir()
    app_dir = rd / "payload" / "app"
    ico = (rd / "payload" / "icon.ico").read_bytes()
    try:
        uni = (rd / "payload" / "uninstall.exe").read_bytes()
    except Exception:
        uni = b""
    return app_dir, ico, uni


# ---------------------------------------------------------------- 快捷方式
def create_shortcut(target: str, lnk_path: str, icon: str = "") -> bool:
    """用 PowerShell 创建 .lnk 快捷方式（不依赖额外库）。"""
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}');"
        "$s.TargetPath='{target}';"
        "$s.WorkingDirectory='{workdir}';"
        "{iconline}"
        "$s.Save()"
    ).format(
        lnk=lnk_path.replace("'", "''"),
        target=target.replace("'", "''"),
        workdir=str(Path(target).parent).replace("'", "''"),
        iconline=f"$s.IconLocation='{icon}';" if icon else "",
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden",
             "-Command", ps],
            capture_output=True, timeout=20,
            creationflags=0x08000000 if os.name == "nt" else 0,
        )
        return r.returncode == 0
    except Exception as exc:
        log(f"create_shortcut failed: {exc}")
        return False


# ---------------------------------------------------------------- 注册表
def write_uninstall_key(install_dir: str, exe_size: int) -> None:
    """写入控制面板卸载信息。"""
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TrackerBattery"
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key_path) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, APP_VERSION)
            winreg.SetValueEx(k, "Publisher", 0, winreg.REG_SZ, APP_PUBLISHER)
            winreg.SetValueEx(
                k, "DisplayIcon", 0, winreg.REG_SZ,
                str(Path(install_dir) / APP_EXE))
            winreg.SetValueEx(
                k, "UninstallString", 0, winreg.REG_SZ,
                f'"{Path(install_dir) / "uninstall.exe"}"')
            winreg.SetValueEx(
                k, "InstallLocation", 0, winreg.REG_SZ, install_dir)
            winreg.SetValueEx(k, "NoModify", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(k, "NoRepair", 0, winreg.REG_DWORD, 1)
            winreg.SetValueEx(
                k, "EstimatedSize", 0, winreg.REG_DWORD,
                max(1, exe_size // 1024))
    except Exception as exc:
        log(f"write_uninstall_key failed: {exc}")


# ---------------------------------------------------------------- 安装主流程
def run_install(install_dir: str, desktop: bool, startmenu: bool,
                autostart: bool, prog: callable) -> bool:
    """执行安装。prog 是回调 prog(percent, key, detail=None)。

    key 是稳定的进度标识（read/mkdir/copy/…），由界面层负责翻译，
    这样安装器才能做多语言；detail 只在 key == "failed" 时带错误信息。
    """
    install_dir = str(Path(install_dir))
    try:
        prog(5, "read")
        app_dir, ico_bytes, uni_bytes = load_embedded()

        prog(15, "mkdir")
        Path(install_dir).mkdir(parents=True, exist_ok=True)

        prog(30, "copy")
        # onedir 结构：把整个文件夹内容（TrackerBattery.exe + _internal/）复制到安装目录
        exe_path = Path(install_dir) / APP_EXE
        _copy_tree(app_dir, Path(install_dir))

        prog(40, "icon")
        ico_path = Path(install_dir) / "icon.ico"
        ico_path.write_bytes(ico_bytes)

        prog(50, "uninstaller")
        if uni_bytes:
            (Path(install_dir) / "uninstall.exe").write_bytes(uni_bytes)
        else:
            write_uninstaller(install_dir)

        prog(60, "registry")
        write_uninstall_key(install_dir, _dir_size(Path(install_dir)))

        if desktop:
            prog(70, "desktop")
            desktop_dir = _desktop_dir()
            if desktop_dir:
                create_shortcut(
                    str(exe_path), str(Path(desktop_dir) / f"{APP_NAME}.lnk"),
                    str(exe_path))

        if startmenu:
            prog(78, "startmenu")
            sm_dir = _startmenu_dir()
            if sm_dir:
                Path(sm_dir).mkdir(parents=True, exist_ok=True)
                create_shortcut(
                    str(exe_path), str(Path(sm_dir) / f"{APP_NAME}.lnk"),
                    str(exe_path))

        if autostart:
            prog(85, "autostart")
            set_autostart(True, str(exe_path))

        prog(95, "finish")
        return True
    except Exception as exc:
        log(f"run_install failed: {exc}")
        prog(100, "failed", str(exc))
        return False


def _copy_tree(src: Path, dst: Path) -> None:
    """递归复制目录树（src 的所有内容平铺复制到 dst 下）。"""
    if not src.is_dir():
        raise FileNotFoundError(f"主程序目录不存在：{src}")
    dst.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        target = dst / item.name
        if item.is_dir():
            shutil.copytree(item, target, dirs_exist_ok=True)
        else:
            shutil.copy2(item, target)


def _dir_size(p: Path) -> int:
    """目录总字节数（用于卸载信息 EstimatedSize）。"""
    total = 0
    try:
        for f in p.rglob("*"):
            if f.is_file():
                total += f.stat().st_size
    except Exception:
        pass
    return total


def _desktop_dir() -> str | None:
    try:
        import ctypes
        from ctypes import wintypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(
            None, 0, None, 0, buf)
        return buf.value or None
    except Exception:
        return str(Path.home() / "Desktop")


def _startmenu_dir() -> str | None:
    """开始菜单「所有应用」里的程序组目录。

    必须用 CSIDL_PROGRAMS(=2)，它才是 `…\\Start Menu\\Programs`；
    CSIDL_STARTMENU(=11) 是 Start Menu 根目录，快捷方式放那儿不会出现在开始菜单列表里。
    """
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(
            None, 2, None, 0, buf)  # CSIDL_PROGRAMS
        base = buf.value
        if base:
            return str(Path(base) / APP_NAME)
    except Exception:
        pass
    return str(Path(os.environ.get("APPDATA", str(Path.home()))) /
               "Microsoft/Windows/Start Menu/Programs" / APP_NAME)


def set_autostart(enabled: bool, exe_path: str) -> None:
    """写 HKCU Run 键实现开机自启。"""
    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path, 0,
                            winreg.KEY_SET_VALUE) as k:
            if enabled:
                winreg.SetValueEx(k, "TrackerBattery", 0, winreg.REG_SZ,
                                  f'"{exe_path}" --daemon')
            else:
                try:
                    winreg.DeleteValue(k, "TrackerBattery")
                except FileNotFoundError:
                    pass
    except Exception as exc:
        log(f"set_autostart failed: {exc}")


# ---------------------------------------------------------------- 卸载器生成
def write_uninstaller(install_dir: str) -> None:
    """生成一个独立的卸载 exe（其实是一个 Python 脚本打包的，这里先用 .bat 兜底，
    正式打包时 uninstall.exe 由 PyInstaller 一并产出）。"""
    # 卸载逻辑脚本（供 uninstall.exe 使用）。这里写入一个 .py 和 .bat 兜底，
    # 正式的 uninstall.exe 见打包 spec 的第二个入口。
    script = _UNINSTALL_SCRIPT.format(install_dir=install_dir)
    (Path(install_dir) / "uninstall.pyw").write_text(script, encoding="utf-8")


_UNINSTALL_SCRIPT = r'''# -*- coding: utf-8 -*-
import os, sys, shutil, winreg, subprocess
from pathlib import Path

APP_NAME = "Tracker Battery Tools"
install_dir = r"{install_dir}"

def rm(p):
    try:
        if os.path.isdir(p):
            shutil.rmtree(p, ignore_errors=True)
        elif os.path.exists(p):
            os.remove(p)
    except Exception:
        pass

# 1. 结束运行中的进程
try:
    subprocess.run(["taskkill", "/F", "/IM", "TrackerBattery.exe"],
                   capture_output=True, timeout=15)
except Exception:
    pass

# 2. 删快捷方式
for base in [Path.home()/"Desktop", Path(os.environ.get("APPDATA",""))/
             "Microsoft/Windows/Start Menu/Programs"]:
    rm(str(base / f"{{APP_NAME}}.lnk"))
    rm(str(base / APP_NAME / f"{{APP_NAME}}.lnk"))
    try:
        if (base / APP_NAME).exists():
            shutil.rmtree(str(base / APP_NAME), ignore_errors=True)
    except Exception:
        pass

# 3. 删开机自启
try:
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run", 0,
            winreg.KEY_SET_VALUE) as k:
        try: winreg.DeleteValue(k, "TrackerBattery")
        except FileNotFoundError: pass
except Exception:
    pass

# 4. 删卸载注册表
try:
    winreg.DeleteKey(winreg.HKEY_CURRENT_USER,
        r"Software\Microsoft\Windows\CurrentVersion\Uninstall\TrackerBattery")
except Exception:
    pass

# 5. 删安装目录（放在最后，避免删掉自己所在目录导致失败）
import time
time.sleep(0.5)
try:
    # 用 cmd 延迟删除自身目录
    subprocess.Popen(["cmd", "/c", "ping", "127.0.0.1", "-n", "2", ">nul", "&",
                      "rmdir", "/s", "/q", install_dir],
                     creationflags=0x08000000)
except Exception:
    rm(install_dir)
'''
