# =======================================================================================
# One-time set-up of the OFFICE DESKTOP (the machine that serves Mait AI) for automatic
# deploys. Run it ON THAT MACHINE, as the user who is logged in there, in PowerShell:
#
#   iwr https://raw.githubusercontent.com/Shivamchaubey14/mait-ai/main/scripts/deploy/setup-live-server.ps1 -OutFile $env:TEMP\mait-setup.ps1
#   powershell -ExecutionPolicy Bypass -File $env:TEMP\mait-setup.ps1 -RunnerToken <token>
#
# <token>: GitHub → the repo → Settings → Actions → Runners → "New self-hosted runner" → the
# value after --token (valid one hour). Not needed if the GitHub CLI is signed in here.
#
# What it does (each step is skipped if already done, so it is safe to run again):
#   1. installs Git if it is missing, and finds Python 3.13 (installs it if missing)
#   2. D:\mait-ai — the app folder that runs today is updated IN PLACE: it becomes (or already
#        is) a git checkout of main. .env, .venv, the photos in backend\media, the certificate
#        and node_modules are ignored by git and are never touched. Do not edit code here:
#        every deploy resets the code to what is on main.
#   3. scheduled task "MaitAI-Live-Django" (waitress on 127.0.0.1:8010, restarted by deploys)
#   4. a GitHub Actions runner in D:\actions-runner-mait (label mait-live), started at logon
#   5. the first deploy: database backup if migrations are pending, migrate, collectstatic,
#      then Django is restarted under the scheduled task on the same port — Caddy keeps running and
#      keeps forwarding to 127.0.0.1:8010, so the site stays up apart from a few seconds
#   6. D:\start_all.ps1 (if present) is pointed at the live launcher (a backup is kept)
#
# No administrator rights needed.
# =======================================================================================
param(
    [string]$SourceDir = 'D:\mait-ai',
    [string]$LiveDir = 'D:\mait-ai',
    [string]$Repo = 'Shivamchaubey14/mait-ai',
    [string]$Ref = 'origin/main',
    [int]$Port = 8010,
    [string]$Python = '',
    [string]$RunnerToken = '',
    [string]$RunnerDir = 'D:\actions-runner-mait',
    [string]$RunnerName = "$env:COMPUTERNAME-mait-live",
    [string]$TaskName = 'MaitAI-Live-Django',
    [string]$ToolsDir = 'D:\mait-ai-live-tools',
    [string]$StartAll = 'D:\start_all.ps1',
    [switch]$SkipRunner,
    [switch]$SkipDeploy
)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }
function Invoke-Native([string]$Exe, [string[]]$Arguments) {
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
}
function Update-Path {
    $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
}

if (-not (Test-Path (Join-Path $SourceDir 'backend\.env'))) {
    throw "No $SourceDir\backend\.env. Pass -SourceDir with the folder Mait AI runs from today."
}

# --- 1. Tools: Git and Python ---------------------------------------------------------
if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
    Step 'Installing Git'
    Invoke-Native winget @('install', '--id', 'Git.Git', '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements')
    Update-Path
}
if (-not $Python) {
    # The Python the current live virtualenv was built with is known to work with the app.
    $cfg = Join-Path $SourceDir 'backend\.venv\pyvenv.cfg'
    if (Test-Path $cfg) {
        $homeLine = Get-Content $cfg | Where-Object { $_ -match '^\s*home\s*=' } | Select-Object -First 1
        if ($homeLine) { $candidate = Join-Path ($homeLine -replace '^\s*home\s*=\s*', '').Trim() 'python.exe'; if (Test-Path $candidate) { $Python = $candidate } }
    }
}
if (-not $Python -and (Get-Command py -ErrorAction SilentlyContinue)) {
    $found = & py -3.13 -c "import sys; print(sys.executable)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $found) { $Python = $found.Trim() }
}
if (-not $Python) {
    Step 'Installing Python 3.13'
    Invoke-Native winget @('install', '--id', 'Python.Python.3.13', '-e', '--silent', '--accept-package-agreements', '--accept-source-agreements')
    $Python = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python313\python.exe'
}
if (-not (Test-Path $Python)) { throw "Python not found at $Python. Pass -Python <path to python.exe>." }
Write-Host "    Python: $Python"

# --- 2. Live checkout and shared files ------------------------------------------------
$repoUrl = "https://github.com/$Repo.git"
if (-not (Test-Path (Join-Path $LiveDir '.git'))) {
    if (Test-Path $LiveDir) {
        # The app folder that runs today, pasted without git: make it a checkout in place.
        # Files git ignores (.env, .venv, media, certificates, node_modules) are kept as they are.
        Step "Turning $LiveDir into a git checkout of $Repo"
        Invoke-Native git @('-C', $LiveDir, 'init', '--quiet')
    } else {
        Step "Cloning $Repo into $LiveDir"
        Invoke-Native git @('clone', '--quiet', $repoUrl, $LiveDir)
    }
}
if (git -C $LiveDir remote 2>$null | Where-Object { $_ -eq 'origin' }) {
    Invoke-Native git @('-C', $LiveDir, 'remote', 'set-url', 'origin', $repoUrl)
} else {
    Invoke-Native git @('-C', $LiveDir, 'remote', 'add', 'origin', $repoUrl)
}
Invoke-Native git @('-C', $LiveDir, 'fetch', '--quiet', '--prune', 'origin')
$backend = Join-Path $LiveDir 'backend'
$deployScripts = Join-Path $LiveDir 'scripts\deploy'
if (-not (Test-Path (Join-Path $deployScripts 'deploy-live.ps1'))) {
    # A pasted or older copy predates the pipeline; move it to the release (same app code).
    Invoke-Native git @('-C', $LiveDir, 'checkout', '--quiet', '--force', '--detach', $Ref)
}

