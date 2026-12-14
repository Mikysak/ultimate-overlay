"""Commands for the local voice agent Jarvis: one WebSocket text message to ws://127.0.0.1:<port>/ws (loopback only).

Stdlib-only minimal client: handshake, one masked text frame, close frame. Pure helpers are testable without a socket.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

log = logging.getLogger(__name__)

GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
MODES = ("full", "game", "off")
KINDS = ("mode", "mute", "stop")


def power_target(status: dict) -> str | None:
    """What the on/off button sends for the agent's `status` (from app.jarvis_status): "full" when it is "off",
    "off" in any other mode; None when it does not run or is switching (the button is disabled then)."""
    if not status.get("running") or status.get("switching"):
        return None
    return "full" if status.get("mode") == "off" else "off"
TIMEOUT_S = 2.0
LOOPBACK = ("127.0.0.1", "localhost")


def new_key() -> str:
    return base64.b64encode(os.urandom(16)).decode("ascii")


def make_handshake(host: str, port: int, key: str, path: str = "/ws") -> bytes:
    """HTTP upgrade request (no Origin header)."""
    return (f"GET {path} HTTP/1.1\r\nHost: {host}:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii")


def expected_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + GUID).encode("ascii")).digest()).decode("ascii")  # nosec B324


def check_accept(response: bytes, key: str) -> bool:
    """True when the response is `101` with the right Sec-WebSocket-Accept."""
    head = response.split(b"\r\n\r\n", 1)[0].decode("latin-1", "replace").split("\r\n")
    if not head or len(head[0].split()) < 2 or head[0].split()[1] != "101":
        return False
    for line in head[1:]:
        name, _, value = line.partition(":")
        if name.strip().lower() == "sec-websocket-accept":
            return value.strip() == expected_accept(key)
    return False


def encode_frame(payload: bytes, opcode: int = 0x1, mask_key: bytes | None = None) -> bytes:
    """One final, masked client frame."""
    mask_key = os.urandom(4) if mask_key is None else mask_key
    n = len(payload)
    head = bytes([0x80 | opcode])
    if n < 126:
        head += bytes([0x80 | n])
    elif n < 65536:
        head += bytes([0x80 | 126]) + n.to_bytes(2, "big")
    else:
        head += bytes([0x80 | 127]) + n.to_bytes(8, "big")
    masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
    return head + mask_key + masked


def loopback_target(url: str) -> tuple[str, int] | None:
    """(host, port) of a loopback http(s) URL, else None."""
    try:
        u = urlparse(url)
        if u.scheme not in ("http", "ws") or u.hostname not in LOOPBACK:
            return None
        return u.hostname, int(u.port or 80)
    except ValueError:
        return None


def build_command(kind: Any, value: Any = None) -> dict | None:
    """The message to send, or None when the command is not allowed."""
    if kind == "mode":
        return {"type": "mode", "value": value} if value in MODES else None
    if kind == "mute":
        # Jarvis sets mic_muted = bool(value): there is no toggle, the overlay sends the state it wants
        if isinstance(value, bool):
            return {"type": "mute", "value": value}
        return None
    if kind == "stop":
        return {"type": "stop", "value": None}
    return None


def send_command(url: str, kind: Any, value: Any = None, timeout: float = TIMEOUT_S) -> dict:
    """Validate and send one command. Returns {'ok': bool, 'message': str}."""
    msg = build_command(kind, value)
    if msg is None:
        return {"ok": False, "message": "Command not allowed."}
    target = loopback_target(url)
    if target is None:
        return {"ok": False, "message": "Jarvis must run on this PC (127.0.0.1)."}
    host, port = target
    key = new_key()
    try:
        with socket.create_connection((host, port), timeout=timeout) as s:
            s.settimeout(timeout)
            s.sendall(make_handshake(host, port, key))
            buf = b""
            while b"\r\n\r\n" not in buf and len(buf) < 8192:
                chunk = s.recv(1024)
                if not chunk:
                    break
                buf += chunk
            if not check_accept(buf, key):
                return {"ok": False, "message": "Jarvis refused the connection."}
            s.sendall(encode_frame(json.dumps(msg).encode("utf-8")))
            s.sendall(encode_frame(b"\x03\xe8", opcode=0x8))  # close, 1000
        return {"ok": True, "message": ""}
    except OSError as e:
        log.debug("Command to Jarvis failed: %s", e)
        return {"ok": False, "message": "Jarvis is not running."}


def launch_app(app_dir: str) -> dict:
    """Start `<app_dir>\\.venv\\Scripts\\pythonw.exe -m voice_agent app` (only when configured)."""
    if not app_dir.strip():
        return {"ok": False, "message": "[jarvis] app_dir is not set."}
    root = Path(app_dir)
    pyw = root / ".venv" / "Scripts" / "pythonw.exe"
    if not pyw.is_file():
        return {"ok": False, "message": "Nenalezen pythonw.exe Jarvise."}
    try:
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen([str(pyw), "-m", "voice_agent", "app"], cwd=str(root), close_fds=True,  # nosec B603
                         creationflags=flags if sys.platform == "win32" else 0)
        return {"ok": True, "message": ""}
    except OSError as e:
        log.warning("Starting Jarvis failed: %s", e)
        return {"ok": False, "message": "Could not start Jarvis."}
