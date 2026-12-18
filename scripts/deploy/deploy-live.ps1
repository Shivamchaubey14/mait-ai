# =======================================================================================
# Deploy one commit of Mait AI to the live server on this machine.
#
# Called by .github/workflows/deploy-live.yml on the self-hosted runner after CI passes, and
# usable by hand for a manual deploy or a rollback:
#
#   powershell -ExecutionPolicy Bypass -File scripts\deploy\deploy-live.ps1 -Sha <commit>
#
# What it does, in order (the running server is only touched after the new code checks out):
#   1. check out <Sha> in the live app folder (D:\mait-ai on the office desktop)
#   2. reinstall Python packages, but only if backend/requirements changed
#   3. `manage.py check` — a broken import stops here, with the old code put back
#   4. if migrations are pending: dump the database to D:\mait-ai-backups, then migrate
#   5. collectstatic, restart the "MaitAI-Live-Django" scheduled task
#   6. health check http://127.0.0.1:<Port>/api/v1/health/ — on failure, roll back to the
#      previous commit, restart, and fail the job (a migration is not reversed; the dump is
#      there for that)
#   7. AI photo check: start Ollama if it is installed but not running, and download the vision
#      model in the background if it is missing (never fails the deploy)
# =======================================================================================
param(
    [Parameter(Mandatory = $true)][string]$Sha,
    [string]$LiveDir = 'D:\mait-ai',
    [int]$Port = 8010,
    [string]$TaskName = 'MaitAI-Live-Django',
    [string]$BackupDir = 'D:\mait-ai-backups',
    [string]$LogDir = 'D:\mait-ai-live-logs',
    [string]$ToolsDir = 'D:\mait-ai-live-tools',
    [switch]$SkipMigrate,
    [switch]$SkipBackup,
    [switch]$Force
)

$ErrorActionPreference = 'Stop'
$backend = Join-Path $LiveDir 'backend'
$py = Join-Path $backend '.venv\Scripts\python.exe'
$env:DJANGO_SETTINGS_MODULE = 'config.settings.dev'
New-Item -ItemType Directory -Force $LogDir, $BackupDir | Out-Null
$history = Join-Path $LogDir 'deploy-history.log'

function Step($text) { Write-Host "==> $text" -ForegroundColor Cyan }

# Run a native command and stop on a non-zero exit (PowerShell 5.1 does not do this itself).
function Invoke-Native {
    param([string]$Exe, [string[]]$Arguments, [string]$WorkDir = $backend)
    Push-Location $WorkDir
    try {
        & $Exe @Arguments
        if ($LASTEXITCODE -ne 0) { throw "$Exe $($Arguments -join ' ') failed with exit code $LASTEXITCODE" }
    } finally { Pop-Location }
}

function Get-Head { (git -C $LiveDir rev-parse HEAD).Trim() }

function Set-Code([string]$commit) {
    Invoke-Native git @('-C', $LiveDir, 'checkout', '--force', '--detach', $commit) $LiveDir
    # No 'git clean': the live folder also holds files git does not track (.env, .venv, media,
    # the TLS certificate), and older commits do not list all of them in .gitignore.

}

function Install-Requirements {
    Step 'Installing Python packages (requirements changed)'
    Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', '-r', 'requirements\dev.txt')
}

# The live server is waitress; older commits do not list it in their requirements yet.
function Install-Waitress {
    if (-not (Test-Path (Join-Path $backend '.venv\Scripts\waitress-serve.exe'))) {
        Step 'Installing waitress'
        Invoke-Native $py @('-m', 'pip', 'install', '--disable-pip-version-check', '-q', 'waitress==3.0.2')
    }
}

# The scheduled task runs run-django.ps1 from a fixed folder outside the checkout, so deploying
# (or rolling back to) a commit without these files cannot break the restart. Each deploy
# refreshes them from the copy of the scripts running this deploy.
function Update-LaunchScripts {
    New-Item -ItemType Directory -Force $ToolsDir | Out-Null
    foreach ($f in 'run-django.ps1', 'run-django.cmd', 'start-live.ps1') {
        Copy-Item (Join-Path $PSScriptRoot $f) (Join-Path $ToolsDir $f) -Force
    }
}

