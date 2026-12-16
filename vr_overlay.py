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
import threading
import time
from pathlib import Path

APP_KEY = "trackerbattery.overlay"
FRIENDLY_NAME = "Tracker Battery"

REFRESH_SEC = 2.0       # 设备刷新间隔
HEARTBEAT_SEC = 15.0    # 数据没变也每隔这么久重传一次（刷新"更新于"时间）
BASE_REFRESH_SEC = 30.0  # 基站列表刷新间隔（蓝牙扫描由软件本体进程做，面板只取结果）
NOTICE_SEC = 6.0         # 基站操作失败时「连接失败」提示停留秒数

MAX_CARDS = 8           # 面板最多显示 8 张卡（2 列 × 4 行）

# ---------------------------------------------------------------- 配色（深色、低对比，VR 里耐看不刺眼）
# 面板最终以 RGBA 上传，但绘制全程用不透明 RGB：半透明色先按背景混好，最后统一套圆角 alpha。
# 否则底槽、分隔线会真的半透明，在 VR 里透出身后的场景。
BG_TOP = (25, 25, 30)            # 面板背景：上略亮、下略沉，带一点渐变
BG_BOT = (14, 14, 18)
BG_MID = (20, 20, 24)            # 近似中段背景色，用来预混半透明色
PANEL_ALPHA = 253


def _mix(fg, bg, a: float):
    return tuple(int(round(fg[i] * a + bg[i] * (1.0 - a))) for i in range(3))


COL_TEXT = (246, 246, 248)
COL_TEXT2 = (150, 150, 160)      # 次要信息
COL_TEXT3 = (116, 116, 126)      # 序列号等弱信息
COL_FAINT = (98, 98, 108)        # 空态 / 无数据
COL_STROKE = _mix((255, 255, 255), BG_MID, 0.085)    # 外框细描边 / 分隔线
COL_TRACK = _mix((255, 255, 255), BG_MID, 0.075)     # 电量条底槽
COL_CHIP = _mix((255, 255, 255), BG_MID, 0.07)       # 未选中的分类胶囊底色
COL_CHIP_HOVER = _mix((255, 255, 255), BG_MID, 0.115)  # 胶囊悬停
COL_CHIP_TEXT = (188, 188, 198)                      # 未选中胶囊文字
COL_BTN_DISABLED = _mix((255, 255, 255), BG_MID, 0.035)  # 不可用的行内按钮底色
COL_ACCENT = (10, 132, 255)                          # 选中胶囊（与本体 --accent 一致）
COL_ACCENT_HOVER = (38, 148, 255)
STATUS_COL = {
    "ok": (72, 201, 130),        # 低饱和薄荷绿，比纯绿耐看
    "mid": (245, 168, 38),
    "low": (255, 88, 88),
    "charging": (10, 132, 255),
    "unknown": (120, 120, 130),
}

TEXT = {
    "zh": {
        "updated": "更新于 {t}",
        "count": "{n} 台设备",
        "low": "{n} 台电量偏低",
        "charging": "充电中",
        "lowone": "电量偏低",
        "empty": "没有发现会上报电量的设备",
        "emptySub": "请确认设备已开机并连接到 SteamVR",
        "offline": "正在等待 SteamVR…",
        "more": "还有 {n} 台未显示",
        "scrollHint": "还有 {n} 台 · 摇杆上下滚动",
        "catTracker": "追踪器",
        "catController": "手柄",
        "catHeadset": "头显",
        "catOther": "其他",
        "catAll": "全部",
        "filterLabel": "显示",
        "emptyTracker": "没有发现追踪器",
        "emptyController": "没有发现手柄",
        "emptyHmd": "没有发现头显",
        "catBase": "基站",
        "psOn": "运行中",
        "psOff": "休眠中",
        "psUnknown": "状态未知",
        "psFailed": "连接失败",
        "psSwitching": "切换中…",
        "btnWake": "唤醒",
        "btnSleep": "休眠",
        "emptyBase": "没有发现基站",
        "emptyBaseSub": "请确认基站已接通电源、电脑蓝牙已开启",
        "baseScanning": "正在扫描基站…",
        "baseUnavailable": "无法读取基站",
        "baseUnavailableSub": "请确认软件正在运行且电脑蓝牙已开启",
    },
    "en": {
        "updated": "Updated {t}",
        "count": "{n} devices",
        "low": "{n} low battery",
        "charging": "Charging",
        "lowone": "Low battery",
        "empty": "No devices reporting battery",
        "emptySub": "Make sure the device is on and connected to SteamVR",
        "offline": "Waiting for SteamVR…",
        "more": "{n} more not shown",
        "scrollHint": "{n} more · push stick to scroll",
        "catTracker": "Trackers",
        "catController": "Controllers",
        "catHeadset": "Headsets",
        "catOther": "Other",
        "catAll": "All",
        "filterLabel": "Show",
        "emptyTracker": "No trackers found",
        "emptyController": "No controllers found",
        "emptyHmd": "No headset found",
        "catBase": "Base stations",
        "psOn": "Running",
        "psOff": "Sleeping",
        "psUnknown": "Unknown",
        "psFailed": "Connection failed",
        "psSwitching": "Switching…",
        "btnWake": "Wake",
        "btnSleep": "Sleep",
        "emptyBase": "No base stations found",
        "emptyBaseSub": "Make sure the base stations are powered and Bluetooth is on",
        "baseScanning": "Scanning base stations…",
        "baseUnavailable": "Can't read base stations",
        "baseUnavailableSub": "Make sure the app is running and Bluetooth is on",
    },
    "ja": {
        "updated": "{t} 更新",
        "count": "{n} 台",
        "low": "{n} 台の残量低下",
        "charging": "充電中",
        "lowone": "残量低下",
        "empty": "残量を報告するデバイスがありません",
        "emptySub": "デバイスの電源と SteamVR への接続を確認してください",
        "offline": "SteamVR を待機中…",
        "more": "他 {n} 台は非表示",
        "scrollHint": "他 {n} 台 · スティック上下でスクロール",
        "catTracker": "トラッカー",
        "catController": "コントローラー",
        "catHeadset": "ヘッドセット",
        "catOther": "その他",
        "catAll": "すべて",
        "filterLabel": "表示",
        "emptyTracker": "トラッカーが見つかりません",
        "emptyController": "コントローラーが見つかりません",
        "emptyHmd": "ヘッドセットが見つかりません",
        "catBase": "ベースステーション",
        "psOn": "稼働中",
        "psOff": "スリープ中",
        "psUnknown": "状態不明",
        "psFailed": "接続失敗",
        "psSwitching": "切り替え中…",
        "btnWake": "起動",
        "btnSleep": "スリープ",
        "emptyBase": "ベースステーションが見つかりません",
        "emptyBaseSub": "ベースステーションの電源と Bluetooth がオンか確認してください",
        "baseScanning": "ベースステーションをスキャン中…",
        "baseUnavailable": "ベースステーションを読み取れません",
        "baseUnavailableSub": "アプリが実行中で Bluetooth がオンか確認してください",
    },
    "ko": {
        "updated": "{t} 업데이트",
        "count": "{n}대",
        "low": "{n}대 배터리 부족",
        "charging": "충전 중",
        "lowone": "배터리 부족",
        "empty": "배터리를 보고하는 장치가 없습니다",
        "emptySub": "장치 전원과 SteamVR 연결을 확인하세요",
        "offline": "SteamVR 대기 중…",
        "more": "{n}대 더 있음",
        "scrollHint": "{n}대 더 · 스틱 위아래로 스크롤",
        "catTracker": "트래커",
        "catController": "컨트롤러",
        "catHeadset": "헤드셋",
        "catOther": "기타",
        "catAll": "전체",
        "filterLabel": "표시",
        "emptyTracker": "트래커를 찾을 수 없습니다",
        "emptyController": "컨트롤러를 찾을 수 없습니다",
        "emptyHmd": "헤드셋을 찾을 수 없습니다",
        "catBase": "베이스 스테이션",
        "psOn": "작동 중",
        "psOff": "절전 중",
        "psUnknown": "상태 알 수 없음",
        "psFailed": "연결 실패",
        "psSwitching": "전환 중…",
        "btnWake": "켜기",
        "btnSleep": "절전",
        "emptyBase": "베이스 스테이션을 찾을 수 없습니다",
        "emptyBaseSub": "베이스 스테이션 전원과 Bluetooth가 켜져 있는지 확인하세요",
        "baseScanning": "베이스 스테이션 스캔 중…",
        "baseUnavailable": "베이스 스테이션을 읽을 수 없습니다",
        "baseUnavailableSub": "앱이 실행 중이고 Bluetooth가 켜져 있는지 확인하세요",
    },
}

