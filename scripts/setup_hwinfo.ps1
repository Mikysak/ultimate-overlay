# One-time setup so that HWiNFO runs hidden in the background for the overlay (CPU temperature and power,
# drive / board temperatures, GPU hot spot). Needs ONE administrator confirmation; afterwards no prompt ever appears.
#
#   scripts\setup_hwinfo.ps1            set up (asks for administrator rights once)
#   scripts\setup_hwinfo.ps1 -DryRun    only print what would change (no administrator rights needed)
#   scripts\setup_hwinfo.ps1 -Remove    remove the task again and restore HWiNFO's original settings
#
# What it does:
#   1. HWiNFO64.INI: sensors-only mode, shared memory on, start minimized to the notification area, no welcome
#      screen, no summary window (a backup of the original file is kept next to it).
#   2. A scheduled task "Ultimate Overlay HWiNFO" WITHOUT a trigger, running HWiNFO with highest privileges as the
#      logged-on user. HWiNFO needs administrator rights for its driver; started through the task it gets them
#      without a UAC prompt. The overlay starts the task when HWiNFO is not running.
#      The task starts HWiNFO through rundll32 (ShellExecute), because HWiNFO's uiAccess manifest makes a direct
#      start from the Task Scheduler fail. Both rundll32 and the EXE live in folders writable only by
#      administrators - do not point the task elsewhere.
# Note: the free HWiNFO switches shared memory off after 12 hours; this setup does not work around that.
param(
    [switch]$DryRun,
    [switch]$Remove,
    [string]$HwinfoDir = "C:\Program Files\HWiNFO64",
    [string]$TaskName = "Ultimate Overlay HWiNFO",
    [switch]$Elevated
)
$ErrorActionPreference = "Stop"
$exe = Join-Path $HwinfoDir "HWiNFO64.EXE"
$ini = Join-Path $HwinfoDir "HWiNFO64.INI"
$backup = "$ini.before-overlay"
$root = Split-Path -Parent $PSScriptRoot

# key -> value in the [Settings] section
$want = [ordered]@{
    SensorsOnly = 1; SensorsSM = 1; OpenSystemSummary = 0; ShowWelcomeAndProgress = 0
    MinimalizeMainWnd = 1; MinimalizeSensors = 1; MinimalizeSensorsClose = 1; AutoUpdate = 0
}

function Set-IniValues([string[]]$Lines, [string]$Section, $Values) {
    # Returns the lines with every key of $Values set inside [$Section] (the section is appended if missing).
    $out = New-Object System.Collections.Generic.List[string]
    $left = [ordered]@{}
    foreach ($k in $Values.Keys) { $left[$k] = $Values[$k] }
    $inside = $false; $found = $false
    foreach ($line in $Lines) {
        if ($line -match '^\s*\[(.+)\]\s*$') {
            if ($inside) { foreach ($k in @($left.Keys)) { $out.Add("$k=$($left[$k])"); $left.Remove($k) } }
            $inside = ($Matches[1] -eq $Section)
            if ($inside) { $found = $true }
            $out.Add($line); continue
        }
        if ($inside -and $line -match '^\s*([^=;\s]+)\s*=') {
            $key = $Matches[1]
            $hit = @($left.Keys) | Where-Object { $_ -eq $key } | Select-Object -First 1
            if ($hit) { $out.Add("$hit=$($left[$hit])"); $left.Remove($hit); continue }
        }
        $out.Add($line)
    }
    if (-not $found) { $out.Add("[$Section]") }
    if ($inside -or -not $found) { foreach ($k in @($left.Keys)) { $out.Add("$k=$($left[$k])") } }
    return ,$out.ToArray()
}

