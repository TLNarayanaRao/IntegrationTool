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
