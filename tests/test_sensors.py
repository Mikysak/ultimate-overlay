"""Sensor logic with synthetic data: GPU counter aggregation, HWiNFO shared-memory parsing, rates."""
import struct

import pytest

from ultimate_overlay.sensors import gpu, hwinfo, nvapi
from ultimate_overlay.sensors.system import rate

RTX, IGPU = 0x153E8, 0x16995


def test_luid_of():
    assert gpu.luid_of("pid_10192_luid_0x00000000_0x000153E8_phys_0_eng_0_engtype_3D") == RTX
    assert gpu.luid_of("luid_0x00000001_0x00000002_phys_0") == (1 << 32) | 2
    assert gpu.luid_of("nonsense") is None


def test_utilization_is_the_busiest_engine_summed_over_processes():
    samples = {
        "pid_1_luid_0x00000000_0x000153E8_phys_0_eng_0_engtype_3D": 30.0,
        "pid_2_luid_0x00000000_0x000153E8_phys_0_eng_0_engtype_3D": 25.0,   # same engine, another process
        "pid_1_luid_0x00000000_0x000153E8_phys_0_eng_5_engtype_VideoDecode": 40.0,
        "pid_3_luid_0x00000000_0x00016995_phys_0_eng_0_engtype_3D": 3.0,
        "pid_4_luid_0x00000000_0x000153E8_phys_0_eng_1_engtype_Compute": 80.0,
        "pid_5_luid_0x00000000_0x000153E8_phys_0_eng_1_engtype_Compute": 80.0,  # 160 -> capped
    }
    assert gpu.aggregate_utilization(samples) == {RTX: 100.0, IGPU: 3.0}
    del samples["pid_4_luid_0x00000000_0x000153E8_phys_0_eng_1_engtype_Compute"]
    del samples["pid_5_luid_0x00000000_0x000153E8_phys_0_eng_1_engtype_Compute"]
    assert gpu.aggregate_utilization(samples)[RTX] == 55.0


def test_memory_and_merge_prefer_nvml_for_nvidia_and_keep_amd_from_counters():
    mem = gpu.aggregate_memory({"luid_0x00000000_0x000153E8_phys_0": 10 * 2**30,
                                "luid_0x00000000_0x00016995_phys_0": 72 * 2**20})
    adapters = {RTX: {"name": "NVIDIA GeForce RTX 5070", "vendor": gpu.VENDOR_NVIDIA, "total_mb": 11943},
                IGPU: {"name": "AMD Radeon(TM) Graphics", "vendor": gpu.VENDOR_AMD, "total_mb": 486}}
    nv = [{"name": "NVIDIA GeForce RTX 5070", "percent": 42.0, "mem_used_mb": 10300, "mem_total_mb": 12227,
           "temp_c": 61, "power_w": 180, "fan_percent": 35}]
    rows = gpu.merge(adapters, {RTX: 40.0, IGPU: 3.0}, mem, nv)
    assert [r["name"] for r in rows] == ["NVIDIA GeForce RTX 5070", "AMD Radeon(TM) Graphics"]
    assert rows[0]["percent"] == 42.0 and rows[0]["temp_c"] == 61 and rows[0]["mem_total_mb"] == 12227
    assert rows[1] == {"name": "AMD Radeon(TM) Graphics", "vendor": "AMD", "percent": 3.0, "mem_used_mb": 72,
                       "mem_total_mb": 486, "temp_c": None, "power_w": None, "fan_percent": None}


def test_merge_without_nvml_and_with_an_unlisted_nvidia_card():
    adapters = {7: {"name": "AMD Radeon RX 7800 XT", "vendor": gpu.VENDOR_AMD, "total_mb": 16000}}
    rows = gpu.merge(adapters, {7: 77.0}, {7: 8 * 2**30}, [])
    assert rows[0]["percent"] == 77.0 and rows[0]["mem_used_mb"] == 8192 and rows[0]["temp_c"] is None
    rows = gpu.merge({}, {}, {}, [{"name": "NVIDIA X", "percent": 1.0}])
    assert rows == [{"vendor": "NVIDIA", "name": "NVIDIA X", "percent": 1.0}]


