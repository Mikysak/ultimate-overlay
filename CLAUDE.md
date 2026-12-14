# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Ultimate Overlay: panel na klávesovou zkratku pro Windows 11 (média, výkon PC, stav hardwaru, Jarvis). S uživatelem mluv česky;
kód, identifikátory a commit zprávy anglicky. Uživatelská dokumentace je v `README.md`.
**UI a všechny texty viditelné uživateli (okno, upozornění, tray, hlášky, logy) jsou anglicky** – repo je veřejné.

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
  protože pywebview prochází veřejné atributy. `StatePoller` (média, hlasitost, Jarvis) běží **jen když je
  overlay vidět**. `sensors.Sampler` měří naplno jen viditelný (`Sampler.active`); skrytý bere každých
  `alerts.interval_s` jen `sample_light()` (psutil + NVML + HWiNFO, ~1 ms – bez čítačů PDH a bez seznamu procesů).
  Skrytý overlay nesmí stát znatelný výkon: do lehkého vzorku nepřidávej nic drahého bez změření.
- `health.py` – čistá logika: `collect(sample, cfg.alerts)` udělá z každého vzorku `Check`y, `HealthMonitor.update`
  je vyhodnotí s prodlevou (`sustain_s`), hysterezí a připomínáním a vrátí události k oznámení. Volá se z vlákna
  snímačů (`Controller._on_sample`) pro plné i lehké vzorky (`partial=True` = neodstraňovat, co lehký vzorek neměří).
- `status_server.py` – místní HTTP server (stdlib, daemon vlákno, jen 127.0.0.1, port `[server] port` 8766):
  `GET /status` pro Jarvise = poslední vzorek jakéhokoli druhu (`Controller._last_sample`, plný i lehký) + `health_snapshot()`.
  Kontrola `Host` proti DNS rebindingu, žádné CORS, obsazený port jen varování. **Ven nikdy nejdou názvy procesů:**
  `build_status` odstraní `top` a `history`; nový klíč ve vzorku s osobními daty tam nepřidávej. Server jen čeká na požadavky.
- `jarvis.py` – příkazy pro Jarvise: `Api.jarvis_command(kind, value)` pošle JEDNU textovou zprávu `{"type", "value"}` na
  `ws://127.0.0.1:<port>/ws` (vlastní stdlib klient: `make_handshake`, `check_accept`, `encode_frame`, bez Origin, timeout 2 s).
  Jen loopback a jen druhy `mode` (full/game/off), `mute`, `stop`; UI posílá jen zapnout/vypnout; `launch_app` spouští Jarvise jen při nastaveném `[jarvis] app_dir`.
- `__main__.install_crash_hooks` – `faulthandler` do `logs/crash.log` (soubor drží otevřený po celý běh) + `sys.excepthook`
  a `threading.excepthook` do logu (po tichém pádu 2. 12. 2026).
- `phone.py` – nová upozornění (`raised`/`reminder`, úroveň dle `[alerts] phone_level`) se posílají Jarvisovi
  `POST /api/notify` ve vlastním vlákně (timeout 3 s, chyby jen debug log), jen na loopback adresu.
- `banner.py` + `ui/banner.html` – okno upozornění: druhé okno pywebview, které nebere fokus a propouští kliknutí
  (`WS_EX_NOACTIVATE | WS_EX_TRANSPARENT | WS_EX_LAYERED`), zobrazované přes Win32, ne přes `window.show()`.
- `placement.py` + `screen.py` – poloha panelu. Geometrie (pracovní plocha, velikost, poloha) se počítá při **každém**
  `Controller.show()` a při každém zobrazení upozornění, ne jednou při startu – rozlišení a monitory se za běhu mění.
  Uložená poloha po přetažení (za `<header class="pywebview-drag-region">`, dvojklik ji maže) je v `state.json` v kořeni
  (git-ignorováno); ukládá se při `hide()`/`quit()` porovnáním `GetWindowRect` s polohou, kam panel dal `show()`.
  `choose_position` ji použije jen když je lišta na virtuální ploše vidět, jinak přichytí ke kraji. Umístění a změna
  velikosti jdou jedním `SetWindowPos` ve fyzických pixelech před `window.show()` (pywebview `move` násobí DPI znovu).
