# Live deploys (office server)

The Mait AI backend and portal at **https://mait-ai.shwetdharamilk.com:8001** run on the **office
desktop** (the FortiGate forwards :8001 to it). Development happens on a separate laptop, which
never serves the live site. Code reaches the desktop automatically:

```
feature branch ──PR──▶ develop ──release PR──▶ main
                                                 │ push
                                                 ▼
                     Backend CI "Tests" job (GitHub-hosted, same commit)
                                                 │ passed
                                                 ▼
          "Deploy live" workflow on the office desktop's self-hosted runner
                                                 │
                       scripts/deploy/deploy-live.ps1  (D:\mait-ai-live)
     checkout ─▶ pip (if requirements changed) ─▶ manage.py check ─▶ DB dump + migrate (if
     migrations are pending) ─▶ collectstatic ─▶ restart Django ─▶ health check ─▶ live
                                                     (or automatic rollback)
```

Nothing is copied by hand. **Merging into `main` is the release.**

## Folders on the office desktop

| Path | What it is |
| --- | --- |
| `D:\mait-ai` | The app folder the desktop ran before the pipeline. No longer served; it still holds the photo store. |
| `D:\mait-ai-live` | The live checkout. Only the pipeline changes it (detached at the deployed commit). |
| `D:\mait-ai-live\backend\.env` | **Live settings** (OTP mode, SMS keys, database). Edit here, then restart Django. |
| `D:\mait-ai-live\backend\media` | Junction to `D:\mait-ai\backend\media`: one store of uploaded photos. |
| `D:\mait-ai-live-logs` | `django-8010.log` (server output) and `deploy-history.log` (every deploy and rollback). |
| `D:\mait-ai-backups` | A `mysqldump` taken before every deploy that runs migrations (newest 10 kept). |
| `D:\actions-runner-mait` | The GitHub Actions runner (label `mait-live`). |

Two scheduled tasks (Task Scheduler, current user):

* **MaitAI-Live-Django** — waitress on `127.0.0.1:8010` from the live folder. Started by
  `start_all.ps1`, restarted by every deploy.
* **MaitAI-GitHub-Runner** — starts the runner at logon. If the machine is off or logged out, a
  deploy waits in the queue and runs when it is back.

## Everyday use

* **Ship a feature:** merge it to `main` (through `develop` and a release PR, per
  `docs/BRANCHING.md`). Watch it under *Actions → Deploy live* on GitHub.
* **Start everything after a reboot:** `start_all` as before. Mait AI now starts from the live
  folder (`D:\mait-ai-live-tools\start-live.ps1`).
* **Roll back:** *Actions → Deploy live → Run workflow* with the previous commit or tag in
  *ref*. Code goes back; a migration is not reversed (restore the dump in `D:\mait-ai-backups` if
  one must be).
* **Deploy by hand** (e.g. GitHub is down):
  `powershell -ExecutionPolicy Bypass -File D:\mait-ai-live\scripts\deploy\deploy-live.ps1 -Sha origin/main`
* **Change a live setting:** edit `D:\mait-ai-live\backend\.env`, then
  `schtasks /end /tn MaitAI-Live-Django` and `schtasks /run /tn MaitAI-Live-Django`.

What is **not** deployed by this pipeline: the mobile app (build an APK with
`npx eas-cli build --platform android --profile preview`), Caddy's own configuration (a change
to `infra/caddy/Caddyfile` takes effect when `start_all` is next run), and anything in `.env`.

## Safety

* The repository is public. The deploy workflow has **no `pull_request` trigger** and the job
  only accepts a push to `main` or a manual run, so code from a fork can never run on this
  machine. Keep it that way: never give another workflow `runs-on: [self-hosted, …]`.
  Recommended in *Settings → Actions → General*: "Require approval for all external
  contributors".
* The backend test suite must pass on the exact commit before it deploys; failing tests stop
  the deploy. Lint, format, design-token, OpenAPI and dependency-audit jobs still report on
  every PR but do not block a release — fix them as you go.
* `manage.py check` runs before the running server is touched; a health check after the
  restart rolls the code back automatically if the new version does not answer.

## One-time set-up of the office desktop

Do this once, on the desktop, after the pipeline is on `main`:

1. On GitHub: *Settings → Actions → Runners → New self-hosted runner*, choose **Windows**, and copy
   the value after `--token` in the "Configure" box (it is valid for one hour).
2. On the desktop, in PowerShell, as the user who is normally logged in there:

   ```powershell
   iwr https://raw.githubusercontent.com/Shivamchaubey14/mait-ai/main/scripts/deploy/setup-live-server.ps1 -OutFile $env:TEMP\mait-setup.ps1
   powershell -ExecutionPolicy Bypass -File $env:TEMP\mait-setup.ps1 -RunnerToken <token>
   ```

   If the app does not run from `D:\mait-ai` today, add `-SourceDir <that folder>`.

It installs Git (and Python 3.13) if they are missing and creates the live folder, copying `.env`
and the certificate and linking the photo store. Then it registers the two scheduled tasks and the
runner, and runs the first deploy, which moves Django over to the live folder on the same port.
Caddy keeps running, so the site is down only for the seconds of the restart. Finally it points
`D:\start_all.ps1` at `D:\mait-ai-live-tools\start-live.ps1`, keeping a `.before-cicd.bak` copy.
Running it again is safe.

**Going back to the old way:** restore `D:\start_all.ps1.before-cicd.bak`, disable the two
scheduled tasks, and run `start_all`.
