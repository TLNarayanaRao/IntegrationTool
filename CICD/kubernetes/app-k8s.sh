#!/usr/bin/env bash
# Operate a deployed application on Kubernetes.
#
#   CICD/kubernetes/app-k8s.sh <operation> <namespace> <app>
#
# <app> is the Kubernetes name (release.json k8sName); the Deployment is <app>-mina.
#   status    deployment and pods                     logs      last log lines of every pod
#   history   revisions                               start     scale up again, wait until ready
#   stop      scale to 0 and wait until it is down    restart   replace the pods one after the other
#   scale     set the number of pods (MINA_INSTANCES)
#   rollback  previous revision, or MINA_REVISION     undeploy  delete everything deploy-k8s.sh created
#
# Environment:
#   MINA_KUBE_CONTEXT       optional kubectl context
#   MINA_ROLLOUT_TIMEOUT    default 300s
#   MINA_DEFAULT_REPLICAS   pods for start when the number before the stop is not known (default 1)
#   MINA_LOG_LINES          lines for logs (default 200)
#   MINA_DRY_RUN            true: print the plan only
set -Eeuo pipefail
OPERATION="${1:?usage: app-k8s.sh <operation> <namespace> <app>}"
NAMESPACE="${2:?usage: app-k8s.sh <operation> <namespace> <app>}"
APP="${3:?usage: app-k8s.sh <operation> <namespace> <app>}"
die() { echo "ERROR: $*" >&2; exit 1; }
[[ "$NAMESPACE" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || die "invalid namespace"
[[ "$APP" =~ ^[a-z0-9]([-a-z0-9]*[a-z0-9])?$ ]] || die "invalid app (use the Kubernetes name from release.json k8sName)"
TIMEOUT="${MINA_ROLLOUT_TIMEOUT:-300s}"
[[ "$TIMEOUT" =~ ^[1-9][0-9]*(s|m|h)$ ]] || die "invalid MINA_ROLLOUT_TIMEOUT (for example 300s)"
KUBECTL=(kubectl)
if [[ -n "${MINA_KUBE_CONTEXT:-}" ]]; then KUBECTL+=(--context "$MINA_KUBE_CONTEXT"); fi
KUBECTL+=(-n "$NAMESPACE")
NAME="deployment/$APP-mina"
REPLICAS_NOTE=mina.io/replicas-before-stop

plan() {  # plan TEXT: in a dry run print it and end
  echo "== $OPERATION $APP in $NAMESPACE: $1"
  if [[ "${MINA_DRY_RUN:-false}" == true ]]; then echo "   dry run: nothing was changed"; exit 0; fi
}
replicas() { "${KUBECTL[@]}" get "$NAME" -o 'jsonpath={.spec.replicas}'; }
ready() { "${KUBECTL[@]}" rollout status "$NAME" --timeout "$TIMEOUT"; }

case "$OPERATION" in
  undeploy) ;;  # removing what is already gone is fine
  status|logs|history|start|stop|restart|scale|rollback)
    "${KUBECTL[@]}" get "$NAME" -o name >/dev/null || die "$APP is not deployed in $NAMESPACE" ;;
  *) die "unknown operation '$OPERATION'; use status, logs, history, start, stop, restart, scale, rollback or undeploy" ;;
esac

case "$OPERATION" in
  status)
    "${KUBECTL[@]}" get "$NAME" -o wide
    "${KUBECTL[@]}" get pods -l "mina.io/app=$APP" -o wide ;;
  logs)
    [[ "${MINA_LOG_LINES:-200}" =~ ^[1-9][0-9]{0,4}$ ]] || die "invalid MINA_LOG_LINES"
    # Application text must not be read as a workflow command by the runner ("::add-mask::", "##[...]").
    "${KUBECTL[@]}" logs -l "mina.io/app=$APP" --all-containers --prefix --max-log-requests 50 --tail "${MINA_LOG_LINES:-200}" \
      | sed -e 's/##\[/## [/g' -e 's/^/  | /' ;;
  history) "${KUBECTL[@]}" rollout history "$NAME" ;;
  start)
    current="$(replicas)"
    if [[ "$current" =~ ^[1-9] ]]; then
      echo "== $APP already has $current pod(s) in $NAMESPACE"
    else
      before="$("${KUBECTL[@]}" get "$NAME" -o "jsonpath={.metadata.annotations.${REPLICAS_NOTE//./\\.}}")"
      [[ "$before" =~ ^[1-9][0-9]{0,2}$ ]] || before="${MINA_DEFAULT_REPLICAS:-1}"
      [[ "$before" =~ ^[1-9][0-9]{0,2}$ ]] || before=1
      plan "start $before pod(s)"
      "${KUBECTL[@]}" scale "$NAME" --replicas "$before"
    fi
    ready ;;
  stop)
    current="$(replicas)"
    plan "stop $current pod(s)"
    if [[ "$current" =~ ^[1-9] ]]; then
      "${KUBECTL[@]}" annotate "$NAME" "$REPLICAS_NOTE=$current" --overwrite >/dev/null
      "${KUBECTL[@]}" scale "$NAME" --replicas 0
    fi
    if [[ -n "$("${KUBECTL[@]}" get pods -l "mina.io/app=$APP" -o name)" ]]; then
      "${KUBECTL[@]}" wait --for=delete pod -l "mina.io/app=$APP" --timeout "$TIMEOUT"
    fi
    echo "OK $APP is stopped" ;;
  restart)
    [[ "$(replicas)" != 0 ]] || die "$APP is stopped; use start"
    plan "replace the pods one after the other"
    "${KUBECTL[@]}" rollout restart "$NAME"
    ready ;;
  scale)
    [[ "${MINA_INSTANCES:-}" =~ ^[1-9][0-9]{0,2}$ ]] || die "set MINA_INSTANCES to the number of pods (1-999); use stop for 0"
    plan "$(replicas) -> $MINA_INSTANCES pod(s)"
    "${KUBECTL[@]}" scale "$NAME" --replicas "$MINA_INSTANCES"
    echo "   the next deployment sets deploy.kubernetes.replicas again; change it there to keep this number"
    ready ;;
  rollback)
    [[ -z "${MINA_REVISION:-}" || "$MINA_REVISION" =~ ^[0-9]+$ ]] || die "invalid revision"
    plan "return to ${MINA_REVISION:+revision }${MINA_REVISION:-the revision before}"
    args=(rollout undo "$NAME")
    if [[ -n "${MINA_REVISION:-}" ]]; then args+=(--to-revision "$MINA_REVISION"); fi
    "${KUBECTL[@]}" "${args[@]}"
    ready ;;
  undeploy)
    plan "delete the Deployment, Service, ConfigMaps and generated Secrets"
    # Only objects that deploy-k8s.sh labelled; a Secret you created yourself (secret_mode external) stays.
    "${KUBECTL[@]}" delete deployment,service,configmap,secret -l "mina.io/app=$APP" --ignore-not-found --timeout "$TIMEOUT"
    if [[ -n "$("${KUBECTL[@]}" get pods -l "mina.io/app=$APP" -o name)" ]]; then
      "${KUBECTL[@]}" wait --for=delete pod -l "mina.io/app=$APP" --timeout "$TIMEOUT"
    fi
    echo "OK $APP is undeployed" ;;
esac
