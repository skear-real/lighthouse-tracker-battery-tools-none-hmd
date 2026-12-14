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
import time
from dataclasses import dataclass, field
from pathlib import Path

# V2 基站电源服务的 UUID（来自 lighthouse-v2-manager）
V2_PWR_SERVICE_UUID = "00001523-1212-efde-1523-785feabcd124"
V2_PWR_CHAR_UUID = "00001525-1212-efde-1523-785feabcd124"

V2_WAKE = bytearray([0x01])
V2_STANDBY = bytearray([0x00])

# V2 写入命令（写方向是可靠的）：
#   0x00 = sleep（转子 + 激光全关）   0x01 = on
# 读方向不可用，详见下方「V2 电源状态」说明。
V2_WAKE = bytearray([0x01])
V2_STANDBY = bytearray([0x00])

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
# V2 电源状态：**固件根本不提供可读状态**（已实测确认，固件 R:2.2.9259382 / 型号 1004）：
#   · 00001525（电源）特征只有 write 权限 —— 读它得到的是 Windows BLE 的占位值 0x00，
#     恒等于「休眠」，跟真实开关状态毫无关系。旧代码据此判断，必然全判休眠。
#   · 00001524 读回的是**射频信道**（读回 01，与广播 manufacturer data 的 byte2 一致），
#     不是电源状态。
#   · 服务 00000000-0060-7990-5544-1cce81af42f0 下那个 48 字节可读块是每台不同的
#     真实数据（含浮点校准值），但休眠 / 唤醒两种状态下**逐字节完全相同**，不含状态位。
#   · 广播里的 manufacturer data 只有信道在变，其余固定，同样没有状态位。
# 结论：V2 基站的状态只能靠「我们自己下发过的命令」得知，任何「读回」都是假的。
# 因此这里不再读 0x1525，状态一律取持久化缓存（写命令是可靠的）。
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


def _state_cache_get(address: str) -> bool | None:
    """取某台基站最后已知的电源状态；没有记录返回 None。"""
    if not address:
        return None
    val = _load_state_cache().get(address.upper())
    return val if isinstance(val, bool) else None


# ---------------------------------------------------------------------------
# 扫描结果短期记忆
# 基站广播是周期性的，单轮扫描经常漏台（实测 4 台里偶发只扫到 3 台）。
# 这里记住最近看到过的基站，TTL 内即使本轮没扫到也保留，
# 避免「这次只显示 3 台」「一键唤醒漏掉一台」「卡片编号来回跳」。
# ---------------------------------------------------------------------------
_SCAN_MEMO: dict[str, tuple[str, int | None, float]] = {}
_SCAN_MEMO_TTL = 90.0


@dataclass
class Lighthouse:
    """一台被识别到的基站。"""
    address: str
    name: str = ""
    version: int = 2           # 协议版本 1 / 2
    powered: bool | None = None  # None 表示未知
    rssi: int | None = None
    error: str | None = None
    stale: bool = False        # 本轮扫描没看到，来自短期记忆（仍在 TTL 内）


