"""Reconcile Raw Python applications onto a local host or Kubernetes cluster."""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from .bootstrap import extract_python_package, MAX_ARCHIVE_BYTES
from ..app.activity_metric_wire import MAX_BATCHES_PER_LOG, read_batch
from ..app.compat import env_value, required_env, application_environment, worker_environment
from ..app.deployment_health import check_workers, prepare_worker_heartbeat
from ..app.worker_process import process_usage, psutil

LOG = logging.getLogger('mina.agent')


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
        return cls(
            control_plane_url=required_env('MINA_CONTROL_PLANE_URL').rstrip('/'),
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
        self.client = httpx.AsyncClient(base_url=settings.control_plane_url, timeout=httpx.Timeout(120.0, connect=15.0),
                                        headers={'x-control-plane-key': settings.key})
        self.processes: dict[str, list[subprocess.Popen]] = {}
        self.local_revisions: dict[str, str] = {}
        self._k8s = None

    async def close(self):
        await self.client.aclose()
        for deployment_id in list(self.processes): self._stop_local(deployment_id)

    def _endpoint(self, suffix: str) -> str:
        return f'/api/data-planes/{self.settings.plane_id}{suffix}'

    async def _request(self, method: str, path: str, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        response.raise_for_status()
        return response

    async def _report(self, item: dict, *, state: str, message: str, health: str, instances: list[dict] | None = None,
                      logs: list[dict] | None = None, ready_instances: int | None = None,
                      health_details: dict | None = None):
        payload = {'state': state, 'message': message, 'instances': instances or [],
                   'runtimeGeneration': item.get('runtimeGeneration'),
                   'lastError': message if state == 'FAILED' else None,
                   'health': {'status': health, 'message': message, **(health_details or {})}}
        if logs is not None: payload['logs'] = logs
        if ready_instances is not None: payload['health']['readyInstances'] = ready_instances
        await self._request('POST', self._endpoint(f'/agent/deployments/{item["id"]}/report'), json=payload)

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
        digest = response.headers.get('x-mina-package-sha256', '')
        if digest and hashlib.sha256(body).hexdigest() != digest: raise ValueError('Deployment package digest mismatch')
        return body, digest

    def _deployment_dir(self, deployment_id: str) -> Path:
        if not re.fullmatch(r'[A-Za-z0-9-]{8,80}', deployment_id): raise ValueError('Unsafe deployment identifier')
        directory = (self.settings.state_dir / deployment_id).resolve()
        if self.settings.state_dir not in directory.parents: raise ValueError('Deployment path escapes agent state directory')
        return directory

    def _stop_local(self, deployment_id: str, force=False):
        self.local_revisions.pop(deployment_id, None)
        for process in self.processes.pop(deployment_id, []):
            if process.poll() is None:
                process.kill() if force else process.terminate()
                try: process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill(); process.wait(timeout=5)

    def _local_logs(self, deployment_id: str, count: int) -> list[dict]:
        directory = self._deployment_dir(deployment_id)
        output = []
        for index in range(1, count + 1):
            path = directory / f'instance-{index}.log'
            if not path.is_file(): continue
            with path.open('rb') as stream:
                stream.seek(max(0, path.stat().st_size - 65536))
                lines = stream.read().decode('utf-8', errors='replace').splitlines()[-200:]
            output.append({'instanceId': f'{deployment_id[:8]}-{index}', 'lines': lines})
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
        current = self.processes.get(deployment_id) or []
        revision = hashlib.sha256(json.dumps({
            'packageId': item.get('packageId'), 'environment': item.get('environment'),
            'secrets': item.get('secrets') or {}, 'starterStates': item.get('starterStates') or {},
            'instances': item.get('desiredInstances') or 1,
            'runtimeGeneration': item.get('runtimeGeneration'),
        }, sort_keys=True).encode()).hexdigest()
        if (current and self.local_revisions.get(deployment_id) == revision
                and all(process.poll() is None for process in current)
                and len(current) == int(item.get('desiredInstances') or 1)):
            await self._report_local(item, current)
            return
        self._stop_local(deployment_id)
        directory = self._deployment_dir(deployment_id)
        package, digest = await self._package(item)
        work = directory / 'package'
        if work.exists():
            shutil.rmtree(work)
        manifest = extract_python_package(package, work, digest)
        if manifest.get('applicationId') != item.get('applicationId'):
            raise ValueError('Deployment application identity does not match package')
        secret_file = directory / '.deployment-secrets.json'
        secret_file.write_text(json.dumps(item.get('secrets') or {}), encoding='utf-8')
        if os.name != 'nt': secret_file.chmod(0o600)
        enabled = [task for task, state in (item.get('starterStates') or {}).items() if state != 'STOPPED']
        environment = {**worker_environment(), 'MINA_DEPLOYMENT_ID': deployment_id,
                       'MINA_ENVIRONMENT': item['environment'], 'MINA_SECRET_FILE': str(secret_file),
                       'MINA_ENABLED_STARTERS': json.dumps(enabled), 'PYTHONUNBUFFERED': '1'}
        if 'runtimeLookups' in item:
            environment['MINA_LOOKUP_FILE'] = str(lookup_path)
        environment.update(application_environment({key: environment[key] for key in
            ('MINA_DEPLOYMENT_ID', 'MINA_ENVIRONMENT', 'MINA_SECRET_FILE', 'MINA_ENABLED_STARTERS')}))
        python = env_value('MINA_PYTHON_EXECUTABLE') or sys.executable
        instances = []
        self.processes[deployment_id] = instances
        try:
            for index in range(max(1, int(item.get('desiredInstances') or 1))):
                log_file = directory / f'instance-{index+1}.log'
                worker_env = {**environment, **prepare_worker_heartbeat(log_file)}
                with log_file.open('ab') as handle:
                    flags = subprocess.CREATE_NO_WINDOW if os.name == 'nt' and hasattr(subprocess, 'CREATE_NO_WINDOW') else 0
                    instances.append(subprocess.Popen([python, '-m', 'application.main', '--environment', item['environment']],
                                                      cwd=work, env=worker_env, stdout=handle, stderr=subprocess.STDOUT,
                                                      creationflags=flags))
        except OSError:
            self._stop_local(deployment_id)
            raise
        self.local_revisions[deployment_id] = revision
        await asyncio.sleep(.25)
        failed = [process.returncode for process in instances if process.poll() is not None]
        if failed:
            self._stop_local(deployment_id)
            raise RuntimeError(f'Python runtime exited during startup: {failed}')
        await self._report_local(item, instances)

    async def _report_local(self, item, instances):
        deployment_id = item['id']
        directory = self._deployment_dir(deployment_id)
        checks = []
        rows = []
        for index, process in enumerate(instances, 1):
            instance_id = f'{deployment_id[:8]}-{index}'
            alive = process.poll() is None
            checks.append((instance_id, alive, directory / f'instance-{index}.log'))
            usage = {}
            if alive:
                try:
                    usage = process_usage(psutil.Process(process.pid), threads=True, thread_limit=16)
                except psutil.Error:
                    pass
            rows.append({'id': instance_id, 'pid': process.pid, 'state': 'RUNNING' if alive else 'FAILED', **usage})
        health = check_workers(checks)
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

    async def _reconcile_kubernetes(self, item: dict):
        from kubernetes.client.exceptions import ApiException
        core, apps = self._kubernetes()
        namespace = str(item.get('namespace') or '')
        if namespace not in self.settings.namespaces:
            raise ValueError(f'Namespace {namespace!r} is not permitted for this agent')
        name = self._k8s_name(item['id'])
        agent_secret_name, runtime_secret_name = f'{name}-agent', f'{name}-runtime'
        if item.get('state') in {'STOPPED', 'UNDEPLOYED'}:
            for method in (lambda: apps.delete_namespaced_deployment(name, namespace),
                           lambda: core.delete_namespaced_service(name, namespace),
                           lambda: core.delete_namespaced_secret(agent_secret_name, namespace),
                           lambda: core.delete_namespaced_secret(runtime_secret_name, namespace)):
                try: await asyncio.to_thread(method)
                except ApiException as error:
                    if error.status != 404: raise
            return
        if item.get('state') != 'RUNNING': return
        if (item.get('pythonSource') or {}).get('entrypoint') != 'application/main.py': return
        labels = {'app.kubernetes.io/name': name, 'app.kubernetes.io/managed-by': 'mina-python-agent',
                  'mina-deployment': item['id']}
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
            '(not marker.is_file() or time.time()-marker.stat().st_mtime>=30)))'
        )
        pod = {'metadata': {'labels': labels}, 'spec': {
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
        revision = hashlib.sha256(json.dumps({'packageId': item['packageId'], 'secrets': secret_values,
                                              'starters': enabled, 'environment': item['environment'],
                                              'runtimeGeneration': item.get('runtimeGeneration')}, sort_keys=True).encode()).hexdigest()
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
        seen = set()
        for item in deployments:
            if (item.get('pythonSource') or {}).get('entrypoint') != 'application/main.py': continue
            seen.add(item['id'])
            try:
                if self.settings.mode == 'kubernetes': await self._reconcile_kubernetes(item)
                else: await self._reconcile_local(item)
            except Exception as error:
                LOG.exception('Deployment reconciliation failed: %s', item.get('id'))
                await self._report(item, state='FAILED', message=str(error), health='UNHEALTHY')
            if self.settings.mode == 'local':
                try:
                    await self._ship_local_timings(item)
                except Exception:
                    LOG.exception('Activity metrics upload failed for %s', item.get('id'))
        if self.settings.mode == 'local':
            for deployment_id in set(self.processes) - seen: self._stop_local(deployment_id)

    async def run(self):
        while True:
            try: await self.once()
            except asyncio.CancelledError: raise
            except Exception: LOG.exception('Data-plane reconciliation failed')
            await asyncio.sleep(self.settings.poll_seconds)


async def _main():
    settings = Settings.from_environment()
    agent = PythonAgent(settings)
    try: await agent.run()
    finally: await agent.close()


def main() -> int:
    logging.basicConfig(level=env_value('MINA_AGENT_LOG_LEVEL', 'INFO'), format='%(asctime)s %(levelname)s %(message)s')
    try: asyncio.run(_main())
    except KeyboardInterrupt: return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
