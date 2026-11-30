# Ultimate Overlay

Panel na klávesovou zkratku (výchozí **Ctrl+Alt+O**) pro Windows 11: ovládání přehrávání, výkon a teploty PC
a rychlé akce pro Discord. Když je skrytý, nic neměří – při hraní nestojí žádný výkon.

## Co umí

| Karta | Co dělá | Odkud bere data |
|---|---|---|
| **Přehrávání** | co hraje (název, autor, obal, průběh), ⏮ ⏯ ⏭, hlasitost a ztlumení PC | systémové ovládání médií Windows – stejné, na které míří multimediální klávesy; funguje pro YouTube v prohlížeči, Spotify, VLC… |
| **Procesor** | vytížení celkem i po vláknech, frekvence, RAM, graf poslední minuty, teplota a příkon | `psutil`; teplota a příkon z HWiNFO (viz níže) |
| **Grafika** | pro každou kartu zátěž a VRAM; u NVIDIA i teplota, příkon a větrák | čítače výkonu Windows (NVIDIA, AMD i Intel) + NVML |
| **Síť a disk** | rychlost stahování/odesílání a čtení/zápisu, další teploty z HWiNFO | `psutil`, HWiNFO |
| **Nejvytíženější programy** | co právě žere procesor a paměť | `psutil` |
| **Discord** | přepnutí do Discordu s otevřeným hledáním chatu (Ctrl+K), tlačítka ztlumit/ohluchnout, rychlé zprávy do kanálu | okno Discordu, tvoje klávesové zkratky, webhooky |
| patička | stav hlasového agenta Jarvis (režim), pokud běží | `http://127.0.0.1:8765/api/status` |

Ovládání: **Ctrl+Alt+O** zobrazit/skrýt, **Esc** skrýt, **mezerník** přehrát/pozastavit, ⏻ ukončit.

## Spuštění

```powershell
powershell -ExecutionPolicy Bypass -File scripts\start.ps1            # na pozadí, skrytý do stisku zkratky
powershell -ExecutionPolicy Bypass -File scripts\start.ps1 -Visible   # rovnou zobrazený
.venv\Scripts\python -m ultimate_overlay --visible                    # v konzoli (ladění)
.venv\Scripts\python -m ultimate_overlay --sample                     # vypíše jeden vzorek snímačů jako JSON
powershell -ExecutionPolicy Bypass -File scripts\install_autostart.ps1   # spouštět s Windows (zrušení: uninstall_autostart.ps1)
```

Log: `logs\overlay.log`. Běžet smí jen jedna instance.

## Nastavení (`config.toml`)

- `[hotkeys] toggle` – zkratka overlaye. Volitelně `play_pause`, `next_track`, `prev_track`: globální zkratky,
  které fungují i při skrytém overlayi (např. pozastavit video ze hry).
- `[window]` – šířka, strana obrazovky (`right`/`left`), okraj.
- `[sensors]` – interval měření, počet programů v žebříčku, čtení z HWiNFO.
- `[discord]` – viz níže. `[jarvis]` – zobrazení stavu hlasového agenta.

Neznámý klíč v konfiguraci je chyba při startu (překlep neprojde potichu).

### Teplota procesoru

Windows neumí teplotu stolního procesoru přečíst bez ovladače v jádře, proto ji overlay sám neměří a bere ji
z **HWiNFO** (na tomto PC je nainstalované): spusť HWiNFO v režimu „Sensors-only“ a v nastavení zapni
**Shared Memory Support**. Bezplatná verze sdílenou paměť po 12 hodinách vypne (stačí znovu zapnout).
Bez HWiNFO je u procesoru „– °C“; teplota grafiky NVIDIA funguje vždy.

### Discord

- **Ztlumit / ohluchnout:** v Discordu nastav globální zkratky (Nastavení → Klávesové zkratky) a stejné zapiš do
  `mute_keys` / `deafen_keys`, např. `"ctrl+shift+m"`. Tlačítka se objeví, až budou vyplněné.
- **Rychlé zprávy do kanálu:** v Discordu u kanálu Upravit kanál → Integrace → Webhooky → Nový webhook,
  zkopíruj adresu a vlož ji do souboru **`config.local.toml`** (není v gitu – adresa webhooku je tajná):
  ```toml
  [discord.webhooks]
  general = "https://discord.com/api/webhooks/…"
  ```
  Zpráva přijde pod jménem webhooku (nebo `username`), ne pod tvým účtem. Hromadné zmínky (@everyone) jsou vypnuté.
- **Co záměrně neumí:** číst zprávy a psát pod tvým účtem přímo z overlaye. To jde jen přes token účtu
  („self-bot“), což pravidla Discordu zakazují a účty za to blokují.

## Vývoj

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest -q
```

Struktura: `ultimate_overlay/app.py` (okno, API pro stránku, řízení), `hotkeys.py`, `media.py`, `discord.py`,
`sensors/` (`system.py`, `gpu.py`, `hwinfo.py`), `ui/index.html` (vše v jednom souboru, bez externích zdrojů).

## Co zatím chybí

- Čtení z HWiNFO je pokryté testy na umělých datech, ale naostro neověřené (HWiNFO při vývoji neběželo).
- Teplota grafik AMD/Intel (čítače Windows ji nemají) – přijde přes HWiNFO.
- Přes hru v exkluzivním fullscreenu se okno nezobrazí (bezokrajové okno ano).
- Trvale viditelný mini-ukazatel výkonu ve hře (FPS, teploty) – nápad na další verzi.
