# GitHub setup for MINA application delivery

Do this once per repository. Everything below is configured under
**Settings → Environments** and **Settings → Secrets and variables → Actions**. Never put
secret values in workflow files, environment YAML files or project JSON.

## 1. Workflows

The live workflows are `.github/workflows/mina-apps-ci.yml`, `mina-apps-deploy.yml` and
`mina-apps-deploy-environment.yml`, with `mina-apps-operate.yml` and `mina-apps-undeploy.yml` for
deployed applications (copies in `CICD/github-workflows/`). They use pinned major
versions of `actions/checkout@v4`, `actions/setup-python@v5`, `actions/upload-artifact@v4`,
`actions/download-artifact@v4` and `docker/login-action@v3`. Organizations that require SHA
pinning can replace the tags with commit SHAs (as `python-dependency-audit.yml` does).

Permissions are least-privilege: `contents: read` by default, `actions: read` only for the
build job (to reuse an earlier run's artifact) and `packages: write` only for deploy jobs
(to push images to GHCR). Each environment has its own concurrency group
(`mina-apps-deploy-<env>`), so two deployments never run against the same environment at the
same time. GitHub keeps one queued run for each group: a third run replaces the one that waits.

## 2. Environments

Create four environments with exactly these names: `dev`, `qa`, `pre`, `prod`.

| Environment | Protection rules (recommended) |
|---|---|
| `dev` | deployment branches: `main` |
| `qa` | deployment branches: `main`; optional reviewer |
| `pre` | **required reviewers** (release managers); deployment branches and tags: `main`, `v*`; prevent self-review |
| `prod` | **required reviewers** (change approvers); deployment tags: `v*`; optional wait timer; prevent self-review |

A job that targets `pre` or `prod` pauses until a reviewer approves it in the run page.

## 3. Repository variables (all optional)

| Variable | Default | Purpose |
|---|---|---|
| `MINA_PROJECTS` | `integrations/**/*.json` | space separated globs of Studio projects |
| `MINA_BUILD_VERSIONS` | off | `true` gives every build its own version (`1.4.0-build.57`), needed when each push is deployed through the Control Plane |
| `MINA_RUNS_ON` | `"ubuntu-24.04"` | JSON runner label(s) for deploy jobs, e.g. `["self-hosted","linux","mina-deploy"]` when on-prem hosts are only reachable from inside the network |

## 4. Per-environment secrets and variables

Set these on **each** environment (`dev`, `qa`, `pre`, `prod`) with that environment's values.

Always:

| Name | Kind | Value |
|---|---|---|
| `MINA_SECRETS_JSON` | secret | JSON object of application secrets keyed by the names in `release.json → requiredSecrets` (`{}` when none) |
| `MINA_DEPLOY_TARGET` | variable, optional | `control-plane` (default in the shipped YAML), `linux` or `kubernetes`; overrides `deploy.target` in the YAML |
| `MINA_ENVIRONMENT_URL` | variable, optional | link shown on the deployment |

On-prem Linux (`linux`):

| Name | Kind | Value |
|---|---|---|
| `MINA_LINUX_HOSTS` | variable | `app01.dev.example.internal app02.dev.example.internal` |
| `MINA_SSH_PRIVATE_KEY` | secret | private key (ed25519) of the deploy user; its public key is installed by `bootstrap-host.sh` |
| `MINA_SSH_KNOWN_HOSTS` | variable | output of `ssh-keyscan -t ed25519 <host>` for every host (strict host key checking) |
| `MINA_SSH_USER` | variable, optional | default `mina-deploy` |
| `MINA_SSH_PORT` | variable, optional | default `22` |

Kubernetes (`kubernetes`):

| Name | Kind | Value |
|---|---|---|
| `MINA_KUBECONFIG` | secret | base64 of a kubeconfig for a namespace-scoped deployer ServiceAccount (`base64 -w0 kubeconfig`) |
| `MINA_IMAGE_REPOSITORY` | variable | e.g. `ghcr.io/<org>/mina-apps` |
| `MINA_REGISTRY` | variable, optional | default `ghcr.io` |
| `MINA_REGISTRY_USERNAME` / `MINA_REGISTRY_PASSWORD` | secrets, optional | for registries other than GHCR (GHCR uses the workflow token) |
| `MINA_KUBE_CONTEXT` | variable, optional | context in the kubeconfig |

MINA Control Plane (`control-plane`, the default):

1. In the Control Plane open **Security & access → Service accounts** and create one account for
   each environment. Give it a username such as `github-dev`, the scope `read`, and for that
   environment `deploy` and `operate` (start, stop, restart and the other operations of
   [OPERATIONS.md](OPERATIONS.md)). Add `secrets` when first deployments or `update-secrets` send
   secrets. An environment-specific entry replaces the general scopes for that environment.
2. Choose its team. An account of the Technology Team can deploy to every delivery team's space.
   An account of a delivery team can deploy to that team's space only.
3. Store the username and the token shown once as the two secrets below. The pipeline sends them
   with HTTP Basic, from a private file that is never on a command line or in the log.

| Name | Kind | Value |
|---|---|---|
| `MINA_CONTROL_PLANE_URL` | variable | HTTPS base URL reachable from the runner |
| `MINA_DEPLOY_USERNAME` | secret (or variable) | username of the service account |
| `MINA_DEPLOY_PASSWORD` | secret | token of the service account (`mina-sa_…`) |
| `MINA_CONTROL_PLANE_KEY` | secret, older setups | the token alone; used only when no username and password are set |
| `MINA_ALLOW_HTTP` | variable, optional | `1` accepts an `http://` URL on an isolated network; the password then travels unencrypted |
| `MINA_TEAM_ID` | variable, optional | delivery team that receives the applications (see below) |
| `MINA_CONTROL_PLANE_MODE` | variable, optional | `release` (default, CI release API) or `deploy` (legacy); overrides `deploy.control_plane.mode` |
| `MINA_DATA_PLANE` / `MINA_NAMESPACE` | variables, optional | space for the first deployment of an app; not needed when the team has exactly one space |
| `MINA_CONTROL_PLANE_CREATE_DATA_PLANE` / `MINA_CONTROL_PLANE_CREATE_NAMESPACE` | variables, optional | older names of the two above; they win when both are set |
| `MINA_VERIFY_ROLLBACK` | variable, optional | `false`: when an application's `verify_url` fails, only report it; default `true` returns to the version before |
| `MINA_CAPABILITY_ID` | variable, optional | deploy mode only: target capability |

**Which delivery team receives an application.** The first one that is set wins:

1. The **delivery_team** input of a manual run.
2. `apps.<app>.delivery_team` in `CICD/environments/<env>.yaml`.
3. The variable `MINA_TEAM_ID`.
4. `deploy.control_plane.delivery_team` in the same YAML file.
5. The team of the service account.

```yaml
apps:
  orders-api:
    delivery_team: orders-team
    data_plane: linux-dev-1     # only when the team has several spaces
    namespace: orders
```

Before anything is uploaded, the pipeline checks that the account may deploy for the team and that
the team owns the space. If not, the job stops and names the spaces the team can use.

In release mode the Control Plane decides how to deploy: an environment covered by a
**Promotions → Pipeline** stage gets a promotion request with that stage's approvals (the
job waits while it is `PENDING_APPROVAL`), otherwise running deployments are upgraded with a
staged rollout and automatic rollback; change freezes fail the job with HTTP 423. Bind the
Control Plane package environments `dev`, `qa`, `pre`, `prod` to the profiles in
`CICD/environments/*.yaml`. GitHub Environment approvals and Control Plane approvals can be
used together or you can rely on one of them. See `docs/LINUX_SETUP.md` → *Delivery*.

