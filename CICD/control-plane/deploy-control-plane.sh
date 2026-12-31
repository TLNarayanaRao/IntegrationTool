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
#   MINA_DEPLOY_USERNAME     username of a Control Plane service account (secret or variable)
#   MINA_DEPLOY_PASSWORD     its token (secret), sent with HTTP Basic. Scopes: read+deploy (package upload
#                            has no environment) and environment scope `deploy` here, plus `secrets` when a
#                            first deployment sends secrets
#   MINA_CONTROL_PLANE_KEY   the token alone, for setups made before usernames (secret)
#   MINA_DELIVERY_TEAM       delivery team ID that receives the apps (workflow input). Otherwise
#                            apps.<app>.delivery_team, MINA_TEAM_ID, deploy.control_plane.delivery_team,
#                            or the team of the account
#   MINA_SECRETS_DIR         folder with <app>.json from `mina_export.py secrets`
#   release mode:  MINA_CONTROL_PLANE_CREATE_DATA_PLANE / MINA_CONTROL_PLANE_CREATE_NAMESPACE (optional,
#                  first deployment target; otherwise data_plane/namespace from the YAML, or the
#                  team's space when it has exactly one), MINA_RELEASE_PLAN_ONLY=true (dry run via /api/releases/plan)
#                  MINA_RELEASE_STRATEGY (canary | staged | all-at-once), MINA_RELEASE_CANARY_COUNT,
#                  MINA_RELEASE_BATCH_SIZE, MINA_RELEASE_BAKE_SECONDS, MINA_RELEASE_AUTO_ROLLBACK (true | false),
#                  MINA_RELEASE_COMMENT, MINA_RELEASE_WAIT_MINUTES (default 50; the release itself goes on)
#                  MINA_VERIFY_ROLLBACK (default true): return to the version before when verify_url fails
#   deploy mode:   MINA_DATA_PLANE, MINA_CAPABILITY_ID, MINA_NAMESPACE, MINA_TEAM_ID
#   MINA_API_ATTEMPTS        how often one call is tried when the Control Plane does not answer (default 5)
#
# Before each release the job shows what changes (version, tasks, names of new secrets). A dry run
# shows the same and stores nothing in the Control Plane, not even the package. After the release,
# apps.<app>.verify_url must answer; otherwise the application returns to the version before and the job fails.
set -Eeuo pipefail
DIST="${1:?usage: deploy-control-plane.sh <dist-dir> <environment>}"
ENVIRONMENT="${2:?usage: deploy-control-plane.sh <dist-dir> <environment>}"
[[ "$ENVIRONMENT" =~ ^[a-z][a-z0-9-]{0,31}$ ]] || { echo "invalid environment" >&2; exit 1; }
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="${MINA_ROOT:-$(cd "$HERE/../.." && pwd)}"
DEPLOY_SCRIPT="$ROOT/scripts/linux/deploy-application.sh"
OPS="$HERE/../scripts/mina_ops.py"
die() { echo "ERROR: $*" >&2; if [[ -n "${REASON_FILE:-}" ]]; then printf '%s' "$*" > "$REASON_FILE"; fi; exit 1; }
trim() { local text="$1"; text="${text#"${text%%[![:space:]]*}"}"; printf '%s' "${text%"${text##*[![:space:]]}"}"; }
# Values pasted into GitHub often end with a line end or a space.
for name in MINA_CONTROL_PLANE_URL MINA_DEPLOY_USERNAME MINA_DEPLOY_PASSWORD MINA_CONTROL_PLANE_KEY MINA_DELIVERY_TEAM; do
  if [[ -n "${!name:-}" ]]; then printf -v "$name" '%s' "$(trim "${!name}")"; fi
done
: "${MINA_CONTROL_PLANE_URL:?set MINA_CONTROL_PLANE_URL}"
BASE="${MINA_CONTROL_PLANE_URL%/}"
command -v curl >/dev/null || die "curl is required"
command -v python3 >/dev/null || die "python3 is required"
[[ -f "$DIST/releases.json" ]] || die "$DIST/releases.json not found; run the export first"
WAIT_MINUTES="${MINA_RELEASE_WAIT_MINUTES:-50}"
[[ "$WAIT_MINUTES" =~ ^[1-9][0-9]{0,3}$ ]] || die "MINA_RELEASE_WAIT_MINUTES must be a number of minutes"
case "${MINA_RELEASE_STRATEGY:-}" in ''|canary|staged|all-at-once) ;; *) die "MINA_RELEASE_STRATEGY must be canary, staged or all-at-once" ;; esac
case "${MINA_RELEASE_AUTO_ROLLBACK:-}" in ''|true|false) ;; *) die "MINA_RELEASE_AUTO_ROLLBACK must be true or false" ;; esac
for number in MINA_RELEASE_CANARY_COUNT MINA_RELEASE_BATCH_SIZE MINA_RELEASE_BAKE_SECONDS; do
  [[ -z "${!number:-}" || "${!number}" =~ ^[0-9]{1,5}$ ]] || die "$number must be a whole number"
