# ZT Copy AE uninstaller (MIT)
Get-CimInstance Win32_Process -Filter "Name like 'python%'" |
    Where-Object { $_.CommandLine -like "*zt_copy_ae.py*" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force }
Remove-Item (Join-Path ([Environment]::GetFolderPath("Startup")) "ZT Copy AE.lnk") -ErrorAction SilentlyContinue
Unregister-ScheduledTask "ZT Copy AE Keepalive" -Confirm:$false -ErrorAction SilentlyContinue
$roots = @("$env:ProgramFiles\Adobe", "${env:ProgramFiles(x86)}\Adobe")
$roots += Get-PSDrive -PSProvider FileSystem | ForEach-Object { Join-Path $_.Root "adobe" }
$roots | Where-Object { Test-Path $_ } | Sort-Object -Unique |
    ForEach-Object { Get-ChildItem $_ -Directory -Filter "Adobe After Effects*" -ErrorAction SilentlyContinue } |
    ForEach-Object { Remove-Item (Join-Path $_.FullName "Support Files\Scripts\Startup\ZT_Copy_AE_Listener.jsx") -ErrorAction SilentlyContinue }
Remove-Item (Join-Path $env:LOCALAPPDATA "ZT Copy AE") -Recurse -Force -ErrorAction SilentlyContinue
Write-Host "ZT Copy AE removed. Your pasted files in Documents\ZT Copy AE were kept."
if (-not $env:ZT_NO_PAUSE) { Read-Host "Press Enter to close" }

