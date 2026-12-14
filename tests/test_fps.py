"""PresentMon FPS: CSV parsing, the sliding-window maths (with and without frame generation), the process lifecycle
(fake runner, no real PresentMon) and the permission-denied state."""
from __future__ import annotations

import queue
import time

import pytest

from ultimate_overlay import fps
from ultimate_overlay.fps import (FpsAggregator, FpsMonitor, Frame, LineDecoder, build_args, choose_target, is_generated,
                                  parse_header, parse_row, permission_denied)

HEADER = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,PresentMode,"
          "FrameType,CPUStartTime,MsBetweenSimulationStart,MsBetweenPresents,MsBetweenDisplayChange,MsInPresentAPI")


def row(ftype: str, presents: float | str, display: float | str, pid: int = 4242) -> str:
    return (f"game.exe,{pid},0x1,DXGI,0,0,1,Hardware: Independent Flip,{ftype},1.0,NA,{presents},{display},0.1")


def plain_csv(n: int = 120, ms: float = 16.6667) -> list[str]:
    return [row("Application", ms, ms) for _ in range(n)]


def fg_csv(n: int = 120, ms: float = 16.6667, kind: str = "AMD AFMF") -> list[str]:
    """Frame generation: every rendered frame is followed by a generated one, the display changes twice as often."""
    out = []
    for _ in range(n):
        out.append(row("Application", ms, ms / 2))
        out.append(row(kind, ms, ms / 2))
    return out


def feed(agg: FpsAggregator, lines: list[str], now: float = 100.0) -> None:
    header = parse_header(HEADER)
    assert header is not None
    for line in lines:
        frame = parse_row(line, header)
        assert frame is not None
        agg.add(frame, now)


# --- parsing
def test_header_and_row_parsing():
    header = parse_header("\ufeff" + HEADER)
    assert header and header["MsBetweenPresents"] == 11 and header["FrameType"] == 8
    assert parse_header("Application,ProcessID") is None and parse_header("") is None
    f = parse_row(row("Application", 16.5, 16.7), header)
    assert f == Frame(False, 16.5, 16.7) and f.app == "game.exe" and f.pid == 4242
    assert parse_row(row("Intel XeSS-FG", "8.0", "NA"), header) == Frame(True, 8.0, None, None, "xess")
    assert parse_row("", header) is None


def test_frame_type_values_of_presentmon_2_6():
    assert not is_generated("Application") and not is_generated("Unspecified") and not is_generated("Unknown")
    assert is_generated("AMD AFMF") and is_generated("Intel XeSS-FG")


def test_utf16_stream_in_odd_chunks_and_utf8_fallback():
    text = (HEADER + "\r\n" + row("Application", 16.0, 16.0) + "\r\n").encode("utf-16-le")
    data = b"\xff\xfe" + text
    dec, lines = LineDecoder(), []
    for i in range(0, len(data), 7):  # splits inside a UTF-16 unit and inside the BOM-less start
        lines += dec.feed(data[i:i + 7])
    assert len(lines) == 2 and lines[0].startswith("Application,") and lines[1].endswith("0.1")
    utf8 = LineDecoder().feed((HEADER + "\n" + row("Application", 1, 1) + "\n").encode())
    assert len(utf8) == 2
    assert LineDecoder().feed(b"\xff") == []  # a single byte: wait for more


# --- maths
def test_plain_60_fps_shows_one_number():
    agg = FpsAggregator()
    feed(agg, plain_csv())
    r = agg.reading(100.5)
    assert r.displayed == pytest.approx(60.0, abs=0.2) and r.real is None and not r.generated
    assert r.low1 == pytest.approx(60.0, abs=0.2)


def test_frame_generation_splits_displayed_and_real():
    for kind in ("AMD AFMF", "Intel XeSS-FG"):
        agg = FpsAggregator()
        feed(agg, fg_csv(kind=kind))
        r = agg.reading(100.5)
        assert r.generated and r.displayed == pytest.approx(120.0, abs=0.5), kind
        assert r.real == pytest.approx(60.0, abs=0.5), kind
        assert r.low1 == pytest.approx(60.0, abs=0.5)  # computed from the real frames only


