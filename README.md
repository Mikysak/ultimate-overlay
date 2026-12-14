# Ultimate Overlay

Panel na klávesovou zkratku (výchozí **Ctrl+Shift+O**) pro Windows 11: ovládání přehrávání, výkon a teploty PC
Na pozadí navíc **hlídá stav hardwaru** a upozorní, když je něco v nepořádku
(teplota, příkon, zaplněná paměť). Skrytý overlay jen jednou za 5 s přečte pár hodnot (asi 1 ms práce) – při hraní
nestojí žádný znatelný výkon.

## Co umí

| Karta | Co dělá | Odkud bere data |
|---|---|---|
| **Stav hardwaru** | co je právě v nepořádku, co se hlídá a poslední události; tlačítko na zkušební upozornění | vyhodnocení stejných snímačů (viz „Hlídání hardwaru“) |
| **Přehrávání** | co hraje (název, autor, obal, průběh), ⏮ ⏯ ⏭, hlasitost a ztlumení PC | systémové ovládání médií Windows – stejné, na které míří multimediální klávesy; funguje pro YouTube v prohlížeči, Spotify, VLC… |
| **Procesor** | vytížení celkem i po vláknech, frekvence, RAM, graf poslední minuty, teplota a příkon | `psutil`; teplota a příkon z HWiNFO (viz níže) |
| **Grafika** | pro každou kartu zátěž a VRAM; u NVIDIA i teplota, příkon a větrák | čítače výkonu Windows (NVIDIA, AMD i Intel) + NVML |
| **Síť a disk** | rychlost stahování/odesílání a čtení/zápisu, další teploty z HWiNFO | `psutil`, HWiNFO |
| **Nejvytíženější programy** | co právě žere procesor a paměť | `psutil` |
| sekce Jarvis | stav hlasového agenta (režim, reaktor), jedno tlačítko Zapnout / Vypnout (z „off“ pošle `full`, jinak `off`), Ztlumit mikrofon, Otevřít Jarvise; „Jarvis neběží“, když neodpovídá | `GET http://127.0.0.1:8765/api/status`; příkazy jedna zpráva na `ws://127.0.0.1:8765/ws` |

Ovládání: **Ctrl+Shift+O** zobrazit/skrýt, **Esc** skrýt, **mezerník** přehrát/pozastavit, ⏻ ukončit.
Panel jde chytit za horní lištu (hodiny) a přesunout kamkoli; poloha se pamatuje i po restartu (`state.json`). **Dvojklik na lištu** ho vrátí ke kraji obrazovky. Poloha a výška se počítají při každém zobrazení, takže se panel přizpůsobí aktuálnímu rozlišení a monitorům; když by uložená poloha už nebyla na obrazovce vidět, panel se přichytí ke kraji.
Zkratka je registrovaná globálně, takže ji dostane jen overlay – v jiných programech (např. správce záložek
v prohlížeči) po dobu běhu overlaye nic neudělá. Změna: `[hotkeys] toggle` v `config.toml`.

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
- `[alerts]` – hlídání hardwaru: limity, jak často kontrolovat, zvuk, délka upozornění (viz níže).
- `[discord]` – už neexistuje; starý `config.toml` s touto sekcí se načte a sekce se přeskočí (zapíše se do logu). `[jarvis]` – stav a ovládání hlasového agenta (`enabled`, `url` – jen loopback, `app_dir` – složka projektu Jarvise; když je nastavená, objeví se tlačítko „Otevřít Jarvise“ (spustí `<app_dir>\.venv\Scripts\pythonw.exe -m voice_agent app`), výchozí `""` = tlačítko skryté). Příkazy posílá Python, ne stránka; povoleno je jen `mode` (full/game/off), `mute` a `stop`. Pád procesu: `logs\crash.log` (faulthandler) a neošetřené výjimky všech vláken v `logs\overlay.log`.
- `[server]` – místní stavový server pro Jarvise (`enabled`, `port`, výchozí 8766; viz níže).

Neznámý klíč v konfiguraci je chyba při startu (překlep neprojde potichu).

### Hlídání hardwaru

Overlay průběžně vyhodnocuje snímače – když je vidět, každou sekundu, když je skrytý, každých 5 s (`interval_s`).
Když hodnota překračuje limit déle než `sustain_s` (10 s, aby krátká špička nebyla poplach), přijde upozornění:

