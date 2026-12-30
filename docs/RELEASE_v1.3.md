# v1.3

Application source exported from the running deployment, with deployment-specific
names, hosts and paths replaced by examples. Backend changes need a service restart.

## What changed

- **Aeromap**: batch creation of a pitch / roll / yaw / ride-height sweep into `Aeromap/`.
  Overlapping points are skipped, or overwritten when requested (queued or running ones never are).
  Any other error aborts the whole batch and rolls back the new folders.
  The Aeromap page groups results by prefix and `s` / `c` (Straight / Cornering).
- **Divergence rule**: `mean_Cla` NaN or beyond ±1e5 means FAILED (`Diverged: ...`).
  Applied to new jobs and, on startup, to the latest run of every finished case (killed jobs untouched).
- **Restart takeover**: a job still alive after a restart is re-adopted; one that finished
  meanwhile is DONE or FAILED by its exit code; an unreachable host is not treated as a dead process.
- **Permissions**: users kill, delete and overwrite their own cases.
  Reassigning a waiting job to another server and jumping the queue are admin-only.
- **Diff** tab: signed Cp difference of two cases' `y_direction` PNGs.
- **Login**: lockout per account (5 failures / 5 min); the client IP is taken from `X-Real-IP`
  only when the request comes from local nginx.
- **UI**: compact header, table filters and Excel export, wider Waiting List and Note dialogs.

## Upgrade

1. Back up the application files and your private `data/`.
2. Replace the application files; keep your `data/`.
3. Build the Diff engine if you use it (see README, section 2).
4. Restart the service when no job is waiting or solving. Jobs already running keep running
   (`KillMode=process`) and are re-adopted. Past DONE runs that now match the divergence rule turn FAILED.
5. Hard-refresh the browser.

## Not included

No production `data/`, accounts, logs, jobs, keys, wallpapers or simulation files.
The compiled `engine.so` and the private login photo are omitted; the login page uses the bundled default wallpaper.
