"""Jarvis commands (WebSocket helpers, validation) and the crash hooks."""
import base64
import faulthandler
import hashlib
import logging
import sys
import threading

import pytest

from ultimate_overlay import jarvis
from ultimate_overlay.config import Config


def test_handshake_has_key_and_no_origin():
    h = jarvis.make_handshake("127.0.0.1", 8765, "abc==").decode()
    assert h.startswith("GET /ws HTTP/1.1\r\n") and "Sec-WebSocket-Key: abc==" in h
    assert "Origin" not in h and h.endswith("\r\n\r\n")


def test_check_accept():
    key = jarvis.new_key()
    acc = base64.b64encode(hashlib.sha1((key + jarvis.GUID).encode()).digest()).decode()
    ok = f"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nSec-WebSocket-Accept: {acc}\r\n\r\n".encode()
    assert jarvis.check_accept(ok, key)
    assert not jarvis.check_accept(ok.replace(acc.encode(), b"xxxx"), key)
    assert not jarvis.check_accept(ok.replace(b"101", b"403"), key)
    assert not jarvis.check_accept(b"", key)
    # RFC 6455 example
    assert jarvis.expected_accept("dGhlIHNhbXBsZSBub25jZQ==") == "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="


def test_encode_frame_masked_roundtrip():
    payload = b'{"type":"stop"}'
    f = jarvis.encode_frame(payload, mask_key=b"\x01\x02\x03\x04")
    assert f[0] == 0x81 and f[1] == 0x80 | len(payload) and f[2:6] == b"\x01\x02\x03\x04"
    assert bytes(b ^ f[2:6][i % 4] for i, b in enumerate(f[6:])) == payload


def test_encode_frame_long_lengths():
    assert jarvis.encode_frame(b"x" * 200, mask_key=b"\0\0\0\0")[1] == 0x80 | 126
    assert jarvis.encode_frame(b"x" * 70000, mask_key=b"\0\0\0\0")[1] == 0x80 | 127


def test_build_command():
    assert jarvis.build_command("mode", "game") == {"type": "mode", "value": "game"}
    assert jarvis.build_command("mode", "rm -rf") is None
    assert jarvis.build_command("mode") is None
    assert jarvis.build_command("mute") is None  # no toggle: Jarvis would read a missing value as "unmute"
    assert jarvis.build_command("mute", True) == {"type": "mute", "value": True}
    assert jarvis.build_command("mute", "yes") is None
    assert jarvis.build_command("stop")["type"] == "stop"
    assert jarvis.build_command("text", "hi") is None


def test_loopback_only():
    assert jarvis.loopback_target("http://127.0.0.1:8765") == ("127.0.0.1", 8765)
    assert jarvis.loopback_target("http://localhost:1/") == ("localhost", 1)
    for bad in ("http://example.com:8765", "https://127.0.0.1:8765", "http://127.0.0.1.evil.com", "", "ftp://127.0.0.1"):
        assert jarvis.loopback_target(bad) is None
    r = jarvis.send_command("http://example.com:8765", "stop")
    assert not r["ok"]
    assert not jarvis.send_command("http://127.0.0.1:1", "bogus")["ok"]


def test_send_command_to_fake_server():
    import socket

    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    got: list[bytes] = []

    def serve() -> None:
        c, _ = srv.accept()
        req = b""
        while b"\r\n\r\n" not in req:
            req += c.recv(1024)
        key = [ln.split(b": ")[1] for ln in req.split(b"\r\n") if ln.lower().startswith(b"sec-websocket-key")][0]
        acc = jarvis.expected_accept(key.decode()).encode()
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nSec-WebSocket-Accept: " + acc + b"\r\n\r\n")
        c.settimeout(2)
        try:
            while True:
                d = c.recv(1024)
                if not d:
                    break
                got.append(d)
        except OSError:
            pass
        c.close()

    t = threading.Thread(target=serve, daemon=True)
    t.start()
    try:
        r = jarvis.send_command(f"http://127.0.0.1:{port}", "mode", "off")
        t.join(3)
    finally:
        srv.close()
    assert r == {"ok": True, "message": ""}
    data = b"".join(got)
    assert data[0] == 0x81
    ln = data[1] & 0x7F
    mask = data[2:6]
    assert bytes(b ^ mask[i % 4] for i, b in enumerate(data[6:6 + ln])) == b'{"type": "mode", "value": "off"}'


def test_launch_app_needs_config(tmp_path):
    assert not jarvis.launch_app("")["ok"]
    assert not jarvis.launch_app(str(tmp_path))["ok"]


def test_app_dir_default_hidden():
    assert Config().jarvis.app_dir == ""


def test_crash_hooks(tmp_path, caplog):
    from ultimate_overlay import __main__ as m

    old_exc, old_thr = sys.excepthook, threading.excepthook
    try:
        path = tmp_path / "logs" / "crash.log"
        assert m.install_crash_hooks(path)
        assert faulthandler.is_enabled() and path.is_file()
        with caplog.at_level(logging.CRITICAL, logger="ultimate_overlay.crash"):
            def boom() -> None:
                raise RuntimeError("worker boom")

            t = threading.Thread(target=boom, name="w1")
            t.start()
            t.join()
            try:
                raise ValueError("main boom")
            except ValueError:
                sys.excepthook(*sys.exc_info())
        text = caplog.text
        assert "worker boom" in text and "w1" in text and "main boom" in text
    finally:
        sys.excepthook, threading.excepthook = old_exc, old_thr
        faulthandler.disable()
        if m._crash_file:
            m._crash_file.close()
            m._crash_file = None
