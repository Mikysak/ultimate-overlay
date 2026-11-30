"""CLI: python -m ultimate_overlay [--config PATH] [--visible] [--sample] [--log-file PATH]."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ultimate_overlay", description="Overlay: média, výkon PC, Discord.")
    p.add_argument("--config", default=None, help="cesta ke config.toml (výchozí: vedle balíčku)")
    p.add_argument("--visible", action="store_true", help="po startu overlay rovnou zobrazit")
    p.add_argument("--sample", action="store_true", help="vypsat jeden vzorek snímačů a médií jako JSON a skončit")
    p.add_argument("--log-file", default=None)
    a = p.parse_args(argv)

    handlers: list[logging.Handler] = [logging.StreamHandler()] if sys.stderr else []
    if a.log_file:
        from logging.handlers import RotatingFileHandler

        handlers.append(RotatingFileHandler(a.log_file, maxBytes=1_000_000, backupCount=1, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers or None)

    from .config import load

    cfg = load(a.config)
    if a.sample:
        from .media import MediaController, get_volume
        from .sensors import Sampler

        s = Sampler(cfg.sensors.interval_ms, cfg.sensors.top_processes, cfg.sensors.hwinfo)
        s.sample_once()
        time.sleep(1.0)  # rates and CPU load need two readings
        out = {"sensors": s.sample_once(), "media": MediaController().snapshot(), "volume": get_volume()}
        if out["media"].get("thumb"):
            out["media"]["thumb"] = f"<{len(out['media']['thumb'])} znaků>"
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
