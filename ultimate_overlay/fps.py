"""FPS from PresentMon (the console application, run as a subprocess for ONE process id).

PresentMon 2.6 is started like this (flags checked against `PresentMon-2.6.1-x64.exe --help`):

    PresentMon-2.6.1-x64.exe --process_id <pid> --output_stdout --no_console_stats --track_frame_type
        --track_pc_latency --no_track_gpu --no_track_input --session_name UltimateOverlayFps --stop_existing_session
        --terminate_on_proc_exit

and prints one CSV row per frame that reached the display. Columns used (matched by header name): `FrameType`,
`MsBetweenPresents`, `MsBetweenDisplayChange`. Output is UTF-16 (with a BOM) even through a pipe.

* Displayed FPS = every displayed row in the last second of displayed time (generated frames included).
* Real FPS = only the rows rendered by the application (`FrameType` "Application"; PresentMon 2.6 emits
  "Intel XeSS-FG" and "AMD AFMF" for generated frames). Shown only while generated frames exist.
* NVIDIA DLSS Frame Generation is not marked in `FrameType`. With `--track_pc_latency` PresentMon fills
  `MsBetweenSimulationStart` (time between simulation starts of real frames, NA without Reflex / PC Latency data).
  Real FPS = 1000 / mean of those values in the same window (needs PCL_MIN_VALUES of them); frame generation counts as
  active when displayed / real >= PCL_FG_RATIO. Games without PCL data behave exactly as before. (Experimental: not
  yet verified on a game with DLSS FG.)
* 1 % low = 1000 / mean of the slowest 1 % of the application's frame times over the last 5 seconds.

This module has no GUI and does no work at import. The process, its pipes and the Job Object are the only I/O.
"""
from __future__ import annotations

import codecs
import csv
import logging
import subprocess
import threading
import time
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

log = logging.getLogger(__name__)

SESSION_NAME = "UltimateOverlayFps"
WINDOW_MS = 1000.0  # displayed time the FPS is averaged over
LOW_WINDOW_MS = 5000.0  # frame time the 1 % low is computed over
LOW_MIN_FRAMES = 30
STALE_S = 2.0  # no row for this long: the game is not presenting (menu, minimised, paused)
RETRY_S = 5.0  # pause before PresentMon is started again after it died on its own
PCL_MIN_VALUES = 10  # fewer simulation-start values in the window: treated as "no PC Latency data"
PCL_FG_RATIO = 1.5  # displayed / simulation rate from which the PCL path calls it frame generation
GENERATED_MARKS = ("xess-fg", "xefg", "afmf", "dlss", "fsr", "frame gen", "generated")


# --- CSV parsing
class LineDecoder:
    """Bytes from the pipe -> text lines. PresentMon writes UTF-16LE with a BOM even to a pipe; a UTF-8 stream
    (a future version, a test) is recognised by the missing BOM."""

    def __init__(self) -> None:
        self._dec: codecs.IncrementalDecoder | None = None
        self._head = b""
        self._buf = ""

    def feed(self, data: bytes) -> list[str]:
        if self._dec is None:
            self._head += data
            if len(self._head) < 2:
                return []
            if self._head[:2] == b"\xff\xfe":
                self._dec = codecs.getincrementaldecoder("utf-16-le")("replace")
                data = self._head[2:]
            else:
                self._dec = codecs.getincrementaldecoder("utf-8")("replace")
                data = self._head
            self._head = b""
        self._buf += self._dec.decode(data)
        lines = self._buf.split("\n")
        self._buf = lines.pop()
        return [ln.rstrip("\r") for ln in lines if ln.strip("\r")]


def decode_text(data: bytes) -> str:
    """stderr / stdout bytes of PresentMon as text (UTF-16 with a BOM, else UTF-8)."""
    if data[:2] == b"\xff\xfe":
        return data[2:].decode("utf-16-le", "replace")
    return data.decode("utf-8", "replace")


@dataclass(frozen=True)
class Frame:
    generated: bool  # a frame made by frame generation, not rendered by the application
    between_presents_ms: float | None  # MsBetweenPresents (None = NA)
    between_display_ms: float | None  # MsBetweenDisplayChange (None / 0 = the frame was not displayed)
    simulation_ms: float | None = None  # MsBetweenSimulationStart (None = NA: no PC Latency data)


