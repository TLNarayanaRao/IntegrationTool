# One-step MINA Control Plane setup

One command per operating system installs the Control Plane as a service that
starts at boot, with HTTPS, generated keys, data outside the program folder, a
firewall rule and an authenticated health check. Re-running the command is safe:
keys, certificates and data are reused.

| | Linux (systemd) | Windows |
| --- | --- | --- |
| Command | `sudo bash mina-cp-setup.sh` | `.\scripts\control-plane-setup.ps1` (elevated) |
| Program | `/opt/mina/control-plane` | `C:\Program Files\MINA\ControlPlane` |
| Data | `/var/lib/mina-control-plane` | `C:\ProgramData\MINA\ControlPlane\data` |
| Logs | `/var/log/mina-control-plane/administrator.log` | `C:\ProgramData\MINA\ControlPlane\logs` |
| Keys | `/etc/mina-control-plane/control-plane.env` (root, 600) | `C:\ProgramData\MINA\ControlPlane\config\control-plane.json` |
| Certificate | `/etc/mina-control-plane/tls/` | `C:\ProgramData\MINA\ControlPlane\config\tls\` |
| Service | systemd unit `mina-control-plane` (`Restart=on-failure`) | scheduled task `MINA Control Plane` at startup as LOCAL SERVICE, with a restarting supervisor |
| Listener | `https://<host>:9443/` | `https://<host>:9443/` |

After the installation, continue with the [Control Plane guide](CONTROL_PLANE_GUIDE.md).

Defaults: HTTPS with a generated self-signed certificate, listening on all
interfaces. Without TLS (`--no-tls` / `-NoTls`) the listener binds to
`127.0.0.1:9080` unless you name an address, because the owner key would
otherwise cross the network unencrypted.

**No sudo on Linux?** Run `./mina-control-plane.sh &` with your own account; see
[LINUX_NO_SUDO.md](LINUX_NO_SUDO.md).

## Linux

1. On Windows, build the transfer bundle. It writes `MinaLinuxSetup.zip` and
   `mina-cp-setup.sh` side by side:

```powershell
py -3 scripts/linux/mina-setup.py bundle --output MinaLinuxSetup.zip
scp .\MinaLinuxSetup.zip .\mina-cp-setup.sh admin@control-plane-host:/tmp/
```

2. On the Linux host:

```bash
sudo bash /tmp/mina-cp-setup.sh
```

The script installs missing OS packages with `apt-get` or `dnf` (Python 3.12+
with venv, binutils, tar, openssl, curl), creates the `mina` system account,
extracts the bundle to `/opt/mina/software`, builds the Linux Control Plane
(PyInstaller; uses the package index or `--wheelhouse`), installs it, generates
the owner API key and encryption key, creates the certificate, writes and
enables the systemd unit and logrotate rule, opens the port in `ufw` or
`firewalld` when one is active, starts the service and checks `/api/health` and
an authenticated `/api/session` with the certificate pinned. The owner key is
printed once on the terminal (or written to `--key-file`), never to a log.

Common options (`sudo bash mina-cp-setup.sh --help` lists all):

| Option | Purpose |
| --- | --- |
| `--port 9443`, `--bind 10.0.0.5` | Listener |
| `--tls-cert cert.pem --tls-key key.pem` | Use your CA-issued certificate (unencrypted PEM key) |
| `--tls-hostname cp.example.com` | Extra name/IP in the self-signed certificate |
| `--no-tls` | Plain HTTP (127.0.0.1 unless `--bind`) |
| `--firewall` / `--no-firewall` | Force or skip the firewall rule (default: only if active and not loopback) |
| `--answer-file control-plane.ini` | Unattended values in the `mina-control-plane.ini` format; command-line flags win |
| `--unattended` | No prompts |
| `--administrator-archive MinaAdministrator-<v>-Linux-x64.tar.gz` | Skip the source build |
| `--pip-index-url`, `--wheelhouse` | Package mirror or offline wheels for the build |
| `--local-runtime` | Also install the local Integration Runtime (Data Plane `localhost`) |
| `--key-file /root/mina-owner.key` | Write a new owner key to a root-only file instead of the terminal |
| `--dry-run` | Pre-flight checks and the plan; changes nothing |
| `--name`, `--prefix`, `--data-dir`, `--log-dir`, `--config-dir`, `--user` | Second instance or custom layout |

