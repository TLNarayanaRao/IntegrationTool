# Deploy MINA applications to on-prem Linux

Each exported application runs as a systemd service `mina-app@<app>` from its own
virtualenv. Every deployment is a new, immutable release directory; a `current` symlink
selects the running one, so switching and rolling back are atomic.

```
/opt/mina-apps/<app>/releases/<version>-<sha12>/   run.py, application/, requirements.txt, .venv/
/opt/mina-apps/<app>/current -> releases/<version>-<sha12>
/opt/mina-apps/<app>/previous                       release to return to
/opt/mina-apps/<app>/history.log                    deploy / failed / rollback / remove records
/etc/mina-apps/<app>/<release>/runtime.env          MINA_ENVIRONMENT, log settings (0640 root:mina)
/etc/mina-apps/<app>/<release>/secrets.json         MINA_SECRET_FILE (0640 root:mina)
/etc/mina-apps/<app>/current -> <release>
/var/lib/mina-apps/<app>/                           MINA_DATA_DIR (receipts, watermarks)
```

## Requirements

- systemd Linux (RHEL/Rocky/Alma 8+, Ubuntu 22.04+, Debian 12+, SLES 15+), `sudo`, `curl`,
  `sha256sum`, OpenSSH server.
- Python 3.11+ with `venv` (`dnf install python3.11` / `apt install python3.11-venv`).
- Access to a Python package index (PyPI, a mirror via `--pip-args "--index-url ..."`, or a
  wheelhouse via `--pip-args "--no-index --find-links /srv/wheels"`).
- For Java bridge connectors: a Java runtime and licensed vendor JARs; set `MINA_JAVA_BRIDGE_HOME`
  and `MINA_DRIVER_HOME` in `runtime` of the environment file.
- The runner (GitHub-hosted or self-hosted) reaches the hosts on SSH.

## One-time host setup

On every host, as root, from a copy of `CICD/linux/`:

```bash
# On your workstation: a deploy key per environment
ssh-keygen -t ed25519 -N '' -C mina-deploy-prod -f mina_prod_deploy

# On the host
sudo bash bootstrap-host.sh --deploy-user mina-deploy --deploy-key mina_prod_deploy.pub \
     --python python3.11 [--pip-args "--index-url https://pypi.internal.example/simple"] [--keep 10]
```

This creates the `mina` service user, the directories, `/usr/local/sbin/mina-app-install`,
`/etc/systemd/system/mina-app@.service` and `/etc/sudoers.d/mina-deploy`, which allows the
deploy user to run **only** the installer as root. Re-run it after updating the CICD folder.

Then store the private key as `MINA_SSH_PRIVATE_KEY` and the host keys as
`MINA_SSH_KNOWN_HOSTS` in the GitHub Environment (see [GITHUB_SETUP.md](GITHUB_SETUP.md)),
and set `deploy.target: linux` in `CICD/environments/<env>.yaml`.

## What an automatic deployment does

`CICD/linux/deploy-linux.sh dist <env>` runs for every application and every host in
`MINA_LINUX_HOSTS`, one host at a time:

1. Verify the archive SHA-256 on the runner, copy the archive, `runtime-<env>.env` and the
   application's rendered secrets file to `/var/lib/mina-deploy/incoming` (0700).
2. `sudo mina-app-install install ...` on the host:
   1. verify the SHA-256 again;
   2. unpack into `releases/<version>-<sha12>` (reused if already unpacked), create `.venv`,
      `pip install -r requirements.txt -c constraints.txt` (the exact versions the archive was
      built with), compile, make the release read-only;
   3. stage `runtime.env` and `secrets.json`; if the same release is already running with the
      same configuration, stop here (nothing restarts);
   4. **preflight** as the service user: `run.py --check --environment <profile>` with the new
      secrets. On failure it prints the missing items and exits 2 — the running release is untouched;
   5. switch `current` (application and configuration) atomically, `systemctl restart mina-app@<app>`;
   6. **health check**: the unit must stay `active` without restarts for 10 s and, when
      `health_url` is configured, the URL must answer 2xx/3xx within `health_timeout_seconds`;
   7. success: record it and prune to `keep_releases` (never the current or previous release);
      failure: print the journal, switch back to the previous release (or previous configuration),
      restart it and exit 3.
3. If a host fails, the remaining hosts are not touched and hosts already updated in this run
   return to the release they ran before (`MINA_ROLLBACK_ALL_ON_FAILURE=true`), so all hosts keep
   running one version. A host that already had this release is left alone.

Every host runs its own instance. For listeners behind a load balancer this gives
redundancy; for singleton consumers or schedules list one host only.

## Manual deployment (no GitHub)

On a workstation or jump host with the MINA checkout:

```bash
python3 -m venv .venv && .venv/bin/pip install -r backend/requirements.txt
.venv/bin/python CICD/scripts/mina_export.py export --project integrations/orders.json --output-dir dist
.venv/bin/python CICD/scripts/mina_export.py verify --dist dist --install-requirements /tmp/mina-check

umask 077
export MINA_SECRETS_JSON="$(cat /secure/orders-qa.json)"
.venv/bin/python CICD/scripts/mina_export.py secrets --dist dist --environment qa --out-dir /tmp/mina-secrets
unset MINA_SECRETS_JSON

MINA_LINUX_HOSTS="app01.qa.example.internal" MINA_SSH_KEY_FILE=~/.ssh/mina_qa_deploy \
MINA_SECRETS_DIR=/tmp/mina-secrets bash CICD/linux/deploy-linux.sh dist qa
rm -rf /tmp/mina-secrets
```