# 各语言字族：（常规 / 半粗 / 粗体）——系统里现成字体，找不到就退回微软雅黑
_FONT_SETS = {
    "zh": ("msyh.ttc", "msyhbd.ttc", "msyhbd.ttc"),
    "en": ("segoeui.ttf", "seguisb.ttf", "segoeuib.ttf"),
    "ja": ("YuGothR.ttc", "YuGothM.ttc", "YuGothB.ttc"),
    "ko": ("malgun.ttf", "malgunbd.ttf", "malgunbd.ttf"),
}
_MONO_FONT = "consola.ttf"
_NUM_FONT = "bahnschrift.ttf"     # 大写数字用 DIN 风格的 Bahnschrift，更利落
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
def _font(kind: str, size: float, lang: str, weight: str | None = None):
    """按逻辑字号取字体（内部乘 SS 超采样）。kind: reg / semi / bold / mono / num。

    num 用 Bahnschrift 可变字体，weight 取 Light / SemiLight / Regular / SemiBold / Bold。
    """
    from PIL import ImageFont

    key = (kind, size, lang, weight)
    if key in _font_cache:
        return _font_cache[key]
    px = max(1, int(round(size * SS)))
    reg, semi, bold = _FONT_SETS.get(lang, _FONT_SETS["zh"])
    if kind == "num":
        candidates = [_NUM_FONT, "segoeuib.ttf", "segoeui.ttf"]
    elif kind == "brand":
        candidates = [_NUM_FONT, "seguisb.ttf", "segoeuib.ttf"]
    elif kind == "mono":
        candidates = [_MONO_FONT, reg, bold]
    else:
        name = {"reg": reg, "semi": semi, "bold": bold}[kind]
        candidates = [name, reg, bold, "msyh.ttc", "segoeui.ttf"]

    fnt = None
    for cand in candidates:
        path = _FONT_DIR / cand
        if not path.exists():
            continue
        try:
            fnt = ImageFont.truetype(str(path), px)
        except Exception:
            continue
        if kind in ("num", "brand") and cand == _NUM_FONT:
            try:
                fnt.set_variation_by_name(weight or "SemiBold")
            except Exception:
                pass
        break
    if fnt is None:
        fnt = ImageFont.load_default()
    _font_cache[key] = fnt
    return fnt


def _fit_text(c, text: str, fnt, max_w: float) -> str:
    if c.text_w(text, fnt) <= max_w:
        return text
    while text and c.text_w(text + "…", fnt) > max_w:
        text = text[:-1]
    return text + "…"


# ---------------------------------------------------------------- 画布（超采样）
SS = 2                  # 先按 2 倍画再缩回，圆角、细线、进度条边缘更顺滑
PANEL_W = 1040
PAD_X = 40
HEAD_H = 96             # 标题区高度（下方有一条发丝分隔线）
ROW_H = 68
CHIP_TOP = HEAD_H + 14  # 分类胶囊行顶部
CHIP_H = 46             # 胶囊高度（圆角 = 半径，正圆端头）
CHIP_PAD = 24           # 胶囊左右内边距
CHIP_GAP = 10           # 胶囊间距
LIST_TOP = CHIP_TOP + CHIP_H + 16   # 设备列表起点
BAR_W = 156             # 电量条是短胶囊，放在数字下方
BAR_H = 6               # 高度 = 圆角直径，两端是正圆弧
BTN_H = 34              # 基站行「唤醒 / 休眠」按钮高度
BTN_PAD = 15            # 按钮左右内边距
BTN_GAP = 8             # 两个按钮间距
BTN_STATUS_GAP = 24     # 按钮组与右侧状态文字的间距
BTN_FONT = 15

HOVER_DEAD = 4          # hover 迟滞死区：激光在胶囊边界附近抖动时不来回切换 hover
PUSH_MIN_SEC = 0.10     # 两次推送的最小间隔，防止 hover 抖动导致高频重传（频闪）


def _round_mask(w: int, h: int, radius: float, k: int = 1, level: int = 255, inset: int = 0):
    """圆角矩形遮罩：先在 k 倍画布上画再缩回，边缘更顺滑。"""
    from PIL import Image, ImageDraw

    mask = Image.new("L", (w * k, h * k), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (inset * k, inset * k, (w - inset) * k - 1, (h - inset) * k - 1),
        radius=radius * k, fill=level)
    if k != 1:
        mask = mask.resize((w, h), Image.LANCZOS)
    return mask


