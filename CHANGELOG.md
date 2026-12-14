# Changelog

## 0.2.0

- New: always-visible in-game mini counter (FPS, CPU / GPU temperature, GPU load, optional 1 % low and clock) in its
  own click-through, never-focused window; **Ctrl+Shift+F** toggles it, the Settings card sets corner and items.
- New: FPS from PresentMon 2.6.1 for the foreground game only; with frame generation it shows displayed and real FPS
  (`FPS 142 · real 71`). `scripts/get_presentmon.py` downloads the pinned release and verifies size and SHA-256.
- New (experimental): NVIDIA DLSS Frame Generation / Multi Frame Generation is detected through Reflex / PC Latency
  markers (`--track_pc_latency`, `MsBetweenSimulationStart`); not yet verified on a DLSS FG game. Games without
  PC Latency data behave as before.
- New (experimental, unverified live): frame generation as a chain. FrameType values are classified (AMD AFMF, Intel
  XeSS-FG, AMD FSR-FG), DLSS FG comes from PC Latency, and Lossless Scaling (LSFG) is measured through its own process
  while its window covers the game's monitor (PresentMon is then started with `--process_name <game> --process_name
  LosslessScaling.exe`; a PID filter would silence the names). Real FPS is the innermost source, displayed FPS the
  outermost; the counter label names the layers (`FPS · DLSS FG + LSFG`). Option `[counter] show_tech` / a checkbox in
  Settings hides the tag. NVIDIA Smooth Motion and marker-less in-engine frame generation cannot be detected.
- New: `[counter]` configuration section; English and Czech texts.
- The light background sample runs every 2 s (instead of 5 s) while the counter is visible.
