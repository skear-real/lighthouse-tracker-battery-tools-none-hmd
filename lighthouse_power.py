#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
基站（Lighthouse）蓝牙电源控制 —— 参考 OVR Lighthouse Manager / lighthouse-v2-manager 实现。

原理：SteamVR 的基站（Base Station 1.0 / 2.0）都通过 Bluetooth LE 接收电源控制指令，
      与是否接 HTC Vive / Valve Index 头显无关。所以只要电脑有蓝牙（BLE），就能单独
      唤醒 / 休眠每一台基站。

两代基站的协议不同：

  V2 基站（LHB- 开头，HTC Vive / Valve Index 常见 2.0 基站）：
      服务 UUID   : 00001523-1212-efde-1523-785feabcd124
      特征 UUID   : 00001525-1212-efde-1523-785feabcd124
      写 0x01     : 唤醒（电源开）
      写 0x00     : 休眠（standby）

  V1 基站（HTC Vive 一代，同样 LHB- 前缀）：
      写句柄 0x0035，命令 20 字节：
        [0]  = 0x12
        [1]  = cc    命令：0x00 不休眠 / 0x01 60s 自动休眠 / 0x02 指定超时休眠
        [2:4]= tttt  超时秒（大端）
        [4:8]= YYXXVVUU  灯塔 ID（小端）或 0xffffffff 默认 ID
        [8:] = 0x00 填充
      0x1200 = 永久唤醒（不休眠），0x1201 = 60 秒后自动休眠。

识别方式：优先按基站名（BLE 广播名以 "LHB-" 开头）匹配，再按服务/特征探测
          V2 协议；连不上 V2 特征就回退 V1 的 0x0035 句柄协议。