- `layout.py` + režim sekcí – čistá logika (`Layout`, `SECTIONS`, `clamp_to_monitors`, `default_flow`, `plan`), soubor
  `data/layout.json` (git-ignorováno; ne `config.toml`). `[layout] mode = "panel"|"sections"` je jen výchozí, přepnutí
  za běhu (`Api.layout_mode` → `Controller.switch_mode`) se ukládá do souboru a má přednost. Sekce = `?section=<id>` téže
  `index.html` (jeden zdroj pravdy); `Api.init(section)` zná jen id z `SECTIONS`, jiné odmítne (`{"error"}`), stejně
  `section_lock/enable` – nové sekce přidej do `SECTIONS` i jako `data-sec` v HTML. Widgety (`Controller.widgets`, titul
  `Ultimate Overlay [id]`) se vytvářejí líně při prvním zobrazení v režimu sekcí (mimo obrazovku, po načtení se skryjí a
  vrátí fokus – stejná past jako u panelu), pak se jen skrývají. Zamčený widget nemá třídu `pywebview-drag-region`
  (`setLocked` v JS); polohu/velikost nezamčených bere `_remember_widgets` z `GetWindowRect` při skrytí, zamčení a konci.
  Polohy se při každém zobrazení přitahují na `screen.monitor_work_areas()`. Jeden `StatePoller`; `Api.snapshot` sdílí
  výsledek mezi okny 300 ms. Hlavní okno panelu se vytváří vždy (je „master“ pywebview).
- `counter.py` – herní mini počítadlo (FPS, teploty, zátěž GPU): vlastní okno `?section=counter` (není sekce rozložení – bez
  zámku a slotu; v `layout.PAGE_SECTIONS`), nebere fokus a propouští kliknutí; velikost okna z obsahu = `strip_size`.
  Počítadlo je součást overlaye: hlavní zkratka ho zobrazí / skryje s ostatními okny (`set_overlay_visible`; zobrazené jen když je `enabled`);
  Ctrl+Shift+F (`[counter] hotkey`, nesmí kolidovat s panelem) je extra přepínač `enabled` (zobrazené → vypne, skryté → zapne a ukáže).
  Přetahuje se za pruh (`pywebview-drag-region` na `#cstrip`, zámek při najetí), poloha x/y + `locked` v `data/layout.json`
  (`counter.note_rect` ji uloží při tiku, `counter_rect` přichytí na monitor), „Reset position“ / nový roh ji maže; okno má vždy
  `WS_EX_NOACTIVATE`, `WS_EX_TRANSPARENT` jen při hře v popředí (`screen.set_counter_style`). Roh se počítá z monitoru posledně
  viděné hry (`pick_area`), ne z popředního okna. Buňky mají pevné šířky (`item_width`, `strip_size` jen z položek + jazyka + show_tech). Výchozí položky `fps`, `rfps` (vlastní sloupec, štítek RFPS, bez FG = hodnota FPS), `fps_low`; staré výchozí (fps + teploty + zátěž) v `layout.json` se jednou migruje (`items_v`). `FpsHold` drží poslední hodnotu 3 s; `renderCounter` při změně jen hodnot nemění uzly.
  Volby z overlaye (zapnuto, roh, položky, štítek techniky)
  jsou v `data/layout.json` a mají přednost před `[counter]` (`counter.effective`). Při viditelném počítadle běží lehký vzorek každé 2 s.
