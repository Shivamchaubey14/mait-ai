# =======================================================================================
# Start the LIVE Mait AI (HTTPS) from the deploy-managed folder D:\mait-ai-live.
# start_all.ps1 calls this in place of start-https.ps1 once automatic deploys are set up.
#
#   phone / browser ──https──▶ :8001 Caddy (D:\mait-ai-live\infra\caddy)
#                                   │
#                                   ▼
#                         127.0.0.1:8010 Django/waitress — scheduled task "MaitAI-Live-Django"
#
# Django runs as a scheduled task (not in a terminal tab) so that a deploy can restart it.
# Its output is shown in the "Mait Django log" tab. Expo (for Expo Go testing) still runs from
# the editing folder, as before.
# =======================================================================================
param(
    [string]$LiveDir = 'D:\mait-ai-live',
    [string]$DevDir = 'D:\mait-ai',
    [int]$Port = 8010,
    [string]$TaskName = 'MaitAI-Live-Django',
    [string]$LogDir = 'D:\mait-ai-live-logs'
)

$ErrorActionPreference = 'Stop'
$Domain = 'mait-ai.shwetdharamilk.com'
$HttpsPort = 8001
$WindowName = 'Shwetdhara'
$caddyDir = Join-Path $LiveDir 'infra\caddy'

if (-not (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue)) {
    Write-Error "Scheduled task $TaskName not found. Run scripts\deploy\setup-live-server.ps1 once."
    exit 1
}
$caddyExe = (Get-Command caddy -ErrorAction SilentlyContinue).Source
if (-not $caddyExe) {
    $caddyExe = Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter caddy.exe -ErrorAction SilentlyContinue |
                Select-Object -First 1 -ExpandProperty FullName
}
if (-not $caddyExe) { Write-Error 'Caddy not found. Install it: winget install CaddyServer.Caddy'; exit 1 }

# OTP mode banner, from the LIVE settings file.
$envFile = Join-Path $LiveDir 'backend\.env'
$otpProvider = 'console'; $otpFixed = ''
foreach ($line in Get-Content $envFile) {
    if ($line -match '^\s*SMS_GATEWAY_PROVIDER\s*=\s*(.+?)\s*$') { $otpProvider = $Matches[1] }
    if ($line -match '^\s*DEV_FIXED_OTP_NUMBERS\s*=\s*(.+?)\s*$') { $otpFixed = $Matches[1] }
}
if ($otpFixed -eq '*') { Write-Host 'OTP mode : FIXED 123456 for ALL numbers (no SMS sent).' -ForegroundColor Yellow }
elseif ($otpProvider -eq 'smsfortius') { Write-Host 'OTP mode : live SMS via smsfortius.' -ForegroundColor Green }
else { Write-Host "OTP mode : console ($otpProvider) -- codes are written to the Django log." -ForegroundColor Yellow }
Write-Host "Settings : $envFile  (live settings; the editing folder's .env is not used by live)"

# Django: (re)start the task; anything else on the port (an old tab) is stopped first.
try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction Stop } catch { }
Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue |
    ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
Start-ScheduledTask -TaskName $TaskName
Write-Host "Django   : scheduled task $TaskName on 127.0.0.1:$Port, code $((git -C $LiveDir rev-parse --short HEAD).Trim())"

# Tabs: Django log, Caddy, Expo (dev).
New-Item -ItemType Directory -Force $LogDir | Out-Null
$log = Join-Path $LogDir "django-$Port.log"
if (-not (Test-Path $log)) { New-Item -ItemType File $log | Out-Null }
$logTab = "new-tab --title `"Mait Django log  [live 127.0.0.1:$Port]`" powershell -NoProfile -Command `"Get-Content -Path '$log' -Tail 40 -Wait`""
$caddyCmd = "cd /d $caddyDir && set MAIT_SITE=$Domain`:$HttpsPort&& set MAIT_UPSTREAM=127.0.0.1:$Port&& `"$caddyExe`" run"
$caddyTab = "new-tab --title `"Mait Caddy  [:$HttpsPort https]`" cmd /k `"$caddyCmd`""
$tabs = "-w $WindowName $logTab ; $caddyTab"
$mobile = Join-Path $DevDir 'mobile'
if (Test-Path (Join-Path $mobile 'node_modules\.bin\expo.cmd')) {
    $expoCmd = "cd /d $mobile && set EXPO_PUBLIC_API_URL=https://$Domain`:$HttpsPort/api/v1&& npm.cmd start -- --lan"
    $tabs += " ; new-tab --title `"Mait Mobile  [Expo]`" cmd /k `"$expoCmd`""
}
Start-Process wt.exe -ArgumentList $tabs

Write-Host ''
Write-Host "Live: https://$Domain`:$HttpsPort/  (portal + /api/v1/)" -ForegroundColor Yellow
Write-Host "Check: curl.exe --resolve $Domain`:$HttpsPort`:127.0.0.1 https://$Domain`:$HttpsPort/api/v1/health/"
