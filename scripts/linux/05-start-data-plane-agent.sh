#!/usr/bin/env bash
# 05 - Start the lightweight MINA data-plane heartbeat agent.
#
# This process keeps a registered data plane ONLINE by sending heartbeats to
# the Control Plane. Run one agent per data plane. It does not use systemd.
#
# Usage:
#   CONTROL_PLANE_URL=https://pho-tibwapp-d03:19443 \
#   MINA_AGENT_KEY='mina-agent_...' \
#   ./05-start-data-plane-agent.sh customer-data-delivery-plane BDDcustomer
#
# MINA_AGENT_KEY is this data plane's own key (issued by mina-setup.py or
# POST /api/data-planes/<id>/agent-key). The agent refuses plain http:// unless
# MINA_ALLOW_INSECURE_HTTP=1 (isolated test networks only).
#
# Upgrading: planes registered before agent keys keep working with
# ADMIN_KEY until a key is issued for them; once issued, only MINA_AGENT_KEY
# is accepted. ADMIN_KEY is used only with MINA_AGENT_ALLOW_ADMIN_KEY=1.
#
# Optional variables:
#   AGENT_VERSION=1.0.0 HEARTBEAT_SECONDS=30 AVAILABLE_CAPACITY=50
#   MINA_JAVA_BRIDGE_HOME=/path/to/java-bridge/build
#   MINA_DRIVER_HOME=/path/to/drivers
#   MINA_JAVA=/path/to/java
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$SCRIPT_DIR/_load-linux-config.sh"

# Native connector archives are unpacked below the agent directory, while the
# licensed drivers and Java bridge are shared by every data plane beneath the
# MINA installation root.  Establish those defaults here so operators do not
# have to include them in each nohup command. Explicit environment overrides
# remain supported for non-standard installations.
MINA_INSTALL_ROOT="${MINA_INSTALL_ROOT:-$(cd "$SCRIPT_DIR/../.." && pwd)}"
export MINA_JAVA_BRIDGE_HOME="${MINA_JAVA_BRIDGE_HOME:-$MINA_INSTALL_ROOT/java-bridge/build}"
export MINA_DRIVER_HOME="${MINA_DRIVER_HOME:-$MINA_INSTALL_ROOT/drivers}"
if [[ -z "${MINA_JAVA:-}" && -x "$MINA_INSTALL_ROOT/java/openjdk17/bin/java" ]]; then
  export MINA_JAVA="$MINA_INSTALL_ROOT/java/openjdk17/bin/java"
fi

if [[ -z "${MINA_AGENT_KEY:-}" && -n "${ADMIN_KEY:-}" && "${MINA_AGENT_ALLOW_ADMIN_KEY:-}" != "1" ]]; then
  echo "WARNING: ADMIN_KEY is set but MINA_AGENT_KEY is not. Set MINA_AGENT_KEY to this plane's agent key" >&2
  echo "         (or MINA_AGENT_ALLOW_ADMIN_KEY=1 for a plane registered before agent keys)." >&2
fi
# The agent itself refuses plain http:// (see remote-data-plane-agent.py).

exec "${MINA_PYTHON:-python3}" "$SCRIPT_DIR/remote-data-plane-agent.py" "$@"
