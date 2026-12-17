"""Read one immutable lookup overlay per top-level job, including its child tasks."""
import json
import os
from functools import lru_cache


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate runtime lookup key")
        result[key] = value
    return result


@lru_cache(maxsize=8)
def _read(path, signature):
    with open(path, 'rb') as handle:
        raw = handle.read(524289)
    if len(raw) > 524288:
        raise ValueError("Runtime lookup file exceeds 512 KiB")
    doc = json.loads(raw, object_pairs_hook=unique)
    if not isinstance(doc, dict) or not isinstance(doc.get("tables"), dict):
        raise ValueError("Expected a runtime lookup document with tables")
    for entries in doc["tables"].values():
        if not isinstance(entries, dict) or len(entries) > 5000 or any(not k.strip() for k in entries):
            raise ValueError("Invalid runtime lookup entries")
    json.dumps(doc, allow_nan=False)
    return doc


def snapshot(project, environment):
    path = os.environ.get("MINA_LOOKUP_FILE")
    if not path or not getattr(project, "lookup_tables", None):
        return {}
    stat = os.stat(path)
    doc = _read(path, (stat.st_dev, stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size))
    if doc.get("environment") != environment or doc.get("applicationId") != project.id:
        raise ValueError("Lookup file does not match this application and environment")
    deployment = os.environ.get("MINA_DEPLOYMENT_ID")
    if deployment and doc.get("deploymentId") != deployment:
        raise ValueError("Lookup file does not match this deployment")
    return doc["tables"]
