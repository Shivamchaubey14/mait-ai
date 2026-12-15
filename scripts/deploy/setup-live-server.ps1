# =======================================================================================
# One-time set-up of this machine as the Mait AI live server with automatic deploys.
#
#   powershell -ExecutionPolicy Bypass -File scripts\deploy\setup-live-server.ps1
#
# Creates (each step is skipped if it is already done, so it is safe to run again):
#   D:\mait-ai-live            a clean checkout that only the pipeline changes (live code)
#     backend\.env             copied once from the editing folder; edit LIVE settings here
#     backend\media            a junction to the editing folder's media (one photo store)
#     infra\caddy\certs        copied from the editing folder (TLS certificate + key)
#     backend\.venv            the live Python environment
#   Scheduled task "MaitAI-Live-Django"   runs run-django.ps1 (waitress on 127.0.0.1:8010)
#   D:\actions-runner-mait     a GitHub Actions self-hosted runner (label: mait-live) that
#                              runs the deploy job, started at logon by the scheduled task
#                              "MaitAI-GitHub-Runner"
#
# Needs: git, the GitHub CLI signed in (gh auth status) with admin rights on the repo, and
# Python 3.13. Does not need administrator rights.
# =======================================================================================
param(
    [string]$LiveDir = 'D:\mait-ai-live',
    [string]$SourceDir = 'D:\mait-ai',
    [string]$Repo = 'Shivamchaubey14/mait-ai',
    [string]$Ref = 'origin/main',
    [int]$Port = 8010,
    [string]$Python = 'D:\Dev\Apps\Python313\python.exe',
    [string]$RunnerDir = 'D:\actions-runner-mait',
    [string]$RunnerName = "$env:COMPUTERNAME-mait-live",
    [string]$TaskName = 'MaitAI-Live-Django',
    [string]$ToolsDir = 'D:\mait-ai-live-tools',
    [switch]$SkipRunner
)

$ErrorActionPreference = 'Stop'
function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}

# --- 1. Live checkout -----------------------------------------------------------------
if (-not (Test-Path (Join-Path $LiveDir '.git'))) {
    Step "Cloning $Repo into $LiveDir"
    Invoke-Native git @('clone', '--quiet', "https://github.com/$Repo.git", $LiveDir)
}
Invoke-Native git @('-C', $LiveDir, 'fetch', '--quiet', '--prune', 'origin')
if (-not (Test-Path (Join-Path $LiveDir 'backend\.venv'))) {
    Step "Checking out $Ref"
    Invoke-Native git @('-C', $LiveDir, 'checkout', '--quiet', '--force', '--detach', $Ref)
}
$backend = Join-Path $LiveDir 'backend'

# --- 2. Shared files: settings, uploaded photos, certificates -------------------------
$liveEnv = Join-Path $backend '.env'
if (-not (Test-Path $liveEnv)) {
    Step 'Copying backend\.env (live settings live here from now on)'
    Copy-Item (Join-Path $SourceDir 'backend\.env') $liveEnv
}
$liveMedia = Join-Path $backend 'media'
if (-not (Test-Path $liveMedia)) {
    Step 'Linking backend\media to the existing photo store'
    $srcMedia = Join-Path $SourceDir 'backend\media'
    New-Item -ItemType Directory -Force $srcMedia | Out-Null
    cmd.exe /c "mklink /J `"$liveMedia`" `"$srcMedia`"" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the media junction.' }
}
$liveCerts = Join-Path $LiveDir 'infra\caddy\certs'
if (-not (Test-Path (Join-Path $liveCerts 'fullchain.crt'))) {
    Step 'Copying the TLS certificate and key'
    New-Item -ItemType Directory -Force $liveCerts | Out-Null
    Copy-Item (Join-Path $SourceDir 'infra\caddy\certs\*') $liveCerts
}

