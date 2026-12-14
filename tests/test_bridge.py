"""Status server for Jarvis, phone notifications, drive controller limits."""
import json
import urllib.error
import urllib.request

import pytest

from ultimate_overlay import config as cfgmod
from ultimate_overlay import phone, status_server
from ultimate_overlay.config import AlertsConfig
from ultimate_overlay.health import CRIT, WARN, collect, level_of


# --- status server ----------------------------------------------------------------------------------

def test_host_allowed():
    for ok in ("127.0.0.1", "127.0.0.1:8766", "localhost", "LOCALHOST:1"):
        assert status_server.host_allowed(ok)
    for bad in (None, "", "evil.com", "127.0.0.1.evil.com", "localhost:abc", "127.0.0.1:80:90", "[::1]:1"):
        assert not status_server.host_allowed(bad)


def test_build_status_hides_processes_and_history():
    sample = {"cpu": {"percent": 5}, "history": {"cpu": [1]}, "top": [{"name": "game.exe"}], "light": True}
    doc = status_server.build_status(sample, None, now=12.5)
    assert doc == {"ok": True, "time": 12.5, "sensors": {"cpu": {"percent": 5}, "light": True}, "health": None}
    assert "game.exe" not in json.dumps(doc)
    assert status_server.build_status(None, {"status": "ok"}, now=1)["sensors"] == {}


def test_route_codes():
    prov = lambda: {"ok": True}  # noqa: E731
    assert status_server.route("GET", "/status", "127.0.0.1:8766", prov)[0] == 200
    assert status_server.route("GET", "/status?x=1", "localhost", prov)[0] == 200
    assert status_server.route("GET", "/other", "localhost", prov)[0] == 404
    assert status_server.route("POST", "/status", "localhost", prov)[0] == 405
    assert status_server.route("GET", "/status", "evil.com", prov)[0] == 403
    assert status_server.route("POST", "/status", "evil.com", prov)[0] == 403

    def boom():
        raise RuntimeError("x")

    assert status_server.route("GET", "/status", "localhost", boom)[0] == 500
    assert "Access-Control-Allow-Origin" not in status_server.route("GET", "/status", "localhost", prov)[2]


def test_show_route_needs_post_loopback_and_the_header():
    prov = lambda: {"ok": True}  # noqa: E731
    shown = []
    show = lambda: shown.append(1)  # noqa: E731
    hdr = {status_server.SHOW_HEADER: "show"}
    assert status_server.route("POST", "/show", "127.0.0.1:8766", prov, show, hdr)[0] == 204 and shown == [1]
    assert status_server.route("GET", "/show", "127.0.0.1:8766", prov, show, hdr)[0] == 405
    assert status_server.route("POST", "/show", "evil.com", prov, show, hdr)[0] == 403
    assert status_server.route("POST", "/show", "localhost", prov, show, {})[0] == 403  # a web page cannot add it
    assert status_server.route("POST", "/show", "localhost", prov, None, hdr)[0] == 404
    assert shown == [1]