function Restart-Django {
    Install-Waitress
    Update-LaunchScripts
    Step "Restarting Django ($TaskName on port $Port)"
    try { Stop-ScheduledTask -TaskName $TaskName -ErrorAction Stop } catch { }
    # Stopping the task ends its PowerShell host; the waitress process under it is ended by port.
    $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    foreach ($c in $listeners) { Stop-Process -Id $c.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
    Start-ScheduledTask -TaskName $TaskName
}

function Test-Health {
    $url = "http://127.0.0.1:$Port/api/v1/health/"
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 3
        try {
            $r = Invoke-WebRequest -Uri $url -UseBasicParsing -TimeoutSec 5
            if ($r.StatusCode -eq 200) { Write-Host "    healthy: $url"; return $true }
        } catch { }
    }
    return $false
}

# The AI photo check (selfie gate) needs a vision model in this machine's Ollama. Make sure Ollama
# is running and the model is there; if the model is missing, start its download in the
# background (it is ~3 GB) so the deploy does not wait on it. Never fails the deploy: without
# the model the app simply accepts photos unchecked, and it also starts the download itself.
function Read-EnvValue([string]$name, [string]$default) {
    $envFile = Join-Path $backend '.env'
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile) {
            if ($line -match "^\s*$name\s*=\s*(.*)$") {
                $value = $Matches[1].Trim().Trim('"').Trim("'")
                if ($value) { return $value }
            }
        }
    }
    return $default
}

function Test-Ollama([string]$url) {
    try { Invoke-RestMethod -Uri "$url/api/tags" -TimeoutSec 3 } catch { $null }
}

