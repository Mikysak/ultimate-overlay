"""Localization: locale files stay in sync, t() fallback / formatting, auto detection, language-independent logic."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from ultimate_overlay import i18n, banner, phone
from ultimate_overlay.config import AlertsConfig, Config, load
from ultimate_overlay.health import CRIT, WARN, HealthMonitor, collect, level_of
from ultimate_overlay.layout import Layout, SECTIONS

LOCALES = Path(i18n.LOCALES_DIR)
PARAM = re.compile(r"\{(\w+)\}")


def read(lang):
    return json.loads((LOCALES / f"{lang}.json").read_text(encoding="utf-8"))


def test_every_locale_has_the_english_keys_and_parameters():
    en = read("en")
    for lang in i18n.available():
        other = read(lang)
        assert set(other) == set(en), (lang, set(en) ^ set(other))
        for k in en:
            assert set(PARAM.findall(other[k])) == set(PARAM.findall(en[k])), (lang, k)
            assert other[k].strip(), (lang, k)


def test_czech_uses_diacritics():
    assert read("cs")["ui.health.ok"] == "Vše v pořádku"


def test_t_formats_and_falls_back(monkeypatch):
    assert i18n.load("cs") == "cs" and i18n.t("ui.health.since", time="10:00") == "od 10:00"
    i18n._strings.pop("ui.health.ok")  # a missing key falls back to English
    assert i18n.t("ui.health.ok") == "All OK"
    assert i18n.t("no.such.key") == "no.such.key"
    assert i18n.load("klingon") == "en" and i18n.load(None) == "en"
    assert i18n.t("ui.cpu.thread", n=2, pct=5) == "Thread 2: 5 %"
    assert i18n.t("ui.cpu.thread") == "Thread {n}: {pct} %"  # missing params do not crash


def test_english_file_is_read_only_when_needed():
    i18n._cache.clear()
    i18n.load("cs")
    i18n.t("ui.health.ok")
    assert "en" not in i18n._cache
    i18n._strings.pop("ui.health.ok")
    i18n.t("ui.health.ok")
    assert "en" in i18n._cache


@pytest.mark.parametrize("lang_id, expected", [(0x0405, "cs"), (0x0409, "en"), (0x0407, "en"), (0x0005, "cs")])
def test_auto_follows_windows_ui_language(monkeypatch, lang_id, expected):
    import ctypes

    fake = SimpleNamespace(kernel32=SimpleNamespace(GetUserDefaultUILanguage=lambda: lang_id))
    monkeypatch.setattr(ctypes, "windll", fake, raising=False)
    assert i18n.system_language() == expected and i18n.load("auto") == expected


def test_auto_without_windll_is_english(monkeypatch):
    import ctypes

    monkeypatch.delattr(ctypes, "windll", raising=False)
    assert i18n.load("auto") == "en"


def test_config_language(tmp_path, caplog):
    assert Config().ui.language == "en"
    p = tmp_path / "c.toml"
    p.write_text('[ui]\nlanguage = "cs"\n', encoding="utf-8")
    assert load(p).ui.language == "cs"
    p.write_text('[ui]\nlanguage = "xx"\n', encoding="utf-8")
    with caplog.at_level("WARNING"):
        assert load(p).ui.language == "en"
    assert "xx" in caplog.text


def test_language_choice_is_saved_in_the_layout_file(tmp_path):
    lay = Layout(tmp_path / "l.json")
    assert lay.language is None and not lay.set_language("klingon") and not lay.set_language(3)
    assert lay.set_language("cs") and lay.save()
    assert Layout(tmp_path / "l.json").load().language == "cs"
    (tmp_path / "bad.json").write_text('{"language": "zz"}', encoding="utf-8")
    assert Layout(tmp_path / "bad.json").load().language is None


SAMPLE = {"cpu": {"temp_c": 80.0, "percent": 5.0, "power_w": 200},
          "ram": {"percent": 99},
          "gpus": [{"name": "NVIDIA GeForce RTX 5070", "temp_c": 90, "percent": 5, "fan_percent": 0, "power_w": 400,
                    "power_limit_w": 250, "mem_used_mb": 12000, "mem_total_mb": 12000, "hotspot_c": 99.0,
                    "extra_temps": [{"id": "memory", "name": "memory", "temp_c": 80.0}],
                    "throttle": ["temp_hw", "power_brake"], "temp_limit_c": 87}],
          "temps": [{"id": "gpu_hotspot", "name": "GPU: hotspot", "temp_c": 100, "kind": "gpu"},
                    {"id": "ctrl:x", "name": "X controller", "temp_c": 90, "kind": "drive_ctrl"}]}


def keys_and_levels(lang):
    i18n.load(lang)
    checks, missing = collect(SAMPLE, AlertsConfig())
    return [(c.key, level_of(c)) for c in checks], missing, checks


def test_health_logic_does_not_depend_on_the_language():
    en_keys, en_missing, _ = keys_and_levels("en")
    cs_keys, cs_missing, cs_checks = keys_and_levels("cs")
    assert en_keys == cs_keys and len(en_missing) == len(cs_missing)
    assert dict(cs_keys)["gpu.RTX 5070.throttle"] == CRIT  # thermal reason found without the English words
    assert any("zpomal" in c.title or "snižuje" in c.text for c in cs_checks)


def test_health_strings_are_translated():
    _, _, checks = keys_and_levels("cs")
    assert "Procesor má 80 °C" in [c.text for c in checks if c.key == "cpu.idle_heat"][0]
    m = HealthMonitor(sustain_s=0)
    m.update(checks, 0)
    assert m.snapshot()["watched"] and all("temperature" not in w for w in m.snapshot()["watched"])


@pytest.mark.parametrize("lang", ["en", "cs"])
def test_python_strings_resolve_in_both_languages(lang):
    i18n.load(lang)
    en = read("en")
    pay = banner.banner_payload([{"level": "crit", "text": "x"}] + [{"level": "warn", "text": str(i)} for i in range(6)])
    assert pay["title"] == i18n.t("alert.title.crit") and pay["title"] != "alert.title.crit"
    assert pay["lines"][-1]["text"] != "alert.more" and "alert.more" not in pay["lines"][-1]["text"]
    assert phone.payload([{"level": "warn", "text": "A"}])["title"] == i18n.t("alert.title.warn")
    info = Layout(Path("nonexistent.json")).info()
    assert [s["title"] for s in info["sections"]] == [i18n.t("section." + s) for s in SECTIONS]
    for key in en:
        assert i18n.t(key) != key or key == "ui.title" or en[key] == key
    from ultimate_overlay import jarvis, media

    assert jarvis.send_command("http://127.0.0.1:1", "bogus")["message"] == i18n.t("jarvis.not_allowed")
    assert jarvis.send_command("http://example.com", "stop")["message"] == i18n.t("jarvis.loopback")
    assert media.app_name("Microsoft.ZuneVideo_8wekyb3d8bbwe!x") == i18n.t("media.app.movies_tv")
    assert media.app_name("") == i18n.t("media.app.player")


def test_every_data_i18n_key_in_the_page_exists():
    html = (Path(i18n.LOCALES_DIR).parent / "ui" / "index.html").read_text(encoding="utf-8")
    used = set(re.findall(r'data-i18n(?:-title)?="([\w.]+)"', html)) | set(re.findall(r'\bt\("([\w.]+)"', html))
    assert used and used <= set(read("en")), used - set(read("en"))


def test_every_key_used_in_python_exists():
    root = Path(i18n.LOCALES_DIR).parent
    used = set()
    for f in root.rglob("*.py"):
        used |= set(re.findall(r'\bt\("([a-z_]+(?:\.[a-z_]+)+)"', f.read_text(encoding="utf-8")))
    assert used and used <= set(read("en")), used - set(read("en"))