- `fps.py` – FPS z **PresentMon 2.6.1** (konzole; `scripts/get_presentmon.py` ji stáhne s kontrolou SHA-256 do git-ignorované
  `tools/presentmon/`), jen pro hru v popředí; podproces v Job Objectu, jedna ETW relace `UltimateOverlayFps`
  (`--stop_existing_session`, `--track_pc_latency`). Výstup je CSV v **UTF-16** i přes rouru (čti inkrementálním dekodérem, řádky
  parsuj modulem `csv`, sloupce podle názvu). Vrstvy generování snímků: `FrameType` (XeSS-FG, AFMF, budoucí FSR-FG), DLSS FG přes PC Latency
  (`MsBetweenSimulationStart`), Lossless Scaling přes `--process_name <hra> --process_name LosslessScaling.exe` (PID filtr by
  jména umlčel); skládání vrstev a „real“ vs. zobrazené FPS = `fps.combine`. V name módu je hra VŽDY měřená přes present cadence (ne display sloupec – pod LS je skoro samá 0 → dřív „2“). Když PresentMon řádky LS nevidí, zobrazené FPS = odhad z `Settings.xml` LS (`parse_ls_profile` / `estimate_output`: adaptive = cíl, fixed = real × násobek, strop = obnovovací frekvence; příznak `estimated`, v počítadle `~`); naměřené řádky LS mají přednost. NVIDIA Smooth Motion a FSR 3.0 v enginu nejdou
  zjistit. DLSS FG a řetěz vrstev nejsou ověřeny naostro.
  **Past:** ETW relace přežije zabitý PresentMon. Ruční sonda musí mít vlastní `--session_name` a po ní `logman stop <jméno> -ets`;
  `UltimateOverlayFps` nikdy nezastavuj ručně (zbylé relace už jednou zablokovaly živé FPS).
- `ui/index.html` – celé UI v jednom souboru, bez CDN. Každou sekundu volá `api.snapshot()` (vrací jen připravená data,
  nic neměří). Data vkládej přes `textContent`, ne `innerHTML` (názvy skladeb jsou cizí text).
- `media.py` – SMTC přes `winrt` (vlastní asyncio smyčka ve vlákně), hlasitost přes `pycaw` (COM: `CoInitialize`
  v každém volajícím vlákně). Záložní cesta = multimediální klávesa.
- `sensors/gpu.py` – čítače výkonu Windows (`GPU Engine`, `GPU Adapter Memory`; fungují pro všechny výrobce) spojené
  podle LUID se jmény z registru `HKLM\SOFTWARE\Microsoft\DirectX`; NVIDIA navíc NVML (teplota, příkon, větrák).
- `sensors/nvapi.py` – další čidla NVIDIA neveřejným voláním NVAPI (`0x65FE3AAD`; jen pro jednu kartu). Sloty na
  RTX 5070 ověřeny 30. 11. 2026 proti HWiNFO: 1 = jádro, 2 = paměti, hotspot řada 50 nezveřejňuje.
