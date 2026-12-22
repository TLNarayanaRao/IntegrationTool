# Run MINA on Linux without sudo

Use this when you only have an ordinary Linux account. Nothing needs root,
sudo or systemd: MINA is installed in a folder you own (`~/mina`) and you start
it with a script.

| | Control Plane | Machine that runs applications (Data Plane) |
| --- | --- | --- |
| Start | `./mina-control-plane.sh &` | `./mina-data-plane.sh &` |
| Stop | `./mina-control-plane.sh stop` | `./mina-data-plane.sh stop` |
| Status | `./mina-control-plane.sh status` | `./mina-data-plane.sh status` |
| Log | `~/mina/logs/administrator.log` | `~/mina/agent/<id>/agent.log` |

If you do have root and want a systemd service that starts at boot, use
[CONTROL_PLANE_SETUP.md](CONTROL_PLANE_SETUP.md) instead.

## What the machine needs

- `bash`, `openssl` (for the generated HTTPS certificate) and Python 3.12 or
  newer with `venv`. No compiler tools are needed.
- Access to a Python package index, or a mirror (`--pip-index-url`), or a folder
  of downloaded packages (`--wheelhouse`).

If Python is too old, install one in your own account and run the script again:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
~/.local/bin/uv python install 3.12
```

If Python is somewhere else, set `MINA_PYTHON=/path/to/python3.12`.

## 1. Copy the files

On Windows, in the MINA source folder:

```powershell
py -3 scripts/linux/mina-setup.py bundle --output MinaLinuxSetup.zip
```

Copy `MinaLinuxSetup.zip`, `mina-control-plane.sh` and `mina-data-plane.sh` into
one folder on the Linux machine, for example `~/mina-install`.

## 2. Start the Control Plane

```bash
cd ~/mina-install
chmod +x mina-*.sh
./mina-control-plane.sh &
```

The first run installs MINA in `~/mina`, creates the keys and an HTTPS
certificate, and starts it. It is ready when it prints the address, by default
`https://<host>:9443/`. Later runs only start it. You can then close the
terminal: it keeps running, and restarts itself after a crash.

Show the owner key to sign in:

```bash
./mina-control-plane.sh key
```

Options are remembered, so give them once:

| Option | Meaning |
| --- | --- |
| `--port 9444` | Another port (1024 or higher; lower ports need root) |
| `--home /data/mina` | Another installation folder. Give it every time, or run the copy of the script inside that folder |
| `--tls-hostname name` | Extra name or IP in the generated certificate |
| `--tls-cert file --tls-key file` | Your own certificate |
| `--local-runtime` | Also run applications on this machine, as Data Plane `localhost` |
| `--no-tls` | Plain HTTP, on 127.0.0.1 only unless you add `--bind` |

## 3. Set up a machine that runs applications

Skip this step if you used `--local-runtime` and need no other machine.

1. In the Control Plane, open **Machines & data planes**, add the machine and
   copy its ID, namespace and agent key.
2. Copy the same files to that machine and run `./mina-data-plane.sh`. The first
   run writes `~/mina/data-plane.ini` and lists the values to fill in.
3. Fill in `control_plane_url`, `id`, `namespace` and `agent_key`. With a
   generated certificate, also copy `~/mina/config/tls/control-plane.crt` from
   the Control Plane machine and set its full path as `ca_bundle`.
4. Start it:

```bash
./mina-data-plane.sh &
```

The first start installs the application runtime. The machine then shows
**ONLINE** in the Control Plane. Deploy applications from the Control Plane or
Studio, or with `scripts/linux/deploy-application.sh`; none of these needs sudo.

## Upgrade

Put the new `MinaLinuxSetup.zip` next to the script, then:

```bash
./mina-data-plane.sh stop
./mina-control-plane.sh stop
./mina-control-plane.sh upgrade
./mina-control-plane.sh &
```

Data, keys, certificate and settings are kept. Start the Data Plane again too
if this machine has one. On a machine with only a Data Plane, use
`./mina-data-plane.sh upgrade`.

## What an ordinary account cannot do

- **Start at boot.** After a reboot, run the start command again. If your
  account may use cron, `crontab -e` with this line starts it for you:
  `@reboot $HOME/mina/mina-control-plane.sh >/dev/null 2>&1`
- **Open the firewall.** If other computers cannot reach the page, ask your
  administrator to allow the TCP port (9443 by default).
- **Survive a strict logout policy.** Some machines stop all your processes
  when you sign out (`KillUserProcesses=yes`). Ask your administrator to run
  `loginctl enable-linger <your account>` there.

## Back up and remove

Back up `~/mina/config` and `~/mina/data` together: the encryption key in
`config/control-plane.env` is needed to read stored secrets. To remove MINA,
stop it and delete `~/mina`; that also deletes the data and keys.
