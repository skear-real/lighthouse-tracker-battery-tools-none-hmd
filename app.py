#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tracker Battery Tools —— 桌面应用入口

双击运行：内部启动本地数据服务，再用 Edge/Chrome 的 app 模式开一个独立窗口
（没有地址栏、没有标签页、没有黑色命令行），关掉窗口后进程自动退出。

  TrackerBattery.exe                 正常启动
  TrackerBattery.exe --mock          演示数据
  TrackerBattery.exe --selftest 6    自检：只验证服务与数据链路，不开窗口
  python app.py                      源码方式运行
"""
from __future__ import annotations

import argparse
import json
import socket
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
IDLE_EXIT = 75.0  # 界面超过这么久没有任何心跳，视为窗口已关闭，进程自动退出

# 当前软件版本（发版时同步改 installer/setup.py 的 APP_VERSION 和仓库 latest.json 的 version）
APP_VERSION = "1.1.1"
# 版本信息放在仓库根目录 latest.json（发版时手动改 version / booth_url / notes），
# 走 raw.githubusercontent.com：无需 token、无 API 限流；下载入口指向 Booth 商品页。
GITHUB_REPO = "skear-real/lighthouse-tracker-battery-tools-none-hmd"
LATEST_JSON_URL = f"https://raw.githubusercontent.com/{GITHUB_REPO}/main/latest.json"
# Booth 商品页（下载入口兜底地址）：正常从 latest.json 的 booth_url 读，读不到时用这个
BOOTH_FALLBACK_URL = "https://skear.booth.pm/items/9388714"

BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def exe_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return APP_DIR


def data_dir() -> Path:
    """运行数据（日志、实例锁）放到 %LOCALAPPDATA%，不污染 exe 所在目录。"""
    import os

    base = os.environ.get("LOCALAPPDATA") or str(exe_dir())
    path = Path(base) / "TrackerBattery"
    try:
        path.mkdir(parents=True, exist_ok=True)
        return path
    except Exception:
        return exe_dir()


LOG_FILE = data_dir() / "last_run.log"
INSTANCE_FILE = data_dir() / "instance.json"
SETTINGS_FILE = data_dir() / "settings.json"

# 界面「设置」里的开关存这里；缺省值保持和以前的行为一致
# base_follow   —— 随 SteamVR 联动基站（daemon：SteamVR 上下沿唤醒/休眠）
# base_on_app   —— 基站随软件开启关闭（软件启动唤醒、关闭休眠，与 SteamVR 无关）
# lang          —— 界面语言：zh / en / ja / ko
DEFAULT_SETTINGS = {"headless": False, "base_follow": False, "base_on_app": False,
                    "overlay": False, "lang": "zh"}

# 「免头显模式」只在本次运行期间有效，绝不落盘：
# 每次启动都从「关闭」开始，read_settings() 用它覆盖磁盘上的值，
# write_settings() 也不会把它写回 settings.json。
# （旧版本会持久化它，导致下次启动自动带虚拟头显，需要用户手动关掉。）
_headless_session = False
# 支持的语言，和 ui.html 里的 I18N 词表保持一致
LANGS = ("zh", "en", "ja", "ko")

# 「随 SteamVR 联动基站」：SteamVR 未连接时，每隔这么久重试一次休眠，
# 避免每轮循环都扫 BLE（太耗资源），又能兜住关闭瞬间漏掉的情况。
SLEEP_RETRY_INTERVAL = 30.0
# SteamVR 上下沿防抖：连续 DEBOUNCE_N 次（每次间隔 poll 秒）读到相同状态才认定翻转，
# 过滤 process_exists 单次轮询偶发抖动导致的「误判 SteamVR 关闭/启动」。
DEBOUNCE_N = 2


def read_settings() -> dict:
    cfg = dict(DEFAULT_SETTINGS)
    try:
        loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        if isinstance(loaded, dict):
            cfg.update(loaded)
    except Exception:
        pass
    # 免头显模式以本次运行的内存状态为准；磁盘上的旧值一律不作数
    cfg["headless"] = _headless_session
    return cfg


def write_settings(**changes) -> dict:
    cfg = read_settings()
    for key, value in changes.items():
        if value is not None:
            cfg[key] = value
    # headless 只活在内存里，不落盘（每次启动都是关闭的）
    cfg.pop("headless", None)
    try:
        SETTINGS_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                 encoding="utf-8")
    except Exception as exc:
        log(f"写设置失败：{exc}")
    return cfg


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass
    if sys.stdout and sys.stdout.isatty():
        print(line)  # noqa: T201  log 内部已判空


# --------------------------------------------------------------- 单实例
def read_instance() -> int | None:
    try:
        data = json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))
        return int(data["port"])
    except Exception:
        return None


def port_alive(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.8) as sock:
            sock.settimeout(0.8)
            # 走 /api/health：这个端点不算“窗口心跳”，否则守候的轮询会让
            # 已关窗的实例永远不会自动退出。
            sock.sendall(b"GET /api/health HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
            sock.shutdown(socket.SHUT_WR)
            data = b""
            while len(data) < 4096:          # 读完整个响应，别半路断开把连接重置了
                chunk = sock.recv(1024)
                if not chunk:
                    break
                data += chunk
            return b"200" in data
    except Exception:
        return False


def write_instance(port: int) -> None:
    try:
        INSTANCE_FILE.write_text(json.dumps({"pid": __import__("os").getpid(), "port": port}),
                                 encoding="utf-8")
    except Exception:
        pass


def clear_instance() -> None:
    try:
        INSTANCE_FILE.unlink()
    except Exception:
        pass


# --------------------------------------------------------------- 窗口
def find_browser() -> str | None:
    for exe in BROWSER_CANDIDATES:
        if Path(exe).exists():
            return exe
    return None


def open_app_window(url: str) -> str:
    """用 Edge/Chrome 的 --app 模式开独立窗口；失败则退回默认浏览器。"""
    exe = find_browser()
    if exe:
        try:
            subprocess.Popen(
                [exe, f"--app={url}", "--no-first-run", "--no-default-browser-check"],
                creationflags=0x08000000,  # CREATE_NO_WINDOW
                close_fds=True,
            )
            return f"app-window: {Path(exe).name}"
        except Exception as exc:
            log(f"浏览器 app 模式启动失败：{exc}")
    webbrowser.open(url)
    return "default-browser"


# --------------------------------------------------------------- 本地服务
def start_server(monitor, port: int | None = None):
    from http.server import ThreadingHTTPServer

    from tracker_battery import Handler

    if port is None:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        sock.close()

    Handler.monitor = monitor
    Handler.follow = follow_control
    Handler.settings = settings_control
    Handler.lighthouse = lighthouse_control
    Handler.quit_close = close_app_windows
    Handler.update = update_control
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True, name="api-server").start()
    return httpd, port


def say(msg: str) -> None:
    """windowed 打包后没有控制台，print 会抛错，所以统一走这里。"""
    log(msg)
    try:
        if sys.stdout:
            print(msg)
    except Exception:
        pass


# --------------------------------------------------------------- 进程检测
APP_TITLE = "Tracker Battery Tools"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "TrackerBatteryDaemon"
DAEMON_FILE = data_dir() / "daemon.json"

_k32 = None
_u32 = None


def _win():
    """懒加载 kernel32 / user32，并固定 64 位句柄的签名。"""
    global _k32, _u32
    if _k32 is None:
        import ctypes
        from ctypes import wintypes

        _k32 = ctypes.windll.kernel32
        _u32 = ctypes.windll.user32
        _k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        _k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        _k32.CloseHandle.argtypes = [wintypes.HANDLE]
        _k32.OpenProcess.restype = wintypes.HANDLE
        _k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        _k32.ReadProcessMemory.restype = wintypes.BOOL
        _k32.ReadProcessMemory.argtypes = [
            wintypes.HANDLE, wintypes.LPCVOID, wintypes.LPVOID,
            ctypes.c_size_t, ctypes.POINTER(ctypes.c_size_t)]
        _u32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        _u32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
    return _k32, _u32


def process_exists(name: str) -> bool:
    """用 Toolhelp 快照查进程，比反复起 tasklist 子进程轻得多。"""
    try:
        _win()
        import ctypes
        from ctypes import wintypes

        class ENTRY(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.CHAR * 260),
            ]

        snap = _k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap in (0, -1, 0xFFFFFFFFFFFFFFFF):
            return True
        try:
            entry = ENTRY()
            entry.dwSize = ctypes.sizeof(ENTRY)
            target = name.lower()
            ok = _k32.Process32First(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.decode("mbcs", "ignore").lower() == target:
                    return True
                ok = _k32.Process32Next(snap, ctypes.byref(entry))
            return False
        finally:
            _k32.CloseHandle(snap)
    except Exception:
        return True  # 查不到就当它还在，避免误关窗口


def steamvr_up() -> bool:
    # vrserver.exe 是 SteamVR 的核心服务进程；只要它还活着就算 SteamVR 在运行。
    # 但有时关闭 SteamVR 后 vrserver 残留、或只有 vrmonitor 卡住，因此再补一层
    # 辅助进程检测，避免「vrserver 已退但 SteamVR 实际还卡着」的误判。
    return process_exists("vrserver.exe") or process_exists("vrcompositor.exe")


def kill_pid(pid: int | None) -> None:
    if not pid:
        return
    try:
        _win()
        handle = _k32.OpenProcess(0x0001, False, int(pid))  # PROCESS_TERMINATE
        if handle:
            _k32.TerminateProcess(handle, 0)
            _k32.CloseHandle(handle)
    except Exception:
        pass


def close_app_windows() -> list:
    """只关标题精确等于本应用名的窗口，不碰用户其它浏览器窗口。"""
    closed = []
    try:
        _win()
        import ctypes
        from ctypes import wintypes

        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            if not _u32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(512)
            _u32.GetWindowTextW(hwnd, buf, 512)
            if buf.value.strip() == APP_TITLE:
                # 先 WM_CLOSE（Chromium 响应），再用 WM_SYSCOMMAND/SC_CLOSE 兜底
                _u32.PostMessageW(hwnd, 0x0010, 0, 0)          # WM_CLOSE
                _u32.PostMessageW(hwnd, 0x0112, 0xF060, 0)     # WM_SYSCOMMAND + SC_CLOSE
                closed.append(int(hwnd))
                log("sent WM_CLOSE to app window")
            return True

        _u32.EnumWindows(CB(_cb), 0)
    except Exception as exc:
        log(f"close_app_windows failed: {exc}")
    return closed


def focus_app_window() -> bool:
    """已经有窗口时把它拉到前台，而不是再开一个。"""
    import ctypes
    from ctypes import wintypes

    hit = []

    def _cb(hwnd, _lparam):
        if not _u32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(512)
        _u32.GetWindowTextW(hwnd, buf, 512)
        if buf.value.strip() == APP_TITLE:
            _u32.ShowWindow(hwnd, 9)       # SW_RESTORE
            _u32.SetForegroundWindow(hwnd)
            hit.append(hwnd)
        return True

    try:
        _win()
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        _u32.EnumWindows(CB(_cb), 0)
    except Exception:
        return False
    return bool(hit)


# --------------------------------------------------------------- 自启动
def launch_command(with_daemon: bool = True) -> str:
    if getattr(sys, "frozen", False):
        base = f'"{Path(sys.executable).resolve()}"'
    else:
        py = Path(sys.executable)
        pyw = py.with_name("pythonw.exe")
        interp = pyw if pyw.exists() else py
        base = f'"{interp}" "{APP_DIR / "app.py"}"'
    return f"{base} --daemon" if with_daemon else base


def read_autostart() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            return winreg.QueryValueEx(key, RUN_NAME)[0]
    except Exception:
        return None


def set_autostart(enabled: bool) -> bool:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, launch_command(True))
            else:
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                except FileNotFoundError:
                    pass
        log(f"autostart {'enabled' if enabled else 'disabled'}")
        return True
    except Exception as exc:
        log(f"autostart 设置失败：{exc}")
        return False


def spawn_daemon() -> bool:
    """从界面里拉起后台守候。"""
    if getattr(sys, "frozen", False):
        cmd = [str(Path(sys.executable).resolve())]
    else:
        cmd = [str(Path(sys.executable)), str(APP_DIR / "app.py")]
    cmd.append("--daemon")
    try:
        subprocess.Popen(cmd, creationflags=0x08000000, close_fds=True)
        log("daemon spawned from UI")
        return True
    except Exception as exc:
        log(f"spawn daemon failed: {exc}")
        return False


def follow_state() -> dict:
    return {
        "ok": True,
        "daemon": daemon_alive(),
        "autostart": read_autostart() is not None,
        "steamvr": steamvr_up(),
    }


def follow_control(action: str = "") -> dict:
    """界面上的「随 SteamVR 自动开关」：on / off（不带 action 就只查状态）。"""
    action = (action or "").strip().lower()
    if action == "on":
        set_autostart(True)
        if not daemon_alive():
            spawn_daemon()
            deadline = time.time() + 5.0
            while time.time() < deadline and not daemon_alive():
                time.sleep(0.2)
    elif action == "off":
        pid = daemon_pid()
        if pid and daemon_alive():
            kill_pid(pid)
            try:
                DAEMON_FILE.unlink()
            except Exception:
                pass
            time.sleep(0.4)
        set_autostart(False)
    return follow_state()


# --------------------------------------------------------------- 设置面板
_headless_busy = False


def _reset_headless_session(reason: str = "") -> None:
    """把免头显模式复位为关闭，并收掉由它拉起的 SteamVR。

    关窗口后进程不会立刻退出（等心跳超时），这期间再「打开软件」会复用同一个
    进程，内存里的开关就被带到下一次打开了 —— 所以每次新开窗口都要复位。
    """
    global _headless_session
    was = _headless_session
    _headless_session = False
    log(f"settings: headless reset（{reason or '新窗口'}，原本 "
        f"{'on' if was else 'off'}）")
    if not was:
        return
    try:
        stop_spawned_vrserver()          # 真头显在用的话它自己会跳过
    except Exception as exc:
        log(f"headless reset: stop vrserver failed: {exc}")
    try:
        restore_headless_config()
    except Exception as exc:
        log(f"headless reset: restore config failed: {exc}")


def _remote_reset_headless(url: str) -> None:
    """让已在运行的实例把免头显复位（新窗口复用了旧进程时调用）。"""
    import urllib.request

    try:
        req = urllib.request.Request(
            url.rstrip("/") + "/api/settings?action=headless-reset")
        with urllib.request.urlopen(req, timeout=5) as rsp:
            rsp.read(400)
        log("reuse: asked running instance to reset headless")
    except Exception as exc:
        log(f"reuse: reset headless failed: {exc}")


def _set_headless_session(on: bool) -> None:
    """切换「免头显模式」。只改内存，不写 settings.json —— 下次启动仍是关闭。"""
    global _headless_session
    on = bool(on)
    if on == _headless_session:
        return
    _headless_session = on
    log(f"settings: headless {'on' if on else 'off'}（仅本次运行，不保存）")


def purge_persisted_headless() -> None:
    """清掉旧版本写进 settings.json 的 headless 字段。

    这个键现在不该存在；留着不会被读取，但会让人误以为设置被记住了。
    """
    try:
        loaded = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(loaded, dict) or "headless" not in loaded:
        return
    loaded.pop("headless", None)
    try:
        SETTINGS_FILE.write_text(json.dumps(loaded, ensure_ascii=False, indent=2),
                                encoding="utf-8")
        log("settings: 已移除持久化的 headless 字段")
    except Exception as exc:
        log(f"清理 headless 字段失败：{exc}")


def _ensure_headless_vr() -> None:
    """打开「免头显看电量」时，如果 SteamVR 没跑，就地把它以空头显方式拉起来。"""
    global _headless_busy

    if steamvr_up():
        return
    _headless_busy = True
    try:
        # 28 秒在冷启动（Steam 客户端没在跑、要连驱动）时经常不够，
        # 实测本机需要 45 秒以上，放宽到 75 秒。
        ok = start_steamvr(75.0)
        log(f"settings: headless on -> steamvr {'started' if ok else 'failed'}")
    except Exception as exc:
        log(f"settings: headless start failed: {exc}")
    finally:
        _headless_busy = False


def settings_state() -> dict:
    """给设置面板的一份状态：两个开关 + SteamVR / 头显的实际情况。"""
    cfg = read_settings()
    state = follow_state()
    state.update({
        "headless": bool(cfg.get("headless", False)),
        "base_follow": bool(cfg.get("base_follow", False)),
        "base_on_app": bool(cfg.get("base_on_app", False)),
        "overlay": bool(cfg.get("overlay", False)),
        "lang": str(cfg.get("lang") or "zh"),
        "headless_busy": _headless_busy,
        "runtime_installed": vr_runtime_dir() is not None,
        "hmd": _real_hmd_connected(),
    })
    return state


def settings_control(action: str = "") -> dict:
    """设置面板的动作：headless-on/off、follow-on/off、base-follow-on/off，
    不带 action 只查状态。"""
    action = (action or "").strip().lower()
    if action in ("headless-reset", "reset-headless"):
        # 新窗口打开 = 用户又打开了一次软件：免头显必须回到关闭
        _reset_headless_session("新窗口打开")
    elif action == "headless-on":
        _set_headless_session(True)
        if not steamvr_up():
            threading.Thread(target=_ensure_headless_vr, daemon=True,
                             name="headless-vr").start()
    elif action == "headless-off":
        _set_headless_session(False)
        stop_spawned_vrserver()          # 真头显在用的话它自己会跳过
        restore_headless_config()        # 还原 steamvr.vrsettings，去掉 null 占位头显
    elif action == "follow-on":
        follow_control("on")
    elif action == "follow-off":
        follow_control("off")
    elif action == "base-follow-on":
        write_settings(base_follow=True)
    elif action == "base-follow-off":
        write_settings(base_follow=False)
    elif action == "overlay-on":
        write_settings(overlay=True)
        try:
            from vr_overlay import enable_overlay
            enable_overlay()
        except Exception as exc:
            log(f"settings: overlay enable failed: {exc}")
    elif action == "overlay-off":
        write_settings(overlay=False)
        try:
            from vr_overlay import disable_overlay
            disable_overlay()
        except Exception as exc:
            log(f"settings: overlay disable failed: {exc}")
    elif action == "base-on-app-on":
        write_settings(base_on_app=True)
    elif action == "base-on-app-off":
        write_settings(base_on_app=False)
    elif action.startswith("lang-"):
        code = action[5:]
        if code in LANGS:
            write_settings(lang=code)
    return settings_state()


# --------------------------------------------------------------- 基站电源控制
def lighthouse_control(action: str = "", address: str = "") -> dict:
    """基站蓝牙电源控制。

    action 可选：
      scan        —— 扫描周围基站并返回电源状态
      power-on    —— 唤醒指定基站（address 必填）
      power-off   —— 休眠指定基站（address 必填）
    """
    try:
        from lighthouse_power import get_controller
    except Exception as exc:  # 打包漏了依赖等情况
        return {"ok": False, "error": f"基站电源模块不可用：{exc}"}

    action = (action or "").strip().lower()
    ctrl = get_controller()

    if action in ("scan", "scan-fast"):
        try:
            # scan-fast 只做广播扫描、不逐台连接探测版本/状态（8s vs 20s），
            # 供界面周期性刷新用，电源状态由后端缓存补齐。
            items = ctrl.scan(probe=(action == "scan"))
            return {
                "ok": True,
                "lighthouses": [
                    {
                        "address": lh.address,
                        "name": lh.name,
                        "version": lh.version,
                        "powered": lh.powered,
                        "rssi": lh.rssi,
                        "error": lh.error,
                        "stale": lh.stale,
                    }
                    for lh in items
                ],
            }
        except Exception as exc:
            return {"ok": False, "error": f"扫描失败：{exc}"}

    if action in ("power-on", "power-off"):
        if not address:
            return {"ok": False, "error": "缺少基站地址"}
        wake = action == "power-on"
        result = ctrl.set_power(address, wake)
        if result.get("ok"):
            log(f"lighthouse {address} -> {'power-on' if wake else 'power-off'} "
                f"(v{result.get('version')})")
        else:
            log(f"lighthouse {address} power control failed: {result.get('error')}")
        return result

    if action in ("power-on-all", "power-off-all"):
        wake = action == "power-on-all"
        result = ctrl.set_power_all(wake)
        if result.get("ok"):
            log(f"lighthouse all -> {'power-on' if wake else 'power-off'} "
                f"({result.get('succeeded')}/{result.get('total')})")
        else:
            log(f"lighthouse all power control failed: {result.get('error')}")
        return result

    return {"ok": False, "error": f"未知动作：{action or '（空）'}"}


# ------------------------------------------------------------------ 软件内更新
# 检查 GitHub Releases 最新版本 -> 下载安装包 -> 拉起静默安装器覆盖替换。
# 版本比较只看数字段：tag 形如 1.4.0 / v1.4.0 / ver1.4.0 都能解析。
_update_state = {"latest": "", "body": "", "booth_url": ""}


def _version_tuple(v: str) -> tuple[int, ...]:
    import re
    nums = re.findall(r"\d+", str(v))
    return tuple(int(x) for x in nums[:4])


def update_control(action: str = "") -> dict:
    action = (action or "").strip().lower()
    if action == "check":
        return _update_check()
    if action == "open":
        return _update_open()
    if action == "status":
        return {"ok": True, "current": APP_VERSION, **_update_state}
    return {"ok": False, "error": f"未知动作：{action or '（空）'}"}


def _update_check() -> dict:
    import urllib.request
    try:
        req = urllib.request.Request(LATEST_JSON_URL,
                                     headers={"User-Agent": "TrackerBattery"})
        with urllib.request.urlopen(req, timeout=8) as r:
            data = json.loads(r.read().decode("utf-8"))
        latest = str(data.get("version") or "")
        booth_url = str(data.get("booth_url") or "")
        notes = str(data.get("notes") or "")
        has_update = bool(latest) and _version_tuple(latest) > _version_tuple(APP_VERSION)
        _update_state.update({"latest": latest, "body": notes, "booth_url": booth_url})
        return {"ok": True, "current": APP_VERSION, "latest": latest,
                "has_update": has_update, "body": notes, "booth_url": booth_url}
    except Exception as exc:
        return {"ok": False, "current": APP_VERSION,
                "error": f"检查更新失败：{exc}"}


def _update_open() -> dict:
    """打开系统浏览器跳转到 Booth 商品页。

    Booth 的下载链接需要登录 + 已购买，无法匿名自动下载，所以「下载」这一步
    交给用户：跳转到 Booth 商品页，用户在 Booth 里自己下载安装包再安装。
    """
    import webbrowser
    url = _update_state.get("booth_url") or ""
    if not url:
        info = _update_check()
        url = info.get("booth_url") or ""
    if not url:
        url = BOOTH_FALLBACK_URL
    try:
        webbrowser.open(url)
    except Exception as exc:
        return {"ok": False, "error": f"无法打开浏览器：{exc}"}
    return {"ok": True, "url": url}


def autostart(mode: str) -> int:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                            winreg.KEY_SET_VALUE | winreg.KEY_QUERY_VALUE) as key:
            if mode == "install":
                cmd = launch_command(True)
                winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, cmd)
                log(f"autostart installed: {cmd}")
                say(f"已设为开机自启（跟随 SteamVR 后台守候）：\n  {cmd}")
                return 0
            if mode == "remove":
                try:
                    winreg.DeleteValue(key, RUN_NAME)
                    say("已取消开机自启")
                except FileNotFoundError:
                    say("本来就没有设置开机自启")
                return 0
            try:
                value = winreg.QueryValueEx(key, RUN_NAME)[0]
            except FileNotFoundError:
                value = None
            say(f"开机自启：{value or '未设置'}")
            return 0
    except Exception as exc:
        say(f"注册表操作失败：{exc}")
        return 1


# --------------------------------------------------------------- 守护进程
def daemon_pid() -> int | None:
    try:
        return int(json.loads(DAEMON_FILE.read_text(encoding="utf-8"))["pid"])
    except Exception:
        return None


def daemon_alive() -> bool:
    pid = daemon_pid()
    if not pid:
        return False
    try:
        _win()
        # 进程还活着只是第一步；还必须确认它就是我们的 daemon，而不是
        # 旧 daemon 死亡后 pid 被系统复用给了其它进程。这里校验两点：
        # 1) pid 可打开（进程存在） 2) 命令行含 --daemon。
        handle = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        _k32.CloseHandle(handle)
        # 命令行校验：daemon 一定带 --daemon 参数。若读不到命令行（返回空串），
        # 说明目标进程不是我们可控的进程，宁可判定「未运行」也不误判「运行中」，
        # 否则 run_daemon 开头的 daemon_alive() 会直接 return，导致根本没有 daemon
        # 在监听 SteamVR，随 SteamVR 联动彻底失效。
        cmd = _proc_cmdline(pid)
        if not cmd:
            return False
        return "--daemon" in cmd.lower()
    except Exception:
        return False


def write_daemon_pid() -> None:
    import os

    try:
        DAEMON_FILE.write_text(json.dumps({"pid": os.getpid()}), encoding="utf-8")
    except Exception:
        pass


def child_command(args) -> list:
    if getattr(sys, "frozen", False):
        cmd = [str(Path(sys.executable).resolve())]
    else:
        cmd = [str(Path(sys.executable)), str(APP_DIR / "app.py")]
    if args.mock:
        cmd.append("--mock")
    if args.interval:
        cmd += ["--interval", str(args.interval)]
    return cmd


def run_daemon(args) -> int:
    """常驻：SteamVR 起来就开窗口，SteamVR 关掉就收窗口。"""
    if daemon_alive():
        log("daemon already running")
        return 0
    write_daemon_pid()
    log(f"daemon started (poll={args.poll}s)")

    state = "idle"      # idle | spawned（已发起启动）| shown（实例确认可用）
    suppressed = False  # 用户主动关了窗口，SteamVR 本轮不再弹
    retries = 0
    # 冷启动正确初始化：先探测一次真实 SteamVR 状态，避免 daemon 重启时
    # prev_alive 初始为 False、而 SteamVR 实际已运行，导致第一轮误判为「刚关闭」，
    # 进而错误地休眠基站 / 关窗。这里直接读真实状态作为基线，不触发任何沿动作。
    prev_alive = steamvr_up()
    prev_inst = False
    spawn_at = 0.0
    close_at = 0.0      # 已发 WM_CLOSE 关窗请求的时刻，超宽限期还没退再兜底强杀
    sleep_at = 0.0      # 上次对「SteamVR 未连接」触发基站休眠的时刻（节流用）
    # 状态防抖：process_exists 单次轮询可能因权限/并发偶发抖动，
    # 必须连续 debounce_hits 次读到相同状态才认定翻转，过滤「detected/down」抖动。
    debounce_hits = 0
    debounced_alive = prev_alive

    try:
        while True:
            alive = steamvr_up()
            port = read_instance()
            inst_alive = bool(port and port_alive(port))

            # 防抖：只在读到与「已确认状态」不同的值时累计，连续 DEBOUNCE_N 次
            # 相同才翻转 debounced_alive；一旦回摆就清零重新计。
            if alive == debounced_alive:
                debounce_hits = 0
            else:
                debounce_hits += 1
                if debounce_hits >= DEBOUNCE_N:
                    debounced_alive = alive
                    debounce_hits = 0
            # 后续所有沿判断改用防抖后的状态，而非原始 alive。
            alive = debounced_alive

            if alive:
                if not prev_alive:          # SteamVR 刚启动，重新允许弹窗
                    suppressed = False
                    retries = 0
                    spawn_at = 0.0
                    log("steamvr detected")
                    # 「随 SteamVR 联动基站」：SteamVR 启动 -> 唤醒全部基站
                    if read_settings().get("base_follow", False):
                        try:
                            from lighthouse_power import get_controller
                            r = get_controller().set_power_all(True)
                            log(f"base-follow: steamvr up -> wake all "
                                f"({r.get('succeeded')}/{r.get('total')})")
                        except Exception as exc:
                            log(f"base-follow wake failed: {exc}")

                if inst_alive:
                    if state != "shown":
                        log(f"window ready on port {port}")
                    state = "shown"
                else:
                    if prev_inst and state == "shown":
                        # 刚才还在，现在没了 → 用户自己关的，本轮不再弹
                        suppressed = True
                        state = "idle"
                        log("window closed by user; idle until next SteamVR start")

                    if not suppressed:
                        stale = spawn_at and time.time() - spawn_at > 10
                        if state != "shown" and (state != "spawned" or stale):
                            if retries < 3:
                                try:
                                    subprocess.Popen(
                                        child_command(args),
                                        creationflags=0x08000000,
                                        close_fds=True,
                                    )
                                    state = "spawned"
                                    spawn_at = time.time()
                                    retries += 1
                                    log(f"steamvr up -> opening window (try {retries})")
                                except Exception as exc:
                                    log(f"launch failed: {exc}")
                                    state = "idle"
            else:
                # SteamVR 关闭：做完整收尾（关窗口 + 休眠基站 + 强杀窗口进程 + 清实例文件）。
                # 不依赖 inst_alive/prev_alive 的跳变判断——无论窗口进程处于什么状态，
                # 只要 SteamVR 关了，就要把窗口和进程都收干净，避免残留。

                # 跳变沿：SteamVR 刚关闭，触发一次性动作（关窗 + 休眠基站）。
                if prev_alive:
                    close_at = time.time()
                    close_app_windows()
                    log("steamvr down -> closing window")
                    # 还原 headless 配置：SteamVR 已关，把 null 占位头显的配置清掉，
                    # 避免下次 SteamVR 正常启动时还带一个虚拟头显。
                    restore_headless_config()
                    sleep_at = 0.0   # 复位节流，让跳变沿立即休眠一次

                # 「随 SteamVR 联动基站」：只要检测到 SteamVR 未连接，就自动休眠基站。
                # 跳变沿那次立即休眠；之后进入「未连接」状态仍按节流间隔持续兜底重试，
                # 覆盖「关闭瞬间漏掉（BLE 超时 / daemon 重启 / 状态抖动）」的场景。
                if read_settings().get("base_follow", False):
                    if time.time() - sleep_at >= SLEEP_RETRY_INTERVAL:
                        try:
                            from lighthouse_power import get_controller
                            r = get_controller().set_power_all(False)
                            sleep_at = time.time()
                            log(f"base-follow: steamvr down -> sleep all "
                                f"({r.get('succeeded')}/{r.get('total')})")
                        except Exception as exc:
                            sleep_at = time.time()
                            log(f"base-follow sleep failed: {exc}")

                # 兜底：宽限期一过就强杀窗口进程并清实例文件。
                # 即便窗口进程已经自己退出（inst_alive 变 False），也照样清理残留。
                if close_at and time.time() - close_at > 8.0:
                    close_app_windows()
                    kill_window_processes()
                    log("steamvr down -> force-killed window process")
                    close_at = 0.0

                # 持续清理：SteamVR 处于关闭态期间，只要实例文件还残留（窗口进程
                # 没正常清掉）就继续尝试收尾。覆盖「daemon 重启时 SteamVR 已关、
                # 但窗口/实例文件仍残留」的场景——此时 prev_alive 一开始就是 False，
                # close_at 永远不触发，需要这里的兜底来清。
                elif not inst_alive and (read_instance() is not None):
                    kill_window_processes()
                    close_app_windows()
                    log("steamvr down -> cleaned stale instance")

                state = "idle"
                suppressed = False
                retries = 0
                spawn_at = 0.0

            prev_alive = alive
            prev_inst = inst_alive
            time.sleep(max(1.0, args.poll))
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            DAEMON_FILE.unlink()
        except Exception:
            pass
        log("daemon stopped")


def port_pid() -> int | None:
    try:
        return int(json.loads(INSTANCE_FILE.read_text(encoding="utf-8"))["pid"])
    except Exception:
        return None


def _proc_cmdline(pid: int) -> str:
    """读进程命令行（用于区分窗口进程 / daemon / 引导进程）。失败返回空串。

    用 ctypes 直接读目标进程 PEB 里的 CommandLine，不依赖 wmic（新系统已弃用，
    缺失时会导致误判）。读不到时返回空串，由调用方用 pid 兜底。
    """
    import ctypes
    from ctypes import wintypes

    try:
        _win()
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        PROCESS_VM_READ = 0x0010
        handle = _k32.OpenProcess(
            PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_VM_READ, False, pid)
        if not handle:
            return ""

        try:
            # 用 NtQueryInformationProcess 拿 PEB 地址
            class PROCESS_BASIC_INFORMATION(ctypes.Structure):
                _fields_ = [
                    ("Reserved1", ctypes.c_void_p),
                    ("PebBaseAddress", ctypes.c_void_p),
                    ("Reserved2", ctypes.c_void_p * 2),
                    ("UniqueProcessId", ctypes.c_void_p),
                    ("Reserved3", ctypes.c_void_p),
                ]

            ntdll = ctypes.WinDLL("ntdll")
            pbi = PROCESS_BASIC_INFORMATION()
            ret_len = wintypes.ULONG(0)
            status = ntdll.NtQueryInformationProcess(
                handle, 0, ctypes.byref(pbi),
                ctypes.sizeof(pbi), ctypes.byref(ret_len))
            if status != 0 or not pbi.PebBaseAddress:
                return ""

            # 读 PEB.ProcessParameters.CommandLine
            # 64 位下 PEB 偏移：ProcessParameters 在 PEB+0x20，
            # CommandLine 在 ProcessParameters+0x70（UNICODE_STRING）
            is_64 = ctypes.sizeof(ctypes.c_void_p) == 8
            peb = ctypes.c_void_p(pbi.PebBaseAddress)
            pp_off = 0x20 if is_64 else 0x10
            params = ctypes.c_void_p()
            if not _read_proc_mem(handle, peb.value + pp_off, ctypes.byref(params),
                                  ctypes.sizeof(params)):
                return ""

            cl_off = 0x70 if is_64 else 0x40
            buf_ptr = ctypes.c_void_p()
            buf_len = wintypes.USHORT(0)
            # UNICODE_STRING = {USHORT Length; USHORT MaxLength; PWSTR Buffer}
            # Length 在 +cl_off，Buffer 在 +cl_off + 8
            if not _read_proc_mem(handle, params.value + cl_off,
                                  ctypes.byref(buf_len), ctypes.sizeof(buf_len)):
                return ""
            if not _read_proc_mem(handle, params.value + cl_off + 8,
                                  ctypes.byref(buf_ptr), ctypes.sizeof(buf_ptr)):
                return ""
            if not buf_ptr.value or buf_len.value <= 0:
                return ""

            nbytes = min(buf_len.value, 2048)
            raw = (ctypes.c_wchar * (nbytes // 2 + 1))()
            if not _read_proc_mem(handle, buf_ptr.value, raw, nbytes):
                return ""
            return raw.value
        finally:
            _k32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


def _read_proc_mem(handle, address, buffer, size) -> bool:
    """读目标进程内存；失败返回 False。"""
    import ctypes
    from ctypes import wintypes
    try:
        read = ctypes.c_size_t(0)
        ok = _k32.ReadProcessMemory(handle, ctypes.c_void_p(address),
                                    buffer, size, ctypes.byref(read))
        return bool(ok)
    except Exception:
        return False


def kill_window_processes() -> None:
    """SteamVR 关闭时彻底收尾：杀掉窗口进程 + 清理实例文件。

    只杀「窗口进程」（命令行不含 --daemon 的 TrackerBattery 进程），
    保留 daemon 自身与其 onefile 引导进程，避免误杀自己。
    多重保险：命令行含 --daemon 的跳过；读不到命令行时绝不杀自己（os.getpid()）
    和 daemon.json 里记录的 pid，宁可漏杀也不误杀 daemon。
    """
    import os
    me = os.getpid()
    dp = daemon_pid()
    killed = 0
    for pid in find_pids("TrackerBattery.exe"):
        # 最终兜底：绝不杀自己或 daemon 记录的 pid
        if pid == me or (dp and pid == dp):
            continue
        cmd = _proc_cmdline(pid).lower()
        # 含 --daemon 的是 daemon 或它的引导进程，跳过
        if "--daemon" in cmd:
            continue
        # 命令行读不到（cmd 为空）时：不可能是引导进程（引导进程命令行也含 --daemon，
        # 读不到说明权限/环境问题），为安全起见跳过——避免误杀 daemon 一族。
        if not cmd:
            continue
        kill_pid(pid)
        killed += 1
    if killed:
        log(f"killed {killed} window process(es)")
    clear_instance()


# --------------------------------------------------------------- 免头显启动
_vr_spawned_pid = None


def find_pids(name: str) -> list[int]:
    """按进程名列出全部 pid。"""
    pids = []
    try:
        _win()
        import ctypes
        from ctypes import wintypes

        class ENTRY(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.CHAR * 260),
            ]

        snap = _k32.CreateToolhelp32Snapshot(0x00000002, 0)
        if snap in (0, -1):
            return pids
        try:
            entry = ENTRY()
            entry.dwSize = ctypes.sizeof(ENTRY)
            target = name.lower()
            ok = _k32.Process32First(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.decode("mbcs", "ignore").lower() == target:
                    pids.append(int(entry.th32ProcessID))
                ok = _k32.Process32Next(snap, ctypes.byref(entry))
        finally:
            _k32.CloseHandle(snap)
    except Exception:
        pass
    return pids


def vr_paths() -> dict:
    """读 openvrpaths.vrpath，拿到 runtime / config 目录。"""
    import os

    try:
        raw = Path(os.environ.get("LOCALAPPDATA", "")) / "openvr" / "openvrpaths.vrpath"
        return json.loads(raw.read_text(encoding="utf-8-sig")) or {}
    except Exception:
        return {}


def _registry_steam_roots() -> list[Path]:
    """从注册表读 Steam 安装目录。HKCU\\SteamPath 最准，HKLM 两种视图兜底。"""
    roots: list[Path] = []
    if sys.platform != "win32":
        return roots
    try:
        import winreg
    except Exception:
        return roots
    probes = (
        (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam", "SteamPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam", "InstallPath"),
        (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Valve\Steam", "InstallPath"),
    )
    for hive, key, value in probes:
        try:
            with winreg.OpenKey(hive, key) as handle:
                raw = winreg.QueryValueEx(handle, value)[0]
        except OSError:
            continue
        if not raw:
            continue
        # SteamPath 有时写成正斜杠（C:/Steam），统一成反斜杠再判断
        root = Path(str(raw).replace("/", "\\"))
        if root.is_dir() and root not in roots:
            roots.append(root)
    return roots


def _steamvr_in_steam_root(steam_root: Path) -> Path | None:
    """在一个 Steam 根目录及其所有库目录里找 SteamVR。"""
    libs: list[Path] = [steam_root]
    try:
        text = (steam_root / "steamapps" / "libraryfolders.vdf").read_text(
            encoding="utf-8", errors="ignore"
        )
    except Exception:
        text = ""
    if text:
        # 新旧两种 VDF 写法里，库路径都是一个带盘符的引号字符串；
        # 直接切引号取候选，比解析 VDF 结构稳，也不怕格式变动。
        for token in text.split('"'):
            token = token.strip()
            if len(token) > 2 and token[1] == ":" and token[2] in "\\/":
                lib = Path(token.replace("\\\\", "\\"))
                if lib.is_dir() and lib not in libs:
                    libs.append(lib)
    for lib in libs:
        cand = lib / "steamapps" / "common" / "SteamVR"
        if (cand / "bin").is_dir():
            return cand
    return None


_runtime_dir_cache: Path | None = None


def vr_runtime_dir() -> Path | None:
    global _runtime_dir_cache
    if _runtime_dir_cache is not None:
        return _runtime_dir_cache

    # 1. SteamVR 自己写的 openvrpaths.vrpath 最可靠，优先用
    for rt in vr_paths().get("runtime") or []:
        if (Path(rt) / "bin").is_dir():
            _runtime_dir_cache = Path(rt)
            return _runtime_dir_cache

    # 2. 注册表拿 Steam 安装目录，再扫它的所有库目录（装在别的盘也能找到）
    for root in _registry_steam_roots():
        found = _steamvr_in_steam_root(root)
        if found:
            _runtime_dir_cache = found
            return found

    # 3. 最后兜底：Steam 默认安装位置
    for guess in (r"C:\Program Files (x86)\Steam", r"C:\Program Files\Steam"):
        found = _steamvr_in_steam_root(Path(guess))
        if found:
            _runtime_dir_cache = found
            return found

    return None


def find_vr_exe(name: str) -> Path | None:
    rt = vr_runtime_dir()
    if not rt:
        return None
    for sub in ("bin/win64", "bin/win32", "bin"):
        exe = rt / sub / name
        if exe.exists():
            return exe
    return None


def vr_settings_file() -> Path | None:
    for cfg in vr_paths().get("config") or []:
        f = Path(cfg) / "steamvr.vrsettings"
        if f.exists():
            return f
    return None


_headless_cfg_dirty = False


def apply_headless_config() -> bool:
    """没有头显时 SteamVR 会卡在等 HMD，设备系统根本不初始化。

    这里把 requireHmd 关掉、启用 null 驱动（提供一个占位头显），
    设备才会被枚举出来。返回 True 表示这份配置是我们改的、退出时要还原。
    """
    global _headless_cfg_dirty

    path = vr_settings_file()
    if not path:
        log("steamvr.vrsettings 未找到，跳过 headless 配置")
        return False
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        log(f"读 steamvr.vrsettings 失败：{exc}")
        return False

    section = data.setdefault("steamvr", {})
    null_drv = data.get("driver_null") or {}
    if section.get("requireHmd") is False and null_drv.get("enable") is True:
        log("headless 配置已就绪，无需改动")
        return False

    path.with_suffix(".vrsettings.tb-backup").write_text(
        json.dumps(data, ensure_ascii=False, indent=3), encoding="utf-8"
    )
    section["requireHmd"] = False
    data["driver_null"] = {"enable": True}
    try:
        path.write_text(json.dumps(data, ensure_ascii=False, indent=3), encoding="utf-8")
        _headless_cfg_dirty = True
        log("applied headless config (requireHmd=false, driver_null=on)")
        return True
    except Exception as exc:
        log(f"写 steamvr.vrsettings 失败：{exc}")
        return False


def restore_headless_config() -> None:
    global _headless_cfg_dirty

    path = vr_settings_file()
    if not path:
        _headless_cfg_dirty = False
        return
    backup = path.with_suffix(".vrsettings.tb-backup")
    # 只要有备份就还原（不只看进程内标志）：headless 配置可能由上一次运行写入，
    # 当前进程没 apply 过但备份仍在，关闭 headless 时也要把虚拟头显清掉。
    if backup.exists():
        try:
            path.write_text(backup.read_text(encoding="utf-8"), encoding="utf-8")
            backup.unlink()
            log("restored original steamvr.vrsettings")
        except Exception as exc:
            log(f"还原 steamvr.vrsettings 失败：{exc}")
    else:
        # 没有备份：手动把 headless 痕迹清掉，避免关闭无头显后仍残留虚拟头显
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            section = data.get("steamvr") or {}
            changed = False
            if section.get("requireHmd") is False:
                section["requireHmd"] = True
                changed = True
            null_drv = data.get("driver_null") or {}
            if null_drv.get("enable") is True:
                null_drv["enable"] = False
                data["driver_null"] = null_drv
                changed = True
            if changed:
                path.write_text(json.dumps(data, ensure_ascii=False, indent=3),
                                encoding="utf-8")
                log("cleared headless config (requireHmd=true, driver_null=off)")
        except Exception as exc:
            log(f"清除 headless 配置失败：{exc}")
    _headless_cfg_dirty = False


def start_steamvr(wait: float = 28.0) -> bool:
    """没头显也要读电量：用 vrstartup 完整启动 SteamVR。

    注意：只启动 vrserver.exe 是不够的 —— 实测它会卡在初始化阶段
    （日志停在 web server 启动之后，驱动一个都不加载），必须走
    vrstartup/vrmonitor 的完整引导流程，驱动才会上线。
    """
    global _vr_spawned_pid

    if steamvr_up():
        return False

    exe = find_vr_exe("vrstartup.exe")
    if not exe:
        log("vrstartup.exe not found")
        return False

    apply_headless_config()

    try:
        subprocess.Popen([str(exe)], cwd=str(exe.parent),
                         creationflags=0x08000000, close_fds=True)
        log(f"launched {exe.name}")
    except Exception as exc:
        log(f"launch vrstartup failed: {exc}")
        return False

    deadline = time.time() + wait
    while time.time() < deadline:
        if steamvr_up():
            time.sleep(4.0)          # 等驱动把 dongle 上的设备枚举出来
            monitors = find_pids("vrmonitor.exe")
            _vr_spawned_pid = monitors[0] if monitors else None
            log(f"steamvr ready (vrmonitor pid={_vr_spawned_pid})")
            minimize_steamvr_window()
            return True
        time.sleep(0.5)
    log("steamvr did not come up in time")
    return False


def minimize_steamvr_window() -> None:
    """把 SteamVR 自己的窗口收起来，别挡着电量窗口。"""
    import ctypes
    from ctypes import wintypes

    try:
        _win()

        def _cb(hwnd, _lparam):
            if not _u32.IsWindowVisible(hwnd):
                return True
            buf = ctypes.create_unicode_buffer(512)
            _u32.GetWindowTextW(hwnd, buf, 512)
            if buf.value.strip() == "SteamVR":
                _u32.ShowWindow(hwnd, 6)   # SW_MINIMIZE
            return True

        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        _u32.EnumWindows(CB(_cb), 0)
    except Exception:
        pass


_monitor_ref = None


def _real_hmd_connected() -> bool:
    """头显是不是真的接上了（而不是我们塞的 null 占位头显）。

    复用 Monitor 已有的 OpenVR 会话 —— 同一进程不能再 init 第二次。
    """
    try:
        if _monitor_ref is None:
            return False
        data = _monitor_ref.payload(force=True)
        for dev in data.get("devices") or []:
            if dev.get("class_raw") == 1:
                model = dev.get("model") or ""
                if model and "null" not in model.lower():
                    return True
        return False
    except Exception:
        return False


def _close_steamvr_window_gracefully() -> bool:
    """向 SteamVR 的状态窗口发 WM_CLOSE，触发 SteamVR 优雅退出。

    SteamVR 桌面端（vrmonitor）的状态窗口收到关闭请求后，会走完整的
    优雅退出流程（通知 Steam 客户端、清理 shared memory），这样 Steam 不会
    卡在「正在运行」。返回是否发到了消息。
    """
    import ctypes
    from ctypes import wintypes

    hit = []

    def _cb(hwnd, _lparam):
        if not _u32.IsWindowVisible(hwnd):
            return True
        buf = ctypes.create_unicode_buffer(512)
        _u32.GetWindowTextW(hwnd, buf, 512)
        title = buf.value.strip()
        # vrmonitor 状态窗口的标题通常是 "SteamVR" 或 "SteamVR Status"
        if title in ("SteamVR", "SteamVR Status"):
            _u32.PostMessageW(hwnd, 0x0010, 0, 0)          # WM_CLOSE
            _u32.PostMessageW(hwnd, 0x0112, 0xF060, 0)     # WM_SYSCOMMAND + SC_CLOSE
            hit.append(int(hwnd))
        return True

    try:
        _win()
        CB = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        _u32.EnumWindows(CB(_cb), 0)
    except Exception:
        pass
    return bool(hit)


def stop_spawned_vrserver() -> None:
    """收掉我们自己启动的 SteamVR —— 但如果用户正在用（真头显接上了）就不动。

    优先走优雅退出（WM_CLOSE 状态窗口），让 Steam 客户端能正确刷新状态；
    宽限期后若进程还在，再兜底硬杀。
    """
    global _vr_spawned_pid

    if not _vr_spawned_pid:
        return
    pid, _vr_spawned_pid = _vr_spawned_pid, None

    if _real_hmd_connected():
        log("real HMD in use, leaving SteamVR running")
        return

    # 1) 优雅退出：关 SteamVR 状态窗口，让 vrmonitor 走正常退出流程。
    graceful = _close_steamvr_window_gracefully()
    if graceful:
        log("sent WM_CLOSE to SteamVR status window (graceful shutdown)")
        # 给 SteamVR 一点时间优雅退出
        deadline = time.time() + 8.0
        while time.time() < deadline:
            if not steamvr_up():
                log("steamvr exited gracefully")
                return
            time.sleep(0.5)

    # 2) 兜底：优雅退出没成功，硬杀残留进程。
    kill_pid(pid)
    for name in ("vrserver.exe", "vrcompositor.exe", "vrmonitor.exe"):
        for vr_pid in find_pids(name):
            kill_pid(vr_pid)
    log(f"stopped spawned steamvr (vrmonitor pid={pid}, graceful={graceful})")


# --------------------------------------------------------------- 主流程
def main() -> int:
    # SteamVR 悬浮面板模式：独立进程，只创建 Dashboard 叠加层，不开窗口、不起 HTTP 服务。
    # 必须放在 argparse 之前：--overlay 后面还可能跟 --preview 之类的调试参数。
    if "--overlay" in sys.argv[1:]:
        from vr_overlay import run_overlay
        return run_overlay([a for a in sys.argv[1:] if a != "--overlay"])

    ap = argparse.ArgumentParser(description="Tracker Battery Tools（桌面应用）")
    ap.add_argument("--mock", action="store_true", help="演示数据")
    ap.add_argument("--port", type=int, default=None, help="固定本地服务端口（默认随机）")
    ap.add_argument("--interval", type=float, default=1.5, help="后端采样间隔秒")
    ap.add_argument("--no-window", action="store_true", help="只起服务，不开窗口")
    ap.add_argument("--selftest", type=float, default=None,
                    help="自检：跑 N 秒验证服务/数据链路后退出（不开窗口）")
    ap.add_argument("--daemon", action="store_true",
                    help="后台守候：SteamVR 启动就开窗口，SteamVR 关闭就收窗口")
    ap.add_argument("--daemon-stop", action="store_true", help="停止后台守候")
    ap.add_argument("--poll", type=float, default=3.0, help="守候模式的检测间隔秒")
    ap.add_argument("--autostart", choices=["install", "remove", "status"], default=None,
                    help="开机自启（守护模式）安装/取消/查看")
    ap.add_argument("--headless", action=argparse.BooleanOptionalAction, default=None,
                    help="（已废弃）保留兼容；软件启动不再主动拉起 SteamVR，"
                         "免头显模式请在设置面板里开启")
    ap.add_argument("--status", action="store_true", help="查看当前运行状态")
    args = ap.parse_args()

    # --- 开机自启 / 状态 / 守护模式，都在开窗口之前处理 -------------------
    if args.autostart:
        return autostart(args.autostart)

    if args.status:
        vr = steamvr_up()
        port = read_instance()
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                value = winreg.QueryValueEx(key, RUN_NAME)[0]
        except Exception:
            value = None
        lines = [
            f"SteamVR 运行中：{'是' if vr else '否'}",
            f"数据服务：{'端口 %d' % port if port and port_alive(port) else '未运行'}",
            f"后台守候：{'运行中 pid=%s' % daemon_pid() if daemon_alive() else '未运行'}",
            f"开机自启：{value or '未设置'}",
        ]
        for line in lines:
            say(line)
        # windowed 版没有控制台，把结果落盘给 bat 显示
        try:
            (data_dir() / "status.txt").write_text("\n".join(lines) + "\n",
                                                   encoding="utf-8-sig")
        except Exception:
            pass
        return 0

    if args.daemon_stop:
        pid = daemon_pid()
        if not pid or not daemon_alive():
            say("后台守候没有在运行")
            return 0
        kill_pid(pid)
        try:
            DAEMON_FILE.unlink()
        except Exception:
            pass
        say(f"已停止后台守候（pid={pid}）")
        return 0

    if args.daemon:
        return run_daemon(args)

    # 已在运行：把窗口指过去就好（像正常 App 一样不会开第二个实例）
    existing = read_instance()
    if existing and port_alive(existing):
        url = f"http://127.0.0.1:{existing}/"
        if focus_app_window():
            log("focused existing app window")
            return 0
        # 窗口已经关了但进程还活着（等心跳超时）：这次是新开一扇窗，
        # 先让旧进程把免头显复位，否则「上次开了、这次还是开着」。
        _remote_reset_headless(url)
        mode = open_app_window(url)
        log(f"reuse running instance on {url} ({mode})")
        return 0

    # 免头显模式不持久化：清掉旧版本留下的字段，并还原上次被强杀时残留的
    # null 驱动配置（否则下次正常开 SteamVR 会带着一个假头显）。
    purge_persisted_headless()
    try:
        restore_headless_config()
    except Exception as exc:
        log(f"启动时还原 headless 配置失败：{exc}")

    from tracker_battery import Monitor, VRSession

    global _monitor_ref
    monitor = Monitor(VRSession(), interval=args.interval, mock=args.mock)
    _monitor_ref = monitor
    httpd, port = start_server(monitor, args.port)
    url = f"http://127.0.0.1:{port}/"
    write_instance(port)
    log(f"api server on {url} mock={args.mock} frozen={bool(getattr(sys, 'frozen', False))}")

    # 悬浮面板看守：开关开着时，SteamVR 一起来（或软件启动时 SteamVR 已在跑）
    # 就把面板进程拉起来；SteamVR 关闭后面板进程会自己退出。
    def _overlay_watch() -> None:
        try:
            from vr_overlay import ensure_overlay_running
        except Exception as exc:
            log(f"overlay watcher unavailable: {exc}")
            return
        while True:
            try:
                ensure_overlay_running()
            except Exception as exc:
                log(f"overlay watch failed: {exc}")
            time.sleep(5.0)

    threading.Thread(target=_overlay_watch, daemon=True, name="overlay-watch").start()

    # 打开软件不主动唤醒 SteamVR：只起服务 + 开窗口，SteamVR 是否启动由用户决定。
    # 「无头显模式」开关由用户在设置面板里主动打开时才拉起 SteamVR。
    headless_vr = False

    # 软件启动即唤醒基站：由「基站随软件开启关闭」开关（base_on_app）控制。
    # 与 SteamVR 无关，放后台线程，避免拖慢开窗口。
    def _wake_on_startup() -> None:
        try:
            if not read_settings().get("base_on_app", False):
                return
            from lighthouse_power import get_controller
            r = get_controller().set_power_all(True)
            log(f"startup: wake all lighthouses "
                f"({r.get('succeeded')}/{r.get('total')})")
        except Exception as exc:
            log(f"startup wake failed: {exc}")

    threading.Thread(target=_wake_on_startup, daemon=True,
                     name="startup-wake").start()

    from tracker_battery import Handler

    Handler.last_hit = time.time()

    try:
        if args.selftest:
            # 自检：直接打接口验证数据链路
            import urllib.request

            time.sleep(1.0)
            raw = urllib.request.urlopen(f"{url}api/devices", timeout=15).read().decode("utf-8")
            data = json.loads(raw)
            summary = data.get("summary") or {}
            page = urllib.request.urlopen(url, timeout=10).read()
            log(
                "selftest ok=%s mock=%s devices=%s summary=%s page_bytes=%s ui_html=%s"
                % (data.get("ok"), data.get("mock"), len(data.get("devices") or []),
                   json.dumps(summary, ensure_ascii=False), len(page),
                   b"Tracker" in page)
            )
            time.sleep(max(0.5, args.selftest))
            return 0

        mode = "no-window" if args.no_window else open_app_window(url)
        log(f"window: {mode}")
        if args.no_window:
            threading.Event().wait()
            return 0

        # 看门狗：窗口关闭后（界面停止心跳）自动退出
        while time.time() - Handler.last_hit < IDLE_EXIT:
            time.sleep(2.0)
        log("no heartbeat, exiting")
        return 0
    except KeyboardInterrupt:
        return 0
    except Exception:
        log(f"致命错误：\n{traceback.format_exc()}")
        return 1
    finally:
        try:
            httpd.shutdown()
        except Exception:
            pass
        monitor.close()
        # 关闭软件时同步休眠基站：由「基站随软件开启关闭」开关（base_on_app）控制，
        # 与启动时 _wake_on_startup 对称（用户关软件 = 不用追踪了 = 基站该睡）。
        # 放后台线程 + 短超时，避免 BLE 扫描阻塞退出流程。
        def _sleep_on_exit() -> None:
            try:
                if not read_settings().get("base_on_app", False):
                    return
                from lighthouse_power import get_controller
                r = get_controller().set_power_all(False)
                log(f"exit: sleep all lighthouses "
                    f"({r.get('succeeded')}/{r.get('total')})")
            except Exception as exc:
                log(f"exit sleep failed: {exc}")

        _sleep_thread = threading.Thread(target=_sleep_on_exit, daemon=True,
                                         name="exit-sleep")
        _sleep_thread.start()
        _sleep_thread.join(timeout=15.0)  # 最多等 15 秒，避免拖死退出

        if headless_vr or _vr_spawned_pid:   # 设置面板里手动拉起的那次也算
            stop_spawned_vrserver()
        restore_headless_config()
        clear_instance()
        log("closed")


if __name__ == "__main__":
    raise SystemExit(main())
