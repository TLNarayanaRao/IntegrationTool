"""Reconcile Raw Python applications onto a local host or Kubernetes cluster."""
from __future__ import annotations

import asyncio
import errno
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .bootstrap import extract_python_package, MAX_ARCHIVE_BYTES
from .runtime_ops import AgentRuntimeOps
from ..app.activity_metric_wire import MAX_BATCHES_PER_LOG, read_batch
from ..app import api_policy_wire, live_starters, log_files
from ..app.compat import env_value, required_env, application_environment, worker_environment
from ..app.deployment_health import check_workers, prepare_worker_heartbeat
from ..app.worker_process import process_usage, psutil
from ..app.job_runner import stop_running_jobs
from ..app.worker_shutdown import GRACE_VARIABLE, WorkerStop, shutdown_grace, stop_workers

LOG = logging.getLogger('mina.agent')

# A worker that exits is restarted with exponential backoff (2, 4, 8 ... s, at
# most MAX_RESTART_DELAY_SECONDS). After MAX_CRASH_RESTARTS consecutive crashes
# the deployment is reported FAILED. A worker that ran STABLE_WORKER_SECONDS
# resets the count.
MAX_CRASH_RESTARTS = max(1, int(env_value('MINA_AGENT_MAX_RESTARTS', '5')))
MAX_RESTART_DELAY_SECONDS = 300
STABLE_WORKER_SECONDS = 300
MAX_LOG_BYTES = max(1, int(env_value('MINA_AGENT_MAX_LOG_MB', '50'))) * 1024 * 1024
SHUTDOWN_GRACE_SECONDS = max(1.0, float(env_value('MINA_AGENT_SHUTDOWN_SECONDS', '30')))
MAX_RECONNECT_SECONDS = 60.0
PRE_STOP_SECONDS = 5  # Kubernetes: time until no new requests are routed to a stopping pod


class DeploymentFailure(RuntimeError):
    """The application itself cannot run (bad package, worker crash, policy).

    Only these are reported as FAILED. Any other reconciliation exception is
    treated as transient (Control Plane, network or Kubernetes API hiccup):
    the agent reports a degraded health note but keeps the deployment state,
    so an outage never tears down a healthy workload."""


def check_control_plane_url(url: str) -> None:
    """The agent key and deployment secrets travel on this connection: refuse
    plain HTTP to another host unless explicitly allowed (same rule as the
    Linux agent; MINA_AGENT_ALLOW_INSECURE_HTTP=1 for an isolated test network)."""
    parts = httpx.URL(url)
    if parts.scheme not in {'http', 'https'} or not parts.host:
        raise ValueError(f'MINA_CONTROL_PLANE_URL must be an HTTPS base URL (got {url!r})')
    if parts.scheme == 'https' or env_value('MINA_AGENT_ALLOW_INSECURE_HTTP', '').strip().lower() in {'1', 'true', 'yes', 'on'}:
        return
    host = parts.host.strip('[]')
    try: loopback = ipaddress.ip_address(host).is_loopback
    except ValueError: loopback = host.lower() == 'localhost'
    if not loopback:
        raise ValueError('Refusing to send the agent key over plain HTTP: use an HTTPS MINA_CONTROL_PLANE_URL '
                         '(or MINA_AGENT_ALLOW_INSECURE_HTTP=1 on an isolated test network)')


@dataclass(frozen=True)
class Settings:
    control_plane_url: str
    key: str
    plane_id: str
    mode: str = 'local'
    state_dir: Path = Path('agent-state')
    image: str = 'mina-python-agent:latest'
    poll_seconds: float = 5.0
    namespaces: tuple[str, ...] = ('default',)

    @classmethod
    def from_environment(cls) -> 'Settings':
        url = required_env('MINA_CONTROL_PLANE_URL').rstrip('/')
        check_control_plane_url(url)
        return cls(
            control_plane_url=url,
            key=required_env('MINA_AGENT_KEY'),
            plane_id=required_env('MINA_DATA_PLANE_ID'),
            mode=env_value('MINA_AGENT_MODE', 'local').lower(),
            state_dir=Path(env_value('MINA_AGENT_STATE_DIR', 'agent-state')).resolve(),
            image=env_value('MINA_PYTHON_RUNTIME_IMAGE', 'mina-python-agent:latest'),
            poll_seconds=max(1.0, float(env_value('MINA_AGENT_POLL_SECONDS', '5'))),
            namespaces=tuple(value.strip() for value in env_value('MINA_AGENT_NAMESPACES', 'default').split(',') if value.strip()),
        )