done
ATTEMPTS="${MINA_API_ATTEMPTS:-5}"
[[ "$ATTEMPTS" =~ ^[1-9]$ ]] || die "MINA_API_ATTEMPTS must be a number from 1 to 9"
# MINA_APPS may be separated by spaces, commas or new lines. A name that is not in this build is an
# error: a misspelled name used to deploy nothing and still end green.
read -r -a wanted_apps <<< "$(tr ',\n\t' '   ' <<< "${MINA_APPS:-}")"
for name in "${wanted_apps[@]}"; do
  [[ "$name" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ && -f "$DIST/$name/release.json" ]] \
    || die "'$name' in MINA_APPS is not an application of this build; it has: $(cd "$DIST" && for item in */release.json; do printf '%s ' "${item%/*}"; done)"
done
MINA_APPS="${wanted_apps[*]}"
work="$(mktemp -d)"; chmod 700 "$work"; mkdir "$work/results"
trap 'rm -rf -- "$work"' EXIT
printf '{}' > "$work/empty.json"

# Credentials go to curl in a private file, never on a command line.
umask 077
if [[ -n "${MINA_DEPLOY_USERNAME:-}${MINA_DEPLOY_PASSWORD:-}" ]]; then
  [[ -n "${MINA_DEPLOY_USERNAME:-}" ]] || die "set MINA_DEPLOY_USERNAME for $ENVIRONMENT (the service account's username)"
  [[ -n "${MINA_DEPLOY_PASSWORD:-}" ]] || die "set the MINA_DEPLOY_PASSWORD secret for $ENVIRONMENT"
  [[ "$MINA_DEPLOY_USERNAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "MINA_DEPLOY_USERNAME is not a valid username"
  [[ "$MINA_DEPLOY_PASSWORD" =~ ^mina-sa_[A-Za-z0-9_-]+$ ]] \
    || die "MINA_DEPLOY_PASSWORD must be the token of a Control Plane service account (Security & access -> Service accounts)"
  [[ "$BASE" =~ ^https:// || "$BASE" =~ ^http://(localhost|127\.0\.0\.1|\[::1\])(:[0-9]+)?(/|$) || "${MINA_ALLOW_HTTP:-}" == 1 ]] \
    || die "use an https:// MINA_CONTROL_PLANE_URL: the password would travel unencrypted (MINA_ALLOW_HTTP=1 accepts that on an isolated network)"
  printf 'user = "%s:%s"\n' "$MINA_DEPLOY_USERNAME" "$MINA_DEPLOY_PASSWORD" > "$work/auth.conf"
  export MINA_CONTROL_PLANE_KEY="$MINA_DEPLOY_PASSWORD"  # deploy mode's script sends the same token as a header
elif [[ -n "${MINA_CONTROL_PLANE_KEY:-}" ]]; then
  [[ "$MINA_CONTROL_PLANE_KEY" != *['"\']* && "$MINA_CONTROL_PLANE_KEY" != *$'\n'* ]] || die "MINA_CONTROL_PLANE_KEY has unsupported characters"
  printf 'header = "X-Control-Plane-Key: %s"\n' "$MINA_CONTROL_PLANE_KEY" > "$work/auth.conf"
else
  die "set the MINA_DEPLOY_USERNAME and MINA_DEPLOY_PASSWORD secrets in the GitHub Environment $ENVIRONMENT"
fi

json_field() { python3 -c 'import json,sys
try:
    data = json.load(sys.stdin)
except ValueError:  # not JSON, e.g. a proxy error page
    data = None
for part in sys.argv[1].split("."):
    data = data.get(part) if isinstance(data, dict) else None
print("" if data is None else (json.dumps(data) if isinstance(data, (dict, list, bool)) else data))' "$1"; }

# request ATTEMPTS NAME CURL-OPTIONS...: answer in $work/body, HTTP status in $work/status (000: no answer).
# A call is tried again when the Control Plane does not answer or is busy. That is safe for every call here:
# reading, planning, storing a version (it never changes) and a release (its idempotency key).
request() {
  local attempts="$1" name="$2" attempt=1 status code problem; shift 2
  while true; do
    rm -f -- "$work/body"  # an earlier answer must not be read as this one
    code=0
    status="$(curl --silent --show-error --config "$work/auth.conf" -o "$work/body" -w '%{http_code}' "$@" 2> "$work/problem")" || code=$?
    if ((code != 0)); then status=000; fi
    printf '%s' "$status" > "$work/status"
    problem="HTTP $status"
    if ((code != 0)); then problem="$(tr -d '\r\n' < "$work/problem" | head -c 300)"; fi
    printf '%s' "$problem" > "$work/problem"
    case "$status" in 000|429|502|503|504) ;; *) return 0 ;; esac
    case "$code" in 3|35|51|58|60|77) return 0 ;; esac  # a wrong address or certificate does not get better
    if ((attempt >= attempts)); then return 0; fi
    echo "   $name: $problem; trying again" >&2
    sleep $((attempt * 2)); attempt=$((attempt + 1))
  done
}

api() {  # api METHOD PATH [json-file] -> body on stdout; HTTP status in $work/status
  # Separate `local`s: in one `local`, "$method" would expand before it is assigned (curl -X "").
  local method="$1" path="$2" body="${3:-}"
  local args=(--max-time 180 -X "$method")
  if [[ -n "$body" ]]; then args+=(-H 'content-type: application/json' --data-binary "@$body"); fi
  request "${API_ATTEMPTS:-$ATTEMPTS}" "$method ${path%%\?*}" "${args[@]}" "$BASE$path"
  cat "$work/body" 2>/dev/null || true
}

no_answer() {
  die "cannot reach the Control Plane at $BASE ($(cat "$work/problem")). Check MINA_CONTROL_PLANE_URL, that the Control Plane runs, and that this runner may connect to it (MINA_RUNS_ON selects a runner inside your network). $1"
}

ops() {  # mina_ops.py for this app, with the same sign-in
  local operation="$1"; shift
  MINA_CONTROL_PLANE_URL="$BASE" GITHUB_STEP_SUMMARY="" python3 "$OPS" "$operation" --environment "$ENVIRONMENT" --profile "$MINA_PROFILE" \
    --team "$TEAM" --apps "$MINA_APP" "$@"
}

# preview: shows what this deployment changes. Sets CHANGE (create, upgrade, noop, blocked or empty: not known),
# CHANGE_TEXT, NEW_SECRETS (names that the new version needs and the deployment does not have) and EARLY_SECRETS
# (names that only the new version needs and that are stored already; this job may bring a newer value).
preview() {
  CHANGE="" CHANGE_TEXT="" NEW_SECRETS="" EARLY_SECRETS=""
  [[ -n "$TEAM" ]] || return 0
  rm -f -- "$work/preview.json"
  echo "   changes:"
  ops preview --dist "$DIST" --json "$work/preview.json" > "$work/preview.log" 2>&1 || true
  grep -E '^   ' "$work/preview.log" | sed 's/^/  /' || true
  {
    IFS= read -r CHANGE; IFS= read -r CHANGE_TEXT; IFS= read -r NEW_SECRETS; IFS= read -r EARLY_SECRETS
  } < <(python3 -c '
import json, sys
try:
    rows = json.load(open(sys.argv[1], encoding="utf-8"))["deployments"]
except (OSError, ValueError, KeyError):
    rows = []
modes = [row.get("mode") for row in rows]
print(next((mode for mode in ("blocked", "upgrade", "create", "noop") if mode in modes), ""))
print("; ".join(dict.fromkeys(row["result"] for row in rows)))
for kind in ("missingSecrets", "earlySecrets"):
    print(" ".join(sorted({name for row in rows for name in row.get(kind) or []})))' "$work/preview.json") || true
  if [[ -z "$CHANGE" ]]; then echo "     not known: $(grep '^ERROR' "$work/preview.log" | head -c 300 || true)"; fi
  printf '%s' "$CHANGE_TEXT" > "$work/results/$MINA_APP.change"
}

# An upgrade keeps the secrets of the deployment. One that only the new version needs is stored before the release.
store_new_secrets() {
  local output
  if output="$(MINA_SECRETS_JSON="$(cat "$1")" ops update-secrets --options "version=$MINA_VERSION" 2>&1)"; then
    echo "   stored the new secrets: ${NEW_SECRETS:-$EARLY_SECRETS}"
  else
    die "$MINA_APP $MINA_VERSION needs secrets that its deployment in $ENVIRONMENT does not have: $NEW_SECRETS. They could not be stored ($(grep -E '^ERROR|FAILED' <<< "$output" | head -n 1 | head -c 300 | sed 's/^ *//')). A Control Plane that accepts only the secrets of the running version needs a new deployment: undeploy $MINA_APP in $ENVIRONMENT (MINA apps operate), then run this job again; a first deployment brings its secrets"
  fi
}

