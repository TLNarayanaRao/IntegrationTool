# MINA environment variables

This is the reference list of environment variables recognized by the current
MINA source, Studio sidecar, and Control Plane. Variable names
are case-sensitive on Linux and Kubernetes. Values containing passwords,
private keys, API keys, or tokens must be supplied by the operating system,
service manager, or cloud secret store; do not commit them to a project or
container image.

## Runtime and Studio sidecar

| Variable | Default | Scope and purpose |
|---|---|---|
| `MINA_PORT` | `8787` | Backend HTTP port used by `run_sidecar.py`. Installed Studio requests port `0` so the operating system binds an available loopback port. |
| `MINA_DEFAULT_LISTENER_HOST` | `0.0.0.0`; Studio sets `127.0.0.1` | Interface an HTTP listener binds when its connection names no host. Studio keeps Run/Debug listeners on loopback; deployed applications listen on every interface. |
| `MINA_TRUST_SHARED_DRIVER_FOLDERS` | unset | Set to `1` only on a single-user machine to load drivers from `C:\ProgramData\MINA Studio\drivers` even when a non-administrator can change it. |
| `MINA_DEBUG_IDLE_TIMEOUT` | `1800` | Seconds a paused or listening Studio debug session may go without a Studio request before it is stopped and its transactions, locks and deliveries are released. `0` disables the timeout. |
| `MINA_LOG_LEVEL` | `info` | Uvicorn process log level, for example `debug`, `info`, `warning`, or `error`. |
| `MINA_DATA_DIR` | `backend/data` for Studio, `~/.mina` for exported applications | Data root: Studio projects and logs, SAP TID files, and the state stores listed below. |
| `MINA_WATERMARK_STATE_FILE` | `$MINA_DATA_DIR/watermarks.sqlite3` or `~/.mina/watermarks.sqlite3` | Local SQLite storage for Read Watermark and Save Watermark. An explicit activity store path takes precedence. Use a writable, persistent local volume for deployed flows. |
| `MINA_DIAGNOSTICS_CONFIG` | `<data-dir>/diagnostics.ini` | Optional absolute path to the Studio diagnostic mail configuration. The file controls opt-in, recipient and schedule. |
| `MINA_DIAGNOSTICS_SMTP_PASSWORD` | unset | Secret supplied to the Studio host process for authenticated diagnostic SMTP delivery. |
| `MINA_PROPERTY_ENCRYPTION_KEY` | generated local key | Optional Fernet key for Studio Password properties. Set the same key from a secret manager on workspaces that must read the same encrypted values. With no override, Studio keeps the key in `studio-password.key` under `MINA_DATA_DIR`. Back up the key separately from projects. |
| `MINA_RUNTIME_LOG_DIR` | `<data-dir>/logs` | Process-wide fallback log root when `runtime.logDirectory` is blank. |
| `MINA_PROJECT_LOG_MAX_BYTES` | `10485760` | Maximum size of each project log file before rotation. |
| `MINA_PROJECT_LOG_BACKUP_COUNT` | `4` | Number of rotated project log files retained. |
| `MINA_LOG_TIMEZONE` | `America/Phoenix` | IANA display timezone for runtime, debugger, and audit timestamps. Arizona is emitted with `-07:00`. |
| `MINA_WORKER_THREADS` | `32`, or CPUs + 4 if that is more | Blocking calls (database, HTTP, SAP, files, custom Python) that can run at the same time, from 1 to 1024. Studio and exported applications use the same rule. |
| `MINA_SFTP_TRANSPORT_WORKERS` | `32` | Windows only: maximum simultaneous SSH transport workers per runtime process/module, from 1 to 128. Lazy persistent workers bound native cryptography thread state. Excess connections wait up to their configured timeout, then fail without closing other sessions. Set before the first SFTP connection and restart after changes. Connections and credentials are not pooled. |
| `MINA_APPLICATION_DIR` | unset | Application directory supplied to a deployed runtime by the Control Plane. |
| `MINA_ENVIRONMENT` | `local` or deployment value | Active runtime environment. |
| `MINA_DEPLOYMENT_ID` | unset | Deployment identifier supplied by the Control Plane. |
| `MINA_INSTANCE_ID` | unset | Runtime instance identifier supplied by the Control Plane. |
| `MINA_BUILD_VERSION` | `source` | Build/version value included in startup diagnostics. |
| `MINA_STATIC_DIR` | bundled static directory | Override location of backend-served frontend assets. |
| `MINA_DRIVER_HOME` | platform search locations | SAP JCo/native driver directory override. Must contain matching `sapjco3.jar` and native library. |
| `MINA_JAVA` | automatic Java lookup | Java executable override for the SAP/JMS Java bridge. |
| `MINA_JAVA_BRIDGE_HOME` | repository/bundled bridge location | Java bridge installation directory override. |
| `MINA_ALLOWED_HOSTS` | loopback names only | Comma-separated extra `Host` values the Studio API accepts: `name`, `name:port`, `.suffix` or `*`. `localhost`, `127.0.0.1`, `[::1]` and `*.localhost` are always allowed. Required when Studio is reached through any other hostname, for example the container image published on `0.0.0.0`. Inbound listener routes (`/api/listeners/…`) are not affected. |
| `MINA_ALLOWED_ORIGINS` | unset | Comma-separated extra `Origin` values allowed to send state-changing Studio API requests, for reverse proxies that rewrite the origin. Same-origin requests are always allowed. |
| `MINA_PROP_<key>` | unset | Deployed worker and Engine Python archives: overrides project property or config path `<key>` and wins over an unprefixed variable of the same name. Unprefixed names that match a property still override it, except reserved OS, Python and Kubernetes variables (`PATH`, `HOME`, `USERNAME`, `HOSTNAME`, `TEMP`, `LC_*`, `PYTHON*`, `*_SERVICE_HOST` …), which never replace a same-named property. |
| `MINA_ENV_PROPERTY_OVERRIDES` | unset | `1` also lets reserved names override properties (legacy). `0` honours only `MINA_PROP_*` and dotted names such as `runtime.logDirectory`. |
| `MINA_AI_MODEL` | `gpt-5` | AI Builder model name when `OPENAI_API_KEY` is configured. |
| `OPENAI_API_KEY` | unset | Enables the OpenAI AI Builder provider. Store as a secret. |