$liveEnv = Join-Path $backend '.env'
if (-not (Test-Path $liveEnv)) {
    Step 'Copying backend\.env (live settings are edited in the live folder from now on)'
    Copy-Item (Join-Path $SourceDir 'backend\.env') $liveEnv
}
$liveMedia = Join-Path $backend 'media'
$inPlace = (Resolve-Path $SourceDir).Path.TrimEnd('\') -eq (Resolve-Path $LiveDir).Path.TrimEnd('\')
if (-not $inPlace -and -not (Test-Path $liveMedia)) {
    Step 'Linking backend\media to the existing photo store'
    $srcMedia = Join-Path $SourceDir 'backend\media'
    New-Item -ItemType Directory -Force $srcMedia | Out-Null
    cmd.exe /c "mklink /J `"$liveMedia`" `"$srcMedia`"" | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the media junction.' }
}
$liveCerts = Join-Path $LiveDir 'infra\caddy\certs'
if (-not (Test-Path (Join-Path $liveCerts 'fullchain.crt')) -and (Test-Path (Join-Path $SourceDir 'infra\caddy\certs'))) {
    Step 'Copying the TLS certificate and key'
    New-Item -ItemType Directory -Force $liveCerts | Out-Null
    Copy-Item (Join-Path $SourceDir 'infra\caddy\certs\*') $liveCerts
}

# --- 3. Python environment ------------------------------------------------------------
$py = Join-Path $backend '.venv\Scripts\python.exe'
if (-not (Test-Path $py)) {
    Step 'Creating the live virtualenv'
    Invoke-Native $Python @('-m', 'venv', (Join-Path $backend '.venv'))
}
Step 'Installing Python packages (first time takes a few minutes)'
Push-Location $backend
try {
    Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', 'requirements\dev.txt')
    Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', 'waitress==3.0.2')
} finally { Pop-Location }

# --- 4. Scheduled task that serves Django ---------------------------------------------
Step "Registering scheduled task $TaskName"
New-Item -ItemType Directory -Force $ToolsDir | Out-Null
foreach ($f in 'run-django.ps1', 'run-django.cmd', 'start-live.ps1') { Copy-Item (Join-Path $deployScripts $f) (Join-Path $ToolsDir $f) -Force }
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
        $release = Invoke-RestMethod -Uri 'https://api.github.com/repos/actions/runner/releases/latest' -UseBasicParsing
        $asset = ($release.assets | Where-Object { $_.name -match '^actions-runner-win-x64-[0-9.]+\.zip$' } |
                  Select-Object -First 1).browser_download_url
        if (-not $asset) { throw 'Could not find the Windows runner download.' }
        $zip = Join-Path $env:TEMP 'actions-runner-win-x64.zip'
        Invoke-WebRequest -Uri $asset -OutFile $zip -UseBasicParsing
        Expand-Archive -Path $zip -DestinationPath $RunnerDir -Force
        Remove-Item $zip
    }
    if (-not (Test-Path (Join-Path $RunnerDir '.runner'))) {
        if (-not $RunnerToken -and (Get-Command gh -ErrorAction SilentlyContinue)) {
            $RunnerToken = gh api -X POST "repos/$Repo/actions/runners/registration-token" --jq .token 2>$null
        }
        if (-not $RunnerToken) {
            throw ("A runner token is needed. On GitHub open $Repo -> Settings -> Actions -> Runners -> " +
                   "New self-hosted runner, copy the value after --token, and run this again with -RunnerToken <value>.")
        }
        Step "Registering runner '$RunnerName' (label mait-live)"
        Push-Location $RunnerDir
        try {
            Invoke-Native '.\config.cmd' @('--unattended', '--url', "https://github.com/$Repo", '--token', $RunnerToken,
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
}

# --- 6. First deploy: switch Django over to the live folder ---------------------------
if (-not $SkipDeploy) {
    Step "First deploy of $Ref (backs up the database first if migrations are pending)"
    & (Join-Path $deployScripts 'deploy-live.ps1') -Sha $Ref -LiveDir $LiveDir -Port $Port -TaskName $TaskName -ToolsDir $ToolsDir -Force
}

# --- 7. start_all.ps1 -----------------------------------------------------------------
if (Test-Path $StartAll) {
    $text = Get-Content $StartAll -Raw
    $launcher = Join-Path $ToolsDir 'start-live.ps1'
    if ($text -notmatch [regex]::Escape($launcher)) {
        $new = [regex]::Replace($text, '(?m)^(\s*\$MaitLauncher\s*=\s*)".*"', "`${1}`"$launcher`"")
        if ($new -ne $text) {
            Copy-Item $StartAll "$StartAll.before-cicd.bak" -Force
            [IO.File]::WriteAllText($StartAll, $new, (New-Object Text.UTF8Encoding $true))
            Step "Pointed $StartAll at $launcher (backup: $StartAll.before-cicd.bak)"
        } else { Write-Host "    $StartAll has no `$MaitLauncher line; start Mait AI with $launcher" -ForegroundColor Yellow }
    }
}

if (-not $SkipRunner) { Start-ScheduledTask -TaskName 'MaitAI-GitHub-Runner' }

Write-Host ''
Write-Host "Done. Mait AI runs from $LiveDir (code $((git -C $LiveDir rev-parse --short HEAD).Trim()))," -ForegroundColor Green
Write-Host 'and every merge into main is deployed here automatically.' -ForegroundColor Green
if (-not $inPlace) { Write-Host "The old app folder $SourceDir is no longer served; keep it until you are happy with the new setup." }
