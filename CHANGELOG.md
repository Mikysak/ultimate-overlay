# Changelog

## 0.2.0

- New: in-game mini counter (FPS and 1 % low by default; optional CPU / GPU temperature, GPU load and clock - they duplicate the PC performance widget, so they are off by default) in its own never-focused
  window, click-through while a full-screen game is in front. It is shown and hidden with the overlay by the main hotkey
  (only when enabled in Settings), can be dragged and locked like a section window (position and lock saved in
  `data/layout.json`, snapped to connected monitors; "Reset position" in Settings), and keeps its monitor instead of
  following the focus. An optional on / off hotkey for the counter alone (`[counter] hotkey`, none by default: Ctrl+Shift+F switched it off by accident in a game).
- The counter layout is stable: fixed cell widths reserved for the worst case, tabular digits, window size derived from the enabled items only (never from the current values).
- Section widgets: a window shrinks only for a real change (more than 24 px); small content flicker no longer resizes it.
- New: FPS from PresentMon 2.6.1 for the foreground game only, measured as the game's present cadence (about 1 s) with
  the 1 % low over 5 s. The game is always targeted by its PID with a light session (`--no_track_display --no_track_gpu
  --no_track_input`): a full session lost almost all events while Lossless Scaling ran (69 rows in 10 s), the light one
  gave a steady 118.7 presents/s. `scripts/get_presentmon.py` downloads the pinned release and verifies size and SHA-256.
  Frame generation is deliberately not detected: with in-game frame generation the number includes generated frames,
  with Lossless Scaling it is the game's own rate, not the scaled output.
- Fixed: the counter blinked once a second and the FPS value was sometimes missing. Cells are built once and only their
  text is updated; an empty reading keeps the last value for 3 s; the window is re-placed only when its place or size
  changes and the topmost flag is re-asserted every 5 s without a repaint.
- New: `[counter]` configuration section; English and Czech texts.
- The light background sample runs every 2 s (instead of 5 s) while the counter is visible.
