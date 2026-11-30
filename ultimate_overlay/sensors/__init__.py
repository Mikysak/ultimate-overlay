"""Hardware sensors. `Sampler` runs on its own thread and only works while somebody is looking."""
from __future__ import annotations

import logging
import threading
import time
from collections import deque
from typing import Any

log = logging.getLogger(__name__)


class Sampler:
    """Samples every `interval_ms` while `active` is set; `latest()` is instant. History feeds the sparklines."""

    def __init__(self, interval_ms: int = 1000, top_processes: int = 4, use_hwinfo: bool = True,
                 history: int = 60) -> None:
        self.interval = max(0.25, interval_ms / 1000.0)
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

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.active.set()

    def sample_once(self) -> dict[str, Any]:
        """One full sample (also used by `--sample`)."""
        if self._system is None:
            from .gpu import GpuSensors
            from .system import SystemSensors

            self._system = SystemSensors(self.top_processes)
            self._gpu = GpuSensors()
        out = self._system.sample()
        try:
            out["gpus"] = self._gpu.sample()
        except Exception:  # noqa: BLE001
            log.debug("GPU snímače selhaly", exc_info=True)
            out["gpus"] = []
        out["hwinfo"] = False
        if self.use_hwinfo:
            from . import hwinfo

            hw = hwinfo.sample()
            if hw is not None:
                out["hwinfo"] = True
                out["cpu"]["temp_c"] = hw["cpu_temp_c"]
                out["cpu"]["power_w"] = hw["cpu_power_w"]
                out["temps"] = hw["temps"]
        self._hist["cpu"].append(out["cpu"]["percent"])
        self._hist["ram"].append(out["ram"]["percent"])
        main = max((g for g in out["gpus"] if g.get("percent") is not None),
                   key=lambda g: g.get("mem_total_mb") or 0, default=None)
        self._hist["gpu"].append(main["percent"] if main else 0.0)
        out["history"] = {k: list(v) for k, v in self._hist.items()}
        return out

    def _run(self) -> None:
        while not self._stop.is_set():
            self.active.wait()
            if self._stop.is_set():
                break
            t0 = time.monotonic()
            try:
                data = self.sample_once()
                with self._lock:
                    self._latest = data
            except Exception:  # noqa: BLE001
                log.exception("Vzorkování snímačů selhalo")
            self._stop.wait(max(0.05, self.interval - (time.monotonic() - t0)))

    def latest(self) -> dict[str, Any]:
        with self._lock:
            return self._latest