def test_dropped_frames_do_not_count_as_displayed_and_na_is_tolerated():
    agg = FpsAggregator()
    lines = []
    for i in range(120):
        lines.append(row("Application", 16.6667, "NA" if i % 4 == 0 else 22.2222))  # a quarter never reached the screen
    feed(agg, lines)
    r = agg.reading(100.0)
    assert r.displayed == pytest.approx(45.0, abs=0.5)  # 90 displayed frames per 90 x 22.2 ms


def test_only_the_last_second_counts():
    agg = FpsAggregator()
    feed(agg, plain_csv(300, ms=33.3333) + plain_csv(100, ms=10.0))  # 30 fps, then 100 fps
    assert agg.reading(100.0).displayed == pytest.approx(100.0, abs=1.0)


def test_stale_and_empty_readings():
    agg = FpsAggregator()
    assert agg.reading(0).displayed is None
    feed(agg, plain_csv(), now=100.0)
    assert agg.reading(100.0).displayed is not None
    assert agg.reading(100.0 + fps.STALE_S + 0.1).displayed is None  # the game stopped presenting


def test_one_percent_low_sees_the_stutters():
    agg = FpsAggregator()
    lines = []
    for i in range(300):
        slow = i % 100 == 50  # 3 hitches of 100 ms among 300 frames (1 % of 300 = 3 worst frames)
        lines.append(row("Application", 100.0 if slow else 10.0, 100.0 if slow else 10.0))
    feed(agg, lines)
    r = agg.reading(100.0)
    assert r.low1 == pytest.approx(10.0, abs=0.5)  # 1000 / 100 ms
    short = FpsAggregator()
    feed(short, plain_csv(10))
    assert short.reading(100.0).low1 is None  # too few frames for a 1 % figure


def test_without_display_column_the_present_rate_is_used():
    header = parse_header("Application,ProcessID,MsBetweenPresents")
    agg = FpsAggregator()
    for _ in range(100):
        agg.add(parse_row("game.exe,1,10.0", header), 5.0)
    assert agg.reading(5.0).displayed == pytest.approx(100.0, abs=1.0)


# --- command line
def test_command_line_never_elevates_and_targets_one_process():
    args = build_args("pm.exe", 123)
    assert args[:3] == ["pm.exe", "--process_id", "123"]
    for flag in ("--output_stdout", "--no_console_stats", "--track_frame_type", "--stop_existing_session",
                 "--terminate_on_proc_exit"):
        assert flag in args
    assert "--restart_as_admin" not in args and args[args.index("--session_name") + 1] == fps.SESSION_NAME


def test_permission_detection():
    assert permission_denied(6, "") and permission_denied(1, "error: failed to start trace session: access denied.")
    assert not permission_denied(0, "") and not permission_denied(3, "other")


def test_choose_target():
    mon = (0, 0, 1920, 1080)
    assert choose_target(mon, mon, "UnrealWindow", 50, own_pid=9) == 50  # covers its monitor: a game
    assert choose_target((100, 100, 900, 700), mon, "Chrome", 51, own_pid=9) is None  # windowed
    assert choose_target((100, 100, 900, 700), mon, "Chrome", 51, own_pid=9, any_window=True) == 51
    assert choose_target(mon, mon, "Progman", 52, own_pid=9, any_window=True) is None  # the desktop
    assert choose_target(mon, mon, "X", 9, own_pid=9) is None  # the overlay itself
    assert choose_target(None, None, "", 0, own_pid=9) is None


# --- lifecycle with a fake process
class FakeProc:
    def __init__(self, code: int = 0, err: str = "") -> None:
        self.q: queue.Queue[bytes] = queue.Queue()
        self.code, self.err, self.killed = code, err, False

    def push(self, text: str) -> None:
        self.q.put(text.encode("utf-16-le"))

    def push_bom(self) -> None:
        self.q.put(b"\xff\xfe")

    def end(self) -> None:
        self.q.put(b"")

    def read(self) -> bytes:
        try:
            return self.q.get(timeout=5)
        except queue.Empty:  # a test that never ended this fake process
            return b""

    def wait(self, timeout=None):
        return self.code

    def stderr_text(self) -> str:
        return self.err

    def kill(self) -> None:
        self.killed = True
        self.q.put(b"")