# verify: the application's own address must answer after a release. Otherwise it goes back to the version before.
verify() {
  local deadline=$((SECONDS + ${MINA_VERIFY_SECONDS:-60})) answer="no answer" output
  [[ -n "${MINA_VERIFY_URL:-}" ]] || return 0
  echo "   checking verify_url for up to ${MINA_VERIFY_SECONDS:-60} s"
  while true; do
    answer="$(curl --silent --max-time 10 -o /dev/null -w '%{http_code}' -- "$MINA_VERIFY_URL")" || answer="no answer"
    if [[ "$answer" =~ ^[23][0-9][0-9]$ ]]; then echo "   verified: HTTP $answer"; return 0; fi
    if ((SECONDS >= deadline)); then break; fi
    sleep 2
  done
  case "$CHANGE" in
    create) die "the first deployment of $MINA_APP runs, but verify_url does not answer as expected ($answer). It was left running; look at its log" ;;
    noop) die "$MINA_APP already ran $MINA_VERSION, but verify_url does not answer as expected ($answer). Nothing was changed" ;;
    upgrade) ;;
    *) die "verify_url does not answer as expected ($answer). $MINA_APP $MINA_VERSION was left running, because it is not known which version ran before" ;;
  esac
  if [[ "${MINA_VERIFY_ROLLBACK:-true}" != true ]]; then
    die "verify_url does not answer as expected ($answer); $MINA_APP $MINA_VERSION was left running"
  fi
  echo "   verify_url does not answer as expected ($answer); returning to the version before" >&2
  if output="$(ops rollback --reason "verify_url failed after the release of $MINA_VERSION" 2>&1)"; then
    printf '%s\n' "$output" | grep -E '^OK' | sed 's/^/   /' || true
    die "verify_url did not answer as expected ($answer) after the release of $MINA_VERSION; $MINA_APP returned to the version before"
  fi
  printf '%s\n' "$output" >&2
  die "verify_url did not answer as expected ($answer) after the release of $MINA_VERSION, and returning to the version before failed; $MINA_APP needs attention now"
}

