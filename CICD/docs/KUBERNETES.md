# Deploy MINA applications to Kubernetes

Each application becomes a Deployment `<app>-mina` (plus Service `<app>-mina`, ConfigMap
`<app>-mina-runtime-<hash>` and Secret `<app>-mina-secrets-<hash>`) in the namespace of its
environment overlay. Several applications can share a namespace.

## Building blocks

| File | Purpose |
|---|---|
| `kubernetes/Dockerfile` | `python:3.11-slim` image: unpacks the archive, installs its `requirements.txt` into `/opt/venv` in the exact versions of its `constraints.txt` (the same archive always gives the same packages), runs as UID 10001, `ENTRYPOINT python -I /opt/mina-app/run.py` |
| `kubernetes/healthcheck.py` | probe: `MINA_CICD_HEALTH_URL` (app route answers < 500) → `MINA_HEALTH_PORT` (`/ready`) → `MINA_CICD_HEALTH_TCP_PORT` → `run.py` process alive. Liveness asks `/live` when `MINA_HEALTH_PORT` is set |
| `kubernetes/base/` | Deployment with a `preflight` init container (`run.py --check --environment $(MINA_ENVIRONMENT)`), startup/readiness/liveness probes, resource limits, read-only root FS, Service, runtime ConfigMap generator |
| `kubernetes/overlays/<env>/` | namespace `mina-<env>`, resource sizing, `mina.io/environment` label |
| `kubernetes/deploy-k8s.sh` | builds/pushes the image, layers a per-app kustomization, applies, waits, undoes on failure |

The simplest probe is the health port of the engine: set `runtime.MINA_HEALTH_PORT: "8081"` (a port
that no listener uses). It works for every application, HTTP or event-driven. The pod is ready when
all starters run and their HTTP listeners are open. During shutdown it is no longer ready but still
alive, so running jobs can finish. Alternatives are `apps.<app>.health_url` (for example
`http://127.0.0.1:8787/orders/health`) and `runtime.MINA_CICD_HEALTH_TCP_PORT: "8787"`. Without
any of them the probe checks that the process runs. The preflight init container proves dependencies
and secrets before the pod starts.

HTTP listeners must bind `0.0.0.0`: set `runtime.MINA_HTTP_HOST: 0.0.0.0` and
`MINA_HTTP_PORT: "8787"` (the Service targets port `http` = 8787).

## One-time cluster setup

```bash
kubectl create namespace mina-dev      # and mina-qa, mina-pre, mina-prod
# Deployer identity for the pipeline, limited to the namespace
kubectl -n mina-dev create serviceaccount mina-deployer
kubectl -n mina-dev create rolebinding mina-deployer --clusterrole=edit --serviceaccount=mina-dev:mina-deployer
kubectl -n mina-dev create token mina-deployer --duration=8760h   # put into a kubeconfig, base64 it into MINA_KUBECONFIG
# Private registry: create an imagePullSecret and add it to the default ServiceAccount
kubectl -n mina-dev create secret docker-registry mina-registry --docker-server=ghcr.io --docker-username=... --docker-password=...
kubectl -n mina-dev patch serviceaccount default -p '{"imagePullSecrets":[{"name":"mina-registry"}]}'
```

For `secret_mode: external` (default for PROD) create `<app>-secrets` with a `secrets.json`
key, for example with External Secrets Operator or:

```bash
kubectl -n mina-prod create secret generic orders-secrets --from-file=secrets.json=/secure/orders-prod.json
```

Set `deploy.target: kubernetes` in the environment file (or the `MINA_DEPLOY_TARGET`
variable) and the variables in [GITHUB_SETUP.md](GITHUB_SETUP.md).

## What an automatic deployment does

For every application in `dist/`:

1. Verify the archive SHA-256.
2. Image `<MINA_IMAGE_REPOSITORY>/<app>:<version>-<sha12>`: reused when the tag exists (DEV
   builds and pushes it, QA/PRE/PROD reuse the same image), otherwise built from
   `kubernetes/Dockerfile` and pushed. The manifest pins the image **by digest**.
3. Render a temporary kustomization over `overlays/<overlay>`: `namePrefix: <app>-`,
   instance labels (also in selectors), the runtime ConfigMap from `runtime-<env>.env`, the
   Secret from `MINA_SECRETS_JSON` (`generate`) or a reference to `<app>-secrets`
   (`external`), and the replica count. A copy with Secret data redacted is uploaded as the
   `mina-manifests-<env>` artifact.
4. `kubectl apply -k`, then `kubectl rollout status deployment/<app>-mina --timeout <rollout_timeout>`.
   The rolling update uses `maxUnavailable: 0`, so old pods serve until new pods are ready.