class _Canvas:
    """用逻辑坐标在 RGB 画布上作画（SS 倍超采样），export() 缩回原尺寸并套上圆角 alpha。"""

    def __init__(self, w: int, h: int, radius: float):
        from PIL import Image, ImageDraw, ImageOps

        self.w, self.h, self.radius = w, h, radius
        W, H = w * SS, h * SS
        ramp = Image.linear_gradient("L").resize((W, H), Image.BILINEAR)
        self.img = ImageOps.colorize(ramp, black=BG_TOP, white=BG_BOT).convert("RGB")
        self.d = ImageDraw.Draw(self.img)
        self.d.rounded_rectangle((0, 0, W - 1, H - 1), radius=radius * SS,
                                 outline=COL_STROKE, width=2)

    def rr(self, box, radius: float, fill=None, outline=None, width: float = 1.0) -> None:
        self.d.rounded_rectangle([v * SS for v in box], radius=radius * SS, fill=fill,
                                 outline=outline, width=max(1, int(round(width * SS))))

    def line(self, x0: float, y0: float, x1: float, y1: float, fill, width: float = 1.0) -> None:
        self.d.line((x0 * SS, y0 * SS, x1 * SS, y1 * SS), fill=fill,
                    width=max(1, int(round(width * SS))))

    def text(self, xy, s: str, font, fill, anchor: str = "ls") -> None:
        self.d.text((xy[0] * SS, xy[1] * SS), s, font=font, fill=fill, anchor=anchor)

    def text_w(self, s: str, font) -> float:
        return self.d.textlength(s, font=font) / SS

    def export(self):
        from PIL import Image

        out = self.img.resize((self.w, self.h), Image.LANCZOS)
        out.putalpha(_round_mask(self.w, self.h, self.radius, 4, PANEL_ALPHA))
        return out


# ---------------------------------------------------------------- 绘图
def _draw_header(c: _Canvas, devices: list[dict], lang: str, stamp: str,
                 offline: bool, low_n: int) -> None:
    tw = TEXT[lang]
    # 标题与本体界面一致：Bahnschrift SemiBold（与右侧电量数字同族），固定英文品牌名
    title_f = _font("brand", 27, lang, "SemiBold")
    tx = PAD_X
    for ch in "Tracker Battery Tools":
        c.text((tx, 47), ch, title_f, COL_TEXT)
        tx += c.text_w(ch, title_f) + 0.35

    n = len(devices)
    if offline and n:
        sub = tw["offline"]
    elif n:
        sub = tw["count"].format(n=n) + "  ·  " + tw["updated"].format(t=stamp)
    else:
        sub = tw["updated"].format(t=stamp)
    c.text((PAD_X, 71), sub, _font("reg", 14.5, lang), COL_TEXT2)

    if low_n:
        lf = _font("semi", 16, lang)
        txt = tw["low"].format(n=low_n)
        w = c.text_w(txt, lf)
        right = c.w - PAD_X
        c.text((right, 46), txt, lf, STATUS_COL["low"], anchor="rs")
        cx = right - w - 15
        c.rr((cx - 3.6, 36.2, cx + 3.6, 43.4), 3.6, fill=STATUS_COL["low"])

    c.line(PAD_X, 95.5, c.w - PAD_X, 95.5, COL_STROKE, 1.0)


# ---------------------------------------------------------------- 分类筛选（和软件本体的筛选栏一致）
# 胶囊的样式、顺序、默认选中项、文案都跟本体一致：「全部」排最左且默认选中。基站没有电量，
# 在基站视图里显示蓝牙地址和运行状态，并提供唤醒 / 休眠按钮。
CHIP_FILTERS = ("all", "tracker", "base", "controller", "hmd")
_FILTER_CLASS = {"tracker": 3, "controller": 2, "base": 4, "hmd": 1}
_CHIP_TEXT_KEY = {"tracker": "catTracker", "controller": "catController",
                  "base": "catBase", "hmd": "catHeadset", "all": "catAll"}
# 排序：追踪器 → 手柄 → 头显 → 基站（「全部」里基站排最后，超出 8 台时先隐藏基站）
_SORT_ORDER = {3: 0, 2: 1, 1: 2, 4: 3}
_CHIP_LAYOUT: dict = {}

# 面板事件数值（与 OpenVR SDK 的 VREvent / VRMouseButton 一致；写成常量方便离线测试）
EV_MOUSE_MOVE = 300
EV_MOUSE_DOWN = 301
EV_MOUSE_UP = 302
EV_OVERLAY_SHOWN = 500
EV_OVERLAY_HIDDEN = 501
EV_MOUSE_LEFT = 1

# 滚动事件（摇杆 / 触摸板）：SteamVR 仪表盘把控制器摇杆上下映射成滚动，
# 需要给 overlay 设置对应 flag 才会收到这些事件。
EV_SCROLL_DISCRETE = 305   # VREvent_ScrollDiscrete：离散滚动（摇杆每推一格）
EV_TOUCHPAD_MOVE = 306     # VREvent_TouchPadMove：触摸板移动（备用）
EV_SCROLL_SMOOTH = 309     # VREvent_ScrollSmooth：平滑滚动
# overlay 标志位（数值与当前 openvr 绑定一致；优先用 openvr 里同名的枚举常量）
FLAG_SEND_SCROLL = 64       # VROverlayFlags_SendVRDiscreteScrollEvents
FLAG_SEND_TOUCHPAD = 128    # VROverlayFlags_SendVRTouchpadEvents
FLAG_SEND_SMOOTH = 131072   # VROverlayFlags_SendVRSmoothScrollEvents
SCROLL_ROWS = 3             # 每推一格滚动 3 行（一格滚一行太慢，一格滚一屏太快）


def filter_devices(devices: list[dict], flt: str) -> list[dict]:
    """按分类筛选；all 返回全部（已按 追踪器→手柄→头显→基站 排好序）。"""
    cls = _FILTER_CLASS.get(flt)
    if cls is None:
        return list(devices)
    return [d for d in devices if d.get("class_raw") == cls]


def merge_devices(battery: list[dict], bases: list[dict]) -> list[dict]:
    """把会上报电量的设备和基站合成一份列表，按 追踪器→手柄→头显→基站 排序。"""
    rows = list(battery) + list(bases)
    rows.sort(key=lambda d: (_SORT_ORDER.get(d.get("class_raw"), 9),
                             str(d.get("serial") or ""), d.get("index", 0)))
    return rows


# ---------------------------------------------------------------- 基站数据（复用软件本体的蓝牙扫描）
def read_app_port() -> int:
    """读软件本体写在 instance.json 里的本地 HTTP 端口；没在运行就返回 0。"""
    try:
        info = json.loads((data_dir() / "instance.json").read_text(encoding="utf-8"))
        port = int(info.get("port") or 0)
        return port if port > 0 else 0
    except Exception:
        return 0


def fetch_bases(port: int, timeout: float = 30.0) -> list[dict]:
    """向软件本体的 /api/lighthouse?action=scan-fast 要基站列表。

    蓝牙扫描只在软件本体进程里做（它有扫描锁 / 电源互斥），面板直接复用结果，
    这样不会出现两个进程同时抢蓝牙射频的问题；probe=False 只收广播，不逐台连接。
    """
    import urllib.request

    if port <= 0:
        raise RuntimeError("软件本体未运行")
    url = f"http://127.0.0.1:{port}/api/lighthouse?action=scan-fast"
    with urllib.request.urlopen(url, timeout=timeout) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    if not data.get("ok"):
        raise RuntimeError(str(data.get("error") or "扫描失败"))
    rows = []
    for lh in data.get("lighthouses") or []:
        addr = str(lh.get("address") or "")
        rows.append({
            "is_base": True,
            "class_raw": 4,
            "model": str(lh.get("name") or addr or "Lighthouse"),
            "serial": addr,
            "powered": lh.get("powered"),
            "error": lh.get("error"),
            "version": lh.get("version"),
        })
    return rows


