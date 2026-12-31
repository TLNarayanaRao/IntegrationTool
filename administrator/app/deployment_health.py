"""Read liveness signals without calling an application's endpoints."""

import time
from datetime import datetime, timezone
from pathlib import Path


# A worker writes its first heartbeat once Python has loaded the runtime. A worker
# without one after this time is an older archive or a custom command.
LAUNCH_SECONDS = 20


def prepare_worker_heartbeat(log_path: Path) -> dict[str, str]:
    path = log_path.with_suffix('.heartbeat')
    path.unlink(missing_ok=True)
    try:
        log_path.with_suffix('.launched').write_text('', encoding='ascii')
    except OSError:
        pass  # only the first seconds are then reported by process status
    return {'MINA_WORKER_HEARTBEAT_FILE': str(path.resolve())}


def worker_phase(log_path: Path, now: float | None = None) -> str:
    """``launching`` (no heartbeat yet), ``starting``, ``ready``, or ``running``: a worker that does not report its phase."""
    try:
        phase = log_path.with_suffix('.heartbeat').read_text(encoding='ascii', errors='replace')[:16].strip()
        return phase if phase in ('starting', 'ready') else 'running'
    except FileNotFoundError:
        pass
    except OSError:
        return 'running'
    try:
        launched = log_path.with_suffix('.launched').stat().st_mtime
    except OSError:
        return 'running'
    age = (time.time() if now is None else now) - launched
    return 'launching' if abs(age) < LAUNCH_SECONDS else 'running'  # file times can run a little ahead of the clock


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
            if result['status'] == 'HEALTHY' and worker_phase(log, checked) in ('launching', 'starting'):
                result['status'] = 'PENDING'
        results.append(result)

    source = results[0]['source'] if results and all(row['source'] == results[0]['source'] for row in results) else 'process'
    for status, message in (
        ('UNHEALTHY', 'Runtime instances exited or are missing'),
        ('UNRESPONSIVE', 'Runtime heartbeat stopped for'),
        ('UNKNOWN', 'Runtime heartbeat is unreadable for'),
        ('PENDING', 'The application is still starting on'),
    ):
        affected = [row['instanceId'] for row in results if row['status'] == status]
        if affected:
            return {'status': status, 'message': f'{message}: {", ".join(affected)}', 'source': source, 'checks': results}
    if not results:
        return {'status': 'UNHEALTHY', 'message': 'No running runtime instances found', 'source': source, 'checks': []}
    return {'status': 'HEALTHY', 'message': f'{len(results)} runtime instance(s) checked', 'source': source, 'checks': results}