class Runner:
    def __init__(self, **kw) -> None:
        self.kw, self.calls, self.procs = kw, [], []

    def __call__(self, args):
        self.calls.append(args)
        proc = FakeProc(**self.kw)
        self.procs.append(proc)
        return proc


def wait_for(cond, timeout: float = 3.0) -> None:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError("condition not reached")


class Clock:
    def __init__(self) -> None:
        self.t = 100.0

    def __call__(self) -> float:
        return self.t


def test_lifecycle_start_restart_on_change_and_stop():
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    assert mon.state().status == "off"
    mon.set_target(None)
    assert not runner.calls  # no game: PresentMon does not run
    mon.set_target(10)
    mon.set_target(10)  # the same game: no second process
    assert len(runner.calls) == 1 and runner.calls[0][2] == "10" and mon.state().status == "starting"
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(plain_csv(120)) + "\r\n")
    wait_for(lambda: mon.state().status == "ok")
    wait_for(lambda: mon.state().reading.displayed is not None)
    assert mon.state().reading.displayed == pytest.approx(60.0, abs=0.5)
    mon.set_target(11)  # another foreground game: the old process dies, a new one starts
    assert p.killed and len(runner.calls) == 2 and runner.calls[1][2] == "11"
    assert mon.state().status == "starting" and mon.state().reading.displayed is None
    mon.set_target(None)
    assert runner.procs[1].killed and mon.state().status == "off" and mon.target() is None
    mon.stop()


def test_stale_reader_of_a_killed_process_cannot_touch_the_new_state():
    runner = Runner()
    mon = FpsMonitor("pm.exe", runner=runner, clock=Clock())
    mon.set_target(1)
    old = runner.procs[0]
    mon.set_target(2)
    old.push(HEADER + "\r\n" + row("Application", 10, 10) + "\r\n")  # arrives after the kill
    time.sleep(0.1)
    assert mon.state().status == "starting"


def test_permission_denied_state_and_no_retry_loop():
    runner = Runner(code=6, err="error: failed to start trace session: access denied.\n")
    clock = Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(7)
    runner.procs[0].end()
    wait_for(lambda: mon.state().status == "permission")
    clock.t += 60
    mon.set_target(7)
    assert len(runner.calls) == 1  # asking again would only fail again
    mon.set_target(None)
    mon.set_target(7)  # a new game: one more try (the user may have fixed it meanwhile)
    assert len(runner.calls) == 2


def test_unexpected_exit_is_retried_after_a_pause():
    runner, clock = Runner(code=1, err="boom"), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(7)
    runner.procs[0].end()
    wait_for(lambda: mon.state().status == "error")
    mon.set_target(7)
    assert len(runner.calls) == 1  # too soon
    clock.t += fps.RETRY_S + 0.1
    mon.set_target(7)
    assert len(runner.calls) == 2


def test_missing_executable_reports_missing(tmp_path):
    mon = FpsMonitor(tmp_path / "nope.exe")  # the real runner is never reached: the file does not exist
    mon.set_target(5)
    assert mon.state().status == "missing"
    mon.set_target(5)
    assert mon.state().status == "missing"
    mon.stop()


def test_failure_to_start_is_an_error_not_an_exception():
    def broken(args):
        raise OSError("no")

    mon = FpsMonitor("pm.exe", runner=broken, clock=Clock())
    mon.set_target(5)
    assert mon.state().status == "error"


# --- NVIDIA DLSS FG through PC Latency markers (MsBetweenSimulationStart)
def pcl_csv(n: int, display_ms: float, sim_ms: float | None, every: int = 1, quoted: bool = False) -> list[str]:
    """`every` presents share one real frame: only the first of each group carries the simulation interval."""
    out = []
    for i in range(n):
        sim = "NA" if sim_ms is None or i % every else f"{sim_ms}"
        cols = ["game.exe", "4242", "0x1", "DXGI", "0", "0", "1", "Hardware: Independent Flip", "Application", "1.0",
                sim, f"{display_ms}", f"{display_ms}", "0.1"]
        out.append(",".join(f'"{c}"' for c in cols) if quoted else ",".join(cols))
    return out