### Studio workspace

| Variable | Default | Purpose |
|---|---|---|
| `MINA_PROJECT_BACKUP_LIMIT` | `10` | Backups kept for each project under `backups/projects`. |
| `MINA_PROJECT_VERSION_LIMIT` | `200` | Versions kept for each project. |
| `MINA_PROJECT_VERSION_COALESCE_SECONDS` | `30` | Automatic versions closer together than this become one. Versions you name yourself stay. |
| `MINA_MAX_IMPORT_MB` | `64` | Largest project file that can be imported. |
| `MINA_DEBUG_HISTORY_LIMIT` | `8` | Debug sessions kept in memory. |
| `MINA_DEBUG_LOG_LIMIT` | `10000` | Log entries kept for one debug session. |
| `MINA_DEBUG_TRACE_LIMIT` | `5000` | Steps kept in the trace of one debug session. |
| `MINA_LIBRARY_CONTROL_PLANE_URL` | unset | The only HTTPS Control Plane address to which projects with protected Integration Libraries may be deployed. |
| `MINA_LIBRARY_ARCHIVE_KEY` | unset | Secret key for protected library archives. |
| `MINA_LIBRARY_PATH` | unset | Absolute folders with your own copies of the replaceable libraries: `paramiko`, `ldap3`, `psycopg`, `certifi` and `saxonche`. |

### State stores

Studio and exported applications keep durable state in these files. Without a setting they are in `MINA_DATA_DIR`, or in `~/.mina` when that is not set. Put them on a local, persistent disk, not on a network share.

| Variable | Default file | Used by |
|---|---|---|
| `MINA_MESSAGE_STATE_FILE` | `message-state.sqlite3` | Deduplicate, Message Receipt, Aggregate Messages, delivery recovery |
| `MINA_MESSAGE_STATE_POSTGRES_DSN` | unset | The same activities, shared by several instances in PostgreSQL. Store it as a secret |
| `MINA_AS2_LEDGER_FILE` | `as2-ledger.sqlite3` | AS2 duplicate check and receipts |
| `MINA_AS2_LEDGER_POSTGRES_DSN` | unset | The AS2 ledger in PostgreSQL. Store it as a secret |
| `MINA_CLAIM_CHECK_DIR` | `claim-check` folder | Claim Check payloads. Use a shared folder for several instances |
| `MINA_POSTGRES_CDC_DSN` | unset | Source database of the PostgreSQL change capture activities. Store it as a secret |