class PythonAgent:
    def __init__(self, settings: Settings):
        if settings.mode not in {'local', 'kubernetes'}: raise ValueError('Agent mode must be local or kubernetes')
        self.settings = settings
        self.settings.state_dir.mkdir(parents=True, exist_ok=True)
        # A private CA (MINA_AGENT_CA_BUNDLE) is verified, never disabled.
        self._ca_stamp = self._ca_file_stamp()
        self.client = self._new_client()
        # Last desired state received from the Control Plane. While it is
        # unreachable the agent keeps supervising (restarting crashed workers
        # from the installed package) without changing anything else.
        self.desired: dict[str, dict] = {}
        self._offline = False
        self._operations_logged_at: float | None = None
        self.processes: dict[str, list[subprocess.Popen]] = {}
        self.local_revisions: dict[str, str] = {}
        self.local_starters: dict[str, list[str]] = {}  # the Starter Tasks that the workers run
        self.crashes: dict[str, int] = {}
        self.restart_at: dict[str, float] = {}
        self.started_at: dict[str, float] = {}
        self.shutdown_grace: dict[str, float] = {}  # deployment id -> the workers' drain period
        self._clock = time.monotonic
        self._k8s = None
        self.ops = AgentRuntimeOps(self)

    @staticmethod
    def _ca_file_stamp():
        try: return os.stat(env_value('MINA_AGENT_CA_BUNDLE', '').strip()).st_mtime_ns
        except (OSError, ValueError): return None

    def _new_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.settings.control_plane_url, timeout=httpx.Timeout(120.0, connect=15.0),
                                 headers={'x-control-plane-key': self.settings.key},
                                 verify=env_value('MINA_AGENT_CA_BUNDLE', '').strip() or True)

    async def _reload_ca(self):
        """A renewed CA file is used without restarting the agent."""
        stamp = self._ca_file_stamp()
        if stamp is None or stamp == self._ca_stamp: return
        client = self._new_client()  # a half-written file raises here and is read again next time
        previous, self.client, self._ca_stamp = self.client, client, stamp
        await previous.aclose()

    async def close(self):
        # Running replay jobs would keep the agent alive (asyncio.to_thread)
        # until they end, then be orphaned when the agent is killed: stop their
        # process trees and let the jobs report UNKNOWN before the client closes.
        ops = getattr(self, 'ops', None)
        try:
            if ops is not None and ops.running:
                await asyncio.to_thread(stop_running_jobs)
                try: await ops.drain(10.0)
                except Exception: LOG.warning('Could not report jobs stopped by the agent shutdown')
            await self.client.aclose()
        finally:
            self._stop_all()  # also when a second stop signal arrives meanwhile: no worker may be left behind

    def _stop_all(self):
        """Agent shutdown: every worker drains in parallel (see _stop_many).

        MINA_AGENT_SHUTDOWN_SECONDS caps the drain here, so a service manager's
        stop timeout can be met; the workers' own grace period applies below it."""
        self._stop_many({deployment_id: False for deployment_id in list(self.processes)}, cap=SHUTDOWN_GRACE_SECONDS)

    def _endpoint(self, suffix: str) -> str:
        return f'/api/data-planes/{self.settings.plane_id}{suffix}'

    async def _request(self, method: str, path: str, **kwargs):
        try:
            response = await self.client.request(method, path, **kwargs)
        except UnicodeEncodeError:
            if 'json' not in kwargs: raise
            # Half of an emoji in a log line or a job input has no UTF-8 form: send it as its JSON escape.
            body = json.dumps(kwargs.pop('json')).encode('ascii')
            response = await self.client.request(method, path, content=body, headers={**(kwargs.pop('headers', None) or {}), 'Content-Type': 'application/json'}, **kwargs)
        response.raise_for_status()
        return response

    async def _report(self, item: dict, *, state: str, message: str, health: str, instances: list[dict] | None = None,
                      logs: list[dict] | None = None, ready_instances: int | None = None,
                      health_details: dict | None = None):
        if self._offline:
            return  # The Control Plane is unreachable; the next online cycle reports.
        payload = {'state': state, 'message': message, 'instances': instances or [],
                   'runtimeGeneration': item.get('runtimeGeneration'),
                   'lastError': message if state == 'FAILED' else None,
                   'health': {'status': health, 'message': message, **(health_details or {})}}
        if logs is not None: payload['logs'] = logs
        if ready_instances is not None: payload['health']['readyInstances'] = ready_instances
        await self._request('POST', self._endpoint(f'/agent/deployments/{item["id"]}/report'), json=payload)

    async def _report_transient(self, item: dict, error: Exception):
        """Record a reconciliation problem without changing state or workers."""
        message = f'Agent reconciliation error (will retry): {error}'[:2000]
        await self._request('POST', self._endpoint(f'/agent/deployments/{item["id"]}/report'), json={
            'message': message, 'runtimeGeneration': item.get('runtimeGeneration'),
            'health': {'status': 'DEGRADED', 'message': message, 'source': 'agent-reconcile'}})

    async def _heartbeat(self):
        system: dict[str, Any] = {}
        try:
            import psutil
            memory = psutil.virtual_memory()
            disk = psutil.disk_usage(str(self.settings.state_dir))
            system = {
                'cpuPercent': psutil.cpu_percent(interval=None),
                'memoryPercent': memory.percent,
                'memoryUsedBytes': memory.used,
                'memoryAvailableBytes': memory.available,
                'memoryTotalBytes': memory.total,
                'diskPercent': disk.percent,
                'diskFreeBytes': disk.free,
                'loadAverage': os.getloadavg()[0] if hasattr(os, 'getloadavg') else None,
                'processCount': sum(1 for processes in self.processes.values() for process in processes if process.poll() is None),
            }
        except (ImportError, OSError, ValueError) as error:
            LOG.warning('Full host telemetry unavailable: %s', error)
            system = {'processCount': sum(1 for processes in self.processes.values() for process in processes if process.poll() is None)}
            try:
                disk = shutil.disk_usage(self.settings.state_dir)
                system.update(diskPercent=round((disk.total - disk.free) / disk.total * 100, 1) if disk.total else None,
                              diskFreeBytes=disk.free)
            except OSError:
                pass
        await self._request('POST', self._endpoint('/heartbeat'), json={
            'agentVersion': 'python-v1', 'runtimeVersion': sys.version.split()[0],
            **system, 'telemetry': {'system': system},
        })

    async def _package(self, item: dict) -> tuple[bytes, str]:
        response = await self._request('GET', self._endpoint(f'/agent/deployments/{item["id"]}/package'))
        body = response.content
        if len(body) > MAX_ARCHIVE_BYTES: raise ValueError('Deployment package exceeds agent size limit')
        digest = response.headers.get('x-mina-package-sha256', '').strip().lower()
        if not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise ValueError('The Control Plane did not send a valid package digest')
        if not hmac.compare_digest(hashlib.sha256(body).hexdigest(), digest):
            raise ValueError('Deployment package digest mismatch')
        return body, digest

    def _revision(self, values: dict) -> str:
        """Keyed fingerprint of a desired configuration.

        The value lands in a pod annotation readable by anyone who can list
        pods; a plain hash of the secrets would let them test guesses offline.
        The key is derived from this plane's agent key (per installation)."""
        key = hashlib.sha256(b'mina-revision\0' + self.settings.key.encode()).digest()
        return hmac.new(key, json.dumps(values, sort_keys=True).encode(), hashlib.sha256).hexdigest()

    def _deployment_dir(self, deployment_id: str) -> Path:
        if not re.fullmatch(r'[A-Za-z0-9-]{8,80}', deployment_id): raise ValueError('Unsafe deployment identifier')
        directory = (self.settings.state_dir / deployment_id).resolve()
        if self.settings.state_dir not in directory.parents: raise ValueError('Deployment path escapes agent state directory')
        return directory

    def _stop_local(self, deployment_id: str, force=False):
        self._stop_many({deployment_id: force})

    def _stop_many(self, requests: dict[str, bool], cap: float | None = None) -> None:
        """Stop the workers of several deployments ({id: force}) in parallel.

        A stop request (SIGTERM / Ctrl+Break) lets each worker drain its
        in-flight jobs for its grace period plus a margin before the process
        tree is killed (worker_shutdown); force kills at once. This used to be
        TerminateProcess on Windows and a 10 s wait, one deployment at a time."""
        graceful, forced = [], []
        for deployment_id, force in requests.items():
            self.local_revisions.pop(deployment_id, None)
            self.local_starters.pop(deployment_id, None)
            grace = self.shutdown_grace.pop(deployment_id, None)
            if cap is not None:
                grace = min(cap, shutdown_grace(grace))
            processes = self.processes.pop(deployment_id, [])
            stops = [WorkerStop(process, grace) for process in processes]
            stops += self._recorded_stops(deployment_id, cap, {process.pid for process in processes})
            (forced if force else graceful).extend(stops)
        stuck = stop_workers(forced, True) + stop_workers(graceful)
        for stop in stuck:
            LOG.warning('Worker %s did not exit after being killed', stop.pid)
        for deployment_id in requests:
            self._forget_workers(deployment_id)

    def _workers_file(self, deployment_id: str) -> Path:
        return self._deployment_dir(deployment_id) / 'workers.json'

    def _record_workers(self, deployment_id: str, processes: list) -> None:
        """Persist worker pids so a restarted agent can stop workers it no longer tracks."""
        rows = []
        grace = self.shutdown_grace.get(deployment_id)
        for process in processes:
            try: rows.append({'pid': process.pid, 'created': psutil.Process(process.pid).create_time(),
                              'grace': grace, 'group': True})
            except (psutil.Error, OSError, TypeError, ValueError): continue
        path = self._workers_file(deployment_id)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(rows), encoding='utf-8')
        temporary.replace(path)

    def _forget_workers(self, deployment_id: str) -> None:
        try: self._workers_file(deployment_id).unlink(missing_ok=True)
        except (OSError, ValueError): pass

    def _recorded_stops(self, deployment_id: str, cap: float | None = None, tracked: set | None = None) -> list:
        """Workers started by a previous agent process (they outlive it on POSIX
        and Windows), matching pid *and* creation time so a reused pid is never hit."""
        try: path = self._workers_file(deployment_id)
        except ValueError: return []
        try: rows = json.loads(path.read_text(encoding='utf-8'))
        except (OSError, ValueError): rows = []
        tracked = tracked or set()
        stops = []
        for row in rows if isinstance(rows, list) else []:
            try:
                if row.get('pid') in tracked: continue
                process = psutil.Process(int(row['pid']))
                if abs(process.create_time() - float(row['created'])) > 0.01: continue
                grace = shutdown_grace(row.get('grace'))
                # Rows written before workers led their own process group carry no 'group'.
                stops.append(WorkerStop(process, grace if cap is None else min(cap, grace), group=bool(row.get('group'))))
            except (psutil.Error, OSError, KeyError, TypeError, ValueError, AttributeError):
                continue
        if stops:
            LOG.warning('Stopping %s orphaned worker process(es) of deployment %s', len(stops), deployment_id)
        return stops

    def _forget_undeployed(self, keep: set[str]) -> None:
        """Delete the decrypted secrets of deployments that were undeployed, deleted or moved away.

        Logs, failed jobs and local state stay. A new start writes the file again."""
        for path in self.settings.state_dir.glob('*/.deployment-secrets.json'):
            if path.parent.name not in keep and path.parent.name not in self.processes:
                path.unlink(missing_ok=True)

    def _stop_orphans(self, keep: set[str]) -> None:
        """Stop recorded workers of deployments that are no longer listed for this agent."""
        orphaned = {path.parent.name: False for path in self.settings.state_dir.glob('*/workers.json')
                    if path.parent.name not in keep and path.parent.name not in self.processes}
        if orphaned:
            self._stop_many(orphaned)

    def _rotate_log(self, path: Path) -> None:
        """Keep one previous log; called before a worker opens the file."""
        try:
            if path.stat().st_size > MAX_LOG_BYTES:
                path.replace(path.with_name(path.name + '.1'))
        except FileNotFoundError:
            pass
        except OSError as error:
            LOG.warning('Could not rotate %s: %s', path, error)

    def _prepare_logs(self, log_file: Path, limits: dict | None, engine_logs: bool) -> tuple[Path, dict]:
        """Apply the deployment's log limits (``runtimeLogging``) before a worker starts.

        Returns the stdout/stderr capture file and the worker's log environment.
        Engines that rotate their own log write ``instance-<n>.log`` themselves and
        stdout goes to ``instance-<n>.stdout``; others write stdout to the log,
        which is rotated here, at start."""
        if limits is None:
            self._rotate_log(log_file)  # an older Control Plane: keep one previous log
            return log_file, {}
        size = log_files.max_bytes(limits)
        try:
            log_files.rotate_at_start(log_file, size, limits['maxFiles'])
            if engine_logs:
                log_files.rotate_at_start(log_files.console_path(log_file), size, 2)
        except OSError as error:
            LOG.warning('Could not rotate %s: %s', log_file, error)
        if not engine_logs:
            return log_file, {}
        return log_files.console_path(log_file), log_files.engine_environment(log_file, limits)

    def _local_revision(self, item: dict) -> str:
        return self._revision({
            'packageId': item.get('packageId'), 'packageRevision': item.get('packageRevision'),
            'environment': item.get('environment'),
            'secrets': item.get('secrets') or {},
            'instances': item.get('desiredInstances') or 1,
            'runtimeGeneration': live_starters.base_generation(item),
        })

    async def _switch_starters(self, item: dict) -> bool:
        """Apply a changed choice of Starter Tasks in the running workers; False when they have to restart for it."""
        deployment_id = item['id']
        enabled = live_starters.enabled_of(item.get('starterStates'))
        known = self.local_starters.get(deployment_id)
        if known is not None and sorted(known) == sorted(enabled):
            return True
        directory = self._deployment_dir(deployment_id)
        logs = [directory / f'instance-{index + 1}.log' for index in range(len(self.processes[deployment_id]))]
        # Running jobs of a stopped Starter Task may take a while; the next cycle looks again.
        state = await asyncio.to_thread(live_starters.switch, logs, enabled, self.shutdown_grace.get(deployment_id), 3)
        if state == 'done':
            self.local_starters[deployment_id] = enabled
        return state != 'restart'

    def _package_key(self, item: dict) -> str | None:
        """Identity of the package content; None when the Control Plane sends no revision."""
        if not item.get('packageRevision'):
            return None
        return self._revision({'packageId': item.get('packageId'), 'packageRevision': item.get('packageRevision'),
                               'applicationId': item.get('applicationId')})

    @staticmethod
    def _package_marker(work: Path) -> Path:
        return work.parent / '.package-revision'

    def _installed_manifest(self, item: dict, work: Path) -> dict | None:
        """Manifest of a completely installed copy of this exact package, if any.

        The marker is written only after a verified extraction succeeded, so a
        partial extraction is never reused."""
        key = self._package_key(item)
        try:
            if not key or self._package_marker(work).read_text(encoding='utf-8').strip() != key:
                return None
            if not (work / 'application' / 'main.py').is_file():
                return None
            manifest = json.loads((work / 'manifest.json').read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return None
        return manifest if isinstance(manifest, dict) else None

    def _local_logs(self, deployment_id: str, count: int) -> list[dict]:
        directory = self._deployment_dir(deployment_id)
        output = []
        for index in range(1, count + 1):
            path = directory / f'instance-{index}.log'
            # The tail continues into rotated files (instance-<n>.log.1 ...) when the
            # active file is short. "\n" only: splitlines() also splits on U+2028/U+0085 inside logged values.
            lines = log_files.tail_lines(path, 65536)[-200:]
            if lines or path.is_file():
                output.append({'instanceId': f'{deployment_id[:8]}-{index}', 'lines': lines})
            console = log_files.tail_lines(log_files.console_path(path), 16384)[-200:]
            if any(line.strip() for line in console):
                output.append({'instanceId': f'{deployment_id[:8]}-{index} console', 'lines': console})
        return output

    async def _reconcile_local(self, item: dict):
        deployment_id = item['id']
        if item.get('state') != 'RUNNING':
            self._stop_local(deployment_id, bool(item.get('forceStop')))
            if item.get('state') == 'STOPPED' and item.get('instances'):
                await self._report(item, state='STOPPED', message='Workers stopped', health='PENDING')
            return
        directory = self._deployment_dir(deployment_id)
        lookup_path = directory / 'lookup-overrides.json'
        if 'runtimeLookups' in item:
            directory.mkdir(parents=True, exist_ok=True)
            content = json.dumps(item['runtimeLookups']).encode()
            if not lookup_path.exists() or lookup_path.read_bytes() != content:
                temporary = lookup_path.with_suffix('.tmp')
                temporary.write_bytes(content)
                if os.name != 'nt':
                    temporary.chmod(0o600)
                temporary.replace(lookup_path)
        api_policy_wire.sync_policy(directory, item)  # API keys/lifecycle; live update, no restart
        current = self.processes.get(deployment_id) or []
        revision = self._local_revision(item)
        unchanged = (current and self.local_revisions.get(deployment_id) == revision
                     and len(current) == int(item.get('desiredInstances') or 1))
        crashed = unchanged and any(process.poll() is not None for process in current)
        if unchanged and not crashed and await self._switch_starters(item):
            await self._report_local(item, current)
            return
        if crashed:
            # A worker exited. Restarting on every poll was a hot crash loop
            # (re-downloading the package each time) that also hid the crash
            # from the Control Plane. Back off, then give up and report FAILED.
            clock = self._clock()
            if deployment_id not in self.restart_at:
                stable = clock - self.started_at.get(deployment_id, clock) >= STABLE_WORKER_SECONDS
                crashes = 1 if stable else self.crashes.get(deployment_id, 0) + 1
                self.crashes[deployment_id] = crashes
                codes = [process.returncode for process in current if process.poll() is not None]
                if crashes > MAX_CRASH_RESTARTS:
                    self._stop_local(deployment_id)
                    self.crashes.pop(deployment_id, None)
                    raise DeploymentFailure(f'Workers crashed {crashes} times in a row (exit codes {codes}); '
                                            'automatic restarts stopped. Fix the application and start it again.')
                self.restart_at[deployment_id] = clock + min(MAX_RESTART_DELAY_SECONDS, 2 ** crashes)
            if clock < self.restart_at[deployment_id]:
                wait = int(self.restart_at[deployment_id] - clock + 0.999)
                await self._report(item, state='RUNNING', health='DEGRADED', instances=self._worker_rows(deployment_id, current),
                                   message=f'Worker exited; restart {self.crashes[deployment_id]} of {MAX_CRASH_RESTARTS} in {wait} s',
                                   logs=self._local_logs(deployment_id, len(current)))
                return
            self.restart_at.pop(deployment_id, None)
        else:
            self.crashes.pop(deployment_id, None)  # new configuration: new crash budget
            self.restart_at.pop(deployment_id, None)
        directory = self._deployment_dir(deployment_id)
        work = directory / 'package'
        installed = self._installed_manifest(item, work)
        staging = directory / 'package.new'
        secret_file = directory / '.deployment-secrets.json'
        secret_staging = directory / '.deployment-secrets.json.new'
        if installed is None:
            # Download before stopping anything: a Control Plane or network
            # failure here must leave the current workers running.
            package, digest = await self._package(item)
        try:
            # Unpacked and written next to the running version, which is stopped only
            # when everything is there: a full disk used to end it without a successor.
            if installed is not None:
                manifest = installed  # crash restart: same package, no download needed
            else:
                if staging.exists():
                    shutil.rmtree(staging)
                manifest = extract_python_package(package, staging, digest)
            directory.mkdir(parents=True, exist_ok=True)
            secret_staging.unlink(missing_ok=True)
            with open(os.open(secret_staging, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'w', encoding='utf-8') as handle:
                handle.write(json.dumps(item.get('secrets') or {}))
            if manifest.get('applicationId') == item.get('applicationId'):
                self._stop_local(deployment_id)
                if installed is None:
                    self._package_marker(work).unlink(missing_ok=True)
                    if work.exists():
                        shutil.rmtree(work)
                    staging.replace(work)
                    key = self._package_key(item)
                    if key:
                        self._package_marker(work).write_text(key, encoding='utf-8')
                secret_staging.replace(secret_file)
        except OSError as error:
            if error.errno == errno.ENOSPC:
                # A full disk is a host condition, not a broken package: keep
                # the desired state and retry once space is freed.
                raise RuntimeError(f'Data-plane disk is full; cannot install the package in {directory}') from error
            raise DeploymentFailure(f'Deployment package cannot be installed: {error}') from error
        except (ValueError, zipfile.BadZipFile) as error:
            raise DeploymentFailure(f'Deployment package cannot be installed: {error}') from error
        finally:
            shutil.rmtree(staging, ignore_errors=True)
            try: secret_staging.unlink(missing_ok=True)
            except OSError: pass
        if manifest.get('applicationId') != item.get('applicationId'):
            raise DeploymentFailure('Deployment application identity does not match package')
        enabled = [task for task, state in (item.get('starterStates') or {}).items() if state != 'STOPPED']
        environment = {**worker_environment(), 'MINA_DEPLOYMENT_ID': deployment_id,
                       'MINA_ENVIRONMENT': item['environment'], 'MINA_SECRET_FILE': str(secret_file),
                       'MINA_ENABLED_STARTERS': json.dumps(enabled), 'PYTHONUNBUFFERED': '1'}
        if 'runtimeLookups' in item:
            environment['MINA_LOOKUP_FILE'] = str(lookup_path)
        environment.update(api_policy_wire.worker_variables(directory))
        environment.update(application_environment({key: environment[key] for key in
            ('MINA_DEPLOYMENT_ID', 'MINA_ENVIRONMENT', 'MINA_SECRET_FILE', 'MINA_ENABLED_STARTERS')}))
        python = env_value('MINA_PYTHON_EXECUTABLE') or sys.executable
        instances = []
        self.processes[deployment_id] = instances
        self.shutdown_grace[deployment_id] = shutdown_grace(environment.get(GRACE_VARIABLE))
        limits = log_files.normalize(item.get('runtimeLogging'))  # None from an older Control Plane
        engine_logs = limits is not None and log_files.engine_rotates(work / 'application')
        try:
            for index in range(max(1, int(item.get('desiredInstances') or 1))):
                log_file = directory / f'instance-{index+1}.log'
                capture, log_environment = self._prepare_logs(log_file, limits, engine_logs)
                worker_env = {**environment, **prepare_worker_heartbeat(log_file), **live_starters.prepare(log_file, enabled),
                              **self.ops.worker_environment(directory, index + 1), **log_environment}
                with capture.open('ab') as handle:
                    # Each worker leads its own process group so a stop request
                    # (Ctrl+Break / SIGTERM) reaches it and its children only.
                    flags = (subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0
                    instances.append(subprocess.Popen([python, '-m', 'application.main', '--environment', item['environment']],
                                                      cwd=work, env=worker_env, stdout=handle, stderr=subprocess.STDOUT,
                                                      creationflags=flags, start_new_session=os.name == 'posix'))
        except OSError as error:
            self._stop_local(deployment_id)
            raise DeploymentFailure(f'Python runtime could not be started: {error}') from error
        try:
            self._record_workers(deployment_id, instances)
        except OSError as error:
            LOG.warning('Could not record worker pids for %s: %s', deployment_id, error)
        self.started_at[deployment_id] = self._clock()
        self.local_revisions[deployment_id] = revision
        self.local_starters[deployment_id] = enabled
        await asyncio.sleep(.25)
        failed = [process.returncode for process in instances if process.poll() is not None]
        if failed:
            self._stop_local(deployment_id)
            raise DeploymentFailure(f'Python runtime exited during startup: {failed}')
        await self._report_local(item, instances)

    def _worker_rows(self, deployment_id, instances):
        rows = []
        for index, process in enumerate(instances, 1):
            alive = process.poll() is None
            usage = {}
            if alive:
                try:
                    worker = psutil.Process(process.pid)
                    usage = {**process_usage(worker, threads=True, thread_limit=16),
                             'startedAt': datetime.fromtimestamp(worker.create_time(), timezone.utc).isoformat(timespec='seconds')}
                except (psutil.Error, OSError, TypeError, ValueError):
                    pass
            rows.append({'id': f'{deployment_id[:8]}-{index}', 'pid': process.pid, 'state': 'RUNNING' if alive else 'FAILED', **usage})
        return rows

    async def _report_local(self, item, instances):
        deployment_id = item['id']
        directory = self._deployment_dir(deployment_id)
        checks = [(f'{deployment_id[:8]}-{index}', process.poll() is None, directory / f'instance-{index}.log')
                  for index, process in enumerate(instances, 1)]
        rows = self._worker_rows(deployment_id, instances)
        health = live_starters.with_errors(check_workers(checks), [log for _id, _alive, log in checks])
        await self._report(item, state='FAILED' if health['status'] == 'UNHEALTHY' else 'RUNNING',
                           message=health['message'], health=health['status'], instances=rows, health_details=health,
                           logs=self._local_logs(deployment_id, len(instances)))

    async def _ship_local_timings(self, item):
        cursors = item.get('activityMetricOffsets')
        if cursors is None:
            return
        deployment_id = item['id']
        endpoint = self._endpoint(f'/agent/deployments/{deployment_id}/activity-metrics')
        for path in self._deployment_dir(deployment_id).glob('instance-*.log'):
            instance = f'{deployment_id[:8]}-{path.stem.removeprefix("instance-")}'
            for _ in range(MAX_BATCHES_PER_LOG):
                batch = await asyncio.to_thread(read_batch, path, instance, cursors)
                if batch is None:
                    break
                response = await self._request('POST', endpoint, json=batch)
                cursors[batch['source']] = response.json()['offset']

    async def _ship_api_usage(self, item):
        """Upload API usage files written by workers (API management), then remove them."""
        files = await asyncio.to_thread(api_policy_wire.pending_usage, self._deployment_dir(item['id']))
        if files:
            await self._request('POST', self._endpoint(f'/agent/deployments/{item["id"]}/api-usage'),
                                json={'files': [document for _path, document in files]})
            await asyncio.to_thread(api_policy_wire.forget_usage, files)

    def _kubernetes(self):
        if self._k8s is None:
            try:
                from kubernetes import client, config
            except ImportError as error:
                raise RuntimeError('Kubernetes mode requires the kubernetes Python client') from error
            try: config.load_incluster_config()
            except config.ConfigException: config.load_kube_config()
            self._k8s = (client.CoreV1Api(), client.AppsV1Api())
        return self._k8s

    @staticmethod
    def _k8s_name(deployment_id: str) -> str:
        return 'mina-' + re.sub(r'[^a-z0-9-]', '-', deployment_id.lower())[:50].strip('-')

    def _plane_label(self) -> str:
        """Kubernetes label value (<=63 chars) unique per plane id.

        Long ids get a hash suffix so two planes sharing a 63-char prefix never
        select (and clean up) each other's workloads."""
        value = re.sub(r'[^A-Za-z0-9_.-]', '-', self.settings.plane_id)
        if len(value) > 63 or value != self.settings.plane_id:
            suffix = hashlib.sha256(self.settings.plane_id.encode()).hexdigest()[:10]
            value = value[:52].rstrip('-_.') + '-' + suffix
        return re.sub(r'^[^A-Za-z0-9]+|[^A-Za-z0-9]+$', '', value) or 'plane'

    async def _delete_kubernetes_workload(self, deployment_id: str, namespace: str):
        """Remove a deployment's Deployment, Service and both Secrets (idempotent)."""
        from kubernetes.client.exceptions import ApiException
        core, apps = self._kubernetes()
        name = self._k8s_name(deployment_id)
        for method in (lambda: apps.delete_namespaced_deployment(name, namespace),
                       lambda: core.delete_namespaced_service(name, namespace),
                       lambda: core.delete_namespaced_secret(f'{name}-agent', namespace),
                       lambda: core.delete_namespaced_secret(f'{name}-runtime', namespace)):
            try: await asyncio.to_thread(method)
            except ApiException as error:
                if error.status != 404: raise

    async def _cleanup_kubernetes(self, keep: set[str]):
        """Delete workloads this agent created for deployments that are no longer listed.

        Covers deleted application records and deployments moved to another
        data plane. Only objects labelled for this plane are touched."""
        core, apps = self._kubernetes()
        selector = f'app.kubernetes.io/managed-by=mina-python-agent,mina-data-plane={self._plane_label()}'
        for namespace in self.settings.namespaces:
            owned = set()
            for listing in (lambda: apps.list_namespaced_deployment(namespace, label_selector=selector),
                            lambda: core.list_namespaced_secret(namespace, label_selector=selector),
                            lambda: core.list_namespaced_service(namespace, label_selector=selector)):
                result = await asyncio.to_thread(listing)
                owned.update((getattr(entry.metadata, 'labels', None) or {}).get('mina-deployment') for entry in result.items)
            for deployment_id in sorted(value for value in owned if value and value not in keep):
                LOG.info('Removing Kubernetes workload for unlisted deployment %s in %s', deployment_id, namespace)
                await self._delete_kubernetes_workload(deployment_id, namespace)

    async def _reconcile_kubernetes(self, item: dict):
        from kubernetes.client.exceptions import ApiException
        core, apps = self._kubernetes()
        namespace = str(item.get('namespace') or '')
        if namespace not in self.settings.namespaces:
            raise DeploymentFailure(f'Namespace {namespace!r} is not permitted for this agent')
        name = self._k8s_name(item['id'])
        agent_secret_name, runtime_secret_name = f'{name}-agent', f'{name}-runtime'
        if item.get('state') in {'STOPPED', 'UNDEPLOYED'}:
            # Only an explicit desired state removes the workload. FAILED is a
            # *reported* state (possibly from a transient error) and must not
            # tear down pods that Kubernetes may still be serving.
            await self._delete_kubernetes_workload(item['id'], namespace)
            return
        if item.get('state') != 'RUNNING': return
        if (item.get('pythonSource') or {}).get('entrypoint') != 'application/main.py': return
        labels = {'app.kubernetes.io/name': name, 'app.kubernetes.io/managed-by': 'mina-python-agent',
                  'mina-deployment': item['id'], 'mina-data-plane': self._plane_label()}
        secret_values = item.get('secrets') or {}
        def apply_secret(secret_name: str, values: dict):
            body = {'apiVersion': 'v1', 'kind': 'Secret', 'metadata': {'name': secret_name, 'namespace': namespace, 'labels': labels},
                    'type': 'Opaque', 'stringData': values}
            try: core.create_namespaced_secret(namespace, body)
            except ApiException as error:
                if error.status != 409: raise
                core.patch_namespaced_secret(secret_name, namespace, body)
        await asyncio.to_thread(apply_secret, agent_secret_name, {'agentKey': self.settings.key})
        runtime_files = {'secrets.json': json.dumps(secret_values)}
        if 'runtimeLookups' in item:
            runtime_files['lookup-overrides.json'] = json.dumps(item['runtimeLookups'])
        if isinstance(item.get('apiPolicy'), dict):  # API management: enforced by the pods' listeners
            runtime_files[api_policy_wire.POLICY_NAME] = json.dumps(item['apiPolicy'], sort_keys=True)
        await asyncio.to_thread(apply_secret, runtime_secret_name, runtime_files)
        enabled = [task for task, state in (item.get('starterStates') or {}).items() if state != 'STOPPED']
        common_env = [
            {'name': 'MINA_CONTROL_PLANE_URL', 'value': self.settings.control_plane_url},
            {'name': 'MINA_DATA_PLANE_ID', 'value': self.settings.plane_id},
            {'name': 'MINA_DEPLOYMENT_ID', 'value': item['id']},
            {'name': 'MINA_APPLICATION_ID', 'value': str(item.get('applicationId') or '')},
            {'name': 'MINA_ENVIRONMENT', 'value': item['environment']},
            {'name': 'MINA_ENABLED_STARTERS', 'value': json.dumps(enabled)},
        ]
        if 'runtimeLookups' in item:
            common_env.append({'name':'MINA_LOOKUP_FILE', 'value':'/run/mina/lookup-overrides.json'})
        common_env += [{'name': 'FABRIC_' + value['name'].removeprefix('MINA_'), 'value': value['value']} for value in common_env]
        if isinstance(item.get('apiPolicy'), dict):
            common_env.append({'name': 'MINA_API_POLICY_FILE', 'value': '/run/mina/' + api_policy_wire.POLICY_NAME})
        shared_mount = {'name': 'application', 'mountPath': '/work'}
        auth_mount = {'name': 'agent-credential', 'mountPath': '/run/mina-agent', 'readOnly': True}
        runtime_mount = {'name': 'runtime-secrets', 'mountPath': '/run/mina', 'readOnly': True}
        volumes = [{'name': 'application', 'emptyDir': {}},
                   {'name': 'agent-credential', 'secret': {'secretName': agent_secret_name}},
                   {'name': 'runtime-secrets', 'secret': {'secretName': runtime_secret_name}}]
        driver_mounts = []
        driver_pvc = env_value('MINA_K8S_DRIVER_PVC', '').strip()
        if driver_pvc:
            volumes.append({'name': 'vendor-drivers', 'persistentVolumeClaim': {'claimName': driver_pvc}})
            driver_mounts.append({'name': 'vendor-drivers', 'mountPath': '/opt/mina/drivers', 'readOnly': True})
        heartbeat_file = '/tmp/mina-worker.heartbeat'
        readiness_command = (
            'import os,time; from pathlib import Path; '
            'marker=Path(os.environ["MINA_WORKER_HEARTBEAT_FILE"]); '
            'raise SystemExit(int(Path("application/runtime_heartbeat.py").is_file() and '
            '(not marker.is_file() or time.time()-marker.stat().st_mtime>=30 or marker.read_text()=="starting")))'
        )
        # Kubernetes routes requests to a stopping pod for a moment and kills it after 30 s by default, which
        # is also the engine's own grace period: wait before the signal, and leave time to finish after it.
        grace = shutdown_grace(secret_values.get(GRACE_VARIABLE))
        pod = {'metadata': {'labels': labels}, 'spec': {
            'terminationGracePeriodSeconds': int(PRE_STOP_SECONDS + grace + 15),
            'securityContext': {'runAsNonRoot': True, 'runAsUser': 10001, 'fsGroup': 10001},
            'volumes': volumes,
            'initContainers': [{'name': 'package-fetch', 'image': self.settings.image,
                                'command': ['python', '-m', 'administrator.agent.bootstrap'],
                                'env': common_env + [{'name': 'MINA_AGENT_KEY_FILE', 'value': '/run/mina-agent/agentKey'},
                                                     {'name': 'MINA_APPLICATION_WORKDIR', 'value': '/work'}],
                                'volumeMounts': [shared_mount, auth_mount]}],
            'containers': [{'name': 'python-runtime', 'image': self.settings.image,
                            'command': ['python', '-m', 'application.main', '--environment', item['environment']],
                            'workingDir': '/work',
                            'lifecycle': {'preStop': {'exec': {'command': ['python', '-c', f'import time; time.sleep({PRE_STOP_SECONDS})']}}},
                            'env': common_env + [{'name': 'MINA_SECRET_FILE', 'value': '/run/mina/secrets.json'},
                                                 {'name': 'FABRIC_SECRET_FILE', 'value': '/run/mina/secrets.json'},
                                                 {'name': 'MINA_WORKER_HEARTBEAT_FILE', 'value': heartbeat_file},
                                                 {'name': 'PYTHONPATH', 'value': '/work:/opt/agent'}],
                            'readinessProbe': {'exec': {'command': ['python', '-c', readiness_command]},
                                               'periodSeconds': 10, 'timeoutSeconds': 3, 'failureThreshold': 2},
                            'volumeMounts': [shared_mount, runtime_mount, *driver_mounts],
                            'ports': [{'name': 'http', 'containerPort': 8787}],
                            'resources': {'requests': {'cpu': '100m', 'memory': '256Mi'},
                                          'limits': {'cpu': '1', 'memory': '1Gi'}}}]}}
        revision = self._revision({'packageId': item['packageId'], 'packageRevision': item.get('packageRevision'),
                                   'secrets': secret_values, 'starters': enabled, 'environment': item['environment'],
                                   'runtimeGeneration': item.get('runtimeGeneration')})
        pod['metadata']['annotations'] = {'mina/revision': revision}
        body = {'apiVersion': 'apps/v1', 'kind': 'Deployment', 'metadata': {'name': name, 'namespace': namespace, 'labels': labels},
                'spec': {'replicas': max(1, int(item.get('desiredInstances') or 1)),
                         'selector': {'matchLabels': {'mina-deployment': item['id']}}, 'template': pod}}
        def apply_deployment():
            try: apps.create_namespaced_deployment(namespace, body)
            except ApiException as error:
                if error.status != 409: raise
                apps.patch_namespaced_deployment(name, namespace, body)
            return apps.read_namespaced_deployment(name, namespace)
        deployed = await asyncio.to_thread(apply_deployment)
        service = {'apiVersion': 'v1', 'kind': 'Service', 'metadata': {'name': name, 'namespace': namespace, 'labels': labels},
                   'spec': {'selector': {'mina-deployment': item['id']},
                            'ports': [{'name': 'http', 'port': 8787, 'targetPort': 'http'}]}}
        def apply_service():
            try: core.create_namespaced_service(namespace, service)
            except ApiException as error:
                if error.status != 409: raise
                core.patch_namespaced_service(name, namespace, service)
        await asyncio.to_thread(apply_service)
        ready = int(getattr(deployed.status, 'ready_replicas', 0) or 0)
        desired = int(body['spec']['replicas'])
        await self._report(item, state='RUNNING' if ready == desired else item['state'],
                           message=f'Python Kubernetes replicas ready: {ready}/{desired}',
                           health='HEALTHY' if ready == desired else 'DEGRADED', ready_instances=ready,
                           health_details={'source': 'kubernetes-readiness'})

    async def once(self):
        await self._heartbeat()
        response = await self._request('GET', self._endpoint('/agent/deployments'))
        deployments = response.json()
        # The listing decides which workers live. A body that is not a list of
        # identified deployments (proxy page, error object, truncated reply)
        # must never be read as "nothing is assigned" and stop every workload.
        if not isinstance(deployments, list) or not all(
                isinstance(item, dict) and isinstance(item.get('id'), str) and item['id'] for item in deployments):
            raise ValueError('The Control Plane returned an invalid desired-state listing; keeping current workloads')
        self.desired = {item['id']: item for item in deployments
                        if (item.get('pythonSource') or {}).get('entrypoint') == 'application/main.py'}
        seen = set()
        if self.settings.mode == 'local':
            # Workers drain on stop (up to their grace period): stop every
            # deployment that is no longer RUNNING together, not one by one.
            stopping = {item['id']: bool(item.get('forceStop')) for item in deployments
                        if item['id'] in self.processes and item.get('state') != 'RUNNING'
                        and (item.get('pythonSource') or {}).get('entrypoint') == 'application/main.py'}
            if len(stopping) > 1:
                self._stop_many(stopping)
        for item in deployments:
            if (item.get('pythonSource') or {}).get('entrypoint') != 'application/main.py': continue
            seen.add(item['id'])
            try:
                if self.settings.mode == 'kubernetes': await self._reconcile_kubernetes(item)
                else: await self._reconcile_local(item)
            except DeploymentFailure as error:
                LOG.error('Deployment %s failed: %s', item.get('id'), error)
                try:
                    await self._report(item, state='FAILED', message=str(error), health='UNHEALTHY')
                except Exception as problem:  # the other applications of this machine must still be looked after
                    LOG.warning('Could not report the failure of %s: %s', item.get('id'), problem)
            except Exception as error:
                # Transient: keep the current state and workload, note it in health.
                LOG.exception('Deployment reconciliation error (transient): %s', item.get('id'))
                try:
                    await self._report_transient(item, error)
                except Exception:
                    LOG.warning('Could not report reconciliation error for %s', item.get('id'))
            if self.settings.mode == 'local':
                try:
                    await self._ship_local_timings(item)
                except Exception:
                    LOG.exception('Activity metrics upload failed for %s', item.get('id'))
                try:
                    await self._ship_api_usage(item)
                except Exception as error:
                    LOG.warning('API usage upload failed for %s: %s', item.get('id'), type(error).__name__)
        if self.settings.mode == 'local':
            unlisted = set(self.processes) - seen
            if unlisted: self._stop_many({deployment_id: False for deployment_id in sorted(unlisted)})
            # Undeployed (unlisted) deployments: drop their supervision state too,
            # or every deployment ever run kept entries for the agent's lifetime.
            for state in (self.crashes, self.restart_at, self.started_at):
                for deployment_id in [key for key in state if key not in seen and key not in self.processes]:
                    state.pop(deployment_id, None)
            try:
                self._stop_orphans(keep=seen)  # workers left by an earlier agent process
                self._forget_undeployed({item['id'] for item in deployments if item.get('state') != 'UNDEPLOYED'})
            except OSError:
                LOG.exception('Orphaned worker cleanup failed')
        else:
            # Keep every listed deployment that was not explicitly stopped or
            # undeployed (RUNNING, DEPLOYED, FAILED...): only removal from the
            # list or an explicit stop deletes a workload.
            keep = {item['id'] for item in deployments
                    if item.get('id') in seen and item.get('state') not in {'STOPPED', 'UNDEPLOYED'}}
            try:
                await self._cleanup_kubernetes(keep)
            except Exception:
                LOG.exception('Kubernetes workload cleanup failed')
        try:
            await self.ops.sync(deployments)  # runtime operations: commands, intake controls, failed jobs, status
        except httpx.HTTPError as error:
            # The connection was lost during this call: no stack trace, and not one line in every cycle.
            now = self._clock()
            if self._operations_logged_at is None or now - self._operations_logged_at >= 300:
                self._operations_logged_at = now
                LOG.warning('Runtime operations sync failed: %s: %s', type(error).__name__, error)
        except Exception:
            LOG.exception('Runtime operations sync failed')

    async def _supervise_offline(self):
        """Keep the Data Plane running while the Control Plane is unreachable.

        Uses the last desired state: crashed local workers are restarted (with
        the usual backoff) from the installed package. Nothing is stopped
        because of the outage and nothing is reported until it is over."""
        if self.settings.mode != 'local':
            return  # Kubernetes restarts its own pods.
        self._offline = True
        try:
            for deployment_id, item in list(self.desired.items()):
                if item.get('state') != 'RUNNING' or deployment_id not in self.processes:
                    continue
                try:
                    await self._reconcile_local(item)
                except DeploymentFailure as error:
                    LOG.error('Deployment %s failed while the Control Plane is unreachable: %s', deployment_id, error)
                except Exception as error:
                    LOG.warning('Deployment %s cannot be supervised offline: %s', deployment_id, error)
        finally:
            self._offline = False

    async def run(self):
        failures, lost_at, logged_at, untrusted = 0, 0.0, 0.0, False
        while True:
            try:
                await self.once()
                if failures: LOG.info('The Control Plane is reachable again after %.0f seconds (%s failed attempts)', self._clock() - lost_at, failures)
                failures = 0
            except asyncio.CancelledError: raise
            except Exception as error:
                failures += 1
                now = self._clock()
                if failures == 1: lost_at, untrusted = now, False
                # A restart often starts as 'connection refused'. A certificate that is then refused does not
                # go away by itself, so it is written at once, not only with the next line after 5 minutes.
                refused = 'CERTIFICATE_VERIFY_FAILED' in str(error)
                if failures == 1 or now - logged_at >= 300 or refused and not untrusted:
                    untrusted = untrusted or refused
                    # An unreachable or refusing Control Plane needs no stack trace; anything else does.
                    logged_at = now
                    LOG.error('Data-plane reconciliation failed (attempt %s, for %.0f seconds): %s: %s', failures, now - lost_at,
                              type(error).__name__, error, exc_info=not isinstance(error, httpx.HTTPError))
                try: await self._reload_ca()
                except Exception as problem: LOG.warning('MINA_AGENT_CA_BUNDLE cannot be read: %s', problem)
                try:
                    await self._supervise_offline()
                except asyncio.CancelledError: raise
                except Exception:
                    LOG.exception('Offline worker supervision failed')
            # While the Control Plane is down (restart, upgrade) back off instead
            # of retrying at the poll rate; workers keep running meanwhile.
            delay = self.settings.poll_seconds if not failures else min(MAX_RECONNECT_SECONDS, self.settings.poll_seconds * 2 ** min(failures, 6)) * random.uniform(.75, 1)
            await asyncio.sleep(delay)


def lock_state_dir(state_dir: Path):
    """One local agent per state directory: a second one would stop the first one's workers as
    orphans, and the first would start them again, without end. The lock ends with the process."""
    state_dir.mkdir(parents=True, exist_ok=True)
    handle = open(state_dir / '.agent.lock', 'a+b')
    try:
        if os.name == 'nt':
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        handle.close()
        if error.errno not in {errno.EACCES, errno.EAGAIN, errno.EDEADLK}:
            LOG.warning('%s cannot be locked: %s', state_dir, error)  # some network file systems have no locks
            return None
        raise SystemExit(f'Another data-plane agent already uses {state_dir}. Stop it first, or give this one its own MINA_AGENT_STATE_DIR.')
    return handle


async def _main():
    settings = Settings.from_environment()
    lock = lock_state_dir(settings.state_dir) if settings.mode == 'local' else None
    try: await _run_agent(settings)
    finally:
        if lock is not None: lock.close()


async def _run_agent(settings: Settings):
    agent = PythonAgent(settings)
    task = asyncio.current_task()
    if os.name != 'nt' and task is not None:
        import signal
        # systemd/Kubernetes stop with SIGTERM; without a handler Python exits
        # at once and skips close(), orphaning every worker mid-job.
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, task.cancel)
    try: await agent.run()
    except asyncio.CancelledError: LOG.info('Stopping the data-plane agent; draining workers')
    finally: await agent.close()


class IsoTimeFormatter(logging.Formatter):
    """ISO 8601 timestamps with the UTC offset, so agent records from machines in
    different time zones can be ordered against Control Plane and worker logs."""
    def formatTime(self, record, datefmt=None):
        from datetime import datetime
        return datetime.fromtimestamp(record.created).astimezone().isoformat(timespec='milliseconds')


def main() -> int:
    handler = logging.StreamHandler()
    handler.setFormatter(IsoTimeFormatter('%(asctime)s %(levelname)s %(message)s'))
    # Accept "info" as well as "INFO"; an unknown name used to stop the agent at start.
    level = logging.getLevelName(str(env_value('MINA_AGENT_LOG_LEVEL', 'INFO') or 'INFO').strip().upper())
    logging.basicConfig(level=level if isinstance(level, int) else logging.INFO, handlers=[handler])
    try: asyncio.run(_main())
    except KeyboardInterrupt: return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