def test_pcl_absent_behaves_as_before():
    agg = FpsAggregator()
    feed(agg, pcl_csv(120, 7.0, None))
    r = agg.reading(100.5)
    assert r.real is None and not r.generated and r.displayed == pytest.approx(142.9, abs=0.5)


def test_reflex_without_frame_generation_is_one_number():
    agg = FpsAggregator()
    feed(agg, pcl_csv(150, 7.0, 7.0))
    r = agg.reading(100.5)
    assert r.real is None and not r.generated


def test_dlss_frame_generation_2x():
    agg = FpsAggregator()
    feed(agg, pcl_csv(300, 1000 / 140, 1000 / 70, every=2))
    r = agg.reading(100.5)
    assert r.generated and r.displayed == pytest.approx(140.0, abs=0.5) and r.real == pytest.approx(70.0, abs=0.5)


def test_dlss_multi_frame_generation_4x():
    agg = FpsAggregator()
    feed(agg, pcl_csv(480, 1000 / 240, 1000 / 60, every=4))
    r = agg.reading(100.5)
    assert r.generated and r.displayed == pytest.approx(240.0, abs=0.5) and r.real == pytest.approx(60.0, abs=0.5)


def test_pcl_quoted_csv_fields_and_too_few_values():
    agg = FpsAggregator()
    feed(agg, pcl_csv(300, 1000 / 140, 1000 / 70, every=2, quoted=True))
    assert agg.reading(100.5).real == pytest.approx(70.0, abs=0.5)
    few = FpsAggregator()  # 5 PCL values only: not enough
    feed(few, pcl_csv(5, 1000 / 140, 1000 / 70) + pcl_csv(200, 1000 / 140, None))
    assert few.reading(100.5).real is None


def test_afmf_frame_type_path_unchanged_with_pcl_column():
    agg = FpsAggregator()
    feed(agg, fg_csv(kind="AMD AFMF"))
    r = agg.reading(100.5)
    assert r.generated and r.real == pytest.approx(60.0, abs=0.5)


def test_command_line_tracks_pc_latency():
    assert "--track_pc_latency" in build_args("pm.exe", 1)


# --- technologies, stacking and Lossless Scaling (synthetic multi-process fixtures)
def mrow(app: str, pid: int, ftype: str, presents: float | str, display: float | str, sim: float | str = "NA") -> str:
    return f"{app},{pid},0x1,DXGI,0,0,1,Hardware: Independent Flip,{ftype},1.0,{sim},{presents},{display},0.1"


def game_rows(real_fps: float, mult: int = 1, ftype: str = "AMD FSR-FG", display_na: bool = False, pcl: bool = False,
              seconds: float = 4.0) -> list[str]:
    """A game rendering `real_fps` with `mult`-times frame generation (marked by `ftype`, or by PC Latency markers
    when `pcl`). `display_na`: under a Lossless Scaling window its own display column is useless."""
    out = []
    out_ms = 1000.0 / (real_fps * mult)
    for _ in range(int(real_fps * seconds)):
        for k in range(mult):
            kind = "Application" if (k == 0 or pcl) else ftype
            sim = f"{1000.0 / real_fps}" if pcl and k == 0 else "NA"
            out.append(mrow("game.exe", 4242, kind, out_ms, "NA" if display_na else out_ms, sim))
    return out


def ls_rows(fps_out: float, seconds: float = 4.0, pid: int = 777) -> list[str]:
    return [mrow("LosslessScaling.exe", pid, "Application", 1000.0 / fps_out, 1000.0 / fps_out)
            for _ in range(int(fps_out * seconds))]


