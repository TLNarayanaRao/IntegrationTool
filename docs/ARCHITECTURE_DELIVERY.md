# Delivery architecture (CI/CD)

The pipeline builds one archive for each application. It holds the settings profiles of all environments, so the same file can run in each of them.

![Pipeline](diagram:pipeline)

## Workflows

| Workflow | Starts | Does |
|---|---|---|
| `mina-apps-ci` | pull request | Checks scripts and overlays, exports every project for all environments, runs the preflight check of each archive |
| `mina-apps-deploy` | push to `main`, release, or by hand | Push: builds once, then DEV and QA. Release: builds once with the version of the release, then PRE and PROD. By hand: builds, or takes the archive of an earlier run |
| `mina-apps-deploy-environment` | called by the one above | Deploys the archives to one environment |
| `mina-apps-operate` | by hand | Status, logs, start, stop, restart, scale, rollback, replay, compare and more |
| `mina-apps-undeploy` | by hand | Removes applications from Linux hosts. The operate workflow does it for the other targets |

## Rules built into the pipeline

- **Build once.** The archives and their SHA-256 checksums are stored with the run. Each environment checks them before use. A release is a new build of the released commit. To bring the exact file that QA tested to PRE and PROD, start the workflow by hand with `from_run_id`, or use the operation `promote` with the Control Plane.
- **Approvals belong to GitHub Environments.** PROD waits for the reviewers of that environment.
- **Secrets belong to one environment.** The pipeline stops before it changes anything when a required secret is missing.
- **One deployment at a time** for each environment.
- **Failure goes back.** Every target has a health check and returns to the earlier version.

## Targets

| Target | How it deploys | How it goes back |
|---|---|---|
| Control Plane | Uploads the package, deploys into the space of a delivery team with a service account; canary, staged or all at once | Gates of the rollout |
| Linux | Copies over SSH; release folders and systemd | The `current` link returns to the earlier release |
| Kubernetes | Image for each application, pinned by digest; Kustomize overlay for each environment | `kubectl rollout undo` |

## Linux installation in detail

![Installer on a Linux host](diagram:linux-install)

```
/opt/mina-apps/<application>/releases/<version>-<hash>/   unpacked archive and virtual environment
/opt/mina-apps/<application>/current                      link to the active release
mina-app@<application>.service                            hardened systemd unit
```

## Kubernetes objects

| Object | Purpose |
|---|---|
| Deployment | Pods as user 10001 with a read-only root file system; a preflight container checks the application first; no pod is removed before a new one is ready |
| Service | Ports of the listeners |
| ConfigMap and Secret | Settings; the name contains a hash of the content, so a change starts a rollout |
| Probes | startup, readiness and liveness. They use the operations port when `MINA_HEALTH_PORT` is set, otherwise a route or port of the application, or the process itself |

The default state volume is `emptyDir`. It is lost with the pod. Use a persistent volume, PostgreSQL or Redis when the application keeps durable state.

## Container images

| File | Image | Base |
|---|---|---|
| `Dockerfile` | Studio in a browser | Python 3.12 slim, built with Node 24 |
| `Dockerfile.administrator` | Control Plane | Python 3.12 slim |
| `Dockerfile.python-agent` | Agent and runtime with Java bridge | Python 3.12 slim, Java 17 |
| `CICD/kubernetes/Dockerfile` | One application | Python 3.11 slim |

All images run as user 10001, not as root. The step-by-step guide is [CI/CD pipeline](CICD_PIPELINE.md).
