# MINA application CI/CD

Build MINA integration applications from Git with the **Engine Python export** and
deploy them automatically to **DEV → QA → PRE → PROD**, on **on-prem Linux** (systemd)
or **Kubernetes**, or through the **MINA Control Plane**.

The export is headless but not a copy: `CICD/scripts/mina_export.py` calls the same
`build_deployment_archive(..., archive='python-engine')` function that Studio's
**Package → Engine Python archive (.pympkg)** uses (`backend/app/cicd_export.py`).
The archive is the same standalone application (`run.py`, `application/`, `manifest.json`,
`README.md`, `requirements.txt`, `legal/`) that runs without Studio.

| Guide | Covers |
|---|---|
| [docs/GITHUB_SETUP.md](docs/GITHUB_SETUP.md) | GitHub Environments, approvals, secrets and variables per environment |
| [docs/ONPREM_LINUX.md](docs/ONPREM_LINUX.md) | Host bootstrap, automatic and manual deployment, rollback on Linux |
| [docs/KUBERNETES.md](docs/KUBERNETES.md) | Image, Kustomize overlays, probes, rollout/undo, manual steps |

## Folder layout

```
CICD/
  README.md                       this guide
  scripts/mina_export.py          headless export CLI (export | verify | secrets | checksum)
  environments/{dev,qa,pre,prod}.yaml   per-environment properties, runtime and deploy settings (no secrets)
  linux/
    bootstrap-host.sh             one-time host preparation (service user, sudoers, systemd template)
    mina-app-install.sh           on-host installer: releases, venv, preflight, symlink switch, health, rollback
    mina-app@.service             systemd unit template (one instance per application)
    deploy-linux.sh               runner side: copy over SSH and call the installer on every host
    rollback-linux.sh             runner side: roll an application back on every host
    undeploy-linux.sh             runner side: stop an application and remove it from every host
  kubernetes/
    Dockerfile                    image for one exported archive
    healthcheck.py                startup/readiness/liveness probe
    base/                         Deployment, Service, runtime ConfigMap generator
    overlays/{dev,qa,pre,prod}/   namespace and resource sizing
    deploy-k8s.sh                 build/push image, per-app kustomization, apply, rollout status, undo
    rollback-k8s.sh               kubectl rollout undo helper
  control-plane/deploy-control-plane.sh   optional: deploy through the MINA Control Plane API
  github-workflows/               copies of the workflow files (the live ones are in .github/workflows/)
```

GitHub runs workflows only from `.github/workflows/`:

| Workflow | Trigger | Does |
|---|---|---|
| `mina-apps-ci.yml` | pull request, manual | checks scripts and overlays, exports every project for all four profiles, preflights with each archive's `requirements.txt`, uploads the archives |
| `mina-apps-deploy.yml` | push to `main`, release published, manual | builds once, then DEV → QA (main) or PRE → PROD (release) |
| `mina-apps-deploy-environment.yml` | called by the deploy workflow | deploys the run's archive to one GitHub Environment |

The files in `CICD/github-workflows/` must stay identical to `.github/workflows/`
(a test checks this). To adopt the pipeline in another repository, copy them to
that repository's `.github/workflows/`.

## Application repository layout

Save Studio projects (**Project → Export project JSON**, or a Studio project folder with
`project.json`) under `integrations/`:

```
integrations/
  orders.json                     one Studio project per application
  partner-api/project.json        a Studio project folder also works
  orders.mina-tests.json          MYPYUnit suites are ignored by the export
CICD/environments/*.yaml          environment settings for every application
```

Set the repository variable `MINA_PROJECTS` to change the location (space separated
globs, default `integrations/**/*.json`). The application name is the project's
**Packaging → Artifact name**; it must be unique.

Rules for committed projects:

- Keep secrets out of Git. Use typed **password** properties or the secret fields of shared
  connections; Studio strips their values from the archive and the pipeline supplies them at
  deploy time.
- Create `dev`, `qa`, `pre` and `prod` profiles in Studio (**Environments**) where values differ.
  A missing profile is created from the project's active profile and then updated from the
  environment file; set `require_profile: true` to forbid that for an environment.
- Validate the project in Studio and commit the version you tested.

## Flow

```
PR ──► mina-apps-ci: bash -n / shellcheck / kustomize ─► export (dev,qa,pre,prod) ─► preflight ─► artifact
main ─► build once ─► DEV (auto) ─► QA (auto after DEV succeeds)
Release vX.Y.Z ─► build (version X.Y.Z) ─► PRE (required reviewers) ─► PROD (required reviewers)
Manual ─► build from the chosen ref, or reuse the archive of run N ─► chosen environment
```

1. **Build.** `mina_export.py export` reads each project, applies
   `CICD/environments/<env>.yaml` to the `<profile>` of every environment, validates the
   project (references, mappings, JDBC groups) and builds **one** `.pympkg` that contains all
   four profiles. Archives are reproducible (fixed timestamps, fixed hash seed), so the same
   commit always gives the same SHA-256.