def two_layers(game: list[str], ls: list[str]) -> fps.FpsReading:
    """Aggregate like the monitor does in name mode."""
    header = parse_header(HEADER)
    g, s = FpsAggregator(), FpsAggregator()
    for line in game:
        g.add(parse_row(line, header), 100.0)
    for line in ls:
        s.add(parse_row(line, header), 100.0)
    return fps.combine(g.reading(100.5, "present"), s.reading(100.5))


def test_frame_type_strings_are_classified_per_technology():
    assert fps.frame_tech("Application") is None and fps.frame_tech("Unspecified") is None
    assert fps.frame_tech("AMD FSR-FG") == "fsr" and fps.frame_tech("AMD FSR") == "fsr"
    assert fps.frame_tech("Intel XeSS-FG") == "xess" and fps.frame_tech("AMD AFMF") == "afmf"
    assert fps.frame_tech("something generated") == "fg"


def test_each_frame_type_gets_its_tag():
    for kind, tag in (("AMD AFMF", "afmf"), ("Intel XeSS-FG", "xess"), ("AMD FSR-FG", "fsr")):
        agg = FpsAggregator()
        feed(agg, fg_csv(kind=kind))
        r = agg.reading(100.5)
        assert r.generated and r.techs == (tag,) and r.real == pytest.approx(60.0, abs=0.5), kind


def test_fsr_fg_and_afmf_stacked_in_frame_type():
    agg = FpsAggregator()
    lines = []
    for _ in range(120):  # one rendered frame, an FSR FG frame and an AFMF frame per 16.7 ms
        lines += [row("Application", 16.6667, 5.5555), row("AMD FSR-FG", 16.6667, 5.5555), row("AMD AFMF", 16.6667, 5.5555)]
    feed(agg, lines)
    r = agg.reading(100.5)
    assert r.techs == ("fsr", "afmf") and r.displayed == pytest.approx(180.0, abs=1.0)
    assert r.real == pytest.approx(60.0, abs=0.5)  # innermost = the rendered frames, never counted twice


def test_dlss_fg_carries_its_tag_and_a_plain_game_none():
    agg = FpsAggregator()
    feed(agg, pcl_csv(300, 1000 / 140, 1000 / 70, every=2))
    assert agg.reading(100.5).techs == ("dlss",)
    plain = FpsAggregator()
    feed(plain, plain_csv())
    assert plain.reading(100.5).techs == () and plain.reading(100.5).real is None


def test_contradicting_signals_give_one_displayed_number():
    agg = FpsAggregator()
    lines = []
    for _ in range(120):  # 1 flagged row displayed every 10 ms among 3 application frames that never reached the screen
        lines += [row("Application", 3.0, "NA"), row("Application", 3.0, "NA"), row("Application", 3.0, "NA"),
                  row("AMD AFMF", 10.0, 10.0)]
    feed(agg, lines)
    r = agg.reading(100.5)
    assert r.displayed == pytest.approx(100.0, abs=1.0) and r.real is None and not r.generated and r.techs == ()


def test_lossless_scaling_over_a_plain_game():
    r = two_layers(game_rows(70, mult=1, display_na=True), ls_rows(140))
    assert r.generated and r.techs == ("lsfg",)
    assert r.displayed == pytest.approx(140.0, abs=1.0) and r.real == pytest.approx(70.0, abs=1.0)


def test_dlss_fg_plus_lossless_scaling_is_a_chain():
    r = two_layers(game_rows(70, mult=2, pcl=True, display_na=True), ls_rows(280))
    assert r.techs == ("dlss", "lsfg")
    assert r.displayed == pytest.approx(280.0, abs=1.5) and r.real == pytest.approx(70.0, abs=1.0)  # 4x overall


def test_fsr_or_xess_fg_plus_lossless_scaling():
    for kind, tag in (("AMD FSR-FG", "fsr"), ("Intel XeSS-FG", "xess")):
        r = two_layers(game_rows(60, mult=2, ftype=kind, display_na=True), ls_rows(240))
        assert r.techs == (tag, "lsfg") and r.displayed == pytest.approx(240.0, abs=1.5), kind
        assert r.real == pytest.approx(60.0, abs=1.0), kind


