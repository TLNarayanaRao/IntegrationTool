# MINA build and distribution

## Product outputs

MINA has three independently distributable components:

1. **Studio** — an Electron desktop IDE for Windows. It embeds the React designer and a packaged Python sidecar.
2. **Control Plane** — a Linux or Windows management plane for data planes, capabilities, applications, resources, access, observability, and package deployment.
3. **Runtime package** — an archive produced by Studio for an on-premises or Kubernetes data plane: `.mpkg`, `.zip`, `.tar.gz` or `.ear` with the project definition, or `.pympkg`, an Engine Python application that also carries the engine.

## Windows installation progress

Studio's assisted Windows installer shows the active step above a live checklist. It prepares and unpacks the package, installs the Studio application, installs the local runtime, installs the background worker, and registers the application and shortcuts. A checkbox is marked after its step succeeds. The Studio build command enables these stages when it packages the installer. Control Plane uses a single application payload and displays a shorter checklist.

## Build Studio on Windows

Prerequisites:

- Windows 10 or Windows 11 x64
- Node.js satisfying Vite's requirement (`20.19+` or `22.12+`)
- Python 3.11 x64 available through the `py` launcher
- Internet access on the build machine for the first dependency installation

Run from a normal PowerShell or Command Prompt. PowerShell is used internally by the npm build script, but installed Studio users do not need PowerShell, Node.js, or Python.

```powershell
cd C:\src\mina\frontend   # your MINA checkout
npm ci
npm run desktop:installer -- -Version 2.4.0
```

Output:

```text
frontend\release\MINAStudio-2.4.0-Setup.exe
```

`-Version` is injected into Electron Builder at build time; `package.json` is not edited. It must be a semantic version. CI can set `$env:MINA_VERSION = '2.4.0'` and run `npm run desktop:installer` without passing the argument. When neither is supplied, the version in `frontend/package.json` is used as the fallback.

The installer is machine-wide. An administrator installs it once, then each user opens MINA Studio from their own Windows session. Setup serializes installation across sessions and asks the administrator to close Studio before replacing the shared copy. For 50 or more concurrent users, follow [Shared Windows host rollout](STUDIO_MULTIUSER_WINDOWS.md).

### macOS and Linux Studio builds

Studio also packages for macOS (`.dmg`, `.zip`) and Linux (`.AppImage`, `.deb`, `.rpm`). Build each on its own system: a Mac for macOS (once per architecture, Apple silicon and Intel), Linux for Linux.

```bash
scripts/build-studio.sh mac   --version 2.4.0
scripts/build-studio.sh linux --version 2.4.0
```

Prerequisites: Node.js 22 with npm 10+, Python 3.11, a complete OpenJDK 17+ (`MINA_JAVA_HOME`), cmake, a C compiler, OpenSSL headers and unixODBC.

- Ubuntu/Debian: `sudo apt install cmake build-essential libssl-dev unixodbc-dev rpm`
- macOS: `brew install cmake openssl@3 unixodbc`

Output goes to `frontend/release/`. The `.deb` and `.rpm` packages must name a project homepage: set `MINA_HOMEPAGE` to your organization's URL, otherwise only the AppImage is built. The script runs the same npm audit, docs check, Java bridge, Python runtime, compliance and smoke-test steps as the Windows build.

**macOS signing.** Set `CSC_LINK` and `CSC_KEY_PASSWORD` (Developer ID Application certificate), and for notarization `APPLE_ID`, `APPLE_APP_SPECIFIC_PASSWORD` and `APPLE_TEAM_ID`. Without them, set `CSC_IDENTITY_AUTO_DISCOVERY=false` for an unsigned test build; Gatekeeper blocks unsigned apps on other Macs.

**Choosing transports on macOS and Linux.** These packages can't show a setup page, so every transport is installed. Each user chooses the transports shown in the palette from **Help → Transports and Connectors**; the choice is saved in their Studio data folder. An administrator can set it for all users of a machine by writing `/etc/mina-studio/palette-groups.json`, for example `{"version":1,"installed":["SAP ECC","AMQP","Cloud and Events","Trading Partners"]}`. Studio then hides the Transports dialog. The client libraries are not removed on these systems: the macOS app is signed and the AppImage is read-only.

**GitHub.** The `MINA Studio desktop build` workflow (`.github/workflows/studio-desktop-build.yml`) builds Windows, macOS (arm64 and x64) and Linux in one run. Start it by hand or push a `studio-v*` tag; add the macOS signing secrets listed in the workflow to get signed, notarized builds.