# choose_space: sets TEAM, PLANE and SPACE for one app, and checks that this account may deploy there.
choose_space() {
  local wanted targets status chosen
  wanted="${MINA_DELIVERY_TEAM:-${MINA_APP_DELIVERY_TEAM:-${MINA_TEAM_ID:-${MINA_CONTROL_PLANE_DELIVERY_TEAM:-}}}}"
  [[ -z "$wanted" || "$wanted" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]] || die "invalid delivery team ID: $wanted"
  PLANE="${MINA_APP_DATA_PLANE:-${MINA_CONTROL_PLANE_CREATE_DATA_PLANE:-${MINA_DATA_PLANE:-${MINA_CONTROL_PLANE_DATA_PLANE:-}}}}"
  SPACE="${MINA_APP_NAMESPACE:-${MINA_CONTROL_PLANE_CREATE_NAMESPACE:-${MINA_NAMESPACE:-${MINA_CONTROL_PLANE_NAMESPACE:-}}}}"
  targets="$(api GET "/api/deployment-targets${wanted:+?teamId=$wanted}")"; status="$(cat "$work/status")"
  case "$status" in
    200) ;;
    401) die "the Control Plane refused the username or password for $ENVIRONMENT" ;;
    000) no_answer "Nothing was changed" ;;
    403|404) die "this account cannot deploy for delivery team ${wanted:-(its own)}: $(json_field detail <<< "$targets" | head -c 300)" ;;
    *) die "could not read the deployment targets (HTTP $status)" ;;
  esac
  chosen="$(python3 -c '
import json, sys
wanted, plane, space = sys.argv[1:]
targets = json.load(sys.stdin)
team = str(targets.get("teamId") or "")
if targets.get("canDeploy") is not True:
    sys.exit("this account can view but not deploy for team " + team)
if wanted and team != wanted:
    sys.exit("the Control Plane answered for another team: " + team)
spaces = sorted({(str(c.get("dataPlaneId")), str(c.get("namespace"))) for c in targets.get("capabilities") or []
                 if c.get("type", "integration-runtime") == "integration-runtime"})
matching = [s for s in spaces if plane in ("", s[0]) and space in ("", s[1])]
if (plane or space) and not matching:
    sys.exit("team %s has no space %s/%s; it can use: %s" % (team, plane or "*", space or "*", ", ".join("/".join(s) for s in spaces) or "none"))