# --- 3. Python environment ------------------------------------------------------------
$py = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Step "Creating the live virtualenv with $Python"
    Invoke-Native $Python @('-m', 'venv', (Join-Path $backend '.venv'))
}
Step 'Installing Python packages'
Push-Location $backend
try {
    Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', 'requirements\dev.txt')
    # waitress serves the live site; older commits do not list it in their requirements.
    Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', 'waitress==3.0.2')
} finally { Pop-Location }

# --- 4. Scheduled task that serves Django ---------------------------------------------
Step "Registering scheduled task $TaskName"
# The launch scripts live outside the checkout, so a deploy of any commit cannot remove them.
New-Item -ItemType Directory -Force $ToolsDir | Out-Null
foreach ($f in 'run-django.ps1', 'run-django.cmd', 'start-live.ps1') { Copy-Item (Join-Path $PSScriptRoot $f) (Join-Path $ToolsDir $f) -Force }
$runDjango = Join-Path $ToolsDir 'run-django.ps1'
$action = New-ScheduledTaskAction -Execute 'powershell.exe' `
    -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$runDjango`" -LiveDir `"$LiveDir`" -Port $Port"
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
    -RestartCount 5 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
$principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive
Register-ScheduledTask -TaskName $TaskName -Action $action -Settings $settings -Principal $principal `
    -Description 'Mait AI live backend (waitress on 127.0.0.1). Restarted by deploys; started by start_all.' -Force | Out-Null

# --- 5. GitHub Actions self-hosted runner ---------------------------------------------
if (-not $SkipRunner) {
    if (-not (Test-Path (Join-Path $RunnerDir 'config.cmd'))) {
        Step "Downloading the GitHub Actions runner into $RunnerDir"
        New-Item -ItemType Directory -Force $RunnerDir | Out-Null
        # Parsed here rather than with --jq: PowerShell 5.1 strips the quotes a jq filter needs.
        $release = (gh api repos/actions/runner/releases/latest) -join "`n" | ConvertFrom-Json
        $asset = ($release.assets | Where-Object { $_.name -match '^actions-runner-win-x64-[0-9.]+\.zip$' } |
                  Select-Object -First 1).browser_download_url
        if (-not $asset) { throw 'Could not find the Windows runner download.' }
        $zip = Join-Path $env:TEMP 'actions-runner-win-x64.zip'
        Invoke-WebRequest -Uri $asset -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $RunnerDir -Force
        Remove-Item $zip
    }
    if (-not (Test-Path (Join-Path $RunnerDir '.runner'))) {
        Step "Registering runner '$RunnerName' (label mait-live) with $Repo"
        $token = gh api -X POST "repos/$Repo/actions/runners/registration-token" --jq .token
        if (-not $token) { throw 'Could not get a runner registration token (gh needs admin rights on the repo).' }
        Push-Location $RunnerDir
        try {
            Invoke-Native '.\config.cmd' @('--unattended', '--url', "https://github.com/$Repo", '--token', $token,
                '--name', $RunnerName, '--labels', 'mait-live', '--work', '_work', '--replace')
        } finally { Pop-Location }
    }
    Step 'Registering scheduled task MaitAI-GitHub-Runner (starts the runner at logon)'
    $rAction = New-ScheduledTaskAction -Execute 'powershell.exe' -WorkingDirectory $RunnerDir `
        -Argument "-NoProfile -WindowStyle Hidden -Command `"& '$(Join-Path $RunnerDir 'run.cmd')'`""
    $rTrigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $rSettings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew `
        -RestartCount 10 -RestartInterval (New-TimeSpan -Minutes 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName 'MaitAI-GitHub-Runner' -Action $rAction -Trigger $rTrigger -Settings $rSettings `
        -Principal $principal -Description 'GitHub Actions runner that deploys Mait AI to this machine.' -Force | Out-Null
    Start-ScheduledTask -TaskName 'MaitAI-GitHub-Runner'
}

Write-Host ''
Write-Host "Live server set up in $LiveDir (code: $((git -C $LiveDir rev-parse --short HEAD).Trim()))." -ForegroundColor Green
Write-Host "Start it with scripts\deploy\start-live.ps1 (start_all.ps1 does this)."