def test_nvapi_slot_layouts():
    rtx5070 = [255.0, 45.5, 50.0] + [255.0] * 14  # as read on this PC: slot 1 = core, slot 2 = memory junction
    assert nvapi.interpret(rtx5070) == (None, [{"id": "memory", "name": "memory", "temp_c": 50.0}])  # no hot spot on RTX 50
    rtx40 = [60.0, 72.3] + [255.0] * 7 + [68.0]  # slot 0 = core (comes from NVML), 1 = hot spot, 9 = memory
    assert nvapi.interpret(rtx40) == (72.3, [{"id": "memory", "name": "memory", "temp_c": 68.0}])
    assert nvapi.interpret([255.0, 255.0, 0.0]) == (None, []) and nvapi.interpret([]) == (None, [])
    assert nvapi.interpret([255.0, 40.0, 41.0, 42.0])[1][1] == {"id": "sensor3", "name": "sensor 3", "temp_c": 42.0}


# --- HWiNFO ----------------------------------------------------------------------------------------

def _name(text: str, size: int = 128) -> bytes:
    return text.encode("latin-1").ljust(size, b"\0")


TRANSLATED = {"Drive Temperature": "Teplota disku", "CPU Package Power": "Celkova spotreba CPU",
              "GPU Memory Junction Temperature": "Teplota spojeni pameti GPU"}


def build_shared_memory(sensors: list[str], readings: list[tuple], signature: bytes = b"HWiS") -> bytes:
    """Same layout HWiNFO publishes; `readings` = (type, sensor index, label, unit, value)."""
    s_size, r_size = 264, 316
    s_off = 44
    r_off = s_off + s_size * len(sensors)
    head = hwinfo.HEADER.pack(signature, 2, 1, 0, s_off, s_size, len(sensors), r_off, r_size, len(readings))
    body = b"".join(struct.pack("<II", i, 0) + _name(n) + _name("") for i, n in enumerate(sensors))
    for rtype, sidx, label, unit, value in readings:
        user = TRANSLATED.get(label, "")  # HWiNFO translates the user label, never the original one
        body += (struct.pack("<III", rtype, sidx, 0) + _name(label) + _name(user) + _name(unit, 16)
                 + struct.pack("<dddd", value, value, value, value))
    return head + body


def test_hwinfo_parse_and_summary():
    buf = build_shared_memory(
        ["CPU [#0]: AMD Ryzen 5 7600X: Enhanced", "S.M.A.R.T.: Samsung SSD 990 PRO 2TB (S5H9NS0R) [C:, E:]",
         "GIGABYTE B650 (ITE IT8689E)"],
        [(hwinfo.TYPE_TEMP, 0, "CPU (Tctl/Tdie)", "°C", 58.4),
         (hwinfo.TYPE_TEMP, 0, "CPU Die (average)", "°C", 55.0),
         (hwinfo.TYPE_POWER, 0, "CPU Package Power", "W", 41.7),
         (hwinfo.TYPE_TEMP, 2, "Motherboard", "°C", 36.0),
         (hwinfo.TYPE_TEMP, 1, "Drive Temperature", "°C", 44.0),
         (hwinfo.TYPE_TEMP, 1, "Drive Temperature 3", "°C", 74.0),  # controller hot spot: not the drive's limit
         (hwinfo.TYPE_FAN, 2, "CPU", "RPM", 900.0),
         (hwinfo.TYPE_TEMP, 2, "Temperature 5", "°C", 200.0)])
    readings = hwinfo.parse(buf)
    assert len(readings) == 8 and readings[0]["sensor"].startswith("CPU [#0]")
    assert readings[3]["label"] == "Motherboard" and readings[4]["label"] == "Drive Temperature"  # English
    assert readings[0]["unit"] == "°C" and readings[0]["value"] == pytest.approx(58.4)
    out = hwinfo.summarize(readings)
    assert out["cpu_temp_c"] == 58.4 and out["cpu_power_w"] == 42
    assert out["temps"] == [{"name": "Samsung SSD 990 PRO 2TB", "temp_c": 44, "kind": "drive"},
                            {"name": "Motherboard", "temp_c": 36, "kind": "board"},
                            {"id": "ctrl:S.M.A.R.T.: Samsung SSD 990 PRO 2TB (S5H9NS0R) [C:, E:]", "name": "Samsung SSD 990 PRO controller", "temp_c": 74, "kind": "drive_ctrl"}]