# Several spaces: only a first deployment has to choose, so that is where the choice is asked for.
only = matching[0] if len(matching) == 1 else (plane, space)
print("\t".join((team or "-", only[0] or "-", only[1] or "-")))
' "$wanted" "$PLANE" "$SPACE" <<< "$targets")" || die "cannot deploy $MINA_APP to this delivery team space"
  IFS=$'\t' read -r TEAM PLANE SPACE <<< "$chosen"
  [[ "$TEAM" != - ]] || TEAM=""; [[ "$PLANE" != - ]] || PLANE=""; [[ "$SPACE" != - ]] || SPACE=""
}

# release_request PLANE: writes $work/request.json; with a PLANE it describes a first deployment.
# Built in Python so values (including create.secrets) are never on a command line.
release_request() {
  CREATE_PLANE="$1" PACKAGE_ID="$package_id" KEY="$key" SECRETS_FILE="$secrets" MINA_PROFILE="$MINA_PROFILE" \
    TEAM="$TEAM" SPACE="$SPACE" python3 - "$work/request.json" <<'PY'
import hashlib, json, os, sys
key = os.environ["KEY"]
if len(key) > 160:  # the longest the Control Plane accepts; still the same for every try of this job
    key = key[:110] + "-" + hashlib.sha256(key.encode()).hexdigest()[:40]
request = {"packageId": os.environ["PACKAGE_ID"], "environment": os.environ["MINA_PROFILE"],
           "idempotencyKey": key}
if os.environ["TEAM"]:
    request["teamId"] = os.environ["TEAM"]
source = {"commit": os.environ.get("GITHUB_SHA", ""), "repository": os.environ.get("GITHUB_REPOSITORY", "")}
if os.environ.get("GITHUB_RUN_ID"):
    source["runUrl"] = "%s/%s/actions/runs/%s" % (os.environ.get("GITHUB_SERVER_URL", "https://github.com"),
                                                  os.environ.get("GITHUB_REPOSITORY", ""), os.environ["GITHUB_RUN_ID"])
request["source"] = {key: value for key, value in source.items() if value}
for name, key, convert in (("STRATEGY", "strategy", str), ("CANARY_COUNT", "canaryCount", int), ("BATCH_SIZE", "batchSize", int),
                           ("BAKE_SECONDS", "bakeSeconds", int), ("AUTO_ROLLBACK", "autoRollback", lambda text: text == "true"),
                           ("COMMENT", "comment", lambda text: text[:2000])):
    if os.environ.get("MINA_RELEASE_" + name):
        request[key] = convert(os.environ["MINA_RELEASE_" + name])
if os.environ["CREATE_PLANE"]:
    create = {"dataPlaneId": os.environ["CREATE_PLANE"], "namespace": os.environ["SPACE"],
              "instances": int(os.environ.get("MINA_CONTROL_PLANE_INSTANCES") or 1)}
    with open(os.environ["SECRETS_FILE"], encoding="utf-8") as stream:
        secrets = json.load(stream)
    if secrets:
        create["secrets"] = secrets
    request["create"] = create
descriptor = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
    json.dump(request, stream)
PY
}

# open_release PACKAGE_ID: the unfinished release of this package in this environment, or nothing.
open_release() {
  local rows
  rows="$(api GET "/api/releases?limit=500&environment=$MINA_PROFILE&packageId=$1")"
  [[ "$(cat "$work/status")" == 200 ]] || return 0
  python3 -c '
import json, sys
rows = json.load(sys.stdin)
team = sys.argv[1]
row = next((r for r in rows if r.get("status") in ("PENDING_APPROVAL", "IN_PROGRESS") and team in ("", r.get("teamId"))), None)
print(json.dumps(row) if row else "")' "$TEAM" <<< "$rows" || true
}

# plan_release: writes $work/request.json for what the Control Plane would do now, and sets PLAN to its answer.
plan_release() {
  release_request "" || die "the release request of $MINA_APP cannot be written; check deploy.control_plane in CICD/environments/$ENVIRONMENT.yaml"
  PLAN="$(api POST /api/releases/plan "$work/request.json")"
  # Only a first deployment needs a target and its secrets.
  if [[ "$(cat "$work/status")" == 200 && "$(json_field mode <<< "$PLAN")" == create ]]; then
    [[ -n "$PLANE" && -n "$SPACE" ]] || die "$MINA_APP is not deployed in $ENVIRONMENT yet and team ${TEAM:-of the account} has several spaces (or none): set data_plane and namespace in CICD/environments/$ENVIRONMENT.yaml"
    echo "   first deployment in $PLANE/$SPACE"
    release_request "$PLANE" || die "the first deployment of $MINA_APP cannot be described; check deploy.control_plane.instances in CICD/environments/$ENVIRONMENT.yaml"
    PLAN="$(api POST /api/releases/plan "$work/request.json")"
  fi
  case "$(cat "$work/status")" in
    200) ;;
    000) no_answer "No release was started; run the job again" ;;
    *) die "release plan failed (HTTP $(cat "$work/status")): $(json_field detail <<< "$PLAN" | head -c 500)" ;;
  esac
}