With the GitHub CLI:

```bash
gh api -X PUT repos/<org>/<repo>/environments/prod   # then add reviewers in the UI
gh secret set MINA_SECRETS_JSON --env prod < prod-secrets.json
gh variable set MINA_CONTROL_PLANE_URL --env prod --body "https://control-plane.example.internal"
gh secret set MINA_DEPLOY_USERNAME --env prod        # asks for the value
gh secret set MINA_DEPLOY_PASSWORD --env prod        # asks for the value
gh secret set MINA_SSH_PRIVATE_KEY --env prod < ~/.ssh/mina_prod_deploy
gh variable set MINA_LINUX_HOSTS --env prod --body "app01.prod.example.internal app02.prod.example.internal"
gh variable set MINA_SSH_KNOWN_HOSTS --env prod --body "$(ssh-keyscan -t ed25519 app01.prod.example.internal app02.prod.example.internal)"
```

## 5. First run

1. Commit a project under `integrations/` and open a pull request. **MINA apps CI** exports
   it and uploads `mina-apps-pr-<n>`. Download it and check `release.json` (required secret
   names per environment) and the archive's `README.md`.
2. Fill `MINA_SECRETS_JSON` for `dev` with those names.
3. Merge. **MINA apps deploy** builds once, deploys DEV, then QA.
4. Publish a Release `v1.0.0` on the commit QA approved. Approve PRE, verify, approve PROD.
5. To promote a specific earlier build instead of rebuilding, run the workflow manually with
   `from_run_id` set to that run's ID.

Use **dry_run** in a manual run to verify secrets and render manifests without touching a
target.
