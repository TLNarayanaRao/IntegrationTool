#!/usr/bin/env bash
# Roll a MINA application back to a previous Deployment revision.
#
#   CICD/kubernetes/rollback-k8s.sh <namespace> <app> [revision]
#
# Each revision keeps its own image digest, runtime ConfigMap and (generated)
# Secret, because their names carry a content hash. List revisions with:
#   kubectl -n <namespace> rollout history deployment/<app>-mina
set -Eeuo pipefail
NAMESPACE="${1:?usage: rollback-k8s.sh <namespace> <app> [revision]}"
APP="${2:?usage: rollback-k8s.sh <namespace> <app> [revision]}"
REVISION="${3:-}"
[[ "$NAMESPACE" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || { echo "invalid namespace" >&2; exit 1; }
[[ "$APP" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || { echo "invalid app (use the Kubernetes name from release.json k8sName)" >&2; exit 1; }
[[ -z "$REVISION" || "$REVISION" =~ ^[0-9]+$ ]] || { echo "invalid revision" >&2; exit 1; }
KUBECTL=(kubectl)
if [[ -n "${MINA_KUBE_CONTEXT:-}" ]]; then KUBECTL+=(--context "$MINA_KUBE_CONTEXT"); fi
args=(-n "$NAMESPACE" rollout undo "deployment/$APP-mina")
if [[ -n "$REVISION" ]]; then args+=(--to-revision "$REVISION"); fi
"${KUBECTL[@]}" "${args[@]}"
"${KUBECTL[@]}" -n "$NAMESPACE" rollout status "deployment/$APP-mina" --timeout "${MINA_ROLLOUT_TIMEOUT:-300s}"
