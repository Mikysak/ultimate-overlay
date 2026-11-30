"""Extra NVIDIA temperature sensors (hot spot, memory) through the driver's private NVAPI call.

The public libraries (NVML, documented NVAPI) report only the core temperature. Monitoring tools read the others
with an undocumented call (interface id 0x65FE3AAD); it needs no administrator rights and no extra driver. Being
undocumented it may change with a driver update, so every failure simply switches this source off.

Layout known from RTX 30/40 cards: slot 0 = core, 1 = hot spot, 9 = memory junction; unused slots read 255.
On the RTX 5070 (checked 30. 11. 2026) slot 0 is unused, slot 1 follows the core but peaks higher and faster under
load (hot-spot behaviour) and slot 2 is a slower sensor of unknown placement.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger(__name__)

SLOT_HOTSPOT = 1
SLOT_NAMES = {9: "paměti"}  # other slots are shown as "čidlo N"
ID_INITIALIZE, ID_ENUM_GPUS, ID_THERMAL_SENSORS = 0x0150E828, 0xE5AC921F, 0x65FE3AAD
MAX_SLOTS = 32


def interpret(temps: list[float]) -> tuple[float | None, list[dict]]:
    """(hot spot, other sensors) from the raw slot values; slot 0 (core) and invalid slots are left out."""
    def valid(v: float) -> bool:
        return 0 < v < 150  # unused slots read 255

    hotspot = round(temps[SLOT_HOTSPOT], 1) if len(temps) > SLOT_HOTSPOT and valid(temps[SLOT_HOTSPOT]) else None
    extra = [{"name": SLOT_NAMES.get(i, f"čidlo {i}"), "temp_c": round(v, 1)}
             for i, v in enumerate(temps) if i > SLOT_HOTSPOT and valid(v)]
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
                raise OSError(f"NVAPI: rozhraní {fid:#x} není k dispozici")
            return ctypes.CFUNCTYPE(ctypes.c_int, *argtypes)(ptr)

        self._lib, self._struct = lib, Sensors
        if fn(ID_INITIALIZE)() != 0:
            raise OSError("NVAPI: inicializace selhala")
        handles = (ctypes.c_void_p * 64)()
        count = ctypes.c_uint()
        if fn(ID_ENUM_GPUS, ctypes.POINTER(ctypes.c_void_p * 64), ctypes.POINTER(ctypes.c_uint))(
                ctypes.byref(handles), ctypes.byref(count)) != 0 or count.value != 1:
            raise OSError("NVAPI: čekám právě jednu kartu NVIDIA")  # with more cards the order is not NVML's
        self._gpu = handles[0]
        self._get = fn(ID_THERMAL_SENSORS, ctypes.c_void_p, ctypes.POINTER(Sensors))
        self._mask = 0
        for bit in range(MAX_SLOTS):  # the driver rejects the bits it does not know
            if self._query(1 << bit) is None:
                break
            self._mask |= 1 << bit
        if not self._mask:
            raise OSError("NVAPI: žádná teplotní čidla")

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
        log.info("Další teplotní čidla NVIDIA nejsou k dispozici (%s).", exc)
        return None
