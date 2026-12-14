"""Local status server: lets the voice agent ask what the PC is doing. Loopback only, GET /status, no CORS.

No process names ever leave through here: the sample is stripped of `top` and `history` before it is served.
"""
from __future__ import annotations

import json
import logging
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

log = logging.getLogger(__name__)

HIDDEN_KEYS = ("history", "top")


def host_allowed(host: str | None) -> bool:
    """DNS-rebinding guard: only 127.0.0.1 / localhost, with an optional numeric port."""
    if not host:
        return False
    name, sep, port = host.strip().lower().rpartition(":")
    if not sep or not port.isdigit():
        name = host.strip().lower()  # no port part
    return name in ("127.0.0.1", "localhost")


def build_status(sample: dict[str, Any] | None, health: dict | None, now: float | None = None) -> dict[str, Any]:
    """The /status document. `sample` may be None (nothing measured yet)."""
    sensors = {k: v for k, v in (sample or {}).items() if k not in HIDDEN_KEYS}
    return {"ok": True, "time": time.time() if now is None else now, "sensors": sensors, "health": health}


SHOW_HEADER = "X-Ultimate-Overlay"  # a custom header: a web page cannot send it without a CORS preflight we never answer


def route(method: str, path: str, host: str | None,
          provider: Callable[[], dict[str, Any]], on_show: Callable[[], None] | None = None,
          headers: Any = None) -> tuple[int, bytes, dict[str, str]]:
    """(status code, body, extra headers) for one request; pure apart from `provider` / `on_show`.
    POST /show (with the `X-Ultimate-Overlay: show` header) shows the overlay - Jarvis's "open gaming overlay"."""
    if not host_allowed(host):
        return 403, b"", {}
    if path.split("?", 1)[0] == "/show":
        if method != "POST":
            return 405, b"", {"Allow": "POST"}
        if on_show is None:
            return 404, b"", {}
        if str((headers.get(SHOW_HEADER) if headers is not None else "") or "").strip().lower() != "show":
            return 403, b"", {}
        try:
            on_show()
        except Exception:  # noqa: BLE001
            log.debug("Zobrazení overlaye selhalo", exc_info=True)
            return 500, b"", {}
        return 204, b"", {}
    if method != "GET":
        return 405, b"", {"Allow": "GET"}
    if path.split("?", 1)[0] != "/status":
        return 404, b"", {}
    try:
        body = json.dumps(provider(), ensure_ascii=False, default=str).encode("utf-8")
    except Exception:  # noqa: BLE001
        log.debug("Sestavení /status selhalo", exc_info=True)
        return 500, b"", {}
    return 200, body, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}


class _Handler(BaseHTTPRequestHandler):  # pragma: no cover - exercised by the server test
    server_version = "UltimateOverlay"
    provider: Callable[[], dict[str, Any]]

    def _handle(self) -> None:
        code, body, headers = route(self.command, self.path, self.headers.get("Host"), self.server.provider,  # type: ignore[attr-defined]
                                    getattr(self.server, "on_show", None), self.headers)
        self.send_response(code)
        for k, v in headers.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = _handle

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - no per-request stderr noise
        pass


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows SO_REUSEADDR would let a second process bind the same port


class StatusServer:
    """Serves `provider()` as JSON on 127.0.0.1:`port` in a daemon thread. `start()` never raises."""

    def __init__(self, port: int, provider: Callable[[], dict[str, Any]],
                 on_show: Callable[[], None] | None = None) -> None:
        self.port = port
        self.provider = provider
        self.on_show = on_show
        self._httpd: _Server | None = None

    def start(self) -> bool:
        try:
            httpd = _Server(("127.0.0.1", self.port), _Handler)
        except OSError as exc:
            log.warning("Stavový server nelze spustit na portu %s: %s", self.port, exc)
            return False
        httpd.daemon_threads = True
        httpd.provider = self.provider  # type: ignore[attr-defined]
        httpd.on_show = self.on_show  # type: ignore[attr-defined]
        self._httpd = httpd
        self.port = httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, name="status-server", daemon=True).start()
        log.info("Stavový server běží na http://127.0.0.1:%s/status", self.port)
        return True

    def stop(self) -> None:
        httpd, self._httpd = self._httpd, None
        if httpd is not None:
            try:
                httpd.shutdown()
                httpd.server_close()
            except Exception:  # noqa: BLE001
                log.debug("Zavření stavového serveru selhalo", exc_info=True)