def test_server_serves_status_on_free_port():
    srv = status_server.StatusServer(0, lambda: {"ok": True, "sensors": {"cpu": {"percent": 1}}})
    assert srv.start()
    try:
        base = f"http://127.0.0.1:{srv.port}"
        with urllib.request.urlopen(base + "/status", timeout=3) as r:
            assert r.status == 200 and json.loads(r.read())["sensors"]["cpu"]["percent"] == 1
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(base + "/nope", timeout=3)
        assert e.value.code == 404
        req = urllib.request.Request(base + "/status", data=b"{}", method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=3)
        assert e.value.code == 405
        req = urllib.request.Request(base + "/status", headers={"Host": "evil.com"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=3)
        assert e.value.code == 403
    finally:
        srv.stop()


def test_server_survives_busy_port():
    first = status_server.StatusServer(0, dict)
    assert first.start()
    try:
        assert not status_server.StatusServer(first.port, dict).start()
    finally:
        first.stop()


# --- phone ------------------------------------------------------------------------------------------

def ev(level, text="t", kind="raised"):
    return {"kind": kind, "level": level, "text": text, "key": "k", "t": 0}


def test_phone_select_by_level_and_kind():
    events = [ev("warn", "a"), ev("crit", "b"), ev("crit", "c", "cleared"), ev("crit", "d", "reminder")]
    assert [e["text"] for e in phone.select(events, "crit")] == ["b", "d"]
    assert [e["text"] for e in phone.select(events, "warn")] == ["a", "b", "d"]


def test_phone_sends_only_temperatures_by_default():
    def e(key, text):
        return {"kind": "raised", "level": "crit", "text": text, "key": key, "t": 0}
    events = [e("ram", "RAM 98 %"), e("gpu.RTX 5070.vram", "VRAM"), e("cpu.power", "power"),
              e("cpu.temp", "CPU 96 °C"), e("gpu.RTX 5070.temp", "GPU 91 °C"), e("gpu.RTX 5070.hotspot", "hotspot"),
              e("temp.Drive", "disk"), e("gpu.RTX 5070.throttle", "throttling due to temperature")]
    assert [x["text"] for x in phone.select(events, "crit")] == [
        "CPU 96 °C", "GPU 91 °C", "hotspot", "disk", "throttling due to temperature"]
    assert len(phone.select(events, "crit", temps_only=False)) == len(events)


def test_phone_payload():
    assert phone.payload([]) is None
    p = phone.payload([ev("warn", "A"), ev("crit", "B"), ev("crit", "B")])
    assert p == {"title": "Hardware: critical", "body": "B; A", "level": "crit", "source": "overlay"}
    assert phone.payload([ev("warn", "A")])["title"] == "Hardware: attention"
    long = phone.payload([ev("crit", "x" * 500)])
    assert len(long["body"]) <= 300 and len(long["title"]) <= 80


def test_phone_url_must_be_loopback():
    assert phone.allowed_url("http://127.0.0.1:8765") and phone.allowed_url("http://localhost:8765")
    assert not phone.allowed_url("http://example.com") and not phone.allowed_url("https://127.0.0.1")
    assert not phone.notify_events([ev("crit")], "http://example.com", "crit", spawn=lambda f: f())


def test_phone_send_uses_opener_and_survives_errors():
    seen = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b"{}"

    def opener(req, timeout):
        seen.update(url=req.full_url, data=json.loads(req.data), method=req.get_method(), timeout=timeout)
        return Resp()

    jobs = []
    assert phone.notify_events([ev("crit", "B")], "http://127.0.0.1:8765/", "crit", opener, jobs.append)
    assert not seen  # nothing sent from the calling thread
    jobs[0]()
    assert seen["url"] == "http://127.0.0.1:8765/api/notify" and seen["method"] == "POST" and seen["timeout"] == 3.0
    assert seen["data"]["source"] == "overlay"
    assert not phone.notify_events([ev("warn")], "http://127.0.0.1:8765", "crit", opener, jobs.append)

    def broken(req, timeout):
        raise OSError("down")

    assert phone.send("http://127.0.0.1:8765", {"a": 1}, broken) is False


# --- config and drive controller limits -------------------------------------------------------------

def test_config_new_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[server]\nport = 0\nenabled = false\n[alerts]\nphone = false\nphone_level = "warn"\n', "utf-8")
    cfg = cfgmod.load(p)
    assert cfg.server.port == 0 and not cfg.server.enabled and not cfg.alerts.phone and cfg.alerts.phone_level == "warn"
    p.write_text('[alerts]\nphone_level = "info"\n', "utf-8")
    with pytest.raises(ValueError):
        cfgmod.load(p)
    assert cfgmod.load(tmp_path / "none.toml").server.port == 8766


def test_drive_controller_limits():
    s = {"cpu": {}, "ram": {}, "gpus": [], "temps": [{"name": "KINGSTON controller", "temp_c": 74, "kind": "drive_ctrl"}]}
    checks, _ = collect(s, AlertsConfig())
    assert [level_of(c) for c in checks] == [0] and checks[0].group == "drive controllers"  # 74 < 85: a normal controller
    s["temps"][0]["temp_c"] = 90
    assert level_of(collect(s, AlertsConfig())[0][0]) == WARN
    s["temps"][0]["temp_c"] = 96
    assert level_of(collect(s, AlertsConfig())[0][0]) == CRIT


def test_banner_only_for_temperatures():
    from ultimate_overlay.app import banner_alerts
    alerts = [{"key": "ram", "text": "RAM 96 %"}, {"key": "gpu.RTX 5070.vram", "text": "VRAM 97 %"},
              {"key": "gpu.RTX 5070.temp", "text": "GPU 88 °C"}]
    assert [a["text"] for a in banner_alerts(alerts, True)] == ["GPU 88 °C"]
    assert banner_alerts(alerts[:2], True) == []          # only fill alerts: no banner at all
    assert len(banner_alerts(alerts, False)) == 3