**Limits.** AMQP 1.0 on macOS and Linux needs `python-qpid-proton` built from source (`backend/requirements-desktop-posix.txt`). The IBM Db2 driver's macOS arm64 support depends on the `ibm-db` release; check it on a Mac before shipping.

### npm dependency audit

`npm ci` must report `found 0 vulnerabilities`. The Studio and Control Plane installer builds run `npm run audit:deps` first and stop on any advisory, of any severity, including build-only tools such as electron-builder. The GitHub workflow `Frontend dependency audit` runs the same check on pull requests and pushes that change `frontend/package.json` or `package-lock.json`, and daily.

When it fails:

1. Run `npm audit` in `frontend` and find the package that has the advisory (`via`).
2. Prefer upgrading the direct dependency to a release that already uses the fixed version.
3. If none exists, pin the fixed version in the `overrides` block of `frontend/package.json`. For example, `"plist": "^5.2.2"` fixes GHSA-rwwr-mcmf-whxp in electron-builder's macOS tooling. Run `npm install`, then check that the parent package still loads and that the installer build passes.
4. Never run `npm audit fix --force`: it can downgrade or replace build tools without warning.

Commit `package.json` and `package-lock.json` together, then confirm `npm ci` reports 0 vulnerabilities.

### Choosing transports during setup

After the install folder, setup shows **Transports and connectors**: one checkbox per transport palette group. All are selected on a first install.

| Checkbox | Palette group | Also left out when cleared |
|---|---|---|
| FTP, SFTP | FTP, SFTP | |
| TIBCO EMS, JMS, JBoss MQ (WildFly, EAP), SAP (IDoc, RFC/BAPI) | EMS, JMS, JBoss MQ, SAP ECC | Java runtime, when JDBC is also cleared |
| Kafka | Kafka | Kafka client library |
| Google Cloud Pub/Sub | GCP Pub/Sub | |
| JDBC databases | JDBC | Oracle and DB2 drivers; Java runtime, when EMS, JMS, JBoss MQ and SAP are also cleared |
| Snowflake | Snowflake | Snowflake connector; AWS SDK, when AWS is also cleared |
| AMQP (RabbitMQ, Service Bus) | AMQP | |
| EDI and AS2 (Trading Partners) | Trading Partners | |
| AWS (S3, SQS) and CDC | Cloud and Events | AWS SDK, when Snowflake is also cleared |
| Email and LDAP | Email and Directory | |
| HL7/MLLP and MQTT | Healthcare and IoT | |

Flow control (Starters & Tasks, General), Data, File, HTTP & APIs, Integration Patterns, Security and Data Quality and Data Toolkit are always installed. The Java Activity needs the bundled Java runtime, so it is shown only while EMS, JMS, JBoss MQ, SAP or JDBC is selected.

Cleared transports are hidden from the activity palette, the quick-add picker, the **Create shared connection** menu, the sample projects gallery and the Router template's starter list. AI Build is not offered them either: a model-assisted build is told they are not installed, and a draft that still uses one lists it under the validation findings. A project that already uses one still opens; the Problems panel marks those activities as not installed on this computer. To add or remove transports later, run the same (or a newer) Setup.exe again: it starts with the previous choice. The choice is stored in `HKLM\SOFTWARE\MINA\Studio\PaletteGroups` and in `resources\palette-groups.json` in the install folder.

For an unattended install, pass `/GROUPS=` with a comma list of ids, or `all`:

```powershell
.\MINAStudio-2.4.0-Setup.exe /S /GROUPS=sap,amqp,cloud,partners
```

Ids: `ftp`, `sftp`, `ems`, `jms`, `kafka`, `pubsub`, `sap`, `jdbc`, `snowflake`, `amqp`, `partners` (EDI/AS2), `cloud` (AWS), `email`, `healthcare`. Without `/GROUPS=`, a silent upgrade keeps the previous choice and a first install selects everything.

Useful development commands:

```powershell
npm run desktop:dev       # Vite UI in an Electron window with the Python sidecar
npm run desktop:unpacked  # Build without creating the installer
npm run desktop:installer # Build the sidecar and final Setup.exe
```

### Corporate TLS certificate or proxy

`UNABLE_TO_GET_ISSUER_CERT_LOCALLY` from npm and `CERTIFICATE_VERIFY_FAILED` from pip mean the build machine does not trust the CA used by an HTTPS-inspecting corporate proxy. This is download trust, not Windows executable signing. Obtain the organization's root and intermediate CA chain from IT as one PEM file. Do not commit the certificate to this repository.

Configure both Node/npm and Python/pip from PowerShell, then open a new terminal:

```powershell
$ca = 'C:\Certificates\company-ca-chain.pem'
npm.cmd config set cafile "$ca" --location=user
npm.cmd config set strict-ssl true --location=user
py -3.11 -m pip config --user set global.cert "$ca"
[Environment]::SetEnvironmentVariable('NODE_EXTRA_CA_CERTS', $ca, 'User')
[Environment]::SetEnvironmentVariable('PIP_CERT', $ca, 'User')
```

For the current terminal, set the values as well:

```powershell
$env:NODE_EXTRA_CA_CERTS = $ca
$env:PIP_CERT = $ca
$env:REQUESTS_CA_BUNDLE = $ca
```

Keep SSL verification enabled. If the company requires an explicit proxy, obtain its URL from IT and additionally configure `npm config set https-proxy <proxy-url> --location=user`, `HTTPS_PROXY`, and `ELECTRON_GET_USE_PROXY=1`.

After a failed `npm ci`, close running Node/Electron processes and delete the incomplete `frontend\node_modules` directory before retrying. The desktop build script now stops at the first failed npm, pip, Electron, or PyInstaller command instead of reporting a misleading successful sidecar build.

The desktop runtime is built with Python 3.11. Install the standard x64 distribution from python.org; a Microsoft Store execution alias that appears in `py -0p` but cannot launch is not sufficient. If `backend\.venv` uses another Python version, the installer build now preserves it and creates a dedicated Python 3.11 environment under `backend\build\.venv311`. The AMQP 1.0 connector uses the prebuilt `python-qpid-proton-wheel` distribution because the upstream `python-qpid-proton` 0.40 source release does not provide a CPython 3.11 Windows wheel and otherwise requires Microsoft Visual C++ Build Tools. Before PyInstaller starts, the build imports every external connector module and fails if a package or native DLL is unavailable.

Database shared connections accept either the Studio host/port/database fields or vendor JDBC URLs and translate them to the corresponding native Python adapter. The packaged runtime includes adapters for SQLite, PostgreSQL, MySQL/MariaDB, Oracle, IBM Db2, Databricks SQL, Snowflake, and SQL Server. SQL Server additionally requires Microsoft ODBC Driver 18 (or 17) to be installed on the runtime machine; the Studio detects installed drivers and reports the available names. Databricks supports personal access tokens, OAuth machine-to-machine, and interactive OAuth user-to-machine authentication with SQL warehouse hostname, HTTP path, catalog, and schema configuration.

### Real SAP ECC connections

SAP shared connections use the licensed SAP Java Connector (JCo). New SAP connections use the external adapter by default; the local mock remains available as an explicit design-time option. JCo is not included in the installer. Place `sapjco3.jar` and its matching `sapjco3.dll` in the configured SAP driver directory (or the default `C:\ProgramData\MINA Studio\drivers\sap`). No Python SAP package or separate NW RFC SDK installation is required.

The repository includes `requirements-sap.txt` as a reminder. The Java bridge loads JCo at runtime, so the JCo JAR and DLL remain outside source control and are reported in the connection-test response.

See [SAP_INTEGRATION.md](SAP_INTEGRATION.md) for the supported IDoc/ALE,
RFC/BAPI, transaction, lifecycle, and production certification behavior.

Ensure the SDK's native library directory is on `PATH` before starting Studio. For an application-server connection, configure `ashost`, `sysnr`, `client`, `user`, and `passwd`; for a message-server/logon-group connection, configure `mshost`, `sysid`, `group`, `client`, `user`, and `passwd`. SNC connections additionally require the SNC partner name and SAP Cryptographic Library path. The Test Connection action calls `STFC_CONNECTION` and reports the native RFC error when authentication, routing, authorization, or network setup fails.

After PyInstaller finishes, the build launches that exact packaged runtime on an isolated loopback port and requires a successful `/api/health` response before Electron Builder is allowed to create an installer. Installed Studio startup writes the runtime path, bound port, stdout, stderr, spawn errors, and exit status to `%APPDATA%\MINA Studio\logs\runtime-startup.log`. Startup errors include the log path and its latest output. The Windows kernel assigns the desktop runtime port, and the Studio window authenticates to its own runtime.

The Windows Studio window opens while the local runtime starts and switches to the welcome screen after the runtime passes its health check. Launching Studio again in the same Windows profile brings the existing window forward. If startup is slow, the same log records elapsed time for the startup page, runtime readiness, and Studio page load.

The build compiles the complete backend with Python 3.11 before freezing it. PyInstaller then explicitly collects every module under the backend `app` package and verifies `app.main` both before and after freezing. This catches incompatible Python syntax early and avoids environment-dependent namespace/package discovery producing an executable that fails with `ModuleNotFoundError: app.main`.

