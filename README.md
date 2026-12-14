# Ultimate Overlay

A hotkey overlay for Windows 11. Press **Ctrl+Shift+O** and a small panel slides in with media controls, live PC
performance, GPU/CPU temperatures and a hardware health monitor. Press the hotkey again (or **Esc**) and it is gone.

While hidden it stays almost free: it reads a handful of values every 5 seconds (about 1 ms of work), so it
costs no noticeable performance while you game. If something goes wrong (overheating, power draw, full memory) it
shows a non-intrusive alert that never steals focus and lets mouse clicks pass through.

An optional integration shows the status of the Jarvis local voice assistant. It does nothing when Jarvis is not running.

![Ultimate Overlay in the sections layout: PC performance, clock and now playing](docs/images/overlay-sections.png)

## What's new in 0.2.0

**In-game mini counter.** A small always-on-top strip in a corner of the game's screen with **FPS**, **RFPS** (real FPS) and the
1 % low - the things the other widgets do not show (CPU / GPU temperature, GPU load and a clock are optional items). It never takes focus and, while a game is in front,
mouse clicks pass straight through it. It is part of the overlay: **Ctrl+Shift+O** shows and hides it together with
the other windows (if it is enabled in **Settings**), and you can **drag it with the mouse** and lock it like a section
window. **Ctrl+Shift+F** stays as an extra on / off switch just for the counter.

![The in-game counter: FPS 64, GPU 63 °C, GPU load 54 %](docs/images/counter.png)

- FPS comes from Intel's [PresentMon](https://github.com/GameTechDev/PresentMon) (MIT), measured only for the game in
  the foreground and only while the counter is shown.
- With frame generation it shows two cells, e.g. `FPS · DLSS FG + LSFG` = `240` and **`RFPS`** = `60`: frames the
  screen got vs frames the game actually rendered (RFPS has the same label in every language), and which technologies
  are stacked (the tag can be switched off in Settings). Without frame generation RFPS equals FPS, so the cell never
  disappears. A `~` before the FPS number (`~165`) means it is **estimated** (see Lossless Scaling below). Layers are never double-counted; if the signals contradict each other only the displayed number is shown.

  | Technology | How it is detected | Verified live |
  |---|---|---|
  | AMD AFMF, Intel XeSS-FG | PresentMon `FrameType` | no |
  | AMD FSR 3 / 4 frame generation | `FrameType` "AMD FSR-FG" - only with a PresentMon build that knows it (2.6.1 does not) and a game / driver that emits the events | no |
  | NVIDIA DLSS Frame Generation / Multi Frame Generation | Reflex / PC Latency markers (`MsBetweenSimulationStart`) | no |
  | Lossless Scaling (LSFG), also on top of the above | its own process is measured too when PresentMon sees it (one session, filtered by process name). When it does not (its presents are often invisible), RFPS is the game's own present rate and FPS is **estimated** from the active Lossless Scaling profile in `%LOCALAPPDATA%\Lossless Scaling\Settings.xml` (read only; the game's profile by exe name, else the default one): adaptive mode = its target, a fixed multiplier = RFPS x multiplier, both capped by the monitor's refresh rate; shown with a `~` | no |
  | NVIDIA Smooth Motion, in-engine frame generation without markers (old FSR 3.0, mods) | **not detectable** - PresentMon only sees the game's own presents, so you get one displayed number | - |

  Only plain FPS (no frame generation) has been verified on a real game so far.
- The strip never jumps: every cell has a fixed width reserved for its worst case (4-digit FPS, `100°C`, `100%`, the
  the RFPS cell, the longest technology tag if shown), digits are tabular, and the window size depends only on the
  items, the language and the tag option, never on the current values.
- The counter stays on the monitor of the last game it saw (or at the place you dragged it to); focusing another monitor
  does not move it.
- English and Czech, with a language switch in the new **Settings** card (gear button in the panel header).

Full list in [CHANGELOG.md](CHANGELOG.md).

## Features

| Card / section | What it does | Data source |
|---|---|---|
| **Hardware health** | What is wrong right now, what is being watched, recent events, a button for a test alert | The same sensors, evaluated against the thresholds below |
| **Now playing** | Title, artist, artwork, progress, previous / play-pause / next, system volume and mute | Windows media session (the same one the media keys use): browsers, Spotify, VLC, ... |
| **Processor** | Total and per-thread load, frequency, RAM, one-minute graph, temperature and power | `psutil`; temperature and power from HWiNFO (optional) |
| **Graphics** | Load and VRAM per GPU; on NVIDIA also temperature, power and fan | Windows performance counters (NVIDIA, AMD, Intel) + NVML |
| **Network and disk** | Download / upload and read / write rates, extra temperatures | `psutil`, HWiNFO |
| **Top programs** | What is using the most CPU and memory right now | `psutil` |
| **In-game counter** | FPS, RFPS (real FPS) and 1 % low (optionally temperatures, GPU load, clock) in a slim always-on-top strip | PresentMon, NVML / HWiNFO |
| **Jarvis** (optional) | Assistant mode, one Turn on / Turn off button, mute microphone, open Jarvis | Local Jarvis on `127.0.0.1:8765` |