Fully by hand on one host (what the installer automates):

```bash
APP=orders; REL=1.4.0-0123456789ab; ROOT=/opt/mina-apps/$APP
sha256sum -c orders-1.4.0-on-prem.pympkg.sha256
sudo mkdir -p $ROOT/releases/$REL /etc/mina-apps/$APP/$REL /var/lib/mina-apps/$APP
sudo python3.11 -m zipfile -e orders-1.4.0-on-prem.pympkg $ROOT/releases/$REL
sudo python3.11 -m venv $ROOT/releases/$REL/.venv
sudo $ROOT/releases/$REL/.venv/bin/pip install -r $ROOT/releases/$REL/requirements.txt -c $ROOT/releases/$REL/constraints.txt
sudo install -m 0640 -g mina runtime-qa.env /etc/mina-apps/$APP/$REL/runtime.env
echo "MINA_DATA_DIR=/var/lib/mina-apps/$APP" | sudo tee -a /etc/mina-apps/$APP/$REL/runtime.env
sudo install -m 0640 -g mina secrets.json /etc/mina-apps/$APP/$REL/secrets.json
sudo chown mina /var/lib/mina-apps/$APP
sudo -u mina env MINA_SECRET_FILE=/etc/mina-apps/$APP/$REL/secrets.json \
  $ROOT/releases/$REL/.venv/bin/python $ROOT/releases/$REL/run.py --check --environment qa
sudo ln -sfn releases/$REL $ROOT/current && sudo ln -sfn $REL /etc/mina-apps/$APP/current
sudo systemctl enable --now mina-app@$APP && systemctl status mina-app@$APP
journalctl -u mina-app@$APP -f
```

## Operate

```bash
sudo mina-app-install status --app orders      # current/previous release and unit state
sudo mina-app-install list --app orders        # installed releases, newest first
sudo mina-app-install logs --app orders --lines 200
sudo mina-app-install restart --app orders     # waits until healthy (--health-url, --health-timeout)
sudo mina-app-install stop --app orders        # stays stopped after a reboot
sudo mina-app-install start --app orders       # also starts at boot again
journalctl -u mina-app@orders -n 200           # application log (JSON when MINA_LOG_FORMAT=json)
sudo systemctl stop mina-app@orders            # stop (in-flight jobs get MINA_SHUTDOWN_GRACE_SECONDS)
```

**Stopping.** The stop signal goes to the application only, not to the commands and Java processes it
started, so a request that uses one can finish. The application stops accepting work and waits at most
`MINA_SHUTDOWN_GRACE_SECONDS` (30 by default, use at most 300). systemd ends whatever is left after
330 seconds. Hosts prepared before 31 December 2026 need `bootstrap-host.sh` once more for this unit
file; running applications use it from their next stop.

**An interrupted deployment.** When the SSH connection is lost during a change, the change continues on
the host: check it with `status` before you repeat it. When the installer itself was ended, repeat the
deployment; it does not take the unfinished one for a completed one. A full disk ends the deployment
with exit 5.

From the runner, on every host: `MINA_LINUX_HOSTS=... CICD/linux/app-linux.sh restart orders`. From
GitHub: **MINA apps operate** (see [OPERATIONS.md](OPERATIONS.md)). Hosts prepared before December
2026 need `bootstrap-host.sh` once more for `start`, `stop`, `restart` and `logs`.

## Roll back

- Automatic: a failed health check returns the host to the previous release. The release to return to
  stays the one from before the failed deployment.
- Two changes of one application on a host wait for each other, 15 minutes at most (exit 6: nothing was
  changed). Hosts get this, like every change of the installer, by running `bootstrap-host.sh` once more.
- From the runner: `MINA_LINUX_HOSTS=... CICD/linux/rollback-linux.sh orders [release-id]`.
- On a host: `sudo mina-app-install rollback --app orders [--to 1.3.2-abcdef012345]`.
- From GitHub: re-run the deploy job of the last good workflow run, or run the deploy workflow
  with `from_run_id` of that run. Its archive is reused unchanged (same release ID).

## Undeploy

Undeploy stops and disables `mina-app@<app>` on every host and deletes all of its releases,
their configuration and their secrets. Nothing is deleted until the service is stopped (exit 5
otherwise). The data directory `/var/lib/mina-apps/<app>` and `/opt/mina-apps/<app>/history.log`
(with a `remove` record) stay, so a later deployment continues from the same receipts and
watermarks; add `--purge-data` to delete them too. Undeploying an app that is not installed
does nothing, so a failed run can be repeated.

- From GitHub: run **MINA apps undeploy** (`.github/workflows/mina-apps-undeploy.yml`) with the
  environment, the app names and the environment name again as confirmation. It runs in the
  GitHub Environment (its approvals apply) and never overlaps a deployment of that environment.
- From the runner: `MINA_LINUX_HOSTS=... CICD/linux/undeploy-linux.sh orders [--purge-data]`.
- On a host: `sudo mina-app-install remove --app orders [--purge-data]`.

Remove the app from `integrations/` (or disable it for the environment) as well, or the next
push deploys it again.
