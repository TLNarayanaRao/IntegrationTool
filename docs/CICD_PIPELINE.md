# CI/CD pipeline with GitHub Actions

This guide is for the administrator who sets up and runs the MINA pipeline. The pipeline takes Studio projects from Git, builds one Engine Python archive for each application and deploys that same file to DEV, QA, PRE and PROD.

The detailed reference is in the `CICD` folder of the MINA repository: `CICD/README.md` and `CICD/docs`.

## What the pipeline does

```
Pull request   ->  check and export, nothing is deployed
Push to main   ->  build once  ->  DEV  ->  QA     (changes in integrations or CICD/environments)
Release v1.4.0 ->  build once  ->  PRE (approval)  ->  PROD (approval)
Manual run     ->  build, or take the archive of an earlier run  ->  one environment
```

| Workflow in GitHub Actions | Starts | Does |
|---|---|---|
| **MINA apps CI** | Pull request, manual | Exports every project for all four environments and runs the preflight of each archive |
| **MINA apps deploy** | Push to `main`, published release, manual | Builds once and deploys |
| **MINA apps operate** | Manual, or called by another workflow | Status, start, stop, scale, promote, roll back and more |
| **MINA apps undeploy** | Manual | Removes applications from Linux hosts |

A fifth file, `mina-apps-deploy-environment.yml`, is called by the deploy workflow. It deploys to one environment.

An environment deploys to one of three targets.

| Target | Use it when | Result |
|---|---|---|
| `control-plane` (default) | You run a MINA Control Plane | A release with approvals, staged rollout and automatic rollback |
| `linux` | You have Linux servers and no Control Plane | A systemd service on every host |
| `kubernetes` | You have a cluster and no Control Plane | A Deployment, Service, ConfigMap and Secret for each application |

## Set up the pipeline

### 1. Add the files

1. Copy the `CICD` folder to the repository.
2. Copy the files in `CICD/github-workflows` to `.github/workflows`. GitHub runs workflows only from that folder.
3. Put your Studio projects in `integrations`, for example `integrations/orders.json`. In Studio, use **Project → Export project JSON**. A project folder that contains `project.json` also works.
4. In Studio, set **Packaging → Artifact name**. It is the application name in the pipeline and must be unique.

### 2. Create the GitHub environments

Open **Settings → Environments** and create `dev`, `qa`, `pre` and `prod` with exactly these names.

| Environment | Recommended protection |
|---|---|
| `dev` | Branch `main` only |
| `qa` | Branch `main` only |
| `pre` | Required reviewers. Branch `main` and tags `v*` |
| `prod` | Required reviewers, no self-review. Tags `v*` only |

### 3. Create a service account

This step is for the Control Plane target.

1. In the Control Plane open **Security & access → Service accounts**.
2. Create one account for each environment, for example `github-dev`.
3. Give it the scopes in the table below, limited to that environment.
4. Choose its team. An account of a delivery team deploys to that team only.
5. Copy the token. It is shown once.

| Scope | Needed for |
|---|---|
| `read` | Status, health, logs, history |
| `deploy` | Deploy, roll back, scale, configure, undeploy |
| `operate` | Start, stop, restart, pause, schedules, replay |
| `secrets` | Sending secret values |

### 4. Add secrets and variables

Add these to **each** GitHub environment with the values of that environment.

