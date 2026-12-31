# Operate applications from the pipeline

Start, stop, restart, scale, roll back and undeploy applications without opening the Control
Plane, from GitHub Actions, another CI tool or a terminal.

## From GitHub

**Actions → MINA apps operate → Run workflow**

| Input | Meaning |
|---|---|
| `environment` | `dev`, `qa`, `pre` or `prod`. The approvals and secrets of that GitHub Environment apply |
| `operation` | see the table below |
| `apps` | artifact names separated by spaces or commas, or `all` (Control Plane target only). A name that is not deployed stops the run before anything changes |
| `options` | `name=value` pairs, for example `instances=3` |
| `confirm` | the environment name again; needed for `kill`, `move`, `undeploy` and `delete` |
| `reason` | written to the Control Plane audit log (default: the run number and who started it) |
| `delivery_team` | blank: the team set for the application or environment |
| `all_matches` | act on every stopped version when an application has several |
| `wait_minutes` | most minutes to wait for one application (default 10) |
| `dry_run` | show what would happen and change nothing |

The job is green only when the result is there: a start or restart waits until the application
reports healthy, a stop until no instance runs, `run-now` until the job has ended. The run
summary has a table with every application and its result.

`status`, `health`, `logs`, `history`, `preview`, `compare`, `stop`, `kill`, `pause`, `pause-schedule`
and `cancel-release` start at once, even while a deployment of the environment is running or waiting
for an approval. The other operations wait for it.

## Operations

| Operation | Does | Options (`*` required) | Linux | Kubernetes |
|---|---|---|---|---|
| `status` | state, version, instances, health | | yes | yes |
| `health` | fails when an application is not healthy (use it as a gate) | | | |
| `logs` | last log lines | `lines`, `instance` | `lines` | `lines` |
| `history` | revisions | | yes | yes |
| `preview` | what a deployment of a version would change; fails when it needs a secret the deployment does not have | `version*` | | |
| `compare` | fails when an application does not run the same version in both environments | `with*` | | |
| `start`, `stop` | stop lets work in progress finish | | yes | yes |
| `restart` | every instance, or one | `instance` | yes | yes |
| `redeploy` | replace the instances with the saved configuration | `rolling` | | |
| `scale` | number of instances | `instances*` | | yes |
| `configure` | instances, health check, automatic restart | `instances`, `health_check`, `restart_on_failure` | | |
| `deploy` | release a version that is already stored in the Control Plane | `version*`, `strategy`, `canary_count`, `batch_size`, `bake_seconds`, `auto_rollback` | | |
| `promote` | release the package that runs healthy in another environment | `from*`, `sha256`, and the options of `deploy` except `version` | | |
| `rollback` | version before, or a given one | `revision` | `release` | `revision` |
| `cancel-release` | cancel an open release | `release`, `auto_rollback` | | |
| `pause`, `resume` | new messages and HTTP requests; one task or all | `task` | | |
| `throttle` | limit one Starter Task | `task*`, `max_concurrent`, `rate_per_minute` | | |
| `pause-schedule`, `resume-schedule` | timers | `task` | | |
| `run-now` | run a Starter Task once and wait for its result | `task*`, `input` | | |
| `start-task`, `stop-task` | turn a Starter Task on or off | `task*` | | |
| `replay-failed` | run failed jobs again | `task` | | |
| `update-secrets` | send the values of `MINA_SECRETS_JSON` that the application needs, then redeploy. With `version`: store only the secrets that this version needs and the deployment does not have | `apply`, `version` | | |
| `move` | move a stopped application to another space | `data_plane*`, `namespace` | | |
| `kill` | stop at once; work in progress is lost | | | |
| `undeploy` | stop and remove the application and its stored secrets | | `purge_data` | yes |
| `delete` | delete the record of an undeployed application | | | |

On the Control Plane every operation also takes `deployment=<ID>` to act on one deployment, and
`label=<label>` with `apps: all` to act on the applications that have this label.
Linux hosts and Kubernetes have no Control Plane, so only the marked operations exist there.
Values with spaces need quotes: `task='Orders main' input='{"id": 1}'`.

