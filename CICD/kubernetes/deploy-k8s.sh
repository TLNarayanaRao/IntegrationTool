#!/usr/bin/env bash
# Build, push and roll out exported MINA applications to Kubernetes.
#
#   CICD/kubernetes/deploy-k8s.sh <dist-dir> <environment>
#
# For every application in <dist-dir> (output of mina_export.py export):
#   1. verify the archive checksum;
#   2. build the image from CICD/kubernetes/Dockerfile unless the tag
#      <version>-<sha12> already exists in the registry, then push it;
#   3. render a per-app kustomization on top of overlays/<overlay>
#      (namePrefix <app>-, image pinned by digest, runtime ConfigMap, Secret);
#   4. kubectl apply, wait for `kubectl rollout status`, and run
#      `kubectl rollout undo` automatically when the rollout fails.
#
# Environment:
#   MINA_IMAGE_REPOSITORY   registry/repository prefix, e.g. ghcr.io/acme/mina-apps (required)
#   MINA_SECRETS_DIR        folder with <app>.json from `mina_export.py secrets` (secret_mode generate)
#   MINA_KUBE_CONTEXT       optional kubectl context
#   MINA_APPS               optional space separated subset of apps
#   MINA_DRY_RUN            true: render manifests (kubectl kustomize) without building or applying
#   MINA_RENDER_DIR         keep rendered (secret-free) manifests here for review/artifacts
set -Eeuo pipefail

