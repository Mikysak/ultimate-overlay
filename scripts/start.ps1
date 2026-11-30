# Starts Ultimate Overlay without a console window (hidden until the hotkey, default Ctrl+Shift+O).
#   -Visible   show the panel right away
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { Write-Host "CHYBA: nenalezeno $pyw - vytvor .venv (viz README.md)."; exit 1 }
$a = @("-m", "ultimate_overlay", "--log-file", "logs\overlay.log")
if ($args -contains "-Visible") { $a += "--visible" }
New-Item -ItemType Directory -Force -Path (Join-Path $root "logs") | Out-Null
Start-Process -FilePath $pyw -ArgumentList $a -WorkingDirectory $root
Write-Host "Ultimate Overlay spusten. Zobrazeni: klavesova zkratka z config.toml (vychozi Ctrl+Shift+O)."
