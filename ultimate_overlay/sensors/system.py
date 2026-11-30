"""CPU, memory, disk and network through psutil. Rates are computed from the previous sample."""
from __future__ import annotations

import time
from typing import Any


def rate(prev: float | None, cur: float, dt: float) -> float:
    """Bytes per second between two counter readings; 0 for the first sample, a counter reset or dt <= 0."""
    if prev is None or dt <= 0 or cur < prev:
        return 0.0
    return (cur - prev) / dt


class SystemSensors:
    def __init__(self, top_processes: int = 4) -> None:
        import psutil

        self._ps = psutil
        self.top_n = int(top_processes)
        self._last_t: float | None = None
        self._net: tuple[float, float] | None = None
        self._disk: tuple[float, float] | None = None
        self._tick = 0
        self._top: list[dict] = []
        self._ncpu = psutil.cpu_count() or 1
        psutil.cpu_percent(percpu=True)  # prime: the first call always returns 0

    def _top_processes(self) -> list[dict]:
        ps = self._ps
        rows = []
        for p in ps.process_iter(["name", "cpu_percent", "memory_info"]):
            info = p.info
            if not info.get("name") or p.pid == 0:
                continue
            mem = info.get("memory_info")
            rows.append({"name": info["name"][:28], "cpu": round((info.get("cpu_percent") or 0.0) / self._ncpu, 1),
                         "ram_mb": int(mem.rss / 2**20) if mem else 0})
        merged: dict[str, dict] = {}
        for r in rows:  # a browser is dozens of processes: show it as one line
            m = merged.setdefault(r["name"], {"name": r["name"], "cpu": 0.0, "ram_mb": 0})
            m["cpu"] = round(m["cpu"] + r["cpu"], 1)
            m["ram_mb"] += r["ram_mb"]
        return sorted(merged.values(), key=lambda r: (r["cpu"], r["ram_mb"]), reverse=True)[: self.top_n]

    def sample_light(self) -> dict[str, Any]:
        """CPU load and memory only – for the background health watch (rates and the process list stay as they are)."""
        cores = self._ps.cpu_percent(percpu=True)
        vm = self._ps.virtual_memory()
        return {"cpu": {"percent": round(sum(cores) / max(1, len(cores)), 1), "temp_c": None},
                "ram": {"percent": round(vm.percent, 1), "used_gb": round((vm.total - vm.available) / 2**30, 1),
                        "total_gb": round(vm.total / 2**30, 1)}}

    def sample(self) -> dict[str, Any]:
        ps = self._ps
        now = time.monotonic()
        dt = (now - self._last_t) if self._last_t is not None else 0.0
        self._last_t = now

        cores = ps.cpu_percent(percpu=True)
        freq = ps.cpu_freq()
        vm = ps.virtual_memory()
        net = ps.net_io_counters()
        disk = ps.disk_io_counters()
        out: dict[str, Any] = {
            "cpu": {"percent": round(sum(cores) / max(1, len(cores)), 1), "cores": [round(c) for c in cores],
                    "freq_mhz": round(freq.current) if freq else None, "temp_c": None},
            "ram": {"percent": round(vm.percent, 1), "used_gb": round((vm.total - vm.available) / 2**30, 1),
                    "total_gb": round(vm.total / 2**30, 1)},
            "net": {"down": rate(self._net[0] if self._net else None, net.bytes_recv, dt),
                    "up": rate(self._net[1] if self._net else None, net.bytes_sent, dt)},
            "disk": {"read": rate(self._disk[0] if self._disk else None, disk.read_bytes, dt) if disk else 0.0,
                     "write": rate(self._disk[1] if self._disk else None, disk.write_bytes, dt) if disk else 0.0},
        }
        self._net = (net.bytes_recv, net.bytes_sent)
        if disk:
            self._disk = (disk.read_bytes, disk.write_bytes)
        if self.top_n > 0:
            # walking every process is the expensive part: every third sample (and the second one, because
            # per-process CPU load needs two readings)
            if self._tick % 3 == 0 or self._tick == 1:
                try:
                    self._top = self._top_processes()
                except Exception:  # noqa: BLE001
                    pass
            out["top"] = self._top
        self._tick += 1
        return out
