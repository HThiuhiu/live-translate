<#
Cai VB-Cable (thiet bi am thanh ao, mien phi, cua VB-Audio).
Chay:  powershell -ExecutionPolicy Bypass -File scripts\install-vbcable.ps1
Windows se hoi quyen (UAC) -> bam Yes. Cai xong co 2 thiet bi: "CABLE Input" (phat) va "CABLE Output" (thu).
Go bo: VBCABLE_Setup_x64.exe -u -h
(File nay chi dung ky tu ASCII vi Windows PowerShell 5.1 doc .ps1 khong BOM theo ANSI.)
#>
$ErrorActionPreference = 'Stop'
$url = 'https://download.vb-audio.com/Download_CABLE/VBCABLE_Driver_Pack46.zip'
$dir = Join-Path $env:TEMP 'vbcable_install'
if (Test-Path $dir) { Remove-Item -Recurse -Force $dir }
New-Item -ItemType Directory -Force -Path $dir | Out-Null

Write-Host "Tai $url ..."
Invoke-WebRequest -Uri $url -OutFile "$dir\pack.zip" -UseBasicParsing
Expand-Archive -Path "$dir\pack.zip" -DestinationPath "$dir\x" -Force
$exe = "$dir\x\VBCABLE_Setup_x64.exe"

$sig = Get-AuthenticodeSignature $exe
if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'BUREL VINCENT') {
  throw "Chu ky file cai khong hop le: $($sig.Status) / $($sig.SignerCertificate.Subject)"
}
Write-Host "Chu ky hop le (VB-Audio). Dang cai, bam Yes o hop UAC ..."

$p = Start-Process -FilePath $exe -ArgumentList '-i', '-h' -Verb RunAs -PassThru -WorkingDirectory "$dir\x"
$p.WaitForExit()
Start-Sleep -Seconds 3

$found = Get-PnpDevice -Class AudioEndpoint -ErrorAction SilentlyContinue | Where-Object { $_.FriendlyName -match 'CABLE' }
if ($found) {
  Write-Host ""
  Write-Host "Xong. Thiet bi moi:" -ForegroundColor Green
  $found | ForEach-Object { Write-Host "  $($_.FriendlyName)" }
  Write-Host "Neu mat tieng: Windows da doi loa mac dinh sang CABLE Input. Chay:  LiveTranslate.cmd route --restore"
} else {
  Write-Warning "Chua thay thiet bi CABLE. Thu khoi dong lai may roi kiem tra trong Settings > Sound."
}
