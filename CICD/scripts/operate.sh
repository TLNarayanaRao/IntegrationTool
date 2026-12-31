#!/usr/bin/env bash
# Run one operation on deployed applications, on the target the environment deploys to.
# Used by .github/workflows/mina-apps-operate.yml; also works from a terminal.
#
#   MINA_ENV=dev MINA_OPERATION=restart MINA_OPERATE_APPS="orders billing" bash CICD/scripts/operate.sh
#
# Environment:
#   MINA_ENV, MINA_OPERATION, MINA_OPERATE_APPS   what to do, and where (required)
#   MINA_DEPLOY_TARGET        control-plane, linux or kubernetes (default: deploy.target of the environment file)
#   MINA_OPERATE_OPTIONS      name=value pairs, for example "instances=3" (see mina_ops.py operations)
#   MINA_OPERATE_CONFIRM      the environment name again; needed for kill, move, undeploy and delete
#   MINA_DELIVERY_TEAM, MINA_OPERATE_REASON, MINA_OPERATE_ALL, MINA_OPERATE_TIMEOUT   optional
#   MINA_DRY_RUN              true: show what would happen
# plus the sign-in variables of the target (see CICD/docs/GITHUB_SETUP.md).
set -Eeuo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
CICD="$(cd "$HERE/.." && pwd)"
PYTHON="${MINA_PYTHON:-python3}"
die() { echo "ERROR: $*" >&2; exit 2; }
: "${MINA_ENV:?set MINA_ENV}" "${MINA_OPERATION:?set MINA_OPERATION}"
OPTIONS="${MINA_OPERATE_OPTIONS:-}"
DRY_RUN="${MINA_DRY_RUN:-false}"

settings="$("$PYTHON" "$HERE/mina_ops.py" settings --environment "$MINA_ENV" --apps "${MINA_OPERATE_APPS:-}")" || exit 2
target="${MINA_DEPLOY_TARGET:-$(sed -n 's/^target=//p' <<< "$settings")}"
echo "Target of $MINA_ENV: $target"
if [[ "$target" != control-plane && " ${MINA_OPERATE_APPS//[,$'\n']/ } " == *" all "* ]]; then
  die "name the applications: 'all' works with the control-plane target only"
fi

if [[ "$target" == control-plane ]]; then
  args=("$MINA_OPERATION" --environment "$MINA_ENV" --apps "${MINA_OPERATE_APPS:-}" --options "$OPTIONS"
        --confirm "${MINA_OPERATE_CONFIRM:-}" --reason "${MINA_OPERATE_REASON:-}" --timeout "${MINA_OPERATE_TIMEOUT:-600}")
  if [[ -n "${MINA_DELIVERY_TEAM:-}" ]]; then args+=(--team "$MINA_DELIVERY_TEAM"); fi
  if [[ "${MINA_OPERATE_ALL:-false}" == true ]]; then args+=(--all-matches); fi
  if [[ "$DRY_RUN" == true ]]; then args+=(--dry-run); fi
  exec "$PYTHON" "$HERE/mina_ops.py" "${args[@]}"
fi

# Linux hosts and Kubernetes have no Control Plane: the lifecycle operations only.
[[ "$target" == linux || "$target" == kubernetes ]] || die "unknown deploy target '$target'"
case "$MINA_OPERATION" in
  status|logs|start|stop|restart|rollback|undeploy) ;;
  history) if [[ "$target" == linux ]]; then MINA_OPERATION=list; fi ;;
  scale) [[ "$target" == kubernetes ]] || die "scale is not available on Linux hosts: every host runs one instance" ;;
  *) die "$MINA_OPERATION works with the control-plane target only; $MINA_ENV deploys to $target" ;;
esac
if [[ "$MINA_OPERATION" == undeploy && "$DRY_RUN" != true && "${MINA_OPERATE_CONFIRM:-}" != "$MINA_ENV" ]]; then
  die "undeploy needs the environment name as confirmation: confirm must be '$MINA_ENV'"
fi
# Options for these targets: instances, revision, release, lines, purge_data.
export MINA_DRY_RUN="$DRY_RUN"
read -r -a pairs <<< "${OPTIONS//$'\n'/ }"
for pair in "${pairs[@]}"; do
  name="${pair%%=*}"; value="${pair#*=}"
  [[ "$pair" == *=* ]] || die "options are name=value pairs, for example lines=500"
  case "$target:$MINA_OPERATION:$name" in
    *:logs:lines) export MINA_LOG_LINES="$value" ;;
    kubernetes:scale:instances) export MINA_INSTANCES="$value" ;;
    kubernetes:rollback:revision) export MINA_REVISION="$value" ;;
    linux:rollback:release) export MINA_RELEASE_ID="$value" ;;
    linux:undeploy:purge_data) export MINA_PURGE_DATA="$value" ;;
    *) die "$MINA_OPERATION has no option '$name' on the $target target" ;;
  esac
done

status=0
rows=()
while IFS=$'\t' read -r kind app cluster_name namespace replicas health_url; do
  [[ "$kind" == app ]] || continue
  result=ok
  if [[ "$target" == linux ]]; then
    if [[ "$health_url" != - ]]; then export MINA_HEALTH_URL="$health_url"; else unset MINA_HEALTH_URL; fi
    bash "$CICD/linux/app-linux.sh" "$MINA_OPERATION" "$app" < /dev/null || { result=failed; status=1; }
  else
    [[ "$namespace" != - ]] || die "deploy.kubernetes.namespace is not set for $MINA_ENV"
    MINA_DEFAULT_REPLICAS="$replicas" bash "$CICD/kubernetes/app-k8s.sh" "$MINA_OPERATION" "$namespace" "$cluster_name" < /dev/null \
      || { result=failed; status=1; }
  fi
  rows+=("| $app | $result |")
done <<< "$settings"
((${#rows[@]})) || die "name at least one application"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  {
    echo "### MINA $MINA_OPERATION: $MINA_ENV ($target)$( [[ "$DRY_RUN" == true ]] && echo ' - dry run')"
    printf '\n| Application | Result |\n|---|---|\n'
    printf '%s\n' "${rows[@]}"
  } >> "$GITHUB_STEP_SUMMARY"
fi
exit "$status"
