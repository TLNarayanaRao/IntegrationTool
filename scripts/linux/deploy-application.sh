#!/usr/bin/env bash
set -Eeuo pipefail
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
[[ -f "$SCRIPT_DIR/_load-linux-config.sh" ]] && source "$SCRIPT_DIR/_load-linux-config.sh"

# Upload, create, and start an MINA application deployment.
# No systemctl is used.
# Usage: ./deploy-application.sh <package.mpkg|package.ear|package.pympkg> <environment> [delivery-team-id]
# Required: MINA_DEPLOY_USERNAME and MINA_DEPLOY_PASSWORD (a service account and its token, HTTP Basic),
#           or MINA_CONTROL_PLANE_KEY (or MINA_ADMIN_API_KEY)
# Optional: MINA_CONTROL_PLANE_URL, MINA_DATA_PLANE, MINA_NAMESPACE,
#           MINA_CAPABILITY_ID, MINA_TEAM_ID, MINA_INSTANCES,
#           MINA_SECRETS_FILE, MINA_START_AFTER_DEPLOY=false

BASE_URL="${MINA_CONTROL_PLANE_URL:-${CONTROL_PLANE_URL:-http://localhost:19080}}"; BASE_URL="${BASE_URL%/}"
KEY="${MINA_CONTROL_PLANE_KEY:-${MINA_ADMIN_API_KEY:-${ADMIN_KEY:-}}}"
PACKAGE_FILE="${1:-}"; ENVIRONMENT="${2:-dev}"
DATA_PLANE="${MINA_DATA_PLANE:-${DATA_PLANE_ID:-localhost}}"; NAMESPACE="${MINA_NAMESPACE:-${DATA_PLANE_NAMESPACE:-default}}"
DEFAULT_CAPABILITY="integration-runtime-${DATA_PLANE}-${NAMESPACE}"
if [[ "$DATA_PLANE" == localhost && "$NAMESPACE" == default ]]; then
  DEFAULT_CAPABILITY=integration-runtime-local
fi
CAPABILITY_ID="${MINA_CAPABILITY_ID:-${MINA_CAPABILITY_ID_OVERRIDE:-$DEFAULT_CAPABILITY}}"; TEAM_ID="${3:-${MINA_TEAM_ID:-${DELIVERY_TEAM_ID:-}}}"
INSTANCES="${MINA_INSTANCES:-1}"; SECRETS_FILE="${MINA_SECRETS_FILE:-}"
START="${MINA_START_AFTER_DEPLOY:-true}"
die() { echo "ERROR: $*" >&2; exit 1; }
command -v curl >/dev/null 2>&1 || die "curl is required"
command -v python3 >/dev/null 2>&1 || die "python3 is required"
[[ -f "$PACKAGE_FILE" ]] || die "Package not found. Usage: $0 <package> <environment>"
[[ -n "$KEY" || ( -n "${MINA_DEPLOY_USERNAME:-}" && -n "${MINA_DEPLOY_PASSWORD:-}" ) ]] \
  || die "Set MINA_DEPLOY_USERNAME and MINA_DEPLOY_PASSWORD, or MINA_CONTROL_PLANE_KEY"