# plan_only: a dry run. It never uploads: a stored version cannot change any more, so a dry run of a branch
# used to take the version number away from the real build.
plan_only() {
  local stored status problems freeze key="dry-run-$MINA_APP" package_id
  stored="$(api GET "/api/packages/$MINA_APP/$MINA_VERSION${TEAM:+?teamId=$TEAM}")"; status="$(cat "$work/status")"
  case "$status" in
    200)
      [[ "$(json_field sha256 <<< "$stored")" == "$MINA_ARCHIVE_SHA256" ]] \
        || die "$MINA_APP:$MINA_VERSION is already stored with different content, so this build cannot be deployed. Raise the version in Studio (Packaging), or set the repository variable MINA_BUILD_VERSIONS to true"
      package_id="$(json_field packageId <<< "$stored")"
      plan_release
      problems="$(json_field problems <<< "$PLAN")"; freeze="$(json_field freeze.name <<< "$PLAN")"
      echo "   plan: mode=$(json_field mode <<< "$PLAN") problems=${problems:-[]}"
      if [[ -n "$freeze" ]]; then echo "   change freeze '$freeze' is active until $(json_field freeze.until <<< "$PLAN"); a release is refused or waits until then"; fi
      [[ "${problems:-[]}" == '[]' ]] || die "this release is not possible now: $problems" ;;
    404)
      echo "   $MINA_APP:$MINA_VERSION is not stored in the Control Plane yet; approvals and change freezes are checked when it is"
      if [[ "$CHANGE" == create ]]; then
        [[ -n "$PLANE" && -n "$SPACE" ]] || die "$MINA_APP is not deployed in $ENVIRONMENT yet and team ${TEAM:-of the account} has several spaces (or none): set data_plane and namespace in CICD/environments/$ENVIRONMENT.yaml"
        echo "   first deployment in $PLANE/$SPACE"
      fi
      echo "   plan: mode=${CHANGE:-unknown} problems=[]" ;;
    000) no_answer "Nothing was changed" ;;
    *) die "could not read the stored packages (HTTP $status): $(json_field detail <<< "$stored" | head -c 300)" ;;
  esac
  if [[ -n "$NEW_SECRETS" ]]; then echo "   a release stores these new secrets first: $NEW_SECRETS"; fi
  # Missing secrets are not a blocked release here: the release job brings them.
  if [[ "$CHANGE" == blocked ]]; then die "this release is not possible now: $CHANGE_TEXT"; fi
}

release_app() {
  local deadline app_dir="$1" secrets="$2" upload package_id status response release_id finished code key left wait shown message TEAM PLANE SPACE PLAN
  local CHANGE="" CHANGE_TEXT="" NEW_SECRETS="" EARLY_SECRETS=""
  choose_space
  echo "== $MINA_APP $MINA_VERSION -> Control Plane release ($ENVIRONMENT, profile $MINA_PROFILE, delivery team ${TEAM:-of the account})"
  preview
  if [[ "${MINA_RELEASE_PLAN_ONLY:-false}" == true ]]; then plan_only; return 0; fi
  if [[ -n "$NEW_SECRETS" ]]; then
    python3 -c 'import json, sys
values = json.load(open(sys.argv[1], encoding="utf-8"))
missing = [name for name in sys.argv[2].split() if not values.get(name)]
sys.exit("no value for " + ", ".join(missing) if missing else 0)' "$secrets" "$NEW_SECRETS" \
      || die "$MINA_APP $MINA_VERSION needs new secrets in $ENVIRONMENT: $NEW_SECRETS. Add them to the MINA_SECRETS_JSON secret; nothing was changed"
  fi
  request "$ATTEMPTS" "upload" --max-time 300 -X POST -F "file=@$app_dir/$MINA_ARCHIVE" "$BASE/api/packages${TEAM:+?teamId=$TEAM}"
  status="$(cat "$work/status")"
  upload="$(cat "$work/body" 2>/dev/null || true)"
  case "$status" in
    200|201)
      package_id="$(json_field packageId <<< "$upload")"
      [[ -n "$package_id" ]] || package_id="$(json_field package.packageId <<< "$upload")"
      [[ -n "$package_id" ]] || die "upload response has no packageId"
      echo "   uploaded $package_id" ;;
    409)
      # Build once, promote: the archive promoted from DEV to QA (or a re-run) is already stored and the
      # Control Plane keeps a version immutable. Reuse it only when the stored bytes are the same archive.
      response="$(api GET "/api/packages/$MINA_APP/$MINA_VERSION${TEAM:+?teamId=$TEAM}")"
      [[ "$(cat "$work/status")" == 200 ]] || die "package upload failed: $(json_field detail <<< "$upload" | head -c 500)"
      [[ "$(json_field sha256 <<< "$response")" == "$MINA_ARCHIVE_SHA256" ]] \
        || die "$MINA_APP:$MINA_VERSION is already stored with different content. Raise the version in Studio (Packaging), or set the repository variable MINA_BUILD_VERSIONS to true so that every build gets its own version"
      package_id="$(json_field packageId <<< "$response")"
      [[ -n "$package_id" ]] || die "package response has no packageId"
      echo "   $package_id already stored with the same SHA-256; reusing it" ;;
    000) no_answer "Run the job again; a package that was stored already is reused" ;;
    *) die "package upload failed (HTTP $status): $(json_field detail <<< "$upload" | head -c 500)" ;;
  esac
  if [[ -z "$NEW_SECRETS" && -n "$EARLY_SECRETS" ]] && ! python3 -c 'import json, sys
