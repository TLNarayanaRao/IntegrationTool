# Runtime logging

Studio records Run, Debug, listener, job, activity, transition, retry, exception, and application lifecycle events in the **Execution / Debug** panel. The disk button in that panel reloads saved records after a run or after Studio restarts.

Each environment properties file contains the user-configurable property:

`runtime.logDirectory`

Set it independently in `local.properties`, `dev.properties`, `qa.properties`, `pre.properties`, and `production.properties`. Run, Debug, listeners, and Stop use the selected runtime environment and write beneath that environment's configured directory. For example, setting the development value to `D:\IntegrationLogs\dev` produces:

`D:\IntegrationLogs\dev\<project-name>\<project-name>.log`

Relative values are resolved beneath the Mina data directory. Environment variables and `~` are expanded. When the property is blank, each project has an isolated structured log at the default location:

`<Mina data directory>/logs/<project-name>/<project-name>.log`

When project names produce the same folder name, the first project keeps the original filename. Studio adds a stable suffix to the other project's filename. Keep the hidden `.mina-log-owner` file with the folder when moving logs. It contains a hash of the owner's project ID and a flag for older logs. Studio filters older mixed records by project ID. It leaves existing files on disk unchanged. Use separate `runtime.logDirectory` values to separate environments of the same project.

The log viewer reads the newest records first and displays the selected window in chronological order. The disk view defaults to 1,000 entries and accepts up to 10,000 per request. The runtime keeps up to 128 log files open and reopens older files on demand. Deleting a project releases its log handles and preserves the files.

Execution history retains up to 1,500 path events per execution. If several visible activities fail, the summary points to the most recent activity error. Earlier errors remain in the retained path.

Log and audit timestamps use Arizona time by default (`America/Phoenix`, shown
with the `-07:00` offset). Set `MINA_LOG_TIMEZONE` to another IANA timezone
when a deployment requires a different display timezone. Scheduler and token
expiry calculations continue to use UTC internally.

The active file automatically rolls at 10 MB. Four numbered archives are retained by default (`<project-name>.log.1` through `<project-name>.log.4`), so an individual file never grows without bound. Each line is UTF-8 JSON and includes the project, timestamp, level, message, and available run, correlation, task, activity, duration, and exception context. Failed package builds also write a `packaging` record with a traceback to this log, and the API returns the log path with the error. The exact resolved path is shown in Studio's **Execution / Debug** panel after clicking the disk button.

The runtime writes each batch as ordered JSON lines and flushes it before the logging call returns. Rotation accounts for the UTF-8 byte length of each record and the platform's line ending.

Packaged desktop installations place the Mina data directory under the Studio user-data location configured through `MINA_DATA_DIR`. Administrators may override logging without changing code:

- `MINA_RUNTIME_LOG_DIR`: process-wide fallback root when the active environment's `runtime.logDirectory` property is blank.
- `MINA_PROJECT_LOG_MAX_BYTES`: maximum bytes per active or archived file; default `10485760` (10 MB).
- `MINA_PROJECT_LOG_BACKUP_COUNT`: number of rolling archives; default `4`.

Run, Debug, and Engine Python honor **Automatic payload logging**. Enable it for an activity or set the environment property `advanced.logPayload`, which activities can override. Passwords and secrets should never be deliberately mapped into log messages.

## What is limited and masked

| Item | Limit |
|---|---|
| Log entries of one job | 5,000. The first entries and the newest ones stay, and a line says that others were dropped |
| Payload of one entry | 65,536 characters. **Payload size limit** on the Log activity changes it |

Values of password properties and of fields with names such as `password`, `token` or `apiKey` are masked. Query parameters of HTTP addresses are not written, because they can hold keys.

## Exported applications

An Engine Python application writes to the console. Change this with environment variables.

| Variable | Effect |
|---|---|
| `MINA_LOG_LEVEL` | `debug`, `info`, `warning` or `error` |
| `MINA_LOG_FORMAT` | `json` writes one JSON object per line |
| `MINA_LOG_FILE` | Also writes to this file |
| `MINA_LOG_MAX_BYTES`, `MINA_LOG_MAX_FILES` | Size and number of files |
| `MINA_LOG_CONSOLE` | `0` stops the copy on the console |
| `MINA_SLOW_STEP_SECONDS` | Warns while a step runs longer than this |

