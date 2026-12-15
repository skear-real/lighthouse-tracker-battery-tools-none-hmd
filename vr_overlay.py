#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""SteamVR Dashboard 悬浮面板：在 VR 底栏放一个图标，点开就能看追踪器电量。

原理（和 OpenVR Space Calibrator 那类工具一样）：
  - 本进程以 VRApplication_Overlay 身份接入 OpenVR
  - CreateDashboardOverlay() 一次拿到两个句柄：主面板 + 底栏图标
  - 用 Pillow 把界面画成 RGBA 位图，SetOverlayRaw() 上传成纹理
  - SteamVR 负责把它摆在你面前、合成进头显画面
  - 电量数据复用 tracker_battery.VRSession 的读取逻辑（同一个 OpenVR 会话）

用法：
  python vr_overlay.py                 # 直接运行（SteamVR 需已启动）
  python vr_overlay.py --preview a.png # 离线渲染一张预览图，不需要 SteamVR（调试用）
  TrackerBattery.exe --overlay         # 打包版入口（app.py 转发到这里）
"""
from __future__ import annotations

import ctypes
import json
import os
import sys
import time
from pathlib import Path

APP_KEY = "trackerbattery.overlay"
FRIENDLY_NAME = "Tracker Battery"

REFRESH_SEC = 2.0       # 设备刷新间隔
HEARTBEAT_SEC = 15.0    # 数据没变也每隔这么久重传一次（刷新"更新于"时间）

MAX_CARDS = 8           # 面板最多显示 8 张卡（2 列 × 4 行）

# ---------------------------------------------------------------- 配色（深色，VR 里更耐看）
COL_BG = (18, 18, 22, 242)
COL_STROKE = (255, 255, 255, 22)
COL_CARD = (32, 32, 39, 255)
COL_CARD_LINE = (255, 255, 255, 16)
COL_TEXT = (245, 245, 247, 255)
COL_MUTED = (150, 150, 160, 255)
COL_FAINT = (110, 110, 120, 255)
COL_TRACK = (255, 255, 255, 26)
COL_ACCENT = (10, 132, 255, 255)
STATUS_COL = {
    "ok": (52, 199, 89, 255),
    "mid": (255, 159, 10, 255),
    "low": (255, 69, 58, 255),
    "charging": (10, 132, 255, 255),
    "unknown": (120, 120, 128, 255),
}

TEXT = {
    "zh": {
        "updated": "更新于 {t}",
        "count": "{n} 台设备",
        "low": "{n} 台电量偏低",
        "charging": "充电中",
        "lowone": "电量偏低",
        "empty": "没有发现会上报电量的设备",
        "emptySub": "请确认追踪器已开机并连接到 SteamVR",
        "offline": "正在等待 SteamVR…",
        "more": "还有 {n} 台未显示",
    },
    "en": {
        "updated": "Updated {t}",
        "count": "{n} devices",
        "low": "{n} low battery",
        "charging": "Charging",
        "lowone": "Low battery",
        "empty": "No devices reporting battery",
        "emptySub": "Make sure your trackers are on and connected to SteamVR",
        "offline": "Waiting for SteamVR…",
        "more": "{n} more not shown",
    },
    "ja": {
        "updated": "{t} 更新",
        "count": "{n} 台",
        "low": "{n} 台の残量低下",
        "charging": "充電中",
        "lowone": "残量低下",
        "empty": "残量を報告するデバイスがありません",
        "emptySub": "トラッカーの電源と SteamVR への接続を確認してください",
        "offline": "SteamVR を待機中…",
        "more": "他 {n} 台は非表示",
    },
    "ko": {
        "updated": "{t} 업데이트",
        "count": "{n}대",
        "low": "{n}대 배터리 부족",
        "charging": "충전 중",
        "lowone": "배터리 부족",
        "empty": "배터리를 보고하는 장치가 없습니다",
        "emptySub": "트래커 전원과 SteamVR 연결을 확인하세요",
        "offline": "SteamVR 대기 중…",
        "more": "{n}대 더 있음",
    },
}

# 各语言用系统里现成的字体；找不到就退回微软雅黑
_FONT_SETS = {
    "zh": ("msyh.ttc", "msyhbd.ttc"),
    "en": ("segoeui.ttf", "segoeuib.ttf"),
    "ja": ("YuGothR.ttc", "YuGothB.ttc"),
    "ko": ("malgun.ttf", "malgunbd.ttf"),
}
_MONO_FONT = "consola.ttf"
_FONT_DIR = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_font_cache: dict = {}


def data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    p = Path(base) / "TrackerBattery"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except Exception:
        pass
    return p


PID_FILE = data_dir() / "overlay.pid"
LOG_FILE = data_dir() / "overlay.log"


def log(msg: str) -> None:
    line = f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def read_lang() -> str:
    try:
        cfg = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
        lang = str(cfg.get("lang") or "zh").lower()
        if lang in TEXT:
            return lang
    except Exception:
        pass
    return "zh"


# ---------------------------------------------------------------- 字体
def _font(kind: str, size: int, lang: str):
    """kind: regular / bold / mono。按语言挑系统字体，缺失就退回雅黑。"""
    from PIL import ImageFont

    key = (kind, size, lang if kind != "mono" else "mono")
    if key in _font_cache:
        return _font_cache[key]
    reg, bold = _FONT_SETS.get(lang, _FONT_SETS["zh"])
    name = {"regular": reg, "bold": bold, "mono": _MONO_FONT}[kind]
    candidates = [name, reg, bold, "msyh.ttc", "segoeui.ttf"]
    fnt = None
    for cand in candidates:
        path = _FONT_DIR / cand
        if not path.exists():
            continue
        try:
            fnt = ImageFont.truetype(str(path), size)
            break
        except Exception:
            continue
    if fnt is None:
        fnt = ImageFont.load_default()
    _font_cache[key] = fnt
    return fnt


def _fit_text(draw, text: str, fnt, max_w: float) -> str:
    if draw.textlength(text, font=fnt) <= max_w:
        return text
    while text and draw.textlength(text + "…", font=fnt) > max_w:
        text = text[:-1]
    return text + "…"


def _pill_text(dev: dict) -> tuple[str, tuple]:
    """卡片右上角的状态提示；正常状态不显示，免得和百分比重复。"""
    if dev.get("charging"):
        return "charging", STATUS_COL["charging"]
    if dev.get("status") == "low":
        return "lowone", STATUS_COL["low"]
    return "", COL_MUTED


# ---------------------------------------------------------------- 绘图
def _draw_app_icon(d, x: int, y: int, size: int) -> None:
    """标题旁的小图标：蓝色圆角方块里一个白色电池。"""
    d.rounded_rectangle((x, y, x + size, y + size), radius=size * 0.27, fill=COL_ACCENT)
    u = size / 52.0
    bx, by, bw, bh = x + 12 * u, y + 16 * u, 24 * u, 20 * u
    d.rounded_rectangle((bx, by, bx + bw, by + bh), radius=5 * u, outline=COL_TEXT,
                        width=max(2, round(3 * u)))
    d.rounded_rectangle((bx + bw + 2 * u, by + 6 * u, bx + bw + 6 * u, by + bh - 6 * u),
                        radius=2 * u, fill=COL_TEXT)
    d.rounded_rectangle((bx + 5 * u, by + 5 * u, bx + bw - 9 * u, by + bh - 5 * u),
                        radius=2.5 * u, fill=COL_TEXT)


def _draw_card(img, d, x: int, y: int, w: int, h: int, dev: dict, lang: str) -> None:
    st = "charging" if dev.get("charging") else (dev.get("status") or "unknown")
    col = STATUS_COL.get(st, STATUS_COL["unknown"])
    d.rounded_rectangle((x, y, x + w, y + h), radius=22, fill=COL_CARD,
                        outline=COL_CARD_LINE, width=2)

    # 左：大号电量百分比
    pct = dev.get("battery_pct")
    tw = TEXT[lang]
    left_cx = x + 26 + 132 / 2
    if pct is None:
        num, unit = "--", ""
        nf = _font("bold", 46, lang)
    else:
        num, unit = str(int(pct)), "%"
        nf = _font("bold", 52 if pct < 100 else 44, lang)
    uf = _font("bold", 22, lang)
    nw = d.textlength(num, font=nf)
    uw = d.textlength(unit, font=uf) if unit else 0
    gap = 3 if unit else 0
    total = nw + gap + uw
    x0 = left_cx - total / 2
    # 让数字在卡片高度里垂直居中（按字形高度近似偏一点）
    ty = y + h / 2 - (30 if pct is not None else 26)
    d.text((x0, ty), num, font=nf, fill=COL_TEXT if pct is not None else COL_FAINT)
    if unit:
        d.text((x0 + nw + gap, ty + 26), unit, font=uf, fill=COL_MUTED)

    # 右：名称 / 序列号 / 电量条
    rx = x + 170
    rw = w - (rx - x) - 26

    chip_key, chip_col = _pill_text(dev)
    chip_w = 0.0
    if chip_key:
        cf = _font("bold", 18, lang)
        chip = tw[chip_key]
        chip_w = d.textlength(chip, font=cf)
        d.text((x + w - 26 - chip_w, y + 24), chip, font=cf, fill=chip_col)
        chip_w += 12

    # 设备名：先按 25px 排，和右上角状态字挤不下时逐步缩小，实在不行才省略号
    raw_name = str(dev.get("model") or "Unknown")
    avail = rw - chip_w
    size = 25
    while size > 17:
        name_f = _font("bold", size, lang)
        if d.textlength(raw_name, font=name_f) <= avail:
            break
        size -= 1
    name_f = _font("bold", size, lang)
    name = _fit_text(d, raw_name, name_f, avail)
    d.text((rx, y + 22 + (25 - size) // 2), name, font=name_f, fill=COL_TEXT)

    serial_f = _font("mono", 17, lang)
    serial = str(dev.get("serial") or "")
    d.text((rx, y + 60), serial, font=serial_f, fill=COL_MUTED)

    # 电量条
    bar_y = y + h - 34
    bar_h = 10
    d.rounded_rectangle((rx, bar_y, rx + rw, bar_y + bar_h), radius=5, fill=COL_TRACK)
    if pct is not None and pct > 0:
        fw = max(bar_h, rw * float(pct) / 100.0)
        d.rounded_rectangle((rx, bar_y, rx + fw, bar_y + bar_h), radius=5, fill=col)


def render_panel(devices: list[dict], lang: str = "zh", now: float | None = None,
                 offline: bool = False, total_hidden: int = 0):
    """把设备列表画成面板 RGBA 图。返回 PIL.Image。"""
    from PIL import Image, ImageDraw

    tw = TEXT[lang]
    stamp = time.strftime("%H:%M:%S", time.localtime(now if now else time.time()))

    W = 1040
    M = 28
    GAP = 12
    CARD_H = 138
    HEAD = 108
    n = len(devices)
    rows = (min(n, MAX_CARDS) + 1) // 2 if n else 0
    if n:
        H = HEAD + rows * CARD_H + (rows - 1) * GAP + 26
    else:
        H = HEAD + 140

    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=30, fill=COL_BG,
                        outline=COL_STROKE, width=2)

    # 标题区
    _draw_app_icon(d, 28, 26, 52)
    title_f = _font("bold", 29, lang)
    d.text((98, 20), "Tracker Battery Tools", font=title_f, fill=COL_TEXT)

    sub_f = _font("regular", 17, lang)
    low_n = sum(1 for x in devices if x.get("status") == "low" and not x.get("charging"))
    if offline:
        sub = tw["offline"]
    elif n:
        sub = tw["count"].format(n=n) + " · " + tw["updated"].format(t=stamp)
    else:
        sub = tw["updated"].format(t=stamp)
    d.text((100, 60), sub, font=sub_f, fill=COL_MUTED)

    if low_n:
        lf = _font("bold", 20, lang)
        ltxt = tw["low"].format(n=low_n)
        lw = d.textlength(ltxt, font=lf)
        d.text((W - 30 - lw, 42), ltxt, font=lf, fill=STATUS_COL["low"])

    if not n:
        # 空态：一个虚线电池轮廓 + 两行说明
        cx, cy = W // 2, HEAD + 30
        d.rounded_rectangle((cx - 38, cy - 20, cx + 30, cy + 20), radius=8,
                            outline=COL_FAINT, width=3)
        d.rounded_rectangle((cx + 33, cy - 8, cx + 40, cy + 8), radius=3, fill=COL_FAINT)
        ef = _font("bold", 24, lang)
        m1 = tw["offline"] if offline else tw["empty"]
        m2 = "" if offline else tw["emptySub"]
        w1 = d.textlength(m1, font=ef)
        d.text((W / 2 - w1 / 2, cy + 40), m1, font=ef, fill=COL_TEXT)
        if m2:
            sf = _font("regular", 18, lang)
            w2 = d.textlength(m2, font=sf)
            d.text((W / 2 - w2 / 2, cy + 76), m2, font=sf, fill=COL_MUTED)
    else:
        cw = (W - M * 2 - 14) // 2
        for i, dev in enumerate(devices[:MAX_CARDS]):
            r, c = divmod(i, 2)
            x = M + c * (cw + 14)
            y = HEAD + r * (CARD_H + GAP)
            _draw_card(img, d, x, y, cw, CARD_H, dev, lang)
        if total_hidden > 0:
            mf = _font("regular", 15, lang)
            txt = tw["more"].format(n=total_hidden)
            wdx = d.textlength(txt, font=mf)
            d.text((W - M - wdx, H - 22), txt, font=mf, fill=COL_FAINT)

    return img


def render_thumb(devices: list[dict], lang: str = "zh"):
    """底栏小图标：蓝色圆角方块 + 电池轮廓，格子里按最低电量填充；
    有设备低于 20% 时底色变红，在底栏上扫一眼就能看见。"""
    from PIL import Image, ImageDraw

    S = 256
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pcts = [int(x["battery_pct"]) for x in devices if x.get("battery_pct") is not None]
    low = any(x.get("status") == "low" and not x.get("charging") for x in devices)
    bg = (255, 69, 58, 255) if low else COL_ACCENT
    d.rounded_rectangle((4, 4, S - 4, S - 4), radius=58, fill=bg)

    # 横向电池轮廓
    bx0, by0, bx1, by1 = 48, 80, 188, 176
    d.rounded_rectangle((bx0, by0, bx1, by1), radius=26, outline=COL_TEXT, width=14)
    d.rounded_rectangle((bx1 + 8, 106, bx1 + 28, 150), radius=7, fill=COL_TEXT)

    lvl = min(pcts) if pcts else None
    if lvl is not None and lvl > 0:
        inner_x0, inner_x1 = bx0 + 26, bx1 - 26
        w = max(24, (inner_x1 - inner_x0) * lvl / 100.0)
        d.rounded_rectangle((inner_x0, by0 + 26, inner_x0 + w, by1 - 26),
                            radius=10, fill=COL_TEXT)
    return img


# ---------------------------------------------------------------- 设备筛选 / 排序
def pick_devices(raw: list[dict]) -> tuple[list[dict], int]:
    """只要会上报电量的设备（追踪器 / 手柄 / 头显），按 追踪器→手柄→头显 排序。"""
    out = [d for d in raw
           if not d.get("is_base")
           and (d.get("battery_pct") is not None or d.get("provides_battery"))]
    order = {3: 0, 2: 1, 1: 2}
    out.sort(key=lambda d: (order.get(d.get("class_raw"), 9),
                            str(d.get("serial") or ""), d.get("index", 0)))
    return out[:MAX_CARDS], max(0, len(out) - MAX_CARDS)


def _mock_devices() -> list[dict]:
    rows = [
        (3, "VIVE Tracker 3.0", "LHR-7C1D9E20", 87, False),
        (3, "VIVE Tracker 3.0", "LHR-7C1D9E21", 64, False),
        (3, "Tundra Tracker", "LHR-7096F7C0", 42, False),
        (3, "Tundra Tracker", "LHR-7096F7C1", 18, False),
    ]
    out = []
    for i, (cls, model, sn, pct, chg) in enumerate(rows):
        status = "charging" if chg else ("low" if pct < 20 else ("mid" if pct < 50 else "ok"))
        out.append({"index": i + 1, "class_raw": cls, "model": model, "serial": sn,
                    "battery_pct": pct, "charging": chg, "provides_battery": True,
                    "status": status, "is_base": False})
    return out


# ---------------------------------------------------------------- 进程管理
def overlay_launch_spec() -> tuple[str, str]:
    """(可执行文件, 参数串)：打包版直接跑 exe，源码版跑 pythonw + app.py。"""
    if getattr(sys, "frozen", False):
        return str(Path(sys.executable).resolve()), "--overlay"
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    interp = str(pyw if pyw.exists() else py)
    script = Path(__file__).resolve().parent / "app.py"
    return interp, f'"{script}" --overlay'


def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, int(pid))   # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = wintypes.DWORD()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259       # STILL_ACTIVE
    except Exception:
        return False


def read_pid() -> int:
    try:
        return int(PID_FILE.read_text(encoding="utf-8").strip() or 0)
    except Exception:
        return 0


def overlay_running() -> bool:
    return _pid_alive(read_pid())


def _write_pid() -> None:
    try:
        PID_FILE.write_text(str(os.getpid()), encoding="utf-8")
    except Exception:
        pass


def _clear_pid() -> None:
    try:
        if read_pid() == os.getpid():
            PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def _process_exists(name: str) -> bool:
    """Toolhelp 进程快照查进程（不依赖 tasklist 子进程，后台运行时也可靠）。"""
    try:
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)

        class ENTRY(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_void_p),
                ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                ("szExeFile", ctypes.c_char * 260),
            ]

        k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k.Process32First.restype = wintypes.BOOL
        k.Process32First.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTRY)]
        k.Process32Next.restype = wintypes.BOOL
        k.Process32Next.argtypes = [wintypes.HANDLE, ctypes.POINTER(ENTRY)]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]

        snap = k.CreateToolhelp32Snapshot(0x00000002, 0)
        if not snap or snap == ctypes.c_void_p(-1).value:
            return False
        try:
            entry = ENTRY()
            entry.dwSize = ctypes.sizeof(ENTRY)
            target = name.lower()
            ok = k.Process32First(snap, ctypes.byref(entry))
            while ok:
                if entry.szExeFile.decode("mbcs", "ignore").lower() == target:
                    return True
                ok = k.Process32Next(snap, ctypes.byref(entry))
        finally:
            k.CloseHandle(snap)
        return False
    except Exception:
        return False


def steamvr_running() -> bool:
    return _process_exists("vrserver.exe") or _process_exists("vrcompositor.exe")


def start_overlay_process() -> bool:
    """拉起悬浮面板进程。

    优先用 ShellExecute（os.startfile）：它走 shell 而不是进程内 CreateProcess，
    从打包版（窗口程序）里拉起兄弟进程时更稳；失败再退回 subprocess.Popen。
    子进程起来后会自己写 overlay.pid，所以这里等一会儿看 pid 文件有没有出现。
    """
    if overlay_running():
        return True
    import shlex
    import subprocess

    binary, args = overlay_launch_spec()
    started = False
    try:
        os.startfile(binary, "open", arguments=args)
        log(f"overlay startfile: {binary} {args}")
        started = True
    except Exception as exc:
        log(f"overlay startfile failed: {exc}")
    if not started:
        cmd = [binary, args] if getattr(sys, "frozen", False) else [binary] + shlex.split(args)
        try:
            p = subprocess.Popen(cmd, creationflags=0x08000000, close_fds=True)
            log(f"overlay popped pid={p.pid}: {cmd}")
            started = True
        except Exception as exc:
            log(f"overlay spawn failed: {exc}")
            return False

    t0 = time.time()
    while time.time() - t0 < 3.0:
        if overlay_running():
            return True
        time.sleep(0.15)
    log("overlay spawn: no pid file after 3s")
    return False


def _terminate_pid(pid: int) -> bool:
    """直接调 TerminateProcess 结束进程（不用再拉起 taskkill 子进程）。"""
    try:
        from ctypes import wintypes

        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.restype = wintypes.HANDLE
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.TerminateProcess.restype = wintypes.BOOL
        k.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
        k.CloseHandle.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x0001, False, int(pid))   # PROCESS_TERMINATE
        if not h:
            return False
        ok = bool(k.TerminateProcess(h, 1))
        k.CloseHandle(h)
        return ok
    except Exception:
        return False


def stop_overlay_process() -> None:
    pid = read_pid()
    if pid and _pid_alive(pid):
        ok = _terminate_pid(pid)
        log(f"overlay stop pid={pid} ok={ok}")
    try:
        PID_FILE.unlink(missing_ok=True)
    except Exception:
        pass


def enable_overlay() -> bool:
    """设置面板打开开关：SteamVR 在跑就立刻把面板拉起来，否则等看守线程发现 SteamVR 启动。"""
    ok = True
    if steamvr_running():
        ok = start_overlay_process()
    log(f"overlay enable: started={ok}")
    return ok


def disable_overlay() -> None:
    stop_overlay_process()
    log("overlay disable")


def ensure_overlay_running() -> None:
    """软件启动时调用：开关开着且 SteamVR 在跑，但悬浮面板没起来 → 拉起。"""
    try:
        cfg = json.loads((data_dir() / "settings.json").read_text(encoding="utf-8"))
        enabled = bool(cfg.get("overlay"))
    except Exception:
        enabled = False
    if not enabled:
        return
    if steamvr_running() and not overlay_running():
        start_overlay_process()


# ---------------------------------------------------------------- 主循环
def _push_image(overlay, handle, img) -> None:
    rgba = img.convert("RGBA").tobytes()
    buf = ctypes.create_string_buffer(rgba, len(rgba))
    overlay.setOverlayRaw(handle, buf, img.width, img.height, 4)


def run_overlay(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)

    # 离线预览：不连 SteamVR，只把面板渲染成 png 看看效果
    if "--preview" in argv:
        idx = argv.index("--preview")
        out = argv[idx + 1] if len(argv) > idx + 1 else "overlay_preview.png"
        lang = read_lang()
        devs = _mock_devices()
        panel = render_panel(devs, lang=lang)
        thumb = render_thumb(devs, lang=lang)
        panel.save(out)
        tp = str(Path(out).with_name(Path(out).stem + "_thumb.png"))
        thumb.save(tp)
        print(f"preview saved: {out} ({panel.size[0]}x{panel.size[1]}), thumb: {tp}")
        return 0

    log(f"overlay: start pid={os.getpid()} frozen={bool(getattr(sys, 'frozen', False))}")
    try:
        import openvr
    except Exception as exc:
        log(f"overlay: openvr import failed: {exc}")
        return 1

    system = None
    try:
        system = openvr.init(openvr.VRApplication_Overlay)
    except Exception as exc:
        log(f"overlay: openvr init failed: {exc}")
        return 1

    overlay = openvr.VROverlay()
    main_h = thumb_h = None
    try:
        main_h, thumb_h = overlay.createDashboardOverlay(APP_KEY, FRIENDLY_NAME)
        log(f"overlay: created main={main_h} thumb={thumb_h}")
        overlay.setOverlayWidthInMeters(main_h, 1.6)
        overlay.setOverlayInputMethod(main_h, openvr.VROverlayInputMethod_None)
    except Exception as exc:
        log(f"overlay: createDashboardOverlay failed: {exc}")
        try:
            openvr.shutdown()
        except Exception:
            pass
        return 1

    _write_pid()

    import tracker_battery as tb

    sess = tb.VRSession()
    sess.system = system          # 复用同一份 OpenVR 会话，不再重复 init
    sess.openvr = openvr

    last_sig = None
    last_push = 0.0
    fails = 0
    exit_code = 0
    try:
        while True:
            # SteamVR 退出通知
            ev = openvr.VREvent_t()
            try:
                while system.pollNextEvent(ev):
                    if int(ev.eventType) == int(openvr.VREvent_Quit):
                        log("overlay: got VREvent_Quit")
                        raise SystemExit(0)
            except SystemExit:
                raise
            except Exception as exc:
                log(f"overlay: poll events failed: {exc}")
                break

            offline = False
            try:
                raw = sess.snapshot()
                fails = 0
            except Exception as exc:
                fails += 1
                raw = []
                offline = True
                log(f"overlay: snapshot failed ({fails}): {exc}")
                if fails >= 3:
                    log("overlay: SteamVR seems gone, exiting")
                    break

            devices, hidden = pick_devices(raw)
            lang = read_lang()
            now = time.time()
            sig = (offline, lang, hidden,
                   tuple((d.get("serial"), d.get("battery_pct"), bool(d.get("charging")),
                          d.get("status"), d.get("model")) for d in devices))
            if sig != last_sig or now - last_push >= HEARTBEAT_SEC:
                try:
                    panel = render_panel(devices, lang=lang, now=now,
                                         offline=offline, total_hidden=hidden)
                    _push_image(overlay, main_h, panel)
                    _push_image(overlay, thumb_h, render_thumb(devices, lang=lang))
                    last_sig, last_push = sig, now
                except Exception as exc:
                    log(f"overlay: push failed: {exc}")
                    break
            time.sleep(REFRESH_SEC)
    except SystemExit as exc:
        exit_code = int(exc.code or 0)
    except Exception as exc:
        log(f"overlay: loop crashed: {exc}")
        exit_code = 1
    finally:
        try:
            overlay.destroyOverlay(main_h)
        except Exception:
            pass
        try:
            openvr.shutdown()
        except Exception:
            pass
        _clear_pid()
        log("overlay: exit")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(run_overlay())