def test_lossless_scaling_without_frame_generation_adds_nothing():
    r = two_layers(game_rows(70, mult=1), ls_rows(70))  # scaling / upscaling only: same rate
    assert not r.generated and r.techs == () and r.real is None and r.displayed == pytest.approx(70.0, abs=1.0)
    keep = two_layers(game_rows(60, mult=2, ftype="AMD AFMF"), ls_rows(120))  # the game's own FG stays, no LSFG tag
    assert keep.techs == ("afmf",) and keep.real == pytest.approx(60.0, abs=1.0)
    assert keep.displayed == pytest.approx(120.0, abs=1.0)


def test_lossless_scaling_contradiction_and_missing_data():
    r = two_layers(game_rows(100, mult=1), ls_rows(40))  # fewer frames shown than the game presents (a cap)
    assert r.displayed == pytest.approx(40.0, abs=1.0) and r.real is None and not r.generated and r.techs == ()
    only_ls = fps.combine(fps.FpsReading(), fps.FpsReading(120.0))
    assert only_ls == fps.FpsReading(120.0)
    game = fps.FpsReading(70.0)
    assert fps.combine(game, None) is game and fps.combine(game, fps.FpsReading()) is game
    huge_real = fps.combine(fps.FpsReading(200.0, 190.0, None, True, ("dlss",)), fps.FpsReading(300.0))  # 300 / 200 = LSFG, but
    assert huge_real.real is not None and huge_real.real <= huge_real.displayed  # real is never above displayed


def test_smooth_motion_like_divergence_is_not_guessed():
    """A driver that inserts flips gives PresentMon no extra rows (rows are per application present), so display and
    present cadence stay equal and nothing is claimed. Documented limitation, pinned here."""
    agg = FpsAggregator()
    feed(agg, plain_csv(300, ms=1000 / 72))  # the game presents at 72; a driver may show 144 on the screen
    r = agg.reading(100.5)
    assert r.displayed == pytest.approx(72.0, abs=0.5) and not r.generated and r.techs == ()


def test_command_line_name_mode_for_lossless_scaling():
    args = build_args("pm.exe", 5, names=("game.exe", "LosslessScaling.exe"))
    assert "--process_id" not in args  # a PID would win over the names (checked live on 2.6.1)
    assert [args[i + 1] for i, a in enumerate(args) if a == "--process_name"] == ["game.exe", "LosslessScaling.exe"]
    assert args.count("--session_name") == 1 and "--restart_as_admin" not in args  # one ETW session


def test_monitor_routes_rows_by_process_and_restarts_when_lossless_scaling_appears():
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(4242, "game.exe", ())
    assert "--process_id" in runner.calls[0]
    prof = (lambda: fps.LsProfile(True, target=140.0), lambda: 165.0)
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",), *prof)  # Lossless Scaling starts scaling: new filter
    assert len(runner.calls) == 2 and runner.procs[0].killed and "--process_name" in runner.calls[1]
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",), *prof)
    assert len(runner.calls) == 2  # unchanged: no restart
    p = runner.procs[1]
    p.push_bom()
    other = [mrow("game.exe", 9999, "Application", 5.0, 5.0) for _ in range(300)]  # another instance of the exe
    p.push(HEADER + "\r\n" + "\r\n".join(other + game_rows(70, display_na=True) + ls_rows(140)) + "\r\n")
    wait_for(lambda: mon.state().reading.techs == ("lsfg",))
    r = mon.state().reading
    assert r.displayed == pytest.approx(140.0, abs=1.0) and r.real == pytest.approx(70.0, abs=1.0)
    mon.set_target(4242, "game.exe", ())  # Lossless Scaling stopped: back to the PID filter
    assert "--process_id" in runner.calls[2] and mon.state().reading.displayed is None
    mon.stop()


def test_name_mode_without_lossless_rows_is_the_plain_game():
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",))
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(game_rows(60, mult=2, ftype="AMD AFMF")) + "\r\n")
    wait_for(lambda: mon.state().reading.generated)
    r = mon.state().reading
    assert r.techs == ("afmf",) and r.displayed == pytest.approx(120.0, abs=1.0) and r.real == pytest.approx(60.0, abs=1.0)
    mon.stop()


