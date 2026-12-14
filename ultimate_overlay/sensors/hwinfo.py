"""CPU temperature (and other readings) from HWiNFO's shared memory.

Windows offers no way to read a desktop CPU's temperature without a kernel driver, so the overlay does not ship
one; it reads what HWiNFO already measures. In HWiNFO: Settings -> "Shared Memory Support" (sensors window open).
The free version switches shared memory off after 12 hours.

Layout (HWiNFO_SENSORS_SHARED_MEM2, packed): header with offsets/sizes, then sensor and reading elements.
`parse` is pure and tested with a synthetic buffer; the element sizes always come from the header.
"""
from __future__ import annotations

import logging
import struct
from typing import Any

from ..i18n import t

log = logging.getLogger(__name__)

MAP_NAME = "Global\\HWiNFO_SENS_SM2"
SIGNATURE_LIVE = b"HWiS"  # as the bytes appear in memory (verified against HWiNFO 8.34); a closed HWiNFO leaves "DEAD"
HEADER = struct.Struct("<4sIIqIIIIII")
TYPE_TEMP, TYPE_FAN, TYPE_POWER = 1, 3, 5
_CPU_TEMP_LABELS = ("cpu (tctl/tdie)", "cpu die (average)", "cpu package", "cpu (tctl)", "cpu (tdie)",
                    "core temperatures", "cpu ccd1 (tdie)", "cpu")


# label prefix (lower case) -> name shown; the plain "GPU Temperature" comes from the vendor library instead
_GPU_EXTRA = (("gpu hot spot", "gpu_hotspot"), ("gpu hotspot", "gpu_hotspot"),
              ("gpu memory junction", "gpu_memory"), ("gpu memory temperature", "gpu_memory"))  # -> "sensor.<id>"