| Name | Kind | Target | Value |
|---|---|---|---|
| `MINA_SECRETS_JSON` | Secret | All | JSON object with the secret values of the applications. Use `{}` when there are none |
| `MINA_DEPLOY_TARGET` | Variable, optional | All | `control-plane`, `linux` or `kubernetes` |
| `MINA_CONTROL_PLANE_URL` | Variable | Control Plane | HTTPS address that the runner can reach |
| `MINA_DEPLOY_USERNAME` | Secret | Control Plane | Name of the service account |
| `MINA_DEPLOY_PASSWORD` | Secret | Control Plane | Token of the service account |
| `MINA_TEAM_ID` | Variable, optional | Control Plane | Delivery team that receives the applications |
| `MINA_DATA_PLANE`, `MINA_NAMESPACE` | Variables, optional | Control Plane | Place of the first deployment, when the team has more than one |
| `MINA_VERIFY_ROLLBACK` | Variable, optional | Control Plane | `false` only reports a failed check after the release |
| `MINA_LINUX_HOSTS` | Variable | Linux | Host names separated by spaces |
| `MINA_SSH_PRIVATE_KEY` | Secret | Linux | Private key of the deploy user |
| `MINA_SSH_KNOWN_HOSTS` | Variable | Linux | Output of `ssh-keyscan -t ed25519` for every host. Compare the keys with the hosts |
| `MINA_SSH_USER`, `MINA_SSH_PORT` | Variables, optional | Linux | Default `mina-deploy` and `22` |
| `MINA_KUBECONFIG` | Secret | Kubernetes | Base64 of the kubeconfig of a deployer account that is limited to the namespace |
| `MINA_IMAGE_REPOSITORY` | Variable | Kubernetes | For example `ghcr.io/acme/mina-apps` |
| `MINA_REGISTRY_USERNAME`, `MINA_REGISTRY_PASSWORD` | Secrets, optional | Kubernetes | For a registry other than GitHub's |

Three optional variables belong to the repository, not to an environment.

| Variable | Purpose |
|---|---|
| `MINA_PROJECTS` | Where the projects are. Default `integrations/**/*.json` |
| `MINA_BUILD_VERSIONS` | `true` gives every build its own version, such as `1.4.0-build.57`. Use it when each push goes to the Control Plane, because a stored version never changes |
| `MINA_RUNS_ON` | Runner labels as JSON, for example `["self-hosted","linux","mina-deploy"]`. Needed when GitHub cannot reach your network |

Secret values are keyed by the names that the archive lists in `release.json` and `README.md`.

```json
{
  "common": {"smtp.password": "<value>"},
  "apps": {
    "orders": {"db.password": "<value>"},
    "billing": {"db.password": "<value>"}
  }
}
```

A flat object such as `{"db.password": "<value>"}` also works when all applications use the same values.

### 5. Edit the environment files

`CICD/environments/dev.yaml`, `qa.yaml`, `pre.yaml` and `prod.yaml` hold the settings that are not secret. The export refuses a secret property in these files.

```yaml
profile: qa
fail_on_empty_properties: true
properties:
  api.baseUrl: https://api.qa.example.internal
runtime:
  MINA_LOG_LEVEL: info
  MINA_HEALTH_PORT: "8081"
apps:
  orders:
    delivery_team: orders-team
    properties:
      orders.topic: orders-qa
    verify_url: https://orders.qa.example.internal/health
deploy:
  target: control-plane
```

| Key | Meaning |
|---|---|
| `profile` | Environment profile of the Studio project |
| `properties` | Values for every application that has the property |
| `required_properties` | Properties that must not be empty |
| `fail_on_empty_properties` | Stop when any property that is not secret is empty |
| `runtime` | Environment variables of the application process |
| `apps.<name>` | Settings of one application: properties, team, place, replicas, health address |
| `apps.<name>.enabled` | `false` leaves the application out of this environment |
| `deploy` | Target and its settings |

All variables for `runtime` are in [Environment variables](ENVIRONMENT_VARIABLES.md).

### 6. Prepare the target

**Control Plane.** Install it and register a Data Plane as described in [Control Plane and Data Plane on Linux](LINUX_SETUP.md).

**Linux hosts.** Run this once on every host from a copy of `CICD/linux`. It creates the `mina` service account, the folders, the installer and the systemd unit. The deploy user may run only the installer as root.

```bash
sudo bash bootstrap-host.sh --deploy-user mina-deploy --deploy-key mina_deploy.pub --python python3.11
```

**Kubernetes.** Create the namespaces `mina-dev`, `mina-qa`, `mina-pre` and `mina-prod`, and a service account that can edit only its own namespace. The commands are in `CICD/docs/KUBERNETES.md`.

### 7. First run

1. Open a pull request with one project. **MINA apps CI** exports it and shows missing properties and packages.
2. Download the artifact and read `release.json`. It lists the names of the required secrets.
3. Add these names to `MINA_SECRETS_JSON` of `dev`.
4. Merge. The pipeline deploys DEV, then QA.
5. Publish the release `v1.0.0`. Approve PRE, test it, then approve PROD.