# --- Lossless Scaling not visible to PresentMon: real FPS from the game's presents, displayed from the LS settings
SETTINGS_XML = """<Settings><GameProfiles>
<Profile><Title>Default</Title><AutoScale>false</AutoScale><LSFG2Mode>X2</LSFG2Mode><LSFG3Mode1>ADAPTIVE</LSFG3Mode1>
<LSFG3Multiplier>2</LSFG3Multiplier><LSFG3Target>120</LSFG3Target><FrameGeneration>LSFG3</FrameGeneration></Profile>
<Profile><Title>Isekai</Title><Path>C:\\Games\\Isekai\\IsekaiWaifuOverlord.exe</Path><LSFG3Mode1>ADAPTIVE</LSFG3Mode1>
<LSFG3Multiplier>2.1</LSFG3Multiplier><LSFG3Target>165</LSFG3Target><FrameGeneration>LSFG3</FrameGeneration></Profile>
<Profile><Title>Fixed</Title><Path>D:\\x\\fixed.exe</Path><LSFG3Mode1>FIXED</LSFG3Mode1><LSFG3Multiplier>2.5</LSFG3Multiplier>
<LSFG3Target>165</LSFG3Target><FrameGeneration>LSFG3</FrameGeneration></Profile>
<Profile><Title>Old</Title><Path>D:\\x\\old.exe</Path><LSFG2Mode>X3</LSFG2Mode><FrameGeneration>LSFG2</FrameGeneration></Profile>
<Profile><Title>Off</Title><Path>D:\\x\\off.exe</Path><FrameGeneration>Off</FrameGeneration></Profile>
</GameProfiles></Settings>"""


def test_ls_profile_is_picked_by_the_games_exe_name_else_the_default():
    p = fps.parse_ls_profile
    assert p(SETTINGS_XML, "isekaiwaifuoverlord.exe") == fps.LsProfile(True, target=165.0)
    assert p(SETTINGS_XML, "Other.exe") == fps.LsProfile(True, target=120.0)  # default profile (no Path)
    assert p(SETTINGS_XML, "fixed.exe") == fps.LsProfile(False, multiplier=2.5)
    assert p(SETTINGS_XML, "old.exe") == fps.LsProfile(False, multiplier=3.0)
    assert p(SETTINGS_XML, "off.exe") is None and p("<broken", "x.exe") is None


def test_ls_estimate_adaptive_fixed_and_refresh_cap():
    adaptive, fixed = fps.LsProfile(True, target=165.0), fps.LsProfile(False, multiplier=3.0)
    assert fps.estimate_output(102.0, adaptive, 165.0) == 165.0
    assert fps.estimate_output(102.0, adaptive, 144.0) == 144.0  # capped by the monitor
    assert fps.estimate_output(102.0, fixed, 240.0) == 240.0
    assert fps.estimate_output(50.0, fixed, 240.0) == 150.0
    assert fps.estimate_output(200.0, adaptive, 165.0) == 200.0  # never below the real rate
    assert fps.estimate_output(60.0, None, 165.0) is None


def test_name_mode_game_rows_only_real_fps_is_the_present_rate_and_fps_is_estimated():
    """The user's case: game rows only (~102 presents/s, Independent Flip: MsBetweenDisplayChange is 0 for nearly every
    row), no Lossless Scaling rows. The old fallback measured the DISPLAY column (a couple of rows per second -> 2)."""
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",), lambda: fps.LsProfile(True, target=165.0), lambda: 165.0)
    rows = [mrow("game.exe", 4242, "Application", 9.8, "0" if i % 50 else "490") for i in range(420)]
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(rows) + "\r\n")
    wait_for(lambda: mon.state().reading.displayed is not None)
    r = mon.state().reading
    assert r.real == pytest.approx(102.0, abs=2.0) and r.displayed == 165.0 and r.estimated and r.generated
    assert r.techs == ("lsfg",)
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",), None, None)  # no settings: the plain game, not guessed
    r = mon.state().reading
    assert not r.estimated and r.real is None and r.displayed == pytest.approx(102.0, abs=2.0)
    mon.stop()