To send traces and metrics to a collector, set `OTEL_EXPORTER_OTLP_ENDPOINT`. See [Environment variables](ENVIRONMENT_VARIABLES.md).

## Application log files (Control Plane)

Every deployed application has two log limits:

- **Log file size (MB)**: a log file is rotated when it reaches this size. Any value from 0.1 to 1024 MB is allowed, with up to two decimal places (for example `5`, `10`, `2.5`).
- **Log files kept**: the number of files per worker instance, counting the active file. Any whole number from 1 to 100 is allowed. A worker keeps at most about *size × files* of log, for example 10 MB × 5 files = 50 MB.

**Set the Control Plane default** (Technology Team): open **Applications**. In the **Application log files** panel, select **Edit default**. Deployments without their own limits use this default. The default is 10 MB × 5 files. If `MINA_ADMIN_WORKER_LOG_MAX_MB` is set, it supplies the default size until you save a default here.

**Set a deployment's own limits**: open the deployment's details. In the **Log files** section, select **Edit log limits**. Clear **Use the Control Plane default** and enter the size and number of files. To return to the default, select **Use the Control Plane default** again.

Who can change them follows the deployment's access rules. You need the Technology Team or an Application Manager key of the deployment's own team. Application Viewers and other teams cannot change them. Only the Technology Team can change the default. Each change is written to the audit trail (`deployment.logging`, `app-logging.defaults`) and to the deployment's revision history. The same settings are available through the API:

```
GET/PUT /api/deployments/{id}/logging      {"maxFileSizeMb": 25, "maxFiles": 10}  or  {"useDefault": true}
GET/PUT /api/app-logging/defaults          {"maxFileSizeMb": 10, "maxFiles": 5}
```

**When changes apply**: the limits are read when a worker instance starts. This happens on start, restart, redeploy, an automatic restart after a failure, or a data-plane agent replacing workers. Saving does not restart running workers. They keep their current limits until their next start.

How each worker obeys the limits:

| Where the application runs | Behaviour |
|---|---|
| Control Plane host (`localhost`), application exported with this release or later | The engine writes `<data>/logs/<instance>.log` itself and rotates it while it runs (`MINA_LOG_FILE`, `MINA_LOG_MAX_BYTES`, `MINA_LOG_MAX_FILES`). The newest rotated file is `<instance>.log.1`. Records are no longer copied to stdout (`MINA_LOG_CONSOLE=0`). Output that does not go through logging goes to `<instance>.stdout`: start-up errors, crash tracebacks and `print`. That file is rotated at start, keeping one previous copy. |
| Control Plane host, older archive or custom `MINA_ADMIN_RUNTIME_COMMAND` | stdout/stderr is the log, `<instance>.log`. It is rotated, and extra rotated files are removed, only when a worker starts. Between restarts it can grow past the size. Re-export the application to enforce the limit while it runs. The deployment's **Log files** section shows which case applies. |
| Python Data Plane agent (`administrator/agent`, local mode) | The agent receives the limits with the deployment (`runtimeLogging`) and applies them the same way to `instance-<n>.log` in its state directory. Older agents ignore them and keep one previous log at `MINA_AGENT_MAX_LOG_MB`. |
| Linux Data Plane agent (`scripts/linux/remote-data-plane-agent.py`) and standalone Linux installs (`mina-app-install.sh`, systemd/journald) | Not applied yet. These keep their own rotation (`MINA_AGENT_MAX_LOG_MB` / `max_log_mb`, journald limits). |
| Kubernetes data planes | Not applied. Workers log to the container output, which the cluster rotates (kubelet `containerLogMaxSize` / `containerLogMaxFiles`). |

On Windows, a file cannot be renamed while another program holds it open. The Control Plane opens worker logs so that the engine can still rotate them. If another program, such as an editor, tail tool or virus scanner, holds the active file, the engine retries briefly. It then keeps writing to the active file and tries again one second later. No records are lost. The file can grow a little past the size until rotation succeeds.

The console's runtime log views, **Insight hub → Log search**, live tail and log downloads read the active file and continue into the rotated files (`.1`, `.2`, ...), oldest line first, up to the usual 2 MB per worker. Console output (`<instance>.stdout`) is shown as a separate `<instance> console` entry. Deleting a deployment removes its worker logs, including rotated files, console captures and heartbeat files.