function Test-Admin {
    $p = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    return $p.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

if (-not (Test-Path $exe)) { Write-Host "CHYBA: HWiNFO nenalezeno: $exe"; exit 1 }
$current = @()
if (Test-Path $ini) { $current = @(Get-Content -LiteralPath $ini) }
$new = Set-IniValues $current "Settings" $want
$user = (Get-CimInstance Win32_ComputerSystem).UserName
if (-not $user) { $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name }

if ($DryRun) {
    Write-Host "--- $ini by vypadal takto:"
    $new | ForEach-Object { Write-Host "    $_" }
    Write-Host "--- naplanovana uloha '$TaskName': spusti '$exe' jako prihlaseny uzivatel s nejvyssimi opravnenimi, bez spoustece"
    Write-Host "Nic se nezmenilo (DryRun)."
    exit 0
}

if (-not (Test-Admin)) {
    if ($Elevated) { Write-Host "CHYBA: nepodarilo se ziskat prava spravce."; exit 1 }
    Write-Host "Zadam o prava spravce (jedno potvrzeni)..."
    $a = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", "`"$PSCommandPath`"", "-Elevated",
           "-HwinfoDir", "`"$HwinfoDir`"", "-TaskName", "`"$TaskName`"")
    if ($Remove) { $a += "-Remove" }
    Start-Process powershell -Verb RunAs -ArgumentList $a -Wait
    exit 0
}

try {
    Get-Process HWiNFO64 -ErrorAction SilentlyContinue | Stop-Process -Force  # it rewrites its INI when it exits
    Start-Sleep -Seconds 2
    if ($Remove) {
        if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
            Write-Host "Uloha '$TaskName' odstranena."
        }
        if (Test-Path $backup) { Copy-Item -LiteralPath $backup -Destination $ini -Force; Write-Host "Nastaveni HWiNFO obnoveno." }
    } else {
        if ((Test-Path $ini) -and -not (Test-Path $backup)) { Copy-Item -LiteralPath $ini -Destination $backup }
        Set-Content -LiteralPath $ini -Value $new -Encoding Ascii
        Write-Host "Nastaveni HWiNFO zapsano ($ini)."

        # HWiNFO's manifest asks for uiAccess: such a program cannot be started by CreateProcess (which is what the
        # Task Scheduler does) - it fails with "elevation required" (0x800702E4) even from an elevated task. It has
        # to go through ShellExecute. rundll32 does that without showing any window; `cmd /c start` is the fallback.
        $sys = Join-Path $env:SystemRoot "System32"
        $launchers = @(
            @{ Name = "rundll32"; Exe = (Join-Path $sys "rundll32.exe"); Args = "shell32.dll,ShellExec_RunDLL `"$exe`"" },
            @{ Name = "cmd start"; Exe = (Join-Path $sys "cmd.exe"); Args = "/c start `"`" `"$exe`"" }
        )
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Highest
        $settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
            -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew
        $running = $false
        foreach ($l in $launchers) {
            $action = New-ScheduledTaskAction -Execute $l.Exe -Argument $l.Args -WorkingDirectory $HwinfoDir
            Register-ScheduledTask -TaskName $TaskName -Action $action -Principal $principal -Settings $settings `
                -Description "Starts HWiNFO hidden for Ultimate Overlay (started on demand by the overlay)." -Force | Out-Null
            Write-Host "Uloha '$TaskName' vytvorena pro uzivatele $user (spousteni pres $($l.Name))."
            Start-ScheduledTask -TaskName $TaskName
            foreach ($i in 1..10) {
                Start-Sleep -Seconds 1
                if (Get-Process HWiNFO64 -ErrorAction SilentlyContinue) { $running = $true; break }
            }
            if ($running) { break }
            $code = (Get-ScheduledTaskInfo -TaskName $TaskName).LastTaskResult
            Write-Host ("  HWiNFO se nespustilo (vysledek ulohy 0x{0:X8})." -f $code)
        }
        if (-not $running) { throw "HWiNFO se z naplanovane ulohy nepodarilo spustit zadnym zpusobem." }
        Write-Host "HWiNFO bezi, cekam 15 s na senzory..."
        Start-Sleep -Seconds 15
        $py = Join-Path $root ".venv\Scripts\python.exe"
        if (Test-Path $py) {
            Push-Location $root
            try {
                $check = "import json,sys; d=json.load(sys.stdin)['sensors']; print('HWiNFO sdili hodnoty:', d['hwinfo'], '| teplota procesoru:', d['cpu'].get('temp_c'), 'C | prikon:', d['cpu'].get('power_w'), 'W')"
                & $py -m ultimate_overlay --sample 2>$null | & $py -c $check
            } finally { Pop-Location }
        }
        Write-Host "Hotovo. Pokud vyse neni teplota, otevri HWiNFO z oznamovaci oblasti a zkontroluj 'Shared Memory Support'."
    }
} catch {
    Write-Host "CHYBA: $($_.Exception.Message)"
}
if ($Elevated) { Write-Host ""; Read-Host "Enter zavre okno" | Out-Null }
