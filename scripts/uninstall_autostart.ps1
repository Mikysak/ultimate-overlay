$lnk = Join-Path ([Environment]::GetFolderPath("Startup")) "Ultimate Overlay.lnk"
if (Test-Path $lnk) { Remove-Item $lnk -Confirm:$false; Write-Host "Autostart zrusen." } else { Write-Host "Autostart nebyl nastaven." }