- `sensors/hwinfo.py` – teplota CPU ze sdílené paměti HWiNFO (`OpenFileMapping`, ne `mmap` – ten v `Global\` nemá právo).
  Ověřeno naostro s HWiNFO 8.34: podpis v paměti je `HWiS`; páruj podle PŮVODNÍCH popisků (anglické, offset 12) –
  „uživatelské“ popisky (offset 140) HWiNFO překládá do češtiny. HWiNFO má v manifestu `uiAccess`, proto ho úloha
  spouští přes `rundll32 shell32.dll,ShellExec_RunDLL` (přímý start z Plánovače končí 0x800702E4).
  HWiNFO chce práva správce (UAC je zapnuté): overlay ho spouští jen přes naplánovanou úlohu z
  `scripts\setup_hwinfo.ps1` (`ensure_running`), nikdy přímo – přímý start by vyvolal dotaz správce. Úloha musí
  mířit na EXE v Program Files (jinak by šlo o díru pro povýšení práv). 12hodinový limit sdílení neobcházet.
- `hotkeys.py` – `RegisterHotKey` ve vlastním vlákně, `send_keys` (simulované klávesy, nyní nepoužité). Výchozí zkratka panelu je
  Ctrl+Shift+O (uživatel chtěl vlastní zkratku, se kterou se neotevře nic dalšího; Ctrl+Shift+J patří Jarvisovi).
  Autostart: zástupce ve složce Po spuštění (`scripts\install_autostart.ps1`), na tomto PC nainstalovaný.
- `config.py` – dataclassy ← `config.toml` ← `config.local.toml` (mimo git); `_merge` odmítá neznámé klíče.

## Lokalizace
- `i18n.py` + `locales/en.json` (zdroj pravdy, výchozí) a `cs.json`. Nový text viditelný uživateli = **klíč do všech souborů
  v `locales/`** (stejné klíče i `{parametry}`, hlídá `tests/test_i18n.py`); v Pythonu `t("klíč", param=…)`, v HTML `data-i18n` /
  `data-i18n-title`, v JS `t()`. Logy zůstávají anglicky. Logika nesmí záviset na přeloženém textu (klíče kontrol = stabilní id,
  např. `id` čidel, důvody omezení výkonu `temp_hw` …). Jazyk: `[ui] language` ← volba v overlayi (`data/layout.json`, `Layout.language`).
  Načítá se jen soubor aktivního jazyka, `en.json` až při prvním chybějícím klíči.

## UI a testy
- `tests/ui_render_check.js` + `tests/test_ui_render.py`: `index.html` se vykreslí v Node proti falešnému DOM (node z env `NODE`, PATH
  nebo `F:\DevTools\node-v26.14.0-win-x64\node.exe`; bez něj se test přeskočí). Chyby skriptu stránky jdou do logu přes `Api.js_error`;
  každá karta se vykresluje ve vlastním `try/catch`, aby pád jedné nevyprázdnil UI. **Lokální JS proměnnou nikdy nepojmenuj `t`** –
  zastíní překladovou funkci `t()` a UI zůstane prázdné (stalo se).

## Pasti pywebview / Win32 (zjištěno naostro)
- Průhledné okno pywebview samo zavolá `Show()` + `Activate()`, když začne načítat stránku – bez ohledu na
  `hidden=True`. Proto se panel vytváří mimo obrazovku (`OFFSCREEN`), po načtení se skryje a fokus se vrátí
  původnímu oknu; `show()` ho nejdřív přesune na místo.
- Zobrazení okna přes `SetWindowPos(..., SWP_SHOWWINDOW)` neposílá `WM_SHOWWINDOW` → WinForms má okno za skryté
  a WebView nic nevykreslí. Používej `ShowWindow`.
- V `ctypes` předávej úchyty typovaně (`c_void_p(-1)` pro `HWND_TOPMOST`); holé `-1` je 32bitové a volání tiše selže.
- Výchozí `min_size` okna je (200, 100) – nižší okno potřebuje vlastní `min_size`.

## Pravidla
- Discord je z overlaye odstraněný (sekce, `discord.py`, `[discord]`); starý config se sekcí se načte a sekce se přeskočí.
- **Žádné posuvníky:** `overflow:hidden` všude, okno se přizpůsobí obsahu – stránka změří výšku a zavolá `Api.fit(px)` (`Controller.fit_window`, `layout.fit_rect/clamp_fit`; widget i panel; výška v `data/layout.json`). Nikdy nevracej `overflow:auto`.
- V `index.html` nikdy nepřepisuj `className` karty sekce (`renderHealth` jednou smazal `sec-match` a widget „Stav hardwaru“ nic neukazoval) – jen `classList`.
- Karta Jarvis: jedno tlačítko Zapnout/Vypnout (`Api.jarvis_power`, `jarvis.power_target`) + ztlumení mikrofonu.
- Žádný ovladač v jádře ani spouštění jako správce kvůli snímačům.
- Upozornění nesmí hráči překážet: žádné braní fokusu, žádné zachytávání kliknutí, žádné okno, které se nedá
  vypnout v `[alerts]`. Výchozí limity nesmí hlásit běžný provoz tohoto PC (RAM bývá kolem 90 %, VRAM kolem 93 %).
- Okno testuj naostro krátce; uživatel na PC hraje.
- Na stejném PC běží hlasový agent Jarvis (`F:\Projekt OneForEverything`, port 8765); overlay čte jen jeho `/api/status`.
- **Vydání** (repo je veřejné): verze v `ultimate_overlay/__init__.py` + `CHANGELOG.md`, README „What's new“ se snímky v `docs/images/`.
  Snímky jen z oken overlaye (PrintWindow), nikdy zbytek obrazovky; žádná osobní data (názvy skladeb a náhledy médií nahraď).
- **Živý test:** overlay běží z této složky přes úlohu plánovače `\Jarvis\Ultimate Overlay`. Restart = ukončit procesy `pythonw`,
  jejichž příkazový řádek obsahuje `ultimate_overlay`, a spustit tu úlohu. Rozložení, jazyk a volby počítadla jsou v `data/layout.json`.