5. If the rollout fails: print pod state and logs, `kubectl rollout undo`, wait for the
   previous revision, fail the job. (First revision: scaled to 0.)

ConfigMap and Secret names carry a content hash, so every revision keeps its own
configuration and `rollout undo` restores image, configuration and secrets together. Old
hashed ConfigMaps/Secrets are not deleted automatically; clean them up periodically
(`kubectl -n <ns> get cm,secret -l mina.io/app=<app>`).

## Manual deployment

```bash
python CICD/scripts/mina_export.py export --project integrations/orders.json --output-dir dist
python CICD/scripts/mina_export.py verify --dist dist --install-requirements /tmp/mina-check
umask 077; python CICD/scripts/mina_export.py secrets --dist dist --environment qa \
  --secrets-file /secure/orders-qa.json --out-dir /tmp/mina-secrets
docker login ghcr.io
MINA_IMAGE_REPOSITORY=ghcr.io/acme/mina-apps MINA_SECRETS_DIR=/tmp/mina-secrets \
  bash CICD/kubernetes/deploy-k8s.sh dist qa
# Render only, no build/apply:
MINA_DRY_RUN=true MINA_RENDER_DIR=/tmp/rendered bash CICD/kubernetes/deploy-k8s.sh dist qa
```

Or step by step:

```bash
mkdir ctx && cp dist/orders/orders-1.4.0-on-prem.pympkg ctx/application.pympkg && cp CICD/kubernetes/healthcheck.py ctx/
docker build -f CICD/kubernetes/Dockerfile -t ghcr.io/acme/mina-apps/orders:1.4.0 ctx && docker push ghcr.io/acme/mina-apps/orders:1.4.0
docker run --rm -e MINA_SECRET_VALUES='{}' ghcr.io/acme/mina-apps/orders:1.4.0 --check --environment qa
# create a kustomization like the one deploy-k8s.sh prints in MINA_RENDER_DIR, then
kubectl apply -k ./orders-qa && kubectl -n mina-qa rollout status deployment/orders-mina
```

## Operate and roll back

```bash
kubectl -n mina-prod get deploy,pods -l mina.io/app=orders
kubectl -n mina-prod logs deployment/orders-mina -c preflight     # dependency/secret check
kubectl -n mina-prod logs deployment/orders-mina -f
kubectl -n mina-prod rollout history deployment/orders-mina
CICD/kubernetes/rollback-k8s.sh mina-prod orders [revision]
CICD/kubernetes/app-k8s.sh stop mina-prod orders       # scales to 0 and remembers the number of pods
CICD/kubernetes/app-k8s.sh start mina-prod orders      # the same number again, waits until ready
CICD/kubernetes/app-k8s.sh undeploy mina-prod orders   # everything the deployment created
```

From GitHub: **MINA apps operate** (see [OPERATIONS.md](OPERATIONS.md)). A Secret you created yourself
(`secret_mode: external`) stays after `undeploy`.

## Durable state

`MINA_DATA_DIR` (`/var/lib/mina`) is an `emptyDir`. Receipts for duplicate checks, watermarks, message
stores and SAP transaction IDs are lost when the pod is replaced. For applications that use them:

- one replica: replace the `state` volume of `base/deployment.yaml` with a PersistentVolumeClaim in the
  overlay, and use the strategy `Recreate`, because two pods must not write the same SQLite files;
- several replicas: keep the message state in PostgreSQL. Add `MINA_MESSAGE_STATE_POSTGRES_DSN` to the
  container from a Secret. Never put it into `runtime`, which is a plain ConfigMap.

## Applications that need Java or vendor drivers

The slim image has no Java. For JMS/EMS client acknowledgement, SAP JCo or Java JDBC, build
the MINA runtime image (`docker build --target runtime -f Dockerfile.python-agent -t mina-runtime:<v> .`)
and the application image with `deploy/Dockerfile.application` as in
[docs/CONTAINER_DEPLOYMENT.md](../../docs/CONTAINER_DEPLOYMENT.md); mount licensed JARs under
`/opt/mina/drivers`. Use that image name in `MINA_IMAGE_REPOSITORY` and skip the build step
(push the tag `<version>-<sha12>` yourself before the pipeline runs; existing tags are reused).

## Scaling

Replicas default to 1. Increase `deploy.kubernetes.replicas` (or `apps.<app>.replicas`) only
after qualifying the connectors: HTTP listeners scale behind the Service; Kafka consumer
groups scale up to the partition count; schedulers, file pollers and exclusive JMS/AMQP
consumers must stay at 1.
