#!/usr/bin/env bash
# Deploy exported MINA applications through the MINA Control Plane.
#
#   CICD/control-plane/deploy-control-plane.sh <dist-dir> <environment>
#
# Two modes (deploy.control_plane.mode in CICD/environments/<env>.yaml, or MINA_CONTROL_PLANE_MODE):
#
#   release (default)  CI release API: POST /api/packages -> POST /api/releases -> poll
#                      GET /api/releases/{id}?waitSeconds=120 until ci.done; exit with ci.exitCode.
#                      The Control Plane chooses promotion (pipeline stage with approvals; waits as
#                      PENDING_APPROVAL), rollout (staged upgrade with health gates and automatic
#                      rollback), create (first deployment, when MINA_CONTROL_PLANE_CREATE_DATA_PLANE
#                      is set) or noop. Change freezes answer HTTP 423. See docs/LINUX_SETUP.md "Delivery".
#   deploy             legacy: scripts/linux/deploy-application.sh (upload -> new deployment -> start),
#                      then poll /api/deployments/<id>/health until HEALTHY.
#
# Environment (GitHub Environment variables/secrets):
#   MINA_CONTROL_PLANE_URL   HTTPS base URL (variable)
#   MINA_CONTROL_PLANE_KEY   service-account token (secret): scopes read+deploy (package upload has no
#                            environment) and environment scope `deploy` here, plus `secrets` when a
#                            first deployment sends secrets
#   MINA_SECRETS_DIR         folder with <app>.json from `mina_export.py secrets`
#   release mode:  MINA_CONTROL_PLANE_CREATE_DATA_PLANE / MINA_CONTROL_PLANE_CREATE_NAMESPACE (optional,
#                  first deployment target), MINA_RELEASE_PLAN_ONLY=true (dry run via /api/releases/plan)
#   deploy mode:   MINA_DATA_PLANE, MINA_CAPABILITY_ID, MINA_NAMESPACE, MINA_TEAM_ID
set -Eeuo pipefail
DIST="${1:?usage: deploy-control-plane.sh <dist-dir> <environment>}"
ENVIRONMENT="${2:?usage: deploy-control-plane.sh <dist-dir> <environment>}"
[[ "$ENVIRONMENT" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || { echo "invalid environment" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${MINA_ROOT:-$(cd "$HERE/../.." && pwd)}"
DEPLOY_SCRIPT="$ROOT/scripts/linux/deploy-application.sh"
die() { echo "ERROR: $*" >&2; exit 1; }
: "${MINA_CONTROL_PLANE_URL:?set MINA_CONTROL_PLANE_URL}"
: "${MINA_CONTROL_PLANE_KEY:?set the MINA_CONTROL_PLANE_KEY secret}"
BASE="${MINA_CONTROL_PLANE_URL%/}"
command -v curl >/dev/null || die "curl is required"
command -v python3 >/dev/null || die "python3 is required"
[[ -f "$DIST/releases.json" ]] || die "$DIST/releases.json not found; run the export first"
work="$(mktemp -d)"; chmod 700 "$work"
trap 'rm -rf -- "$work"' EXIT
printf '{}' > "$work/empty.json"

json_field() { python3 -c 'import json,sys
try:
    data = json.load(sys.stdin)
except ValueError:  # not JSON, e.g. a proxy error page
    data = None
for part in sys.argv[1].split("."):
    data = data.get(part) if isinstance(data, dict) else None
print("" if data is None else (json.dumps(data) if isinstance(data, (dict, list, bool)) else data))' "$1"; }

api() {  # api METHOD PATH [json-file] -> body on stdout; HTTP status in $work/status
  # Separate `local`s: in one `local`, "$method" would expand before it is assigned (curl -X "").
  local method="$1" path="$2" body="${3:-}"
  local args=(--silent --show-error --max-time 180 -o "$work/body" -w '%{http_code}'
    -X "$method" -H "X-Control-Plane-Key: $MINA_CONTROL_PLANE_KEY")
  if [[ -n "$body" ]]; then args+=(-H 'content-type: application/json' --data-binary "@$body"); fi
  curl "${args[@]}" "$BASE$path" > "$work/status" || { echo 000 > "$work/status"; }
  cat "$work/body" 2>/dev/null || true
}

release_app() {
  local app_dir="$1" secrets="$2" upload package_id status response release_id finished code key
  echo "== $MINA_APP $MINA_VERSION -> Control Plane release ($ENVIRONMENT, profile $MINA_PROFILE)"
  status="$(curl --silent --show-error --max-time 300 -o "$work/upload" -w '%{http_code}' -X POST \
    -H "X-Control-Plane-Key: $MINA_CONTROL_PLANE_KEY" -F "file=@$app_dir/$MINA_ARCHIVE" "$BASE/api/packages")" || status=000
  upload="$(cat "$work/upload" 2>/dev/null || true)"
  case "$status" in
    200|201)
      package_id="$(json_field packageId <<< "$upload")"
      [[ -n "$package_id" ]] || package_id="$(json_field package.packageId <<< "$upload")"
      [[ -n "$package_id" ]] || die "upload response has no packageId"
      echo "   uploaded $package_id" ;;
    409)
      # Build once, promote: the archive promoted from DEV to QA (or a re-run) is already stored and the
      # Control Plane keeps a version immutable. Reuse it only when the stored bytes are the same archive.
      response="$(api GET "/api/packages/$MINA_APP/$MINA_VERSION")"
      [[ "$(cat "$work/status")" == 200 ]] || die "package upload failed: $(json_field detail <<< "$upload" | head -c 500)"
      [[ "$(json_field sha256 <<< "$response")" == "$MINA_ARCHIVE_SHA256" ]] \
        || die "$MINA_APP:$MINA_VERSION is already stored with different content; build a new version"
      package_id="$(json_field packageId <<< "$response")"
      [[ -n "$package_id" ]] || die "package response has no packageId"
      echo "   $package_id already stored with the same SHA-256; reusing it" ;;
    *) die "package upload failed (HTTP $status): $(json_field detail <<< "$upload" | head -c 500)" ;;
  esac
  key="${GITHUB_RUN_ID:-local-$(date +%s)}-${GITHUB_RUN_ATTEMPT:-1}-$ENVIRONMENT-$MINA_APP"
  # The request is built in Python so values (including optional create.secrets) are never on a command line.
  PACKAGE_ID="$package_id" KEY="$key" SECRETS_FILE="$secrets" MINA_PROFILE="$MINA_PROFILE" \
    MINA_CONTROL_PLANE_NAMESPACE="${MINA_CONTROL_PLANE_NAMESPACE:-}" python3 - "$work/request.json" <<'PY'
import json, os, sys
request = {"packageId": os.environ["PACKAGE_ID"], "environment": os.environ["MINA_PROFILE"],
           "idempotencyKey": os.environ["KEY"][:200]}
source = {"commit": os.environ.get("GITHUB_SHA", ""), "repository": os.environ.get("GITHUB_REPOSITORY", "")}
if os.environ.get("GITHUB_RUN_ID"):
    source["runUrl"] = "%s/%s/actions/runs/%s" % (os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                                  os.environ.get("GITHUB_REPOSITORY", ""), os.environ["GITHUB_RUN_ID"])
request["source"] = {key: value for key, value in source.items() if value}
plane = os.environ.get("MINA_CONTROL_PLANE_CREATE_DATA_PLANE", "")
if plane:
    create = {"dataPlaneId": plane, "namespace": os.environ.get("MINA_CONTROL_PLANE_CREATE_NAMESPACE")
              or os.environ.get("MINA_CONTROL_PLANE_NAMESPACE") or "default"}
    with open(os.environ["SECRETS_FILE"], encoding="utf-8") as stream:
        secrets = json.load(stream)
    if secrets:
        create["secrets"] = secrets
    request["create"] = create
descriptor = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
    json.dump(request, stream)
PY
  if [[ "${MINA_RELEASE_PLAN_ONLY:-false}" == true ]]; then
    response="$(api POST /api/releases/plan "$work/request.json")"; status="$(cat "$work/status")"
    [[ "$status" == 200 ]] || die "release plan failed (HTTP $status): $(json_field detail <<< "$response")"
    echo "   plan: mode=$(json_field mode <<< "$response") problems=$(json_field problems <<< "$response")"
    return 0
  fi
  response="$(api POST /api/releases "$work/request.json")"; status="$(cat "$work/status")"
  rm -f -- "$work/request.json"
  case "$status" in
    200|201|202) ;;
    423) die "release refused: change freeze active ($(json_field detail <<< "$response"))" ;;
    *) die "release request failed (HTTP $status): $(json_field detail <<< "$response" | head -c 500)" ;;
  esac
  release_id="$(json_field id <<< "$response")"
  [[ "$release_id" =~ ^[A-Za-z0-9_-]+$ ]] || die "release response has no id"
  echo "   release $release_id mode=$(json_field mode <<< "$response") status=$(json_field status <<< "$response")"
  for ((attempt = 1; attempt <= ${MINA_RELEASE_POLLS:-180}; attempt++)); do
    finished="$(json_field ci.done <<< "$response")"
    if [[ "$finished" == true ]]; then
      code="$(json_field ci.exitCode <<< "$response")"
      echo "   release $release_id: $(json_field status <<< "$response") - $(json_field message <<< "$response")"
      [[ "$code" == 0 ]] && return 0
      return 1
    fi
    [[ "$(json_field status <<< "$response")" == PENDING_APPROVAL ]] && echo "   waiting for approval in the Control Plane"
    response="$(api GET "/api/releases/$release_id?waitSeconds=120")"; status="$(cat "$work/status")"
    [[ "$status" == 200 ]] || { echo "   poll HTTP $status; retrying" >&2; sleep 10; }
  done
  die "release $release_id did not finish in time; check Delivery -> Releases"
}

