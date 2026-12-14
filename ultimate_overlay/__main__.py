"""CLI: python -m ultimate_overlay [--config PATH] [--visible] [--sample] [--log-file PATH]."""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path


_crash_file = None  # kept open for the whole process: faulthandler writes to its file descriptor


def install_crash_hooks(crash_path: Path) -> bool:
    """faulthandler into `crash_path` (append) + log uncaught exceptions of the main and all worker threads."""
    global _crash_file
    import faulthandler
    import threading

    crashlog = logging.getLogger("ultimate_overlay.crash")

    def on_main(exc_type, exc, tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc, tb)
            return
        crashlog.critical("Unhandled exception in the main thread", exc_info=(exc_type, exc, tb))

    def on_thread(args) -> None:
        if args.exc_type is SystemExit:
            return
        name = args.thread.name if args.thread else "?"
        crashlog.critical("Unhandled exception in thread %s", name,
                          exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    sys.excepthook = on_main
    threading.excepthook = on_thread
    try:
        crash_path.parent.mkdir(parents=True, exist_ok=True)
        _crash_file = open(crash_path, "a", encoding="utf-8")  # noqa: SIM115 - must outlive this function
        _crash_file.write(f"\n--- start {time.strftime('%Y-%m-%d %H:%M:%S')} pid {os.getpid()} ---\n")
        _crash_file.flush()
        faulthandler.enable(file=_crash_file, all_threads=True)
        return True
    except OSError:
        crashlog.warning("Could not open crash.log", exc_info=True)
        return False


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ultimate_overlay", description="Overlay: media, PC performance, hardware status, Jarvis.")
    p.add_argument("--config", default=None, help="path to config.toml (default: next to the package)")
    p.add_argument("--visible", action="store_true", help="po startu overlay rovnou zobrazit")
    p.add_argument("--sample", action="store_true", help="print one sensor + media sample as JSON and exit")
    p.add_argument("--log-file", default=None)
    a = p.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler()] if sys.stderr else []
    if a.log_file:
        from logging.handlers import RotatingFileHandler

        handlers.append(RotatingFileHandler(a.log_file, maxBytes=1_000_000, backupCount=1, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers or None)

    from .config import ROOT, load

    cfg = load(a.config)
    from . import i18n

    i18n.load(cfg.ui.language)
    if not a.sample:
        install_crash_hooks(ROOT / "logs" / "crash.log")
    if a.sample:
        from .media import MediaController, get_volume
        from .sensors import Sampler

        s = Sampler(cfg.sensors.interval_ms, cfg.sensors.top_processes, cfg.sensors.hwinfo)
        s.sample_once()
        time.sleep(1.0)  # rates and CPU load need two readings
        out = {"sensors": s.sample_once(), "media": MediaController().snapshot(), "volume": get_volume()}
        if out["media"].get("thumb"):
            out["media"]["thumb"] = f"<{len(out['media']['thumb'])} chars>"
        out["sensors"].pop("history", None)
        if cfg.alerts.enabled:  # what the health watch would say about this sample (without the debounce)
            from . import health

            checks, missing = health.collect(out["sensors"], cfg.alerts)
            out["health"] = {"missing": missing, "checks": [
                {"key": c.key, "level": health.LEVEL_NAMES[health.level_of(c)], "value": c.value, "unit": c.unit,
                 "warn": c.warn, "crit": c.crit} for c in checks]}
        sys.stdout.reconfigure(encoding="utf-8")
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if a.visible:
        cfg.window.start_visible = True
    from .app import run

    return run(cfg)


if __name__ == "__main__":
    sys.exit(main())