2. **Test.** `mina_export.py verify` installs each archive's own `requirements.txt` into a
   throw-away virtualenv and runs the archive's preflight `run.py --check --environment
   <profile>` for every profile. Missing pip packages fail the build; Java runtimes, vendor
   drivers and files are reported and checked again on the target.
3. **Export.** `dist/` holds one folder per application and is uploaded as the `mina-apps`
   artifact:
   ```
   dist/SHA256SUMS  dist/releases.json
   dist/<app>/<app>-<version>-on-prem.pympkg   (+ .sha256)
   dist/<app>/release.json                      version, sha256, profiles, required secret NAMES
   dist/<app>/runtime-<env>.env                 non-secret process environment (MINA_ENVIRONMENT, log level, ...)
   dist/<app>/deploy-<env>.env                  settings for the deploy scripts
   ```
4. **Deploy.** Each environment job runs in its GitHub Environment (approvals, secrets),
   re-verifies the checksums, checks that `MINA_SECRETS_JSON` contains **every** secret name
   the archive needs (clear error listing the missing names; values are never printed),
   runs the preflight with those secrets, and deploys to the target in `deploy.target`:
   - **linux**: SSH to `MINA_LINUX_HOSTS`, unpack into `/opt/mina-apps/<app>/releases/<version>-<sha12>`,
     create a venv, `pip install -r requirements.txt`, preflight as the service user, switch the
     `current` symlink, restart `mina-app@<app>`, health-check, keep N releases, roll back
     automatically when the health check fails.
   - **kubernetes**: build/push `<repository>/<app>:<version>-<sha12>`, apply a per-app
     kustomization on the overlay, `kubectl rollout status`, automatic `kubectl rollout undo`
     on failure.
   - **control-plane**: the MINA Control Plane CI release API (`deploy.control_plane.mode: release`):
     `POST /api/packages` → `POST /api/releases` (idempotency key = run/attempt/env/app) → poll
     `GET /api/releases/{id}?waitSeconds=120` until `ci.done`; the job exits with `ci.exitCode`.
     The Control Plane chooses *promotion* (its own pipeline stage and approvals; waits as
     `PENDING_APPROVAL`), *rollout* (staged upgrade, health gates, automatic rollback),
     *create* (first deployment, in the delivery team's space) or *noop*. Sign-in is HTTP Basic
     with `MINA_DEPLOY_USERNAME` and `MINA_DEPLOY_PASSWORD` (a service account and its token).
     A change freeze fails the job (HTTP 423). `dry_run` calls `POST /api/releases/plan`.
     `mode: deploy` keeps the older upload → new deployment → start path
     (`scripts/linux/deploy-application.sh`) and waits for `HEALTHY`.

## Environment files

`CICD/environments/<env>.yaml` (non-secret values only; the export refuses secret properties):

| Key | Meaning |
|---|---|
| `profile` | MINA property profile packaged for this environment (default: the file name) |
| `base_profile` | profile to copy when a project lacks `profile` (default: the project's active profile) |
| `require_profile` | fail instead of copying when the project has no such profile |
| `fail_on_empty_properties` | fail when any non-secret property of the profile is empty (on for PRE/PROD) |
| `properties` | `key: value` applied to every application that defines the key |
| `required_properties` | keys that must be non-empty wherever they are defined |
| `apps.<artifact>.properties` | per-application values (the key must exist in the project) |
| `apps.<artifact>.required_properties` | per-application required keys |
| `apps.<artifact>.health_url` | HTTP route of the application used as health check (Linux and Kubernetes) |
| `apps.<artifact>.replicas` / `enabled` | Kubernetes replicas; `enabled: false` skips the app in this environment |
| `runtime` | process environment, e.g. `MINA_LOG_LEVEL`, `MINA_HTTP_HOST`, `MINA_HTTP_PORT`, `MINA_ENABLED_STARTERS` |
| `apps.<artifact>.delivery_team` / `data_plane` / `namespace` | Control Plane space for this application |
| `deploy.target` | `control-plane` (shipped default), `linux` or `kubernetes` (GitHub variable `MINA_DEPLOY_TARGET` overrides) |
| `deploy.linux.*` | `install_root`, `config_root`, `service_user`, `keep_releases`, `health_timeout_seconds` |
| `deploy.kubernetes.*` | `namespace`, `overlay`, `replicas`, `rollout_timeout`, `secret_mode` (`generate` or `external`) |
| `deploy.control_plane.*` | `mode` (`release` or `deploy`), `delivery_team`, `data_plane`, `namespace`, `instances` |

The `sample-secure-partner-api` entries in the shipped files are an example; replace them
with your applications.

The Sandbox is not part of this pipeline. Studio deploys to it directly, without sign-in, when an
Admin has turned it on (`docs/CONTROL_PLANE_ACCESS.md`, section 7).

## Secrets

One GitHub **Environment** secret per environment, `MINA_SECRETS_JSON`, holds the values
keyed by the names the archive lists (`release.json → requiredSecrets`, also in the
archive's `README.md`):

```json
{"partner.jwtSecret": "...", "partner.encryptionKey": "..."}
```

For several applications with different values use
`{"common": {...}, "apps": {"<artifact>": {...}}}`. On Linux the values are written to
`/etc/mina-apps/<app>/<release>/secrets.json` (0640, root:mina) and passed as
`MINA_SECRET_FILE`; on Kubernetes they become a hashed Secret (`secret_mode: generate`) or come
from a pre-created `<app>-secrets` Secret (`secret_mode: external`, e.g. External Secrets).

## Local use

```powershell
# From the MINA checkout with backend\.venv
backend\.venv\Scripts\python.exe CICD\scripts\mina_export.py export --project integrations\orders.json --output-dir dist
backend\.venv\Scripts\python.exe CICD\scripts\mina_export.py verify --dist dist --install-requirements $env:TEMP\mina-venv
$env:MINA_SECRETS_JSON = Get-Content C:\secure\orders-dev.json -Raw
backend\.venv\Scripts\python.exe CICD\scripts\mina_export.py secrets --dist dist --environment dev --out-dir $env:TEMP\mina-secrets
backend\.venv\Scripts\python.exe CICD\scripts\mina_export.py verify --dist dist --environment dev --secrets-dir $env:TEMP\mina-secrets --require-secrets --smoke-task orders:main
```

`verify --smoke-task APP:TASK` runs one task offline (`run.py --task`) — use it only for
tasks without external side effects.

## Promotion and rollback

| Situation | Do |
|---|---|
| Promote a tested DEV/QA build | **Actions → MINA apps deploy → Run workflow**, environment `pre`/`prod`, `from_run_id` = the run that built it. The SHA-256 in the summary must match. |
| Release | Publish a GitHub Release `vX.Y.Z` on the commit QA approved. PRE waits for reviewers, PROD waits for reviewers after PRE succeeds. |
| Roll back (Linux) | automatic on failed health check; manually `CICD/linux/rollback-linux.sh <app> [release-id]`, or re-run an earlier successful run's deploy job. |
| Undeploy (Linux) | **Actions → MINA apps undeploy → Run workflow** with the environment, the app names and the environment name as confirmation; or `CICD/linux/undeploy-linux.sh <app> [--purge-data]`. Data and history stay unless purged. See [docs/ONPREM_LINUX.md](docs/ONPREM_LINUX.md#undeploy). |
| Undeploy (Control Plane) | **Applications → Undeploy** in the Control Plane, or `POST /api/deployments/{id}/stop` then `/undeploy`. |
| Roll back (Kubernetes) | automatic `kubectl rollout undo` on failed rollout; manually `CICD/kubernetes/rollback-k8s.sh <namespace> <app> [revision]`. |
| Roll back (Control Plane) | release mode: staged rollouts roll back automatically; to go back, re-run the deploy with `from_run_id` of the previous good run (a new release of the older package) or cancel with `POST /api/releases/{id}/cancel`. Deploy mode: redeploy the previous archive and stop the failed deployment. |

## Troubleshooting

| Message | Fix |
|---|---|
| `Missing required secrets for environment 'qa': orders: db.password` | add the key to the `qa` Environment secret `MINA_SECRETS_JSON` |
| `required properties are empty for environment prod` | set the value in `CICD/environments/prod.yaml` or in the project's `prod` profile |
| `'x.password' is a secret property` | remove it from the environment file; secrets belong in `MINA_SECRETS_JSON` |
| `Export failed: ...` | the same validation Studio runs; fix the project in Studio and commit it |
| `python-package: ...` in preflight | the archive's `requirements.txt` could not satisfy it (private index? set `PIP_INDEX_URL`) |
| `java`/driver items "provision on the target" | install the Java runtime/vendor JARs on the host or use the MINA runtime image (see KUBERNETES.md) |
| Linux exit 2 `preflight failed` | nothing changed on the host; the listed items are missing there |
| Linux exit 3 `health check failed` | the host rolled back to the previous release; read the journal lines in the job log |
| `rollout of <app>-mina failed` | the job ran `kubectl rollout undo`; check the `preflight` init container log |
| `Checksum mismatch` | the artifact was modified or truncated; rebuild |

## Limits

- The exported engine has no generic health endpoint. Health is the systemd/Kubernetes
  process state plus, when configured, an HTTP route of the application (`health_url`).
- Applications that need the Java bridge (JMS/EMS client acknowledgement, SAP JCo, Java JDBC)
  need a Java runtime and licensed vendor JARs on the target; for Kubernetes use the MINA
  runtime image (`deploy/Dockerfile.application`).
- Finite (one-shot) starter applications exit when done; deploy them as a systemd timer or a
  Kubernetes Job rather than a service.
- Projects with protected Integration Libraries must use the managed Studio/Control Plane path.
- Keep one replica/host per listener or singleton consumer until scaling is qualified.
