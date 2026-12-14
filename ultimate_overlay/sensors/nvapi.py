"""Extra NVIDIA temperature sensors (hot spot, memory) through the driver's private NVAPI call.

The public libraries (NVML, documented NVAPI) report only the core temperature. Monitoring tools read the others
with an undocumented call (interface id 0x65FE3AAD); it needs no administrator rights and no extra driver. Being
undocumented it may change with a driver update, so every failure simply switches this source off.

Slot layout (unused slots read 255):
- RTX 30/40: slot 0 = core, 1 = hot spot, 9 = memory junction.
- RTX 50 (checked on an RTX 5070 against HWiNFO, 30. 11. 2026): slot 0 unused, slot 1 = core (the same value
  HWiNFO shows as "GPU Temperature"), slot 2 = memory junction. The hot spot is not exposed on these cards.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

ID_INITIALIZE, ID_ENUM_GPUS, ID_THERMAL_SENSORS = 0x0150E828, 0xE5AC921F, 0x65FE3AAD
MAX_SLOTS = 32


def interpret(temps: list[float]) -> tuple[float | None, list[dict]]:
    """(hot spot, other sensors) from the raw slot values. The core temperature comes from NVML, so its slot is
    left out; which slot that is tells the two layouts apart."""
    def valid(i: int) -> bool:
        return i < len(temps) and 0 < temps[i] < 150  # unused slots read 255

    if valid(0):  # RTX 30/40 layout
        hotspot = round(temps[1], 1) if valid(1) else None
        names = {9: "memory"}  # stable ids; the display name is translated below
        rest = range(2, len(temps))
    else:  # RTX 50 layout: slot 1 is the core, there is no hot spot sensor
        hotspot = None
        names = {2: "memory"}
        rest = range(2, len(temps))
    from ..i18n import t

    extra = []
    for i in rest:
        if valid(i):
            sid = names.get(i, f"sensor{i}")
            label = t("sensor.memory") if sid == "memory" else t("sensor.n", n=i)
            extra.append({"id": sid, "name": label, "temp_c": round(temps[i], 1)})
    return hotspot, extra


class ThermalSensors:  # pragma: no cover - needs the NVIDIA driver
    """`read()` -> raw slot temperatures of the first GPU ([] when unavailable)."""

    def __init__(self) -> None:
        import ctypes

        self._ct = ctypes
        lib = ctypes.CDLL("nvapi64.dll")
        lib.nvapi_QueryInterface.restype = ctypes.c_void_p
        lib.nvapi_QueryInterface.argtypes = [ctypes.c_uint]

        class Sensors(ctypes.Structure):
            _pack_ = 8
            _fields_ = [("version", ctypes.c_uint), ("mask", ctypes.c_uint), ("reserved", ctypes.c_int * 8),
                        ("temps", ctypes.c_int * MAX_SLOTS)]

        def fn(fid: int, *argtypes: Any) -> Any:
            ptr = lib.nvapi_QueryInterface(fid)
            if not ptr:
                raise OSError(f"NVAPI: interface {fid:#x} is not available")
            return ctypes.CFUNCTYPE(ctypes.c_int, *argtypes)(ptr)

        self._lib, self._struct = lib, Sensors
        if fn(ID_INITIALIZE)() != 0:
            raise OSError("NVAPI: inicializace selhala")
        handles = (ctypes.c_void_p * 64)()
        count = ctypes.c_uint()
        if fn(ID_ENUM_GPUS, ctypes.POINTER(ctypes.c_void_p * 64), ctypes.POINTER(ctypes.c_uint))(
                ctypes.byref(handles), ctypes.byref(count)) != 0 or count.value != 1:
            raise OSError("NVAPI: expecting exactly one NVIDIA card")  # with more cards the order is not NVML's
        self._gpu = handles[0]
        self._get = fn(ID_THERMAL_SENSORS, ctypes.c_void_p, ctypes.POINTER(Sensors))
        self._mask = 0
        for bit in range(MAX_SLOTS):  # the driver rejects the bits it does not know
            if self._query(1 << bit) is None:
                break
            self._mask |= 1 << bit
        if not self._mask:
            raise OSError("NVAPI: no temperature sensors")

    def _query(self, mask: int) -> Any:
        s = self._struct()
        s.version = self._ct.sizeof(self._struct) | (2 << 16)
        s.mask = mask
        return s if self._get(self._gpu, self._ct.byref(s)) == 0 else None

    def read(self) -> list[float]:
        s = self._query(self._mask)
        if s is None:
            return []
        return [s.temps[i] / 256.0 for i in range(self._mask.bit_length())]


def open_sensors() -> Any:  # pragma: no cover - needs the NVIDIA driver
    """ThermalSensors, or None when the driver / call is not there."""
    try:
        return ThermalSensors()
    except Exception as exc:  # noqa: BLE001
        log.info("Extra NVIDIA temperature sensors are not available (%s).", exc)
        return None