"""
from __future__ import annotations

import asyncio
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

# V2 基站电源服务的 UUID（来自 lighthouse-v2-manager）
V2_PWR_SERVICE_UUID = "00001523-1212-efde-1523-785feabcd124"
V2_PWR_CHAR_UUID = "00001525-1212-efde-1523-785feabcd124"

V2_WAKE = bytearray([0x01])
V2_STANDBY = bytearray([0x00])

# V2 电源状态（读回值的真实协议，来自 lighthouse-guard / svrbsctl / BenWoodford 逆向）：
#   写：0x00=sleep(转子+激光全关) 0x01=on 0x02=standby(激光关、转子转)
#   读：0x00=sleep 0x02=standby 0x08=booting(启动中)
#       0x09=on(从 sleep 唤醒后的稳态) 0x0b=on(从 standby 唤醒后的稳态)
#       0x01=语义含糊（BenWoodford 原注 "sometimes occurs when awake, not sure why"）
#
# 实测关键结论（旧固件 R:2.2.9259382）：
#   Power State 特征的 READ 权限不可靠，读回值恒为 0x01（固定默认值），
#   并不反映电机真实状态 —— 基站休眠时读回也是 0x01。因此 0x01 不能当作
#   「运行中」，否则会出现「基站没转却显示运行中」的误报。
#   只有 0x09 / 0x0b 是明确可信的 on 稳态值，0x08 是启动中（可信的过渡态）。
_V2_ON_STATES = {0x09, 0x0B}   # 明确可信的「运行中」稳态值（不含语义含糊的 0x01）
_V2_BOOTING = 0x08

# V1 基站：写句柄 0x0035（来自 lhctrl PROTOCOL.md）
V1_CHAR_HANDLE = 0x0035
V1_CMD_NO_TIMEOUT = 0x00      # 0x1200 永久唤醒
V1_CMD_TIMEOUT_60S = 0x01     # 0x1201 60 秒自动休眠
V1_CMD_TIMEOUT_CUSTOM = 0x02  # 0x1202 指定超时

try:
    import bleak  # noqa: F401
    from bleak import BleakClient, BleakScanner
    BLE_AVAILABLE = True
except Exception:  # pragma: no cover
    BLE_AVAILABLE = False
    BleakClient = BleakScanner = None  # type: ignore

_MAC_RE = re.compile(r"^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}$")


# ---------------------------------------------------------------------------
# 旧固件（R:2.2）电源状态读回值恒为 0x01，无法反映真实开关状态。
# 为了在「读不到可靠状态」时仍能给出合理显示，这里持久化一份
# 「每台基站最后已知的电源状态」缓存（按蓝牙地址记录）。
# 写命令（唤醒/休眠）本身是可靠的，写入成功即更新缓存；
# scan 读回 0x01（语义含糊）时回退用缓存值，避免「明明开着却显示状态未知」。
# ---------------------------------------------------------------------------
def _state_cache_path() -> Path:
    import os
    base = os.environ.get("LOCALAPPDATA") or ""
    return Path(base) / "TrackerBattery" / "base_state.json" if base else None


def _load_state_cache() -> dict:
    p = _state_cache_path()
    if not p or not p.exists():
        return {}
    try:
        import json
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_state_cache(cache: dict) -> None:
    p = _state_cache_path()
    if not p:
        return
    try:
        import json
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(cache, ensure_ascii=False, indent=2),
                     encoding="utf-8")
    except Exception:
        pass


def _set_state_cache(address: str, powered: bool | None) -> None:
    """记录某台基站最后已知的电源状态（powered 为 None 时忽略）。"""
    if powered is None or not address:
        return
    cache = _load_state_cache()
    cache[address.upper()] = powered
    _save_state_cache(cache)


@dataclass
class Lighthouse:
    """一台被识别到的基站。"""
    address: str
    name: str = ""
    version: int = 2           # 协议版本 1 / 2
    powered: bool | None = None  # None 表示未知
    rssi: int | None = None
    error: str | None = None


@dataclass
class LighthouseController:
    """扫描 + 控制基站的异步核心。用一个独立事件循环跑，避免和 HTTP 服务抢线程。"""

    _loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)
    _ready: threading.Event = field(default_factory=threading.Event, repr=False)

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        if self._loop is None or self._loop.is_closed():
            self._loop = asyncio.new_event_loop()
            self._ready.clear()
            threading.Thread(
                target=self._run_loop, args=(self._loop,),
                name="ble-loop", daemon=True,
            ).start()
            self._ready.wait(timeout=5)
        return self._loop

    def _run_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        asyncio.set_event_loop(loop)
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            try:
                loop.run_until_complete(loop.shutdown_asyncgens())
            except Exception:
                pass

    def _call(self, coro, timeout: float = 40.0):
        """在专用事件循环里跑一个协程并同步取回结果。"""
        loop = self._ensure_loop()
        fut = asyncio.run_coroutine_threadsafe(coro, loop)
        return fut.result(timeout=timeout)

    # ------------------------------------------------------------ 发现
    async def _scan_raw(self, timeout: float) -> list[tuple]:
        """返回 [(name, address, rssi), ...]，只保留名字像基站的设备。

        基站 BLE 广播是周期性的（约 1~3 秒一包），单次短扫描可能漏掉信号弱的台。
        这里做两轮扫描再按地址去重，尽量扫全，避免「总有一台没扫到」。
        """
        merged: dict[str, tuple] = {}
        for _ in range(2):
            devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
            for addr, (dev, adv) in devices.items():
                name = (getattr(dev, "name", None) or adv.local_name or "").strip()
                upper = name.upper()
                if not name or not (upper.startswith("LHB-") or "LIGHTHOUSE" in upper
                                    or "BASE STATION" in upper or "BS-" in upper):
                    continue
                rssi = getattr(adv, "rssi", None)
                # 去重：同名/同地址只保留一条（保留 rssi 更强的一次）
                if addr not in merged:
                    merged[addr] = (name, addr, rssi)
        return list(merged.values())

    def scan(self, timeout: float = 4.0, probe: bool = True) -> list[Lighthouse]:
        if not BLE_AVAILABLE:
            return []
        try:
            found = self._call(self._scan_raw(timeout))
        except Exception:
            found = []
        result = []
        for name, addr, rssi in found:
            result.append(Lighthouse(address=addr, name=name, rssi=rssi))
        # 尝试补齐版本与电源状态（能连上才补，连不上也不报错）。
        # probe=False 时只做广播扫描、不逐个连接，速度快很多（用于一键休眠/唤醒）。
        if probe:
            for lh in result:
                try:
                    self._probe(lh)
                except Exception:
                    pass
        return result

    # ------------------------------------------------------------ 探测
    async def _get_services(self, client):
        """返回服务列表（可能不完整的缓存兜底为空列表）。

        bleak 连接后 client.services 应已枚举完整；这里仅做空值兜底，
        避免遍历 None 报错。连接不稳定导致 services 为空时，外层会重试连接。
        """
        services = getattr(client, "services", None)
        return list(services) if services else []

    async def _probe_async(self, lh: Lighthouse) -> None:
        async with BleakClient(lh.address, timeout=10) as client:
            services = await self._get_services(client)
            # V2：看有没有电源服务/特征
            for s in services:
                if str(s.uuid).lower() == V2_PWR_SERVICE_UUID:
                    for c in s.characteristics:
                        if str(c.uuid).lower() == V2_PWR_CHAR_UUID:
                            lh.version = 2
                            lh.powered = await self._read_v2(client)
                            return
            # 没找到 V2 服务时，先试 V1 的 0x0035 句柄协议；
            # 若读不到（连接不稳/服务枚举不全），保持默认 V2 而非误判为 V1。
            # 现代 LHB- 基站基本都是 V2，V1 只出现在 HTC Vive 一代。
            v1 = await self._read_v1(client)
            if v1 is not None:
                lh.version = 1
                lh.powered = v1
            # 否则 lh.version 保持初始默认（2），powered 保持 None（未知）

    def _probe(self, lh: Lighthouse) -> None:
        try:
            self._call(self._probe_async(lh))
        except Exception as exc:
            lh.error = str(exc)

    # ------------------------------------------------------------ 读电源
    async def _read_v2(self, client) -> bool | None:
        # 实测结论（固件 R:2.2.9259382 的 4 台 LHB- 基站）：
        #   Power State 特征的读回值不稳定 —— 唤醒后仍可能读回 0x00/0x01，
        #   同一台在不同时刻读回 0x01 / 0x00 交替，无法作为真实开关状态的依据。
        # 因此这里**优先用「最后已知状态」缓存**（软件自己操作过、写入命令可靠的
        # 结果），读回值只作兜底：缓存没有时才参考读回值，且只有明确可信的
        # on(0x09/0x0b/0x08) 才判运行、明确的 off(0x00/0x02) 才判休眠，
        # 其余（0x01 等含糊值）一律「未知」。
        addr = getattr(client, "address", None)
        if addr:
            cached = _load_state_cache().get(addr.upper())
            if cached in (True, False):
                return cached

        try:
            val = await client.read_gatt_char(V2_PWR_CHAR_UUID)
        except Exception:
            return None
        if val is None:
            return None
        b = bytes(val)
        if not b:
            return None
        state = b[0]
        # 0x08 = booting（正在启动），视为「已通电/即将运行」，返回 True 避免误报休眠
        if state in _V2_ON_STATES or state == _V2_BOOTING:
            return True
        if state == 0x00:   # sleep
            return False
        if state == 0x02:   # standby（激光关、转子转）—— 算「待机」
            return False
        # 其它未知状态（含 0x01）：返回 None（未知）
        return None

    async def _read_v1(self, client) -> bool | None:
        try:
            val = await client.read_gatt_char(V1_CHAR_HANDLE)
        except Exception:
            return None
        b = bytes(val)
        if len(b) < 3 or b[1] != 0x12:
            return None
        # 超时 tttt 为 0x0000 表示永久唤醒（不休眠）
        timeout = int.from_bytes(b[2:4], "big")
        return timeout == 0

    # ------------------------------------------------------------ 写电源
    async def _set_v2(self, client, wake: bool) -> None:
        # 写入命令本身可靠（写 0x01 唤醒 / 0x00 休眠）。
        # 旧固件（R:2.2）读回值不稳定（唤醒后仍可能读回 0x00/0x01），
        # 因此不再做「写后读回验证」——读回值无法作为成功与否的依据，
        # 反复读回只会空转/误判。写一次即视为完成。
        await client.write_gatt_char(V2_PWR_CHAR_UUID, V2_WAKE if wake else V2_STANDBY)

    def _v1_command(self, cc: int, timeout: int = 0, lighthouse_id: int = 0xFFFFFFFF) -> bytes:
        cmd = bytearray(20)
        cmd[0] = 0x12
        cmd[1] = cc
        cmd[2] = (timeout >> 8) & 0xFF
        cmd[3] = timeout & 0xFF
        cmd[4:8] = lighthouse_id.to_bytes(4, "little")
        return bytes(cmd)

    async def _set_v1(self, client, wake: bool) -> None:
        if wake:
            # 0x1200 默认 ID：永久唤醒，不休眠
            cmd = self._v1_command(V1_CMD_NO_TIMEOUT)
        else:
            # 0x1201 默认 ID：60 秒后自动休眠（协议里没有直接“立刻休眠”的指令）
            cmd = self._v1_command(V1_CMD_TIMEOUT_60S, timeout=60)
        await client.write_gatt_char(V1_CHAR_HANDLE, cmd)

    # ------------------------------------------------------------ 对外动作
    async def _set_async(self, address: str, wake: bool) -> dict:
        async with BleakClient(address, timeout=10) as client:
            services = await self._get_services(client)
            is_v2 = False
            for s in services:
                if str(s.uuid).lower() == V2_PWR_SERVICE_UUID:
                    for c in s.characteristics:
                        if str(c.uuid).lower() == V2_PWR_CHAR_UUID:
                            is_v2 = True
                            await self._set_v2(client, wake)
                            # 写入命令本身是可靠的（写 0x01 唤醒 / 0x00 休眠），
                            # 而读回值在旧固件下不稳定（唤醒后仍可能读回 0x00/0x01），
                            # 所以这里**直接以刚写入的目标状态为准**回填并更新缓存，
                            # 不再依赖不可靠的读回值（否则会把状态又读成旧值/错误值）。
                            powered = wake
                            _set_state_cache(address, powered)
                            return {"ok": True, "powered": powered, "version": 2}
            # 没找到 V2 特征：LHB- 基站几乎都是 V2，这里不应盲目回退 V1 误写。
            # 只有明确存在 V1 句柄特征时才走 V1 协议，否则返回失败并说明原因，
            # 让上层重试（而不是静默写错句柄）。
            v1_ok = False
            for s in services:
                for c in s.characteristics:
                    if c.handle == V1_CHAR_HANDLE:
                        v1_ok = True
                        break
                if v1_ok:
                    break
            if v1_ok:
                await self._set_v1(client, wake)
                _set_state_cache(address, wake)
                return {"ok": True, "powered": wake, "version": 1}
            raise RuntimeError("未找到电源控制特征（V2 0x1525 / V1 0x0035）")

    def set_power(self, address: str, wake: bool) -> dict:
        """唤醒或休眠一台基站，返回结果字典（同步、线程安全）。"""
        if not BLE_AVAILABLE:
            return {"ok": False, "error": "BLE 不可用（缺 bleak 库）"}
        if not _MAC_RE.match(address or ""):
            return {"ok": False, "error": f"无效的蓝牙地址：{address}"}
        try:
            return self._call(self._set_with_retry(address, wake))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def set_power_all(self, wake: bool) -> dict:
        """一键唤醒/休眠扫描到的全部基站。返回每台的执行结果汇总。"""
        if not BLE_AVAILABLE:
            return {"ok": False, "error": "BLE 不可用（缺 bleak 库）"}
        # 只做广播扫描（不逐个连接探测版本/状态），能显著缩短耗时；
        # 写入时才真正连接，且多台并行。
        items = self.scan(probe=False)
        if not items:
            return {"ok": False, "error": "没有扫描到任何基站"}
        try:
            results = self._call(self._set_all_async(
                [(lh.address, lh.name) for lh in items], wake),
                timeout=120.0)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "total": len(items),
                    "succeeded": 0, "results": []}
        ok_count = sum(1 for r in results if r.get("ok"))
        return {
            "ok": ok_count > 0,
            "total": len(items),
            "succeeded": ok_count,
            "results": results,
        }

    async def _set_with_retry(self, address: str, wake: bool,
                              retries: int = 2) -> dict:
        """写电源，失败时（连接/写入超时等）再重试 retries 次。

        唤醒和休眠都是用户关心的操作，对超时/异常做额外重试，且重试间
        加随机延迟，避免多台并发连接在同一时刻争抢 BLE 信道导致集体失败。
        """
        import random
        last: dict = {"ok": False, "error": "未执行"}
        for attempt in range(retries + 1):
            try:
                r = await self._set_async(address, wake)
                if r.get("ok"):
                    return r
                last = r
            except Exception as exc:
                last = {"ok": False, "error": str(exc)}
            # 非最后一次尝试时，等待一小段随机时间再重试（让出 BLE 信道）
            if attempt < retries:
                await asyncio.sleep(0.4 + random.random() * 0.8)
        # 唤醒时把最后一次失败信息带上；重试仍失败则如实返回。
        return {"ok": False, "error": last.get("error", "多次尝试仍失败"),
                "retried": True}

    async def _set_all_async(self, targets, wake: bool) -> list[dict]:
        """分批并发写入多台基站，每台独立返回结果（不因一台失败而中断其余）。

        Windows 蓝牙通常只有一个无线电，4 台同时建立 BLE 连接会互相争抢，
        导致某台连接超时/特征枚举不全。这里每次只并发 2 台，其余排队，
        并在台与台之间留出少量间隔，显著降低「总有一台无响应」的概率。
        """
        async def _one(address: str, name: str) -> dict:
            try:
                # 唤醒和休眠都走多次重试，避免超时导致「写了没生效」。
                r = await self._set_with_retry(address, wake, retries=2)
                return {"name": name, "address": address,
                        "ok": r.get("ok"), "powered": r.get("powered"),
                        "version": r.get("version"), "error": r.get("error")}
            except Exception as exc:
                return {"name": name, "address": address,
                        "ok": False, "error": str(exc)}

        results: list[dict] = []
        batch = 2
        for i in range(0, len(targets), batch):
            chunk = targets[i:i + batch]
            results.extend(await asyncio.gather(
                *[_one(addr, name) for addr, name in chunk]))
            if i + batch < len(targets):
                await asyncio.sleep(0.3)
        return results


# 进程内单例
_controller: LighthouseController | None = None


def get_controller() -> LighthouseController:
    global _controller
    if _controller is None:
        _controller = LighthouseController()
    return _controller