[[ "$INSTANCES" =~ ^[1-9][0-9]*$ ]] || die "MINA_INSTANCES must be a positive integer"
(( $# <= 3 )) || die "Usage: $0 <package> <environment> [delivery-team-id]"
if [[ -n "$TEAM_ID" ]]; then
  [[ "$TEAM_ID" =~ ^[A-Za-z0-9_.-]+$ && "$TEAM_ID" != . && "$TEAM_ID" != .. ]] || die "Invalid delivery team ID"
fi
AUTH=(-H "X-Admin-Key: $KEY")
if [[ -n "${MINA_DEPLOY_USERNAME:-}" && -n "${MINA_DEPLOY_PASSWORD:-}" ]]; then
  [[ "$MINA_DEPLOY_USERNAME" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]] || die "Invalid MINA_DEPLOY_USERNAME"
  [[ "$MINA_DEPLOY_PASSWORD" =~ ^mina-sa_[A-Za-z0-9_-]+$ ]] || die "MINA_DEPLOY_PASSWORD must be a service-account token"
  # Read by curl from a private file, so the password is never on a command line.
  AUTH_FILE="$(umask 077; mktemp)"; trap 'rm -f -- "$AUTH_FILE"' EXIT
  printf 'user = "%s:%s"\n' "$MINA_DEPLOY_USERNAME" "$MINA_DEPLOY_PASSWORD" > "$AUTH_FILE"
  AUTH=(--config "$AUTH_FILE")
fi

# Step 1: verify the target Control Plane is reachable.
curl --fail-with-body --silent --show-error "${AUTH[@]}" "$BASE_URL/api/health" >/dev/null || die "Control Plane is unreachable: $BASE_URL"
if [[ -n "$TEAM_ID" ]]; then
  TARGETS="$(curl --fail --silent --show-error --get "${AUTH[@]}" --data-urlencode "teamId=$TEAM_ID" "$BASE_URL/api/deployment-targets")" || die "Deployment credential cannot access team $TEAM_ID"
  python3 -c '
import json, sys
team, plane, namespace, capability = sys.argv[1:]
targets = json.load(sys.stdin)
allowed = targets.get("teamId") == team and targets.get("canDeploy") is True and any(
    (item.get("id"), item.get("dataPlaneId"), item.get("namespace")) == (capability, plane, namespace)
    for item in targets.get("capabilities", [])
)
sys.exit(0 if allowed else 1)
' "$TEAM_ID" "$DATA_PLANE" "$NAMESPACE" "$CAPABILITY_ID" <<< "$TARGETS" || die "Team $TEAM_ID cannot deploy to $DATA_PLANE/$NAMESPACE using $CAPABILITY_ID"
  echo "Delivery team: $TEAM_ID"
fi

# Step 2: upload and validate the package.
echo "Uploading $PACKAGE_FILE"
UPLOAD_URL="$BASE_URL/api/packages"; [[ -n "$TEAM_ID" ]] && UPLOAD_URL="$UPLOAD_URL?teamId=$TEAM_ID"
UPLOAD="$(curl --fail-with-body --silent --show-error -X POST "${AUTH[@]}" -F "file=@$PACKAGE_FILE" "$UPLOAD_URL")" || die "Package upload failed: $UPLOAD"
asset_id() {
  python3 -c '
import json,sys
asset = json.load(sys.stdin)
field, team = sys.argv[1:]
if team and asset.get("teamId") != team:
    sys.exit("Control Plane returned an asset owned by a different team")
print(asset[field])
' "$1" "$TEAM_ID"
}
PACKAGE_ID="$(asset_id packageId <<< "$UPLOAD")" || die "Could not verify the uploaded package"
echo "Package: $PACKAGE_ID"

# Step 3: prepare deployment secrets, if supplied. The file must be one JSON object.
SECRETS='{}'
if [[ -n "$SECRETS_FILE" ]]; then
  [[ -f "$SECRETS_FILE" ]] || die "Secrets file not found: $SECRETS_FILE"
  SECRETS="$(python3 -c 'import json,sys; value=json.load(open(sys.argv[1])); assert isinstance(value,dict); print(json.dumps(value,separators=(",",":")))' "$SECRETS_FILE")" || die "Secrets file must contain a JSON object"
fi
DEPLOYMENT="$(PACKAGE_ID="$PACKAGE_ID" ENVIRONMENT="$ENVIRONMENT" DATA_PLANE="$DATA_PLANE" NAMESPACE="$NAMESPACE" CAPABILITY_ID="$CAPABILITY_ID" TEAM_ID="$TEAM_ID" INSTANCES="$INSTANCES" SECRETS="$SECRETS" python3 -c '
import json,os
d={"packageId":os.environ["PACKAGE_ID"],"environment":os.environ["ENVIRONMENT"],"dataPlaneId":os.environ["DATA_PLANE"],"namespace":os.environ["NAMESPACE"],"instances":int(os.environ["INSTANCES"]),"secrets":json.loads(os.environ["SECRETS"])}
if os.environ.get("CAPABILITY_ID"): d["capabilityId"]=os.environ["CAPABILITY_ID"]
if os.environ.get("TEAM_ID"): d["teamId"]=os.environ["TEAM_ID"]
print(json.dumps(d,separators=(",",":")))
')"

# Step 4: create the deployment and capture its deployment ID.
echo "Creating deployment"
CREATED="$(curl --fail-with-body --silent --show-error -X POST "${AUTH[@]}" -H 'Content-Type: application/json' --data-binary @- "$BASE_URL/api/deployments" <<< "$DEPLOYMENT")" || die "Deployment creation failed: $CREATED"
DEPLOYMENT_ID="$(asset_id id <<< "$CREATED")" || die "Could not verify the created deployment"
[[ "$DEPLOYMENT_ID" =~ ^[A-Za-z0-9_-]+$ ]] || die "Invalid deployment ID returned by Control Plane"
echo "Deployment ID: $DEPLOYMENT_ID"
echo "Deployment name: $(asset_id application <<< "$CREATED")"

# Step 5: start the application unless explicitly disabled.
if [[ "$START" == "true" ]]; then
  echo "Starting deployment"
  curl --fail-with-body --silent --show-error -X POST "${AUTH[@]}" "$BASE_URL/api/deployments/$DEPLOYMENT_ID/start" >/dev/null || die "Deployment created but start failed"
  echo "Deployment started"
else
  echo "Deployment created but not started (MINA_START_AFTER_DEPLOY=$START)"
fi
echo "Details: $BASE_URL/api/deployments/$DEPLOYMENT_ID"
