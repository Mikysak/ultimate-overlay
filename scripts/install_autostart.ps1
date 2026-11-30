# Creates a shortcut in the Startup folder so the overlay starts with Windows (hidden until the hotkey).
# Remove it again with: scripts\uninstall_autostart.ps1
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $root ".venv\Scripts\pythonw.exe"
if (-not (Test-Path $pyw)) { Write-Host "CHYBA: nenalezeno $pyw - vytvor .venv (viz README.md)."; exit 1 }
$lnk = Join-Path ([Environment]::GetFolderPath("Startup")) "Ultimate Overlay.lnk"
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = "-m ultimate_overlay --log-file logs\overlay.log"
$s.WorkingDirectory = $root
$s.WindowStyle = 7
$s.Description = "Ultimate Overlay"
$s.Save()
Write-Host "Autostart vytvoren: $lnk"