The unpacked executable is:

```text
frontend\release\win-unpacked\MINA Studio.exe
```

For production distribution, configure a company `.pfx` code-signing certificate through environment variables. A signing certificate is optional for producing an installer, but recommended for publisher identity and SmartScreen reputation:

```powershell
$env:WIN_CSC_LINK = 'C:\Certificates\mina-signing.pfx'
$env:WIN_CSC_KEY_PASSWORD = '<password-from-secret-store>'
npm.cmd run desktop:installer
```

Do not put the certificate or password in `package.json` or source control. Electron Builder automatically discovers `WIN_CSC_LINK`/`WIN_CSC_KEY_PASSWORD` (and supports `CSC_LINK`/`CSC_KEY_PASSWORD` as fallbacks).

## Build Control Plane on Windows

```powershell
cd C:\src\mina   # your MINA checkout
.\scripts\build-administrator.ps1 -Version 2.4.0
```

Or from the `frontend` directory:

```powershell
npm run administrator:windows -- -Version 2.4.0
```

Outputs:

```text
administrator\dist\MinaAdministrator\MinaAdministrator.exe
administrator\release\MinaAdministrator-2.4.0-Windows-x64.zip
```

The ZIP is a PyInstaller **one-directory** distribution. Copy or extract the complete `MinaAdministrator` directory, including its `_internal`, `web`, and `bin` content. Copying only `MinaAdministrator.exe` will not work reliably.

Run it:

```powershell
$env:MINA_ADMIN_DATA_DIR = "D:\MINAAdmin\data"
& .\administrator\dist\MinaAdministrator\MinaAdministrator.exe
```

Open `http://localhost:9080`. To listen on a different address or port, set `MINA_ADMIN_HOST` and `MINA_ADMIN_PORT`; for HTTPS set `MINA_ADMIN_SSL_CERTFILE` and `MINA_ADMIN_SSL_KEYFILE` (PEM).

### Install Control Plane as a service on Windows (one step)

From an elevated PowerShell: `.\scripts\control-plane-setup.ps1 -Archive .\administrator\release\MinaAdministrator-2.4.0-Windows-x64.zip`. It installs to Program Files, keeps data and keys under ProgramData (restricted ACL), generates the owner key, creates an HTTPS certificate, registers a start-at-boot task with restart on failure, opens the firewall port and health-checks the result. `-DryRun` runs the pre-flight checks only. See [CONTROL_PLANE_SETUP.md](CONTROL_PLANE_SETUP.md).

## Build and install Control Plane on Linux

One step: `sudo bash mina-cp-setup.sh` next to `MinaLinuxSetup.zip` (both written by `py -3 scripts/linux/mina-setup.py bundle`) installs prerequisites, builds and installs the Control Plane as a systemd service with HTTPS, generated keys and a health check; see [CONTROL_PLANE_SETUP.md](CONTROL_PLANE_SETUP.md). Use the [Control Plane and Data Plane one-stop guide](LINUX_SETUP.md) for the INI-driven setup, Data Planes and lifecycle commands.

## Run Control Plane as a container

```bash
docker build -f Dockerfile.administrator --build-arg MINA_VERSION=2.4.0 -t mina-administrator:2.4.0 .
docker run -d --name mina-admin -p 9080:9080 \
  -v mina-admin-data:/var/lib/mina/administrator \
  mina-administrator:2.4.0
```

## Create deployment packages in Studio

Open **Packaging** in Project Explorer or select **Package** on the ribbon. Configure:

- Artifact name and version
- Target: **On-premises Linux** or **Cloud / Kubernetes**
- Target environment
- Archive: `.mpkg`, `.zip`, `.tar.gz`, `.ear`, or [Engine Python .pympkg](PYTHON_EXPORT.md)
- Starter Tasks to include, with the Sub Tasks they call

An on-premises package contains an Administrator deployment descriptor. A cloud package contains a Docker build input and Kubernetes deployment manifest. Password property values are removed from both outputs and replaced by deployment-time secret requirements.

The `.mpackage` file is the editable Studio project package. The `.mpkg` file is the immutable deployment artifact. Studio can also import editable `.ifproject` and `.ifpackage` files.

To build packages from Git without Studio, use the [CI/CD pipeline](CICD_PIPELINE.md).

## Vendor Java connector bridge

Desktop builds require JDK 17 or newer (`javac` and `jlink`). The build bundles a minimal Java runtime automatically; target machines do not need Java installed. EMS, Microsoft SQL Server JDBC, and Oracle JDBC JAR placement is documented in [VENDOR_DRIVERS.md](VENDOR_DRIVERS.md).