def trigger_base_action(port: int, address: str, action: str,
                        timeout: float = 60.0) -> tuple[bool, str]:
    """调用软件本体的 /api/lighthouse 唤醒（on）或休眠（off）一台基站。

    蓝牙操作仍由本体进程完成（它持有电源互斥 Event 和状态缓存），面板只发一个本地 HTTP 请求。
    """
    import urllib.parse
    import urllib.request

    if port <= 0:
        return False, "软件本体未运行"
    query = urllib.parse.urlencode({
        "action": "power-on" if action == "on" else "power-off",
        "address": address,
    })
    url = f"http://127.0.0.1:{port}/api/lighthouse?{query}"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:
        return False, str(exc)
    if data.get("ok"):
        return True, ""
    return False, str(data.get("error") or "操作失败")


def _base_poller(store: dict, stop: "threading.Event",
                 wake: "threading.Event | None" = None) -> None:
    """后台线程：定时刷新基站列表。store = {"items", "ok", "error", "ver"}。

    唤醒 / 休眠成功后主循环会 set(wake)，这里立刻再扫一次，不用等满 BASE_REFRESH_SEC。
    """
    while not stop.is_set():
        t0 = time.time()
        try:
            items = fetch_bases(read_app_port())
            store.update({"items": items, "ok": True, "error": None})
        except Exception as exc:
            store["error"] = str(exc)
            log(f"overlay: base poll failed: {exc}")
        store["ver"] = int(store.get("ver") or 0) + 1
        deadline = time.time() + max(1.0, BASE_REFRESH_SEC - (time.time() - t0))
        while not stop.is_set() and time.time() < deadline:
            if wake is not None:
                if wake.wait(0.2):
                    wake.clear()
                    break
            else:
                stop.wait(0.2)


def _base_action_worker(serial: str, action: str, store: dict,
                        wake: "threading.Event | None" = None) -> None:
    """后台线程：执行一台基站的唤醒 / 休眠，结果放进 store["results"] 由主循环取走。"""
    ok, err = trigger_base_action(read_app_port(), serial, action)
    log(f"overlay: base {action} {serial} -> {'ok' if ok else 'failed: ' + err}")
    store.setdefault("results", []).append(
        {"serial": serial, "action": action, "ok": ok, "error": err})
    if ok and wake is not None:
        wake.set()


def _chip_layout(lang: str):
    """分类胶囊行的布局：返回 (label, label_x, [(fid, text, x, w), ...])，按语言缓存。"""
    cached = _CHIP_LAYOUT.get(lang)
    if cached is not None:
        return cached
    tw = TEXT[lang]
    label = tw["filterLabel"]
    x = PAD_X + _font("reg", 14.5, lang).getlength(label) / SS + 16
    fnt = _font("semi", 17, lang)
    chips = []
    for fid in CHIP_FILTERS:
        text = tw[_CHIP_TEXT_KEY[fid]]
        w = fnt.getlength(text) / SS + CHIP_PAD * 2
        chips.append((fid, text, x, w))
        x += w + CHIP_GAP
    layout = (label, PAD_X, chips)
    _CHIP_LAYOUT[lang] = layout
    return layout


def chip_hit_test(lang: str, x: float, y: float, current: str | None = None) -> str | None:
    """鼠标坐标（面板像素）落在哪个胶囊上；不在胶囊上返回 None。

    带 hover 迟滞死区：激光在胶囊边缘抖动时，只要还在当前胶囊左右 HOVER_DEAD 的
    扩展范围内，就继续算作命中当前胶囊，避免 hover 在 None↔胶囊 之间高频跳变
    触发重传（频闪）。只有真正移出死区才会切走。
    """
    if not (CHIP_TOP <= y <= CHIP_TOP + CHIP_H):
        return None
    for fid, _text, cx, cw in _chip_layout(lang)[2]:
        if cx <= x <= cx + cw:
            return fid
    # 迟滞：当前 hover 的胶囊在边缘外扩 HOVER_DEAD 内仍算命中
    if current:
        for fid, _text, cx, cw in _chip_layout(lang)[2]:
            if fid == current and cx - HOVER_DEAD <= x <= cx + cw + HOVER_DEAD:
                return current
    return None


def _scroll_window(state: dict) -> tuple[list[dict], list[dict], int, int]:
    """按当前筛选 + 滚动偏移算出显示窗口。

    返回 (全部筛选结果 view, 当前显示的 shown, 滚动偏移 scroll, 隐藏数量 hidden)。
    滚动偏移被夹在 [0, max(0, len(view)-MAX_CARDS)] 内；设备变少时自动回退。
    """
    view = filter_devices(state.get("devices") or [], state.get("filter") or "all")
    max_scroll = max(0, len(view) - MAX_CARDS)
    scroll = max(0, min(int(state.get("scroll") or 0), max_scroll))
    shown = view[scroll:scroll + MAX_CARDS]
    hidden = max(0, len(view) - len(shown))
    return view, shown, scroll, hidden


def _visible_rows(state: dict) -> list[dict]:
    """当前筛选下真正显示出来的行（含滚动偏移），和 render_panel 里的 shown 一致。"""
    return _scroll_window(state)[1]