## Deploy

Open **Actions → MINA apps deploy → Run workflow** for a manual deployment.

| Input | Meaning |
|---|---|
| `environment` | `dev`, `qa`, `pre` or `prod` |
| `from_run_id` | Deploys the archive of an earlier run. Nothing is built again |
| `apps` | Application names, separated by spaces or commas. Blank means all |
| `version` | Version of this build |
| `delivery_team` | Control Plane team. It wins over the environment file and `MINA_TEAM_ID` |
| `strategy` | Control Plane: `auto`, `canary`, `staged` or `all-at-once` |
| `bake_seconds` | Control Plane: how long to watch each step before the next one |
| `wait_minutes` | Control Plane: longest wait for the release, including approvals. Default 50 |
| `comment` | Text for the release history |
| `dry_run` | Shows what would change and deploys nothing |

Every deployment goes through these steps.

1. The checksum of the archive is compared with the build.
2. The job checks that `MINA_SECRETS_JSON` has every secret the archive needs. It prints names, never values.
3. The archive runs its own preflight with the profile of the environment.
4. The target installs the version and waits until it is healthy.
5. If that fails, the target returns to the version before and the job is red.

### What happens on each target

| Target | Installation | When it fails |
|---|---|---|
| Control Plane | Stores the package, creates a release and waits for it. The Control Plane applies approvals, change freezes and the rollout strategy | The rollout goes back to the version before |
| Linux | Unpacks into a new release folder with its own virtual environment, switches the `current` link and restarts the service, one host after the other | The host returns to the release before. Hosts already changed in this run return too |
| Kubernetes | Builds the image once, applies the manifests and waits for the rollout. The old pods stay until the new ones are ready | `kubectl rollout undo` |

### Check the application after a release

A running process can still give wrong answers. Set `apps.<name>.verify_url` for the Control Plane target. The job calls the address after the release. Without an answer of 2xx or 3xx within `verify_seconds` (default 60), the application returns to the version before. The runner must be able to reach the address.

For Linux and Kubernetes set `apps.<name>.health_url` to an HTTP route of the application.

### Health of applications without HTTP

Set `MINA_HEALTH_PORT` under `runtime`, for example `"8081"`. Choose a port that no listener uses.

- **Kubernetes:** readiness uses `/ready` and liveness uses `/live`. You need no other setting. A `health_url` still decides readiness when it is set.
- **Linux:** set `health_url` to `http://127.0.0.1:8081/ready`. Applications on the same host need different ports.

## Preview, promote and compare

Use **Actions → MINA apps operate** with the Control Plane target.

| Task | Environment | Operation | Options |
|---|---|---|---|
| See what version 1.4.0 changes in QA | `qa` | `preview` | `version=1.4.0` |
| Release in QA what runs in DEV | `qa` | `promote` | `from=dev` |
| Check that QA and DEV run the same versions | `qa` | `compare` | `with=dev` |

- `preview` lists new, removed and changed tasks and new secrets. It fails when the deployment does not have a secret the version needs.
- `promote` builds nothing. It refuses a version that is not healthy in the other environment. The service account must be able to read both environments. Make the first deployment with **MINA apps deploy**.
- `compare` is red when versions differ or an application is missing or stopped.

Without a Control Plane, promote with **MINA apps deploy** and `from_run_id`. Compare the SHA-256 in both run summaries.

## Operate

Open **Actions → MINA apps operate → Run workflow**.

| Input | Meaning |
|---|---|
| `environment` | The approvals and secrets of this GitHub environment apply |
| `operation` | One of the operations below |
| `apps` | Application names, or `all` (Control Plane only) |
| `options` | `name=value` pairs, for example `instances=3`. Put values with spaces in quotes |
| `confirm` | The environment name again. Needed for `kill`, `move`, `undeploy` and `delete` |
| `reason` | Text for the audit log |
| `delivery_team` | Blank uses the team of the application or environment |
| `all_matches` | Acts on every stopped version when an application has several |
| `wait_minutes` | Longest wait for one application. Default 10 |
| `dry_run` | Shows the effect and changes nothing |

Options with a star are required. The last column shows where the operation works besides the Control Plane.

