"""Read liveness signals without calling an application's endpoints."""

import time
from datetime import datetime, timezone
from pathlib import Path


def prepare_worker_heartbeat(log_path: Path) -> dict[str, str]:
    path = log_path.with_suffix('.heartbeat')
    path.unlink(missing_ok=True)
    return {'MINA_WORKER_HEARTBEAT_FILE': str(path.resolve())}


def check_workers(workers, *, stale_seconds: int = 30) -> dict:
    """Summarize (instance id, alive, log path) tuples from a local supervisor."""
    results = []
    checked = time.time()
    for instance_id, alive, log in workers:
        result = {'instanceId': instance_id, 'status': 'HEALTHY' if alive else 'UNHEALTHY', 'source': 'process'}
        if alive:
            try:
                modified = log.with_suffix('.heartbeat').stat().st_mtime
            except FileNotFoundError:
                pass  # Older archives and custom workers expose process status only.
            except OSError:
                result['status'] = 'UNKNOWN'
            else:
                result.update(source='runtime-heartbeat', lastSignalAt=datetime.fromtimestamp(modified, timezone.utc).isoformat())
                if checked - modified >= stale_seconds:
                    result['status'] = 'UNRESPONSIVE'
        results.append(result)

    source = results[0]['source'] if results and all(row['source'] == results[0]['source'] for row in results) else 'process'
    for status, message in (
        ('UNHEALTHY', 'Runtime instances exited or are missing'),
        ('UNRESPONSIVE', 'Runtime heartbeat stopped for'),
        ('UNKNOWN', 'Runtime heartbeat is unreadable for'),
    ):
        affected = [row['instanceId'] for row in results if row['status'] == status]
        if affected:
            return {'status': status, 'message': f'{message}: {", ".join(affected)}', 'source': source, 'checks': results}
    if not results:
        return {'status': 'UNHEALTHY', 'message': 'No running runtime instances found', 'source': source, 'checks': []}
    return {'status': 'HEALTHY', 'message': f'{len(results)} runtime instance(s) checked', 'source': source, 'checks': results}