Controls: **Ctrl+Shift+O** show / hide (including the in-game counter when it is enabled), **Ctrl+Shift+F** turn the in-game counter on / off, **Esc** hide, **Space** play / pause. Drag the panel by its top bar; the position
is remembered, and double-clicking the bar snaps it back to the screen edge. Position and height are recomputed on
every show, so resolution and monitor changes are handled. There are no scrollbars: the window fits its content.

### Panel or sections

By default there is one panel. The **Split into sections** button turns each section (Clock, Now playing, PC
performance, Hardware health, Jarvis) into its own small window. Each window has a lock (a locked window stays put),
a "merge back into the panel" button and a hide button. Hidden sections are re-enabled in the **Layout** card of the
panel. The hotkey shows and hides all windows at once. The layout is saved in `data/layout.json`, and saved
positions are snapped onto the monitors that are connected at that moment.

### Click-through in games

When a full-screen game is in the foreground, the mouse passes through the overlay (no hover, no clicks), so it can
never get in your way. Disable with `click_through_in_game = false` in `[window]`. Alerts are always click-through and
never take focus. They are visible over borderless-window games, not over exclusive fullscreen.

### In-game counter

A slim strip that stays on screen while you play: **FPS**, **RFPS** and the 1 % low FPS (the defaults). CPU
temperature, GPU temperature, GPU load and a clock are optional items in Settings (the PC performance widget already
shows the first three). A saved item list equal to the old default (FPS + temperatures + load) is switched to the new
default once; a list you customised is left alone. A reading that is missing for a moment keeps its last value for
3 seconds instead of blinking. It is its own always-on-top window that never takes the focus. It is a
widget of the overlay and behaves like the section windows:

- **Show / hide.** The main hotkey (**Ctrl+Shift+O**, also Esc) shows and hides it together with the other windows - but
  only if *Show the counter* is ticked in **Settings**. A disabled counter never appears with the overlay.
- **Ctrl+Shift+F** (`[counter] hotkey`, set it to `""` to disable) is an optional extra, independent of the overlay:
  while the counter is showing it switches the counter off (saved, like unticking the setting); otherwise it switches it
  on and shows it right away, even over a hidden overlay. When the main hotkey has hidden an enabled counter, Ctrl+Shift+F
  reveals it again instead of disabling it. Hiding the overlay always hides the counter too; showing it brings an enabled
  counter back.
- **Drag and lock.** While unlocked, drag the strip itself (there is no header). Hover it and a small lock appears in the
  corner (the same lock as on the section windows): a locked counter stays put. The place is saved in `data/layout.json`
  (with the lock) and snapped onto a connected monitor, so an unplugged monitor never strands it off screen.
- **Corner.** The *Corner* setting is only the default place. Choosing another corner (or **Reset position** in Settings)
  forgets the dragged place and puts it into that corner of the monitor of the last game it saw; it does not follow
  whatever window you focus (e.g. on another monitor).
- **Click-through.** While a full-screen game is in the foreground the counter lets the mouse through (the same rule as
  the other windows, `click_through_in_game`); with no game in front (e.g. the overlay shown over the desktop) it can be
  grabbed and dragged. It never activates, so it does not steal the focus.
- **Stable size.** Cells have fixed widths (see above), so the strip does not change size or shift as values change.

Frame generation (NVIDIA DLSS FG, AMD AFMF / FSR FG, Intel XeSS-FG) makes the number you see higher than what the
game really renders. When generated frames are detected the counter shows both: `FPS` `142` and `RFPS` `71`
(displayed frames, and the frames the game itself rendered; the RFPS cell is always reserved). Without frame generation
both cells show the same number.
"1 % low" is the frame rate of the slowest 1 % of the game's own frames over the last 5 seconds.

FPS comes from Intel's [PresentMon](https://github.com/GameTechDev/PresentMon) console application, run only while the
counter is visible **and** a game is in the foreground (the same borderless / fullscreen detection as the click-through
feature), for that one process. It is restarted when the foreground game changes and stopped otherwise, so it costs
nothing outside games. Download it once (it is not bundled; 980 KB, MIT licence, size and SHA-256 are verified and a
mismatch is refused):

```powershell
.venv\Scripts\python scripts\get_presentmon.py      # -> tools\presentmon\PresentMon-2.6.1-x64.exe
```