| Operation | What it does | Options | Also on |
|---|---|---|---|
| `status` | State, version, instances and health | | Linux, Kubernetes |
| `health` | Red when an application is not healthy | | |
| `logs` | Last log lines | `lines`, `instance` | Linux, Kubernetes |
| `history` | Versions so far | | Linux, Kubernetes |
| `preview` | What a version would change | `version`* | |
| `compare` | Compares versions with another environment | `with`* | |
| `start`, `stop` | Stop lets running jobs finish | | Linux, Kubernetes |
| `restart` | All instances or one | `instance` | Linux, Kubernetes |
| `redeploy` | New instances with the saved configuration | `rolling` | |
| `scale` | Number of instances | `instances`* | Kubernetes |
| `configure` | Instances, health check, automatic restart | `instances`, `health_check`, `restart_on_failure` | |
| `deploy` | Releases a version that is already stored | `version`*, `strategy`, `canary_count`, `batch_size`, `bake_seconds`, `auto_rollback` | |
| `promote` | Releases what runs in another environment | `from`*, `sha256`, and the options of `deploy` without `version` | |
| `rollback` | Returns to the version before, or to a given one | `revision` | Linux with `release`, Kubernetes with `revision` |
| `cancel-release` | Cancels an open release | `release`, `auto_rollback` | |
| `pause`, `resume` | New messages and requests, for one task or all | `task` | |
| `throttle` | Limits one Starter Task | `task`*, `max_concurrent`, `rate_per_minute` | |
| `pause-schedule`, `resume-schedule` | Timers | `task` | |
| `run-now` | Runs a Starter Task once and waits for the result | `task`*, `input` | |
| `start-task`, `stop-task` | Turns one Starter Task on or off | `task`* | |
| `replay-failed` | Runs failed jobs again | `task` | |
| `update-secrets` | Sends the values of `MINA_SECRETS_JSON` and redeploys | `apply`, `version` | |
| `move` | Moves a stopped application | `data_plane`*, `namespace` | |
| `kill` | Stops at once. Running work is lost | | |
| `undeploy` | Removes the application and its stored secrets | | Linux with `purge_data`, Kubernetes |
| `delete` | Deletes the record of an undeployed application | | |

On the Control Plane, `deployment=<ID>` selects one deployment. With `apps` set to `all`, `label=<label>` selects the applications with this label.

- A run is green only when the result is there, for example when a restarted application is healthy again.
- `status`, `health`, `logs`, `history`, `preview`, `compare`, `stop`, `kill`, `pause`, `pause-schedule` and `cancel-release` start at once. The other operations wait for a running deployment of the environment.
- When one application fails, changes such as start, scale and deploy stop there. Stop, kill, undeploy and delete go on with the others.
- Scopes, teams, change freezes and approvals of the Control Plane always apply. The pipeline cannot override them.

### From a terminal or another CI tool

```bash
export MINA_CONTROL_PLANE_URL=https://control-plane.example.internal
export MINA_DEPLOY_USERNAME=github-dev
read -rs MINA_DEPLOY_PASSWORD && export MINA_DEPLOY_PASSWORD
python CICD/scripts/mina_ops.py operations
python CICD/scripts/mina_ops.py status --environment dev --apps all
python CICD/scripts/mina_ops.py scale --environment dev --apps orders --options "instances=3" --dry-run
```

| Exit code | Meaning |
|---|---|
| 0 | Done |
| 1 | Failed |
| 2 | Wrong request. Nothing was changed |
| 3 | Refused by the Control Plane |
| 4 | Not finished in time |

### On a schedule

Another workflow can call an operation. This one stops DEV every weekday evening (UTC).

```yaml
name: Stop DEV at night
on:
  schedule: [{cron: '0 19 * * 1-5'}]
permissions: {contents: read}
jobs:
  stop:
    uses: ./.github/workflows/mina-apps-operate.yml
    with: {environment: dev, operation: stop, apps: all, reason: Night stop}
    secrets: inherit
```

## Roll back

