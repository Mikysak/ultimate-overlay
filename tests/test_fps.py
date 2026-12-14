"""PresentMon FPS: CSV parsing, the sliding-window maths of the game's present cadence, the process lifecycle
(fake runner, no real PresentMon) and the permission-denied state."""
from __future__ import annotations

import queue
import time

import pytest

from ultimate_overlay import fps
from ultimate_overlay.fps import (FpsAggregator, FpsMonitor, LineDecoder, build_args, choose_target, parse_header,
                                  parse_row, permission_denied)

HEADER = ("Application,ProcessID,SwapChainAddress,PresentRuntime,SyncInterval,PresentFlags,AllowsTearing,PresentMode,"
          "CPUStartTime,MsBetweenSimulationStart,MsBetweenPresents,MsInPresentAPI")


def row(presents: float | str, pid: int = 4242) -> str:
    return f"game.exe,{pid},0x1,DXGI,0,0,1,Hardware: Independent Flip,1.0,NA,{presents},0.1"


def plain_csv(n: int = 120, ms: float = 16.6667) -> list[str]:
    return [row(ms) for _ in range(n)]


def feed(agg: FpsAggregator, lines: list[str], now: float = 100.0) -> None:
    header = parse_header(HEADER)
    assert header is not None
    for line in lines:
        ms = parse_row(line, header)
        assert ms is not None
        agg.add(ms, now)


# --- parsing
def test_header_and_row_parsing():
    header = parse_header("\ufeff" + HEADER)
    assert header and header["MsBetweenPresents"] == 10
    assert parse_header("Application,ProcessID") is None and parse_header("") is None
    assert parse_row(row(16.5), header) == 16.5
    assert parse_row(row("NA"), header) is None and parse_row(row(0), header) is None and parse_row("", header) is None


def test_utf16_stream_in_odd_chunks_and_utf8_fallback():
    text = (HEADER + "\r\n" + row(16.0) + "\r\n").encode("utf-16-le")
    data = b"\xff\xfe" + text
    dec, lines = LineDecoder(), []
    for i in range(0, len(data), 7):  # splits inside a UTF-16 unit and inside the BOM-less start
        lines += dec.feed(data[i:i + 7])
    assert len(lines) == 2 and lines[0].startswith("Application,") and lines[1].endswith("0.1")
    utf8 = LineDecoder().feed((HEADER + "\n" + row(1) + "\n").encode())
    assert len(utf8) == 2
    assert LineDecoder().feed(b"\xff") == []  # a single byte: wait for more


# --- maths
def test_plain_60_fps():
    agg = FpsAggregator()
    feed(agg, plain_csv(120))
    assert agg.reading(100.0).fps == pytest.approx(60.0, abs=0.5)


def test_only_the_last_second_counts():
    agg = FpsAggregator()
    feed(agg, plain_csv(300, ms=33.3333) + plain_csv(100, ms=10.0))  # 30 fps, then 100 fps
    assert agg.reading(100.0).fps == pytest.approx(100.0, abs=1.0)


def test_stale_and_empty_readings():
    agg = FpsAggregator()
    assert agg.reading(0).fps is None
    feed(agg, plain_csv(), now=100.0)
    assert agg.reading(100.0).fps is not None
    assert agg.reading(100.0 + fps.STALE_S + 0.1).fps is None  # the game stopped presenting


def test_one_percent_low_sees_the_stutters():
    agg = FpsAggregator()
    feed(agg, [row(100.0 if i % 100 == 50 else 10.0) for i in range(300)])  # 3 hitches of 100 ms among 300 frames
    assert agg.reading(100.0).low1 == pytest.approx(10.0, abs=0.5)  # 1000 / 100 ms
    short = FpsAggregator()
    feed(short, plain_csv(10))
    assert short.reading(100.0).low1 is None  # too few frames for a 1 % figure


def test_live_light_session_rate():
    """14. 12. 2026: the light session under Lossless Scaling gave a steady 118.7 presents/s."""
    agg = FpsAggregator()
    feed(agg, plain_csv(300, ms=1000 / 118.7))
    assert agg.reading(100.0).fps == pytest.approx(118.7, abs=0.2)


# --- command line
def test_command_line_is_the_light_session_for_one_pid_and_never_elevates():
    args = build_args("pm.exe", 123)
    assert args[:3] == ["pm.exe", "--process_id", "123"]
    for flag in ("--output_stdout", "--no_console_stats", "--no_track_display", "--no_track_gpu", "--no_track_input",
                 "--stop_existing_session", "--terminate_on_proc_exit"):
        assert flag in args
    for flag in ("--restart_as_admin", "--process_name", "--track_frame_type", "--track_pc_latency"):
        assert flag not in args
    assert args[args.index("--session_name") + 1] == fps.SESSION_NAME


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
    wait_for(lambda: mon.state().reading.fps is not None)
    assert mon.state().reading.fps == pytest.approx(60.0, abs=0.5)
    mon.set_target(11)  # another foreground game: the old process dies, a new one starts
    assert p.killed and len(runner.calls) == 2 and runner.calls[1][2] == "11"
    assert mon.state().status == "starting" and mon.state().reading.fps is None
    mon.set_target(None)
    assert runner.procs[1].killed and mon.state().status == "off" and mon.target() is None
    mon.stop()


def test_stale_reader_of_a_killed_process_cannot_touch_the_new_state():
    runner = Runner()
    mon = FpsMonitor("pm.exe", runner=runner, clock=Clock())
    mon.set_target(1)
    old = runner.procs[0]
    mon.set_target(2)
    old.push(HEADER + "\r\n" + row(10) + "\r\n")  # arrives after the kill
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