Supply your own keys with `api_key`/`secret_key` in the answer file (protect it
with `chmod 600`). The setup refuses to replace an installed encryption key,
because stored secrets would become unreadable.

Lifecycle:

```bash
sudo bash mina-cp-setup.sh --upgrade      # next to a new bundle: keeps data, keys, certificate
sudo bash mina-cp-setup.sh --uninstall    # removes service and software; keeps data, keys, logs
sudo bash mina-cp-setup.sh --uninstall --purge --unattended   # also deletes data, keys, logs, account
systemctl status mina-control-plane; journalctl -u mina-control-plane
sudo grep MINA_ADMIN_API_KEY /etc/mina-control-plane/control-plane.env   # retrieve the owner key
```

A different bundle without `--upgrade` is refused. Restarting the service keeps
local runtime workers running (`KillMode=process`); they are reattached on start.

## Windows

From an elevated PowerShell in the repository (or next to the Windows ZIP):

```powershell
.\scripts\build-administrator.ps1 -Version 1.0.3        # if you have no ZIP yet
.\scripts\control-plane-setup.ps1 -Archive .\administrator\release\MinaAdministrator-1.0.3-Windows-x64.zip
```

Without `-Archive`, the newest `MinaAdministrator-*-Windows-x64.zip` next to the
script or in `administrator\release` is used. The setup extracts it to Program
Files, restricts `C:\ProgramData\MINA\ControlPlane` to SYSTEM, Administrators and
LOCAL SERVICE (data and logs writable by the service, configuration read-only),
generates the keys, creates a self-signed certificate with
`New-SelfSignedCertificate` and exports it to PEM (the private key is removed from
the certificate store), registers the start-at-boot task, adds an inbound firewall
rule for `MinaAdministrator.exe` on the Domain and Private profiles, starts it and
runs the pinned health check. The owner key is shown once (or written to
`-KeyFile`).

Options: `-Port`, `-Bind`, `-NoTls`, `-TlsCertPath`/`-TlsKeyPath`, `-TlsHostName`,
`-RegenerateCertificate`, `-NoFirewall`, `-FirewallProfile`, `-InstallDir`,
`-DataRoot`, `-TaskName`, `-AnswerFile <json>` (keys as parameter names, plus
`apiKey`/`secretKey`), `-NoStart`, `-Unattended`, `-DryRun`.

```powershell
.\scripts\control-plane-setup.ps1 -DryRun                       # pre-flight, no changes, no elevation needed
.\scripts\control-plane-setup.ps1 -Upgrade -Archive <new zip>   # keeps data, keys, certificate
.\scripts\control-plane-setup.ps1 -Uninstall [-Purge]
Get-ScheduledTask 'MINA Control Plane'; Get-Content C:\ProgramData\MINA\ControlPlane\logs\supervisor.log
```

The Windows ZIP must be built from a release that includes HTTPS support in
`run_admin.py`; an older build answers plain HTTP and the health check reports
that it must be rebuilt.

## Connecting Data Planes and Studio

Use `https://<host>:9443` as `control_plane_url`. With the self-signed
certificate, copy `control-plane.crt` to the client and set it as
`[control-plane] ca_bundle` (Data Plane INI) or the CA certificate path in
Studio. Certificate verification stays enabled; the certificate lists the
host name, `localhost`, the loopback addresses and the host's addresses.

## Manual runs and `run_admin.py`

The Control Plane executable reads `MINA_ADMIN_HOST`, `MINA_ADMIN_PORT`,
`MINA_ADMIN_SSL_CERTFILE`, `MINA_ADMIN_SSL_KEYFILE` (and
`MINA_ADMIN_SSL_KEYFILE_PASSWORD`), `MINA_ADMIN_DATA_DIR`, and optionally a
configuration file given by `MINA_ADMIN_CONFIG_FILE` or `--config` (the JSON or
environment file written by the setup). Environment variables win over the file.
A packaged build started without `MINA_ADMIN_DATA_DIR` keeps data outside the
program folder (`%LOCALAPPDATA%\MINA\ControlPlane\data` or
`~/.local/share/mina-control-plane`) unless the program folder already holds data.
`bin\minaadmin.cmd status` uses `MINA_ADMIN_PORT` and keeps its PID file under
`%LOCALAPPDATA%\MINA\ControlPlane`.