- **okno nahoře uprostřed obrazovky** na 8 s – nebere fokus a propouští kliknutí, takže hře nepřekáží
  (přes exkluzivní fullscreen vidět není, přes bezokrajové okno ano),
- **zvuk** Windows (`sound = false` ho vypne),
- **karta „Stav hardwaru“** v panelu, kde problém zůstává, dokud trvá, a zápis do `logs\overlay.log`.

Dokud problém trvá, připomene se každých 10 minut (`repeat_min`, 0 = jen jednou). Upozornění zmizí, až hodnota
klesne zřetelně pod limit a vydrží tam 15 s.

| Co se hlídá | Výchozí limit | Zdroj |
|---|---|---|
| teplota grafiky (jádro) | varování 83 °C, kritická = teplota, při které karta sama zpomaluje (RTX 5070: 87 °C) | NVML |
| paměti grafiky (u starších karet i hotspot) | varování 95 °C, kritická 105 °C | neveřejné rozhraní ovladače NVIDIA (funguje i na pozadí, bez HWiNFO), případně HWiNFO |
| příkon grafiky | limit příkonu karty + 10 % (RTX 5070: 275 W) | NVML |
| grafika snižuje výkon (teplota, napájení) | hned, jak to karta ohlásí | NVML |
| větrák grafiky stojí | 0 % při 70 °C a víc | NVML |
| VRAM | 96 % | NVML / čítače Windows |
| RAM | varování 95 %, kritická 98 % | psutil |
| teplota procesoru | varování 88 °C, kritická 95 °C | HWiNFO |
| příkon procesoru | 150 W | HWiNFO |
| teploty disků / desky | 65 / 75 °C, deska 90 / 105 °C | HWiNFO |
| horko bez zátěže (podezření na chlazení) | procesor 75 °C pod 20 % zátěže, grafika 70 °C pod 15 %, déle než minutu | NVML, HWiNFO |

Veřejná knihovna NVIDIA (NVML) dává jen teplotu jádra. Další čidla čte overlay neveřejným voláním ovladače,
které používají i monitorovací programy – bez práv správce a bez HWiNFO. Na RTX 5070 tak získá **teplotu pamětí**
(ověřeno proti HWiNFO: stejná hodnota jako „GPU Memory Junction Temperature“). **Hotspot karty řady RTX 50
nezveřejňují** – nevidí ho ani HWiNFO; u karet RTX 30/40 ho overlay ukáže. Volání není zdokumentované: po
aktualizaci ovladače může přestat fungovat, overlay pak tato čidla jen přestane ukazovat.

Limit `0` v `[alerts]` danou kontrolu vypne, `enabled = false` vypne hlídání celé. Bez běžícího HWiNFO se hlídá jen
grafika NVIDIA, RAM a VRAM – karta to v panelu říká („Nehlídám: teplota procesoru“). Na pozadí se z grafik čte jen
NVIDIA (NVML); karta AMD se bez HWiNFO hlídá, jen když je panel vidět.

Disky mají vedle hlavní teploty i vedlejší čidla (HWiNFO „Drive Temperature 2/3“ – řadič bývá o 20–30 °C teplejší).
Overlay u každého disku ukáže nejteplejší z nich jako „<disk> řadič“ a hlídá ho vlastními limity
`drive_ctrl_temp_warn` / `drive_ctrl_temp_crit` (85 / 95 °C).

### Upozornění do telefonu (přes Jarvise)

Když hlídání ohlásí nový problém (nebo ho po čase připomene), overlay pošle upozornění Jarvisovi
(`POST <jarvis url>/api/notify`, JSON `title`, `body`, `level` = `warn`/`crit`, `source` = `overlay`), který ho doručí
do telefonu. Posílá se jen text upozornění (např. „RTX 5070: teplota 88 °C (limit 87 °C)“), nic dalšího, a jen na
adresu na tomto PC (`http://127.0.0.1…` / `http://localhost…`). Jarvis nemusí běžet – chyba se jen zapíše do logu.
- `[alerts] phone = true` – zapnout / vypnout posílání.
- `[alerts] phone_level = "crit"` – jen kritická upozornění; `"warn"` pošle i varování (pozor, varování o zaplněné
  VRAM je na tomto PC téměř pořád).

### Stavový server pro Jarvise

