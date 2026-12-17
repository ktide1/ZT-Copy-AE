# ZT Copy AE installer (MIT). Run install.bat, or:
#   powershell -ExecutionPolicy Bypass -File install.ps1
$ErrorActionPreference = "Stop"
$src  = $PSScriptRoot
$dest = Join-Path $env:LOCALAPPDATA "ZT Copy AE"

Write-Host "`n  ZT Copy AE installer`n" -ForegroundColor Cyan

# 1. Python
$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py -or $py -like "*WindowsApps*") { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }
if (-not $py) {
    Write-Host "  Python 3.9+ is required: https://www.python.org/downloads/  (tick 'Add to PATH')" -ForegroundColor Red
    Read-Host "  Press Enter to close"; exit 1
}
$pyExe = & $py -c "import sys; print(sys.executable)"
$pyw = Join-Path (Split-Path $pyExe) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $pyExe }
Write-Host "  Python:    $pyExe"

# 2. Dependencies
& $pyExe -m pip install --quiet --disable-pip-version-check --upgrade pywin32 pillow
if ($LASTEXITCODE -ne 0) { Write-Host "  pip install failed" -ForegroundColor Red; Read-Host; exit 1 }
& $pyExe -m pip install --quiet --disable-pip-version-check pillow-avif-plugin 2>$null
if (Get-Command ffmpeg -ErrorAction SilentlyContinue) { Write-Host "  ffmpeg:    found (mkv/webm/flv/ogg... will be converted)" }
else { Write-Host "  ffmpeg:    not found - optional, needed only for mkv/webm/flv/ogg/opus/flac (winget install ffmpeg)" -ForegroundColor Yellow }

# 3. Stop a running copy, then copy the app
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -like "*zt_copy_ae.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
New-Item -ItemType Directory -Force "$dest\listener" | Out-Null
Copy-Item "$src\zt_copy_ae.py" $dest -Force
Copy-Item "$src\listener\ZT_Copy_AE_Listener.jsx" "$dest\listener" -Force
Copy-Item "$src\uninstall.ps1","$src\uninstall.bat","$src\LICENSE","$src\README.md" $dest -Force -ErrorAction SilentlyContinue
Write-Host "  Installed: $dest"

# 4. Listener into every After Effects found (release + Beta, any drive)
$roots = @("$env:ProgramFiles\Adobe", "${env:ProgramFiles(x86)}\Adobe")
$roots += Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "adobe"; Join-Path $_.Root "Adobe" }
$startupDirs = $roots | Where-Object { Test-Path $_ } | Sort-Object -Unique |
    ForEach-Object { Get-ChildItem $_ -Directory -Filter "Adobe After Effects*" -ErrorAction SilentlyContinue } |
    ForEach-Object { Join-Path $_.FullName "Support Files\Scripts\Startup" } |
    Where-Object { Test-Path $_ } | Sort-Object -Unique
$needAdmin = $false
foreach ($d in $startupDirs) {
    try { Copy-Item "$src\listener\ZT_Copy_AE_Listener.jsx" $d -Force; Write-Host "  Listener:  $d" }
    catch { Write-Host "  Listener:  $d  (needs admin - skipped)" -ForegroundColor Yellow; $needAdmin = $true }
}
if (-not $startupDirs) { Write-Host "  No After Effects install found. The app still works, just ~1 s slower per paste." -ForegroundColor Yellow }
if ($needAdmin) { Write-Host "  Tip: right-click install.bat > Run as administrator to add the listener there too." -ForegroundColor Yellow }

# 5. Start with Windows + keep alive. A Task Scheduler task (logon + every 2 min) is used
#    instead of a Startup shortcut: shortcuts can be skipped by startup managers, and the
#    app exits instantly when a copy is already running, so the repeat is free.
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "ZT Copy AE.lnk") -ErrorAction SilentlyContinue
$act  = New-ScheduledTaskAction -Execute $pyw -Argument "`"$dest\zt_copy_ae.py`""
$trig = @((New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME),
          (New-ScheduledTaskTrigger -Once -At (Get-Date) -RepetitionInterval (New-TimeSpan -Minutes 2)))
$set  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit 0 -MultipleInstances IgnoreNew
Register-ScheduledTask "ZT Copy AE Keepalive" -Action $act -Trigger $trig -Settings $set -Force | Out-Null
Write-Host "  Autostart: Task Scheduler 'ZT Copy AE Keepalive' (at logon, restarts it within 2 min if it ever stops)"

# 6. Run now
Start-Process $pyw -ArgumentList "`"$dest\zt_copy_ae.py`"" -WorkingDirectory $dest
Write-Host "`n  Done. Copy something, click into After Effects, press Ctrl+V." -ForegroundColor Green
Write-Host "  Already-open AE windows pick up the fast listener on the first paste.`n"
if (-not $env:ZT_NO_PAUSE) { Read-Host "  Press Enter to close" }