Watermarks use `MINA_WATERMARK_STATE_FILE`. Message stores use `MINA_INTEGRATION_STORES_FILE`.

The in-memory cache of the Cache activities is limited with `MINA_CACHE_MAX_ENTRIES` (default 10000) and `MINA_CACHE_MAX_BYTES` (default 67108864).

### Reconnect of listeners

A starter that loses its connection tries again for as long as it runs.

| Variable | Default | Purpose |
|---|---|---|
| `MINA_RECONNECT_INITIAL_SECONDS` | `1` | First wait. It doubles after each failure. |
| `MINA_RECONNECT_MAX_SECONDS` | `30` | Longest wait. |
| `MINA_RECONNECT_SIGNIN_SECONDS` | `30` | First wait after refused credentials, so that the account is not locked. It grows to ten times this value. |
| `MINA_RECONNECT_LOG_SECONDS` | `300` | Time between two log lines while the outage lasts. |
| `MINA_JMS_PROBE_SECONDS` | bridge default | Time between two checks of an idle JMS or EMS connection. |

### OpenTelemetry

| Variable | Purpose |
|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | Address of the collector (OTLP over HTTP). Setting it turns on traces and metrics. |
| `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` | Separate addresses for traces and metrics. |
| `OTEL_TRACES_EXPORTER` | `console` writes traces to the console. |
| `OTEL_METRICS_EXPORTER` | `none` turns metrics off. |
| `OTEL_SERVICE_NAME` | Name of the service. Default `mina`. |

### Engine Python archives (`.pympkg`)

Each archive has a `README.md` (tasks, environments, property and secret names, run commands) and a pip
`requirements.txt` at its root: `python -m pip install -r requirements.txt`, then `python run.py --check`.
Neither file contains property or secret values.

`python run.py --help` lists these and the exit codes. Besides `MINA_ENVIRONMENT`,
`MINA_PROP_<key>`, `MINA_SECRET_VALUES` / `MINA_SECRET_FILE` and `MINA_DATA_DIR`:

