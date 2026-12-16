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
| `MINA_LOG_LEVEL` | `info` | Uvicorn process log level, for example `debug`, `info`, `warning`, or `error`. |
| `MINA_DATA_DIR` | `backend/data` | Runtime data root for projects, SAP TID files, and default project logs. |
| `MINA_WATERMARK_STATE_FILE` | `$MINA_DATA_DIR/watermarks.sqlite3` or `~/.mina/watermarks.sqlite3` | Local SQLite storage for Read Watermark and Save Watermark. An explicit activity store path takes precedence. Use a writable, persistent local volume for deployed flows. |
| `MINA_DIAGNOSTICS_CONFIG` | `<data-dir>/diagnostics.ini` | Optional absolute path to the Studio diagnostic mail configuration. The file controls opt-in, recipient and schedule. |
| `MINA_DIAGNOSTICS_SMTP_PASSWORD` | unset | Secret supplied to the Studio host process for authenticated diagnostic SMTP delivery. |
| `MINA_PROPERTY_ENCRYPTION_KEY` | generated local key | Optional Fernet key for Studio Password properties. Set the same key from a secret manager on workspaces that must read the same encrypted values. With no override, Studio keeps the key in `studio-password.key` under `MINA_DATA_DIR`. Back up the key separately from projects. |
| `MINA_RUNTIME_LOG_DIR` | `<data-dir>/logs` | Process-wide fallback log root when `runtime.logDirectory` is blank. |
| `MINA_PROJECT_LOG_MAX_BYTES` | `10485760` | Maximum size of each project log file before rotation. |
| `MINA_PROJECT_LOG_BACKUP_COUNT` | `4` | Number of rotated project log files retained. |
| `MINA_LOG_TIMEZONE` | `America/Phoenix` | IANA display timezone for runtime, debugger, and audit timestamps. Arizona is emitted with `-07:00`. |
| `MINA_WORKER_THREADS` | `auto` | Runtime worker-thread setting; otherwise environment property `advanced.workerThreads` or `advanced.threadCount` is used. |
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
| `MINA_AI_MODEL` | `gpt-5` | AI Builder model name when `OPENAI_API_KEY` is configured. |
| `OPENAI_API_KEY` | unset | Enables the OpenAI AI Builder provider. Store as a secret. |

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
| `MINA_ADMIN_ALLOW_LOCAL_OWNER` | disabled | Set to `1` only for isolated single-user development without an owner key. Direct same-origin loopback checks still apply. Never enable on shared hosts. |
| `MINA_ADMIN_SECRET_KEY` | generated local key | Stable encryption key for stored deployment secrets. Required from a durable secret store for production and clustered deployments. |
| `MINA_ADMIN_RUNTIME_COMMAND` | unset | Trusted command template used to start an on-premises runtime. Supports `{application}`, `{package}`, `{environment}`, `{deployment_id}`, and `{instance_id}`. |
| `MINA_ADMIN_MAX_PACKAGE_MB` | `250` | Maximum uploaded package size in megabytes. |
| `MINA_ADMIN_MAX_EXPANDED_MB` | `1024` | Maximum expanded package size in megabytes. |
| `MINA_ADMIN_MAX_PACKAGE_FILES` | `10000` | Maximum archive member count. |
| `MINA_ADMIN_VERSION` | packaged value or `development` | Control Plane version override. |
| `MINA_ADMIN_WEB` | bundled `web` directory | Override location of Control Plane frontend files. |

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

## Automatically injected deployment variables

When the Control Plane starts an on-premises deployment, it injects
`MINA_APPLICATION_DIR`, `MINA_ENVIRONMENT`, `MINA_DEPLOYMENT_ID`, and
`MINA_INSTANCE_ID`. It also injects the deployment's decrypted secret values
using their configured names. These values should not be manually duplicated
in a package or checked into source control.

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

- Environment variables are read during process startup; restart the affected
  process after changing them.
- Relative paths are resolved from the process/application data location and
  should be replaced with absolute paths in production.
- `MINA_LOG_TIMEZONE` changes display timestamps only. Scheduler and token
  expiry calculations continue to use UTC internally.
- Existing log files are not rewritten when the timezone changes.
- To inspect effective non-secret settings on Windows use `Get-ChildItem Env:`;
  on Linux use `env` or `systemctl show <service> --property=Environment`.
