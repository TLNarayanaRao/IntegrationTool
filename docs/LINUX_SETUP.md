# MINA Control Plane and Data Plane: one-stop guide

- **One-step Control Plane:** `sudo bash mina-cp-setup.sh` (written next to the bundle by `mina-setup.py bundle`) installs prerequisites, a systemd service, HTTPS, generated keys, firewall rule and health check in one command. See [Control Plane setup](CONTROL_PLANE_SETUP.md). The INI-driven steps below remain available for hosts without systemd or root and for Data Planes.
- **No sudo or systemd?** `./mina-control-plane.sh &` and `./mina-data-plane.sh &` install and run everything in your home folder. See [Linux without sudo](LINUX_NO_SUDO.md).
- **Deploying from Git?** See the [CI/CD pipeline guide](CICD_PIPELINE.md).

This is the authoritative setup and operations entry point. Use one program,
`scripts/linux/mina-setup.py`, with separate INI files for the Control Plane and
each Data Plane. The Windows transfer bundle can run directly with Python and
includes the same setup program. The older shell entry points are compatibility
aliases. The setup starts a background process without systemd.

For the single-host setup, follow [Prepare the Windows transfer bundle](#2-prepare-the-software-on-windows),
then [Configure and install the Control Plane](#3-configure-and-install-the-single-host-control-plane).
Use [Set up each Data Plane separately](#4-set-up-each-data-plane-separately)
for an additional runtime host and its own INI file.

## 1. Provision the Linux hosts

Ask the Unix team to provide an installation directory owned by the account that
will run MINA, for example `/opt/mina`. Run the installation and processes as that
account. Each host needs Linux, Python 3.12+ with venv/pip, Bash and network access
to the approved Python package mirror, or a complete Linux wheelhouse. `curl` is
useful for manual health checks. The Control Plane source build additionally uses
PyInstaller, installed by the build script, plus `ldd`, `objdump`, `objcopy`,
`tar`, and the shared library for the configured Python. On Ubuntu 24.04 minimal,
install `python3.12-venv`, `libpython3.12`, and `binutils` before a source build.
`--check` verifies these prerequisites on Linux before setup extracts
the software. A prebuilt Administrator archive skips the source-build tools.
Build and deployment must use the same Linux architecture and a compatible Linux
distribution/glibc.

Data Planes need the Control Plane URL and owner credential for registration and
the current remote-agent API. Use an internal HTTPS reverse proxy for remote
access with this INI path; the one-step setup (`mina-cp-setup.sh`) serves HTTPS
itself, installs OS packages and opens the firewall port. Allow access to the
configured Control Plane port/proxy and to the application connector endpoints.
The INI-driven `control-plane` role does not install OS packages, configure
firewalls or create a TLS proxy.

For Java/JDBC/SAP/JMS connectors, provide JDK 17+ and licensed vendor JARs plus
Linux native libraries where required. Windows `.dll` files and Windows virtual
environments are not Linux runtimes. Set `[runtime] build_java_bridge=true` to
compile the Java bridge automatically. Native ODBC, AMQP 1.0 and optional DB2
prerequisites must be supplied on hosts whose applications use them.

## Which application archive to deploy

| Studio export | Use on Linux |
| --- | --- |
| **MINA deployment package (`.mpkg`)** | Default for Control Plane-managed applications. Deploy to the installed Integration Runtime and qualify against the same runtime release used in QA. Runtime fixes are delivered through the shared runtime. |
| **Engine Python archive (`.pympkg`)** | Use when the deployment needs to carry the MINA engine from export time, such as a pinned execution environment. Re-export to pick up fixes to that bundled engine. |

Engine Python requires a compatible Python environment and any external
connector dependencies on the target. The Python manifest records `pythonSource.mode = engine`. The setup ZIP installs the platform. Upload
the application archive separately through Studio or the Control Plane, select its
environment, and provide its secrets and connection settings. For the single-host
install, select Data Plane `localhost`, namespace `default`, and **Integration Runtime**.

### Add a deployment environment in Studio

1. Obtain the Control Plane base URL and an **Application Viewer** key for the delivery team. Use an **Application Manager** key if you will also deploy from Packaging. For a remote connection, use the HTTPS URL. HTTP is available for a Control Plane on the same machine as the Studio backend.
2. In Studio, select **Deployment Explorer** in the **Deployment** ribbon or **File** menu. Select **New connection**, enter a name such as `QA`, enter the Control Plane URL and paste the access key. With a private CA, enter the CA certificate PEM path on the machine running the Studio backend.
3. Select **Load deployments**. Filter **Environment** to `qa` or the packaged profile you want. Check the application, package version, namespace, desired and running instances, health, and last health check. **PENDING** means the runtime has yet to confirm health. **STALE** means its last report is older than three minutes. **FAILED** or **UNHEALTHY** warrants checking runtime logs in Control Plane.
4. Select **Refresh deployments** after deploying or starting the application. Repeat **New connection** for other Control Plane URLs. Studio saves the connection name and URL in the browser and asks for the key again when you reconnect. Multiple packaged profiles on one Control Plane appear under **Environment**.

You can qualify either Python archive from a clean directory without a Studio
checkout. Run `python path/to/application.pympkg --check`, then run a specific
task with `--task <task-id> --environment <packaged-profile>`. In a managed
deployment, stopping every starter leaves the worker idle. Starting a starter
again opens its listener or resumes its schedule with the same deployment settings.

## 2. Prepare the software on Windows

From the repository root in PowerShell:

```powershell
cd D:\Integration-tool\IntegrationFabric
py -3 scripts/linux/mina-setup.py bundle --output MinaLinuxSetup.zip
scp .\MinaLinuxSetup.zip minauser@control-plane-host:/tmp/
scp .\scripts\linux\mina-control-plane.ini minauser@control-plane-host:/opt/mina/control-plane.ini
```

The bundle contains `administrator/`, `backend/`, `scripts/`, Java bridge source,
the two INI templates and this guide under `software/`.
It excludes local databases, logs, virtual environments, caches, Windows build
outputs and release archives. Review vendor driver files before transfer. The
bundle sets shell scripts to LF and removes UTF-8 BOMs; the Linux entry also
normalizes copied shell scripts automatically. No `dos2unix`, script editing or
`chmod +x` step is required to invoke the setup entry or its subscripts.

The Linux Administrator executable is built on Linux. A Windows executable cannot
be used. To use a prebuilt Linux release instead, copy the entire
`MinaAdministrator-<version>-Linux-x64.tar.gz` separately and set its absolute
path in `[setup] administrator_archive`; set `build_administrator=false`.

## 3. Configure and install the single-host Control Plane

On the Control Plane host, as the MINA account, protect the copied INI with
`chmod 600 /opt/mina/control-plane.ini` and edit that file.

- `install_root=/opt/mina`, `source_root=/opt/mina/software` and the available Python command/path under `[setup]`.
- `version` for the Linux Administrator build/release.
- `[control-plane] host` defaults to `127.0.0.1` for a local reverse proxy. Use a specific interface address for an approved remote bind. Set `port`, a strong `api_key`, and a separate stable `secret_key` for encryption. `CHANGE_ME` values are rejected. Preserve the encryption key across upgrades.
- Set `pip_index_url` to the approved package mirror, or `wheelhouse` to an absolute directory with all required Linux wheels and build dependencies. With a wheelhouse, pip uses `--no-index`. Blank values use the configured pip defaults. The INI contains plain values without shell quoting or interpolation: `#`, `%`, `$` and `;` inside a value are preserved. Put comments on separate lines.
- `start=true` starts and health-checks the server after installation; `start=false` installs it without starting it.
- Keep `install_local_runtime=true` for the single-host setup. Use `false` for a management-only Control Plane with separate Data Planes.

```bash
python3.12 /tmp/MinaLinuxSetup.zip control-plane --config /opt/mina/control-plane.ini
```

Run the command from any directory. It extracts the source into `source_root`,
builds or installs the Linux Administrator, installs and checks the local runtime,
copies the private INI, starts the server, and verifies authenticated access and
the built-in deployment target `localhost / default / integration-runtime-local`.
Open the configured reverse-proxy URL or `http://127.0.0.1:19080/` on the host.
Add `--check` for a validation-only pass. To retry a partial installation, reuse
the same ZIP and INI. For a new release, choose a new `source_root` and keep the
same state directories and encryption key. If `/opt/mina/software` already has a
manually extracted tree, continue to run its `scripts/linux/mina-setup.py` entry
point or choose a fresh `source_root` for the executable ZIP.

Default layout:

```text
/opt/mina/
  software/             copied source and setup scripts
  control-plane.ini     private operator-maintained INI
  control-plane/        Linux executable, internal libraries, installed INI
  control-plane-data/   repository, encrypted secrets and audit state
  runtime/              Data Plane Python venv and runtime adapter (when installed)
  agent/<plane-id>/     isolated packages, agent configuration, PID and logs
  drivers/              operator-supplied Linux vendor drivers
  logs/control-plane/   administrator.log
  logs/runtime/         runtime logs
  run/                  Control Plane PID
```

Optional INI keys `home`, `data_dir`, `log_dir`, `pid_dir`, and `runtime_command`
under `[control-plane]`, and `data_dir`, `log_dir`, `driver_home`,
`java_bridge_home`, `java`, `build_java_bridge`, `install_db2` under `[runtime]`
allow explicit paths/options. Use absolute Linux paths. `runtime_command` accepts
the existing application/environment placeholders; leave it absent for the
generated local adapter. With separate Data Planes, the agent launches applications
on its own host, not through the Control Plane's local runtime command.

For a Python archive deployed to the Control Plane's localhost capability,
enable `install_local_runtime` or set `MINA_PYTHON_EXECUTABLE` to a compatible
Python interpreter with the application's runtime dependencies. `java` can point
to a JDK executable. When `build_java_bridge=true`, the setup uses `javac`
from the same JDK if `java` is supplied as a path. After changing the Java
bridge, rebuild it on every Data Plane that uses native activities and re-export
Python archives to pick up updated application code.

## 4. Set up each Data Plane separately

### Register a machine from Control Plane

Use this path to join an additional machine while the Control Plane and existing
deployments continue running.

1. In **Machines & data planes**, click **Add machine**. Enter a stable machine ID, a display name, namespaces and worker slots. Use **Environments** to restrict the machine to profiles such as `qa` or `production`, or leave it blank to accept every profile. Keep **Provision an Integration Runtime** selected to create a capability for each listed namespace.
2. Copy the machine's scoped agent key when shown. On the new host, edit a copy of [mina-data-plane.ini](../scripts/linux/mina-data-plane.ini). Set `[control-plane] control_plane_url`, `[data-plane] id` and `[data-plane] agent_key` to the matching values. Protect the INI with `chmod 600`. Then run `python3.12 /tmp/MinaLinuxSetup.zip data-plane --config /opt/mina/data-plane.ini`. Control Plane marks the machine **ONLINE** after the agent's first heartbeat.
3. Open **Delivery teams → Edit machine assignments** and select the appropriate namespace on the new machine. A team can own namespaces on several machines for the same environment.

The agent key only authorizes the registered machine's runtime endpoints. Rotate
it from the machine card and update that agent's private INI before reconnecting.
The setup path below can still provision machine and team records with an owner
key.

Copy the same software ZIP and the Data Plane INI template to each Data Plane
host. For example, from PowerShell on Windows:

```powershell
scp .\MinaLinuxSetup.zip minauser@data-plane-host:/tmp/
scp .\scripts\linux\mina-data-plane.ini minauser@data-plane-host:/opt/mina/data-plane.ini
```

On that Linux host, edit `/opt/mina/data-plane.ini`:

- `[setup] install_root`, `source_root`, `python`, mirror/wheelhouse and `start`.
- `[control-plane] control_plane_url` is the externally reachable URL (HTTP or HTTPS), `admin_key` matches the Control Plane owner key, and optional `ca_bundle` points to a PEM trust bundle for an internal HTTPS CA. TLS verification remains enabled. Include required CA certificates; never use a verification bypass.
- `[data-plane] id`, `name`, `host`, `namespace`, `region`, `available_capacity`, `heartbeat_seconds`, `agent_version` and `capability_name`. IDs and namespaces use letters, digits, underscores and hyphens. `host` identifies the runtime host in inventory; the setup must be executed on that host.
- Leave `state_dir` empty to derive `/opt/mina/agent/<id>`. Different planes must not share state directories. Applications, PIDs and logs are isolated by plane.
- Configure the vendor driver directory and Java bridge options under `[runtime]`. Copy the Linux vendor libraries into the configured driver directory before starting connector applications. `install_db2=false` omits optional `ibm-db`; set true only when the required DB2 build/runtime prerequisites are available.
- Team/user creation is optional: leave their `id` fields empty to manage them through the UI. When using `[delivery-team]`, set its `id` and `name`; an empty `scopes_json` adds this plane/namespace to existing scopes. An explicit JSON array replaces the team's full scope list. When using `[user]`, set a unique user ID, `team_id`, role and scope. Empty `resource_id` uses this namespace.

```bash
chmod 600 /opt/mina/data-plane.ini
python3.12 /tmp/MinaLinuxSetup.zip data-plane --config /opt/mina/data-plane.ini
```

This installs the host runtime, registers/updates the Data Plane, provisions its
Integration Runtime capability, optionally creates the team/user, and starts its
reconciliation/heartbeat agent. It does not install another Control Plane.
The agent downloads assigned application archives, starts/stops runtime workers,
reports health and handles graceful shutdown. Inspect its agent log and the
Control Plane Data Planes view to confirm ONLINE status; successful registration
alone is not proof that application deployments are healthy.

For another plane, copy the INI to a different filename and change its ID, name,
host and namespace. If `state_dir` is explicit, give it a unique path. Run the same
command on that plane's host. Separate planes can share one installed runtime on
the same Linux host; stop affected agents before upgrading that shared runtime.

## 5. Lifecycle commands and upgrades

Restarting the Control Plane service by itself keeps application workers running.
After it returns, local workers are reattached using their persisted process
identity. Remote agents and Kubernetes workloads continue running independently
and resume reporting when the Control Plane is reachable. Keep the same Control
Plane data directory and run as the same service account. A host reboot or a
data-plane agent restart has separate lifecycle behavior.

From `/opt/mina/software`, use the extracted entry and the same INI with `--action`:

```bash
python3.12 scripts/linux/mina-setup.py control-plane --config /opt/mina/control-plane.ini --action status
python3.12 scripts/linux/mina-setup.py control-plane --config /opt/mina/control-plane.ini --action stop
python3.12 scripts/linux/mina-setup.py control-plane --config /opt/mina/control-plane.ini --action start
python3.12 scripts/linux/mina-setup.py data-plane --config /opt/mina/data-plane.ini --action status
python3.12 scripts/linux/mina-setup.py data-plane --config /opt/mina/data-plane.ini --action stop
python3.12 scripts/linux/mina-setup.py data-plane --config /opt/mina/data-plane.ini --action start
```

`restart` is available for both roles. To change installed software or INI values,
stop the relevant process, back up state and the private INI/encryption key,
replace the software tree, update the version/configuration and run `setup` again.
Setup refuses to overwrite a running installation. Stops are graceful; Data Plane
shutdown also stops managed runtime workers. The setup does not delete deployment
state or generate a replacement encryption key. Keep the installation root and
private configuration paths unchanged unless deliberately migrating the service.

`--check` validates the INI and source location without installing or starting
anything; it does not prove that the network, OS libraries or package mirror are
ready. API update errors other than 404 stop setup instead of creating duplicate
resources. A failure leaves logs and completed setup steps available for diagnosis;
correct the INI/prerequisite and rerun after stopping any affected process.

### Upgrade notes: agent keys, HTTPS and package revisions (December 2026)

- **Agent keys.** Each Data Plane agent now authenticates with its own key (`mina-agent_…`), not the Technology admin key. Data Planes registered before this release have no agent key; they keep working with the admin key, the Control Plane logs a warning, and the Data Planes screen shows an "agent key" warning on the plane. To migrate a plane, stop its agent and run the Data Plane `setup` action again (it issues the key and stores it as `[data-plane] agent_key` in the installed `data-plane.ini`, removing `admin_key`), or issue one with `POST /api/data-planes/<id>/agent-key` and set `MINA_AGENT_KEY` for `05-start-data-plane-agent.sh`. Once a plane has an agent key, the admin key is refused on its agent routes. `start`/`restart` keep the stored key; you do not need to copy it into your operator INI. Until then, `mina-setup.py --action start` runs a key-less plane's agent with `MINA_AGENT_ALLOW_ADMIN_KEY=1` and prints a warning; agents started by hand need that variable (or `--allow-admin-key`).
- **HTTPS.** `mina-setup.py` and the agent require an `https://` `control_plane_url` before any key is sent. For an isolated test network only, set `[control-plane] allow_insecure_http=true` (or `MINA_ALLOW_INSECURE_HTTP=1`).
- **Delivery teams on localhost.** New delivery-team scopes on the `localhost` plane are refused (its workers run as the Control Plane user). Teams that already had such a scope stay editable, but cannot deploy there unless `MINA_ADMIN_ALLOW_DELIVERY_TEAMS_ON_LOCALHOST=1`.
- **One-time restarts after upgrading.** The package revision sent to agents now changes only when the package content changes or a deployment is (re)started/redeployed with an edited environment profile. Its format changed, so the Linux agent re-downloads each package and restarts its workers once after the Control Plane upgrade. The Kubernetes agent also adds a `mina-data-plane` label and a keyed `mina/revision` annotation, so each Kubernetes workload rolls once after the agent upgrade. Plan the upgrade in a maintenance window.
- **Profile edits.** Saving an environment profile without "redeploy" marks running deployments of that environment "redeploy pending"; they keep the previous configuration until restarted or redeployed.

For deployment validation, upload the Engine Python archive to a QA Data
Plane. Start each application, check its instance PID and healthy state, and
send a representative request or business event. A remote restart or Starter
Task change takes effect when the agent next polls. Verify the replacement
instance and check that stopping the deployment releases any Java listeners.

## 6. Troubleshooting and backup

- Control Plane: `/opt/mina/logs/control-plane/administrator.log` and `--action status`; check configured listener/proxy and `/api/health`.
- Data Plane: `/opt/mina/agent/<id>/agent.log`, its application logs and `--action status`. Agent PID checks identify the expected script/configuration rather than signalling an unrelated reused PID.
- 401/403: verify the owner credential and intended permissions; it is never printed by the setup program. 400/409: inspect conflicting namespaces/scopes or immutable capability identifiers before rerunning.
- Mirror/offline failures: supply Linux wheels matching Python and architecture, including PyInstaller dependencies for source builds. Windows wheels cannot replace them. The mirror must provide the versions in the shipped requirements.
- Vendor failures: verify Linux native library compatibility, JDK/bridge and driver locations. OS prerequisites and licensed drivers are not downloaded.
- For SAP, use one active listener per registered Program ID on each host, or set `MINA_SAP_SHARED_PROGRAM_ID=1` in every instance of the same application, and give its transaction store a writable, persistent path. Back up the TID properties file and sibling `.committed` directory together. See [SAP listener throughput qualification](SAP_INTEGRATION.md#qualifying-sap-idoc-listener-throughput).
- Protect INIs with mode 600. Back up `control-plane-data/`, the stable encryption key, private INIs, Data Plane state and any required vendor libraries together. Restore the same key with the data; changing it makes existing secrets unreadable.

## 7. Compatibility entries

Use the Python entry for Windows-to-Linux transfers. `setup-mina-linux.sh` and
`00-setup-and-register.sh` now delegate to **Control Plane setup only**. They read
`MINA_CONFIG_FILE`; edit version and paths in the INI rather than supplying a
positional version. `build-administrator.sh` delegates to the Linux build script.
Numbered registration helpers and `deploy-application.sh` remain available for
advanced operations. They are subscripts, not additional installation guides.

## 8. Control Plane model and operator reference

## Purpose and operating model

MINA Control Plane is the self-hosted management plane for MINA data planes, capabilities, applications, resources, access assignments, observability, and immutable deployment packages. A data plane represents an on-premises runtime host or Kubernetes runtime boundary. Capabilities are provisioned into a data-plane namespace, while applications are deployed to a selected data plane, namespace, and compatible Integration Runtime capability.

MINA separates control and data planes and provides namespace-scoped capabilities and applications, platform resources, role assignments, health/heartbeat inventory, application lifecycle, audit, and observability dashboards.

## Organization and delivery-team isolation

The built-in **Technology Team** is the permanent Control Plane owner. It registers data planes, provisions capabilities, configures platform resources, creates delivery teams, assigns principals, issues or revokes delivery credentials, and can govern all assets. Set `MINA_ADMIN_API_KEY` for its production credential.

Each data delivery team must be assigned one or more exclusive `{data plane, namespace}` scopes. The same namespace cannot be assigned to two active delivery teams. Packages, extracted package storage, deployments, environment requirements, encrypted secrets, runtime logs, lifecycle operations, and application observability carry an immutable `teamId`. Backend authorization returns `404` when another delivery team probes an asset identifier, preventing both access and asset discovery.

Delivery-team users open **Your team → Team applications**. Application Managers
can upload and deploy packages, start or stop a deployment, and undeploy it
after stopping it. Application Viewers can inspect status, logs and workers.
Technology Team operators can open the same workspace scoped to any delivery team.
Deployment display names are case-insensitively unique within a team. Each
duplicate appends `_2`, `_3`, and so on. For example, two teams can each have
`Orders`, while the next deployment in either team is named `Orders_2`.
The archive name and application identity are preserved.

To onboard each team, register its data plane and namespaces and provision an
**Integration Runtime** capability in each target namespace. Open **Delivery teams**,
select **Provision delivery team**, assign the namespaces, and leave **Generate
initial access key** selected. Choose the role and copy the key when it appears.
The key is reusable until it expires or is revoked. Control Plane shows it once
and stores only its SHA-256 hash. To issue a replacement or revoke a key, use the
team's **Access keys** action. Automation sends the key in `X-Control-Plane-Key`.
An **Application Manager** can upload, deploy, manage secrets, run lifecycle
operations, and enable timing collection for their team's deployments. An
**Application Viewer** can inspect deployments and download timing reports.
Delivery keys are restricted to the assigned team's assets and deployment targets.
Technology Team retains access to all teams. Host-based runtimes share the OS
account used by their data-plane service. Run mutually untrusted teams on separate
hosts or in appropriately isolated workloads.

People can also sign in with their **LDAP / Active Directory** accounts instead of
shared keys: add a directory realm, import each team's directory groups and map
them to the delivery team and roles. Members then see only their teams'
applications. See [CONTROL_PLANE_ACCESS.md](CONTROL_PLANE_ACCESS.md).

For production, configure corporate identity-provider groups at the reverse proxy or identity gateway and exchange their authenticated team identity for scoped Control Plane credentials. Never expose the Technology Team key to delivery pipelines.

Control Plane does not rebuild a Studio project. A package already contains the selected starter tasks and every reachable called task, shared connection, XSD/JSON schema, resource, property profile, and deployment descriptor selected during packaging. Cloud packages keep their generated Docker/Kubernetes descriptors and can be assigned only to a Kubernetes data plane. On-premises packages can run locally through the configured command adapter.

## Configuration

| Variable | Default | Meaning |
|---|---:|---|
| `MINA_ADMIN_HOST` | `0.0.0.0` | HTTP bind address |
| `MINA_ADMIN_PORT` | `9080` | HTTP port |
| `MINA_ADMIN_DATA_DIR` | `administrator/data` | Repository, state, encrypted secrets, logs, and audit location |
| `MINA_ADMIN_API_KEY` | empty | Set the owner credential before startup. Send it in `X-Admin-Key` or `X-Control-Plane-Key`. Protected APIs require authentication even on localhost. Delivery teams should use scoped tokens. |
| `MINA_ADMIN_SECRET_KEY` | generated local key | Stable encryption passphrase; supply from a secret manager in clustered/production installs |
| `MINA_ADMIN_RUNTIME_COMMAND` | empty | Administrator-approved runtime command template |
| `MINA_ADMIN_MAX_PACKAGE_MB` | `250` | Maximum uploaded archive size |
| `MINA_ADMIN_MAX_EXPANDED_MB` | `1024` | Maximum expanded package size |
| `MINA_ADMIN_MAX_PACKAGE_FILES` | `10000` | Maximum archive members |

The runtime command supports `{application}`, `{package}`, `{environment}`, `{deployment_id}`, and `{instance_id}` placeholders. The desktop installer includes a separate `MINAWorker` executable for this purpose. Example:

```bash
export MINA_ADMIN_RUNTIME_COMMAND='mina-runtime --application {application} --environment {environment}'
```

On Windows desktop installations, configure the worker executable rather than the Studio sidecar:

```powershell
$worker = 'C:\Program Files\MINA Studio\resources\runtime\MINAWorker\MINAWorker.exe'
$command = "`\"$worker`\" --application `\"{application}`\" --environment `\"{environment}`\""
[Environment]::SetEnvironmentVariable('MINA_ADMIN_RUNTIME_COMMAND', $command, 'Machine')
```

The runtime receives `MINA_APPLICATION_DIR`, `MINA_ENVIRONMENT`, `MINA_DEPLOYMENT_ID`, `MINA_INSTANCE_ID`, and decrypted deployment secret values in its process environment. The command comes only from trusted Administrator configuration; package contents cannot provide an executable command.

## Package and deployment workflow

1. In Studio Packaging, select the starter tasks, environments, target, and archive format. Choose **Engine Python archive** for `.pympkg`. Only selected starter tasks and their recursively called Sub Tasks are packaged.
2. Select **Export** for an offline bundle, or enter the Sandbox Control Plane URL, choose the profile whose values to use, and select **Deploy to Sandbox**. No sign-in is needed once an Admin has turned Sandbox deployments on (see [Control Plane access](CONTROL_PLANE_ACCESS.md), section 7). Secret values are transient and are not saved in the project or package. DEV, QA, PRE and PROD are deployed by Git Actions with the workflow **MINA apps deploy** (see [GitHub setup](../CICD/docs/GITHUB_SETUP.md)).
3. Alternatively, upload an exported archive in **Applications**. Administrator rejects traversal paths, links/devices, duplicate paths, oversized expansion, unsupported formats, missing project/task artifacts, and invalid manifests.
4. Review checksum, target, profiles, selected task metadata, and secret requirements.
5. For a local on-premises deployment, select **Start**. Standard deployment packages use `MINA_ADMIN_RUNTIME_COMMAND`. Both current Python formats run `python -m application.main --environment <profile>` with the configured `MINA_PYTHON_EXECUTABLE` or the non-frozen Control Plane's interpreter. On a frozen Control Plane, set `MINA_PYTHON_EXECUTABLE` to the installed runtime virtual environment's interpreter. A registered Linux agent starts assigned deployments and uses the installed runtime virtual environment. Run `python application.pympkg --check --environment <profile>` on the target with the same overrides before enabling live traffic. Then send a test request or event and check the response and activity logs.
6. See the [container deployment guide](CONTAINER_DEPLOYMENT.md) to build standalone images from standard `.mpkg` or Python archives. A Cloud `.mpkg` also includes templates for self-managed Kubernetes. The registered Kubernetes Python agent reconciles Cloud Python exports into Deployments, Services and Secrets.

For GitHub Actions, see [Build and deploy a MINA EAR](GITHUB_ACTIONS_EAR.md) for the headless build, workflow template, and Linux deployment settings.
7. Use **Details** for instance PIDs and logs. **Stop** performs normal termination; **Kill** is forced; **Restart** stops and recreates desired instances; **Undeploy** removes deployment secrets and the active inventory record.

For a private CA, keep TLS verification enabled and supply the CA PEM path in Studio. Disabling verification is provided only for isolated development systems.

Legal lifecycle transitions are enforced. Package deletion is blocked while any non-undeployed deployment references it.

Control Plane checks every delivery team's deployments in the background. Use **Applications → Needs attention** for problem deployments, or open **Manage → Overview** to inspect the last scheduled check, individual worker signals and the last 30 health status transitions. Use **Refresh health** to fetch the latest status. Delivery-team credentials see their own deployments. Technology Team operators can filter by team.

The monitor uses existing process and agent signals. Current MINA workers and newly exported Engine Python archives also write a local event-loop heartbeat every five seconds. An application is `PENDING` (*The application is still starting*) until its Starter Tasks run and its HTTP listeners are open, and `HEALTHY` from then on, so releases, staged rollouts and pipelines that wait for `HEALTHY` do not continue before it can answer. Once a worker publishes a heartbeat, it becomes `UNRESPONSIVE` if that heartbeat stops for 30 seconds while the process stays alive. Older archives and custom commands can report basic process health; a worker that sends no heartbeat counts as starting for its first 20 seconds. Kubernetes uses replica readiness and reports `DEGRADED` when fewer replicas are ready than requested. An overdue data-plane health report is `STALE`. A stopped or failed worker, an unresponsive runtime, and an overdue agent report have separate lifecycle and health status fields.

No application HTTP endpoint is required. The checks cover runtime liveness and readiness. Verify external provider connectivity or business delivery separately with a functional test. You can disable health monitoring for an individual deployment in **Configuration**. Health monitoring records and reports issues while keeping restart decisions with the operator or the existing data-plane supervisor.

Set `health_interval_seconds` (default 30, minimum 5) and `agent_health_stale_seconds` (default 180, minimum 15) under `[control-plane]` in the setup INI and restart the Control Plane to apply changes. Set the stale interval above the remote agent's reporting interval. The corresponding startup environment variables are `MINA_ADMIN_HEALTH_INTERVAL_SECONDS` and `MINA_ADMIN_AGENT_HEALTH_STALE_SECONDS`.

Starter Task start/stop changes the deployment's desired starter set. Running workers apply the change without a restart: the Control Plane and the host agents write the enabled task IDs to `MINA_STARTERS_FILE`, and the worker answers in `MINA_STARTERS_STATUS_FILE`. A worker of an older export has no answer file and is restarted with `MINA_ENABLED_STARTERS`. Remote and Kubernetes runtime agents reconcile the same desired state and may report their observed task state with the health heartbeat. Whole-application lifecycle state and individual Starter Task state remain separate.

A start is refused, with the reason, when it cannot work: another running application on the machine listens on the same port, two Starter Tasks answer the same method and path, or several instances on one machine need the same port. The running workers are not touched.

### Enable and report application timings

1. In Control Plane, select **Applications → Deployments**, open the application, and select **Metrics → Enable collection**. Collection is per deployment and works on the local runtime and registered host-based data-plane agents. Timing collection from Kubernetes pod logs is outside this workflow.
2. Run the application and select **Refresh report** after the next agent poll. The summary shows invocation and failure counts and minimum, average, maximum, and total duration by activity. Nested calls can contribute to both their own duration and the calling activity's duration. Listener entries measure the event handoff where the runtime supplies that timing.
3. Enter an inclusive UTC date range or leave both dates blank and select **Export CSV** for all recorded invocations. The CSV includes task, activity, worker, timestamp, duration, outcome, and correlation ID when available. Collection starts when enabled. Pausing it preserves earlier timings and excludes events that occur during the pause. Re-export an older Python archive built with an earlier Studio version to include its activity timings.
4. Control Plane retains timings in `activity-metrics.sqlite3` under `MINA_ADMIN_DATA_DIR` without a day limit or automatic purge. Provide enough disk for the execution rate and include this database in consistent backups. With a live SQLite database, use SQLite's backup API or stop Control Plane before copying its database files. Keep agent worker logs available while delivery is disconnected so the agent can catch up when it reconnects.

## Control-plane model and screens

- **Overview**: fleet, capability, deployment, request, and recent activity summaries.
- **Data planes**: local, remote on-premises, and Kubernetes registrations; namespace, capacity, tag, tunnel, heartbeat, and health inventory.
- **Capabilities**: namespace-scoped capability provisioning and status. Application deployment requires an Integration Runtime capability.
- **Applications**: searchable package/deployment repository; archive task and Starter Task inventory; health, instance details and logs; deploy, start, stop, configure, redeploy, undeploy, and safe package deletion; deployment and configuration revision history; individual Starter Task desired-state controls.
- **Environments & secrets**: exportable packaged profiles, JSON profile editing/upload, optional immediate redeployment, and required secret names. Password values are rejected from profile uploads because secret values remain encrypted and deployment-scoped.
- **Observability**: control-plane request/error totals plus data-plane and application CPU, memory, instance, and state telemetry.
- **Resources**: reusable global or data-plane-scoped resource definitions. Secret-valued properties are masked in list responses and audit entries.
- **Access control**: platform and team principals with Owner, Team Admin, Capability Manager, Application Manager, and Application Viewer roles, optionally scoped to a data plane and namespaces.
- **Delivery teams**: exclusive namespace allocation, asset counts, and one-time scoped automation credentials. Control Plane access remains disabled for delivery teams.
- **Audit trail**: provisioning, registration, deployment, resource, access, secret, and lifecycle operations with time, outcome, target, and detail.

### Review and export application inventory

In the deployment dialog, choose a profile, then a machine and namespace. MINA
lists eligible machines and prioritizes online machines with available slots and
lower reported CPU and RAM utilization. The list is advisory. The selected
machine is used for that deployment and the server enforces its worker-slot
capacity. Each deployed or running application reserves its configured slots.
In **Configure machine**, clear **Accept new deployments and starts** to keep
existing workloads running while pausing new work on that machine.

### Inspect and stop runtime workers

For local command-adapter deployments, see [Rolling deployment and worker recovery](DEPLOYMENT_RECOVERY.md) for the configuration controls, startup checks and runnable Studio sample.

Open **Runtime workers**, or use **View PIDs and threads** in a deployment's
**Overview**. Filter by deployment and sort by average CPU or resident memory.
Where available, per-worker **Thread IDs and CPU time** shows OS thread IDs
and their cumulative CPU time. Selecting a local deployment also shows child
PIDs and sums resident memory across the sampled worker tree. Agents report a
bounded thread list and the full thread count. Kubernetes reports replica health.

**Kill worker** force-stops the selected local worker after confirmation. The
server checks that the PID and launch identity still match the displayed worker.
For remote deployments with managed processes, **Kill deployment workers**
sends a deployment-level request to the agent. The Control Plane service PID and
individual runtime threads are displayed for inspection. Delivery-team
credentials can inspect only their own workers and Application Managers can
operate those workers.

In **Applications**, filter by environment, team, data plane, health, or
application name. Sort the matching inventory and choose 25, 50, or 100 rows
per page. **Export CSV** and **Export JSON** include all matching rows across
the pages. Reports contain inventory and health fields. Open a deployment
to review its detailed configuration or logs.

On the **Deployments** tab, enable **Live refresh** to update the inventory
every 20 seconds while the browser tab is visible. Live refresh leaves the
open inspector and unsaved configuration alone. Check the update time or
refresh status next to the tab controls. Use **Refresh** to reload the full
workspace or reconnect after an access change. **Select visible** selects
eligible applications on the current page. The bulk confirmation lists the
selected deployments before any request runs.

### Check a deployment and inspect its logs

In **Applications → Packages**, open **Deploy**, choose the environment,
data plane, namespace, and Integration Runtime, then select **Check readiness**.
It uses the deployment validation rules and reports missing secret names,
an offline target, or an existing deployment of the same package and environment.
The check receives only the names of populated secret fields. Deployment
continues when you select **Validate and deploy**, which validates the settings again.

In **Applications → Deployments**, open an application and choose **Logs**.
Search the loaded output or filter by runtime instance and log level. Choose
up to 2,000 recent lines per instance and use **Download matching logs** to
save the filtered output as plain text. Remote logs are limited to the
output reported by the agent.

### Runtime operations: failed jobs, intake, schedules, runbooks and capacity

Open **Run & deliver → Runtime operations**. It works for deployments that run a
Python archive (`application/main.py`) on the Control Plane host or on a Python
Data Plane agent. Delivery teams see and act on their own deployments only;
Application Viewers can only read. Every action requires a reason, and the
action is written to the audit trail and the hash-chained audit ledger.

- **Failed jobs.** The engine records each failed job. The record holds the fault (message, code, activity), the correlation id and the job input. Inputs of up to 256 KiB are kept, encrypted at rest. The agent uploads the records and then deletes them on the Data Plane. Filter by deployment, status, starter kind or text. **Dead letters only** lists open jobs from message consumers and listeners. Use **Replay** for one job, optionally with an edited JSON payload, or select up to 100 jobs and choose **Replay selected**. **Mark resolved** and **Discard** close jobs and delete their stored input. A job with a pending replay is skipped, so a double click cannot replay it twice. The Control Plane keeps up to 2,000 jobs per deployment for `MINA_ADMIN_FAILED_JOB_RETENTION_DAYS` (default 30).
- **Intake controls.** Set these per Starter Task:
  - **Pause intake**: no new jobs start, and running jobs finish.
  - **Maximum concurrent jobs** and **rate limit (jobs per minute)**, both per worker instance.
  - **Circuit breaker**: after *n* consecutive failures, intake stops for the cool-down, then one trial job runs. Jobs that were already running do not close the breaker or extend the cool-down. Removing the breaker lets work in again at once.

  Controls are versioned with optimistic concurrency, and **History** can roll
  back to any revision. Running workers re-read the controls within seconds;
  nothing restarts or redeploys. The page shows the change as **Applied** when
  the engine reports that revision. HTTP callers that are refused get `503`
  (paused or breaker open) or `429` (rate limit) with `Retry-After`. Consumers
  and timers wait instead. **Pause all intake** covers message and HTTP starters.
- **Schedules.** For each timer:
  - **Pause** or **Resume** it.
  - **Run now** runs it once on its Data Plane, even while it is paused.
  - See the next run, last job and next blackout.

  Blackout windows are either once (local time, at most 31 days) or weekly
  HH:MM–HH:MM UTC on chosen days, which may cross midnight. They apply to chosen
  timers, or to all timers when none are chosen. **Pause during maintenance**
  pauses the deployment's timers while a production maintenance window covers it.
- **Runbooks.** A runbook has operator steps and up to 10 safe actions:
  - **Pause intake** and **Resume intake**.
  - **Restart workers**, which is skipped during a change freeze.
  - **Replay recent failed jobs**, up to 50 from the last *n* minutes.

  Run a runbook manually, or use **Dry run** to see what would happen without
  changing anything. The Technology Team can link runbooks to alert rules and
  make them automatic. An automatic runbook runs once per firing incident, and
  is limited by a cool-down and by a maximum number of runs per hour. It acts
  with the permissions of the operator who saved it.
- **Capacity.** For each machine and deployment, over 15 minutes to 7 days:
  - job count, error rate, and job latency p50/p95/p99, measured per job (by correlation id) from activity timing;
  - a trend;
  - in-flight jobs, starters that are holding back, failed-job backlog, pending commands and open breakers.

  Host CPU, memory and disk are shown to the Technology Team only.
- **Command queue.** Replays and **Run now** become commands. The agent receives them on its next poll (`GET /api/data-planes/{id}/agent/ops/sync`) and runs each one at most once in a separate process, with the deployment's secrets and lookups. The failure-capture and intake-control hooks are switched off for these runs. A command that is not delivered expires (15 minutes by default, at most 24 hours). If a run's result is lost, for example because the agent restarted mid-job, the command is reported `UNKNOWN` and is never repeated. You can cancel a command that is still `QUEUED`.

Engine contract: the exported engine reads `MINA_CONTROL_FILE`, writes failed
jobs to `MINA_FAILED_JOBS_DIR` and reports live starter state to
`MINA_RUNTIME_STATUS_FILE`. `python -m application.main --replay-file job.json`
runs one job and prints its result as JSON. It exits with `0` when the job
completed and `4` when it failed. The Control Plane sets these variables for
host workers, and the Python agent sets them for its workers. Workers that were
started before an upgrade need one restart to pick them up. The interval of the
Control Plane sweep is `MINA_ADMIN_RUNTIME_OPS_INTERVAL_SECONDS` (default 5). The sweep expires
commands, runs host-worker commands, collects host failed jobs and status, and
fires automatic runbooks.

Limitations:
- Kubernetes deployments do not run runtime commands or intake controls yet. Their commands expire with a clear message.
- The standalone `scripts/linux/remote-data-plane-agent.py` supports replay, run now, the failed-job list, intake controls and the live state of the starters. It asks for new commands once per cycle (30 seconds by default, `heartbeat_seconds` in its INI file). After an update of the agent, restart each application once. Its data is in `runtime-ops` below the agent folder, readable only by the account of the agent.
- Limits apply per worker instance.
- Inputs larger than 256 KiB, or inputs that cannot be serialised, are recorded without the payload and cannot be replayed from the console.

### Security & access: service accounts, credentials, secrets, quotas

Open **Observe & govern → Security & access**. Technology Team operators see
every tab; delivery teams see **Secrets** and **Team quotas** for their own team.

- **Security posture** lists risky settings with what to do: missing or short admin key, encryption key kept in the data folder, sign-in throttle off, machines without agent keys, team tokens without expiry, credentials expiring within 14 days or idle, secrets due for rotation, audit-ledger integrity and plain HTTP from another host.
- **Service accounts** replace the admin key in CI/CD pipelines and scripts. Choose a team, scopes (`read`, `deploy`, `operate`, `secrets`, `approve`, `admin` — admin is Technology Team only), an expiry (default 90 days, at most 365) and optionally allowed networks (CIDR ranges, matched against the peer address). For environment limits write one line per environment, for example `test: deploy, operate` and `production:`; once any line exists, changes are allowed only in the listed environments with the listed scopes and every other environment is read only. Changes that belong to no environment (package upload and delete, package retention, integration libraries) use the account's scopes, so a CI account that uploads packages needs `deploy` there as well. The token (`mina-sa_…`) is shown once, stored as a hash and sent as `X-Control-Plane-Key`. **New token** replaces it at once; **Revoke** stops it. Refused requests return 403 and are audited as `service-account.denied`.
- **Credentials & lockouts** shows each credential (admin key, team tokens, service accounts, agent keys) with its last use, client address and request count, and revokes team tokens and service accounts. Addresses locked after repeated wrong credentials (`MINA_ADMIN_AUTH_FAILURE_LIMIT`) can be released.
- **Secrets** groups secret names across deployments. Values are never shown; equal fingerprints mean equal values. **Rotate** sets a new value in the selected deployments and can restart the running ones. Every change is kept as an encrypted version (10 by default); **Used by → History → Roll back** restores an earlier value. History starts with this release: the value in use at the first change is kept as version 1.
- **Team quotas** cap active deployments, worker instances and stored packages per team. Deploy, scale, revert, restore and upload requests over a limit get HTTP 409; lowering a limit never stops running work.
- **Settings & transfer** sets credential lifetimes, the idle threshold and the secret rotation policy, and exports or imports teams, principals, resources, quotas, governance settings and the audit-ledger policy as JSON. Exports never contain secret values, token hashes, agent keys or encryption keys, and credential-like resource fields are removed. Import shows a plan first; data planes and service accounts are listed for reference only.

Governance state is stored in `<data>/production/governance-*.json` and is part
of state backups.

### Change control: approvals, freeze calendar, release history and rollback

Open **Run & deliver → Change control**. Delivery teams see and change their own
deployments only; Application Viewers can only read.

- **Change requests.** **New change** bundles one action on one or more deployments of one team: start, stop, restart, redeploy the saved configuration, upgrade to a package version, roll back to a revision, or undeploy. Add a title, a change ticket, the risk, release notes and a rollback plan. **Dry run** checks every action without changing anything: deployment state, missing secrets, rollouts in progress, change freezes at the planned time and listener-port conflicts. You can also call `POST /api/change-control/plan` for a bulk dry run.
- **Four-eyes approval.** A change that touches a protected environment needs the policy's number of approvals (default 2) from different people: Technology Team operators or tokens with the **Release Approver** role in the owning team. The requester cannot approve their own change. A rejection needs a reason. Each decision is stored with who and when, and is written to the audit trail and the audit ledger. Other changes need no approval unless the policy sets one.
- **Scheduling.** Set **Run at** to run an approved change automatically at that time with the requester's permissions. A change freeze postpones it until the freeze ends, and it expires after **Not after**. You can also select **Execute now** at any time after approval. Actions run in order. Each action is checked again before it runs, and **Stop at the first failed action** skips the remaining actions. Results are kept for each action.
- **Freeze calendar** (Technology Team). Add weekly freezes in UTC, for example Friday 16:00 to 08:00 with **Until day** set to Monday for a whole weekend. Without an until day, a freeze ends the same or the next day; 00:00 to 00:00 is a whole day. You can also add a freeze between two dates of up to one year. Limit a freeze to environments, machines or both. Running rollouts pause while a freeze applies to them. During a freeze, deployment changes in scope get HTTP 423, the same response as a maintenance-window freeze. Stop and kill are still allowed. A Technology Team operator can override with the `X-MINA-Freeze-Override: <reason>` header or **Emergency execute** on a change. Every override is audited.
- **Policy** (Technology Team). Set the protected environments (default `production`, `prod`), the approvals they need, whether a ticket is required and an optional ticket pattern such as `CHG-[0-9]+`. You can also turn on **Refuse direct changes to protected environments**. Direct start, restart, configuration, version and rollout requests for those environments then get HTTP 428 and must go through a change request. New deployments are still created, stopped. Approved promotions and stop/kill are not blocked. A Technology Team operator can act in an emergency with the `X-MINA-Change-Override: <reason>` header, which is audited.
- **Release history.** Choose a deployment to see the versions it ran and every revision with the full state at that point. Compare any two revisions, or a revision with the current state. When the version differs, the comparison includes the package diff. **Roll back** opens a change request that restores that revision's package version and its configuration, and it follows the same approval rules.
- **Compare.** **Environment profiles** shows one package's properties for each environment side by side. It flags values that are missing, blank or different and types that do not match. It also lists the required and missing secrets of each deployment. **Package versions** compares tasks and activities, profile properties, required secrets, libraries, resources, schemas and code files. **Deployments** compares two deployments, for example test and production. Secret values are never returned. Only secret names and whether a value is set are shown.
- **Conflicts.** Lists ports that more than one deployment on the same machine uses. Ports are read from port-named profile properties such as `http.port` or `listenPort`. Kubernetes machines are skipped. The list also shows an application placed twice in the same environment on one machine.

State is stored in `<data>/production/change-*.json`. The scheduler runs every
`MINA_ADMIN_CHANGE_CONTROL_INTERVAL_SECONDS` (default 20) and follows
`MINA_ADMIN_PRODUCTION_LOOPS`.

### Insight hub: executions, logs, dashboards, topology, endpoints and reports

Open **Observe & govern → Insight hub**. Delivery teams see their own deployments only.
Executions, dashboards and reports need **Activity timing** on the deployment
(Applications → Manage); failed jobs captured by the Python engine show without it.

- **Executions.** Search every job across machines by correlation id (prefix), application, deployment, Task, status and time range. **Open** shows the activity timeline, the failed-job record (fault and replays) and the log lines that carry the correlation id. **Show redacted input** shows the captured input with credential-like keys masked (audited as `failed-job.view`). **Resubmit** queues a failed-job replay. **Business key** and **Business value** search the tracked fields that Tasks record (for example `orderNumber` = `SO-1001`): any case, `SO-10*` for a prefix, key or value alone. Masked fields match only the exact full value and show only the last 4 characters. Results and **Open** list the job's business keys; click a key to search for it. The API is `/api/insight/executions?key=&value=`. Business keys are kept with the activity timings (same Activity timing switch and `MINA_ADMIN_ACTIVITY_METRICS_RETENTION_DAYS` retention, at most 20 per job, values cut at 200 characters); failed-job records carry them without Activity timing. Older agents and Python engines that do not send business keys keep working.
- **Logs.** Search the local worker logs (latest 2 MB per instance) and the tails that agents send (latest 200 lines per instance) across all deployments. Filter by level, text, correlation id, Task and time. **Start live tail** refreshes every 5 seconds. **Download NDJSON / text** exports up to 10,000 lines (audited as `insight.logs.export`). Passwords, tokens, API keys, `Authorization` values and URL passwords are masked.
- **Dashboards.** Jobs, jobs per minute, error rate and p50/p95/p99 latency for 1 hour to 30 days, as a chart with a data table, per deployment, and per Task with **Focus**.
- **Topology.** Shows data planes, deployments with their starters and live intake status, and the external endpoints their connections use. It is read from the deployed package: resource descriptors or, for Python engine archives, the literal `SharedResource(...)` values in `application/project.py`. Package code is never run. `${property}` references are resolved from the environment profile. Only scheme, host and port are kept. Endpoints supplied as secrets show as *set at deploy time*.
- **Endpoints.** **Check** opens a TCP connection, plus a TLS handshake for TLS ports, from the Control Plane host and reports latency and certificate expiry. No credentials or data are sent. Link-local, multicast and reserved addresses, such as cloud metadata, are never contacted. Only the Technology Team can check loopback endpoints. An endpoint checked in the last 10 seconds is not contacted again. Checks are audited as `insight.endpoint.check`. Set `MINA_ADMIN_ENDPOINT_CHECK_INTERVAL_SECONDS` (minimum 60, default 0 = off) to check running deployments automatically. `MINA_ADMIN_ENDPOINT_CHECK_TIMEOUT_SECONDS` sets the timeout (default 3). The result shows what the Control Plane can reach. A Data Plane can reach different hosts.
- **Reports.** The usage and SLA report covers any range up to 92 days. It shows jobs, success rate, latency, jobs per hour, availability, open failed jobs and each SLO with its result. It can be viewed or downloaded as CSV (audited). **Scheduled reports** run daily or weekly at an hour (UTC) with the visibility of their creator. The latest 200 CSVs are kept under `<data>/production/insight/`. The Technology Team can also send a totals-only summary to notification channels.

API: `GET /api/insight/overview`, `/executions`, `/executions/{deploymentId}?correlationId=`,
`/logs`, `/logs/export`, `/dashboard`, `/topology`, `/endpoints`, `/reports/usage`, `/reports`,
`/reports/{id}/download`, `/report-schedules`; `POST /api/insight/endpoints/check`,
`/report-schedules`, `/report-schedules/{id}/run`; `PUT|DELETE /api/insight/report-schedules/{id}`.

## API management

**GOVERN → API management** manages the HTTP, REST and SOAP routes that running
deployments host. Delivery teams see and manage their own APIs, consumers and plans.
Viewers can only read.

- **API catalog.** Lists every route of a starter task's HTTP listener in an active deployment. Each entry shows the method, path, application, environment, team, protocol, listener authentication and status. It also shows each machine's URL with links to the listener's `/_mina/docs` and `/_mina/openapi.json`. You can search and filter, and download an OpenAPI outline per API or per deployment. Settings are kept per team, application, environment and route, so they carry over to new package versions.
- **Access.** *Open* (default) keeps the listener's own authentication only. *API key required* also asks for a consumer key in the `X-API-Key` header. A missing or invalid key gets 401, a key that is not allowed on the route gets 403, and more than one key gets 400. The header is removed before the task sees the request.
- **Consumers and keys.** Register the applications that call your APIs, then issue keys. A key carries a plan, optional environments and APIs, and an expiry (1–3650 days). The key is shown once, stored only as a SHA-256 hash and compared in constant time. It never appears in responses, audit entries, policy files, usage files or exports. Revoking a key or suspending its consumer stops the key on the workers.
- **Plans.** Set calls per minute and calls per UTC day per key. Each worker instance enforces an equal share. The daily count starts again when a worker restarts. A caller over a limit gets 429 with `Retry-After`, `RateLimit-Limit` and `RateLimit-Remaining`.
- **Lifecycle.** A *deprecated* API is still served and returns `Deprecation`, `Sunset` and `Link` (rel `deprecation` / `successor-version`) headers. A *retired* API returns 410 Gone. **Retire automatically at the sunset time** returns 410 from the sunset onwards without another change.
- **Usage analytics.** Shows calls, client and server errors, refused and throttled calls, and average and maximum latency per API and consumer. Choose a window of one hour to 30 days and download it as CSV. Workers report every 15 seconds. Agents upload on their next poll. Rows are kept for 35 days in `<data>/production/api-usage.sqlite3`. Usage is recorded only for deployments with API management settings, keys or analytics turned on. Kubernetes deployments enforce the policy but do not report usage.

How it reaches the listener: the Control Plane writes `api-policy.json`, which holds
routes, key hashes and limits only. Localhost workers find it under
`<data>/api-management/<deployment>/`. Agents receive it as `apiPolicy` in
their deployment record. Workers read it through `MINA_API_POLICY_FILE` and apply
changes within a second, without a restart. A deployment without settings or keys gets
no file, and the listener behaves exactly as before. An exported engine that runs outside
a managed Data Plane can enforce the same rules: download **Policy file** from the API
details and set `MINA_API_POLICY_FILE` to its path. An unreadable or invalid policy keeps
the last valid one. Without a valid policy, managed routes answer 503 instead of failing
open.

API: `GET /api/api-management/catalog`, `/catalog/{id}`, `/catalog/{id}/openapi`,
`/deployments/{id}/openapi`, `/deployments/{id}/policy`, `/plans`, `/consumers`, `/usage`,
`/usage.csv`; `PUT /api/api-management/apis/{id}/settings`, `/apis/{id}/lifecycle`;
`POST|PUT|DELETE` plans and consumers; `POST /consumers/{id}/keys`, `/consumers/{id}/suspend`,
`/consumers/{id}/activate`, `/keys/{id}/revoke`; `DELETE /keys/{id}`. Changes are audited as
`api.*`.

## Delivery: CI/CD releases, delivery metrics, runtime residue and package retention

**Run & deliver → Delivery** has five tabs. Delivery teams see their own releases, metrics,
findings and packages. Viewers can only read.

### Releases (CI/CD release API)

A release deploys one package version to one environment with one call, so a CI
pipeline (GitHub Actions, GitLab, Jenkins, Azure DevOps) needs only a service-account key
and `curl`. The Control Plane picks the safest path that already exists for the
environment:

| Mode | When | What happens |
|---|---|---|
| `promotion` | The environment is a stage of the promotion pipeline (**Rollouts & alerting → Promotions**). | A promotion request is created with the stage's approvals and checks (for example "this version runs HEALTHY in the previous stage"). After the approvals, the release executes it automatically: a staged rollout with health gates and automatic rollback. It waits while a change freeze is active. |
| `rollout` | No pipeline stage covers the environment and the application runs there. | The RUNNING deployments of the application are upgraded with a staged rollout (`strategy`, `bakeSeconds`, `healthTimeoutSeconds`, `autoRollback`, `gates`). |
| `create` | The application is not deployed in the environment yet and the request has `create`. | The deployment is created on `create.dataPlaneId`/`namespace` with `create.secrets`, started, and the release succeeds when it reports HEALTHY. Into a stage that needs approvals, only the Technology Team can do this first deployment. |
| `noop` | Every running deployment already runs the version. | Succeeds at once. |

Rules: change-freeze calendar entries and maintenance-window freezes refuse a release
with HTTP 423 (Technology Team operators can override with `X-MINA-Freeze-Override`,
which is audited). A protected environment with **enforce direct changes** refuses direct
`rollout`/`create` releases; add a pipeline stage with approvals for it. A repeated request
with the same `idempotencyKey` returns the release it already created (`"replayed": true`),
so retried CI steps are safe. Release records never contain secrets.

Recommended setup for DEV → QA → PRE → PROD:

1. **Rollouts & alerting → Promotions → Pipeline**: stages `dev` (0 approvals), `qa` (0–1), `pre` (1) and `prod` (2, canary with approval between waves), each bound to the package environment of the same name.
2. Deploy the application once per environment (Applications, or a `create` release by the Technology Team), with its secrets.
3. **Security & access → Service accounts**: create one account per pipeline with scopes `read, deploy` and environment scopes, for example `{"dev":["deploy"],"qa":["deploy"],"pre":["deploy"],"prod":["deploy"]}`. Releases need `deploy` in the target environment, plus `secrets` when `create.secrets` is sent. Uploading a package is not tied to an environment, so it needs `deploy` in the account's scopes; without it, step 1 below is refused with HTTP 403. That scope does not widen deployments: once environment lines exist, deployments and releases follow them only. Approvals need the `approve` scope (or an operator).
4. In the pipeline:

```bash
# 1) upload the package built by the pipeline (deploy scope). A stored version is immutable: promoting the
#    same archive again (DEV -> QA) or re-running the job answers 409; then reuse the stored package when
#    GET /api/packages/<artifact>/<version> reports the same sha256 (CICD/control-plane/deploy-control-plane.sh does this)
curl -sf -X POST "$MINA_CP_URL/api/packages" -H "X-Control-Plane-Key: $MINA_CP_TOKEN" \
     -F "file=@dist/orders-1.4.0.mpkg"
# 2) ask for a release (use the CI run id as the idempotency key)
curl -sf -X POST "$MINA_CP_URL/api/releases" -H "X-Control-Plane-Key: $MINA_CP_TOKEN" \
     -H "content-type: application/json" -d '{
       "packageId": "orders:1.4.0", "environment": "qa", "idempotencyKey": "run-8812-qa",
       "source": {"repository": "org/orders", "commit": "3f2c1e9", "committedAt": "2026-12-20T10:15:00Z",
                  "runUrl": "https://github.com/org/orders/actions/runs/8812"}}'
# 3) poll until ci.done; each call waits up to 120 s; fail the job unless ci.success
curl -sf "$MINA_CP_URL/api/releases/<id>?waitSeconds=120" -H "X-Control-Plane-Key: $MINA_CP_TOKEN"
```

The response carries `status` (`PENDING_APPROVAL`, `IN_PROGRESS`, `SUCCEEDED`, `FAILED`,
`REJECTED`, `CANCELLED`), `message`, `events`, `promotionId`, `rolloutId` and
`ci: {"done", "success", "exitCode"}` (`exitCode` 0 = succeeded, 1 = failed/rejected/cancelled,
`null` = still running). `POST /api/releases/plan` (read scope) is a dry run that returns
the mode, targets, checks, active freeze and any problem without changing anything.
`POST /api/releases/{id}/cancel` withdraws a pending promotion or aborts the rollout
(`{"rollback": true}` by default). Releases advance on the production runner
(every 2 s) and whenever they are read. Audit actions: `release.*`.

### Delivery metrics (DORA)

Deployment frequency, lead time for changes, change failure rate and time to restore,
per environment, for 7–180 days, with a weekly chart and the recent changes. Version
changes come from the deployment revision history (first deployments, upgrades,
promotions, rollouts). Lead time runs from the release's `source.committedAt` when CI
supplied it, otherwise from the package upload. A change failed when it was reverted, a
later change went back to the previous version, or its rollout failed or rolled back;
time to restore is the time to that rollback. Each metric is rated Elite / High / Medium
/ Low with the DORA thresholds. Alert-incident resolution times are shown alongside.
Rollback detection is a heuristic over the newest 10,000 revisions.

### Runtime residue (workers left after stop or undeploy)

When a Data Plane keeps reporting running workers after an application was stopped or
undeployed, the Control Plane ignores the report so it cannot undo the stop. Those reports
are now kept (in memory) and listed after `MINA_ADMIN_RESIDUE_GRACE_SECONDS` (120 s):

| Finding | Meaning | Action |
|---|---|---|
| `stop-not-applied` (critical) | STOPPED/UNDEPLOYED, but the agent still reports running workers (a hung thread that ignores the drain signal, a lost process). | **Force stop**: the agent kills the process tree on its next poll. |
| `local-workers-alive` (critical) | A localhost deployment is not RUNNING but a worker process is alive. | **Force stop** kills it now. |
| `previous-generation` | A restarted or upgraded deployment's agent still reports old-generation workers. | **Restart** (refused during a change freeze). |
| `unknown-deployment` | An agent reports workers of a deployment the Control Plane no longer has. Agents stop unlisted workers themselves; if this persists, update or restart the agent. | **Dismiss**. |
| `stop-unconfirmed` | A remote stop was requested 5+ minutes ago and the machine has not confirmed it (often OFFLINE). | **Force stop** (applied when the agent returns). |
| `stale-instance-records` (info) | A stopped deployment still lists RUNNING worker records with no live process. | **Clear records**. |

Create an alert rule with the metric `runtime-residue` (**Rollouts & alerting → Alerts**) to
be notified. Actions are audited as `runtime-residue.*`. This complements the agents'
own clean-up (the Data Plane agents stop workers left by an earlier agent process); it shows
what that clean-up did not catch.

### Package retention

CI uploads a package per build, so old versions pile up in `<data>/packages`. The policy
(Technology Team) keeps the newest *N* versions per team and application (default 5) and
everything younger than *D* days (default 14). It never removes a version that a
deployment uses (and, by default, one an undeployed deployment references), the previous
version of a running deployment (its revert target), the target or previous version of an
active or 30-day-recent rollout, a version in an open promotion or release, or a pinned
version (`<teamId>/<artifact>:<version>`). **Dry run** lists what would go; **Delete
removable versions** uses the normal package delete (audited as `package.delete`, plus a
`package-retention.apply` summary). Schedule it from CI or cron with
`POST /api/delivery/package-retention/apply {"dryRun": false}` (deploy scope).

### CI & monitoring (Prometheus)

`GET /api/metrics/prometheus` returns the Prometheus text format: deployments by state,
per-deployment running/healthy/instances, rollouts, promotions and releases by status,
runtime-residue findings and, for the Technology Team, machine online/free slots, firing
alerts by severity, tracked-credential expiry and API request counters. No secret is
exported. Scrape it with a read-only service account:

```yaml
scrape_configs:
  - job_name: mina-control-plane
    metrics_path: /api/metrics/prometheus
    scheme: https
    static_configs: [{targets: ["control-plane.example:8443"]}]
    http_headers:            # Prometheus 2.55+ / 3.x
      X-Control-Plane-Key: {secrets: ["<read-only service account token>"]}
```

API: `POST /api/releases`, `POST /api/releases/plan`, `GET /api/releases?status=&environment=&packageId=`,
`GET /api/releases/{id}?waitSeconds=`, `POST /api/releases/{id}/cancel`;
`GET /api/delivery/overview`, `GET /api/delivery/metrics?days=&environment=&teamId=&application=`;
`GET /api/delivery/runtime-residue`, `POST /api/delivery/runtime-residue/{deploymentId}/{force-stop|clear|dismiss|restart}`;
`GET|PUT /api/delivery/package-retention`, `POST /api/delivery/package-retention/apply`;
`GET /api/metrics/prometheus`.

## Reliability: health scorecards, change impact, on-call and status pages

**Run & deliver → Reliability** has four tabs. Delivery teams see their own deployments and
pages; viewers can only read. All scheduled work (scorecard history, on-call escalation,
status-page uptime) runs on the production runner's tick, so it stops with the Control
Plane and with `MINA_ADMIN_PRODUCTION_LOOPS=0`; there are no extra threads.
`POST /api/reliability/tick` (Technology Team) runs it immediately.

### Health scorecards

One score per running (or FAILED) deployment, 100 = nothing to fix, graded A (≥ 90), B
(≥ 75), C (≥ 60), D (≥ 40) and F. Each finding shows its penalty and where to fix it:

| Area | Penalty |
|---|---|
| Runtime | FAILED −40; UNHEALTHY/UNRESPONSIVE −35; STALE −25; DEGRADED −15 |
| Alerts | per firing incident: critical −20, warning −10, info −3 (max −40) |
| SLO | BREACHED −20 each (max −30); error budget below 25 % −8 each (max −16) |
| Failed jobs | open (waiting for replay or closure): 1+ −5, 10+ −10, 100+ −15 |
| Runtime residue | −10 |
| Drift | −5 per finding (max −15) |
| Certificates & secrets | tracked item of the deployment: expired −20, expiring −5 |
| Endpoints | unreachable −15 each (max −30); TLS problem −5 each (max −10); server certificate < 14 days −5 |
| Errors | last-hour activity error rate (20+ events) above 5 % −10, above 20 % −20 |

Stopped deployments are not scored. The lowest and the latest score per day are kept for
`MINA_ADMIN_SCORECARD_HISTORY_DAYS` (30) days, recorded at most hourly.

### Dependency map and change impact

The dependency map lists the external endpoints (databases, brokers, HTTP services, file
servers) found in the deployed packages' shared resources (scheme, host and port only,
never credentials), with every deployment that uses them and the last endpoint-check
status. **Shared endpoints only** shows the ones used by two or more deployments: when such
an endpoint is down, all of them break.

**Analyse** (or `POST /api/reliability/impact`, read scope for service accounts) answers
"what is affected?" before you deploy, stop or undeploy a deployment, release a new
version (`packageId` + `environment`), lose an endpoint (`endpointId`) or take a machine
down (`dataPlaneId`, Technology Team). It lists the affected deployments, the endpoints
they share with other applications, the other running deployments on the same machine,
attached SLOs and their budget, firing alerts, status-page components, API consumers with
active keys, active freezes and maintenance windows, and who would be paged, with a risk of
LOW, MEDIUM or HIGH and the reasons. A CI pipeline can call it before
`POST /api/releases` and stop on `"risk": "HIGH"`. Delivery teams see other teams'
deployments as counts only, never by name.

### On-call schedules and escalation (Technology Team)

A **schedule** rotates its members through fixed shifts (`shiftHours`, e.g. 168 weekly or
24 daily) starting at `startsAt`; **overrides** replace the rotation for a time range
(holidays, swaps). Each member is paged through a notification channel (Production
runtime → Notification channels: e-mail, Slack, Teams or a webhook such as a paging
service). Delivery teams see who is on call in their own and in Technology Team
schedules, and an Application Manager can **Page now** for their team's schedule.

An **escalation policy** matches firing alert incidents by severity, environment, team and
alert rule (lowest `priority` first). Level *n* pages its targets (the person on call in a
schedule, or a channel) `afterMinutes` after the incident started firing; levels stop as
soon as someone acknowledges the incident (**Rollouts & alerting → Alerts → Acknowledge**)
or it resolves. `repeatLastLevelMinutes` repeats the last level (at most 20 times). Pages
reach the person's channel even when that channel's event or minimum-severity filter
would skip alerts, but never a disabled channel. Maintenance windows that suppress alerts
suppress pages (recorded as suppressed). Escalation is checked every
`MINA_ADMIN_ONCALL_INTERVAL_SECONDS` (15). **Test routing** is a dry run. Audit actions:
`oncall.*`.

### Status pages

A status page shows the components of one environment (a component = one or more
applications by name, application id or package artifact; leave components blank for one
per application) for business users. Status is derived from the deployments: RUNNING and
healthy = operational, DEGRADED = degraded, stopped/failed/unhealthy = outage (partial when
only some of the component's deployments are down), and under maintenance when an active
maintenance window covers the deployment. **Post notice** announces an incident or
maintenance (impact minor/major/critical/maintenance raises the affected components) and
**Add update** records each step until it is resolved or completed. Uptime is sampled every
`MINA_ADMIN_STATUS_PAGE_SAMPLE_SECONDS` (60) and kept for 90 days. Application Managers
create pages for their own team's applications; the Technology Team for any.

**Share link** creates a read-only link, `https://<control-plane>/status/<token>` (HTML) and
`/status/<token>/json`, that opens without a Control Plane credential. It shows the page
name, environment, component names, status, 90-day uptime and notices only: never
deployment ids, machines, teams, hosts or error messages. Only a hash of the token is
stored; the link is shown once. **Rotate link** replaces it and **Revoke link** disables it
(audited as `status-page.share`/`status-page.unshare`). The responses send
`Content-Security-Policy: default-src 'none'`, `Referrer-Policy: no-referrer` and
`X-Robots-Tag: noindex`. To expose only the status links to the internet, forward
`/status/` alone at the reverse proxy. `MINA_ADMIN_STATUS_PAGES_PUBLIC=0` turns every
shared link off.

API: `GET /api/reliability/overview`; `GET /api/reliability/scorecards?environment=&teamId=&grade=`,
`GET /api/reliability/scorecards/{deploymentId}`; `GET /api/reliability/dependencies?environment=&sharedOnly=`,
`POST /api/reliability/impact`; `GET /api/reliability/oncall`, `POST /api/reliability/oncall/schedules`,
`PUT|DELETE /api/reliability/oncall/schedules/{id}`, `GET /api/reliability/oncall/schedules/{id}/timeline?days=`,
`POST /api/reliability/oncall/schedules/{id}/page`, `POST /api/reliability/oncall/policies`,
`PUT|DELETE /api/reliability/oncall/policies/{id}`, `POST /api/reliability/oncall/route`,
`GET /api/reliability/oncall/pages?incidentId=`, `POST /api/reliability/oncall/escalate`;
`GET|POST /api/reliability/status-pages`, `GET|PUT|DELETE /api/reliability/status-pages/{id}`,
`POST|DELETE /api/reliability/status-pages/{id}/public-link`, `POST /api/reliability/status-pages/{id}/notices`,
`POST /api/reliability/status-pages/{id}/notices/{noticeId}/updates`; `POST /api/reliability/tick`;
public `GET /status/{token}`, `GET /status/{token}/json`.

## REST API summary

- `GET /api/health`, `/api/control-plane/overview`, `/api/monitoring`, `/api/observability`, `/api/audit`
- `POST /api/deployments/preflight` checks deployment settings. Supply `configuredSecretNames` to indicate which fields are populated.
- `GET|POST /api/data-planes`; `GET|DELETE /api/data-planes/{id}`; `POST /api/data-planes/{id}/heartbeat`
- `GET|POST /api/capabilities`; `DELETE /api/capabilities/{id}`
- `GET|POST /api/resources`; `DELETE /api/resources/{id}`
- `GET|POST /api/access/principals`
- `GET|POST /api/teams`; `PUT|DELETE /api/teams/{id}`
- `GET|POST /api/teams/{id}/tokens`; `DELETE /api/teams/{id}/tokens/{tokenId}`
- `GET /api/deployment-targets` returns the namespaces and runtime capabilities visible to the access key.
- `GET /api/session`
- `GET /api/applications`
- `GET|POST /api/packages`; `GET|DELETE /api/packages/{artifact}/{version}`
- `GET /api/packages/{artifact}/{version}/tasks`
- `GET|PUT /api/packages/{artifact}/{version}/environments/{environment}`
- `GET|POST /api/deployments`; `GET /api/deployments/{id}`
- `PUT /api/deployments/{id}/configuration`, `GET /api/deployments/{id}/health?history=true`, and `GET /api/deployment-health?teamId=<team-id>`
- `POST /api/deployments/{id}/starters/{taskId}/{start|stop}`
- `PUT /api/deployments/{id}/secrets`
- `POST /api/deployments/{id}/{start|stop|restart|kill|undeploy}`
- `GET /api/operator/runtime-workers?deploymentId=<id>`
- `POST /api/deployments/{id}/instances/{instanceId}/kill?expectedPid=<pid>&expectedStart=<startedAt>`
- `POST /api/data-planes` and `POST /api/data-planes/{id}/agent-key` issue scoped agent credentials to Technology Team operators.
- `GET /api/deployments/{id}/logs`
- `GET|PUT /api/deployments/{id}/activity-metrics`. Use `start=YYYY-MM-DD`, `end=YYYY-MM-DD`, and `format=csv` for an invocation export. Omit both dates for all history.
- `GET /api/revisions/{package|deployment}/{id}`
- Runtime operations (`/api/runtime-ops`): `GET /overview`; `GET /failed-jobs?deploymentId=&status=&kind=&deadLetter=&q=&offset=&limit=`, `GET /failed-jobs/{deploymentId}/{jobId}` (decrypted input, audited), `POST /failed-jobs/replay`, `POST /failed-jobs/close`; `GET /intake`, `GET /intake/{deploymentId}`, `PUT /intake/{deploymentId}/{taskId}`, `POST /intake/{deploymentId}/{pause-all|resume-all|rollback}`; `GET /schedules`, `GET /schedules/{deploymentId}`, `POST /schedules/{deploymentId}/{taskId}/{pause|resume|run-now}`, `PUT /schedules/{deploymentId}/settings`, `POST /schedules/{deploymentId}/blackouts`, `DELETE /schedules/{deploymentId}/blackouts/{id}`; `GET|POST /runbooks`, `PUT|DELETE /runbooks/{id}`, `POST /runbooks/{id}/run`, `GET /runbook-runs`; `GET /capacity?window=15m|1h|6h|24h|7d`; `GET /commands`, `POST /commands/{id}/cancel`; `POST /tick` (Technology Team)
- Security & access (`/api/governance`): `GET|POST /service-accounts`, `PUT|DELETE /service-accounts/{id}`, `POST /service-accounts/{id}/{rotate|revoke}`; `GET /credentials`, `POST /credentials/revoke`, `DELETE /lockouts?address=`; `GET /secrets`, `GET /secrets/{deploymentId}/{key}/versions`, `POST /secrets/rotate`, `POST /secrets/{deploymentId}/{key}/rollback`; `GET /quotas`, `PUT /quotas/{teamId}`; `GET /posture`; `GET|PUT /settings`; `GET /config/export`, `POST /config/import` (`{"document": …, "dryRun": true}`)
- Change control (`/api/change-control`): `GET /overview`; `GET|PUT /policy`; `GET|POST /freeze-calendar`, `PUT|DELETE /freeze-calendar/{id}`, `GET /freeze-calendar/upcoming?days=`, `GET /freeze-calendar/check?deploymentId=&at=`; `POST /plan` (dry run); `GET|POST /requests`, `GET /requests/{id}`, `GET /requests/{id}/plan`, `POST /requests/{id}/{approve|reject|cancel|execute}` (`execute` accepts `{"emergency": true, "emergencyReason": …}` for Technology Team operators); `GET /releases/{deploymentId}`; `GET /diff/revisions/{deploymentId}?from=&to=current`; `GET /diff/packages?from=&to=&teamId=`; `GET /compare/environments?packageId=&environments=`; `GET /compare/deployments?left=&right=`; `GET /conflicts?dataPlaneId=`; `POST /tick` (Technology Team)
- Delivery: `POST /api/releases`, `POST /api/releases/plan`, `GET /api/releases`, `GET /api/releases/{id}?waitSeconds=`, `POST /api/releases/{id}/cancel`; `GET /api/delivery/overview`, `/api/delivery/metrics`, `/api/delivery/runtime-residue`, `POST /api/delivery/runtime-residue/{deploymentId}/{force-stop|clear|dismiss|restart}`; `GET|PUT /api/delivery/package-retention`, `POST /api/delivery/package-retention/apply`; `GET /api/metrics/prometheus`
- Reliability (`/api/reliability`): `GET /overview`; `GET /scorecards`, `GET /scorecards/{deploymentId}`; `GET /dependencies`, `POST /impact`; `GET /oncall`, `POST /oncall/schedules`, `PUT|DELETE /oncall/schedules/{id}`, `GET /oncall/schedules/{id}/timeline`, `POST /oncall/schedules/{id}/page`, `POST /oncall/policies`, `PUT|DELETE /oncall/policies/{id}`, `POST /oncall/route`, `GET /oncall/pages`, `POST /oncall/escalate`; `GET|POST /status-pages`, `GET|PUT|DELETE /status-pages/{id}`, `POST|DELETE /status-pages/{id}/public-link`, `POST /status-pages/{id}/notices`, `POST /status-pages/{id}/notices/{noticeId}/updates`; `POST /tick`. Shared status links: `GET /status/{token}` and `/status/{token}/json` (no credential)

## Security, recovery, and troubleshooting

- Put Control Plane behind TLS/reverse proxy and set an API key. Restrict the data directory to the service identity.
- Permission enforcement is performed on every backend API call. UI filtering is informational and is not the security boundary.
- Back up the entire data directory together with the external `MINA_ADMIN_SECRET_KEY`. Losing or changing the key makes stored secrets unreadable.
- Rotate a secret from **Security & access → Secrets** (optionally restarting running deployments) or with the secret API, then restart. The API returns secret names/configuration state only; earlier values can be rolled back.
- A `FAILED` deployment preserves its error and logs. Correct the adapter or configuration and select **Restart**.
- `No runtime adapter is configured` means package validation and deployment creation are working, but `MINA_ADMIN_RUNTIME_COMMAND` has not been supplied.
- Control Plane PID reconciliation detects local processes that exited unexpectedly. Data-plane registration and heartbeat APIs provide the management-plane inventory. Remote command execution still requires a trusted data-plane agent/tunnel; this repository does not silently execute remote commands or claim a remote application is running without that adapter.

## Application operations


Open **Applications** to manage deployments or uploaded packages. Existing configuration, starter controls, logs, revision history, and health information remain available through **Manage** on an application card.

## Views and finding applications

- **Cards** shows application identity, environment, owning team, instance state, and reported health.
- **Compact** provides denser application cards.
- **Status board** groups deployments by lifecycle state. It is not a drag-to-deploy board: state changes require explicit lifecycle actions.
- Combine search, lifecycle state, data plane, environment, team, and health filters. **Needs attention** includes failed deployments and unhealthy, unresponsive, degraded, or stale health reports.
- Star applications and enable **Favorites** to focus on them. Favorites and view preferences are stored locally in this browser, not shared with other operators.
- **Ctrl+K** (Command+K on macOS) opens application search, unless a dialog is open.

## Bulk lifecycle operations

Select individual deployments or **Select visible**, then choose **Start**, **Stop**, or **Restart**. Only eligible selected deployments are included in the confirmation dialog. Review the names, environments, and teams before confirming. Stop/restart may interrupt processing.

The client re-fetches each deployment before sending its operation, executes requests sequentially, and reports accepted, skipped, or failed results separately. A failure does not prevent later targets from being attempted. Accepted requests are not proof of healthy execution; inspect updated deployment status and health. Closing the result dialog does not cancel requests already sent. Changing filters clears hidden selections. There is deliberately no bulk delete.

UI eligibility follows the Technology Team/Application Manager model. Every request still uses the existing authenticated API and server-side authorization; client-side controls do not grant permissions.

## Themes

Use **Theme** in the top header: **Ocean dark**, **Slate dark**, **Light**, or **System**. System follows the operating system preference. The choice persists locally per browser origin and applies to navigation, forms, dialogs, application views, and telemetry surfaces. Windows desktop and browser clients use the same served UI; their local preferences may differ.

## Updating an installation

Deploy the updated `administrator/web` assets together, including `index.html`, `operations-workspace.js`, and `operations-workspace.css`. Refresh the browser or reload the Windows Control Plane client. No database migration is required. Do not replace your existing administrator data directory, environment settings, or credentials.

## Application inspector and operations


The Control Plane home page summarizes running applications, data-plane
connectivity, unhealthy/stopped deployments, and recent operations. The
**Applications** workspace lets an operator search and filter deployments and
packages, then inspect an application without leaving the list.

The application inspector exposes lifecycle actions, health and instances,
environment/instance/health-check configuration, write-only secret updates,
Starter Task controls, runtime logs, revision history and revert, configuration
comparison, backup, and restore. Existing package upload, archive inspection,
and deployment flows remain available.

The **Telemetry** page shows CPU, memory, and disk readings reported by agents,
with bounded trends (up to 720 samples per data plane, sampled no more than
once every 15 seconds). It also shows task outcomes and recent Control Plane
request errors. Blank readings mean the agent has not reported that metric;
they are not treated as zero.

Operators can create or delete alert rules for offline data planes, failed
deployments, unhealthy applications, and CPU/memory/disk thresholds. Resource
rules report `NO_DATA` when a host has not sent the selected metric. Rules are
evaluated in the Control Plane UI/API; external notification delivery is not
implemented by these rules.

Python data-plane agents install `psutil` to report host CPU, memory, and disk.
If `psutil` is unavailable, the agent still reports disk space and its local
process count. A remote on-premises Python agent forwards a bounded tail of
each instance log. Kubernetes pod-log forwarding is not yet implemented;
local deployments are read from the Control Plane host.

## Optional Windows client


The Linux Control Plane remains the server. The existing browser UI remains
available at the same HTTPS address. This client adds a Windows application;
it does not install Python, start a local Control Plane or change server permissions.

## Build on Windows

From `frontend`, run `npm ci` if dependencies are not installed, then:

```powershell
npm run control-plane:installer
# Or an unpacked build:
npm run control-plane:unpacked
# Override the version without editing application code:
powershell -File ../scripts/build-control-plane-desktop.ps1 -Version 1.2.0
```

Installer: `frontend/release-control-plane/MINAControlPlane-<version>-Setup.exe`.
Unpacked executable: `frontend/release-control-plane/win-unpacked/MINA Control Plane.exe`.
These are separate from the Studio installer and Administrator server archive.
Release signing requires your organization's Windows code-signing configuration;
unsigned development installers may trigger Windows SmartScreen warnings.

## Connect

1. Update the Linux server's `administrator/web/admin.js` from this version (or redeploy the updated Control Plane). Sign-in and rename dialogs now support both browsers and Electron. Older servers using `window.prompt` are incompatible.
2. Expose the existing Control Plane through HTTPS with a certificate trusted by Windows. A reverse proxy can terminate TLS and forward to the existing service. Serve at the origin root, e.g. `https://mina.company.com`, not `/control-plane`. Enable authentication and preserve existing API routes, uploads and downloads.
3. Install and launch **MINA Control Plane** on Windows, enter that HTTPS address, then enter your existing Control Plane credential when requested.
4. Use **Connection → Reload / reconnect** after a connection failure, or **Sign out / change server** to end the local session. Closing the app does not stop remote applications or cancel operations already accepted by the server.

## Security and limitations

Only the server address is stored in `%APPDATA%/MINAControlPlaneDesktop/server.json`.
Remote browsing uses an isolated, non-persistent session. Its cookies, credentials
and local storage are not persisted across app restarts; changing server creates a
new session. Browser credential storage behavior is unchanged. Local sign-out does
not revoke a server-issued credential; revoke credentials through server administration.

Remote pages have no Node.js or desktop IPC access. Sandboxing, context isolation,
certificate validation and web security are enabled. HTTP and invalid certificates
are rejected; there is no bypass switch. Cross-origin navigation, pop-ups and device
permissions are blocked. External identity-provider redirects and cross-origin CDNs
are not supported by this initial client. Existing same-origin Control Plane
credential authentication, uploads, exports and management APIs remain available.

Network outages interrupt the desktop view, not deployed workloads. Reload when
connectivity returns. This is an online client, not an offline administration replica.

## Development and tests

`npm run control-plane:desktop` launches from source. `npm run control-plane:test`
checks URL policy, isolation settings, independent packaging and dialog compatibility.
The entry point is `frontend/control-plane-desktop/main.cjs`; the connection screen
is `connect.html`, `connect.js` and `connect.css`. Remote content has no preload.
The local screen's narrow IPC bridge is validated against its exact sender/frame.
Follow release qualification with a real HTTPS Linux server: sign-in, team isolation,
package upload/download, start/stop, network interruption, reconnect and local sign-out.