| Variable | Default | Purpose |
|---|---|---|
| `MINA_SAP_SHARED_PROGRAM_ID` | `0` | `1` lets several instances of the application on one machine register the same SAP program ID. SAP then spreads IDocs and RFC calls over them. Set it in every instance and give them the same `MINA_DATA_DIR`, so that a resend to another instance is recognized. See [SAP integration](SAP_INTEGRATION.md#running-several-engine-instances-on-one-program-id). |
| `MINA_HTTP_HOST`, `MINA_HTTP_PORT` | listener settings | Bind address and port of every HTTP listener. |
| `MINA_ENABLED_STARTERS` | all | JSON list of Starter Task IDs to run. An invalid value is ignored with a warning, as in the deployment worker. |
| `MINA_SHUTDOWN_GRACE_SECONDS` | `30` | Time jobs in flight get to finish after Ctrl+C, Ctrl+Break or SIGTERM. A worker thread still blocked in I/O afterwards no longer holds the process. |
| `MINA_LOG_LEVEL` | `info` | `debug` also prints tracebacks for task and configuration failures. An unknown value logs a warning and uses `info`. |
| `MINA_LOG_FORMAT` | `text` | `json` writes one JSON object per line. |
| `MINA_LOG_FILE` | unset | Also write the log to this file, rotated by size. |
| `MINA_LOG_MAX_BYTES`, `MINA_LOG_BACKUP_COUNT` | `10485760`, `5` | Rotation size and number of rotated files kept for `MINA_LOG_FILE`. |
| `MINA_LOG_MAX_FILES` | unset | Number of `MINA_LOG_FILE` files kept in all, the active file included (1–100). It overrides `MINA_LOG_BACKUP_COUNT`. `1` restarts the single file when it is full. If another program holds the file open, rotation is delayed. Records are still written. |
| `MINA_HEALTH_PORT`, `MINA_HEALTH_HOST` | off, `127.0.0.1` | Answer `GET /live`, `GET /ready` and `GET /metrics` (Prometheus) on this port. Use `0.0.0.0` for container probes. `GET /jobs` lists the jobs in work and answers only clients on the same machine. |
| `MINA_SLOW_STEP_SECONDS` | off | Write a warning while a step is still running after this many seconds, and again each time its running time has doubled. Also works for **Run** in Studio, not for Debug. |
| `MINA_JOB_TIMEOUT_SECONDS` | off | Stop a job that runs longer and fail it with `JOB_TIMEOUT`. An HTTP caller gets status 504. Background Sub Tasks are not limited. |
| `MINA_FORWARD_HTTP_STATUS` | off | `1` answers an HTTP caller with the status of the upstream server when a call to it failed. The body is not passed on. |
| `MINA_LOOKUP_FILE` | unset | JSON file with lookup table overrides. See [Update a production lookup table](Runtime-Lookups.md). |
| `MINA_LOG_CONSOLE` | `1` | `0` writes records only to `MINA_LOG_FILE` and no longer copies them to stderr. Start-up errors, crash tracebacks and `print` output still go to the console. If `MINA_LOG_FILE` is not set or cannot be written, the console keeps the log. |

Deployed applications get these variables from the Control Plane. Each
deployment's **Log files** settings set `MINA_LOG_FILE`,
`MINA_LOG_MAX_BYTES`, `MINA_LOG_MAX_FILES` and `MINA_LOG_CONSOLE=0`. Those
values replace any `MINA_LOG_FILE`/`MINA_LOG_MAX_*` that the worker would
otherwise inherit. See [Application log files](RUNTIME_LOGGING.md#application-log-files-control-plane).

`python run.py --check` also names (never shows) every secret removed from the
archive that the deployment has not supplied.

The Electron Studio sets `MINA_PORT`, `MINA_DATA_DIR`,
`MINA_LOG_LEVEL`, and `MINA_BUILD_VERSION` for its child runtime. It also
supports these Studio-only process variables:

| Variable | Purpose |
|---|---|
| `MINA_PYTHON` | Python executable override for development sidecar startup. |
| `MINA_DEV_URL` | Frontend development URL loaded by Electron instead of the local production URL. |

## Control Plane

| Variable | Default | Scope and purpose |
|---|---|---|
| `MINA_ADMIN_HOST` | `0.0.0.0` | Control Plane HTTP bind address. |
| `MINA_ADMIN_PORT` | `9080` | Control Plane HTTP port. |
| `MINA_ADMIN_DATA_DIR` | `administrator/data` | Control Plane state root: packages, deployments, machines, secrets, audit, and logs. Mount this directory persistently. |
| `MINA_ADMIN_API_KEY` | unset | Set an owner key before starting the Control Plane. Protected APIs require an owner key or scoped team token, including on localhost. Use `X-Admin-Key` or `X-Control-Plane-Key`. Store credentials in a secret manager. |
| `MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST` | disabled | Set to `1` to let delivery teams deploy to the localhost Data Plane. Workers there run as the Control Plane OS user and can read its data directory, so enable only when every team is trusted. |
| `MINA_ADMIN_ALLOW_ADMIN_KEY_FOR_AGENTS` | disabled | Set to `1` to let Data Plane agents authenticate with the Technology owner key (legacy installs). New installs use the per-plane agent key issued at registration. |
| `MINA_ADMIN_TEAM_TOKEN_DAYS` | `90` | Default lifetime of newly issued team tokens. Existing tokens without an expiry keep working. Scoped service-account tokens (**Security & access**) have their own lifetimes in the governance settings, not an environment variable. |
| `MINA_ADMIN_AUTH_FAILURE_LIMIT` | `30` | Number of different wrong credentials from one client address within 5 minutes before that address gets HTTP 429 for every keyed request. `0` disables the lockout. Locked addresses are listed and released in **Security & access → Credentials & lockouts**. |
| `MINA_ALLOW_INSECURE_HTTP` | disabled | Linux Data Plane agent only: set to `1` (or `--allow-insecure-http`, or `allow_insecure_http` in the INI) to allow an `http://` Control Plane URL. The default requires HTTPS. |
| `MINA_ADMIN_ALLOW_LOCAL_OWNER` | disabled | Set to `1` only for isolated single-user development without an owner key. Direct same-origin loopback checks still apply. Never enable on shared hosts. |
| `MINA_ADMIN_SECRET_KEY` | generated local key | Stable encryption key for stored deployment secrets. Required from a durable secret store for production and clustered deployments. |
| `MINA_ADMIN_RUNTIME_COMMAND` | unset | Trusted command template used to start an on-premises runtime. Supports `{application}`, `{package}`, `{environment}`, `{deployment_id}`, and `{instance_id}`. |
| `MINA_ADMIN_MAX_PACKAGE_MB` | `250` | Maximum uploaded package size in megabytes. |
| `MINA_ADMIN_MAX_EXPANDED_MB` | `1024` | Maximum expanded package size in megabytes. |
| `MINA_ADMIN_MAX_PACKAGE_FILES` | `10000` | Maximum archive member count. |
| `MINA_ADMIN_VERSION` | packaged value or `development` | Control Plane version override. |
| `MINA_ADMIN_WEB` | bundled `web` directory | Override location of Control Plane frontend files. |
| `MINA_ADMIN_FAILED_JOB_RETENTION_DAYS` | `30` | Days that Runtime operations keeps failed jobs. There are also at most 2,000 per deployment. |
| `MINA_ADMIN_RUNTIME_OPS_INTERVAL_SECONDS` | `5` | Interval of the Runtime operations sweep. The sweep expires commands, runs host-worker commands, collects host failed jobs and status, and fires automatic runbooks. |
| `MINA_ADMIN_ENDPOINT_CHECK_INTERVAL_SECONDS` | `0` (off) | Insight hub: check the external endpoints of running deployments automatically at this interval (minimum 60). The check is a TCP connection and TLS handshake from the Control Plane host. |
| `MINA_ADMIN_ENDPOINT_CHECK_TIMEOUT_SECONDS` | `3` | Insight hub: connection timeout of one endpoint check (0.5–30). |
| `MINA_ADMIN_WORKER_LOG_MAX_MB` | unset | Earlier Control Plane-wide worker log size. When it is set and no default is saved under **Applications → Application log files**, it is the default file size (otherwise 10 MB, 5 files). Each deployment's **Log files** settings take precedence. See [Application log files](RUNTIME_LOGGING.md#application-log-files-control-plane). |
| `MINA_AGENT_MAX_LOG_MB` | `50` | Linux Data Plane agent (`scripts/linux/remote-data-plane-agent.py`): rotates its worker logs at start at this size and keeps one previous log (INI key `max_log_mb`). This agent does not yet apply the per-deployment **Log files** settings. The Python Data Plane agent (`administrator/agent`) also uses this size, keeping one previous log, when its Control Plane sends no settings. |
| `MINA_ADMIN_RESIDUE_GRACE_SECONDS` | `120` | **Delivery → Runtime residue**: how long (minimum 10 s) a Data Plane must keep reporting running workers for a STOPPED or UNDEPLOYED deployment (or workers of a previous runtime generation) before it is listed and the `runtime-residue` alert metric counts it. Keeps the normal stop drain out of the list. |
| `MINA_ADMIN_SCORECARD_HISTORY_DAYS` | `30` | **Reliability → Health scorecards**: days of daily score history (lowest and latest score per deployment) kept. Recorded at most hourly on the production runner's tick. |
| `MINA_ADMIN_ONCALL_INTERVAL_SECONDS` | `15` | **Reliability → On-call**: how often (minimum 5 s) firing, unacknowledged alert incidents are checked against the escalation policies. Runs on the production runner's tick. |
| `MINA_ADMIN_STATUS_PAGE_SAMPLE_SECONDS` | `60` | **Reliability → Status pages**: interval (minimum 10 s) at which component status is sampled for the 90-day uptime. |
| `MINA_ADMIN_STATUS_PAGES_PUBLIC` | `1` | Set to `0` to turn off every shared status link (`/status/<token>`); creating new links is refused. Pages stay available inside the console. |

Server, sign-in and background work:

| Variable | Default | Purpose |
|---|---|---|
| `MINA_ADMIN_CONFIG_FILE` | unset | Settings file read at start. Environment variables win. |
| `MINA_ADMIN_SSL_CERTFILE`, `MINA_ADMIN_SSL_KEYFILE` | unset | Certificate and key (PEM) for HTTPS. Set both. |
| `MINA_ADMIN_SSL_KEYFILE_PASSWORD` | unset | Password of the key file. Store it as a secret. |
| `MINA_ADMIN_SESSION_HOURS` | `8` | Length of a console session, from 1 to 168 hours. |
| `MINA_ADMIN_HEALTH_INTERVAL_SECONDS` | `30` | Interval of the deployment health check (minimum 5). |
| `MINA_ADMIN_AGENT_HEALTH_STALE_SECONDS` | `180` | Age at which the health report of an agent no longer counts (minimum 15). |
| `MINA_ADMIN_PLANE_OFFLINE_SECONDS` | `90` | Time without a heartbeat after which a Data Plane is shown as offline. Raise it when agents poll slower than every 30 seconds. |
| `MINA_ADMIN_HEARTBEAT_PERSIST_SECONDS` | `60` | How often a heartbeat is written to disk. |
| `MINA_ADMIN_ACTIVITY_METRICS_RETENTION_DAYS` | `30` | Days that activity metrics are kept. |
| `MINA_ADMIN_BACKUP_INTERVAL_HOURS` | `0` (off) | Interval of automatic backups under `<data>/backups`. |
| `MINA_ADMIN_BACKUP_KEEP` | `7` | Backups kept. |
| `MINA_ADMIN_CHANGE_CONTROL_INTERVAL_SECONDS` | `20` | Interval of the change-control scheduler. |
| `MINA_ADMIN_RECOVERY_INTERVAL_SECONDS` | `15` | Interval of automatic recovery. |
| `MINA_ADMIN_OPERATING_HOURS_INTERVAL_SECONDS` | `30` | Interval of the operating-hours check. |
| `MINA_ADMIN_UNUSUAL_INTERVAL_SECONDS`, `MINA_ADMIN_UNUSUAL_WINDOW_MINUTES` | `300`, `30` | Interval and window of the unusual-traffic check. |
| `MINA_ADMIN_PRODUCTION_LOOPS` | `1` | `0` turns off all background work, for tests only. |

### Python Data Plane agent

| Variable | Default | Purpose |
|---|---|---|
| `MINA_CONTROL_PLANE_URL` | required | HTTPS address of the Control Plane. |
| `MINA_DATA_PLANE_ID` | required | ID of the registered Data Plane. |
| `MINA_AGENT_KEY` | required | Key of this Data Plane. Store it as a secret. |
| `MINA_AGENT_MODE` | `local` | `local` runs processes on this machine, `kubernetes` creates Deployments. |
| `MINA_AGENT_STATE_DIR` | `agent-state` | Packages, logs and state of the agent. |
| `MINA_AGENT_NAMESPACES` | `default` | Namespaces it serves, separated by commas. |
| `MINA_AGENT_POLL_SECONDS` | `5` | Interval between two requests to the Control Plane. |
| `MINA_AGENT_MAX_RESTARTS` | `5` | Crashes in a row before a deployment is reported as failed. Also used by the Linux agent. |
| `MINA_AGENT_SHUTDOWN_SECONDS` | `30` | Time that running jobs get when the agent stops a worker. |
| `MINA_AGENT_ALLOW_INSECURE_HTTP` | off | `1` accepts an `http://` address on an isolated test network. |
| `MINA_PYTHON_EXECUTABLE` | Python of the agent | Python that runs the applications. The Control Plane uses it for workers on its own host too. |
| `MINA_PYTHON_RUNTIME_IMAGE` | `mina-python-agent:latest` | Image of the application pods (Kubernetes). |
| `MINA_K8S_DRIVER_PVC` | unset | Volume claim with vendor drivers for the application pods (Kubernetes). |

The Linux service wrapper also recognizes:

| Variable | Default | Purpose |
|---|---|---|
| `MINA_ADMIN_HOME` | `/opt/mina/control-plane` | Installed Control Plane directory. |
| `MINA_ADMIN_PID_DIR` | `/opt/mina/run` | PID file directory used by `bin/minaadmin`. |
| `MINA_ADMIN_LOG_DIR` | `/opt/mina/logs/control-plane` | Service-wrapper stdout/stderr log directory. |

## Build and packaging variables

| Variable | Purpose |
|---|---|
| `MINA_VERSION` | Default version passed to Studio or Control Plane build scripts when no explicit version argument is supplied. |
| `WIN_CSC_LINK` / `WIN_CSC_KEY_PASSWORD` | Windows Electron signing certificate and password. Keep both outside source control. |
| `CSC_LINK` / `CSC_KEY_PASSWORD` | Electron Builder fallback names for Windows signing. |

`MINA_VERSION` and signing variables are build-time settings; they are not
needed on an installed runtime machine.

The variables of the GitHub Actions pipeline are listed in the [CI/CD pipeline guide](CICD_PIPELINE.md).

## Automatically injected deployment variables

When the Control Plane starts an on-premises deployment, it injects
`MINA_APPLICATION_DIR`, `MINA_ENVIRONMENT`, `MINA_DEPLOYMENT_ID`, and
`MINA_INSTANCE_ID`. It also injects the deployment's decrypted secret values
using their configured names. These values should not be manually duplicated
in a package or checked into source control.

For Python archive deployments, the Control Plane (for host workers) and the
Python Data Plane agent also inject the Runtime operations hooks:
- `MINA_INTEGRATION_STORES_FILE` is the file that keeps message stores, Find Changes records and golden records. It defaults to the data folder of the application. Put it on a local disk, not on a network share.
- `MINA_CONTROL_FILE` holds the intake controls. The engine re-reads it within seconds.
- `MINA_STARTERS_FILE` lists the Starter Tasks that must run. The engine starts and stops them without a restart and reports the result in `MINA_STARTERS_STATUS_FILE`. While it is set, it replaces `MINA_ENABLED_STARTERS`.
- `MINA_FAILED_JOBS_DIR` is where failed jobs are captured for replay.
- `MINA_RUNTIME_STATUS_FILE` is where the engine reports live starter state and the control revision it has applied.

When these are unset, the engine behaves as before.

API management (HTTP listeners, managed workers and exported engines):
- `MINA_API_POLICY_FILE` points to the consumer key, plan and lifecycle policy. The Control Plane and its agents set it. For a standalone exported engine, set it to a policy file downloaded from the console. If the file does not exist, the listener behaves as before.
- `MINA_API_USAGE_DIR` is where the worker writes usage files for the Control Plane (set by the Control Plane and the agents).
- `MINA_API_USAGE_FLUSH_SECONDS` sets how often usage is written (1–300, default 15).

## Windows

For the current PowerShell session:

```powershell
$env:MINA_DATA_DIR = 'C:\ProgramData\MINA\runtime-data'
$env:MINA_RUNTIME_LOG_DIR = 'D:\IntegrationLogs'
$env:MINA_LOG_TIMEZONE = 'America/Phoenix'
$env:MINA_DRIVER_HOME = 'C:\SAP\jco'
python -m uvicorn app.main:app --host 127.0.0.1 --port 8787
```

For a persistent machine-level setting, run PowerShell as Administrator and
use `[Environment]::SetEnvironmentVariable('NAME', 'VALUE', 'Machine')`.
Restart the service or application after changing environment variables.

## Linux and systemd

Create a root-readable environment file such as
`/etc/mina/runtime.env`:

```text
MINA_DATA_DIR=/opt/mina/runtime/data
MINA_RUNTIME_LOG_DIR=/opt/mina/logs/runtime
MINA_LOG_TIMEZONE=America/Phoenix
MINA_DRIVER_HOME=/opt/mina/drivers
MINA_ENVIRONMENT=dev
```

Reference it from the service unit:

```ini
[Service]
EnvironmentFile=/etc/mina/runtime.env
```

Protect files containing secrets with `chmod 600` and set the service account
as owner. Run `systemctl daemon-reload` and restart the service after changes.

## Docker and Kubernetes

Use ordinary configuration values for paths and ports, and use Docker/Kubernetes
Secrets for credentials:

```yaml
env:
  - name: MINA_ENVIRONMENT
    value: dev
  - name: MINA_LOG_TIMEZONE
    value: America/Phoenix
  - name: MINA_DATA_DIR
    value: /var/lib/mina/runtime
  - name: MINA_ADMIN_API_KEY
    valueFrom:
      secretKeyRef:
        name: mina-admin-secrets
        key: api-key
  - name: MINA_ADMIN_SECRET_KEY
    valueFrom:
      secretKeyRef:
        name: mina-admin-secrets
        key: encryption-key
```

Persist `MINA_DATA_DIR` and `MINA_ADMIN_DATA_DIR` on volumes. For SAP JCo,
provide the licensed matching JCo JAR/native library through a protected
volume or image layer and set `MINA_DRIVER_HOME` to that directory. Do not
print secret environment values in startup diagnostics.

## Operational notes

- Environment variables are read during process startup; restart the affected process after changing them.
- Relative paths are resolved from the process/application data location and should be replaced with absolute paths in production.
- `MINA_LOG_TIMEZONE` changes display timestamps only. Scheduler and token expiry calculations continue to use UTC internally.
- Existing log files are not rewritten when the timezone changes.
- To inspect effective non-secret settings on Windows use `Get-ChildItem Env:`; on Linux use `env` or `systemctl show <service> --property=Environment`.
