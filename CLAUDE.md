# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Ultimate Overlay: panel na klávesovou zkratku pro Windows 11 (média, výkon PC, Discord). S uživatelem mluv česky;
kód, identifikátory a commit zprávy anglicky. Uživatelská dokumentace je v `README.md`.

## Příkazy
```powershell
.venv\Scripts\python -m pytest -q                               # všechny testy (čistá logika, bez GUI a sítě)
.venv\Scripts\python -m pytest -q tests/test_sensors.py::test_rate
.venv\Scripts\python -m ultimate_overlay --sample               # jeden vzorek snímačů + médií jako JSON (bez okna)
.venv\Scripts\python -m ultimate_overlay --visible              # okno v konzoli
powershell -ExecutionPolicy Bypass -File scripts\start.ps1      # na pozadí (pythonw), log logs\overlay.log
```
Python 3.10 (`tomli`), `.venv`. Žádný linter ani build.

## Architektura
- `app.py` – `Controller` vlastní okno pywebview (WebView2; frameless, on-top, skryté do zkratky) a rozhoduje, kdy běží
  práce na pozadí. `Api` = metody volané ze stránky (`pywebview.api.*`); stav drží jen v atributech s podtržítkem,
  protože pywebview prochází veřejné atributy. `StatePoller` (média, hlasitost, Discord, Jarvis) a `sensors.Sampler`
  běží ve vlastních vláknech **jen když je overlay vidět** (`Sampler.active`) – skrytý overlay nesmí stát žádný výkon.
- `ui/index.html` – celé UI v jednom souboru, bez CDN. Každou sekundu volá `api.snapshot()` (vrací jen připravená data,
  nic neměří). Data vkládej přes `textContent`, ne `innerHTML` (názvy skladeb jsou cizí text).
- `media.py` – SMTC přes `winrt` (vlastní asyncio smyčka ve vlákně), hlasitost přes `pycaw` (COM: `CoInitialize`
  v každém volajícím vlákně). Záložní cesta = multimediální klávesa.
- `sensors/gpu.py` – čítače výkonu Windows (`GPU Engine`, `GPU Adapter Memory`; fungují pro všechny výrobce) spojené
  podle LUID se jmény z registru `HKLM\SOFTWARE\Microsoft\DirectX`; NVIDIA navíc NVML (teplota, příkon, větrák).
- `sensors/hwinfo.py` – teplota CPU ze sdílené paměti HWiNFO (`OpenFileMapping`, ne `mmap` – ten v `Global\` nemá právo).
- `hotkeys.py` – `RegisterHotKey` ve vlastním vlákně, `send_keys` pro zkratky Discordu.
- `config.py` – dataclassy ← `config.toml` ← `config.local.toml` (mimo git); `_merge` odmítá neznámé klíče.

## Pravidla
- Discord: žádné čtení/psaní přes token účtu (self-bot, proti pravidlům Discordu). Jen fokus okna, uživatelovy
  klávesové zkratky a webhooky; `discord.valid_webhook` nesmí pustit jinou adresu než discord.com.
- Adresy webhooků jsou tajné: patří do `config.local.toml`, nikdy do `config.toml`, logu ani commitů.
- Žádný ovladač v jádře ani spouštění jako správce kvůli snímačům.
- Okno testuj naostro krátce; uživatel na PC hraje. Simulované klávesy (`send_keys`) jdou do aktivního okna –
  před odesláním do Discordu ověř, že je v popředí.
- Na stejném PC běží hlasový agent Jarvis (`F:\Projekt OneForEverything`, port 8765); overlay čte jen jeho `/api/status`.