values = json.load(open(sys.argv[1], encoding="utf-8"))
sys.exit(0 if any(values.get(name) for name in sys.argv[2].split()) else 1)' "$secrets" "$EARLY_SECRETS"; then EARLY_SECRETS=""; fi
  if [[ -n "$NEW_SECRETS$EARLY_SECRETS" ]]; then store_new_secrets "$secrets"; fi
  key="${GITHUB_RUN_ID:-local-$(date +%s)}-${GITHUB_RUN_ATTEMPT:-1}-$ENVIRONMENT-$MINA_APP"
  plan_release
  # A re-run of a job that was stopped or timed out follows the release it left open.
  response="$(open_release "$package_id")"
  if [[ -n "$response" ]]; then
    echo "   $package_id is already being released to $ENVIRONMENT; following that release"
    status=200
  else
    response="$(api POST /api/releases "$work/request.json")"; status="$(cat "$work/status")"
  fi
  rm -f -- "$work/request.json"
  case "$status" in
    200|201|202) ;;
    000) no_answer "The release may have started: run the job again, it follows an open release" ;;
    423) die "release refused: change freeze active ($(json_field detail <<< "$response"))" ;;
    428) die "$ENVIRONMENT is protected by the change policy: $(json_field detail <<< "$response" | head -c 500)" ;;
    *) die "release request failed (HTTP $status): $(json_field detail <<< "$response" | head -c 500)" ;;
  esac
  release_id="$(json_field id <<< "$response")"
  [[ "$release_id" =~ ^[A-Za-z0-9_-]+$ ]] || die "release response has no id"
  echo "   release $release_id mode=$(json_field mode <<< "$response") status=$(json_field status <<< "$response")"
  deadline=$((SECONDS + WAIT_MINUTES * 60)); shown=""
  while true; do
    finished="$(json_field ci.done <<< "$response")"
    if [[ "$finished" == true ]]; then
      code="$(json_field ci.exitCode <<< "$response")"
      echo "   release $release_id: $(json_field status <<< "$response") - $(json_field message <<< "$response")"
      [[ "$code" == 0 ]] || die "release $release_id: $(json_field status <<< "$response") - $(json_field message <<< "$response" | head -c 500)"
      verify
      return 0
    fi
    message="$(json_field status <<< "$response"): $(json_field message <<< "$response" | head -c 300)"
    if [[ "$message" != "$shown" && "$message" != ": " ]]; then echo "   $message"; shown="$message"; fi
    left=$((deadline - SECONDS))
    if ((left <= 0)); then break; fi
    wait=$((left < 120 ? left : 120))
    response="$(API_ATTEMPTS=1 api GET "/api/releases/$release_id?waitSeconds=$wait")"; status="$(cat "$work/status")"
    case "$status" in
      200) ;;
      401|403|404) die "release $release_id can no longer be read (HTTP $status): $(json_field detail <<< "$response" | head -c 300)" ;;
      *) echo "   poll HTTP $status; retrying" >&2; sleep 10 ;;
    esac
  done
  die "release $release_id did not finish within $WAIT_MINUTES minutes (${shown:-no answer}). It goes on in the Control Plane (Delivery -> Releases); run this job again to follow it"
}