def _text(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1", "replace").strip()


def parse(buf: bytes) -> list[dict]:
    """All readings as [{sensor, label, type, unit, value}]. Raises ValueError for a dead / foreign buffer."""
    if len(buf) < HEADER.size:
        raise ValueError("shared memory too short")
    sig, _ver, _rev, _poll, s_off, s_size, s_num, r_off, r_size, r_num = HEADER.unpack_from(buf, 0)
    if sig != SIGNATURE_LIVE:
        raise ValueError(f"invalid shared memory signature: {sig!r}")
    if s_size < 264 or r_size < 316 or s_num > 4096 or r_num > 65536:
        raise ValueError("unexpected shared memory element size")
    sensors = []
    for i in range(s_num):
        base = s_off + i * s_size
        if base + 264 > len(buf):
            break
        sensors.append(_text(buf[base + 136:base + 264]) or _text(buf[base + 8:base + 136]))
    out = []
    for i in range(r_num):
        base = r_off + i * r_size
        if base + 316 > len(buf):
            break
        rtype, sidx, _rid = struct.unpack_from("<III", buf, base)
        # the original label is always English; the "user" label (offset 140) is translated to HWiNFO's language
        label = _text(buf[base + 12:base + 140]) or _text(buf[base + 140:base + 268])
        unit = _text(buf[base + 268:base + 284])
        (value,) = struct.unpack_from("<d", buf, base + 284)
        out.append({"sensor": sensors[sidx] if sidx < len(sensors) else "", "label": label, "type": rtype,
                    "unit": unit, "value": value})
    return out


def _drive_name(sensor: str) -> str:
    """'S.M.A.R.T.: KINGSTON SFYRD2000G (50026B73…) [F:]' -> 'KINGSTON SFYRD2000G'."""
    name = sensor.split(":", 1)[-1].strip()
    return name.split(" (")[0].split(" [")[0].strip() or name


def pick_cpu_temp(readings: list[dict]) -> float | None:
    temps = [r for r in readings if r["type"] == TYPE_TEMP and 0 < r["value"] < 150]
    for want in _CPU_TEMP_LABELS:
        for r in temps:
            label = r["label"].lower()
            if (label == want or label.startswith(want + " ")) and ("cpu" in label or "cpu" in r["sensor"].lower()):
                return round(r["value"], 1)
    return None


def summarize(readings: list[dict]) -> dict[str, Any]:
    """What the overlay shows: CPU temperature and power, plus other temperatures worth a line."""
    out: dict[str, Any] = {"cpu_temp_c": pick_cpu_temp(readings), "cpu_power_w": None, "temps": []}
    for r in readings:
        low = r["label"].lower()
        if r["type"] == TYPE_POWER and out["cpu_power_w"] is None and low.startswith("cpu package power"):
            out["cpu_power_w"] = round(r["value"])
    seen = set()
    for r in readings:  # GPU temperatures the vendor library does not report (first: they matter most)
        if r["type"] != TYPE_TEMP or not 0 < r["value"] < 150:
            continue
        low = r["label"].lower()
        name = next((text for key, text in _GPU_EXTRA if low.startswith(key)), None)
        if name and name not in seen and len(out["temps"]) < 12:
            seen.add(name)
            out["temps"].append({"id": name, "name": t("sensor." + name), "temp_c": round(r["value"]), "kind": "gpu"})
    for kind in ("drive", "board"):  # drives before the board: with the cap below they matter more
        for r in readings:
            if r["type"] != TYPE_TEMP or not 0 < r["value"] < 150:
                continue
            low, sensor = r["label"].lower(), r["sensor"].lower()
            # only a drive's main sensor here: "Drive Temperature 2 / 3" are controller hot spots (see below)
            is_drive = low == "drive temperature"
            is_board = low.startswith(("motherboard", "system", "vrm", "vsoc", "chipset", "pch"))
            if (is_drive if kind == "drive" else is_board) and (sensor, low) not in seen and len(out["temps"]) < 12:
                seen.add((sensor, low))
                name = _drive_name(r["sensor"]) if is_drive else r["label"]
                out["temps"].append({"name": name[:26], "temp_c": round(r["value"]), "kind": kind})
    # secondary drive sensors ("Drive Temperature 2 / 3": the controller runs 20-30 °C hotter): the hottest per drive
    hottest: dict[str, tuple[float, str]] = {}
    for r in readings:
        if r["type"] != TYPE_TEMP or not 0 < r["value"] < 150:
            continue
        low = r["label"].lower()
        if low.startswith("drive temperature ") and low[len("drive temperature "):].isdigit():
            if r["sensor"] not in hottest or r["value"] > hottest[r["sensor"]][0]:
                hottest[r["sensor"]] = (r["value"], r["sensor"])
    for value, sensor in hottest.values():
        if len(out["temps"]) < 12:
            out["temps"].append({"id": "ctrl:" + sensor, "name": t("sensor.controller", name=_drive_name(sensor)[:20].rstrip()),
                                 "temp_c": round(value), "kind": "drive_ctrl"})
    return out


def read_raw() -> bytes | None:  # pragma: no cover - Windows shared memory
    """The whole mapping, or None when HWiNFO (with shared memory enabled) is not running."""
    import ctypes
    from ctypes import wintypes

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenFileMappingW.restype = wintypes.HANDLE
    k32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    k32.MapViewOfFile.restype = ctypes.c_void_p
    k32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
    k32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = k32.OpenFileMappingW(0x0004, False, MAP_NAME)  # FILE_MAP_READ
    if not handle:
        return None
    try:
        view = k32.MapViewOfFile(handle, 0x0004, 0, 0, 0)
        if not view:
            return None
        try:
            head = ctypes.string_at(view, HEADER.size)
            _sig, _v, _r, _p, s_off, s_size, s_num, r_off, r_size, r_num = HEADER.unpack(head)
            total = max(s_off + s_size * s_num, r_off + r_size * r_num)
            if not HEADER.size <= total <= 64 * 1024 * 1024:
                return None
            return ctypes.string_at(view, total)
        finally:
            k32.UnmapViewOfFile(view)
    finally:
        k32.CloseHandle(handle)


PROCESS_NAMES = ("hwinfo64.exe", "hwinfo32.exe", "hwinfo.exe")


def process_running() -> bool:  # pragma: no cover - process list
    import psutil

    return any((p.info.get("name") or "").lower() in PROCESS_NAMES for p in psutil.process_iter(["name"]))


def start_command(task: str) -> list[str]:
    """HWiNFO needs administrator rights; the scheduled task made by scripts\\setup_hwinfo.ps1 starts it elevated
    and hidden without a UAC prompt. Running an existing task needs no rights."""
    return ["schtasks", "/run", "/tn", task]


def ensure_running(task: str, is_running: Any = None, run: Any = None) -> str:
    """Start HWiNFO through its scheduled task when it is not running.
    Returns 'off' (no task configured), 'running', 'started', 'no-task' (setup not done) or 'failed'."""
    if not task.strip():
        return "off"
    if (is_running or process_running)():
        return "running"
    if run is None:
        import subprocess

        def run(cmd: list[str]) -> int:
            return subprocess.run(cmd, capture_output=True, timeout=15, stdin=subprocess.DEVNULL,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode
    try:
        code = run(start_command(task.strip()))
    except Exception:  # noqa: BLE001 - schtasks missing / timed out
        log.debug("Starting the HWiNFO task failed", exc_info=True)
        return "failed"
    return "started" if code == 0 else "no-task"


def sample() -> dict[str, Any] | None:
    """Summary dict, or None when HWiNFO is not available."""
    try:
        raw = read_raw()
        if raw is None:
            return None
        return summarize(parse(raw))
    except Exception:  # noqa: BLE001
        log.debug("HWiNFO shared memory: read failed", exc_info=True)
        return None
