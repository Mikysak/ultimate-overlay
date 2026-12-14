"""Hardware sensors. `Sampler` runs on its own thread: full samples while the overlay is visible, and (when the
health watch is on) a light sample every few seconds while it is hidden."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any, Callable

log = logging.getLogger(__name__)


class Sampler:
    """Samples every `interval_ms` while `active` is set; `latest()` is instant. History feeds the sparklines.
    With `watch_interval_s` > 0 a light sample (no performance counters, no process list) is taken at that period
    while inactive. `on_sample(data)` is called on the sampler thread after every sample of either kind."""

    def __init__(self, interval_ms: int = 1000, top_processes: int = 4, use_hwinfo: bool = True,
                 history: int = 60, watch_interval_s: float = 0.0,
                 on_sample: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.interval = max(0.25, interval_ms / 1000.0)
        self.watch_interval = max(0.0, float(watch_interval_s))
        self.on_sample = on_sample
        self.top_processes = top_processes
        self.use_hwinfo = use_hwinfo
        self.active = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._latest: dict[str, Any] = {}
        self._hist: dict[str, deque] = {k: deque(maxlen=max(10, history)) for k in ("cpu", "gpu", "ram")}
        self._system: Any = None
        self._gpu: Any = None
        self._thread = threading.Thread(target=self._run, name="sensors", daemon=True)

    def set_watch_interval(self, seconds: float) -> None:
        """Change the period of the light sample taken while inactive (0 = none); takes effect within a few seconds."""
        self.watch_interval = max(0.0, float(seconds))

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.active.set()

    def _ensure(self) -> None:
        if self._system is None:
            from .gpu import GpuSensors
            from .system import SystemSensors

            self._system = SystemSensors(self.top_processes)
            self._gpu = GpuSensors()

    def _add_hwinfo(self, out: dict[str, Any]) -> None:
        out["hwinfo"] = False
        if self.use_hwinfo:
            from . import hwinfo

            hw = hwinfo.sample()
            if hw is not None:
                out["hwinfo"] = True
                out["cpu"]["temp_c"] = hw["cpu_temp_c"]
                out["cpu"]["power_w"] = hw["cpu_power_w"]
                direct = any(g.get("hotspot_c") is not None or g.get("extra_temps") for g in out.get("gpus") or [])
                out["temps"] = [t for t in hw["temps"] if not (direct and t.get("kind") == "gpu")]

    def sample_light(self) -> dict[str, Any]:
        """The cheap subset the health watch needs while the overlay is hidden."""
        self._ensure()
        out = self._system.sample_light()
        try:
            out["gpus"] = self._gpu.sample_light()
        except Exception:  # noqa: BLE001
            log.debug("GPU sensors failed", exc_info=True)
            out["gpus"] = []
        self._add_hwinfo(out)
        out["light"] = True
        return out

    def sample_once(self) -> dict[str, Any]:
        """One full sample (also used by `--sample`)."""
        self._ensure()
        out = self._system.sample()
        try:
            out["gpus"] = self._gpu.sample()
        except Exception:  # noqa: BLE001
            log.debug("GPU sensors failed", exc_info=True)
            out["gpus"] = []
        self._add_hwinfo(out)
        self._hist["cpu"].append(out["cpu"]["percent"])
        self._hist["ram"].append(out["ram"]["percent"])
        main = max((g for g in out["gpus"] if g.get("percent") is not None),
                   key=lambda g: g.get("mem_total_mb") or 0, default=None)
        self._hist["gpu"].append(main["percent"] if main else 0.0)
        out["history"] = {k: list(v) for k, v in self._hist.items()}
        return out

    def _run(self) -> None:
        while not self._stop.is_set():
            if not self.active.is_set():
                if self.watch_interval <= 0:
                    self.active.wait(3.0)  # re-read the period now and then (set_watch_interval)
                    continue
                try:
                    self._notify(self.sample_light())
                except Exception:  # noqa: BLE001
                    log.exception("Hardware monitoring failed")
                self.active.wait(self.watch_interval)  # showing the overlay wakes it at once
                continue
            t0 = time.monotonic()
            try:
                data = self.sample_once()
                with self._lock:
                    self._latest = data
                self._notify(data)
            except Exception:  # noqa: BLE001
                log.exception("Sensor sampling failed")
            self._stop.wait(max(0.05, self.interval - (time.monotonic() - t0)))

    def _notify(self, data: dict[str, Any]) -> None:
        if self.on_sample is not None:
            self.on_sample(data)

    def latest(self) -> dict[str, Any]:
        with self._lock:
            return self._latest