**Permission (one time).** PresentMon listens to Windows event tracing (ETW), which needs administrator rights or
membership in the *Performance Log Users* group. The overlay never elevates itself. Until this is done the counter
shows **FPS: needs permission**. Open PowerShell **as administrator**, run the command, then sign out and in again:

```powershell
Add-LocalGroupMember -SID S-1-5-32-559 -Member $env:USERNAME
```

Works over borderless-window and windowed games; like the alerts it does not appear over **exclusive fullscreen**
(switch the game to borderless / "fullscreen windowed"). A game that fills its monitor is detected automatically; for a
window that does not, set `any_window = true`. Generated frames are only reported for the techniques PresentMon can
tell apart (XeSS-FG and AFMF at the moment); with others you see the single displayed number.

```toml
[counter]
enabled = false                 # "Show the counter": part of the overlay, shown / hidden with Ctrl+Shift+O
hotkey = "ctrl+shift+f"
corner = "top-left"             # top-left | top-right | bottom-left | bottom-right
items = ["fps", "rfps", "fps_low"]   # also "cpu_temp", "gpu_temp", "gpu_load", "clock"
opacity = 0.85
presentmon_path = "tools/presentmon/PresentMon-2.6.1-x64.exe"
```

### Hardware alerts

When a value stays over its limit for `sustain_s` (10 s, so short spikes do not alarm), you get:

- a banner at the top centre of the screen for 8 s (no focus, mouse passes through),
- a Windows sound (`sound = false` disables it),
- an entry on the Hardware health card, which stays while the problem lasts, plus a line in `logs\overlay.log`.

The alert repeats every 10 minutes while the problem persists (`repeat_min`) and clears once the value is clearly
below its limit for 15 s.

| Watched | Default limit | Source |
|---|---|---|
| GPU core temperature | warn 83 C; critical = the card's own throttle temperature | NVML |
| GPU memory / hotspot temperature | warn 95 C, critical 105 C | NVIDIA driver (NVAPI), or HWiNFO |
| GPU power | card power limit + 10 % | NVML |
| GPU throttling (thermal / power) | as soon as the card reports it | NVML |
| GPU fan stopped | 0 % at 70 C or more | NVML |
| VRAM | 96 % | NVML / Windows counters |
| RAM | warn 95 %, critical 98 % | `psutil` |
| CPU temperature | warn 88 C, critical 95 C | HWiNFO |
| CPU power | 150 W | HWiNFO |
| Drive / SSD controller / board temperature | 65 / 75 C, 85 / 95 C, 90 / 105 C | HWiNFO |
| Hot while idle (suspected cooling problem) | CPU 75 C under 20 % load, GPU 70 C under 15 %, for over a minute | NVML, HWiNFO |

A limit of `0` disables that check; `[alerts] enabled = false` disables monitoring entirely. Without HWiNFO only the
NVIDIA GPU, RAM and VRAM are watched, and the card says what is not being monitored.

NVML only exposes the GPU core temperature. The extra sensors (memory junction temperature, and hotspot on RTX 30/40)
are read through an undocumented NVAPI call that monitoring tools also use, without admin rights. It may stop
working after a driver update, in which case those readings simply disappear. RTX 50-series cards do not
publish a hotspot at all.

### CPU temperature via HWiNFO (optional)

Windows cannot read a desktop CPU temperature without a kernel driver, and this project does not ship one. Instead it
reads **HWiNFO**'s shared memory. HWiNFO needs administrator rights, so run the setup script once and confirm the
UAC prompt:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1           # one time
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1 -DryRun   # only print what would change
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1 -Remove   # undo
```

It configures HWiNFO (sensors only, shared memory enabled, start minimised to the tray) and creates a scheduled task
(`Ultimate Overlay HWiNFO`, no trigger) that the overlay starts when HWiNFO is not running, without a UAC prompt. The task
points at the HWiNFO executable in Program Files. The free HWiNFO turns shared memory off after 12 hours; this
project does not work around that. Without HWiNFO the CPU temperature shows as "-", and everything else keeps working.

## Requirements

- Windows 11 (WebView2 runtime, included with Windows 11)
- Python 3.10
- Optional: HWiNFO for CPU / drive / board temperatures and CPU power; an NVIDIA GPU for NVML / NVAPI sensors

## Install and run

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt

powershell -ExecutionPolicy Bypass -File scripts\start.ps1            # in the background, hidden until the hotkey
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Visible   # show right away
.venv\Scripts\python -m ultimate_overlay                              # in the foreground
.venv\Scripts\python -m ultimate_overlay --visible                    # in the console, shown (debugging)
.venv\Scripts\python -m ultimate_overlay --sample                     # print one sensor sample as JSON and exit
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1   # start with Windows (undo: uninstall_autostart.ps1)
```

