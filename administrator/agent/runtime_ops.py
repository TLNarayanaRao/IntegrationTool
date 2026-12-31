"""Agent side of the Control Plane runtime operations (see administrator/app/runtime_ops.py).

Each reconciliation cycle the agent

1. polls ``GET /agent/ops/sync`` for queued runtime commands and the intake
   control documents of its deployments,
2. writes each control document to ``<deployment>/runtime-ops/controls.json``
   (the engine re-reads it: no restart),
3. uploads failed jobs captured by the engine (files are deleted only after
   the Control Plane stored them),
4. posts the engine status of every running worker,
5. runs commands (``run-job``: replay or run-now) with ``--replay-file`` in
   the installed package, at most ``MAX_PARALLEL`` at a time.

Commands are journaled on disk before they start and never run twice: a
command that is delivered again only re-posts its stored result, and one that
was running when the agent stopped is reported ``UNKNOWN``.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
import time
from collections.abc import Awaitable
from pathlib import Path
from typing import Any

import httpx

from ..app.compat import application_environment, env_value, worker_environment
from ..app.job_runner import run_job_process

LOG = logging.getLogger('mina.agent.ops')
MAX_PARALLEL = 4
MAX_JOURNAL = 1000
UPLOAD_BATCH = 50
UPLOAD_BYTES = 8 * 1024 * 1024  # of failed-job files in one request; a proxy may refuse a larger body


class AgentRuntimeOps:
    def __init__(self, agent: Any):
        self.agent = agent
        self.running: dict[str, asyncio.Task] = {}
        self.supported = True  # False after the Control Plane answered 404 (older version)

    # ------------------------------------------------------------- files
    def ops_dir(self, deployment_id: str) -> Path:
        return self.agent._deployment_dir(deployment_id) / 'runtime-ops'

    def worker_environment(self, directory: Path, index: int) -> dict[str, str]:
        """Extra environment for worker ``index`` of a deployment (control, failed jobs, status)."""
        deployment_id = directory.name
        ops = directory / 'runtime-ops'
        return {'MINA_CONTROL_FILE': str(ops / 'controls.json'), 'MINA_FAILED_JOBS_DIR': str(ops / 'failed'),
                'MINA_RUNTIME_STATUS_FILE': str(ops / f'status-{index}.json'),
                'MINA_INSTANCE_ID': f'{deployment_id[:8]}-{index}'}

    @staticmethod
    def _write(path: Path, body: bytes) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.read_bytes() == body:
            return
        temporary = path.with_name(f'.{path.name}.tmp')
        temporary.write_bytes(body)
        if os.name != 'nt':
            temporary.chmod(0o600)
        temporary.replace(path)

    def _journal_path(self) -> Path:
        return self.agent.settings.state_dir / 'runtime-ops-journal.json'

    def journal(self) -> dict[str, Any]:
        try:
            value = json.loads(self._journal_path().read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        return value if isinstance(value, dict) else {}

    def _save_journal(self, value: dict[str, Any]) -> None:
        if len(value) > MAX_JOURNAL:
            value = dict(sorted(value.items(), key=lambda pair: pair[1].get('at', 0))[-MAX_JOURNAL:])
        self._write(self._journal_path(), json.dumps(value).encode('utf-8'))

    # -------------------------------------------------------------- sync
    async def sync(self, deployments: list[dict]) -> None:
        if not self.supported:
            return
        mode = self.agent.settings.mode
        try:
            response = await self.agent._request('GET', self.agent._endpoint('/agent/ops/sync'), params={'mode': mode})
        except Exception as error:
            if getattr(getattr(error, 'response', None), 'status_code', None) == 404:
                LOG.info('The Control Plane has no runtime operations; disabling them for this agent process')
                self.supported = False
                return
            raise
        document = response.json()
        by_id = {item.get('id'): item for item in deployments}
        if mode == 'local':
            for deployment_id, controls in (document.get('controls') or {}).items():
                if deployment_id in by_id:
                    try:
                        self._write(self.ops_dir(deployment_id) / 'controls.json', json.dumps(controls, sort_keys=True).encode('utf-8'))
                    except (OSError, ValueError) as error:
                        LOG.warning('Could not write intake controls for %s: %s', deployment_id, error)
            for deployment_id in list(self.agent.processes):
                await self._alone(self._upload_failed_jobs(deployment_id), f'failed jobs of {deployment_id}')
                await self._alone(self._post_status(deployment_id), f'status of {deployment_id}')
        for command in document.get('commands') or []:
            await self._alone(self._handle(command, by_id.get(command.get('deploymentId'))), f'command {command.get("id")}')

    @staticmethod
    async def _alone(work: Awaitable[None], label: str) -> None:
        """A refused request concerns one application or command: the others go on. A lost connection ends the sync."""
        try:
            await work
        except httpx.TransportError:
            raise
        except Exception as error:
            LOG.warning('Runtime operations: %s could not be exchanged: %s: %s', label, type(error).__name__, error)

    async def _upload_failed_jobs(self, deployment_id: str) -> None:
        directory = self.ops_dir(deployment_id) / 'failed'
        if not directory.is_dir():
            return
        files = sorted(directory.glob('*.json'))[:UPLOAD_BATCH * 4]
        for batch in self._batches(files):
            jobs = []
            for path in batch:
                try:
                    # NaN and Infinity cannot be sent; one such record must not stop the others.
                    jobs.append(json.loads(path.read_text(encoding='utf-8'), parse_constant=str))
                except (OSError, ValueError):
                    path.unlink(missing_ok=True)  # torn write of a crashed worker: unusable
                    jobs.append(None)
            payload = [job for job in jobs if isinstance(job, dict)]
            if not payload:
                continue
            response = await self.agent._request('POST', self.agent._endpoint(f'/agent/ops/deployments/{deployment_id}/failed-jobs'),
                                                 json={'jobs': payload})
            accepted = set(response.json().get('accepted') or [])
            for path, job in zip(batch, jobs):
                if isinstance(job, dict) and job.get('id') in accepted:
                    path.unlink(missing_ok=True)

    @staticmethod
    def _batches(files: list[Path]) -> list[list[Path]]:
        output, size = [], 0
        for path in files:
            try:
                length = path.stat().st_size
            except OSError:
                length = 0
            if not output or len(output[-1]) >= UPLOAD_BATCH or size + length > UPLOAD_BYTES:
                output.append([])
                size = 0
            output[-1].append(path)
            size += length
        return output

    async def _post_status(self, deployment_id: str) -> None:
        directory = self.ops_dir(deployment_id)
        instances = []
        for index, process in enumerate(self.agent.processes.get(deployment_id) or [], 1):
            if process.poll() is not None:
                continue
            try:
                instances.append(json.loads((directory / f'status-{index}.json').read_text(encoding='utf-8')))
            except (OSError, ValueError):
                continue
        await self.agent._request('POST', self.agent._endpoint(f'/agent/ops/deployments/{deployment_id}/status'),
                                  json={'instances': instances})

    # ---------------------------------------------------------- commands
    async def _result(self, command_id: str, status: str, result: dict[str, Any]) -> None:
        await self.agent._request('POST', self.agent._endpoint(f'/agent/ops/commands/{command_id}/result'), json={
            'status': status, 'exitCode': result.get('exitCode'), 'message': str(result.get('message') or '')[:2000],
            'stderrTail': str(result.get('stderrTail') or '')[-8000:],
            'report': {key: result.get(key) for key in ('jobStatus', 'correlationId', 'runId', 'durationMs', 'fault', 'outputPreview', 'output')
                       if key != 'output' or result.get('output') is not None}})

    async def _handle(self, command: dict[str, Any], item: dict | None) -> None:
        command_id = str(command.get('id') or '')
        if not command_id or command_id in self.running:
            return
        journal = self.journal()
        entry = journal.get(command_id)
        if entry is not None:
            if entry.get('state') == 'done':
                await self._result(command_id, entry['status'], entry.get('result') or {})
            else:  # it was running when this agent process stopped
                result = {'message': 'The data-plane agent restarted while this job ran; it may or may not have completed '
                                     'and is not re-run.'}
                journal[command_id] = {'state': 'done', 'status': 'UNKNOWN', 'result': result, 'at': time.time()}
                self._save_journal(journal)
                await self._result(command_id, 'UNKNOWN', result)
            return
        problem = self._unsupported(command, item)
        if problem:
            journal[command_id] = {'state': 'done', 'status': 'FAILED', 'result': {'message': problem}, 'at': time.time()}
            self._save_journal(journal)
            await self._result(command_id, 'FAILED', {'message': problem})
            return
        if len(self.running) >= MAX_PARALLEL:
            return  # delivered again on the next poll
        journal[command_id] = {'state': 'running', 'at': time.time()}
        self._save_journal(journal)  # before the job starts: at most once
        self.running[command_id] = asyncio.create_task(self._execute(command, item))

    def _unsupported(self, command: dict[str, Any], item: dict | None) -> str | None:
        if command.get('type') != 'run-job':
            return f'Unsupported runtime command {command.get("type")!r}; upgrade the data-plane agent'
        if self.agent.settings.mode != 'local':
            return 'Running jobs on demand is not supported on Kubernetes data planes yet'
        if item is None:
            return 'The deployment is not assigned to this data plane'
        try:
            package = self.agent._deployment_dir(item['id']) / 'package'
        except ValueError as error:
            return str(error)
        if not (package / 'application' / 'main.py').is_file():
            return 'The deployment package is not installed on this data plane yet; start the deployment first'
        return None

    def _environment(self, item: dict) -> dict[str, str]:
        directory = self.agent._deployment_dir(item['id'])
        environment = {**worker_environment(), 'MINA_DEPLOYMENT_ID': item['id'], 'MINA_ENVIRONMENT': item['environment'],
                       'MINA_SECRET_FILE': str(directory / '.deployment-secrets.json'), 'PYTHONUNBUFFERED': '1',
                       'MINA_INSTANCE_ID': f'{item["id"][:8]}-job'}
        lookup = directory / 'lookup-overrides.json'
        if lookup.is_file():
            environment['MINA_LOOKUP_FILE'] = str(lookup)
        environment.update(application_environment({key: environment[key] for key in
                                                    ('MINA_DEPLOYMENT_ID', 'MINA_ENVIRONMENT', 'MINA_SECRET_FILE')}))
        return environment

    async def _execute(self, command: dict[str, Any], item: dict) -> None:
        command_id = command['id']
        try:
            python = env_value('MINA_PYTHON_EXECUTABLE') or sys.executable
            package = self.agent._deployment_dir(item['id']) / 'package'
            timeout = max(5, min(3600, int(command.get('timeoutSeconds') or 300)))
            status, result = await asyncio.to_thread(
                run_job_process, [python, '-m', 'application.main', '--environment', item['environment']], package,
                self._environment(item), command.get('job') or {}, timeout)
        except Exception as error:  # report, never leave the command running
            status, result = 'FAILED', {'message': f'The agent could not run the job: {error}'}
        journal = self.journal()
        # Message content is sent to the operator who asked, not kept in the journal.
        kept = {key: value for key, value in result.items() if key != 'output'}
        journal[command_id] = {'state': 'done', 'status': status, 'result': kept, 'at': time.time()}
        self._save_journal(journal)
        try:
            await self._result(command_id, status, result)
        except Exception:
            LOG.warning('Could not report command %s; it is re-sent and reported on the next poll', command_id)
        finally:
            self.running.pop(command_id, None)

    async def drain(self, timeout: float = 5.0) -> None:
        tasks = list(self.running.values())
        if tasks:
            await asyncio.wait(tasks, timeout=timeout)