| Target | Automatic | By hand |
|---|---|---|
| Control Plane | A failed health gate, or a failed `verify_url` | Operation `rollback`, with `revision=N` for an older version |
| Linux | A failed health check | Operation `rollback`, with `release=<version>-<hash>` for an older release |
| Kubernetes | A failed rollout | Operation `rollback`, with `revision=N` |
| All | | **MINA apps deploy** with `from_run_id` of the last good run |

A rollback returns the application and its configuration. It does not undo messages, database changes or files.

## Undeploy

| Target | Workflow | What stays |
|---|---|---|
| Control Plane | **MINA apps operate**, `undeploy` | The record, until you run `delete` |
| Linux | **MINA apps undeploy**, or `undeploy` in **MINA apps operate** | `/var/lib/mina-apps/<app>` with receipts and watermarks, unless you purge the data |
| Kubernetes | **MINA apps operate**, `undeploy` | A Secret that you created yourself |

Type the environment name as confirmation. Then remove the project from `integrations`, or set `enabled: false`. Otherwise the next push deploys it again.

## Security

- Secret values are only in GitHub environment secrets and on the target. They are never in the archive, the build artifact or the log.
- A deploy job removes its key files and rendered secrets at the end, also after an error.
- SSH accepts only hosts that are in `MINA_SSH_KNOWN_HOSTS`.
- Two deployments never change the same environment at the same time.
- Give each environment its own service account, SSH key or kubeconfig.
- Workflows have read access to the repository. Only the deploy job may write packages, for images.

## Troubleshooting

| Message | What to do |
|---|---|
| `Missing required secrets for environment 'qa': orders: db.password` | Add the name to `MINA_SECRETS_JSON` of `qa` |
| `required properties are empty for environment prod` | Set the value in `CICD/environments/prod.yaml` or in the Studio profile |
| `'x.password' is a secret property` | Remove it from the environment file and use `MINA_SECRETS_JSON` |
| `Export failed` | Fix the named problem in Studio and commit the project again |
| `python-package` in the preflight | The package index does not have the package. Check `PIP_INDEX_URL` |
| `is already stored with different content` | Raise the version in Studio, or set `MINA_BUILD_VERSIONS` to `true` |
| `is not an application of this build` | Check the spelling in `apps` and that the project is in `integrations` |
| `cannot reach the Control Plane` | Check `MINA_CONTROL_PLANE_URL` and `MINA_RUNS_ON`. Run the job again. It continues where it was |
| HTTP 423 | A change freeze is active. Wait, or ask the Technology Team |
| `did not finish within 50 minutes` | The release often waits for an approval. Approve it and run the job again, or raise `wait_minutes` |
| `needs new secrets in dev` | The new version uses a secret the deployment does not have. Add it to `MINA_SECRETS_JSON` |
| `verify_url did not answer as expected` | The application runs, but its address fails. Read the application log |
| Linux: `preflight failed` (exit 2) | The host was not changed. Install the listed items there |
| Linux: `health check failed` (exit 3) | The host returned to the release before. Read the service log in the job |
| Linux: exit 6 | Another change of the application runs on this host. Try again later |
| Kubernetes: `rollout of <app>-mina failed` | Read the log of the `preflight` init container |
| `Checksum mismatch` | The archive was changed or cut off. Build it again |

## Package versions

Each archive contains `constraints.txt` with the exact package versions of the MINA installation that
exported it. Verification, the Linux installer and the Kubernetes image install those versions, so the same
archive always gives the same packages. To use newer packages, update the exporting MINA installation and
export again. Archives of older MINA versions without this file install the newest versions that
`requirements.txt` allows.

## Limits

- **Durable state in Kubernetes:** the shipped manifests keep `MINA_DATA_DIR` in an `emptyDir`. Receipts, watermarks and stored messages are lost with the pod. Add a persistent volume, or use PostgreSQL for the message state.
- **Java connectors:** SAP, JMS, EMS and Java JDBC need Java and your vendor files on the target. The slim image has no Java. See [Container deployment](CONTAINER_DEPLOYMENT.md).
- **One-shot applications:** an application that ends by itself belongs in a systemd timer or a Kubernetes Job.
- **Several instances:** keep one instance for timers, file pollers and exclusive consumers.
- **Protected Integration Libraries:** deploy these projects from Studio to the Control Plane.
- **Data in databases:** the pipeline does not change database schemas.