deploy_app() {  # legacy deploy mode
  local app_dir="$1" secrets="$2" output id attempt health state=UNKNOWN
  [[ -f "$DEPLOY_SCRIPT" ]] || die "$DEPLOY_SCRIPT not found (set MINA_ROOT to the MINA checkout)"
  : "${MINA_DATA_PLANE:?set MINA_DATA_PLANE}"
  export MINA_NAMESPACE="${MINA_NAMESPACE:-${MINA_CONTROL_PLANE_NAMESPACE:-default}}"
  export MINA_INSTANCES="${MINA_CONTROL_PLANE_INSTANCES:-1}" MINA_START_AFTER_DEPLOY=true MINA_SECRETS_FILE="$secrets"
  echo "== $MINA_APP $MINA_VERSION -> Control Plane deployment ($MINA_DATA_PLANE/$MINA_NAMESPACE, profile $MINA_PROFILE)"
  output="$(bash "$DEPLOY_SCRIPT" "$app_dir/$MINA_ARCHIVE" "$MINA_PROFILE" ${MINA_TEAM_ID:+"$MINA_TEAM_ID"})" \
    || { printf '%s\n' "$output" >&2; return 1; }
  printf '%s\n' "$output"
  id="$(sed -n 's/^Deployment ID: //p' <<< "$output" | head -n 1)"
  [[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] || die "could not read the deployment ID"
  for ((attempt = 1; attempt <= ${MINA_HEALTH_ATTEMPTS:-36}; attempt++)); do
    health="$(curl --fail --silent --show-error --max-time 10 -H "X-Admin-Key: $MINA_CONTROL_PLANE_KEY" \
      "$BASE/api/deployments/$id/health")" || health='{}'
    state="$(json_field status <<< "$health")"
    if [[ "$state" == HEALTHY ]]; then echo "OK $MINA_APP deployment $id is HEALTHY"; return 0; fi
    sleep 5
  done
  echo "deployment $id did not become healthy (last status ${state:-UNKNOWN})" >&2
  return 1
}

status=0
shopt -s nullglob
for app_dir in "$DIST"/*/; do
  [[ -f "$app_dir/release.json" ]] || continue
  (
    app_dir="${app_dir%/}"
    # shellcheck disable=SC1090
    source "$app_dir/deploy-$ENVIRONMENT.env"
    if [[ -n "${MINA_APPS:-}" && " $MINA_APPS " != *" $MINA_APP "* ]]; then exit 0; fi
    if [[ "${MINA_APP_ENABLED:-true}" != true ]]; then echo "skip $MINA_APP (disabled)"; exit 0; fi
    (cd "$app_dir" && sha256sum --check --strict --status "$MINA_ARCHIVE.sha256") || die "checksum mismatch for $MINA_ARCHIVE"
    secrets="$work/empty.json"
    if [[ -n "${MINA_SECRETS_DIR:-}" && -f "$MINA_SECRETS_DIR/$MINA_APP.json" ]]; then secrets="$MINA_SECRETS_DIR/$MINA_APP.json"; fi
    mode="${MINA_CONTROL_PLANE_MODE_OVERRIDE:-${MINA_CONTROL_PLANE_MODE:-release}}"
    case "$mode" in
      release) release_app "$app_dir" "$secrets" ;;
      deploy)
        if [[ "${MINA_RELEASE_PLAN_ONLY:-false}" == true ]]; then echo "skip $MINA_APP (dry run; deploy mode has no plan)"; exit 0; fi
        deploy_app "$app_dir" "$secrets" ;;
      *) die "deploy.control_plane.mode must be release or deploy" ;;
    esac
  ) || status=1
done
exit "$status"