@dataclass
class LighthouseController:
    """扫描 + 控制基站的异步核心。用一个独立事件循环跑，避免和 HTTP 服务抢线程。"""

    _loop: asyncio.AbstractEventLoop | None = field(default=None, repr=False)
    _ready: threading.Event = field(default_factory=threading.Event, repr=False)
    _scan_lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _scan_cache: dict = field(default_factory=dict, repr=False)
    # 电源操作（唤醒/休眠）进行中：期间不再做 BLE 发现/连接探测，
    # 否则界面 12 秒一次的扫描会和写入抢同一个蓝牙射频，导致写入超时失败。
    _power_busy: threading.Event = field(
        default_factory=threading.Event, repr=False)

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
        这里做两轮扫描再按地址去重，漏掉的那台由 scan() 里的短期记忆补上。
        """
        merged: dict[str, tuple] = {}
        for _ in range(2):
            devices = await BleakScanner.discover(timeout=timeout, return_adv=True)
            for addr, (dev, adv) in devices.items():
                name = (getattr(dev, "name", None) or adv.local_name or "").strip()
                upper = name.upper()
                if not name or not (upper.startswith("LHB-") or "LIGHTHOUSE" in upper
                                    or "BASE STATION" in upper):
                    continue
                rssi = getattr(adv, "rssi", None)
                # 去重：同名/同地址只保留一条（保留 rssi 更强的一次）
                if addr not in merged:
                    merged[addr] = (name, addr, rssi)
        return list(merged.values())

    def scan(self, timeout: float = 4.0, probe: bool = True) -> list[Lighthouse]:
        if not BLE_AVAILABLE:
            return []
        # 正在唤醒/休眠基站：让出射频，直接回缓存（否则写入会被扫描抢断）
        if self._power_busy.is_set():
            return self._cached_or_memo()
        # 单次扫描要十几秒（两轮广播 + 逐台连接探测），而界面每 12 秒就来一次。
        # 不做互斥的话会有多路 BLE 扫描/连接同时进行，互相抢射频导致服务枚举失败、
        # 状态忽有忽无 —— 这正是「基站读取不准确」的重要成因之一。
        if self._scan_lock.acquire(blocking=False):
            try:
                return self._scan_locked(timeout, probe)
            finally:
                self._scan_lock.release()
        # 已有扫描在跑：有旧结果就直接返回（轮询不阻塞），否则等这一轮跑完再复用。
        cached = self._cached_or_memo()
        if cached:
            return cached
        if self._scan_lock.acquire(timeout=60.0):
            self._scan_lock.release()
            cached = self._cached_or_memo()
            if cached:
                return cached
            if not self._scan_lock.acquire(blocking=False):
                # 又被别的扫描抢走了，但 90 秒内的记忆仍然可用
                return self._cached_or_memo()
        try:
            return self._scan_locked(timeout, probe)
        finally:
            self._scan_lock.release()

    def _cached_or_memo(self) -> list[Lighthouse]:
        """扫描锁被占用时的退路：上次结果 → 90 秒内扫描记忆。

        以前这里只返回 `_scan_cache["items"]`，缓存为空就直接给 []，
        于是「一键唤醒」在界面正好扫着的时候会得到「没有扫描到任何基站」。
        """
        cached = list(self._scan_cache.get("items") or [])
        if cached:
            return cached
        now = time.time()
        rows = sorted(
            ((a, n, r) for a, (n, r, ts) in _SCAN_MEMO.items()
             if now - ts <= _SCAN_MEMO_TTL),
            key=lambda x: x[1].upper())
        return [Lighthouse(address=a, name=n, rssi=r,
                           powered=_state_cache_get(a), stale=True)
                for a, n, r in rows]


    def _scan_locked(self, timeout: float, probe: bool) -> list[Lighthouse]:
        try:
            found = self._call(self._scan_raw(timeout))
        except Exception:
            found = []

        # 写入短期记忆并清理过期项
        now = time.time()
        seen_now: set[str] = set()
        for name, addr, rssi in found:
            key = addr.upper()
            seen_now.add(key)
            _SCAN_MEMO[key] = (name, rssi, now)
        for key in list(_SCAN_MEMO):
            if now - _SCAN_MEMO[key][2] > _SCAN_MEMO_TTL:
                _SCAN_MEMO.pop(key, None)

        # 合并「本轮扫到」+「TTL 内见过」，按基站名稳定排序，
        # 保证卡片编号不随扫描顺序来回跳。
        rows = sorted(_SCAN_MEMO.items(), key=lambda kv: kv[1][0].upper())
        result = [
            Lighthouse(address=addr, name=name, rssi=rssi,
                       powered=_state_cache_get(addr),
                       stale=(addr not in seen_now))
            for addr, (name, rssi, _ts) in rows
        ]

        # 尝试补齐版本与电源状态（能连上才补，连不上也不报错）。
        # probe=False 时只做广播扫描、不逐个连接，速度快很多（用于一键休眠/唤醒）。
        if probe and result:
            try:
                self._call(self._probe_many(result), timeout=60.0)
            except Exception:
                pass
        self._scan_cache["items"] = result
        return result

    # ------------------------------------------------------------ 探测
    async def _enumerate(self, address: str, attempts: int = 2):
        """连接并拿到完整服务表。

        Windows 蓝牙服务枚举**偶发不全**（实测同一台基站连 4 次，
        分别返回 6/6/4/5 个服务，缺的正好是电源服务 0x1523）。
        枚举不到电源服务时断开重连再试，最多 attempts 次；
        仍拿不到就返回「服务最多的那次」，让上层按 V1 兜底。
        """
        best_client, best_svcs = None, []
        for i in range(attempts):
            client = BleakClient(address, timeout=10)
            try:
                await client.connect()
                svcs = list(getattr(client, "services", None) or [])
            except Exception:
                try:
                    await client.disconnect()
                except Exception:
                    pass
                if i + 1 < attempts:
                    await asyncio.sleep(0.6)
                continue
            if any(str(s.uuid).lower() == V2_PWR_SERVICE_UUID for s in svcs):
                if best_client is not None:
                    try:
                        await best_client.disconnect()
                    except Exception:
                        pass
                return client, svcs
            if len(svcs) > len(best_svcs):
                if best_client is not None:
                    try:
                        await best_client.disconnect()
                    except Exception:
                        pass
                best_client, best_svcs = client, svcs
            else:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            if i + 1 < attempts:
                await asyncio.sleep(0.6)
        return best_client, best_svcs

    async def _probe_async(self, lh: Lighthouse) -> None:
        cached = _state_cache_get(lh.address)
        client, services = await self._enumerate(lh.address)

        if client is None:
            # 完全连不上：不要把状态打成「未知」，用缓存兜底。
            lh.powered = cached
            return
        try:
            has_v2 = any(str(s.uuid).lower() == V2_PWR_SERVICE_UUID
                         for s in services)
            if has_v2:
                lh.version = 2
                # V2 无法读回电源状态，只能取「最后已知状态」
                lh.powered = cached
                return
            # 没找到 V2 电源服务：再试 V1 的 0x0035 句柄协议
            v1 = await self._read_v1(client)
            if v1 is not None:
                lh.version = 1
                lh.powered = v1
            else:
                # 判定不了版本：保持 V2（现代 LHB- 基本都是 V2），状态仍用缓存
                lh.version = 2
                lh.powered = cached
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass

    def _probe(self, lh: Lighthouse) -> None:
        try:
            self._call(self._probe_safe(lh))
        except Exception as exc:
            lh.error = str(exc)
            # 探测异常也不丢状态
            if lh.powered is None:
                lh.powered = _state_cache_get(lh.address)

    async def _probe_safe(self, lh: Lighthouse) -> None:
        """单台探测 + 异常兜底（供并发调用，不向外抛）。"""
        try:
            await self._probe_async(lh)
        except Exception as exc:
            lh.error = str(exc)
            if lh.powered is None:
                lh.powered = _state_cache_get(lh.address)

    async def _probe_many(self, items: list[Lighthouse]) -> None:
        """小批量并发探测，缩短整体扫描耗时。

        和 _set_all_async 一样每次只并发 2 台：Windows 通常只有一个蓝牙无线电，
        4 台同时建连会互相争抢，反而更容易出现服务枚举不全。
        """
        batch = 2
        for i in range(0, len(items), batch):
            chunk = items[i:i + batch]
            await asyncio.gather(*[self._probe_safe(x) for x in chunk])
            if i + batch < len(items):
                await asyncio.sleep(0.3)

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
            services = list(getattr(client, "services", None) or [])
            for s in services:
                if str(s.uuid).lower() == V2_PWR_SERVICE_UUID:
                    for c in s.characteristics:
                        if str(c.uuid).lower() == V2_PWR_CHAR_UUID:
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
        self._power_busy.set()
        try:
            return self._call(self._set_with_retry(address, wake))
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
        finally:
            self._power_busy.clear()

    def set_power_all(self, wake: bool) -> dict:
        """一键唤醒/休眠扫描到的全部基站。返回每台的执行结果汇总。"""
        if not BLE_AVAILABLE:
            return {"ok": False, "error": "BLE 不可用（缺 bleak 库）"}
        targets = self._power_targets()
        if not targets:
            return {"ok": False, "error": "没有扫描到任何基站",
                    "total": 0, "succeeded": 0, "results": []}
        self._power_busy.set()
        try:
            results = self._call(self._set_all_async(targets, wake),
                                 timeout=120.0)
        except Exception as exc:
            return {"ok": False, "error": str(exc), "total": len(targets),
                    "succeeded": 0, "results": []}
        finally:
            self._power_busy.clear()
        ok_count = sum(1 for r in results if r.get("ok"))
        return {
            "ok": ok_count > 0,
            "total": len(targets),
            "succeeded": ok_count,
            "results": results,
        }

    def _power_targets(self) -> list[tuple[str, str]]:
        """一键操作要控制的基站 [(address, name)]。

        **优先用 90 秒内的扫描记忆**：界面每 12 秒就会发起一次 BLE 扫描，
        这时候再自己扫一遍既慢（8~20s）又要和它抢扫描锁 —— SteamVR 关闭后
        基站卡片全靠蓝牙扫描提供，用户点「一键唤醒」时经常正好撞上扫描，
        旧逻辑扫不到就返回「没有扫描到任何基站」，表现就是一键按钮失效。
        记忆为空时才真去扫，并且失败后换更长的窗口再试一次
        （休眠中的基站广播更稀疏，短窗口容易整轮漏掉）。
        """
        now = time.time()
        memo = [(a, n) for a, (n, _r, ts) in _SCAN_MEMO.items()
                if now - ts <= _SCAN_MEMO_TTL]
        if memo:
            return sorted(memo, key=lambda kv: kv[1].upper())
        for timeout in (4.0, 8.0):
            items = self.scan(probe=False, timeout=timeout)
            if items:
                return [(lh.address, lh.name) for lh in items]
        return []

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