Overlay poslouchá na `127.0.0.1:8766` (`[server] port`, `enabled = false` ho vypne). `GET /status` vrátí JSON
`{"ok", "time", "sensors", "health"}` – poslední vzorek snímačů (bez žebříčku programů a historie, **žádné názvy
procesů se neposílají ven**) a stav hlídání. Jiné cesty dávají 404, jiné metody 405, cizí hlavička `Host` 403.
Když je overlay skrytý a hlídání vypnuté (`[alerts] enabled = false`), nic se neměří a vzorek může být starý.
Je-li port obsazený, overlay to zaloguje a běží bez serveru.

### Teplota procesoru (HWiNFO na pozadí)

Windows neumí teplotu stolního procesoru přečíst bez ovladače v jádře, proto ji overlay sám neměří a bere ji
z **HWiNFO** (na tomto PC je nainstalované). HWiNFO potřebuje práva správce, takže ho overlay nemůže skrytě
spustit sám – jednou je potřeba spustit nastavení a potvrdit dotaz správce:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1           # jednorázově (jedno potvrzení správce)
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1 -DryRun   # jen vypíše, co by změnil
powershell -ExecutionPolicy Bypass -File scripts\setup_hwinfo.ps1 -Remove   # vrátit zpět
```

Skript nastaví HWiNFO (jen senzory, sdílení hodnot, start minimalizovaně do oznamovací oblasti, bez úvodních oken)
a vytvoří naplánovanou úlohu „Ultimate Overlay HWiNFO“ bez spouštěče. Overlay ji při svém startu spustí, když
HWiNFO neběží (`[sensors] hwinfo_task`) – bez dotazu správce, bez okna a bez tlačítka na hlavním panelu; zůstane
jen ikona v oznamovací oblasti. Na konci skript sám vypíše, jestli overlay teplotu procesoru vidí.

Bezplatná verze HWiNFO sdílení hodnot po 12 hodinách vypne (znovu se zapne v jeho nastavení nebo jeho
restartem); skript to neobchází. Bez HWiNFO je u procesoru „– °C“; teplota grafiky NVIDIA funguje vždy.

### Panel, nebo sekce

Výchozí je jeden panel. Tlačítkem **Rozdělit na sekce** v horní liště se z každé sekce (Hodiny, Přehrávání, Výkon PC,
Stav hardwaru, Jarvis) stane vlastní malé okno ve stejném vzhledu. Každé okno má v liště:

- **🔓 / 🔒** – odemčené jde přetáhnout za lištu; zamčené zůstane na místě (nemá chytací plochu) a poloha i zámek se pamatují;
- **⧉** – „Spojit do panelu“ (zpět na jeden panel);
- **✕** – tuto sekci skrýt (vrátit ji jde v panelu v kartě **Rozložení**, kde se zaškrtávají zobrazené sekce).

Klávesová zkratka (Esc ve widgetu) ukazuje a skrývá všechna okna najednou. Rozložení (režim, a pro každou sekci
zapnuto / poloha / velikost / zámek) je v `data/layout.json` (není v gitu); uložená poloha se při každém zobrazení
přitáhne na monitor, který je právě připojený. Výchozí režim určuje `[layout] mode = "panel" | "sections"` v `config.toml`,
přepnutí v overlayi má přednost a pamatuje se. Nikde není posuvník: každé okno (widget i panel) po vykreslení změří výšku svého obsahu a nechá si ji nastavit (`Api.fit`, šířka a poloha zůstanou; zamčený widget se jen zvětší / zmenší). Výška se ukládá do `data/layout.json` (`h`, panel `panel_h`) a je omezená pracovní plochou monitoru. Všechna okna čtou stejná data (jeden sběr stavu), skrytá okna nic nekreslí.

## Vývoj

```powershell
py -3.10 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python -m pytest -q
```

Struktura: `ultimate_overlay/app.py` (okno, API pro stránku, řízení), `hotkeys.py`, `media.py`,
`sensors/` (`system.py`, `gpu.py`, `hwinfo.py`), `health.py` (vyhodnocení stavu), `banner.py` + `ui/banner.html`
(okno upozornění), `ui/index.html` (panel i widgety sekcí v jednom souboru, bez externích zdrojů), `layout.py` (režim, sekce, zámky, poloha).

## Co zatím chybí

- Hlídání grafiky AMD na pozadí (teplota a příkon přes HWiNFO, VRAM přes čítače Windows).
- Teplota grafik AMD/Intel (čítače Windows ji nemají) – přijde přes HWiNFO.
- Přes hru v exkluzivním fullscreenu se okno nezobrazí (bezokrajové okno ano).
- Trvale viditelný mini-ukazatel výkonu ve hře (FPS, teploty) – nápad na další verzi.
