<#
Tao loi tat chay nen (nut noi + khay he thong, khong co cua so den):
  - Desktop\Live Translate.lnk
  - Startup\Live Translate.lnk   (tu chay khi dang nhap Windows; CHI tao khi them -Startup)
Chay:  powershell -ExecutionPolicy Bypass -File scripts\install-shortcuts.ps1 [-Startup] [-Remove]
(File nay chi dung ky tu ASCII vi Windows PowerShell 5.1 doc .ps1 khong BOM theo ANSI.)
#>
param([switch]$Startup, [switch]$Remove)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
$pyw = Join-Path $repo '.venv\Scripts\pythonw.exe'
$desktop = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Live Translate.lnk'
$startup = Join-Path ([Environment]::GetFolderPath('Startup')) 'Live Translate.lnk'

if ($Remove) {
  foreach ($p in @($desktop, $startup)) { if (Test-Path $p) { Remove-Item $p; Write-Host "da xoa: $p" } }
  exit 0
}
if (-not (Test-Path $pyw)) { throw "Khong thay $pyw. Tao moi truong truoc: py -3.12 -m venv .venv; .venv\Scripts\python -m pip install -e ." }

$ws = New-Object -ComObject WScript.Shell
function New-Lnk([string]$path) {
  $s = $ws.CreateShortcut($path)
  $s.TargetPath = $pyw
  $s.Arguments = '-m live_translate tray'
  $s.WorkingDirectory = $repo
  $s.IconLocation = (Join-Path $repo 'assets\icon.ico')
  $s.Description = 'Live Translate EN -> VI (nut bat / tat dich)'
  $s.Save()
  Write-Host "da tao: $path"
}
New-Lnk $desktop
if ($Startup) { New-Lnk $startup }
