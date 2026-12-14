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
* The FrameType strings of PresentMon 2.6.1 are "Intel XeSS-FG" and "AMD AFMF"; the main branch also has
  "AMD FSR-FG" (AMD_FSR_FG = 101, only when the game's FSR runtime or the driver emits the Intel-PresentMon events).
  Each flagged row is classified into a technology (see `frame_tech`).
* Lossless Scaling (LSFG) is its own process that presents the generated frames from a window over the game. While it
  is running and covers the game's monitor, PresentMon is started with `--process_name <game> --process_name
  LosslessScaling.exe` (a PID filter cannot be combined with names: the PID wins, checked live). The game is then
  measured by its PRESENT cadence (its own display column is meaningless under the Lossless Scaling window) and the
  outermost layer's display rate is the number shown: see `combine` (technologies stack: DLSS FG x LSFG ...).
* If PresentMon shows no Lossless Scaling rows (its presents are not always visible), the displayed number is ESTIMATED
  from the active profile in its Settings.xml (`parse_ls_profile`, `estimate_output`): adaptive = target, fixed = real x
  multiplier, capped by the monitor's refresh rate; `FpsReading.estimated` (the counter prefixes `~`). The real FPS is
  always the game's own present rate. Measured Lossless Scaling rows win over the estimate.
* Driver frame generation without markers (NVIDIA Smooth Motion; AFMF is marked) is NOT detectable: PresentMon rows
  are per application present, MsBetweenPresents and MsBetweenDisplayChange derive from the same rows, so they never
  diverge when the driver inserts flips. It is documented as a limitation, not guessed.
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
from dataclasses import dataclass, field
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
LS_EXE = "LosslessScaling.exe"
LS_MIN_RATIO = 1.3  # Lossless Scaling display rate / the game's present rate from which LSFG is active
LS_CONTRADICTION = 0.9  # below this ratio the layers contradict each other: one displayed number, no real FPS
REAL_TOLERANCE = 1.03  # real may exceed displayed by this much (measurement jitter) before the signals "contradict"
TECH_ORDER = ("dlss", "fsr", "xess", "fg", "afmf", "smooth", "lsfg")  # innermost layer first = tag order
TECH_LABELS = {"dlss": "DLSS FG", "fsr": "FSR FG", "xess": "XeSS FG", "fg": "FG", "afmf": "AFMF",
               "smooth": "Smooth Motion", "lsfg": "LSFG"}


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
    tech: str | None = None  # which technology made a generated frame (key of TECH_LABELS), None = rendered
    app: str = field(default="", compare=False)  # Application column (exe name)
    pid: int | None = field(default=None, compare=False)  # ProcessID column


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


def frame_tech(frame_type: str) -> str | None:
    """Which technology a generated FrameType belongs to (key of TECH_LABELS); None for a rendered frame."""
    low = frame_type.strip().lower()
    if not is_generated(low):
        return None
    for key, marks in (("afmf", ("afmf",)), ("xess", ("xess", "xefg")), ("fsr", ("fsr",)), ("dlss", ("dlss",))):
        if any(m in low for m in marks):
            return key
    return "fg"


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
    ftype = col("FrameType") or "Application"
    pid_text = col("ProcessID")
    try:
        pid = int(pid_text) if pid_text is not None else None
    except ValueError:
        pid = None
    return Frame(is_generated(ftype), _num(presents), _num(display) if display is not None else None,
                 _num(sim) if sim is not None else None, frame_tech(ftype), (col("Application") or "").strip(), pid)


# --- aggregation
@dataclass(frozen=True)
class FpsReading:
    displayed: float | None = None  # frames per second that reached the display
    real: float | None = None  # rendered by the application; None while no frame generation is seen
    low1: float | None = None  # 1 % low of the real frame rate
    generated: bool = False
    techs: tuple[str, ...] = ()  # layers of frame generation seen, innermost first (keys of TECH_LABELS)
    estimated: bool = False  # `displayed` is computed from the Lossless Scaling settings, not measured


class FpsAggregator:
    """Sliding-window FPS from parsed frames. Time comes from the frames themselves (the displayed time between
    them), not from when the lines arrived, so bursts in the pipe do not distort the numbers."""

    def __init__(self, window_ms: float = WINDOW_MS, low_window_ms: float = LOW_WINDOW_MS) -> None:
        self.window_ms, self.low_window_ms = window_ms, low_window_ms
        # (generated, displayed ms, present ms, simulation ms, technology)
        self._frames: deque[tuple[bool, float, float | None, float | None, str | None]] = deque(maxlen=8000)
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
        self._frames.append((frame.generated, disp, pres, sim, frame.tech))

    def reading(self, now: float, basis: str = "display") -> FpsReading:
        """`basis` "display" = the rate that reached the screen (default); "present" = the cadence of the application's
        presents (used under Lossless Scaling, where the game's own display column says nothing)."""
        if not self._frames or now - self.last_at > STALE_S:
            return FpsReading()
        shown = rendered = 0
        span = 0.0
        techs: set[str] = set()
        sims: list[float] = []
        for gen, disp, pres, sim, tech in reversed(self._frames):
            if sim is not None:
                sims.append(sim)
            step = disp if basis == "display" else (pres or 0.0)
            if step > 0:
                shown += 1
                span += step
                if gen:
                    techs.add(tech or "fg")
            if not gen:
                rendered += 1
            if span >= self.window_ms:
                break
        if span <= 0:
            return FpsReading()
        displayed = shown * 1000.0 / span
        generated = bool(techs)
        real = rendered * 1000.0 / span if generated else None
        if not generated and len(sims) >= PCL_MIN_VALUES:  # NVIDIA: the cadence of the simulation, not the row count
            pcl = 1000.0 / (sum(sims) / len(sims))
            if displayed / pcl >= PCL_FG_RATIO:
                generated, real = True, pcl
                techs.add("dlss")
        if real is not None and real > displayed * REAL_TOLERANCE:  # contradiction: one number, no tag
            generated, real, techs = False, None, set()
        tags = tuple(k for k in TECH_ORDER if k in techs)
        return FpsReading(round(displayed, 1), round(real, 1) if real is not None else None, self._low1(), generated, tags)

    def _low1(self) -> float | None:
        times: list[float] = []
        total = 0.0
        for gen, _disp, pres, _sim, _tech in reversed(self._frames):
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


def combine(game: FpsReading, ls: FpsReading | None) -> FpsReading:
    """Stack the layers. `game` is measured by present cadence (its output incl. its own frame generation), `ls` is the
    Lossless Scaling process measured by display rate (None = not scaling the game).

    real = innermost source (the game's rendered / simulated rate), displayed = outermost layer. LSFG counts as active
    only when its rate is >= LS_MIN_RATIO x the game's output (so scaling without frame generation, or a UI window of
    Lossless Scaling, adds nothing) and the technologies never double-count. A ratio below LS_CONTRADICTION (Lossless
    Scaling shows fewer frames than the game presents: a cap) or real > displayed gives one displayed number only."""
    if ls is None or ls.displayed is None:
        return game
    out = ls.displayed
    if game.displayed is None:
        return FpsReading(out)
    ratio = out / game.displayed
    if ratio < LS_CONTRADICTION:
        return FpsReading(out)
    if ratio < LS_MIN_RATIO:
        return game  # scaling only: the game's own picture (and its own generation, if any)
    real = game.real if game.generated and game.real is not None else game.displayed
    if real > out * REAL_TOLERANCE:
        return FpsReading(out)
    return FpsReading(out, min(real, out), game.low1, True, tuple(k for k in TECH_ORDER if k in {*game.techs, "lsfg"}))


# --- Lossless Scaling settings (PresentMon cannot see its presents in every session: estimate from the profile)
@dataclass(frozen=True)
class LsProfile:
    """What the active Lossless Scaling profile does to the frame rate. `adaptive` = frame generation up to `target`
    fps; otherwise a fixed `multiplier` (X2 / X3 / X4 of LSFG 2, the multiplier of LSFG 3). Never holds a path."""
    adaptive: bool
    target: float | None = None
    multiplier: float | None = None


def _float(text: str | None) -> float | None:
    try:
        value = float((text or "").strip().replace(",", "."))
    except ValueError:
        return None
    return value if value > 0 else None


def parse_ls_profile(xml_text: str, game_exe: str) -> LsProfile | None:
    """The frame-generation behaviour of the profile that applies to `game_exe` in a Lossless Scaling `Settings.xml`:
    the game's own profile (its `Path` ends with the exe name), else the default profile (no `Path`). None = frame
    generation is off in it, the file is unreadable or the mode is unknown."""
    import xml.etree.ElementTree as ET  # nosec B405 - the user's own local settings file, read only

    try:
        root = ET.fromstring(xml_text)  # nosec B314
    except ET.ParseError:
        return None
    profiles = list(root.iter("Profile"))
    wanted = game_exe.strip().lower()
    chosen = default = None
    for prof in profiles:
        path = (prof.findtext("Path") or "").strip().replace("/", "\\")
        if not path:
            default = default if default is not None else prof
        elif wanted and path.rsplit("\\", 1)[-1].lower() == wanted and chosen is None:
            chosen = prof
    prof = chosen if chosen is not None else default
    if prof is None:
        return None
    kind = (prof.findtext("FrameGeneration") or "").strip().upper()
    if kind == "LSFG3":
        if (prof.findtext("LSFG3Mode1") or "").strip().upper() == "ADAPTIVE":
            target = _float(prof.findtext("LSFG3Target"))
            return LsProfile(True, target=target) if target else None
        mult = _float(prof.findtext("LSFG3Multiplier"))
        return LsProfile(False, multiplier=mult) if mult and mult > 1 else None
    if kind == "LSFG2":
        mode = (prof.findtext("LSFG2Mode") or "").strip().upper().lstrip("X")
        mult = _float(mode)
        return LsProfile(False, multiplier=mult) if mult and mult > 1 else None
    return None


class LsSettings:
    """Reads the Lossless Scaling settings (re-read only when the file changed). Nothing from it is ever logged."""

    def __init__(self, path: str | Path | None = None) -> None:
        self._path = Path(path) if path else None
        self._mtime = -1.0
        self._text = ""

    def _file(self) -> Path | None:
        if self._path is not None:
            return self._path
        import os

        base = os.environ.get("LOCALAPPDATA")
        return Path(base) / "Lossless Scaling" / "Settings.xml" if base else None

    def profile(self, game_exe: str) -> LsProfile | None:
        f = self._file()
        try:
            if f is None:
                return None
            mtime = f.stat().st_mtime
            if mtime != self._mtime:
                self._text, self._mtime = f.read_text(encoding="utf-8-sig", errors="replace"), mtime
        except OSError:
            return None
        return parse_ls_profile(self._text, game_exe)


def estimate_output(real: float, profile: LsProfile | None, refresh_hz: float | None) -> float | None:
    """The frame rate Lossless Scaling puts out: adaptive = its target, fixed = real x multiplier, both capped by the
    refresh rate of the game's monitor and never below the real rate. None = no frame generation configured."""
    if profile is None or real <= 0:
        return None
    out = profile.target if profile.adaptive else (real * profile.multiplier if profile.multiplier else None)
    if out is None:
        return None
    if refresh_hz and refresh_hz > 0:
        out = min(out, refresh_hz)
    return max(out, real)


def combine_estimated(game: FpsReading, profile: LsProfile | None, refresh_hz: float | None) -> FpsReading:
    """Lossless Scaling's presents are not in the data (running as administrator hides them from a normal PresentMon):
    real = the game's present rate, displayed = `estimate_output` flagged `estimated`. Without a usable profile or when
    the estimate is not clearly above the game's rate, the game's own reading."""
    if game.displayed is None:
        return game
    real = game.real if game.generated and game.real is not None else game.displayed
    out = estimate_output(real, profile, refresh_hz)
    if out is None or out < real * LS_MIN_RATIO:
        return game
    return FpsReading(round(out, 1), round(real, 1), game.low1, True,
                      tuple(k for k in TECH_ORDER if k in {*game.techs, "lsfg"}), True)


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


def build_args(exe: str | Path, pid: int, session: str = SESSION_NAME, names: tuple[str, ...] = (),
               lite: bool = False) -> list[str]:
    """The command line. Never `--restart_as_admin`: the overlay does not elevate anything. With `names` (the game's
    exe plus Lossless Scaling) the filter is by process NAME, repeated; a `--process_id` next to names would win and
    silence the names (checked live on 2.6.1), so it is left out then."""
    target = [a for n in names for a in ("--process_name", n)] if names else ["--process_id", str(int(pid))]
    if lite:
        # 14. 12. 2026 live: with Lossless Scaling scaling the game, a full session lost almost all events (69 rows in
        # 10 s); without display tracking the same game gave a steady 118.7 presents/s. Only the present cadence is
        # needed then (the output comes from the LS profile).
        return [str(exe), *target, "--output_stdout", "--no_console_stats", "--no_track_display", "--no_track_gpu",
                "--no_track_input", "--session_name", session, "--stop_existing_session", "--terminate_on_proc_exit"]
    return [str(exe), *target, "--output_stdout", "--no_console_stats", "--track_frame_type",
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
        self._names: tuple[str, ...] = ()  # name filter (game + Lossless Scaling); empty = filter by PID only
        self._ls_names: frozenset[str] = frozenset()
        self._proc: Proc | None = None
        self._agg = FpsAggregator()
        self._ls = FpsAggregator()  # the Lossless Scaling process (name mode only)
        self._status = "off"
        self._gen = 0  # bumped on every start / stop: a reader thread of an older process ignores what it reads
        self._retry_at = 0.0
        self._ls_profile: Callable[[], LsProfile | None] | None = None  # active Lossless Scaling profile (estimate)
        self._refresh: Callable[[], float | None] | None = None  # refresh rate of the game's monitor
        self._last_mode: tuple | None = None

    def available(self) -> bool:
        return self._runner is not _Popen or self.exe.is_file()

    def target(self) -> int | None:
        with self._lock:
            return self._pid

    def set_target(self, pid: int | None, game_name: str | None = None, ls_names: tuple[str, ...] = (),
                   ls_profile: Callable[[], LsProfile | None] | None = None,
                   refresh: Callable[[], float | None] | None = None) -> None:
        """`ls_names` (with `game_name`) = Lossless Scaling is scaling the game: PresentMon then also reports its
        process. A change of that set restarts PresentMon (rare: Lossless Scaling started / stopped). `ls_profile` /
        `refresh` feed the estimate used while Lossless Scaling's own rows are missing."""
        self._ls_profile, self._refresh = ls_profile, refresh
        names = (game_name, *ls_names) if (pid is not None and game_name and ls_names) else ()
        with self._lock:
            now = self._clock()
            if pid is None:
                if self._pid is not None or self._proc is not None:
                    self._stop_locked()
                self._pid = None
                self._names = ()
                self._status = "off"
                return
            same = pid == self._pid and names == self._names
            if same and self._proc is not None:
                return  # running
            if same and self._status in ("permission", "missing"):
                return  # a state that retrying cannot fix (the user must act first)
            if same and now < self._retry_at:
                return
            self._stop_locked()
            self._start_locked(pid, names, frozenset(n.lower() for n in ls_names) if names else frozenset())

    def set_lite(self, lite: bool) -> None:
        """Lossless Scaling runs: measure the game with a light session (present cadence only). Restarts PresentMon
        only when the value changes (Lossless Scaling started / quit)."""
        with self._lock:
            lite = bool(lite)
            if lite == getattr(self, "_lite", False):
                return
            self._lite = lite
            if self._pid is not None:
                pid, names, ls = self._pid, self._names, self._ls_names
                self._stop_locked()
                self._start_locked(pid, names, ls)

    def set_ls_active(self, active: bool) -> None:
        """Lossless Scaling is scaling the game right now (its output window covers the game's monitor). No restart."""
        with self._lock:
            self._ls_active = bool(active)

    def state(self) -> FpsState:
        with self._lock:
            status = self._status
            if status != "ok":
                return FpsState(status, FpsReading())
            now = self._clock()
            if not self._names:
                present = self._agg.reading(now, "present")
                if getattr(self, "_ls_active", False) and self._ls_profile is not None:
                    # Lossless Scaling scales the game: its display column says nothing (mostly 0 under LS' window),
                    # the present cadence is the real FPS, the output is estimated from the LS profile
                    try:
                        profile = self._ls_profile()
                        refresh = self._refresh() if self._refresh else None
                    except Exception:  # noqa: BLE001
                        profile, refresh = None, None
                    out = combine_estimated(present, profile, refresh)
                    self._log_mode("pid", False, out.estimated)
                    return FpsState(status, out)
                shown = present if getattr(self, "_lite", False) else self._agg.reading(now)  # lite: no display column
                if shown.displayed is None or (present.displayed and shown.displayed < 0.6 * present.displayed
                                               and not shown.generated):
                    shown = present  # display column mostly 0 (composed under another window): the present cadence
                self._log_mode("pid", False)
                return FpsState(status, shown)
            game = self._agg.reading(now, "present")  # the game's own presents: real FPS, whatever LS does
            if not getattr(self, "_ls_active", True):  # unknown = scaling (the name filter implies it)
                # Lossless Scaling runs but is not scaling the game now: the game's own picture. Its display column can
                # be mostly 0 while composed under another window, so the present cadence is used when it is far off.
                shown = self._agg.reading(now)
                if shown.displayed is None or (game.displayed and shown.displayed < 0.6 * game.displayed):
                    shown = game
                self._log_mode("name", False, False)
                return FpsState(status, shown)
            # 14. 12. 2026 live: Lossless Scaling rows reach an unelevated session only now and then (adaptive mode,
            # lost ETW events), so a measured LS rate flipped between ~165, the game's rate and nothing - the counter
            # jumped and RFPS showed the displayed value. The LS output therefore always comes from its profile
            # (adaptive target / multiplier, capped by the refresh rate) and is marked estimated.
            try:
                profile = self._ls_profile() if self._ls_profile else None
                refresh = self._refresh() if self._refresh else None
            except Exception:  # noqa: BLE001
                profile, refresh = None, None
            out = combine_estimated(game, profile, refresh)
            self._log_mode("name", False, out.estimated)
            return FpsState(status, out)

    def _log_mode(self, mode: str, ls_rows: bool, estimated: bool = False) -> None:
        """INFO once per change: PID or name mode, whether Lossless Scaling rows are measured, whether FPS is estimated."""
        key = (self._pid, mode, ls_rows, estimated)
        if key != self._last_mode:
            self._last_mode = key
            log.info("FPS mode: %s filter, pid %s, Lossless Scaling rows %s, estimated %s", mode, self._pid,
                     "measured" if ls_rows else "none", estimated)

    def stop(self) -> None:
        """Stop PresentMon and close its trace session (a killed process could leave the session behind)."""
        with self._lock:
            self._stop_locked()
            self._pid = None
            self._status = "off"

    # --- internals
    def _start_locked(self, pid: int, names: tuple[str, ...] = (), ls_names: frozenset[str] = frozenset()) -> None:
        self._pid, self._names, self._ls_names = pid, names, ls_names
        if not self.available():
            self._status = "missing"
            log.warning("PresentMon not found at %s - run scripts\\get_presentmon.py", self.exe)
            return
        self._agg, self._ls = FpsAggregator(), FpsAggregator()
        try:
            proc = self._runner(build_args(self.exe, pid, self.session, names, getattr(self, "_lite", False)))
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

    def _route(self, frame: Frame) -> None:
        """Which process a row belongs to (caller holds the lock). PID mode: everything is the game's."""
        now = self._clock()
        if self._names:
            if frame.app.lower() in self._ls_names:
                self._ls.add(frame, now)
                return
            if frame.pid is not None and frame.pid != self._pid:
                return  # another instance of the same exe
        self._agg.add(frame, now)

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
                    self._route(frame)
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
