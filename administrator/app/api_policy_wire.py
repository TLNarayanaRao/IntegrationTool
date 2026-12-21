"""Data-plane side of API management, shared by both data-plane agents.

The Control Plane adds ``apiPolicy`` to a deployment record when API keys,
plans or lifecycle rules apply to that deployment (see api_management.py).
Agents call :func:`sync_policy` on every poll *before* starting workers, give
workers the variables from :func:`worker_variables`, and upload what the
workers recorded with :func:`pending_usage` / :func:`forget_usage`.

Dependency-free (standard library only) so the standalone Linux agent can use
it. A record without ``apiPolicy`` removes the policy file, so workers handle
requests exactly as they did before API management existed.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

POLICY_NAME = "api-policy.json"
USAGE_NAME = "api-usage"
MAX_UPLOAD_FILES = 50
MAX_USAGE_FILE_BYTES = 2 * 1024 * 1024


def worker_variables(directory: Path) -> dict[str, str]:
    """Environment for a worker: the (possibly absent) policy file and the usage folder."""
    directory = Path(directory)
    return {"MINA_API_POLICY_FILE": str(directory / POLICY_NAME), "MINA_API_USAGE_DIR": str(directory / USAGE_NAME)}


def sync_policy(directory: Path, item: dict) -> bool:
    """Write (atomically, owner-only) or remove the deployment's policy file. True when it changed."""
    directory = Path(directory)
    target = directory / POLICY_NAME
    policy = item.get("apiPolicy") if isinstance(item, dict) else None
    if not isinstance(policy, dict):
        if target.exists():
            target.unlink(missing_ok=True)
            return True
        return False
    content = json.dumps(policy, sort_keys=True, separators=(",", ":")).encode("utf-8")
    try:
        if target.read_bytes() == content:
            return False
    except OSError:
        pass
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / (POLICY_NAME + ".tmp")
    temporary.write_bytes(content)
    if os.name != "nt":
        temporary.chmod(0o600)
    temporary.replace(target)
    return True


def pending_usage(directory: Path, limit: int = MAX_UPLOAD_FILES) -> list[tuple[Path, dict]]:
    """Complete usage files written by workers (oldest first). Unreadable files are removed."""
    folder = Path(directory) / USAGE_NAME
    if not folder.is_dir():
        return []
    output = []
    for path in sorted(folder.glob("usage-*.json"), key=lambda value: value.name)[: max(1, limit)]:
        try:
            if path.stat().st_size > MAX_USAGE_FILE_BYTES:
                raise ValueError("too large")
            document = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(document, dict) or document.get("format") != "mina-api-usage":
                raise ValueError("not a usage file")
        except (OSError, ValueError):
            path.unlink(missing_ok=True)
            continue
        output.append((path, document))
    return output


def forget_usage(files: list[tuple[Path, dict]]) -> None:
    for path, _document in files:
        Path(path).unlink(missing_ok=True)