def base_button_hit_test(state: dict, x: float, y: float,
                         lang: str) -> tuple[str, str] | None:
    """鼠标落在哪台基站行的「唤醒 / 休眠」按钮上；返回 (serial, action) 或 None。

    置灰（对当前状态无意义 / 正在切换中）的按钮不响应。
    """
    rows = _visible_rows(state)
    if not rows or y < LIST_TOP:
        return None
    idx = int((y - LIST_TOP) // ROW_H)
    if idx < 0 or idx >= len(rows):
        return None
    dev = rows[idx]
    if not dev.get("is_base"):
        return None
    ry = LIST_TOP + idx * ROW_H
    if not (ry + ROW_H / 2 - BTN_H / 2 <= y <= ry + ROW_H / 2 + BTN_H / 2):
        return None
    serial = str(dev.get("serial") or "")
    busy_map = state.get("busy") or {}
    status_text, _ = _base_status_text(dev, lang, busy_map, state.get("notice"))
    for action, _label, x0, x1, enabled in base_row_buttons(
            lang, dev, status_text, serial in busy_map):
        if enabled and x0 <= x <= x1:
            return serial, action
    return None


def handle_overlay_event(state: dict, etype: int, x: float = 0.0, y: float = 0.0,
                         button: int = 0, lang: str = "zh", ydelta: float = 0.0) -> bool:
    """处理面板上的一个鼠标 / 可见性 / 滚动事件。

    state 字段：filter（当前分类）、hover（悬停胶囊）、hover_btn（悬停的基站按钮）、
    scroll（滚动偏移，行数）、scroll_acc（平滑滚动累积）、busy（{serial: action} 正在切换）、
    notice（{serial: 过期时间}）、devices（合并后的设备表）。
    点击基站按钮时把 (serial, action) 写进 state["cmd"]，由主循环取走执行。
    返回 True 表示画面需要重绘（悬停、选中或滚动位置变了）。
    """
    changed = False
    if etype == EV_MOUSE_MOVE:
        hov = chip_hit_test(lang, x, y, current=state.get("hover"))
        hov_btn = None if hov else base_button_hit_test(state, x, y, lang)
        if hov != state.get("hover") or hov_btn != state.get("hover_btn"):
            state["hover"] = hov
            state["hover_btn"] = hov_btn
            changed = True
    elif etype == EV_MOUSE_DOWN:
        if button == EV_MOUSE_LEFT:
            hit = chip_hit_test(lang, x, y)
            if hit and hit != state.get("filter"):
                state["filter"] = hit
                state["hover"] = hit
                state["hover_btn"] = None
                state["scroll"] = 0       # 切分类回到顶部
                state["scroll_acc"] = 0.0
                changed = True
            elif not hit:
                btn = base_button_hit_test(state, x, y, lang)
                if btn:
                    state["cmd"] = btn
                    changed = True
    elif etype in (EV_SCROLL_DISCRETE, EV_SCROLL_SMOOTH):
        view = filter_devices(state.get("devices") or [], state.get("filter") or "all")
        max_scroll = max(0, len(view) - MAX_CARDS)
        if max_scroll <= 0:
            return False
        if etype == EV_SCROLL_SMOOTH:
            # 平滑滚动：把小数增量攒起来，攒满一格再翻行
            acc = state.get("scroll_acc", 0.0) + float(ydelta)
            step = 0
            while acc >= 1.0:
                step -= SCROLL_ROWS
                acc -= 1.0
            while acc <= -1.0:
                step += SCROLL_ROWS
                acc += 1.0
            state["scroll_acc"] = acc
        else:
            # 离散滚动：ydelta 正 = 向上滚（回到更靠前的行），负 = 向下滚
            step = -SCROLL_ROWS if ydelta > 0 else (SCROLL_ROWS if ydelta < 0 else 0)
        old = int(state.get("scroll") or 0)
        new = max(0, min(old + step, max_scroll))
        if new != old:
            state["scroll"] = new
            state["hover_btn"] = None      # 滚走后原按钮悬停失效
            changed = True
    elif etype in (EV_OVERLAY_SHOWN, EV_OVERLAY_HIDDEN):
        if state.get("hover") is not None or state.get("hover_btn") is not None:
            state["hover"] = None
            state["hover_btn"] = None
            changed = True
    return changed


def _draw_chips(c: _Canvas, lang: str, active: str, hover: str | None) -> None:
    """筛选胶囊行：左边「显示」，后面是 全部 / 追踪器 / 基站 / 手柄 / 头显，选中项蓝色高亮。"""
    label, lx, chips = _chip_layout(lang)
    c.text((lx, CHIP_TOP + CHIP_H / 2 + 5), label, _font("reg", 14.5, lang), COL_TEXT2)
    fnt = _font("semi", 17, lang)
    for fid, text, x, w in chips:
        on = fid == active
        hot = fid == hover
        if on:
            fill = COL_ACCENT_HOVER if hot else COL_ACCENT
            tcol = (255, 255, 255)
        else:
            fill = COL_CHIP_HOVER if hot else COL_CHIP
            tcol = COL_TEXT if hot else COL_CHIP_TEXT
        c.rr((x, CHIP_TOP, x + w, CHIP_TOP + CHIP_H), CHIP_H / 2, fill=fill)
        c.text((x + w / 2, CHIP_TOP + CHIP_H / 2 + 6), text, fnt, tcol, anchor="ms")


def _base_view(dev: dict, lang: str) -> tuple[str, tuple]:
    """基站状态文字与颜色（和软件本体 pstate 同一套语义：运行中绿 / 休眠中橙 / 未知灰 / 失败红）。"""
    tw = TEXT[lang]
    if dev.get("error"):
        return tw["psFailed"], STATUS_COL["low"]
    powered = dev.get("powered")
    if powered is True:
        return tw["psOn"], STATUS_COL["ok"]
    if powered is False:
        return tw["psOff"], STATUS_COL["mid"]
    return tw["psUnknown"], COL_TEXT3


def _base_status_text(dev: dict, lang: str, busy: dict | None = None,
                      notice: dict | None = None) -> tuple[str, tuple]:
    """基站行右侧当前显示的状态文字与颜色：切换中 > 失败提示 > 设备本身状态。"""
    serial = str(dev.get("serial") or "")
    if busy and serial in busy:
        return TEXT[lang]["psSwitching"], COL_TEXT2
    if notice and serial in notice:
        return TEXT[lang]["psFailed"], STATUS_COL["low"]
    return _base_view(dev, lang)


def base_row_buttons(lang: str, dev: dict, status_text: str, busy: bool = False
                     ) -> list[tuple[str, str, float, float, bool]]:
    """基站行右侧「唤醒 / 休眠」按钮布局：[(action, label, x0, x1, enabled), ...]。

    按钮组紧贴状态文字左侧，从左到右是 唤醒、休眠。对当前状态无意义的按钮置灰禁用：
    休眠中的不用再休眠、运行中的不用再唤醒；正在切换时两个都禁用。
    """
    tw = TEXT[lang]
    fnt = _font("semi", BTN_FONT, lang)
    stw = _font("semi", 18, lang).getlength(status_text) / SS
    x1 = PANEL_W - PAD_X - stw - BTN_STATUS_GAP
    powered = dev.get("powered")
    if busy:
        enabled = {"on": False, "off": False}
    elif dev.get("error") or powered is None:
        enabled = {"on": True, "off": True}
    elif powered is True:
        enabled = {"on": False, "off": True}
    else:
        enabled = {"on": True, "off": False}
    right_to_left = []
    for action, key in (("off", "btnSleep"), ("on", "btnWake")):
        label = tw[key]
        w = fnt.getlength(label) / SS + BTN_PAD * 2
        right_to_left.append((action, label, x1 - w, x1, enabled[action]))
        x1 -= w + BTN_GAP
    return right_to_left[::-1]


def _draw_base_row(c: _Canvas, y: float, dev: dict, lang: str,
                   hover_btn: tuple[str, str] | None = None,
                   busy: dict | None = None, notice: dict | None = None) -> None:
    """基站行：名称 + 蓝牙地址；右侧「唤醒 / 休眠」按钮 + 状态文字（基站没有电量）。"""
    base = y + 41
    right = c.w - PAD_X
    serial = str(dev.get("serial") or "")
    busy_map = busy or {}
    is_busy = serial in busy_map

    state, state_col = _base_status_text(dev, lang, busy_map, notice)
    stf = _font("semi", 18, lang)
    c.text((right, base), state, stf, state_col, anchor="rs")

    # 唤醒 / 休眠按钮：胶囊形，紧贴状态文字左侧
    bf = _font("semi", BTN_FONT, lang)
    by0 = y + ROW_H / 2 - BTN_H / 2
    buttons = base_row_buttons(lang, dev, state, is_busy)
    for action, label, x0, x1, enabled in buttons:
        if is_busy and busy_map.get(serial) == action:
            fill, tcol = COL_ACCENT, (255, 255, 255)
        elif not enabled:
            fill, tcol = COL_BTN_DISABLED, COL_FAINT
        elif hover_btn == (serial, action):
            fill, tcol = COL_CHIP_HOVER, COL_TEXT
        else:
            fill, tcol = COL_CHIP, COL_CHIP_TEXT
        c.rr((x0, by0, x1, by0 + BTN_H), BTN_H / 2, fill=fill)
        c.text(((x0 + x1) / 2, by0 + BTN_H / 2 + 5.2), label, bf, tcol, anchor="ms")

    raw_name = str(dev.get("model") or "Lighthouse")
    addr = serial
    sf = _font("mono", 13.5, lang)
    aw = c.text_w(addr, sf) if addr else 0.0
    avail = buttons[0][2] - 24 - PAD_X - (aw + 13 if addr else 0)
    size = 21
    while size > 14:
        name_f = _font("semi", size, lang)
        if c.text_w(raw_name, name_f) <= avail:
            break
        size -= 1
    name_f = _font("semi", size, lang)
    name = _fit_text(c, raw_name, name_f, avail)
    c.text((PAD_X, base), name, name_f, COL_TEXT)
    if addr:
        c.text((PAD_X + c.text_w(name, name_f) + 13, base), addr, sf, COL_TEXT3)


def _draw_row(c: _Canvas, y: float, dev: dict, lang: str,
              hover_btn: tuple[str, str] | None = None,
              busy: dict | None = None, notice: dict | None = None) -> None:
    if dev.get("is_base"):
        _draw_base_row(c, y, dev, lang, hover_btn=hover_btn, busy=busy, notice=notice)
        return
    tw = TEXT[lang]
    st = "charging" if dev.get("charging") else (dev.get("status") or "unknown")
    col = STATUS_COL.get(st, STATUS_COL["unknown"])
    pct = dev.get("battery_pct")
    base = y + 41           # 名称 / 序列号基线
    nbase = y + 40          # 数字基线（与右侧「数字 + 电量条」的光学中心对齐）

    # 右：电量数字（DIN 风格等宽数字，右对齐）
    num_col = COL_TEXT if pct is not None else COL_FAINT
    unit_col = COL_TEXT2 if pct is not None else COL_FAINT
    if pct is not None and st == "charging":
        num_col, unit_col = col, col
    elif pct is not None and st == "low":
        num_col, unit_col = col, _mix(col, BG_MID, 0.8)

    nf = _font("num", 36, lang, "Light")
    uf = _font("num", 15, lang, "SemiBold")
    unit = "%" if pct is not None else ""
    uw = c.text_w(unit, uf) if unit else 0.0
    num_s = str(int(pct)) if pct is not None else "--"
    nw = c.text_w(num_s, nf)
    right = c.w - PAD_X
    unit_x = right - uw
    num_x = unit_x - (4 if unit else 0) - nw
    c.text((num_x, nbase), num_s, nf, num_col)
    if unit:
        c.text((unit_x, nbase), unit, uf, unit_col)

    # 状态提示只在这两种情况下出现，平时行内只有 名称 + 序列号 + 数字 + 电量条
    tag, tag_col = "", COL_TEXT2
    if st == "charging":
        tag, tag_col = tw["charging"], col
    elif st == "low":
        tag, tag_col = tw["lowone"], col

    # 左：名称（长就缩字号）+ 序列号 + 状态
    raw_name = str(dev.get("model") or "Unknown")
    serial = str(dev.get("serial") or "")
    sf = _font("mono", 13.5, lang)
    tf = _font("semi", 13.5, lang)
    sw = c.text_w(serial, sf) if serial else 0.0
    tgw = c.text_w(tag, tf) if tag else 0.0
    extra = (sw + 13 if serial else 0) + (tgw + 13 if tag else 0)
    avail = (right - BAR_W - 28) - PAD_X - extra
    size = 21
    while size > 14:
        name_f = _font("semi", size, lang)
        if c.text_w(raw_name, name_f) <= avail:
            break
        size -= 1
    name_f = _font("semi", size, lang)
    name = _fit_text(c, raw_name, name_f, avail)
    c.text((PAD_X, base), name, name_f, COL_TEXT)
    cx = PAD_X + c.text_w(name, name_f)
    if serial:
        cx += 13
        c.text((cx, base), serial, sf, COL_TEXT3)
        cx += sw
    if tag:
        cx += 13
        c.text((cx, base), tag, tf, tag_col)

    # 短胶囊电量条：放在数字正下方、右对齐，156×6，两端正圆
    bar_y = y + 47
    bx = right - BAR_W
    c.rr((bx, bar_y, right, bar_y + BAR_H), BAR_H / 2, fill=COL_TRACK)
    if pct is not None and pct > 0:
        fw = max(BAR_H, BAR_W * float(pct) / 100.0)
        c.rr((bx, bar_y, bx + fw, bar_y + BAR_H), BAR_H / 2, fill=col)


def _draw_empty(c: _Canvas, lang: str, offline: bool, flt: str,
                base_status: str = "ok") -> None:
    tw = TEXT[lang]
    cx = c.w / 2
    cy = LIST_TOP + 38
    c.rr((cx - 34, cy - 17, cx + 24, cy + 17), 8, outline=COL_FAINT, width=2.4)
    c.rr((cx + 28, cy - 7, cx + 35, cy + 7), 3, fill=COL_FAINT)

    if offline:
        m1, sub = tw["offline"], ""
    elif flt == "base":
        if base_status == "scanning":
            m1, sub = tw["baseScanning"], ""
        elif base_status == "error":
            m1, sub = tw["baseUnavailable"], tw["baseUnavailableSub"]
        else:
            m1, sub = tw["emptyBase"], tw["emptyBaseSub"]
    elif flt == "tracker":
        m1, sub = tw["emptyTracker"], tw["emptySub"]
    elif flt == "controller":
        m1, sub = tw["emptyController"], tw["emptySub"]
    elif flt == "hmd":
        m1, sub = tw["emptyHmd"], tw["emptySub"]
    else:
        m1, sub = tw["empty"], tw["emptySub"]

    c.text((cx, cy + 64), m1, _font("semi", 21, lang), COL_TEXT, anchor="ms")
    if sub:
        c.text((cx, cy + 94), sub, _font("reg", 15, lang), COL_TEXT2, anchor="ms")


def _draw_scrollbar(c: _Canvas, total: int, viewport: int, scroll: int) -> None:
    """右侧细滚动条：轨道 + 滑块，表示当前滚动窗口在全部设备里的位置。"""
    if total <= viewport:
        return
    track_top = LIST_TOP
    track_h = viewport * ROW_H
    x0, x1 = PANEL_W - 16, PANEL_W - 8
    c.rr((x0, track_top, x1, track_top + track_h), 4, fill=COL_TRACK)
    thumb_h = max(24.0, track_h * viewport / total)
    max_y = track_top + track_h - thumb_h
    thumb_y = track_top + max_y * (scroll / (total - viewport))
    c.rr((x0, thumb_y, x1, thumb_y + thumb_h), 4, fill=COL_CHIP_TEXT)


def render_panel(devices: list[dict], lang: str = "zh", now: float | None = None,
                 offline: bool = False, filter: str = "all", hover: str | None = None,
                 base_status: str = "ok", hover_btn: tuple[str, str] | None = None,
                 busy: dict | None = None, notice: dict | None = None,
                 scroll: int = 0):
    """把设备列表画成面板 RGBA 图。devices 传全部会报电量的设备（未截断），
    按 filter 筛选后显示一个滚动窗口（最多 MAX_CARDS 台），多出来的在底部提示，
    并画一根右侧滚动条表示当前位置。"""
    tw = TEXT[lang]
    stamp = time.strftime("%H:%M", time.localtime(now if now else time.time()))

    view = filter_devices(devices, filter)
    max_scroll = max(0, len(view) - MAX_CARDS)
    scroll = max(0, min(int(scroll), max_scroll))
    shown = view[scroll:scroll + MAX_CARDS]
    hidden = max(0, len(view) - len(shown))
    low_n = sum(1 for x in devices if x.get("status") == "low" and not x.get("charging"))

    footer = 28 if hidden > 0 else 0
    if shown:
        H = LIST_TOP + len(shown) * ROW_H + 6 + footer
    else:
        H = LIST_TOP + 172 + footer

    c = _Canvas(PANEL_W, H, 28)
    _draw_header(c, devices, lang, stamp, offline, low_n)
    _draw_chips(c, lang, filter, hover)
    if not shown:
        _draw_empty(c, lang, offline, filter, base_status)
    else:
        for i, dev in enumerate(shown):
            _draw_row(c, LIST_TOP + i * ROW_H, dev, lang,
                      hover_btn=hover_btn, busy=busy, notice=notice)
        if hidden > 0:
            c.text((PANEL_W - PAD_X - 20, H - 18), tw["scrollHint"].format(n=hidden),
                   _font("reg", 13, lang), COL_TEXT3, anchor="rs")
            _draw_scrollbar(c, len(view), len(shown), scroll)
    return c.export()


def render_thumb(devices: list[dict], lang: str = "zh"):
    """底栏小图标：蓝色渐变圆角方块 + 电池轮廓，格子里按最低电量填充；
    有设备低于 20% 时整体变红，在底栏上扫一眼就能看见。"""
    from PIL import Image, ImageDraw, ImageOps

    S = 256
    k = 2
    pcts = [int(x["battery_pct"]) for x in devices if x.get("battery_pct") is not None]
    low = any(x.get("status") == "low" and not x.get("charging") for x in devices)
    top, bot = ((255, 104, 98), (226, 52, 58)) if low else ((46, 154, 255), (0, 96, 230))
    ramp = Image.linear_gradient("L").resize((S * k, S * k), Image.BILINEAR)
    img = ImageOps.colorize(ramp, black=top, white=bot).convert("RGB")
    d = ImageDraw.Draw(img)

    white = (255, 255, 255)
    d.rounded_rectangle((50 * k, 84 * k, 188 * k, 172 * k), radius=26 * k,
                        outline=white, width=14 * k)
    d.rounded_rectangle((195 * k, 110 * k, 218 * k, 146 * k), radius=7 * k, fill=white)

    lvl = min(pcts) if pcts else None
    if lvl is not None and lvl > 0:
        inner0, inner1 = 50 + 26, 188 - 26
        w = max(22.0, (inner1 - inner0) * lvl / 100.0)
        d.rounded_rectangle((inner0 * k, 110 * k, (inner0 + w) * k, 146 * k),
                            radius=10 * k, fill=white)
    out = img.resize((S, S), Image.LANCZOS)
    out.putalpha(_round_mask(S, S, 56, 4, 255, inset=6))
    return out


# ---------------------------------------------------------------- 设备筛选 / 排序
def pick_devices(raw: list[dict]) -> list[dict]:
    """只要会上报电量的设备（追踪器 / 手柄 / 头显 / 其他），按 追踪器→手柄→头显 排序。

    不截断：截断放在 render_panel 里按当前分类做，这样「全部」和单类视图的隐藏数量都算得对。
    """
    out = [d for d in raw
           if not d.get("is_base")
           and (d.get("battery_pct") is not None or d.get("provides_battery"))]
    out.sort(key=lambda d: (_SORT_ORDER.get(d.get("class_raw"), 9),
                            str(d.get("serial") or ""), d.get("index", 0)))
    return out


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


def _set_mouse_scale(overlay, handle, w: int, h: int, openvr_mod) -> None:
    """让鼠标事件坐标以面板像素为单位（面板高度会随内容和分类变化，每次推送都要同步）。"""
    try:
        scale = openvr_mod.HmdVector2_t()
        scale.v[0] = float(w)
        scale.v[1] = float(h)
        overlay.setOverlayMouseScale(handle, scale)
    except Exception:
        pass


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
        # 鼠标输入方式：SteamVR 仪表盘的激光指到面板上时，会给我们发 MouseMove / MouseButtonDown
        try:
            overlay.setOverlayInputMethod(main_h, openvr.VROverlayInputMethod_Mouse)
        except Exception as exc:
            log(f"overlay: set mouse input failed: {exc}")
        # 滚动输入：让 SteamVR 把控制器摇杆上下推映射成滚动事件发给我们（VREvent_ScrollDiscrete/Smooth）
        for flag_name, flag_val in (("VROverlayFlags_SendVRDiscreteScrollEvents", FLAG_SEND_SCROLL),
                                    ("VROverlayFlags_SendVRSmoothScrollEvents", FLAG_SEND_SMOOTH)):
            try:
                overlay.setOverlayFlag(main_h, getattr(openvr, flag_name, flag_val), True)
            except Exception as exc:
                log(f"overlay: set {flag_name} failed: {exc}")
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

    state = {"filter": "all", "hover": None, "hover_btn": None,
             "busy": {}, "notice": {}, "devices": [],
             "scroll": 0, "scroll_acc": 0.0}  # 默认显示「全部」，与本体筛选栏一致；scroll 为滚动偏移行数
    lang = read_lang()
    devices: list[dict] = []
    base_status = "scanning"
    offline = False

    # 基站列表：后台线程定时向软件本体要（本体的蓝牙扫描结果），不阻塞面板事件循环
    base_store: dict = {"items": [], "ok": False, "error": None, "ver": 0, "results": []}
    base_ver = 0
    stop_bases = threading.Event()
    wake_bases = threading.Event()
    threading.Thread(target=_base_poller, args=(base_store, stop_bases, wake_bases),
                     name="overlay-bases", daemon=True).start()
    last_sig = None
    last_push = 0.0
    next_refresh = 0.0
    need_draw = True
    fails = 0
    mouse_seen = False
    panel_h = 0  # 当前面板像素高度；OpenVR 鼠标坐标是 GL 空间（左下角原点），命中判定前要用它翻转 Y
    last_scale = None  # 上次设置鼠标缩放的 (w, h)，只在面板尺寸变化时重设，避免频繁调用
    exit_code = 0
    try:
        while True:
            now = time.time()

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

            # 面板上的鼠标事件：悬停高亮 / 点击切换分类
            try:
                mev = openvr.VREvent_t()
                for _ in range(64):
                    res, _ev = overlay.pollNextOverlayEvent(main_h, mev)
                    if not res:
                        break
                    et = int(mev.eventType)
                    if et in (EV_MOUSE_MOVE, EV_MOUSE_DOWN, EV_MOUSE_UP):
                        if not mouse_seen:
                            mouse_seen = True
                            log("overlay: mouse input active")
                        old_flt = state["filter"]
                        # OpenVR 鼠标坐标是 GL 空间：左下角为 (0,0)，Y 轴向上。
                        # 面板是 PIL 画的，左上角为 (0,0)，Y 轴向下 —— 必须翻转 Y 才能命中。
                        mx = float(mev.data.mouse.x)
                        my = (panel_h - float(mev.data.mouse.y)) if panel_h else 0.0
                        if handle_overlay_event(state, et, mx, my,
                                                int(mev.data.mouse.button), lang):
                            need_draw = True
                        if state["filter"] != old_flt:
                            log(f"overlay: filter -> {state['filter']}")
                    elif et in (EV_SCROLL_DISCRETE, EV_SCROLL_SMOOTH):
                        # 控制器摇杆上下推：SteamVR 转成滚动事件；ydelta 正=向上滚
                        ydelta = float(getattr(mev.data.scroll, "ydelta", 0.0))
                        if handle_overlay_event(state, et, lang=lang, ydelta=ydelta):
                            need_draw = True
                    elif et in (EV_OVERLAY_SHOWN, EV_OVERLAY_HIDDEN):
                        if handle_overlay_event(state, et, lang=lang):
                            need_draw = True
            except Exception as exc:
                log(f"overlay: poll overlay events failed: {exc}")

            # 点了基站行的「唤醒 / 休眠」：起线程调本体 API，事件循环不被蓝牙操作卡住
            cmd = state.pop("cmd", None)
            if cmd:
                serial, action = cmd
                state["busy"][serial] = action
                state["notice"].pop(serial, None)
                state["hover_btn"] = None
                need_draw = True
                log(f"overlay: base action {action} -> {serial}")
                threading.Thread(target=_base_action_worker,
                                 args=(serial, action, base_store, wake_bases),
                                 name="overlay-base-action", daemon=True).start()

            # 后台线程回来的结果：清忙碌态；成功先本地改状态（随后扫描确认），失败短暂显示「连接失败」
            while base_store.get("results"):
                res = base_store["results"].pop(0)
                serial = res["serial"]
                state["busy"].pop(serial, None)
                if res["ok"]:
                    state["notice"].pop(serial, None)
                    for item in base_store.get("items") or []:
                        if str(item.get("serial") or "") == serial:
                            item["powered"] = (res["action"] == "on")
                else:
                    state["notice"][serial] = time.time() + NOTICE_SEC
                next_refresh = 0.0
                need_draw = True

            # 基站列表刚刷新过：不等 2 秒周期，立刻同步进面板
            if base_store.get("ver") != base_ver:
                base_ver = base_store.get("ver")
                next_refresh = 0.0

            # 每 REFRESH_SEC 秒拉一次设备与语言（语言跟着本体的设置走，切语言后这里会重绘）
            if now >= next_refresh:
                next_refresh = now + REFRESH_SEC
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
                devices = merge_devices(pick_devices(raw),
                                        list(base_store.get("items") or []))
                state["devices"] = devices
                expired = [s for s, until in state["notice"].items() if until <= now]
                for s in expired:
                    state["notice"].pop(s, None)
                if expired:
                    need_draw = True
                base_err = base_store.get("error")
                base_status = ("ok" if base_store.get("ok") and not base_err
                               else ("error" if base_err else "scanning"))
                new_lang = read_lang()
                if new_lang != lang:
                    lang = new_lang
                    state["hover"] = None
                    state["hover_btn"] = None
                sig = (offline, lang, base_status,
                       tuple((d.get("serial"), d.get("battery_pct"), bool(d.get("charging")),
                              d.get("status"), d.get("model"), d.get("powered"),
                              bool(d.get("error"))) for d in devices))
                if sig != last_sig:
                    last_sig = sig
                    need_draw = True

            # 数据 / 语言 / 分类 / 悬停有变化，或到了心跳时间 → 重绘并上传。
            # 节流：距上次推送不足 PUSH_MIN_SEC 且非心跳时，把 need_draw 留到下一轮，
            # 避免激光在胶囊/按钮边缘抖动导致高频重传（SteamVR 里表现为频闪）。
            if now - last_push >= HEARTBEAT_SEC or (need_draw and now - last_push >= PUSH_MIN_SEC):
                try:
                    panel = render_panel(devices, lang=lang, now=now, offline=offline,
                                         filter=state["filter"], hover=state["hover"],
                                         base_status=base_status,
                                         hover_btn=state["hover_btn"],
                                         busy=state["busy"], notice=state["notice"],
                                         scroll=state.get("scroll", 0))
                    _push_image(overlay, main_h, panel)
                    if (panel.width, panel.height) != last_scale:
                        _set_mouse_scale(overlay, main_h, panel.width, panel.height, openvr)
                        last_scale = (panel.width, panel.height)
                    panel_h = panel.height
                    _push_image(overlay, thumb_h, render_thumb(devices, lang=lang))
                    last_push = now
                    need_draw = False
                except Exception as exc:
                    log(f"overlay: push failed: {exc}")
                    break
            time.sleep(0.04)
    except SystemExit as exc:
        exit_code = int(exc.code or 0)
    except Exception as exc:
        log(f"overlay: loop crashed: {exc}")
        exit_code = 1
    finally:
        stop_bases.set()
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