Log: `logs\overlay.log` (crashes: `logs\crash.log`). Only one instance can run at a time.

## Configuration

Settings live in `config.toml`. Put personal overrides in `config.local.toml` next to it (git-ignored); it is merged on
top. An unknown key is an error at startup, so typos do not pass silently.

- `[hotkeys]` - `toggle` (default `ctrl+shift+o`); optional global `play_pause`, `next_track`, `prev_track` that also
  work while the overlay is hidden.
- `[window]` - `width`, `side` (`right` / `left`), `margin`, `start_visible`, `click_through_in_game`.
- `[layout]` - `mode = "panel" | "sections"` (the default; switching in the overlay is remembered).
- `[sensors]` - measuring interval, number of top programs, HWiNFO reading and its task name.
- `[alerts]` - all limits above, check interval, sustain time, repeat, banner duration, sound, phone forwarding.
- `[counter]` - `enabled`, `hotkey`, `corner`, `items`, `opacity`, `presentmon_path`, `any_window` (see *In-game counter*).
- `[jarvis]` - `enabled`, `url` (loopback only), optional `app_dir` that adds an "Open Jarvis" button.
- `[server]` - `enabled`, `port` (default 8766) for the local status endpoint.

## Language

The overlay speaks English (default) and Czech. Pick the language in the overlay (the gear button in the panel header,
Settings, Language; it applies immediately and is remembered in `data/layout.json`) or set it in `config.toml`:

```toml
[ui]
language = "en"   # "en" | "cs" | "auto" (auto = the Windows display language)
```

To add a language, copy `ultimate_overlay/locales/en.json` to `<code>.json` and translate the values (keep the keys
and the `{placeholders}`); it then shows up in the language select. Missing keys fall back to English. Logs stay English.

## Jarvis integration (optional)

Jarvis is a local voice assistant that can run on the same PC. If it is running, the overlay reads
`GET http://127.0.0.1:8765/api/status` and shows its state. The Jarvis card can send a single message to
`ws://127.0.0.1:8765/ws`, limited to switching mode (full / game / off), muting and stopping. If Jarvis is not
running, the card says so and nothing else happens. Set `[jarvis] enabled = false` to remove it. The overlay also sends
new alerts to Jarvis (`POST /api/notify`, title and body only) so it can forward them to a phone; control this with
`[alerts] phone` and `phone_level`.

The overlay exposes `GET http://127.0.0.1:8766/status` (JSON with the latest sensor sample and the health state)
for Jarvis. It binds to loopback only, checks the `Host` header against DNS rebinding, and never includes process
names. Disable it with `[server] enabled = false`.

JARVIS IS NOT YET OUT but eventually once I figure out everything it will probably possibly maybe be out (nevaaaah).

## Privacy

Everything is local. The overlay makes no internet connections and has no telemetry or accounts. The only network
traffic is on loopback (`127.0.0.1`): the status server on port 8766 and, if you use Jarvis, requests to its port
8765. Process names are never exposed through the status endpoint. Media titles are shown in the panel only.

## Tests

```powershell
.venv\Scripts\python -m pytest -q
```

The tests cover pure logic only (alerts, layout, placement, sensors, bridge); they need no GUI or network.

## Known limitations

- Background monitoring of AMD GPUs is limited; temperatures of AMD / Intel GPUs need HWiNFO.
- The overlay does not appear over exclusive-fullscreen games (borderless windows work).
- The in-game counter needs a one-time permission step for FPS (see *In-game counter*), and PresentMon recognises
  generated frames only for XeSS-FG and AFMF.

## Credits

- [pywebview](https://pywebview.flowrl.com/) with Microsoft Edge WebView2 for the window and UI
- [psutil](https://github.com/giampaolo/psutil) for system metrics
- [nvidia-ml-py](https://pypi.org/project/nvidia-ml-py/) (NVML) for NVIDIA sensors
- [PresentMon](https://github.com/GameTechDev/PresentMon) (Intel, MIT licence) for FPS in the in-game counter; downloaded by `scripts/get_presentmon.py`, not bundled
- [HWiNFO](https://www.hwinfo.com/) shared memory for CPU, drive and board sensors (not bundled)
- Windows media session APIs via the [winrt](https://github.com/pywinrt/pywinrt) projections
- [pycaw](https://github.com/AndreMiras/pycaw) and [pywin32](https://github.com/mhammond/pywin32) for volume control and Win32
- [tomli](https://github.com/hukkin/tomli) for TOML parsing on Python 3.10, [pytest](https://pytest.org/) for tests

The global hotkey uses the Win32 `RegisterHotKey` API directly; no keyboard-hook library is involved.

## Licence

MIT, see [LICENSE](LICENSE).
