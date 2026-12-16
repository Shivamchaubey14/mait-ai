# 0004. Live deploys by a self-hosted runner on the office server

**Status:** Accepted
**Date:** 2026-12-08

## Context

Mait AI runs on one Windows desktop in the office, behind a FortiGate port-forward, from
`D:\mait-ai`. Releasing a feature meant copying the folder over by hand: slow, easy to get half
right, and impossible while the running server held files open. The machine has no public SSH,
and opening one in the firewall for a deploy tool is not worth the exposure.

## Decision

A GitHub Actions **self-hosted runner** on the office desktop deploys every push to `main`.

- The runner calls out to GitHub, so nothing new is opened on the firewall.
- `D:\mait-ai` is a git checkout updated **in place**. `.env`, `.venv`, `backend\media` and the
  certificate are ignored by git, so a deploy never touches them.
- A deploy waits for the backend tests on the same commit, runs `manage.py check`, backs the
  database up before any migration, restarts Django and health-checks it. A failed health check
  puts the previous commit back.
- The workflow has no `pull_request` trigger. The repository is public, and a fork's code must
  never reach this machine.

## Consequences

- A release is a merge into `main`; no one copies files.
- The desktop must be on and logged in. If it is not, the deploy waits on GitHub and runs when
  it returns.
- Code on the desktop is not edited by hand any more: the next deploy replaces it.
- A migration is not reversed by a rollback. The dump in `D:\mait-ai-backups` is the way back.

## Alternatives considered

- **Copy-paste releases:** what we had. Error-prone, and blocked by locked files.
- **Push over SSH or WinRM from GitHub:** needs an inbound port through the firewall.
- **A separate live folder (`D:\mait-ai-live`):** tried first. It doubled the folders to keep in
  step (photos, `.env`, certificates) for no gain once editing moved to the laptop.
