# Studio health guard

The installed MINA Studio (Windows, macOS and Linux) watches its own local runtime and repairs it. There is nothing to set up.

## What it does

| Problem | How it is noticed | What Studio does |
|---|---|---|
| The runtime freezes | A check every 5 seconds fails at least 5 times in a row over at least 25 seconds. The check also starts new work, so it notices a runtime that still answers but can no longer do anything. | Restarts the runtime |
| The runtime crashes | Its process ends | Restarts the runtime at once |
| The Studio page crashes | The page process ends | Reloads the page, at most twice in 10 minutes |

A message at the bottom right says what happened. You can also restart the runtime yourself: click the runtime status at the bottom of Studio, then **Restart runtime**.

## What is kept

- **Runtime restart:** open projects stay open, including unsaved changes. The runtime keeps its port, so the page is not reloaded.
- **Not kept:** runs, listeners and debug sessions that were active, and any request in progress. Start them again.
- **Page crash:** changes that were not saved are lost, because the page that held them ended.

## Limits

- After 3 restarts in 10 minutes Studio stops trying, tells you, and offers **Restart runtime**. This prevents an endless restart loop.
- The guard recovers from a problem; it does not remove the cause. If restarts repeat, send the logs below.
- It is part of the installed app. A runtime started by hand for browser use (for example on port 8787) is not watched.
- It watches Studio only, not deployed applications. The Control Plane has recovery policies for those: see [CONTROL_PLANE_OPERATIONS.md](CONTROL_PLANE_OPERATIONS.md).

## Logs

In the `logs` folder of the Studio data folder (`%APPDATA%\mina-studio\logs` on Windows):

- `runtime-recovery.log`: each recovery, its reason, and the runtime's last output before the restart.
- `runtime-startup.log`: the runtime's output. When it freezes, this includes what every thread was doing about 20 seconds after the last good check.