function Ensure-VisionModel {
    Step 'AI photo check: Ollama and the vision model'
    try {
        $mode = Read-EnvValue 'PHOTO_GATE_MODE' 'block'
        if ($mode -eq 'off') { Write-Host '    photo check is off (PHOTO_GATE_MODE=off)'; return }
        $model = Read-EnvValue 'PHOTO_GATE_MODEL' 'qwen2.5vl:3b'
        $url = Read-EnvValue 'PHOTO_GATE_OLLAMA_URL' (Read-EnvValue 'OLLAMA_BASE_URL' 'http://localhost:11434')
        $url = $url.TrimEnd('/')

        # Processes started here must outlive this job: the Actions runner kills whatever a job
        # leaves behind unless the tracking id is cleared.
        $env:RUNNER_TRACKING_ID = ''

        $tags = Test-Ollama $url
        if (-not $tags) {
            $exe = (Get-Command ollama -ErrorAction SilentlyContinue).Source
            foreach ($candidate in @(
                    (Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama.exe'),
                    (Join-Path $env:ProgramFiles 'Ollama\ollama.exe'))) {
                if (-not $exe -and (Test-Path $candidate)) { $exe = $candidate }
            }
            if (-not $exe) {
                Write-Warning "Ollama is not installed on this machine, so the AI photo check cannot run (photos are accepted unchecked). Install it from https://ollama.com/download and the next deploy will fetch $model."
                return
            }
            Write-Host "    starting Ollama ($exe)"
            Start-Process -FilePath $exe -ArgumentList 'serve' -WindowStyle Hidden
            for ($i = 0; $i -lt 15 -and -not $tags; $i++) { Start-Sleep -Seconds 2; $tags = Test-Ollama $url }
            if (-not $tags) { Write-Warning "Ollama did not start answering at $url."; return }
        }

        $names = @($tags.models | ForEach-Object { $_.name })
        if ($names -contains $model -or $names -contains "${model}:latest") {
            Write-Host "    $model is installed — loading it into memory in the background"
        } else {
            Write-Host "    $model is missing — downloading it in the background (log: $LogDir\vision-model.log)"
        }
        # Downloads the model if missing, then loads it so the first photo does not wait.
        Start-Process -FilePath $py -ArgumentList @('manage.py', 'ensure_vision_model') `
            -WorkingDirectory $backend -WindowStyle Hidden `
            -RedirectStandardOutput (Join-Path $LogDir 'vision-model.log') `
            -RedirectStandardError (Join-Path $LogDir 'vision-model.err.log')
    } catch {
        Write-Warning "AI photo check setup skipped: $($_.Exception.Message)"
    }
}

function Backup-Database([string]$label) {
    $envFile = Join-Path $backend '.env'
    $line = Get-Content $envFile | Where-Object { $_ -match '^\s*DATABASE_URL\s*=' } | Select-Object -First 1
    if ($line -notmatch 'mysql://([^:]+):([^@]*)@([^:/]+)(?::(\d+))?/([^?\s]+)') {
        throw 'DATABASE_URL in backend\.env is not a mysql:// URL; cannot back up before migrating.'
    }
    $user = [uri]::UnescapeDataString($Matches[1]); $pass = [uri]::UnescapeDataString($Matches[2])
    $dbHost = $Matches[3]; $dbPort = if ($Matches[4]) { $Matches[4] } else { '3306' }; $db = $Matches[5]
    $dump = Get-Command mysqldump -ErrorAction SilentlyContinue
    $dumpExe = if ($dump) { $dump.Source } else {
        Get-ChildItem 'C:\Program Files\MySQL' -Recurse -Filter mysqldump.exe -ErrorAction SilentlyContinue |
            Select-Object -First 1 -ExpandProperty FullName }
    if (-not $dumpExe) { throw 'mysqldump not found; cannot back up before migrating.' }
    $file = Join-Path $BackupDir ("pre-deploy-{0}-{1}.sql" -f (Get-Date -Format 'yyyyMMdd-HHmmss'), $label)
    Step "Backing up database '$db' to $file"
    $env:MYSQL_PWD = $pass
    try {
        & $dumpExe "--host=$dbHost" "--port=$dbPort" "--user=$user" '--single-transaction' '--routines' `
            '--default-character-set=utf8mb4' "--result-file=$file" $db
        if ($LASTEXITCODE -ne 0) { throw "mysqldump failed with exit code $LASTEXITCODE" }
    } finally { Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue }
    # Keep the newest 10 pre-deploy dumps.
    Get-ChildItem $BackupDir -Filter 'pre-deploy-*.sql' | Sort-Object LastWriteTime -Descending |
        Select-Object -Skip 10 | Remove-Item -Force
}

# ---------------------------------------------------------------------------------------
if (-not (Test-Path (Join-Path $LiveDir '.git'))) {
    throw "$LiveDir is not set up. Run scripts\deploy\setup-live-server.ps1 once first."
}
if (-not (Test-Path $py)) { throw "No virtualenv at $py. Run setup-live-server.ps1 first." }

Step "Fetching $Sha"
Invoke-Native git @('-C', $LiveDir, 'fetch', '--prune', '--quiet', 'origin') $LiveDir
$Sha = (git -C $LiveDir rev-parse "$Sha^{commit}").Trim()
$previous = Get-Head
$short = $Sha.Substring(0, 7)

if ($previous -eq $Sha -and -not $Force) {
    Write-Host "$short is already live."
    if (Test-Health) { Ensure-VisionModel; exit 0 } else { Restart-Django; if (Test-Health) { exit 0 } else { throw 'Live server is not healthy.' } }
}

Step "Checking out $short (was $($previous.Substring(0, 7)))"
Set-Code $Sha
$requirementsChanged = [bool](git -C $LiveDir diff --name-only $previous $Sha -- backend/requirements)

try {
    if ($requirementsChanged) { Install-Requirements }
    Step 'Django system check'
    Invoke-Native $py @('manage.py', 'check')
} catch {
    Write-Host "Check failed — putting $($previous.Substring(0, 7)) back; the running server was not touched." -ForegroundColor Red
    Set-Code $previous
    if ($requirementsChanged) { Install-Requirements }
    throw
}

if (-not $SkipMigrate) {
    # Through cmd so its output is discarded without PowerShell 5.1 turning stderr into an error.
    cmd.exe /c "cd /d `"$backend`" && `"$py`" manage.py migrate --check >nul 2>&1"
    if ($LASTEXITCODE -ne 0) {
        if (-not $SkipBackup) { Backup-Database $short }
        Step 'Applying migrations'
        Invoke-Native $py @('manage.py', 'migrate', '--noinput')
    } else { Write-Host '    no migrations to apply' }
}

Step 'Collecting static files'
Invoke-Native $py @('manage.py', 'collectstatic', '--noinput', '-v', '0')

Restart-Django
if (Test-Health) {
    "$(Get-Date -Format s)  live  $Sha  (previous $previous)" | Out-File -Append -Encoding utf8 $history
    Write-Host "Deployed $short — live." -ForegroundColor Green
    Ensure-VisionModel
    exit 0
}

Write-Host "Health check failed — rolling back to $($previous.Substring(0, 7))." -ForegroundColor Red
Set-Code $previous
if ($requirementsChanged) { Install-Requirements }
Restart-Django
$ok = Test-Health
"$(Get-Date -Format s)  FAILED $Sha  rolled back to $previous (healthy: $ok)" | Out-File -Append -Encoding utf8 $history
throw "Deploy of $short failed its health check and was rolled back (rollback healthy: $ok). See $LogDir\django-$Port.log."