def test_lossless_output_always_comes_from_the_profile_even_with_ls_rows():
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(4242, "game.exe", ("LosslessScaling.exe",), lambda: fps.LsProfile(True, target=165.0), lambda: 165.0)
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(game_rows(70, display_na=True) + ls_rows(140)) + "\r\n")
    wait_for(lambda: mon.state().reading.techs == ("lsfg",))
    r = mon.state().reading
    # measured LS rows arrive only now and then in a live session: the profile estimate is used for stability
    assert r.estimated and r.displayed == pytest.approx(165.0, abs=1.0) and r.real == pytest.approx(70.0, abs=1.0)
    mon.stop()


def test_estimate_needs_clear_frame_generation():
    game = fps.FpsReading(150.0, None, 100.0, False)
    assert fps.combine_estimated(game, fps.LsProfile(True, target=165.0), 165.0) == game  # 165 / 150 < 1.3: no LSFG
    assert fps.combine_estimated(fps.FpsReading(), fps.LsProfile(True, target=165.0), 165.0) == fps.FpsReading()


def test_live_case_game_119_under_adaptive_ls_165_shows_fps_165_rfps_119():
    """Game rows only (119 presents/s, display deltas present, PID 28020), LS adaptive 165, monitor 165 Hz."""
    from ultimate_overlay import counter

    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(28020, "IsekaiWaifuOverlord.exe", ("LosslessScaling.exe",), lambda: fps.LsProfile(True, target=165.0),
                   lambda: 165.0)
    rows = [mrow("IsekaiWaifuOverlord.exe", 28020, "Application", 1000 / 119.2, 1000 / 119.2) for _ in range(600)]
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(rows) + "\r\n")
    wait_for(lambda: mon.state().reading.displayed is not None)
    st = mon.state()
    r = st.reading
    assert r.displayed == 165.0 and r.estimated and r.generated and r.techs == ("lsfg",)
    assert r.real == pytest.approx(119.2, abs=1.0)
    cells = {c["id"]: c for c in counter.build_items(["fps", "rfps"], st, None, "12:00")}
    assert cells["fps"]["value"] == "~165" and "LSFG" in cells["fps"]["label"]
    assert cells["rfps"]["value"] == "119"
    mon.stop()


def test_pid_mode_under_lossless_scaling_uses_present_cadence_and_the_profile():
    """14. 12. 2026 live: the game is measured by PID; while LS scales it the display column is mostly 0."""
    runner, clock = Runner(), Clock()
    mon = FpsMonitor("pm.exe", runner=runner, clock=clock)
    mon.set_target(28020, None, (), lambda: fps.LsProfile(True, target=165.0), lambda: 165.0)
    assert "--process_id" in runner.calls[0]
    mon.set_ls_active(True)
    p = runner.procs[0]
    p.push_bom()
    p.push(HEADER + "\r\n" + "\r\n".join(game_rows(119, display_na=True)) + "\r\n")
    wait_for(lambda: mon.state().reading.estimated)
    r = mon.state().reading
    assert r.displayed == pytest.approx(165.0, abs=1.0) and r.real == pytest.approx(119.0, abs=2.0) and r.techs == ("lsfg",)
    mon.set_ls_active(False)  # LS not scaling now (game unfocused): the game's own rate, no restart
    r = mon.state().reading
    assert not r.estimated and r.displayed == pytest.approx(119.0, abs=2.0) and len(runner.calls) == 1
    mon.stop()


def test_lite_session_when_lossless_scaling_runs():
    args = fps.build_args("pm.exe", 5, lite=True)
    assert "--no_track_display" in args and "--track_frame_type" not in args and "--process_id" in args
    runner = Runner()
    mon = FpsMonitor("pm.exe", runner=runner, clock=Clock())
    mon.set_target(5, None, ())
    mon.set_lite(True)
    assert len(runner.calls) == 2 and "--no_track_display" in runner.calls[1]
    mon.set_lite(True)
    assert len(runner.calls) == 2  # unchanged: no restart
    mon.stop()