What happens when one application fails: start, restart, scale, deploy and other changes stop
there, and the rest is listed as *not attempted*, so a problem does not spread. Stop, kill,
undeploy and delete go on with the others.

## Preview, promote and compare

The usual way to QA and beyond, without building again:

```bash
python CICD/scripts/mina_ops.py preview --environment qa --apps orders --options "version=1.4.0"
python CICD/scripts/mina_ops.py promote --environment qa --apps orders --options "from=dev"
python CICD/scripts/mina_ops.py compare --environment qa --apps all    --options "with=dev"
```

- `preview` lists the version, new and removed tasks, tasks with other activities, and secrets that are
  new or no longer used. With `--dist dist` instead of `version` it reads a build on this machine.
  Changed property values are not listed.
- `promote` takes the version from the other environment, and refuses it when it is not healthy there or
  when several versions run. `sha256=` also checks that it is the package you tested. Approvals, change
  freezes and the rollout of this environment apply as for every release. The service account must be
  able to see both environments. The first deployment goes through **MINA apps deploy**.
- `compare` is a gate for a schedule: exit code 1 when versions differ, or when an application is
  missing or stopped in one of the environments.

## What is not possible from the pipeline

The tool uses the same API as the console. Scopes, delivery teams, change freezes, protected
environments and approvals apply, and there is no option to override them. A refused operation
says why and ends with exit code 3.

## Sign-in

The same `MINA_CONTROL_PLANE_URL`, `MINA_DEPLOY_USERNAME` and `MINA_DEPLOY_PASSWORD` as the
deployment ([GITHUB_SETUP.md](GITHUB_SETUP.md)). The service account needs these scopes for the
environment:

| Scope | For |
|---|---|
| `read` | status, health, logs, history |
| `operate` | start, stop, restart, kill, tasks, pause, throttle, schedules, run-now, replay |
| `deploy` | deploy, rollback, scale, configure, redeploy, move, undeploy, delete |
| `secrets` | update-secrets (with `deploy` for the redeploy) |

## From a terminal or another CI tool

`CICD/scripts/mina_ops.py` needs only Python 3.9 or later (and PyYAML to read the environment
file; without it pass `--profile` and `--team`).

```bash
export MINA_CONTROL_PLANE_URL=https://control-plane.example.internal
export MINA_DEPLOY_USERNAME=github-dev
read -rs MINA_DEPLOY_PASSWORD && export MINA_DEPLOY_PASSWORD

python CICD/scripts/mina_ops.py operations                     # all operations and options
python CICD/scripts/mina_ops.py status  --environment dev --apps all
python CICD/scripts/mina_ops.py scale   --environment dev --apps orders --options "instances=3" --dry-run
python CICD/scripts/mina_ops.py restart --environment dev --apps "orders billing" --json result.json
```

Exit codes: 0 done, 1 failed, 2 wrong request (nothing was changed), 3 refused by the Control
Plane, 4 not finished in time.

For the other targets, or to let the environment file choose the target:

```bash
MINA_ENV=dev MINA_OPERATION=restart MINA_OPERATE_APPS="orders" bash CICD/scripts/operate.sh
MINA_LINUX_HOSTS="app01 app02" bash CICD/linux/app-linux.sh stop orders
bash CICD/kubernetes/app-k8s.sh scale mina-dev orders          # MINA_INSTANCES=3
```

While an operation waits for its result it also survives a restart of the Control Plane: it goes on
asking until the time is over.

Linux hosts prepared before December 2026 need `bootstrap-host.sh` once more: the installer there
does not know `start`, `stop`, `restart` and `logs` yet.

## On a schedule

Another workflow can call the operation, for example to stop DEV at night. Put it on the default
branch as `.github/workflows/dev-night.yml`:

```yaml
name: Stop DEV at night
on:
  schedule: [{cron: '0 19 * * 1-5'}]   # UTC
permissions: {contents: read}
jobs:
  stop:
    uses: ./.github/workflows/mina-apps-operate.yml
    with: {environment: dev, operation: stop, apps: all, reason: Night stop}
    secrets: inherit
```