deploy_app() {  # legacy deploy mode
  local app_dir="$1" secrets="$2" output id attempt health state=UNKNOWN TEAM PLANE SPACE
  [[ -f "$DEPLOY_SCRIPT" ]] || die "$DEPLOY_SCRIPT not found (set MINA_ROOT to the MINA checkout)"
  choose_space
  [[ -n "$PLANE" && -n "$SPACE" ]] || die "set data_plane and namespace in CICD/environments/$ENVIRONMENT.yaml"
  export MINA_DATA_PLANE="$PLANE" MINA_NAMESPACE="$SPACE"
  export MINA_INSTANCES="${MINA_CONTROL_PLANE_INSTANCES:-1}" MINA_START_AFTER_DEPLOY=true MINA_SECRETS_FILE="$secrets"
  echo "== $MINA_APP $MINA_VERSION -> Control Plane deployment ($MINA_DATA_PLANE/$MINA_NAMESPACE, profile $MINA_PROFILE)"
  output="$(bash "$DEPLOY_SCRIPT" "$app_dir/$MINA_ARCHIVE" "$MINA_PROFILE" ${TEAM:+"$TEAM"})" \
    || { printf '%s\n' "$output" >&2; return 1; }
  printf '%s\n' "$output"
  id="$(sed -n 's/^Deployment ID: //p' <<< "$output" | head -n 1)"
  [[ "$id" =~ ^[A-Za-z0-9_-]+$ ]] || die "could not read the deployment ID"
  for ((attempt = 1; attempt <= ${MINA_HEALTH_ATTEMPTS:-36}; attempt++)); do
    health="$(curl --fail --silent --show-error --max-time 10 --config "$work/auth.conf" \
      "$BASE/api/deployments/$id/health")" || health='{}'
    state="$(json_field status <<< "$health")"
    if [[ "$state" == HEALTHY ]]; then echo "OK $MINA_APP deployment $id is HEALTHY"; return 0; fi
    sleep 5
  done
  die "deployment $id did not become healthy (last status ${state:-UNKNOWN})"
}

status=0
shopt -s nullglob
for app_dir in "$DIST"/*/; do
  [[ -f "$app_dir/release.json" ]] || continue
  app_name="$(basename "$app_dir")"
  if [[ -n "$MINA_APPS" && " $MINA_APPS " != *" $app_name "* ]]; then continue; fi
  (
    REASON_FILE="$work/results/$app_name.reason"
    app_dir="${app_dir%/}"
    [[ -f "$app_dir/deploy-$ENVIRONMENT.env" ]] || die "$app_name was not exported for $ENVIRONMENT; add CICD/environments/$ENVIRONMENT.yaml and build again"
    # shellcheck disable=SC1090
    source "$app_dir/deploy-$ENVIRONMENT.env"
    printf '%s' "$MINA_VERSION" > "$work/results/$app_name.version"
    if [[ "${MINA_APP_ENABLED:-true}" != true ]]; then
      echo "skip $MINA_APP (disabled)"; printf 'skipped' > "$work/results/$app_name.skipped"; exit 0
    fi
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
  ) || { status=1; : > "$work/results/$app_name.failed"; }
done
compgen -G "$work/results/*" > /dev/null || die "$DIST has no application to deploy; run the export again"
if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
  python3 - "$work/results" "$ENVIRONMENT" "${MINA_RELEASE_PLAN_ONLY:-false}" >> "$GITHUB_STEP_SUMMARY" <<'PY' || true
import pathlib, re, sys
folder, environment, dry = pathlib.Path(sys.argv[1]), sys.argv[2], sys.argv[3] == "true"
def text(app, kind):
    path = folder / f"{app}.{kind}"
    return re.sub(r"[|`<>\r\n]+", " ", path.read_text(encoding="utf-8", errors="replace"))[:600] if path.is_file() else ""
apps = sorted({path.name.rsplit(".", 1)[0] for path in folder.iterdir()})
print(f"### Changes in {environment}{' - dry run, nothing was changed' if dry else ''}\n\n| App | Version | Changes | Result |\n|---|---|---|---|")
for app in apps:
    if (folder / f"{app}.failed").exists():
        result = "**Failed:** " + (text(app, "reason") or "see the job log")
    else:
        result = "skipped (disabled here)" if text(app, "skipped") else "possible" if dry else "deployed"
    print(f"| {app} | {text(app, 'version') or '-'} | {text(app, 'change') or '-'} | {result} |")
print()
PY
fi
exit "$status"