def test_hwinfo_drive_controller_takes_hottest_secondary_sensor_per_drive():
    buf = build_shared_memory(
        ["S.M.A.R.T.: KINGSTON SFYRD2000G (50026B73) [F:]", "S.M.A.R.T.: Other SSD (X1) [D:]"],
        [(hwinfo.TYPE_TEMP, 0, "Drive Temperature", "°C", 45.0),
         (hwinfo.TYPE_TEMP, 0, "Drive Temperature 2", "°C", 60.0),
         (hwinfo.TYPE_TEMP, 0, "Drive Temperature 3", "°C", 74.0),
         (hwinfo.TYPE_TEMP, 1, "Drive Temperature", "°C", 30.0)])  # no secondary sensors: no controller item
    temps = hwinfo.summarize(hwinfo.parse(buf))["temps"]
    assert any(t["name"] == "KINGSTON SFYRD2000G controller" and t["temp_c"] == 74 and t["kind"] == "drive_ctrl"
               for t in temps)
    assert [t["kind"] for t in temps].count("drive_ctrl") == 1
    assert [t["kind"] for t in temps].count("drive") == 2


def test_hwinfo_gpu_hot_spot_and_memory_temperatures():
    buf = build_shared_memory(
        ["GPU [#0]: NVIDIA GeForce RTX 4070", "S.M.A.R.T.: Samsung SSD"],
        [(hwinfo.TYPE_TEMP, 1, "Drive Temperature", "°C", 40.0),
         (hwinfo.TYPE_TEMP, 0, "GPU Temperature", "°C", 62.0),  # the core: comes from the vendor library
         (hwinfo.TYPE_TEMP, 0, "GPU Hot Spot Temperature", "°C", 75.4),
         (hwinfo.TYPE_TEMP, 0, "GPU Memory Junction Temperature", "°C", 70.0)])
    temps = hwinfo.summarize(hwinfo.parse(buf))["temps"]
    assert temps == [{"id": "gpu_hotspot", "name": "GPU: hotspot", "temp_c": 75, "kind": "gpu"},
                     {"id": "gpu_memory", "name": "GPU: memory", "temp_c": 70, "kind": "gpu"},
                     {"name": "Samsung SSD", "temp_c": 40, "kind": "drive"}]


def test_hwinfo_cpu_temp_fallbacks_and_missing():
    buf = build_shared_memory(["CPU [#0]: Intel Core"], [(hwinfo.TYPE_TEMP, 0, "CPU Package", "°C", 71.0)])
    assert hwinfo.summarize(hwinfo.parse(buf))["cpu_temp_c"] == 71.0
    buf = build_shared_memory(["GPU"], [(hwinfo.TYPE_TEMP, 0, "GPU Temperature", "°C", 60.0)])
    assert hwinfo.summarize(hwinfo.parse(buf))["cpu_temp_c"] is None


def test_hwinfo_rejects_dead_or_truncated_memory():
    with pytest.raises(ValueError):
        hwinfo.parse(build_shared_memory(["x"], [], signature=b"DEAD"))
    with pytest.raises(ValueError):
        hwinfo.parse(b"\0" * 10)
    good = build_shared_memory(["CPU"], [(hwinfo.TYPE_TEMP, 0, "CPU (Tctl/Tdie)", "°C", 50.0)] * 3)
    assert len(hwinfo.parse(good[:-400])) == 1  # a short buffer yields what fits, never an exception


def test_hwinfo_is_started_through_its_task_only_when_needed():
    calls = []

    def run(code):
        def _run(cmd):
            calls.append(cmd)
            return code
        return _run

    assert hwinfo.ensure_running("", lambda: False, run(0)) == "off" and calls == []
    assert hwinfo.ensure_running("Ultimate Overlay HWiNFO", lambda: True, run(0)) == "running" and calls == []
    assert hwinfo.ensure_running(" Ultimate Overlay HWiNFO ", lambda: False, run(0)) == "started"
    assert calls == [["schtasks", "/run", "/tn", "Ultimate Overlay HWiNFO"]]
    assert hwinfo.ensure_running("x", lambda: False, run(1)) == "no-task"  # setup script was not run yet

    def boom(cmd):
        raise OSError("no schtasks")

    assert hwinfo.ensure_running("x", lambda: False, boom) == "failed"


# --- rates -----------------------------------------------------------------------------------------

def test_rate():
    assert rate(None, 1000, 1.0) == 0.0
    assert rate(1000, 3000, 2.0) == 1000.0
    assert rate(5000, 100, 1.0) == 0.0  # counter reset
    assert rate(1, 2, 0.0) == 0.0