def _num(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None  # "NA"
    return value if value == value and value not in (float("inf"), float("-inf")) else None


def is_generated(frame_type: str) -> bool:
    """True for the FrameType values of frame generation. "Application" (also what PresentMon prints for frames it
    could not classify) is rendered by the game."""
    low = frame_type.strip().lower()
    return any(mark in low for mark in GENERATED_MARKS)


def parse_header(line: str) -> dict[str, int] | None:
    """Column name -> index, or None when this is not a PresentMon header (needs `MsBetweenPresents`)."""
    try:
        cols = next(csv.reader([line.lstrip("﻿")]))
    except (StopIteration, csv.Error):
        return None
    index = {name.strip(): i for i, name in enumerate(cols)}
    return index if "MsBetweenPresents" in index else None


def parse_row(line: str, header: dict[str, int]) -> Frame | None:
    try:
        cols = next(csv.reader([line]))
    except (StopIteration, csv.Error):
        return None

    def col(name: str) -> str | None:
        i = header.get(name)
        return cols[i] if i is not None and i < len(cols) else None

    presents = col("MsBetweenPresents")
    if presents is None:
        return None
    display = col("MsBetweenDisplayChange")
    sim = col("MsBetweenSimulationStart")
    return Frame(is_generated(col("FrameType") or "Application"), _num(presents),
                 _num(display) if display is not None else None, _num(sim) if sim is not None else None)


# --- aggregation
@dataclass(frozen=True)
class FpsReading:
    displayed: float | None = None  # frames per second that reached the display
    real: float | None = None  # rendered by the application; None while no frame generation is seen
    low1: float | None = None  # 1 % low of the real frame rate
    generated: bool = False


class FpsAggregator:
    """Sliding-window FPS from parsed frames. Time comes from the frames themselves (the displayed time between
    them), not from when the lines arrived, so bursts in the pipe do not distort the numbers."""

    def __init__(self, window_ms: float = WINDOW_MS, low_window_ms: float = LOW_WINDOW_MS) -> None:
        self.window_ms, self.low_window_ms = window_ms, low_window_ms
        self._frames: deque[tuple[bool, float, float | None, float | None]] = deque(maxlen=8000)  # (generated, displayed ms, present ms, simulation ms)
        self._has_display = False
        self.last_at = 0.0

    def add(self, frame: Frame, now: float) -> None:
        self.last_at = now
        if frame.between_display_ms is not None:
            self._has_display = True
        disp = frame.between_display_ms if (frame.between_display_ms or 0) > 0 else 0.0
        if frame.between_display_ms is None and not self._has_display and frame.between_presents_ms:
            disp = frame.between_presents_ms  # no display column at all: the present rate stands in for it
        pres = frame.between_presents_ms if (frame.between_presents_ms or 0) > 0 else None
        sim = frame.simulation_ms if (frame.simulation_ms or 0) > 0 else None
        self._frames.append((frame.generated, disp, pres, sim))

    def reading(self, now: float) -> FpsReading:
        if not self._frames or now - self.last_at > STALE_S:
            return FpsReading()
        shown = rendered = 0
        span = 0.0
        generated = False
        sims: list[float] = []
        for gen, disp, _pres, sim in reversed(self._frames):
            if sim is not None:
                sims.append(sim)
            if disp > 0:
                shown += 1
                span += disp
                generated = generated or gen
            if not gen:
                rendered += 1
            if span >= self.window_ms:
                break
        if span <= 0:
            return FpsReading()
        displayed = shown * 1000.0 / span
        real = rendered * 1000.0 / span if generated else None
        if not generated and len(sims) >= PCL_MIN_VALUES:  # NVIDIA: the cadence of the simulation, not the row count
            pcl = 1000.0 / (sum(sims) / len(sims))
            if displayed / pcl >= PCL_FG_RATIO:
                generated, real = True, pcl
        return FpsReading(round(displayed, 1), round(real, 1) if real is not None else None, self._low1(), generated)

    def _low1(self) -> float | None:
        times: list[float] = []
        total = 0.0
        for gen, _disp, pres, _sim in reversed(self._frames):
            if gen or pres is None:
                continue
            times.append(pres)
            total += pres
            if total >= self.low_window_ms:
                break
        if len(times) < LOW_MIN_FRAMES:
            return None
        worst = sorted(times, reverse=True)[:max(1, len(times) // 100)]
        return round(1000.0 / (sum(worst) / len(worst)), 1)


# --- process handling
class Proc(Protocol):
    """What FpsMonitor needs from a running PresentMon (a subprocess wrapper; tests pass a fake)."""

    def read(self) -> bytes: ...  # blocks; b"" at the end of the stream
    def wait(self, timeout: float | None = None) -> int | None: ...
    def stderr_text(self) -> str: ...
    def kill(self) -> None: ...


Runner = Callable[[list[str]], Proc]


class _Popen:  # pragma: no cover - real process
    def __init__(self, args: list[str]) -> None:
        self._p = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   creationflags=0x08000000, bufsize=0)  # CREATE_NO_WINDOW
        self._err = bytearray()
        _kill_with_us(self._p)
        threading.Thread(target=self._drain, name="presentmon-err", daemon=True).start()

    def _drain(self) -> None:
        try:
            while True:
                chunk = self._p.stderr.read(4096)  # type: ignore[union-attr]
                if not chunk:
                    return
                if len(self._err) < 8192:
                    self._err += chunk
        except (OSError, ValueError):
            return

    def read(self) -> bytes:
        try:
            return self._p.stdout.read(65536) or b""  # type: ignore[union-attr]
        except (OSError, ValueError):
            return b""

    def wait(self, timeout: float | None = None) -> int | None:
        try:
            return self._p.wait(timeout)
        except subprocess.TimeoutExpired:
            return None

    def stderr_text(self) -> str:
        return decode_text(bytes(self._err))

    def kill(self) -> None:
        try:
            self._p.kill()
        except OSError:
            pass


_job: Any = None


def _kill_with_us(proc: "subprocess.Popen[bytes]") -> None:  # pragma: no cover - Windows only
    """Put the child into a Job Object that kills it when this process ends, however it ends."""
    global _job
    try:
        import ctypes
        from ctypes import wintypes

        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateJobObjectW.restype = wintypes.HANDLE
        k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        if _job is None:
            class BASIC(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                            ("SchedulingClass", wintypes.DWORD)]

            class IO(ctypes.Structure):
                _fields_ = [(n, ctypes.c_uint64) for n in ("a", "b", "c", "d", "e", "f")]

            class EXT(ctypes.Structure):
                _fields_ = [("Basic", BASIC), ("Io", IO), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]

            handle = k32.CreateJobObjectW(None, None)
            info = EXT()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if not handle or not k32.SetInformationJobObject(
                    wintypes.HANDLE(handle), 9, ctypes.byref(info), ctypes.sizeof(info)):
                return
            _job = handle
        k32.AssignProcessToJobObject(wintypes.HANDLE(_job), wintypes.HANDLE(int(proc._handle)))  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        log.debug("Could not put PresentMon into a Job Object", exc_info=True)


def build_args(exe: str | Path, pid: int, session: str = SESSION_NAME) -> list[str]:
    """The command line. Never `--restart_as_admin`: the overlay does not elevate anything."""
    return [str(exe), "--process_id", str(int(pid)), "--output_stdout", "--no_console_stats", "--track_frame_type",
            "--track_pc_latency", "--no_track_gpu", "--no_track_input", "--session_name", session, "--stop_existing_session",
            "--terminate_on_proc_exit"]


def permission_denied(returncode: int | None, stderr: str) -> bool:
    """PresentMon exits with 6 and prints "access denied" when ETW refuses the session (neither administrator nor
    in the Performance Log Users group)."""
    return returncode == 6 or "access denied" in stderr.lower()


def choose_target(rect: Any, monitor: Any, class_name: str, pid: int, own_pid: int, any_window: bool = False) -> int | None:
    """The process whose frames are counted: the foreground game (a window covering its whole monitor: the very
    detection the click-through feature uses). With `any_window` any foreground window except the desktop /
    shell and the overlay itself (windowed games). None = no game: PresentMon is not running."""
    from .screen import SHELL_CLASSES, is_game_window

    if not pid or pid == own_pid:
        return None
    if is_game_window(rect, monitor, class_name, pid, own_pid):
        return pid
    if any_window and class_name not in SHELL_CLASSES:
        return pid
    return None


@dataclass(frozen=True)
class FpsState:
    status: str  # "off" | "starting" | "ok" | "permission" | "missing" | "error"
    reading: FpsReading = FpsReading()


class FpsMonitor:
    """Owns at most one PresentMon process. `set_target(pid)` is called about once a second by the owner (cheap when
    nothing changes); `state()` is instant. All process work happens on daemon threads, never on the caller's."""

    def __init__(self, exe: str | Path, runner: Runner | None = None, clock: Callable[[], float] = time.monotonic,
                 session: str = SESSION_NAME) -> None:
        self.exe = Path(exe)
        self._runner: Runner = runner or _Popen
        self._clock = clock
        self.session = session
        self._lock = threading.RLock()
        self._pid: int | None = None
        self._proc: Proc | None = None
        self._agg = FpsAggregator()
        self._status = "off"
        self._gen = 0  # bumped on every start / stop: a reader thread of an older process ignores what it reads
        self._retry_at = 0.0

    def available(self) -> bool:
        return self._runner is not _Popen or self.exe.is_file()

    def target(self) -> int | None:
        with self._lock:
            return self._pid

    def set_target(self, pid: int | None) -> None:
        with self._lock:
            now = self._clock()
            if pid is None:
                if self._pid is not None or self._proc is not None:
                    self._stop_locked()
                self._pid = None
                self._status = "off"
                return
            if pid == self._pid and self._proc is not None:
                return  # running
            if pid == self._pid and self._status in ("permission", "missing"):
                return  # a state that retrying cannot fix (the user must act first)
            if pid == self._pid and now < self._retry_at:
                return
            self._stop_locked()
            self._start_locked(pid)

    def state(self) -> FpsState:
        with self._lock:
            status = self._status
            reading = self._agg.reading(self._clock()) if status == "ok" else FpsReading()
        return FpsState(status, reading)

    def stop(self) -> None:
        """Stop PresentMon and close its trace session (a killed process could leave the session behind)."""
        with self._lock:
            self._stop_locked()
            self._pid = None
            self._status = "off"

    # --- internals
    def _start_locked(self, pid: int) -> None:
        self._pid = pid
        if not self.available():
            self._status = "missing"
            log.warning("PresentMon not found at %s - run scripts\\get_presentmon.py", self.exe)
            return
        self._agg = FpsAggregator()
        try:
            proc = self._runner(build_args(self.exe, pid, self.session))
        except OSError:
            log.warning("Could not start PresentMon", exc_info=True)
            self._status, self._retry_at = "error", self._clock() + RETRY_S
            return
        self._gen += 1
        self._proc, self._status = proc, "starting"
        threading.Thread(target=self._read, args=(proc, self._gen), name="presentmon", daemon=True).start()
        log.info("PresentMon started for process %d", pid)

    def _stop_locked(self) -> None:
        proc, self._proc = self._proc, None
        self._gen += 1
        if proc is not None:
            proc.kill()
            threading.Thread(target=self._close_session, name="presentmon-stop", daemon=True).start()

    def _close_session(self) -> None:
        """`--terminate_existing_session` ends the ETW session the killed process may have left open."""
        if self._runner is not _Popen:
            return
        try:  # pragma: no cover - real process
            subprocess.run([str(self.exe), "--terminate_existing_session", "--session_name", self.session],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=0x08000000, timeout=8, check=False)
        except Exception:  # noqa: BLE001
            log.debug("Closing the PresentMon session failed", exc_info=True)

    def _read(self, proc: Proc, gen: int) -> None:
        decoder, header = LineDecoder(), None
        while True:
            data = proc.read()
            if not data:
                break
            for line in decoder.feed(data):
                if header is None:
                    header = parse_header(line)
                    continue
                frame = parse_row(line, header)
                if frame is None:
                    continue
                with self._lock:
                    if gen != self._gen:
                        return
                    self._agg.add(frame, self._clock())
                    self._status = "ok"
        code = proc.wait(5)
        err = proc.stderr_text()
        with self._lock:
            if gen != self._gen:
                return  # stopped on purpose
            self._proc = None
            if permission_denied(code, err):
                self._status = "permission"
                log.warning("PresentMon: access denied (needs administrator or the Performance Log Users group)")
            else:
                self._status, self._retry_at = "error", self._clock() + RETRY_S
                log.info("PresentMon ended (exit code %s)", code)
