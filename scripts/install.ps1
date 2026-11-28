<#
Cai Live Translate tren may nay. Khong can quyen admin, khong cai driver.
  1. tao moi truong Python rieng trong thu muc .venv
  2. cai cac goi can thiet, gom ca bo chay model ngay tren may nay (chi can CPU)
  3. tao loi tat "Live Translate" tren Desktop
  4. chay tu kiem (doctor)
Chay:  powershell -ExecutionPolicy Bypass -File scripts\install.ps1 [-NoShortcut] [-Gpu]
  -Gpu         cai them goi de noi toi may GPU rieng bang mat khau SSH (khong can neu dung khoa SSH hoac chi chay tren may nay)
  -NoShortcut  khong tao loi tat Desktop
Model (~2 GB) duoc tai ve o lan bat dich dau tien, khong phai luc cai.
(File nay chi dung ky tu ASCII vi Windows PowerShell 5.1 doc .ps1 khong BOM theo ANSI.)
#>
param([switch]$NoShortcut, [switch]$Gpu)
$ErrorActionPreference = 'Stop'
$repo = Split-Path -Parent $PSScriptRoot
Set-Location $repo

# --- tim Python 3.11 tro len
$py = $null
foreach ($c in @('py -3.12', 'py -3.13', 'py -3.11', 'python')) {
  try {
    $ok = & cmd /c "$c -c ""import sys; print(sys.version_info[:2] >= (3, 11))"" 2>nul"
    if ($ok -eq 'True') { $py = $c; break }
  } catch { }
}
if (-not $py) { throw 'Can Python 3.11 tro len: https://www.python.org/downloads/ (nho tick "Add python.exe to PATH"). Cai xong chay lai file nay.' }
Write-Host "Python: $py"

# --- moi truong rieng + cac goi
if (-not (Test-Path '.venv\Scripts\python.exe')) {
  Write-Host 'Tao moi truong .venv ...'
  & cmd /c "$py -m venv .venv"
  if ($LASTEXITCODE -ne 0) { throw 'Khong tao duoc .venv' }
}
$vpy = Join-Path $repo '.venv\Scripts\python.exe'
& $vpy -m pip install --quiet --disable-pip-version-check --upgrade pip
$extras = 'local'
if ($Gpu) { $extras = 'local,remote' }
Write-Host "Cai cac goi ($extras) ... (vai phut)"
& $vpy -m pip install --quiet --disable-pip-version-check -e ".[$extras]"
if ($LASTEXITCODE -ne 0) { throw 'Cai goi that bai (xem loi o tren)' }
# Bo doc tieng Viet. --no-deps: goi nay khai them giao dien web (gradio) va librosa ma app khong dung, nang them ~400 MB.
& $vpy -m pip install --quiet --disable-pip-version-check --no-deps 'vieneu==3.8.5'
if ($LASTEXITCODE -ne 0) { throw 'Cai bo doc (vieneu) that bai' }

# --- loi tat + tu kiem
if (-not $NoShortcut) { & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'install-shortcuts.ps1') }
Write-Host ''
& $vpy -m live_translate doctor
Write-Host ''
Write-Host 'Xong. Bam dup loi tat "Live Translate" tren Desktop, roi bam nut VI (hoac Ctrl+Alt+T) de bat dich.'
Write-Host 'Lan bat dau tien se tai ~2 GB model; cac lan sau mat khoang 20 giay.'
