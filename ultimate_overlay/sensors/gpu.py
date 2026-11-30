"""GPU load, memory and temperature.

Two sources are merged:
- Windows performance counters ("GPU Engine", "GPU Adapter Memory") – vendor neutral, work for NVIDIA, AMD and
  Intel without any vendor library, but have no temperature;
- NVML for NVIDIA cards – adds temperature, power draw and fan speed.
Adapter names and memory sizes come from HKLM\\SOFTWARE\\Microsoft\\DirectX (keyed by adapter LUID).
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

VENDOR_MICROSOFT, VENDOR_NVIDIA, VENDOR_AMD, VENDOR_INTEL = 0x1414, 0x10DE, 0x1002, 0x8086
VENDORS = {VENDOR_NVIDIA: "NVIDIA", VENDOR_AMD: "AMD", VENDOR_INTEL: "Intel"}


def luid_of(instance: str) -> int | None:
    """'pid_1_luid_0x00000000_0x000153E8_phys_0_eng_0_engtype_3D' -> 0x153E8."""
    low = instance.lower()
    i = low.find("luid_0x")
    if i < 0:
        return None
    parts = low[i + 5:].split("_")
    try:
        return (int(parts[0], 16) << 32) | int(parts[1], 16)
    except (IndexError, ValueError):
        return None


def aggregate_utilization(samples: dict[str, float]) -> dict[int, float]:
    """Per adapter: the busiest engine type (sum over processes), like Task Manager's headline number."""
    per: dict[int, dict[str, float]] = {}
    for name, value in samples.items():
        luid = luid_of(name)
        if luid is None:
            continue
        low = name.lower()
        eng = low.split("engtype_")[-1] if "engtype_" in low else "?"
        key = low.split("_eng_")[-1].split("_engtype_")[0] + ":" + eng  # engine index + type
        per.setdefault(luid, {})
        per[luid][key] = per[luid].get(key, 0.0) + float(value)
    return {luid: round(min(100.0, max(e.values(), default=0.0)), 1) for luid, e in per.items()}


def aggregate_memory(samples: dict[str, float]) -> dict[int, int]:
    out: dict[int, int] = {}
    for name, value in samples.items():
        luid = luid_of(name)
        if luid is not None:
            out[luid] = out.get(luid, 0) + int(value)
    return out


def read_adapters() -> dict[int, dict]:  # pragma: no cover - registry
    """LUID -> {name, vendor, total_mb}; software adapters are left out."""
    import winreg

    out: dict[int, dict] = {}
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\DirectX")
    except OSError:
        return out
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(root, i)
        except OSError:
            break
        i += 1
        try:
            with winreg.OpenKey(root, sub) as k:
                name = winreg.QueryValueEx(k, "Description")[0]
                luid = int(winreg.QueryValueEx(k, "AdapterLuid")[0])
                vendor = int(winreg.QueryValueEx(k, "VendorId")[0])
                try:
                    total = int(winreg.QueryValueEx(k, "DedicatedVideoMemory")[0])
                except OSError:
                    total = 0
        except OSError:
            continue
        if vendor != VENDOR_MICROSOFT:
            out[luid] = {"name": str(name), "vendor": vendor, "total_mb": total // 2**20}
    return out


def merge(adapters: dict[int, dict], util: dict[int, float], mem: dict[int, int], nvidia: list[dict]) -> list[dict]:
    """One row per physical adapter. NVML rows replace the counter values for NVIDIA cards (matched by order)."""
    rows: list[dict] = []
    nv = list(nvidia)
    for luid, a in sorted(adapters.items(), key=lambda kv: -kv[1]["total_mb"]):
        row = {"name": a["name"], "vendor": VENDORS.get(a["vendor"], ""), "percent": util.get(luid),
               "mem_used_mb": (mem[luid] // 2**20) if luid in mem else None, "mem_total_mb": a["total_mb"] or None,
               "temp_c": None, "power_w": None, "fan_percent": None}
        if a["vendor"] == VENDOR_NVIDIA and nv:
            match = next((n for n in nv if n["name"] == a["name"]), nv[0])
            nv.remove(match)
            row.update({k: v for k, v in match.items() if v is not None})
        rows.append(row)
    for n in nv:  # NVIDIA card that the registry did not list
        rows.append({"vendor": "NVIDIA", **n})
    return rows


class GpuSensors:
    def __init__(self) -> None:
        self._adapters: dict[int, dict] = {}
        self._pdh: Any = None
        self._nvml: Any = None
        self._nv_handles: list[Any] = []
        try:
            self._adapters = read_adapters()
        except Exception:  # noqa: BLE001
            log.debug("Seznam grafických adaptérů se nepodařilo načíst", exc_info=True)
        try:
            import win32pdh

            q = win32pdh.OpenQuery()
            self._c_util = win32pdh.AddEnglishCounter(q, r"\GPU Engine(*)\Utilization Percentage")
            self._c_mem = win32pdh.AddEnglishCounter(q, r"\GPU Adapter Memory(*)\Dedicated Usage")
            win32pdh.CollectQueryData(q)  # rates need two collections
            self._pdh, self._q = win32pdh, q
        except Exception:  # noqa: BLE001
            log.info("Čítače výkonu GPU nejsou k dispozici.", exc_info=True)
        try:
            import pynvml

            pynvml.nvmlInit()
            self._nvml = pynvml
            self._nv_handles = [pynvml.nvmlDeviceGetHandleByIndex(i) for i in range(pynvml.nvmlDeviceGetCount())]
        except Exception:  # noqa: BLE001 - no NVIDIA card / driver
            self._nvml = None

    def _nvidia(self) -> list[dict]:
        n, rows = self._nvml, []
        if n is None:
            return rows
        for h in self._nv_handles:
            try:
                name = n.nvmlDeviceGetName(h)
                u, m = n.nvmlDeviceGetUtilizationRates(h), n.nvmlDeviceGetMemoryInfo(h)
                row = {"name": name.decode() if isinstance(name, bytes) else str(name), "percent": float(u.gpu),
                       "mem_used_mb": int(m.used // 2**20), "mem_total_mb": int(m.total // 2**20),
                       "temp_c": None, "power_w": None, "fan_percent": None}
                for key, fn in (("temp_c", lambda: n.nvmlDeviceGetTemperature(h, n.NVML_TEMPERATURE_GPU)),
                                ("power_w", lambda: round(n.nvmlDeviceGetPowerUsage(h) / 1000.0)),
                                ("fan_percent", lambda: n.nvmlDeviceGetFanSpeed(h))):
                    try:
                        row[key] = fn()
                    except Exception:  # noqa: BLE001 - not every card reports everything
                        pass
                rows.append(row)
            except Exception:  # noqa: BLE001
                log.debug("NVML čtení selhalo", exc_info=True)
        return rows

    def sample(self) -> list[dict]:
        util: dict[int, float] = {}
        mem: dict[int, int] = {}
        if self._pdh is not None:
            try:
                p = self._pdh
                p.CollectQueryData(self._q)
                util = aggregate_utilization(p.GetFormattedCounterArray(self._c_util, p.PDH_FMT_DOUBLE))
                mem = aggregate_memory(p.GetFormattedCounterArray(self._c_mem, p.PDH_FMT_LARGE))
            except Exception:  # noqa: BLE001 - e.g. no instances right now
                log.debug("Čítače GPU selhaly", exc_info=True)
        return merge(self._adapters, util, mem, self._nvidia())
