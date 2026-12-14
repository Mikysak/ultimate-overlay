# Changelog

## 0.2.0

- New: always-visible in-game mini counter (FPS, CPU / GPU temperature, GPU load, optional 1 % low and clock) in its
  own click-through, never-focused window; **Ctrl+Shift+F** toggles it, the Settings card sets corner and items.
- New: FPS from PresentMon 2.6.1 for the foreground game only; with frame generation it shows displayed and real FPS
  (`FPS 142 · real 71`). `scripts/get_presentmon.py` downloads the pinned release and verifies size and SHA-256.
- New (experimental): NVIDIA DLSS Frame Generation / Multi Frame Generation is detected through Reflex / PC Latency
  markers (`--track_pc_latency`, `MsBetweenSimulationStart`); not yet verified on a DLSS FG game. Games without
  PC Latency data behave as before.
- New: `[counter]` configuration section; English and Czech texts.
- The light background sample runs every 2 s (instead of 5 s) while the counter is visible.