DIST="${1:?usage: deploy-k8s.sh <dist-dir> <environment>}"
ENVIRONMENT="${2:?usage: deploy-k8s.sh <dist-dir> <environment>}"
[[ "$ENVIRONMENT" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || { echo "invalid environment" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
DIST="$(cd "$DIST" && pwd)"
REPOSITORY="${MINA_IMAGE_REPOSITORY:-}"
SECRETS_DIR="${MINA_SECRETS_DIR:-}"
DRY_RUN="${MINA_DRY_RUN:-false}"
KUBECTL=(kubectl)
if [[ -n "${MINA_KUBE_CONTEXT:-}" ]]; then KUBECTL+=(--context "$MINA_KUBE_CONTEXT"); fi

die() { echo "ERROR: $*" >&2; exit 1; }
command -v kubectl >/dev/null || die "kubectl is required"
[[ -f "$DIST/releases.json" ]] || die "$DIST/releases.json not found; run the export first"
# MINA_APPS may be separated by spaces, commas or new lines. A name that is not in this build is an
# error: a misspelled name used to deploy nothing and still end green.
read -r -a wanted_apps <<< "$(tr ',\n\t' '   ' <<< "${MINA_APPS:-}")"
for name in "${wanted_apps[@]}"; do
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ && -f "$DIST/$name/release.json" ]] \
    || die "'$name' in MINA_APPS is not an application of this build; it has: $(cd "$DIST" && for item in */release.json; do printf '%s ' "${item%/*}"; done)"
done
MINA_APPS="${wanted_apps[*]}"
if [[ "$DRY_RUN" != true ]]; then
  [[ -n "$REPOSITORY" ]] || die "set MINA_IMAGE_REPOSITORY (e.g. ghcr.io/<org>/mina-apps)"
  command -v docker >/dev/null || die "docker is required to build the image"
fi

relpath() { python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]).replace(os.sep, "/"))' "$1" "$2"; }

build_image() {  # build_image <app_dir> <image:tag> -> prints image@digest
  # set -e does not apply here (the caller handles the failure), so every step is checked: a failed
  # build used to continue and deploy a manifest without an image.
  local app_dir="$1" image="$2" context
  if docker manifest inspect "$image" >/dev/null 2>&1; then
    echo "   image $image already exists; reusing it" >&2
    docker pull --quiet "$image" >/dev/null || return 1
  else
    context="$(mktemp -d)" || return 1
    cp "$app_dir/$MINA_ARCHIVE" "$context/application.pympkg" || return 1
    cp "$HERE/healthcheck.py" "$context/healthcheck.py" || return 1
    if ! docker build --pull -f "$HERE/Dockerfile" -t "$image" \
      --build-arg "MINA_APP=$MINA_APP" --build-arg "MINA_VERSION=$MINA_VERSION" \
      --build-arg "MINA_ARCHIVE_SHA256=$MINA_ARCHIVE_SHA256" \
      --build-arg "MINA_SOURCE_COMMIT=${GITHUB_SHA:-unknown}" "$context" >&2; then
      rm -rf "$context"
      return 1
    fi
    rm -rf "$context"
    docker push --quiet "$image" >&2 || return 1
  fi
  docker inspect --format '{{index .RepoDigests 0}}' "$image"
}

deploy_app() {
  local app_dir="$1" env_file overlay namespace tag image pinned work deployment timeout mode replicas revision
  env_file="$app_dir/deploy-$ENVIRONMENT.env"
  [[ -f "$env_file" ]] || die "$env_file not found; was the app exported for $ENVIRONMENT?"
  # shellcheck disable=SC1090
  source "$env_file"
  if [[ -n "${MINA_APPS:-}" && " $MINA_APPS " != *" $MINA_APP "* ]]; then echo "skip $MINA_APP"; return 0; fi
  if [[ "${MINA_APP_ENABLED:-true}" != true ]]; then echo "skip $MINA_APP (disabled for $ENVIRONMENT)"; return 0; fi
  overlay="$HERE/overlays/${MINA_KUBERNETES_OVERLAY:-$ENVIRONMENT}"
  [[ -f "$overlay/kustomization.yaml" ]] || die "overlay not found: $overlay"
  namespace="${MINA_KUBERNETES_NAMESPACE:?deploy.kubernetes.namespace is not set}"
  timeout="${MINA_KUBERNETES_ROLLOUT_TIMEOUT:-300s}"
  mode="${MINA_KUBERNETES_SECRET_MODE:-generate}"
  replicas="${MINA_KUBERNETES_REPLICAS:-1}"
  [[ "$replicas" =~ ^[0-9]{1,3}$ ]] || die "invalid replicas $replicas"
  (cd "$app_dir" && sha256sum --check --strict --status "$MINA_ARCHIVE.sha256") || die "checksum mismatch for $MINA_ARCHIVE"
  tag="${MINA_VERSION}-${MINA_ARCHIVE_SHA256:0:12}"
  deployment="$MINA_APP_NAME-mina"
  echo "== $MINA_APP -> namespace $namespace (overlay $(basename "$overlay"), replicas $replicas, secrets $mode)"

  work="$(mktemp -d)"
  # EXIT, not RETURN: this runs in a subshell, and die would leave the rendered secrets behind.
  # shellcheck disable=SC2064
  trap "rm -rf -- '$work'" EXIT
  chmod 700 "$work"
  cp "$app_dir/runtime-$ENVIRONMENT.env" "$work/runtime.env"
  if [[ "$DRY_RUN" == true ]]; then
    pinned="${REPOSITORY:-registry.example.invalid/mina-apps}/$MINA_APP_NAME:$tag"
  else
    pinned="$(build_image "$app_dir" "$REPOSITORY/$MINA_APP_NAME:$tag")" || die "building or pushing the image of $MINA_APP failed; nothing was applied"
    [[ "$pinned" == *@sha256:* ]] || die "the registry returned no digest for $REPOSITORY/$MINA_APP_NAME:$tag; nothing was applied"
  fi
  {
    echo "apiVersion: kustomize.config.k8s.io/v1beta1"
    echo "kind: Kustomization"
    echo "namespace: $namespace"
    echo "namePrefix: $MINA_APP_NAME-"
    echo "resources:"
    echo "  - $(relpath "$overlay" "$work")"
    echo "labels:"
    echo "  - pairs:"
    echo "      app.kubernetes.io/instance: $MINA_APP_NAME"
    echo "      app.kubernetes.io/version: \"$MINA_VERSION\""
    echo "    includeSelectors: false"
    echo "    includeTemplates: true"
    echo "  - pairs:"
    echo "      mina.io/app: $MINA_APP_NAME"
    echo "    includeSelectors: true"
    echo "commonAnnotations:"
    echo "  mina.io/archive-sha256: \"$MINA_ARCHIVE_SHA256\""
    echo "images:"
    if [[ "$pinned" == *@sha256:* ]]; then
      echo "  - name: mina-app-image"
      echo "    newName: ${pinned%@*}"
      echo "    digest: ${pinned#*@}"
    else
      echo "  - name: mina-app-image"
      echo "    newName: ${pinned%:*}"
      echo "    newTag: \"${pinned##*:}\""
    fi
    echo "configMapGenerator:"
    echo "  - name: mina-runtime"
    echo "    behavior: replace"
    echo "    envs: [runtime.env]"
    echo "patches:"
    echo "  - target: {kind: Deployment, name: mina}"
    echo "    patch: |-"
    echo "      - op: replace"
    echo "        path: /spec/replicas"
    echo "        value: $replicas"
    if [[ "$mode" == external ]]; then
      echo "      - op: replace"
      echo "        path: /spec/template/spec/volumes/0/secret/secretName"
      echo "        value: $MINA_APP_NAME-secrets"
    fi
    if [[ "$mode" == generate ]]; then
      echo "secretGenerator:"
      echo "  - name: mina-secrets"
      echo "    files: [secrets.json]"
    fi
  } > "$work/kustomization.yaml"
  case "$mode" in
    generate)
      if [[ -n "$SECRETS_DIR" && -f "$SECRETS_DIR/$MINA_APP.json" ]]; then
        install -m 600 "$SECRETS_DIR/$MINA_APP.json" "$work/secrets.json" || die "cannot read the secrets of $MINA_APP"
      else
        printf '{}' > "$work/secrets.json"
      fi ;;
    external) ;;
    *) die "secret_mode must be generate or external" ;;
  esac

  if [[ -n "${MINA_RENDER_DIR:-}" ]]; then  # Review copy without the Secret data.
    mkdir -p "$MINA_RENDER_DIR"
    "${KUBECTL[@]}" kustomize "$work" | python3 -c '
import sys, yaml
docs = [d for d in yaml.safe_load_all(sys.stdin) if d]
for d in docs:
    if d.get("kind") == "Secret":
        d["data"] = {k: "<redacted>" for k in (d.get("data") or {})}
yaml.safe_dump_all(docs, sys.stdout, sort_keys=False)' > "$MINA_RENDER_DIR/$MINA_APP-$ENVIRONMENT.yaml" \
      || die "the manifests of $MINA_APP cannot be rendered"
  fi
  if [[ "$DRY_RUN" == true ]]; then
    "${KUBECTL[@]}" kustomize "$work" >/dev/null || die "the manifests of $MINA_APP cannot be rendered"
    echo "   rendered OK (dry run)"
    return 0
  fi

  "${KUBECTL[@]}" get namespace "$namespace" >/dev/null || die "namespace $namespace does not exist (create it once; see CICD/docs/KUBERNETES.md)"
  if [[ "$mode" == external ]]; then
    "${KUBECTL[@]}" -n "$namespace" get secret "$MINA_APP_NAME-secrets" >/dev/null \
      || die "secret $namespace/$MINA_APP_NAME-secrets not found (secret_mode external)"
  fi
  # Without this check a refused change waited for the old rollout, found it healthy and ended green.
  "${KUBECTL[@]}" apply -k "$work" >/dev/null || die "the cluster refused the manifests of $MINA_APP"
  echo "   applied; waiting for rollout of deployment/$deployment (timeout $timeout)"
  if "${KUBECTL[@]}" -n "$namespace" rollout status "deployment/$deployment" --timeout "$timeout"; then
    echo "OK $MINA_APP $tag in $namespace"
    return 0
  fi
  echo "ERROR: rollout of $deployment failed; recent pod state:" >&2
  "${KUBECTL[@]}" -n "$namespace" get pods -l "mina.io/app=$MINA_APP_NAME" -o wide >&2 || true
  "${KUBECTL[@]}" -n "$namespace" logs "deployment/$deployment" --all-containers --tail 40 >&2 || true
  revision="$("${KUBECTL[@]}" -n "$namespace" get "deployment/$deployment" -o jsonpath='{.metadata.annotations.deployment\.kubernetes\.io/revision}')" || revision=""
  if [[ "$revision" =~ ^[0-9]+$ ]] && ((revision > 1)); then
    echo "   kubectl rollout undo deployment/$deployment" >&2
    "${KUBECTL[@]}" -n "$namespace" rollout undo "deployment/$deployment"
    "${KUBECTL[@]}" -n "$namespace" rollout status "deployment/$deployment" --timeout "$timeout" || echo "WARNING: previous revision is not healthy either" >&2
  else
    echo "   first revision: scaling deployment/$deployment to 0" >&2
    "${KUBECTL[@]}" -n "$namespace" scale "deployment/$deployment" --replicas 0 || true
  fi
  return 1
}

status=0
shopt -s nullglob
for app_dir in "$DIST"/*/; do
  [[ -f "$app_dir/release.json" ]] || continue
  ( deploy_app "${app_dir%/}" ) || status=1
done
exit "$status"
