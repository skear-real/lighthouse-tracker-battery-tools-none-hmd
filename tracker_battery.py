#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tracker Battery Tools —— 检测 VIVE Tracker / Tundra Tracker 等 SteamVR 追踪设备的电量。

原理：通过 SteamVR 运行时 (OpenVR) 读取 Prop_DeviceBatteryPercentage_Float，
      适用于所有向 SteamVR 上报电量的追踪设备（VIVE Tracker 1.0/2.0/3.0、Tundra Tracker 等）。

用法：
  python tracker_battery.py                 # 启动网页仪表盘（默认 http://127.0.0.1:8765）
  python tracker_battery.py --cli           # 命令行打印一次
  python tracker_battery.py --watch 3       # 命令行持续刷新（每 3 秒）
  python tracker_battery.py --mock          # 演示模式，不需要 SteamVR / 头显
  python tracker_battery.py --port 9000 --interval 2 --no-browser
"""
from __future__ import annotations

import argparse
import json
import math
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
# 打包成 exe 时资源在临时解包目录（_MEIPASS）里
RES_DIR = Path(getattr(sys, "_MEIPASS", APP_DIR)) if getattr(sys, "frozen", False) else APP_DIR
UI_FILE = RES_DIR / "ui.html"
ICON_FILE = RES_DIR / "assets" / "icon.ico"

LOW_BATTERY = 0.20          # 低于 20% 视为低电量
MAX_DEVICES = 64            # OpenVR k_unMaxTrackedDeviceCount
MOVE_SPEED = 0.12           # m/s，超过视为在移动（静止时噪声约 0.06 以下）
MOVE_ANGULAR = 1.0          # rad/s，纯旋转时线速度可能是 0
MOTION_HOLD = 2             # 命中后继续保持几次采样，避免提示一闪而过
INIT_RETRY_COOLDOWN = 3.0   # 初始化失败后多久才重试（秒）

# ---- OpenVR 属性 ID（优先用 openvr 包导出的常量，缺失时走硬编码兜底）----
_PROP_FALLBACK = {
    "Prop_TrackingSystemName_String": 1000,
    "Prop_ModelNumber_String": 1001,
    "Prop_SerialNumber_String": 1002,
    "Prop_RenderModelName_String": 1003,
    "Prop_ManufacturerName_String": 1005,
    "Prop_HardwareRevision_String": 1007,
    "Prop_DeviceIsCharging_Bool": 1011,
    "Prop_DeviceBatteryPercentage_Float": 1012,
    "Prop_DeviceProvidesBatteryStatus_Bool": 1026,
    "Prop_RegisteredDeviceType_String": 1036,
}
CLASS_LABEL = {
    1: "头显",
    2: "手柄",
    3: "追踪器",     # ETrackedDeviceClass_GenericTracker
    4: "基站",       # ETrackedDeviceClass_TrackingReference
    5: "显示重定向",
}
CLASS_TRACKER = 3      # GenericTracker
CLASS_CONTROLLER = 2
CLASS_BASE = 4         # TrackingReference（基站）
ACTIVITY_STANDBY = 3   # k_EDeviceActivityLevel_Standby


class VRUnavailable(Exception):
    """SteamVR 没运行 / 没安装 / 初始化失败。"""


# ---------------------------------------------------------------- openvr 封装
class VRSession:
    """惰性初始化并缓存一份 OpenVR 会话，避免每次请求都重新 init。"""

    def __init__(self) -> None:
        self.openvr = None
        self.import_error: str | None = None
        self.system = None
        self.init_error: str | None = None
        self._last_try = 0.0
        self._lock = threading.RLock()
        try:
            import openvr  # noqa: WPS433
            self.openvr = openvr
        except Exception as exc:  # pragma: no cover
            self.import_error = f"openvr 库未安装或加载失败：{exc}"

    # -- 状态查询 -------------------------------------------------------
    def steamvr_process_running(self) -> bool:
        try:
            out = subprocess.run(
                ["tasklist"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=6,
                creationflags=0x08000000,  # CREATE_NO_WINDOW
            ).stdout.lower()
        except Exception:
            try:
                out = subprocess.run(
                    ["tasklist"], capture_output=True, timeout=6
                ).stdout.decode("mbcs", "ignore").lower()
            except Exception:
                return True  # 查不到就不拦，直接尝试 init
        return "vrserver.exe" in out

    def runtime_installed(self) -> bool:
        if not self.openvr:
            return False
        try:
            return bool(self.openvr.isRuntimeInstalled())
        except Exception:
            return False

    def prop(self, name: str) -> int:
        return int(getattr(self.openvr, name, _PROP_FALLBACK[name]))

    # -- 初始化 ---------------------------------------------------------
    def ensure(self) -> None:
        """确保 system 可用，否则抛 VRUnavailable。"""
        if self.openvr is None:
            raise VRUnavailable(self.import_error or "openvr 不可用")
        with self._lock:
            if self.system is not None:
                return
            now = time.time()
            if self.init_error and now - self._last_try < INIT_RETRY_COOLDOWN:
                raise VRUnavailable(self.init_error)
            if not self.steamvr_process_running():
                self.init_error = "SteamVR 未运行"
                self._last_try = now
                raise VRUnavailable(self.init_error)
            try:
                system = self.openvr.init(self.openvr.VRApplication_Utility)
                self.system = system
                self.init_error = None
                return
            except Exception as exc:
                self.init_error = f"OpenVR 初始化失败：{exc}"
                self._last_try = now
                raise VRUnavailable(self.init_error) from exc

    def drop(self, reason: str) -> None:
        with self._lock:
            self.system = None
            self.init_error = reason
            self._last_try = time.time()
            try:
                if self.openvr:
                    self.openvr.shutdown()
            except Exception:
                pass

    # -- 读取单台设备 ---------------------------------------------------
    def _float(self, idx: int, name: str):
        try:
            return float(self.system.getFloatTrackedDeviceProperty(idx, self.prop(name)))
        except Exception:
            return None

    def _bool(self, idx: int, name: str):
        try:
            return bool(self.system.getBoolTrackedDeviceProperty(idx, self.prop(name)))
        except Exception:
            return None

    def _str(self, idx: int, name: str):
        try:
            val = self.system.getStringTrackedDeviceProperty(idx, self.prop(name))
            if isinstance(val, bytes):
                val = val.decode("utf-8", "ignore")
            return str(val).strip() or None
        except Exception:
            return None

    def read_device(self, idx: int, pose=None) -> dict | None:
        try:
            connected = bool(self.system.isTrackedDeviceConnected(idx))
        except Exception:
            connected = False
        if not connected:
            return None
        try:
            cls_raw = int(self.system.getTrackedDeviceClass(idx))
        except Exception:
            return None
        if cls_raw in (0,):
            return None

        provides = self._bool(idx, "Prop_DeviceProvidesBatteryStatus_Bool")
        raw_pct = self._float(idx, "Prop_DeviceBatteryPercentage_Float")
        charging = self._bool(idx, "Prop_DeviceIsCharging_Bool")

        pct = None
        if raw_pct is not None and raw_pct >= 0:
            pct = round(raw_pct * 100) if raw_pct <= 1.0 else round(raw_pct)
            pct = max(0, min(100, pct))

        is_base = cls_raw == CLASS_BASE
        activity = None
        active = None
        if is_base:
            try:
                activity = int(self.system.getTrackedDeviceActivityLevel(idx))
            except Exception:
                activity = None
            # 读不到活动等级时按“在线即工作”处理
            active = True if activity is None else activity != ACTIVITY_STANDBY

        speed = 0.0
        angular = 0.0
        if pose is not None:
            try:
                v = pose.vVelocity.v
                w = pose.vAngularVelocity.v
                speed = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
                angular = math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
            except Exception:
                pass

        model = self._str(idx, "Prop_ModelNumber_String")
        system_name = self._str(idx, "Prop_TrackingSystemName_String")
        manufacturer = self._str(idx, "Prop_ManufacturerName_String")
        serial = self._str(idx, "Prop_SerialNumber_String")
        registered = self._str(idx, "Prop_RegisteredDeviceType_String")
        hardware = self._str(idx, "Prop_HardwareRevision_String")
        render_model = self._str(idx, "Prop_RenderModelName_String")

        if pct is None:
            status = "unknown"
        elif charging:
            status = "charging"
        elif pct < LOW_BATTERY * 100:
            status = "low"
        elif pct < 50:
            status = "mid"
        else:
            status = "ok"

        return {
            "index": idx,
            "class_raw": cls_raw,
            "class_label": CLASS_LABEL.get(cls_raw, f"未知({cls_raw})"),
            "model": model or render_model or "未知设备",
            "serial": serial,
            "manufacturer": manufacturer,
            "system": system_name,
            "hardware_revision": hardware,
            "registered_device_type": registered,
            "battery_pct": pct,
            "charging": charging,
            "provides_battery": provides,
            "status": status,
            "speed": round(speed, 2),
            "angular_speed": round(angular, 2),
            "is_base": is_base,
            "activity": activity,
            "active": active,
            "powered": True,   # 能被枚举出来就说明已经通电并连上 SteamVR
        }

    def poses(self):
        """一次读出所有设备的位姿（含线速度/角速度）。"""
        try:
            return self.system.getDeviceToAbsoluteTrackingPose(
                self.openvr.TrackingUniverseStanding, 0, MAX_DEVICES)
        except Exception:
            return None

    def snapshot(self) -> list[dict]:
        self.ensure()
        devices = []
        poses = self.poses()
        try:
            for idx in range(MAX_DEVICES):
                pose = poses[idx] if poses is not None and idx < len(poses) else None
                dev = self.read_device(idx, pose)
                if dev:
                    devices.append(dev)
        except Exception as exc:  # 运行中 SteamVR 退出等
            self.drop(f"读取设备失败：{exc}")
            raise VRUnavailable(self.init_error or str(exc)) from exc
        return devices


# ------------------------------------------------------------------- 快照缓存
class Monitor:
    def __init__(self, session: VRSession, interval: float = 1.5, mock: bool = False) -> None:
        self.session = session
        self.interval = max(0.5, interval)
        self.mock = mock
        self._cache: dict | None = None
        self._ts = 0.0
        self._hold: dict[str, int] = {}
        self._lock = threading.RLock()

    # -- mock -----------------------------------------------------------
    @staticmethod
    def _mock_devices() -> list[dict]:
        rows = [
            (1, "VIVE Tracker 3.0", "LHR-3F81A2C4", "HTC", 87, False),
            (2, "VIVE Tracker 3.0", "LHR-9B22D701", "HTC", 64, False),
            (3, "Tundra Tracker", "TND-0451AA93", "Surreal Interactive", 13, False),
            (4, "Tundra Tracker", "TND-0451AFFE", "Surreal Interactive", 41, False),
            (5, "VIVE Tracker 2.0", "LHR-C7E45510", "HTC", 26, True),
        ]
        out = []
        for idx, model, serial, maker, pct, charging in rows:
            status = "charging" if charging else ("low" if pct < 20 else ("mid" if pct < 50 else "ok"))
            out.append({
                "index": idx,
                "class_raw": CLASS_TRACKER,
                "class_label": "追踪器",
                "model": model,
                "serial": serial,
                "manufacturer": maker,
                "system": "lighthouse",
                "hardware_revision": None,
                "registered_device_type": "htc/vive_trackerLHR" if "VIVE" in model else "tundra/tracker",
                "battery_pct": pct,
                "charging": charging,
                "provides_battery": True,
                "status": status,
                "speed": 0.42 if idx == 4 else 0.0,
                "angular_speed": 0.0,
            })
        return out

    def _mark_motion(self, devices: list[dict]) -> list[dict]:
        """按速度判定「运动中」，命中一次后保持几次采样，别让提示闪一下就没。"""
        alive = set()
        for d in devices:
            key = d.get("serial") or f"idx{d.get('index')}"
            alive.add(key)
            speed = d.get("speed") or 0.0
            angular = d.get("angular_speed") or 0.0
            if speed > MOVE_SPEED or angular > MOVE_ANGULAR:
                self._hold[key] = MOTION_HOLD
                d["moving"] = True
                continue
            left = self._hold.get(key, 0)
            if left > 0:
                self._hold[key] = left - 1
                d["moving"] = True
            else:
                d["moving"] = False
        for key in list(self._hold):
            if key not in alive:
                self._hold.pop(key, None)
        return devices

    # -- 组装 -----------------------------------------------------------
    def payload(self, force: bool = False) -> dict:
        with self._lock:
            if not force and self._cache and (time.time() - self._ts) < self.interval:
                return self._cache

            steamvr = {
                "running": self.session.steamvr_process_running(),
                "runtime_installed": self.session.runtime_installed(),
                "error": None,
            }
            devices: list[dict] = []
            ok = True

            if self.mock:
                devices = self._mock_devices()
            else:
                try:
                    devices = self.session.snapshot()
                    steamvr["running"] = True
                except VRUnavailable as exc:
                    ok = False
                    steamvr["error"] = str(exc)

            devices = self._mark_motion(devices)

            pcts = [d["battery_pct"] for d in devices if d["battery_pct"] is not None]
            summary = {
                "count": len(devices),
                "trackers": sum(1 for d in devices if d["class_raw"] == CLASS_TRACKER),
                "controllers": sum(1 for d in devices if d["class_raw"] == CLASS_CONTROLLER),
                "low_count": sum(1 for d in devices if d["status"] == "low"),
                "charging_count": sum(1 for d in devices if d["charging"]),
                "moving_count": sum(1 for d in devices if d.get("moving")),
                "bases": sum(1 for d in devices if d["class_raw"] == CLASS_BASE),
                "min_pct": min(pcts) if pcts else None,
                "avg_pct": round(sum(pcts) / len(pcts)) if pcts else None,
                "unknown_count": sum(1 for d in devices if d["battery_pct"] is None),
            }

            data = {
                "ok": ok,
                "ts": round(time.time() * 1000),
                "mock": self.mock,
                "steamvr": steamvr,
                "devices": devices,
                "summary": summary,
            }
            self._cache = data
            self._ts = time.time()
            return data

    def close(self) -> None:
        if self.session.system is not None:
            self.session.drop("closed")


# ------------------------------------------------------------------- HTTP 服务
class Handler(BaseHTTPRequestHandler):
    monitor: Monitor = None  # type: ignore[assignment]
    last_hit: float = 0.0    # 最近一次请求时间，桌面端用它判断窗口是否还开着
    follow = None            # 桌面端注入：(action) -> dict，处理跟随开关
    settings = None          # 桌面端注入：(action) -> dict，处理设置面板
    lighthouse = None        # 桌面端注入：(action, address) -> dict，处理基站电源控制
    quit_close = None        # 桌面端注入：应用内点「退出」而浏览器拒绝脚本关窗时的兜底收窗
    update = None            # 桌面端注入：(action) -> dict，处理软件内更新 check/open/status
    server_version = "TrackerBattery/1.0"

    def log_message(self, fmt, *args):  # 静音访问日志
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):  # noqa: N802
        # navigator.sendBeacon 发的是 POST：窗口关闭 / 点「退出软件」时前端打 /api/quit，
        # 让桌面端看门狗立即退出（否则要等 75 秒心跳超时，基站休眠也会跟着拖后）。
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length > 0:
                self.rfile.read(min(length, 8192))
        except Exception:
            pass
        path = self.path.split("?")[0]
        if path == "/api/quit":
            Handler.last_hit = 0.0
            if "close=1" in self.path and Handler.quit_close:
                try:
                    Handler.quit_close()
                except Exception:
                    pass
            self._send(200, b"ok", "text/plain; charset=utf-8")
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_GET(self):  # noqa: N802
        path = self.path.split("?")[0]
        if path == "/api/health":
            # 供外部探活用的轻量端点：刻意不更新 last_hit，
            # 否则后台守候的轮询会被误判成“窗口还开着”，导致关窗后进程不退出。
            self._send(200, b"ok", "text/plain; charset=utf-8")
            return
        Handler.last_hit = time.time()
        if path == "/api/follow":
            # 页面里的「随 SteamVR 自动开关」开关：查询/切换后台守候
            import urllib.parse

            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            action = (query.get("action") or [""])[0]
            try:
                data = Handler.follow(action) if Handler.follow else {"ok": False,
                                                                       "error": "不支持"}
            except Exception as exc:
                data = {"ok": False, "error": str(exc)}
            self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
            return
        if path == "/api/settings":
            # 设置面板：两个开关的状态查询与切换（桌面端注入实现）
            import urllib.parse

            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            action = (query.get("action") or [""])[0]
            try:
                data = Handler.settings(action) if Handler.settings else {"ok": False,
                                                                           "error": "不支持"}
            except Exception as exc:
                data = {"ok": False, "error": str(exc)}
            self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
            return
        if path == "/api/update":
            # 软件内更新：check 检查新版本 / download 下载 / apply 应用 / status 进度
            import urllib.parse

            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            action = (query.get("action") or [""])[0]
            try:
                data = Handler.update(action) if Handler.update else {"ok": False,
                                                                       "error": "不支持"}
            except Exception as exc:
                data = {"ok": False, "error": str(exc)}
            self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
            return
        if path == "/api/lighthouse":
            # 基站蓝牙电源控制：scan / power-on / power-off / 查询某台状态
            import urllib.parse

            query = urllib.parse.parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            action = (query.get("action") or [""])[0]
            address = (query.get("address") or [""])[0]
            try:
                data = Handler.lighthouse(action, address) if Handler.lighthouse else {
                    "ok": False, "error": "不支持"}
            except Exception as exc:
                data = {"ok": False, "error": str(exc)}
            self._send(200, json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8")
            return
        if path == "/api/ping":
            body = json.dumps({"ok": True, "ts": round(time.time() * 1000)}).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
            return
        if path == "/api/quit":
            # 窗口关闭时前端用 sendBeacon 打这个点：把 last_hit 归零，让桌面端看门狗
            # 立即退出（进 finally 休眠基站），不用等 75 秒心跳超时。
            # close=1：应用内「退出软件」在窗口没被脚本关掉时的兜底，由桌面端直接收窗。
            Handler.last_hit = 0.0
            if "close=1" in self.path and Handler.quit_close:
                try:
                    Handler.quit_close()
                except Exception:
                    pass
            self._send(200, b"ok", "text/plain; charset=utf-8")
            return
        if path in ("/", "/index.html"):
            if not UI_FILE.exists():
                self._send(500, b"ui.html missing", "text/plain; charset=utf-8")
                return
            body = UI_FILE.read_bytes()
            self._send(200, body, "text/html; charset=utf-8")
            return
        if path == "/api/devices":
            force = "force=1" in self.path
            try:
                data = self.monitor.payload(force=force)
            except Exception as exc:  # 兜底，保证前端总能拿到 JSON
                data = {"ok": False, "ts": round(time.time() * 1000), "devices": [],
                        "steamvr": {"running": False, "error": str(exc)},
                        "summary": {"count": 0, "low_count": 0, "min_pct": None}}
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self._send(200, body, "application/json; charset=utf-8")
            return
        if path == "/favicon.ico":
            if ICON_FILE.exists():
                self._send(200, ICON_FILE.read_bytes(), "image/x-icon")
            else:
                self._send(204, b"", "image/x-icon")
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")


# ------------------------------------------------------------------- 命令行
def _configure_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


def _bar(pct: int, width: int = 20) -> str:
    filled = round(width * pct / 100)
    return "#" * filled + "-" * (width - filled)


def print_cli(data: dict) -> None:
    steamvr = data.get("steamvr", {})
    if not data.get("ok"):
        print(f"[!] 无法读取设备：{steamvr.get('error') or '未知原因'}")
        if not steamvr.get("runtime_installed", True):
            print("    未检测到 SteamVR 运行时，请先安装 SteamVR。")
        elif not steamvr.get("running", True):
            print("    请先启动 SteamVR（追踪器需要通过 SteamVR 上报电量）。")
        return

    devices = data.get("devices", [])
    if not devices:
        print("[i] 没有已连接的追踪设备。请确认追踪器已开机并与 SteamVR 配对。")
        return

    title = "Tracker 电量报告" + ("（演示数据）" if data.get("mock") else "")
    print(f"\n=== {title} ===")
    print(f"{'#':<3} {'类型':<6} {'型号':<22} {'序列号':<18} {'电量':<24} 状态")
    print("-" * 88)
    for d in devices:
        pct = d["battery_pct"]
        cells = "--" if pct is None else f"{_bar(pct)} {pct:>3}%"
        state = {"low": "低电量", "charging": "充电中", "unknown": "未上报"}.get(d["status"], "")
        print(
            f"{d['index']:<3} {d['class_label']:<6} {(d['model'] or '')[:22]:<22} "
            f"{(d['serial'] or '-')[:18]:<18} {cells:<24} {state}"
        )
    s = data.get("summary", {})
    print("-" * 88)
    print(
        f"共 {s.get('count', 0)} 台 | 追踪器 {s.get('trackers', 0)} | "
        f"最低 {s.get('min_pct') if s.get('min_pct') is not None else '--'}% | "
        f"平均 {s.get('avg_pct') if s.get('avg_pct') is not None else '--'}% | "
        f"低电量 {s.get('low_count', 0)} 台"
    )
    print()


# ------------------------------------------------------------------- 主流程
_APP_WINDOW_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
]


def open_app_window(url: str) -> None:
    """优先用 Edge/Chrome 的 --app 模式打开，获得独立窗口（无地址栏）。"""
    for exe in _APP_WINDOW_CANDIDATES:
        if Path(exe).exists():
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1180,860"],
                    creationflags=0x08000000,
                )
                return
            except Exception:
                continue
    webbrowser.open(url)


def main() -> int:
    _configure_stdout()
    ap = argparse.ArgumentParser(description="VIVE / Tundra Tracker Battery Tools")
    ap.add_argument("--port", type=int, default=8765, help="网页服务端口（默认 8765）")
    ap.add_argument("--interval", type=float, default=1.5, help="数据刷新缓存间隔秒（默认 1.5）")
    ap.add_argument("--cli", action="store_true", help="命令行打印一次后退出")
    ap.add_argument("--watch", type=float, metavar="SEC", help="命令行持续刷新，间隔秒")
    ap.add_argument("--mock", action="store_true", help="演示模式，使用假数据")
    ap.add_argument("--no-browser", action="store_true", help="启动服务后不自动打开浏览器")
    ap.add_argument("--app", action="store_true", help="用独立窗口（Edge/Chrome app 模式）打开界面")
    args = ap.parse_args()

    session = VRSession()
    monitor = Monitor(session, interval=args.interval, mock=args.mock)

    if args.cli or args.watch:
        interval = args.watch
        try:
            while True:
                data = monitor.payload(force=True)
                if interval:
                    print("\033[2J\033[H", end="")  # 清屏
                print_cli(data)
                if not interval:
                    break
                time.sleep(max(0.5, interval))
        except KeyboardInterrupt:
            pass
        finally:
            monitor.close()
        return 0

    Handler.monitor = monitor
    try:
        httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        print(f"[!] 端口 {args.port} 无法监听：{exc}\n    换个端口试试：--port 8766")
        return 1

    url = f"http://127.0.0.1:{args.port}/"
    print("Tracker Battery Tools已启动")
    print(f"  地址：{url}")
    if args.mock:
        print("  模式：演示数据（--mock）")
    print("  按 Ctrl+C 退出\n")
    if not args.no_browser:
        opener = open_app_window if args.app else webbrowser.open
        threading.Timer(0.4, lambda: opener(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n已退出。")
    finally:
        httpd.server_close()
        monitor.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
