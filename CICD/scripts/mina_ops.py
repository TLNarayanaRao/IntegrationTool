#!/usr/bin/env python3
"""Operate MINA applications through the Control Plane from a pipeline or a terminal.

    python CICD/scripts/mina_ops.py status  --environment dev --apps orders
    python CICD/scripts/mina_ops.py restart --environment qa  --apps "orders billing"
    python CICD/scripts/mina_ops.py scale   --environment qa  --apps orders --options "instances=3"
    python CICD/scripts/mina_ops.py undeploy --environment dev --apps orders --confirm dev
    python CICD/scripts/mina_ops.py operations        # every operation and its options

It calls the same Control Plane API as the console, so roles, scopes, change freezes,
protected environments and the audit log apply. It never overrides a freeze or a
protected environment; do that in the console. ``--dry-run`` shows what would happen.

Sign-in (never on the command line; the same variables as the deployment pipeline):
  MINA_CONTROL_PLANE_URL   https base URL
  MINA_DEPLOY_USERNAME     username of a service account
  MINA_DEPLOY_PASSWORD     its token (sent with HTTP Basic)
  MINA_CONTROL_PLANE_KEY   the token alone, for setups made before usernames
Scopes: read + operate; deploy for deploy, rollback, scale, configure, redeploy, move,
undeploy and delete; secrets for update-secrets.

Needs only Python 3.9 or later. Exit codes: 0 done, 1 failed, 2 wrong request,
3 refused by the Control Plane (sign-in, scope, freeze, protected environment, state),
4 not finished in time.
"""
from __future__ import annotations

import argparse
import base64
import http.client
import json
import os
import re
import shlex
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(os.environ.get('MINA_ROOT') or Path(__file__).resolve().parents[2])
NAME = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,159}$')
MAX_REPLY = 32 * 1024 * 1024
LIVE = {'RUNNING', 'DEGRADED', 'STARTING'}
FINAL_COMMANDS = {'SUCCEEDED', 'FAILED', 'EXPIRED', 'CANCELLED', 'UNKNOWN'}
POLL_SECONDS = 3.0


class OpsError(Exception):
    """The operation failed."""
    code = 1


class Unreachable(OpsError):
    """The Control Plane did not answer. While waiting for a result this passes; see Runner.wait."""


class UsageProblem(OpsError):
    code = 2


class Refused(OpsError):
    code = 3


class TimedOut(OpsError):
    code = 4


# --------------------------------------------------------------------------- output

def plain(value: Any, limit: int = 2000) -> str:
    """Text from the server or an application, safe to print in a pipeline log.

    GitHub runs lines that start with ``::`` (or contain ``##[``) as commands, so an
    application log line could otherwise set masks or annotations of the job."""
    text = str(value if value is not None else '')
    # The joiners inside an emoji (family, flags of regions) are not printable by themselves; without them the
    # symbol falls apart. Direction marks stay out: they can make a log line read differently than it is.
    text = ''.join(char if char == '\t' or char.isprintable() or joins(char) else ' ' for char in text)
    text = text.replace('##[', '## [')
    if text.lstrip().startswith('::'):
        text = text.replace('::', ': :', 1)
    return text if len(text) <= limit else text[:limit] + '...'


def joins(char: str) -> bool:
    return char in '\u200c\u200d' or 0xE0020 <= ord(char) <= 0xE007F


def say(text: str = '') -> None:
    print(plain(text, 8000), flush=True)


# --------------------------------------------------------------------------- Control Plane client

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would send the sign-in header to another address."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


class ControlPlane:
    def __init__(self, base: str, username: str, password: str, key: str, allow_http: bool = False, dry_run: bool = False) -> None:
        base, username, password, key = base.strip(), username.strip(), password.strip(), key.strip()  # pasted with a line end
        try:
            parts = urllib.parse.urlsplit(base)
            valid = parts.port is None or parts.port > 0
        except ValueError:
            valid = False
        if not valid or not base.isascii() or any(char.isspace() for char in base):
            raise UsageProblem('MINA_CONTROL_PLANE_URL is not a valid address; use for example https://control-plane.example:8443')
        if parts.scheme not in {'http', 'https'} or not parts.hostname:
            raise UsageProblem('MINA_CONTROL_PLANE_URL must be an https:// address')
        if parts.username or parts.password or parts.query or parts.fragment:
            raise UsageProblem('MINA_CONTROL_PLANE_URL must not contain a username, password, query or fragment')
        if parts.scheme == 'http' and parts.hostname not in {'localhost', '127.0.0.1', '::1'} and not allow_http:
            raise UsageProblem('use an https:// MINA_CONTROL_PLANE_URL: the password would travel unencrypted '
                               '(MINA_ALLOW_HTTP=1 accepts that on an isolated network)')
        self.base = base.rstrip('/')
        self.dry_run = dry_run
        if username or password:
            if not username:
                raise UsageProblem("set MINA_DEPLOY_USERNAME (the service account's username)")
            if not password:
                raise UsageProblem('set the MINA_DEPLOY_PASSWORD secret')
            if not NAME.match(username):
                raise UsageProblem('MINA_DEPLOY_USERNAME is not a valid username')
            if not re.match(r'^mina-sa_[A-Za-z0-9_-]+$', password):
                raise UsageProblem('MINA_DEPLOY_PASSWORD must be the token of a Control Plane service account '
                                   '(Security & access -> Service accounts)')
            token = base64.b64encode(f'{username}:{password}'.encode()).decode()
            self.headers = {'Authorization': f'Basic {token}'}
        elif key:
            if any(not char.isprintable() or char.isspace() for char in key) or not key.isascii():
                raise UsageProblem('MINA_CONTROL_PLANE_KEY has unsupported characters')
            self.headers = {'X-Control-Plane-Key': key}
        else:
            raise UsageProblem('set MINA_DEPLOY_USERNAME and MINA_DEPLOY_PASSWORD')
        self.opener = urllib.request.build_opener(NoRedirect, urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    def get(self, path: str, query: dict[str, Any] | None = None, timeout: float = 60) -> Any:
        return self.call('GET', path, None, query, timeout)

    def call(self, method: str, path: str, body: Any = None, query: dict[str, Any] | None = None, timeout: float = 300,
             reads: bool = False) -> Any:
        """One API call. Reads are repeated after a network problem; a change is repeated only when it
        certainly did not arrive, because doing it twice could restart or deploy twice."""
        reads = reads or method == 'GET'
        if self.dry_run and not reads:
            raise AssertionError(f'dry run must not change anything ({method} {path})')
        url = self.base + path
        values = {name: value for name, value in (query or {}).items() if value not in (None, '')}
        if values:
            url += '?' + urllib.parse.urlencode(values)
        data = None if body is None else json.dumps(body).encode()
        headers = {**self.headers, 'Accept': 'application/json', 'User-Agent': 'mina-ops'}
        if data is not None:
            headers['Content-Type'] = 'application/json'
        for attempt in range(1, 6):
            last = attempt == 5
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self.opener.open(request, timeout=timeout) as reply:
                    raw = reply.read(MAX_REPLY + 1)
                    wanted = reply.headers.get('Content-Length') or ''
                if wanted.isdigit() and len(raw) < min(int(wanted), MAX_REPLY + 1):
                    raise ConnectionError('the answer ended early')
                if len(raw) > MAX_REPLY:
                    raise OpsError(f'the answer to {path} is larger than {MAX_REPLY // 1024 // 1024} MB')
                try:
                    return json.loads(raw) if raw.strip() else None
                except ValueError:
                    raise OpsError(f'{self.base} did not answer like a MINA Control Plane (not JSON); '
                                   'check MINA_CONTROL_PLANE_URL') from None
            except urllib.error.HTTPError as error:
                with error:
                    detail = self.detail(error)
                    waits = error.headers.get('Retry-After') if error.headers else None
                if not last and ((error.code == 429 and waits) or (reads and error.code in {502, 503, 504})):
                    time.sleep(min(30.0, float(waits)) if waits and waits.isdigit() else 2.0 * attempt)
                    continue
                raise self.problem(error.code, detail) from None
            except (urllib.error.URLError, ConnectionError, socket.timeout, TimeoutError, ssl.SSLError, http.client.HTTPException) as error:
                reason = getattr(error, 'reason', error)
                if isinstance(reason, ssl.SSLCertVerificationError):
                    raise OpsError(f'the certificate of {self.base} is not trusted ({plain(reason.verify_message, 200)}); '
                                   'set SSL_CERT_FILE to your CA bundle') from None
                never_sent = isinstance(reason, (ConnectionRefusedError, socket.gaierror))
                if not last and (reads or never_sent):
                    time.sleep(2.0 * attempt)
                    continue
                if reads or never_sent:
                    raise Unreachable(f'cannot reach the Control Plane at {self.base}: {plain(reason, 200)}. Check MINA_CONTROL_PLANE_URL, '
                                      'that the Control Plane runs, and that this runner may connect to it') from None
                raise OpsError(f'the connection was lost before the Control Plane answered ({plain(reason, 200)}). The '
                               'operation may have been done: run status before repeating it') from None
        raise AssertionError('unreachable')

    @staticmethod
    def detail(error: urllib.error.HTTPError) -> str:
        try:
            value = json.loads(error.read(65536) or b'{}')
            detail = value.get('detail') if isinstance(value, dict) else None
        except (ValueError, OSError):
            detail = None
        if isinstance(detail, list):  # validation errors
            detail = '; '.join(str(item.get('msg') if isinstance(item, dict) else item) for item in detail[:5])
        elif isinstance(detail, dict):
            detail = detail.get('message') or json.dumps(detail)
        return plain(detail or '', 600)

    def problem(self, status: int, detail: str) -> OpsError:
        if status == 401:
            return Refused('the Control Plane refused the username or password')
        if 300 <= status < 400:
            return OpsError(f'{self.base} redirects to another address; use the final address in MINA_CONTROL_PLANE_URL')
        titles = {403: 'not allowed', 409: 'not possible now', 423: 'change freeze active', 428: 'protected environment'}
        if status in titles:
            return Refused(f'{titles[status]}: {detail or status}')
        return (Unreachable if status in {502, 503, 504} else OpsError)(f'HTTP {status}: {detail or "no details"}')


# --------------------------------------------------------------------------- options

def boolean(text: str) -> bool:
    if text.casefold() in {'true', 'yes', 'on', '1'}:
        return True
    if text.casefold() in {'false', 'no', 'off', '0'}:
        return False
    raise ValueError('use true or false')


def whole(low: int, high: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        value = int(text) if re.fullmatch(r'[0-9]{1,9}', text) else -1
        if not low <= value <= high:
            raise ValueError(f'use a whole number from {low} to {high}')
        return value
    return parse


def one_of(*values: str) -> Callable[[str], str]:
    def parse(text: str) -> str:
        if text not in values:
            raise ValueError('use ' + ', '.join(values))
        return text
    return parse


def named(text: str) -> str:
    if not NAME.match(text):
        raise ValueError('use letters, digits, dot, dash and underscore')
    return text


def checksum(text: str) -> str:
    if not re.fullmatch(r'[0-9a-fA-F]{64}', text):
        raise ValueError('use the 64 characters of a SHA-256')
    return text.lower()


def json_value(text: str) -> Any:
    try:
        return json.loads(text)
    except ValueError:
        raise ValueError("use JSON in single quotes, for example input='{\"id\": 1}'") from None


OPTIONS: dict[str, tuple[Callable[[str], Any], str]] = {
    'version': (named, 'application version'),
    'revision': (whole(1, 10 ** 9), 'deployment revision (see history)'),
    'instances': (whole(1, 100), 'number of runtime instances'),
    'instance': (named, 'one runtime instance ID (see status)'),
    'task': (str, 'Starter Task ID or name'),
    'input': (json_value, "JSON input of the job, in single quotes"),
    'lines': (whole(1, 2000), 'log lines per instance (default 200)'),
    'rolling': (boolean, 'replace instances one after the other (local data plane)'),
    'health_check': (boolean, 'turn the health check on or off'),
    'restart_on_failure': (boolean, 'restart a worker that stops by itself (local data plane)'),
    'data_plane': (named, 'target data plane'),
    'namespace': (named, 'target namespace'),
    'max_concurrent': (whole(1, 10000), 'most jobs of the task at the same time'),
    'rate_per_minute': (whole(1, 600000), 'most jobs of the task per minute'),
    'strategy': (one_of('canary', 'staged', 'all-at-once'), 'canary, staged or all-at-once'),
    'canary_count': (whole(1, 100), 'deployments in the first wave'),
    'batch_size': (whole(1, 100), 'deployments per wave'),
    'bake_seconds': (whole(0, 86400), 'watch time between waves'),
    'auto_rollback': (boolean, 'go back when a health gate fails (default true)'),
    'release': (named, 'release ID (blank: the open release)'),
    'deployment': (named, 'act only on this deployment ID (every operation)'),
    'label': (str, 'act only on applications with this Control Plane label (every operation)'),
    'from': (named, 'environment whose running version is released here, for example qa'),
    'with': (named, 'environment to compare with, for example qa'),
    'sha256': (checksum, 'SHA-256 the package must have, as in the summary of the build'),
    'apply': (boolean, 'redeploy so that running instances use the new secrets (default true)'),
}
ROLLOUT = ('strategy', 'canary_count', 'batch_size', 'bake_seconds', 'auto_rollback')


class Operation:
    def __init__(self, summary: str, run: Callable[['Runner'], None], options: tuple[str, ...] = (), required: tuple[str, ...] = (),
                 confirm: bool = False, changes: bool = True, missing: bool = False) -> None:
        self.summary, self.run, self.options, self.required = summary, run, options, required
        self.confirm, self.changes = confirm, changes
        self.missing = missing  # also takes applications that are not deployed in the environment


def parse_options(operation: str, texts: list[str]) -> dict[str, Any]:
    allowed = OPERATIONS[operation].options
    output: dict[str, Any] = {}
    for text in texts:
        try:
            words = shlex.split(text or '')
        except ValueError as error:
            raise UsageProblem(f'options cannot be read ({error}); write name=value pairs, for example instances=2') from None
        for word in words:
            name, separator, value = word.partition('=')
            name = name.replace('-', '_')
            if not separator or name not in OPTIONS:
                raise UsageProblem(f"unknown option '{plain(word, 80)}'; {operation} takes: {', '.join(allowed) or 'no options'}")
            if name not in allowed and name not in {'deployment', 'label'}:
                raise UsageProblem(f"{operation} has no option '{name}'; it takes: {', '.join(allowed) or 'no options'}")
            if name in output:
                raise UsageProblem(f"option '{name}' is given twice")
            try:
                output[name] = OPTIONS[name][0](value)
            except ValueError as error:
                raise UsageProblem(f"option '{name}': {error}") from None
    missing = [name for name in OPERATIONS[operation].required if name not in output]
    if missing:
        raise UsageProblem(f"{operation} needs {', '.join(f'{name}=...' for name in missing)} in the options")
    return output


# --------------------------------------------------------------------------- what to act on

def place(item: dict[str, Any]) -> str:
    return f"{item.get('dataPlaneId') or item.get('machine')}/{item.get('namespace') or 'default'}"


def artifact(item: dict[str, Any]) -> str:
    return str(item.get('packageId') or '').rsplit(':', 1)[0]


def version_of(item: dict[str, Any]) -> str:
    return str(item.get('packageId') or '').rsplit(':', 1)[-1]


def running_workers(item: dict[str, Any]) -> list[dict[str, Any]]:
    return [worker for worker in item.get('instances') or [] if isinstance(worker, dict) and worker.get('state') == 'RUNNING']


def after(left: Any, right: Any) -> bool:
    """Whether server time ``left`` is later than ``right`` (unknown times count as later)."""
    try:
        first, second = (datetime.fromisoformat(str(value).replace('Z', '+00:00')) for value in (left, right))
    except ValueError:
        return True
    if first.tzinfo is None:
        first = first.replace(tzinfo=timezone.utc)
    if second.tzinfo is None:
        second = second.replace(tzinfo=timezone.utc)
    return first >= second


class Runner:
    """One operation on the selected applications of one environment."""

    def __init__(self, api: ControlPlane, args: argparse.Namespace, options: dict[str, Any]) -> None:
        self.api, self.args, self.options = api, args, options
        self.operation: str = args.operation
        self.reason: str = args.reason
        self.rows: list[dict[str, Any]] = []
        self.items: list[dict[str, Any]] = []
        self.everywhere: list[dict[str, Any]] = []  # of every environment, as the account sees them
        self.missing: list[str] = []  # selected, but not deployed here
        self.worst = 0

    # ---- selection
    def select(self) -> None:
        wanted, environment = self.args.apps, self.args.profile
        items = self.api.get('/api/deployments', {'teamId': self.args.team})
        if not isinstance(items, list):
            raise OpsError('the Control Plane did not return a list of deployments')
        self.everywhere = items
        here = [item for item in items if item.get('environment') == environment
                and (not self.args.data_plane or (item.get('dataPlaneId') or item.get('machine')) == self.args.data_plane)
                and (not self.args.namespace or (item.get('namespace') or 'default') == self.args.namespace)
                and (not self.args.deployment or item.get('id') == self.args.deployment)
                and (not self.args.label or self.args.label.casefold() in {str(value).casefold() for value in item.get('labels') or []})]
        named_apps = [name for name in wanted if name != 'all']
        found: list[dict[str, Any]] = []
        for item in here:
            names = {artifact(item).casefold(), str(item.get('application') or '').casefold()}
            if not named_apps or names & {name.casefold() for name in named_apps}:
                found.append(item)
        known = {name for item in found for name in (artifact(item).casefold(), str(item.get('application') or '').casefold())}
        unknown = [name for name in named_apps if name.casefold() not in known]
        if OPERATIONS[self.operation].missing:
            self.missing = unknown
        elif unknown:
            available = sorted({artifact(item) for item in here if item.get('state') != 'UNDEPLOYED'})
            raise UsageProblem(f"not deployed in {environment}: {', '.join(unknown)}. Deployed there: "
                               f"{', '.join(available[:30]) or 'nothing this account can see'}")
        if not found and not OPERATIONS[self.operation].missing:
            raise UsageProblem(f'nothing matches in {environment}')
        teams = sorted({str(item.get('teamId')) for item in found})
        if len(teams) > 1 and OPERATIONS[self.operation].changes:
            raise UsageProblem(f"these applications belong to several delivery teams ({', '.join(teams)}); choose one team")
        self.items = sorted(found, key=lambda item: (artifact(item).casefold(), place(item), str(item.get('createdAt') or ''), str(item.get('id'))))

    def deployed(self) -> list[dict[str, Any]]:
        return [item for item in self.items if item.get('state') != 'UNDEPLOYED']

    def one_each(self, items: list[dict[str, Any]], verb: str) -> list[dict[str, Any]]:
        """Stopped deployments of older versions stay in the inventory; starting all of them would run
        an application twice, so more than one candidate needs a choice."""
        by_app: dict[str, list[dict[str, Any]]] = {}
        for item in items:
            by_app.setdefault(artifact(item).casefold(), []).append(item)
        for values in by_app.values():
            if len(values) > 1 and not self.args.all_matches and not self.args.deployment:
                listed = '; '.join(f"{value['id']} {version_of(value)} {value.get('state')} on {place(value)}" for value in values[:10])
                raise UsageProblem(f'{artifact(values[0])} has {len(values)} deployments to {verb}: {listed}. '
                                   'Add the option deployment=<ID>, or choose all matches (--all-matches)')
        return items

    # ---- progress and results
    def add(self, item: dict[str, Any], result: str, ok: bool = True, **extra: Any) -> None:
        self.rows.append({'app': artifact(item), 'version': version_of(item), 'deploymentId': item.get('id'), 'place': place(item),
                          'state': item.get('state'), 'health': (item.get('health') or {}).get('status'), 'result': result, 'ok': ok, **extra})

    def each(self, items: list[dict[str, Any]], act: Callable[[dict[str, Any]], str], go_on: bool = False) -> None:
        """Act on one deployment after the other. After a failure the rest is left alone, so a bad change
        does not reach every deployment; stopping and removing go on (``go_on``)."""
        failed = False
        for item in items:
            label = f"{artifact(item)} {version_of(item)} on {place(item)}"
            if failed and not go_on:
                self.add(item, 'not attempted', False)
                continue
            say(f'== {self.operation} {label} ({item["id"]})')
            try:
                result = act(item)
                say(f'   {result}')
                self.add(self.latest(item), result)
            except OpsError as error:
                failed = True
                self.worst = max(self.worst, error.code) if self.worst else error.code
                say(f'   FAILED: {error}')
                self.add(self.latest(item), str(error), False)

    def latest(self, item: dict[str, Any]) -> dict[str, Any]:
        if self.api.dry_run:
            return item
        try:
            return self.api.get(f"/api/deployments/{item['id']}")
        except OpsError:
            return item  # deleted, or not reachable any more

    # ---- waiting
    def wait(self, check: Callable[[], str | None], late: str) -> str:
        deadline = time.monotonic() + self.args.timeout
        told = time.monotonic()
        while True:
            try:
                result = check()
            except Unreachable as error:  # a restart of the Control Plane does not undo what was asked for
                say(f'   {error}; still waiting')
                result = None
            if result is not None:
                return result
            if time.monotonic() >= deadline:
                raise TimedOut(f'{late} within {self.args.timeout} s')
            if time.monotonic() - told >= 30:
                say('   still waiting')
                told = time.monotonic()
            time.sleep(min(POLL_SECONDS, max(0.1, deadline - time.monotonic())))

    def wait_healthy(self, item: dict[str, Any], since: Any = None) -> str:
        """Until the deployment reports healthy. ``since`` is the server time of the change: an agent's
        report from before it describes the old instances."""
        if self.args.no_wait:
            return 'requested (not waiting)'
        seen = {'status': 'no report'}

        def check() -> str | None:
            current = self.api.get(f"/api/deployments/{item['id']}")
            health = current.get('health') or {}
            seen['status'] = f"{current.get('state')}, {health.get('status')}: {plain(health.get('message'), 200)}"
            if current.get('state') == 'FAILED':
                raise OpsError(f"the application failed: {plain(current.get('lastError') or current.get('message'), 500)}")
            if current.get('state') in {'STOPPED', 'UNDEPLOYED'}:
                raise OpsError(f"someone changed the deployment meanwhile; it is {current.get('state')}")
            if current.get('state') != 'RUNNING':
                return None
            if health.get('status') == 'DISABLED':
                return 'running (health check is turned off, so health is not known)'
            if health.get('status') == 'HEALTHY' and (since is None or after(health.get('checkedAt'), since)):
                return f"running and healthy, {len(running_workers(current))} instance(s)"
            return None
        try:
            return self.wait(check, 'the application did not become healthy')
        except TimedOut as error:
            raise TimedOut(f"{error} (last: {seen['status']})") from None

    def wait_stopped(self, item: dict[str, Any]) -> str:
        if self.args.no_wait:
            return 'stop requested (not waiting)'

        def check() -> str | None:
            current = self.api.get(f"/api/deployments/{item['id']}")
            if current.get('state') in LIVE:
                raise OpsError(f"someone changed the deployment meanwhile; it is {current.get('state')}")
            return None if running_workers(current) else 'stopped'
        return self.wait(check, 'the data plane still reports running instances')

    def wait_command(self, item: dict[str, Any], command_id: str) -> str:
        if self.args.no_wait:
            return f'queued as {command_id} (not waiting)'

        def check() -> str | None:
            rows = self.api.get('/api/runtime-ops/commands', {'deploymentId': item['id'], 'limit': 500})
            command = next((value for value in rows if value.get('id') == command_id), None)
            if command is None:
                raise OpsError(f'command {command_id} is no longer listed')
            if command.get('status') not in FINAL_COMMANDS:
                return None
            if command['status'] == 'SUCCEEDED':
                return f'job {command_id} succeeded'
            result = command.get('result') if isinstance(command.get('result'), dict) else {}
            message = result.get('message') or command.get('message') or ''
            raise OpsError(f"job {command_id} ended {command['status']}: {plain(message, 400)}")
        return self.wait(check, f'job {command_id} did not finish')

    def follow_release(self, release: dict[str, Any]) -> str:
        """Until the release has finished. A wait that ends leaves the release running."""
        release_id = str(release.get('id') or '')
        if not NAME.match(release_id):
            raise OpsError('the release answer has no ID')
        say(f"   release {release_id}: {release.get('mode')}, {release.get('status')}")
        if self.args.no_wait:
            return f'release {release_id} requested (not waiting)'
        deadline = time.monotonic() + self.args.timeout
        shown = ''
        while True:
            state = release.get('ci') or {}
            message = f"{release.get('status')}: {release.get('message')}"
            if message != shown:
                say(f'   {message}')
                shown = message
            if state.get('done'):
                if state.get('success'):
                    return f"release {release_id} {release.get('status')}"
                raise OpsError(f"release {release_id} {release.get('status')}: {plain(release.get('message'), 500)}")
            left = deadline - time.monotonic()
            if left <= 0:
                raise TimedOut(f"release {release_id} is still {release.get('status')} after {self.args.timeout} s; it goes on in the "
                               'Control Plane (Delivery -> Releases). Run deploy again to follow it')
            wait = int(max(1, min(60, left)))
            try:
                release = self.api.get(f'/api/releases/{release_id}', {'waitSeconds': wait}, timeout=wait + 60)
            except Unreachable as error:
                say(f'   {error}; still following the release')
                time.sleep(POLL_SECONDS)

    # ---- small helpers
    def post(self, item: dict[str, Any], tail: str, body: Any = None) -> Any:
        return self.api.call('POST', f"/api/deployments/{item['id']}/{tail}", body)

    def configure(self, item: dict[str, Any], **values: Any) -> Any:
        return self.api.call('PUT', f"/api/deployments/{item['id']}/configuration", values)

    def starters(self, item: dict[str, Any], wanted: str | None, kind: str = 'intake') -> list[dict[str, Any]]:
        document = self.api.get(f"/api/runtime-ops/{kind}/{item['id']}")
        rows = document.get('starters' if kind == 'intake' else 'timers') or []
        if wanted:
            chosen = [row for row in rows if row.get('taskId') == wanted] or \
                     [row for row in rows if str(row.get('name') or '').casefold() == wanted.casefold()]
            if len(chosen) != 1:
                names = ', '.join(str(row.get('taskId')) for row in rows[:20])
                raise UsageProblem(f"{artifact(item)} has no Starter Task '{wanted}'; it has: {names or 'none'}")
            return chosen
        return rows

    @staticmethod
    def path(value: Any) -> str:
        return urllib.parse.quote(str(value), safe='')

    def plan(self, text: str) -> str | None:
        """The dry-run answer, or None when the change is to be made."""
        return f'would {text}' if self.api.dry_run else None


# --------------------------------------------------------------------------- operations

def op_status(run: Runner) -> None:
    for item in run.items:
        if item.get('state') == 'UNDEPLOYED' and not run.args.deployment:
            continue
        workers = running_workers(item)
        health = item.get('health') or {}
        note = f"{len(workers)}/{item.get('desiredInstances') or 1} instance(s)"
        if item.get('state') in LIVE | {'FAILED'} and health.get('status') not in {'HEALTHY', 'DISABLED'} and health.get('message'):
            note += f"; {plain(health.get('message'), 200)}"
        if item.get('configurationPending'):
            note += '; saved changes are not running yet'
        run.add(item, note, instances=[{key: worker.get(key) for key in ('id', 'state', 'startedAt')} for worker in item.get('instances') or []])
        for worker in item.get('instances') or []:
            say(f"   {artifact(item)}: instance {worker.get('id')} {worker.get('state')}")
    if not run.rows:
        say('Nothing is deployed for this selection.')


def op_health(run: Runner) -> None:
    """Fails when an application is not healthy, so a pipeline can use it as a gate."""
    def act(item: dict[str, Any]) -> str:
        health = (item.get('health') or {}).get('status')
        if item.get('state') not in LIVE:
            raise OpsError(f"it is {item.get('state')}, not running")
        if run.args.no_wait and health not in {'HEALTHY', 'DISABLED'}:
            raise OpsError(f"it is {health}: {plain((item.get('health') or {}).get('message'), 300)}")
        return run.wait_healthy(item) if not run.args.no_wait else f'running, {health}'
    items = run.deployed()
    # A stopped deployment of an older version does not make a running application unhealthy.
    live = {artifact(item) for item in items if item.get('state') in LIVE}
    chosen = [item for item in items if item.get('state') in LIVE or artifact(item) not in live]
    if not chosen:
        raise OpsError('nothing is deployed for this selection')
    run.each(chosen, act, go_on=True)


def op_logs(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        rows = run.api.get(f"/api/deployments/{item['id']}/logs", {'lines': run.options.get('lines', 200)})
        wanted = run.options.get('instance')
        rows = [row for row in rows or [] if not wanted or str(row.get('instanceId')).split(' ')[0] == wanted]
        for row in rows:
            say(f"--- {row.get('instanceId')}")
            for line in row.get('lines') or []:
                print('  ' + plain(line, 4000), flush=True)
        return f"{sum(len(row.get('lines') or []) for row in rows)} log line(s)" if rows else 'no log'
    run.each(run.deployed(), act, go_on=True)


def op_history(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        document = run.api.get(f"/api/change-control/releases/{item['id']}")
        rows = (document.get('revisions') or [])[:50]
        for row in rows:
            state = row.get('state') or {}
            say(f"   {row.get('revision'):>4}  {str(row.get('time'))[:19]}  {row.get('action')}  {state.get('packageId') or ''}  "
                f"{state.get('instances') or ''} instance(s)  by {row.get('actor')}")
        return f'{len(rows)} revision(s)'
    run.each(run.deployed(), act, go_on=True)


def op_start(run: Runner) -> None:
    items = run.deployed()
    running = {artifact(item).casefold() for item in items if item.get('state') in LIVE}
    idle = [item for item in items if item.get('state') not in LIVE]
    if not run.args.all_matches and not run.args.deployment:
        idle = [item for item in idle if artifact(item).casefold() not in running]
    run.one_each(idle, 'start')
    chosen = {item['id'] for item in idle}

    def act(item: dict[str, Any]) -> str:
        if item['id'] not in chosen:
            return 'already running'
        if run.plan(''):
            return 'would start'
        return run.wait_healthy(item, run.post(item, 'start').get('updatedAt'))
    run.each([item for item in items if item['id'] in chosen or item.get('state') in LIVE], act)


def op_stop(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        if item.get('state') in {'STOPPED', 'DEPLOYED'} and not running_workers(item):
            return 'already stopped'
        if run.plan(''):
            return 'would stop'
        if item.get('state') not in {'STOPPED', 'DEPLOYED'}:
            run.post(item, 'stop')
        return run.wait_stopped(item)
    run.each(run.deployed(), act, go_on=True)


def op_kill(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        if item.get('state') != 'RUNNING':
            return f"nothing to kill, it is {item.get('state')}"
        if run.plan(''):
            return 'would kill without waiting for work in progress'
        run.post(item, 'kill')
        return run.wait_stopped(item)
    run.each(run.deployed(), act, go_on=True)


def op_restart(run: Runner) -> None:
    items = run.deployed()
    live = [item for item in items if item.get('state') in LIVE]
    apps = {artifact(item).casefold() for item in live}
    idle = run.one_each([item for item in items if artifact(item).casefold() not in apps], 'restart')
    instance = run.options.get('instance')
    if instance and not run.args.deployment and len(live) + len(idle) > 1:
        owners = [item for item in live if any(worker.get('id') == instance for worker in item.get('instances') or [])]
        if not owners:
            raise UsageProblem(f"no selected application has the instance '{instance}'")
        live, idle = owners, []

    def act(item: dict[str, Any]) -> str:
        if run.plan(''):
            return f"would restart {'instance ' + instance if instance else 'every instance'}"
        if instance:
            run.post(item, f'instances/{run.path(instance)}/restart')
            return run.wait_healthy(item)
        return run.wait_healthy(item, run.post(item, 'restart').get('updatedAt'))
    run.each(live + idle, act)


def op_redeploy(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        if item.get('state') not in LIVE:
            raise Refused(f"it is {item.get('state')}; use start")
        if run.plan(''):
            return 'would redeploy with the saved configuration'
        answer = run.configure(item, redeploy=True, rolling=bool(run.options.get('rolling')))
        return run.wait_healthy(item, answer.get('updatedAt'))
    items = [item for item in run.deployed() if item.get('state') in LIVE]
    run.each(items or run.deployed(), act)


def op_scale(run: Runner) -> None:
    count = run.options['instances']

    def act(item: dict[str, Any]) -> str:
        current = int(item.get('desiredInstances') or 1)
        if current == count:
            return f'already set to {count} instance(s)'
        if run.plan(''):
            return f'would change instances from {current} to {count}'
        live = item.get('state') in LIVE
        answer = run.configure(item, instances=count, redeploy=live)
        return f"{current} -> {count} instance(s); " + (run.wait_healthy(item, answer.get('updatedAt')) if live else 'used at the next start')
    items = run.deployed()
    live = [item for item in items if item.get('state') in LIVE]
    run.each(live or run.one_each(items, 'scale'), act)


def op_configure(run: Runner) -> None:
    names = {'instances': 'instances', 'health_check': 'healthCheckEnabled', 'restart_on_failure': 'restartOnFailure'}
    values = {names[name]: value for name, value in run.options.items()}
    if not values:
        raise UsageProblem('configure needs at least one of ' + ', '.join(f'{name}=...' for name in names))

    def act(item: dict[str, Any]) -> str:
        text = ', '.join(f'{name}={value}' for name, value in values.items())
        if run.plan(''):
            return f'would set {text}'
        live = item.get('state') in LIVE
        answer = run.configure(item, redeploy=live, **values)
        return f'{text}; ' + (run.wait_healthy(item, answer.get('updatedAt')) if live else 'used at the next start')
    items = run.deployed()
    live = [item for item in items if item.get('state') in LIVE]
    run.each(live or run.one_each(items, 'configure'), act)


def op_rollback(run: Runner) -> None:
    items = run.deployed()
    live = [item for item in items if item.get('state') in LIVE]
    apps = {artifact(item).casefold() for item in live}
    chosen = live + run.one_each([item for item in items if artifact(item).casefold() not in apps], 'roll back')
    if run.options.get('revision') and len(chosen) > 1:
        raise UsageProblem('a revision belongs to one deployment; choose one application or deployment ID')

    def act(item: dict[str, Any]) -> str:
        document = run.api.get(f"/api/change-control/releases/{item['id']}")
        revisions = document.get('revisions') or []
        number = run.options.get('revision')
        if number is None:
            previous = next((value for value in document.get('versions') or [] if value.get('packageId') != item.get('packageId')), None)
            if previous is None:
                raise OpsError('no earlier version of this deployment is known; deploy the version you want with deploy version=...')
            number = previous.get('revision')
        target = next((value for value in revisions if value.get('revision') == number), None)
        if target is None:
            raise UsageProblem(f'revision {number} is not in the history of this deployment (see history)')
        state = target.get('state') or {}
        text = f"revision {number}: {state.get('packageId') or 'same version'}, {state.get('instances') or 'same number of'} instance(s)"
        if run.plan(''):
            return f'would return to {text}'
        say(f"   {item.get('packageId')} -> {text}")
        answer = run.post(item, 'revert', {'revision': number})
        if item.get('state') in LIVE:
            return f"returned to {text}; {run.wait_healthy(item, answer.get('updatedAt'))}"
        return f'returned to {text}; used at the next start'
    run.each(chosen, act)


def op_undeploy(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        if run.plan(''):
            return ('would stop and undeploy' if item.get('state') in LIVE else 'would undeploy') + ', removing its stored secrets'
        if item.get('state') in LIVE or running_workers(item):
            if run.args.no_wait:
                raise UsageProblem('undeploy has to wait until the application has stopped; run it without --no-wait')
            if item.get('state') in LIVE:
                run.post(item, 'stop')
            run.wait_stopped(item)
        run.post(item, 'undeploy')
        return 'undeployed'
    items = run.deployed()
    if not items:
        say('Everything selected is already undeployed.')
        for item in run.items:
            run.add(item, 'already undeployed')
        return
    run.each(items, act, go_on=True)


def op_delete(run: Runner) -> None:
    """Remove the records of undeployed applications."""
    gone = [item for item in run.items if item.get('state') == 'UNDEPLOYED']
    if not gone:
        raise Refused('only an undeployed application can be deleted; run undeploy first')

    def act(item: dict[str, Any]) -> str:
        if run.plan(''):
            return 'would delete the record, its history and its logs'
        run.api.call('DELETE', f"/api/deployments/{item['id']}")
        return 'deleted'
    run.each(gone, act, go_on=True)


def op_move(run: Runner) -> None:
    items = run.one_each(run.deployed(), 'move')

    def act(item: dict[str, Any]) -> str:
        namespace = run.options.get('namespace') or item.get('namespace') or 'default'
        target = f"{run.options['data_plane']}/{namespace}"
        if target == place(item):
            return f'already on {target}'
        if item.get('state') in LIVE:
            raise Refused('stop the application before moving it')
        if run.plan(''):
            return f'would move from {place(item)} to {target}'
        run.post(item, 'move', {'dataPlaneId': run.options['data_plane'], 'namespace': namespace})
        return f'moved from {place(item)} to {target}; start it there'
    run.each(items, act)


def release_body(run: Runner, app: str, team: str) -> dict[str, Any]:
    names = {'strategy': 'strategy', 'canary_count': 'canaryCount', 'batch_size': 'batchSize', 'bake_seconds': 'bakeSeconds',
             'auto_rollback': 'autoRollback'}
    body: dict[str, Any] = {'packageId': f"{app}:{run.options['version']}", 'environment': run.args.profile, 'teamId': team,
                            'comment': run.reason, 'source': pipeline_source()}
    body.update({names[name]: value for name, value in run.options.items() if name in names})
    return body


def pipeline_source() -> dict[str, str]:
    env = os.environ
    if not env.get('GITHUB_RUN_ID'):
        return {}
    server, repository = env.get('GITHUB_SERVER_URL', 'https://github.com'), env.get('GITHUB_REPOSITORY', '')
    return {'repository': repository, 'commit': env.get('GITHUB_SHA', ''), 'runId': env['GITHUB_RUN_ID'],
            'runUrl': f"{server}/{repository}/actions/runs/{env['GITHUB_RUN_ID']}", 'actor': env.get('GITHUB_ACTOR', '')}


def op_deploy(run: Runner) -> None:
    """Release a version that is already stored in the Control Plane."""
    first = {artifact(item).casefold(): item for item in reversed(run.deployed())}
    if not first:
        raise UsageProblem('the first deployment of an application goes through the deployment pipeline')

    def act(item: dict[str, Any]) -> str:
        body = release_body(run, artifact(item), str(item.get('teamId') or ''))
        if run.options['version'] != version_of(item):
            say(f"   {version_of(item)} -> {run.options['version']}")
        # A run that was stopped or timed out leaves its release open: follow it instead of asking for a second one.
        rows = run.api.get('/api/releases', {'environment': run.args.profile, 'packageId': body['packageId'], 'limit': 50}) or []
        opened = next((row for row in rows if row.get('teamId') == body['teamId'] and row.get('status') in {'PENDING_APPROVAL', 'IN_PROGRESS'}), None)
        if run.api.dry_run:
            plan = run.api.call('POST', '/api/releases/plan', body, reads=True)
            if plan.get('problems'):
                raise Refused('; '.join(plain(value, 400) for value in plan['problems']))
            freeze = plan.get('freeze')
            targets = len(plan.get('targets') or [])
            return (f"would use {plan.get('mode')} on {targets} deployment(s), {plan.get('requiredApprovals') or 0} approval(s)"
                    + (f"; change freeze '{plain(freeze.get('name'), 100)}' is active until {freeze.get('until')}" if freeze else ''))
        if opened:
            say('   this version is already being released; following that release')
            return run.follow_release(opened)
        return run.follow_release(run.api.call('POST', '/api/releases', body))
    run.each(list(first.values()), act)


def other_environment(run: Runner, name: str) -> tuple[str, list[dict[str, Any]]]:
    """The profile of another pipeline environment, and what is deployed there."""
    profile = str(environment_file(name, run.args.environments_dir).get('profile') or name)
    if profile == run.args.profile:
        raise UsageProblem(f'{name} is the environment you are working on; name another one')
    found = [item for item in run.everywhere if item.get('environment') == profile and item.get('state') != 'UNDEPLOYED']
    if not found and not (run.args.environments_dir / f'{name}.yaml').is_file():
        raise UsageProblem(f"there is no environment {name}; known are: {', '.join(sorted(path.stem for path in run.args.environments_dir.glob('*.yaml')))}")
    return profile, found


def op_promote(run: Runner) -> None:
    """Release here the very package that runs healthy in another environment."""
    source = run.options['from']
    _, there = other_environment(run, source)
    if not run.deployed():
        raise UsageProblem('the first deployment of an application goes through the deployment pipeline')
    versions: dict[str, str] = {}
    for item in run.deployed():  # everything is checked before the first release starts
        app, team = artifact(item), item.get('teamId')
        if app.casefold() in versions:
            continue
        running = [value for value in there if artifact(value).casefold() == app.casefold() and value.get('teamId') == team and value.get('state') in LIVE]
        found = sorted({version_of(value) for value in running})
        if not found:
            raise Refused(f'{app} does not run in {source}, so there is nothing to promote')
        if len(found) > 1:
            raise Refused(f"{app} runs several versions in {source} ({', '.join(found)}); wait until its release has finished")
        bad = [value for value in running if (value.get('health') or {}).get('status') not in {'HEALTHY', 'DISABLED'} or value.get('state') != 'RUNNING']
        if bad:
            raise Refused(f"{app} {found[0]} is not healthy in {source} ({plain((bad[0].get('health') or {}).get('message') or bad[0].get('state'), 200)})")
        package = stored_package(run, app, found[0], str(team or ''))
        digest = str(package.get('sha256') or '')
        if run.options.get('sha256') and run.options['sha256'] != digest:
            raise Refused(f"{app} {found[0]} in {source} has the SHA-256 {digest or '(unknown)'}, not {run.options['sha256']}")
        say(f'{app} {found[0]} runs healthy in {source}; SHA-256 {digest}')
        versions[app.casefold()] = found[0]
    apps = {artifact(item).casefold(): item for item in reversed(run.deployed())}
    if run.options.get('sha256') and len(apps) > 1:
        raise UsageProblem('a SHA-256 belongs to one application; promote one application at a time')
    selected = run.items
    for app in apps:
        if run.worst:
            run.add(apps[app], 'not attempted', False)
            continue
        run.options['version'] = versions[app]
        run.items = [item for item in selected if artifact(item).casefold() == app]
        op_deploy(run)
    run.items = selected


def stored_package(run: Runner, app: str, version: str, team: str) -> dict[str, Any]:
    return run.api.get(f'/api/packages/{run.path(app)}/{run.path(version)}', {'teamId': team})


def package_content(version: str, tasks: Any, secrets: Any) -> dict[str, Any]:
    """What two versions are compared by: the activities of every task, and the names of the secrets."""
    parts = {str(task.get('id')): sorted((str(step.get('id')), str(step.get('type')), str(step.get('name'))) for step in task.get('activities') or []
                                         if isinstance(step, dict)) for task in tasks or [] if isinstance(task, dict)}
    return {'version': version, 'tasks': parts, 'secrets': sorted(set(map(str, secrets or [])))}


def stored_content(run: Runner, app: str, version: str, team: str) -> dict[str, Any]:
    package = stored_package(run, app, version, team)
    if run.args.profile not in (package.get('environments') or [package.get('environment')]):
        raise UsageProblem(f'{app} {version} has no profile for {run.args.profile}; build it for this environment')
    grouped = package.get('secretKeysByEnvironment')
    return package_content(version, package.get('tasks'), grouped.get(run.args.profile) if isinstance(grouped, dict) else package.get('secretKeys'))


def built_content(run: Runner, app: str) -> dict[str, Any]:
    """The same for an application of a build folder (mina_export.py export), before anything is uploaded."""
    folder = run.args.dist / app
    try:
        release = json.loads((folder / 'release.json').read_text(encoding='utf-8'))
        with zipfile.ZipFile(folder / release['archive']) as bundle:
            manifest = json.loads(bundle.read('manifest.json'))
        if run.args.profile not in manifest['environments']:
            raise UsageProblem(f'{app} was not built for {run.args.environment}')
        return package_content(release['version'], manifest.get('taskInventory'), release['requiredSecrets'].get(run.args.environment))
    except (OSError, ValueError, KeyError, AttributeError, zipfile.BadZipFile) as error:
        raise UsageProblem(f'{app} cannot be read from the build {run.args.dist}: {plain(error, 200)}') from None


def differences(old: dict[str, Any], new: dict[str, Any]) -> list[str]:
    before, now = old['tasks'], new['tasks']
    output = []
    for title, names in (('new tasks', now.keys() - before.keys()), ('removed tasks', before.keys() - now.keys()),
                         ('tasks with other activities', {name for name in before.keys() & now.keys() if before[name] != now[name]}),
                         ('secrets no longer used', set(old['secrets']) - set(new['secrets']))):
        if names:
            listed = sorted(names)
            output.append(f"{title}: {', '.join(listed[:15])}{f' and {len(listed) - 15} more' if len(listed) > 15 else ''}")
    return output or ['the same tasks and activities; settings or properties may differ']


def op_preview(run: Runner) -> None:
    """What a deployment of a version would change, compared with what runs now. Changes nothing."""
    version = run.options.get('version')
    if bool(version) == bool(run.args.dist):
        raise UsageProblem('preview needs the option version=... (a version in the Control Plane), or --dist with a build folder')
    deployed: dict[str, list[dict[str, Any]]] = {}
    for item in run.deployed():
        deployed.setdefault(artifact(item).casefold(), []).append(item)
    names = [artifact(items[0]) for items in deployed.values()]
    names += [name for name in run.missing if name.casefold() not in deployed]
    names += [name for name in dict.fromkeys(artifact(item) for item in run.items) if name.casefold() not in deployed]  # undeployed
    if not names:
        raise UsageProblem('name the applications to preview')
    for app in names:
        items = deployed.get(app.casefold(), [])
        team = str(items[0].get('teamId') or '') if items else run.args.team
        new = built_content(run, app) if run.args.dist else stored_content(run, app, version, team)
        if not items:
            text = f"first deployment of {new['version']}" + (f"; needs the secrets {', '.join(new['secrets'])}" if new['secrets'] else '')
            say(f'   {app}: {text}')
            run.add({'packageId': f"{app}:{new['version']}", 'dataPlaneId': '-', 'namespace': '-', 'state': 'NEW'}, text, mode='create')
            continue
        live = [item for item in items if item.get('state') in LIVE]
        for item in live or items:
            now = version_of(item)
            if now == new['version']:
                run.add(item, f'already {now}', mode='noop')
                continue
            text = [f"{now} -> {new['version']}", *differences(stored_content(run, app, now, team), new)]
            current = run.api.get(f"/api/deployments/{item['id']}")
            stored = {str(row.get('name')) for row in current.get('secrets') or [] if row.get('configured', True)}
            early = [name for name in new['secrets'] if name in set(map(str, current.get('secretsForOtherVersions') or [])) - stored]
            missing = [name for name in new['secrets'] if name not in stored and name not in early]
            if early:
                text.append(f"new secrets, stored already: {', '.join(early)}")
            if missing:
                text.append(f"new secrets that this deployment does not have: {', '.join(missing)}")
            if not live:
                text.append(f"it is {item.get('state')}; start it before a release")
            for part in text:
                say(f"   {app} on {place(item)}: {part}")
            run.add(item, '; '.join(text), not missing and bool(live), mode='upgrade' if live else 'blocked', newVersion=new['version'], missingSecrets=missing, earlySecrets=early)
            if missing or not live:
                run.worst = run.worst or 1


def op_compare(run: Runner) -> None:
    """Fails when an application does not run the same package in both environments."""
    name = run.options['with']
    _, there = other_environment(run, name)

    def versions(items: list[dict[str, Any]]) -> dict[tuple[str, str], list[dict[str, Any]]]:
        output: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for item in items:
            output.setdefault((str(item.get('teamId') or ''), artifact(item).casefold()), []).append(item)
        return {key: [item for item in values if item.get('state') in LIVE] or values for key, values in output.items()}
    here = versions(run.deployed())
    wanted = {value.casefold() for value in run.args.apps if value != 'all'}
    other = {key: values for key, values in versions(there).items() if key in here or not wanted
             or wanted & {key[1], *(str(value.get('application') or '').casefold() for value in values)}}
    describe = lambda items: ', '.join(sorted({f"{version_of(item)}{'' if item.get('state') in LIVE else ' (' + str(item.get('state')) + ')'}" for item in items}))  # noqa: E731
    unknown = [value for value in run.missing if value.casefold() not in {key[1] for key in other}
               and value.casefold() not in {str(item.get('application') or '').casefold() for items in other.values() for item in items}]
    if unknown:
        raise UsageProblem(f"not deployed in {run.args.environment} or {name}: {', '.join(unknown)}")
    for key in sorted(here.keys() | other.keys(), key=lambda key: (key[1], key[0])):
        mine, theirs = here.get(key, []), other.get(key, [])
        if not mine:
            run.add({**theirs[0], 'dataPlaneId': '-', 'namespace': '-', 'state': None, 'health': None}, f'only in {name}: {describe(theirs)}', False)
        elif not theirs:
            run.add(mine[0], f'only in {run.args.environment}: {describe(mine)}', False)
        elif describe(mine) == describe(theirs):
            run.add(mine[0], f'the same package as in {name}: {describe(mine)}')
        else:
            run.add(mine[0], f'different: {run.args.environment} has {describe(mine)}, {name} has {describe(theirs)}', False)
    if not run.rows:
        raise OpsError('nothing is deployed for this selection')
    if any(not row['ok'] for row in run.rows):
        run.worst = 1


def op_cancel_release(run: Runner) -> None:
    rows = run.api.get('/api/releases', {'environment': run.args.profile, 'limit': 500}) or []
    apps = {artifact(item).casefold() for item in run.items}
    wanted = run.options.get('release')
    chosen = [row for row in rows if str(row.get('packageId')).rsplit(':', 1)[0].casefold() in apps
              and (row.get('id') == wanted if wanted else row.get('status') in {'PENDING_APPROVAL', 'IN_PROGRESS'})]
    if not chosen:
        raise OpsError(f"release {wanted} is not a release of these applications in {run.args.profile}" if wanted
                       else 'these applications have no open release')

    for row in chosen:
        item = {'id': row['id'], 'packageId': row['packageId'], 'dataPlaneId': 'release', 'namespace': str(row.get('mode')), 'state': row.get('status')}
        say(f"== cancel release {row['id']} of {row['packageId']}")
        if run.plan(''):
            run.add(item, 'would cancel the release')
            continue
        try:
            answer = run.api.call('POST', f"/api/releases/{row['id']}/cancel",
                                  {'comment': run.reason, 'rollback': run.options.get('auto_rollback', True)})
            run.add({**item, 'state': answer.get('status')}, 'cancelled' if answer.get('status') == 'CANCELLED' else 'cancel requested; it is stopping')
        except OpsError as error:
            run.worst = run.worst or error.code
            say(f'   FAILED: {error}')
            run.add(item, str(error), False)


def intake(paused: bool) -> Callable[[Runner], None]:
    word = 'pause' if paused else 'resume'

    def operation(run: Runner) -> None:
        def act(item: dict[str, Any]) -> str:
            wanted = run.options.get('task')
            if wanted:
                row = run.starters(item, wanted)[0]
                current = row.get('settings') or {}
                if bool(current.get('paused')) == paused:
                    return f"{row['taskId']} is already {word}d"
                if run.plan(''):
                    return f"would {word} {row['taskId']}"
                # The API replaces all settings of the task, so its limits are sent again.
                body = {key: current[key] for key in ('maxConcurrent', 'ratePerMinute', 'breaker') if current.get(key) is not None}
                run.api.call('PUT', f"/api/runtime-ops/intake/{item['id']}/{run.path(row['taskId'])}", {**body, 'paused': paused, 'reason': run.reason})
                return f"{word}d {row['taskId']}"
            if run.plan(''):
                return f'would {word} new work of every message and HTTP Starter Task'
            run.api.call('POST', f"/api/runtime-ops/intake/{item['id']}/{word}-all", {'reason': run.reason})
            return f'{word}d every message and HTTP Starter Task; work in progress continues' if paused else 'resumed every message and HTTP Starter Task'
        run.each([item for item in run.deployed() if item.get('state') in LIVE] or run.deployed(), act)
    return operation


def op_throttle(run: Runner) -> None:
    limits = {'maxConcurrent': run.options.get('max_concurrent'), 'ratePerMinute': run.options.get('rate_per_minute')}
    if not any(limits.values()):
        raise UsageProblem('throttle needs max_concurrent=... or rate_per_minute=...')

    def act(item: dict[str, Any]) -> str:
        row = run.starters(item, run.options['task'])[0]
        current = row.get('settings') or {}
        body = {key: value for key, value in {**{key: current.get(key) for key in ('maxConcurrent', 'ratePerMinute', 'breaker')},
                                              **{key: value for key, value in limits.items() if value}}.items() if value is not None}
        text = ', '.join(f'{key}={value}' for key, value in limits.items() if value)
        if run.plan(''):
            return f"would limit {row['taskId']}: {text}"
        run.api.call('PUT', f"/api/runtime-ops/intake/{item['id']}/{run.path(row['taskId'])}",
                     {**body, 'paused': bool(current.get('paused')), 'reason': run.reason})
        return f"limited {row['taskId']}: {text}"
    run.each([item for item in run.deployed() if item.get('state') in LIVE] or run.deployed(), act)


def schedule(paused: bool) -> Callable[[Runner], None]:
    word = 'pause' if paused else 'resume'

    def operation(run: Runner) -> None:
        def act(item: dict[str, Any]) -> str:
            rows = [row for row in run.starters(item, run.options.get('task'), 'schedules') if bool(row.get('paused')) != paused]
            if not rows:
                return f'nothing to {word}'
            names = ', '.join(str(row['taskId']) for row in rows)
            if run.plan(''):
                return f'would {word} {names}'
            for row in rows:
                run.api.call('POST', f"/api/runtime-ops/schedules/{item['id']}/{run.path(row['taskId'])}/{word}", {'reason': run.reason})
            return f'{word}d {names}'
        run.each([item for item in run.deployed() if item.get('state') in LIVE] or run.deployed(), act)
    return operation


def op_run_now(run: Runner) -> None:
    live = [item for item in run.deployed() if item.get('state') in LIVE]
    if not live:
        raise Refused('the application is not running; start it first')
    run.one_each(live, 'run the task on')

    def act(item: dict[str, Any]) -> str:
        row = run.starters(item, run.options['task'])[0]
        if run.plan(''):
            return f"would run {row['taskId']} once"
        body: dict[str, Any] = {'reason': run.reason}
        if 'input' in run.options:
            body['input'] = run.options['input']
        answer = run.api.call('POST', f"/api/runtime-ops/schedules/{item['id']}/{run.path(row['taskId'])}/run-now", body)
        return run.wait_command(item, answer['command']['id'])
    run.each(live, act)


def starter(action: str) -> Callable[[Runner], None]:
    def operation(run: Runner) -> None:
        def act(item: dict[str, Any]) -> str:
            row = run.starters(item, run.options['task'])[0]
            wanted = 'STARTED' if action == 'start' else 'STOPPED'
            if row.get('state') == wanted:
                return f"{row['taskId']} is already {wanted.lower()}"
            if run.plan(''):
                return f"would {action} {row['taskId']}; a running application restarts for that"
            run.post(item, f"starters/{run.path(row['taskId'])}/{action}")
            text = f"{row['taskId']} {wanted.lower()}"
            return f'{text}; {run.wait_healthy(item, run.latest(item).get("updatedAt"))}' if item.get('state') in LIVE else f'{text}; used at the next start'
        run.each([item for item in run.deployed() if item.get('state') in LIVE] or run.one_each(run.deployed(), action), act)
    return operation


def op_replay_failed(run: Runner) -> None:
    def act(item: dict[str, Any]) -> str:
        wanted = run.options.get('task')
        task = run.starters(item, wanted)[0]['taskId'] if wanted else None
        page = run.api.get('/api/runtime-ops/failed-jobs', {'deploymentId': item['id'], 'status': 'OPEN', 'taskId': task, 'limit': 500})
        jobs = [row['id'] for row in page.get('items') or [] if row.get('status') != 'REPLAY_QUEUED']
        if not jobs:
            return 'no failed job is open'
        if run.plan(''):
            return f'would replay {len(jobs)} failed job(s)'
        queued, skipped = [], []
        for start in range(0, len(jobs), 100):
            answer = run.api.call('POST', '/api/runtime-ops/failed-jobs/replay',
                                  {'deploymentId': item['id'], 'jobIds': jobs[start:start + 100], 'reason': run.reason})
            queued += answer.get('queued') or []
            skipped += answer.get('skipped') or []
        for row in skipped[:20]:
            say(f"   skipped {row.get('id')}: {plain(row.get('reason'), 200)}")
        failed = 0
        for row in queued:
            try:
                run.wait_command(item, row['commandId'])
            except TimedOut:
                raise
            except OpsError as error:
                failed += 1
                say(f"   {row['jobId']}: {error}")
        text = f"{len(queued)} job(s) replayed, {failed} failed again, {len(skipped)} skipped"
        if failed or (skipped and not queued):
            raise OpsError(text)
        return text if not run.args.no_wait else f'{len(queued)} replay(s) queued, {len(skipped)} skipped (not waiting)'
    live = [item for item in run.deployed() if item.get('state') in LIVE]
    if not live:
        raise Refused('the application is not running; start it first')
    run.each(live, act, go_on=True)


def secret_values(app: str) -> dict[str, Any]:
    raw = (os.environ.get('MINA_SECRETS_JSON') or '').lstrip('\ufeff')
    try:
        source = json.loads(raw) if raw.strip() else {}
    except ValueError as error:
        raise UsageProblem(f'MINA_SECRETS_JSON is not valid JSON (line {error.lineno}, column {error.colno})') from None
    if not isinstance(source, dict) or not source:
        raise UsageProblem('MINA_SECRETS_JSON must be a JSON object with the secret values')
    if 'apps' in source or 'common' in source:
        common, scoped = source.get('common') or {}, (source.get('apps') or {}).get(app) or {}
        if not isinstance(common, dict) or not isinstance(scoped, dict):
            raise UsageProblem('MINA_SECRETS_JSON common/apps entries must be objects')
        return {**common, **scoped}
    return source


def op_update_secrets(run: Runner) -> None:
    """Send the values of MINA_SECRETS_JSON that an application needs. Values are never printed."""
    def act(item: dict[str, Any]) -> str:
        current = run.api.get(f"/api/deployments/{item['id']}")
        needed = [row.get('name') for row in current.get('secrets') or []]
        available = secret_values(artifact(item))
        if run.options.get('version'):  # the secrets that another version needs and this deployment does not have yet
            stored = {row.get('name') for row in current.get('secrets') or [] if row.get('configured', True)}
            needed = [name for name in stored_content(run, artifact(item), run.options['version'], str(item.get('teamId') or ''))['secrets'] if name not in stored]
            if not needed:
                return f"every secret of {run.options['version']} is stored already"
        values = {name: available[name] for name in needed if isinstance(available.get(name), str) and available[name]}
        if not needed:
            return 'this application has no secrets'
        if not values:
            raise UsageProblem(f"MINA_SECRETS_JSON has none of: {', '.join(map(str, needed))}")
        names = ', '.join(sorted(values))
        apply = run.options.get('apply', True) and item.get('state') in LIVE and not run.options.get('version')
        if run.plan(''):
            return f"would update {names}{' and redeploy' if apply else ''}"
        run.api.call('PUT', f"/api/deployments/{item['id']}/secrets", {'values': values})
        if not apply:
            return f'updated {names}; used at the next start or redeploy'
        answer = run.configure(item, redeploy=True)
        return f"updated {names}; {run.wait_healthy(item, answer.get('updatedAt'))}"
    items = run.deployed()
    run.each([item for item in items if item.get('state') in LIVE] or run.one_each(items, 'update'), act)


OPERATIONS: dict[str, Operation] = {
    'status': Operation('state, version, instances and health', op_status, changes=False),
    'health': Operation('wait until healthy; fails when an application is not', op_health, changes=False),
    'logs': Operation('last log lines of every instance', op_logs, ('lines', 'instance'), changes=False),
    'history': Operation('revisions of a deployment', op_history, changes=False),
    'preview': Operation('what a deployment of a version would change', op_preview, ('version',), changes=False, missing=True),
    'compare': Operation('compare with another environment; fails when an application differs', op_compare, ('with',), ('with',), changes=False, missing=True),
    'deploy': Operation('release a version that is already in the Control Plane', op_deploy, ('version', *ROLLOUT), ('version',)),
    'promote': Operation('release the package that runs healthy in another environment', op_promote, ('from', 'sha256', *ROLLOUT), ('from',)),
    'cancel-release': Operation('cancel an open release', op_cancel_release, ('release', 'auto_rollback')),
    'start': Operation('start and wait until healthy', op_start),
    'stop': Operation('stop after work in progress has finished', op_stop),
    'restart': Operation('restart every instance, or one', op_restart, ('instance',)),
    'kill': Operation('stop at once; work in progress is lost', op_kill, confirm=True),
    'redeploy': Operation('replace the instances using the saved configuration', op_redeploy, ('rolling',)),
    'rollback': Operation('return to the version before, or to a revision', op_rollback, ('revision',)),
    'scale': Operation('change the number of instances', op_scale, ('instances',), ('instances',)),
    'configure': Operation('change instances, health check or automatic restart', op_configure, ('instances', 'health_check', 'restart_on_failure')),
    'update-secrets': Operation('send secret values from MINA_SECRETS_JSON and redeploy', op_update_secrets, ('apply', 'version')),
    'pause': Operation('take no new messages and HTTP requests', intake(True), ('task',)),
    'resume': Operation('take new work again', intake(False), ('task',)),
    'throttle': Operation('limit how much work a Starter Task takes', op_throttle, ('task', 'max_concurrent', 'rate_per_minute'), ('task',)),
    'pause-schedule': Operation('stop timers from starting jobs', schedule(True), ('task',)),
    'resume-schedule': Operation('let timers start jobs again', schedule(False), ('task',)),
    'run-now': Operation('run a Starter Task once and wait for its result', op_run_now, ('task', 'input'), ('task',)),
    'start-task': Operation('turn a Starter Task on', starter('start'), ('task',), ('task',)),
    'stop-task': Operation('turn a Starter Task off', starter('stop'), ('task',), ('task',)),
    'replay-failed': Operation('run failed jobs again', op_replay_failed, ('task',)),
    'move': Operation('move a stopped application to another space', op_move, ('data_plane', 'namespace'), ('data_plane',), confirm=True),
    'undeploy': Operation('stop and remove an application and its stored secrets', op_undeploy, confirm=True),
    'delete': Operation('delete the records of undeployed applications', op_delete, confirm=True),
}


# --------------------------------------------------------------------------- environment file

def environment_file(name: str, folder: Path) -> dict[str, Any]:
    """profile and delivery teams from CICD/environments/<name>.yaml (needs PyYAML, like the deployment)."""
    path = folder / f'{name}.yaml'
    if not path.is_file():
        return {}
    try:
        import yaml
    except ImportError:
        raise UsageProblem(f'install PyYAML to read {path.name}, or pass --profile and --team') from None
    try:
        document = yaml.safe_load(path.read_text(encoding='utf-8'))
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise UsageProblem(f'{path.name} cannot be read: {plain(error, 300)}') from None
    return document if isinstance(document, dict) else {}


def configured_team(document: dict[str, Any], apps: list[str]) -> str:
    """Same order as the deployment: the app's team, MINA_TEAM_ID, then the environment's team."""
    settings = document.get('apps') if isinstance(document.get('apps'), dict) else {}
    teams = {str((settings.get(app) or {}).get('delivery_team') or '') for app in apps if isinstance(settings.get(app) or {}, dict)}
    deploy = document.get('deploy') if isinstance(document.get('deploy'), dict) else {}
    target = deploy.get('control_plane') if isinstance(deploy.get('control_plane'), dict) else {}
    general = os.environ.get('MINA_TEAM_ID') or str(target.get('delivery_team') or '')
    teams = {team or general for team in teams} or {general}
    if len(teams) > 1:
        raise UsageProblem(f"these applications belong to several delivery teams ({', '.join(sorted(team or '(the account)' for team in teams))}); "
                           'run the operation once for each team')
    return teams.pop()


def cluster_name(app: str) -> str:
    """The Kubernetes name of an application (the exporter's rule, backend/app/cicd_export.py)."""
    name = re.sub(r'[^a-z0-9-]+', '-', app.lower()).strip('-')
    if name[:1].isdigit():
        name = f'app-{name}'
    return name[:40].strip('-') or 'mina-app'


def settings_lines(args: argparse.Namespace) -> list[str]:
    """``target=...`` and one tab separated line per app, for operate.sh."""
    document = environment_file(args.environment, args.environments_dir)
    if not document:
        raise UsageProblem(f'there is no environment file {args.environment}.yaml')
    deploy = document.get('deploy') if isinstance(document.get('deploy'), dict) else {}
    cluster = deploy.get('kubernetes') if isinstance(deploy.get('kubernetes'), dict) else {}
    apps = document.get('apps') if isinstance(document.get('apps'), dict) else {}
    lines = [f"target={deploy.get('target') or 'linux'}"]
    for app in args.apps:
        own = apps.get(app) if isinstance(apps.get(app), dict) else {}
        values = (app, cluster_name(app), cluster.get('namespace'), own.get('replicas') or cluster.get('replicas') or 1, own.get('health_url'))
        lines.append('\t'.join(('app', *(re.sub(r'\s', '', str(value or '')) or '-' for value in values))))
    return lines


# --------------------------------------------------------------------------- command line

def catalogue() -> str:
    lines = ['Operations (options are name=value pairs, * = required):', '']
    for name, value in OPERATIONS.items():
        options = ', '.join(option + ('*' if option in value.required else '') for option in value.options)
        lines.append(f"  {name:<16} {value.summary}{' [needs --confirm]' if value.confirm else ''}")
        if options:
            lines.append(f"  {'':<16}   options: {options}")
    lines += ['', 'Options:', ''] + [f'  {name:<20} {text}' for name, (_, text) in OPTIONS.items()]
    return '\n'.join(lines)


def parser() -> argparse.ArgumentParser:
    value = argparse.ArgumentParser(prog='mina_ops', description='Operate MINA applications through the Control Plane.',
                                    epilog=catalogue(), formatter_class=argparse.RawDescriptionHelpFormatter)
    value.add_argument('operation', choices=[*OPERATIONS, 'operations', 'settings'], metavar='operation', help='what to do (see below)')
    value.add_argument('--environment', help='pipeline environment, for example dev')
    value.add_argument('--apps', default='', help="application names, separated by spaces or commas, or 'all'")
    value.add_argument('--options', action='append', default=[], help='name=value pairs of the operation')
    value.add_argument('--team', default='', help='delivery team ID (default: as configured for the deployment)')
    value.add_argument('--profile', default='', help='property profile in the Control Plane (default: from the environment file)')
    value.add_argument('--data-plane', default='', help='act only on this data plane')
    value.add_argument('--namespace', default='', help='act only in this namespace')
    value.add_argument('--deployment', default='', help='act only on this deployment ID')
    value.add_argument('--all-matches', action='store_true', help='act on every matching deployment when an app has several')
    value.add_argument('--reason', default='', help='recorded in the audit log')
    value.add_argument('--confirm', default='', help='the environment name again; needed for kill, move, undeploy and delete')
    value.add_argument('--timeout', type=int, default=600, help='most seconds to wait for one application (default 600)')
    value.add_argument('--no-wait', action='store_true', help='do not wait for the result')
    value.add_argument('--dry-run', action='store_true', help='show what would happen and change nothing')
    value.add_argument('--dist', type=Path, help='preview: a build folder instead of a version in the Control Plane')
    value.add_argument('--environments-dir', type=Path, default=ROOT / 'CICD' / 'environments')
    value.add_argument('--summary', type=Path, help='append a Markdown table here (default: GITHUB_STEP_SUMMARY)')
    value.add_argument('--json', type=Path, help='write the result as JSON here')
    return value


def prepared(argv: list[str] | None) -> tuple[argparse.Namespace, dict[str, Any]]:
    args = parser().parse_args(argv)
    if args.operation == 'operations':
        return args, {}
    if not args.environment or not re.match(r'^[a-z][a-z0-9-]{0,31}$', args.environment):
        raise UsageProblem('give --environment, for example --environment dev')
    args.apps = [name for name in re.split(r'[\s,]+', args.apps) if name]
    if not args.apps and not args.deployment:
        raise UsageProblem("name at least one application in --apps, or 'all'")
    for name in args.apps:
        if not NAME.match(name):
            raise UsageProblem(f"invalid application name '{plain(name, 80)}'")
    if 'all' in args.apps and len(args.apps) > 1:
        raise UsageProblem("use either 'all' or names, not both")
    for name in ('team', 'data_plane', 'namespace', 'deployment', 'profile'):
        if getattr(args, name) and not NAME.match(getattr(args, name)):
            raise UsageProblem(f"invalid {name.replace('_', ' ')}")
    if not 5 <= args.timeout <= 86400:
        raise UsageProblem('--timeout must be from 5 to 86400 seconds')
    if args.operation == 'settings':
        return args, {}
    options = parse_options(args.operation, args.options)
    args.deployment = options.pop('deployment', args.deployment)
    args.label = options.pop('label', '').strip()
    if OPERATIONS[args.operation].confirm and not args.dry_run and args.confirm != args.environment:
        raise UsageProblem(f"{args.operation} needs the environment name as confirmation: confirm must be '{args.environment}'")
    args.reason = plain(args.reason, 400).strip() or default_reason(args.operation)
    if len(args.reason) < 3:
        raise UsageProblem('the reason needs at least 3 characters')
    if not args.profile or not args.team:
        document = environment_file(args.environment, args.environments_dir)
        args.profile = args.profile or str(document.get('profile') or args.environment)
        args.team = args.team or configured_team(document, args.apps)
    return args, options


def default_reason(operation: str) -> str:
    run_id, actor = os.environ.get('GITHUB_RUN_ID'), os.environ.get('GITHUB_ACTOR')
    if run_id:
        return f"{operation} from GitHub Actions run {run_id}{f' by {actor}' if actor else ''}"
    return f'{operation} from the command line'


def table(runner: Runner) -> list[str]:
    def cell(value: Any) -> str:
        return re.sub(r'[|`<>]', ' ', plain(value if value not in (None, '') else '-', 300))
    lines = ['| Application | Version | Where | State | Health | Result |', '|---|---|---|---|---|---|']
    for row in runner.rows:
        mark = '' if row['ok'] else '**Failed:** '
        lines.append('| ' + ' | '.join(cell(row[key]) for key in ('app', 'version', 'place', 'state', 'health')) + f" | {mark}{cell(row['result'])} |")
    return lines


def report(args: argparse.Namespace, runner: Runner | None, error: OpsError | None) -> None:
    title = f"### MINA {args.operation}: {args.environment}{' - dry run' if args.dry_run else ''}"
    lines = [title, '']
    if error is not None:
        lines += [f"**Failed:** {re.sub(r'[|`<>]', ' ', plain(error, 600))}", '']
    if runner is not None and runner.rows:
        lines += table(runner)
        print()
        for row in runner.rows:
            say(f"{'OK    ' if row['ok'] else 'FAILED'} {row['app']} {row['version']} on {row['place']}: {row['state']}"
                f"{', ' + str(row['health']) if row['health'] else ''} - {row['result']}")
    target = args.summary or (Path(os.environ['GITHUB_STEP_SUMMARY']) if os.environ.get('GITHUB_STEP_SUMMARY') else None)
    if target:
        with open(target, 'a', encoding='utf-8') as stream:
            stream.write('\n'.join(lines) + '\n')
    if args.json:
        args.json.write_text(json.dumps({'operation': args.operation, 'environment': args.environment, 'dryRun': args.dry_run,
                                         'ok': error is None and not (runner and runner.worst), 'error': str(error) if error else None,
                                         'deployments': runner.rows if runner else []}, indent=2) + '\n', encoding='utf-8')


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(errors='replace')  # a Windows console cannot show every character of a log
    try:
        args, options = prepared(argv)
        if args.operation == 'settings':
            print('\n'.join(settings_lines(args)))
            return 0
    except UsageProblem as error:
        print(f'ERROR: {error}', file=sys.stderr)
        return error.code
    if args.operation == 'operations':
        print(catalogue())
        return 0
    runner = None
    try:
        env = os.environ.get
        if not env('MINA_CONTROL_PLANE_URL'):
            raise UsageProblem('set MINA_CONTROL_PLANE_URL')
        api = ControlPlane(env('MINA_CONTROL_PLANE_URL') or '', env('MINA_DEPLOY_USERNAME') or '', env('MINA_DEPLOY_PASSWORD') or '',
                           env('MINA_CONTROL_PLANE_KEY') or '', env('MINA_ALLOW_HTTP') == '1', args.dry_run)
        runner = Runner(api, args, options)
        runner.select()
        OPERATIONS[args.operation].run(runner)
    except OpsError as error:
        report(args, runner, error)
        print(f'ERROR: {plain(error)}', file=sys.stderr)
        return error.code
    report(args, runner, None)
    return runner.worst


if __name__ == '__main__':
    raise SystemExit(main())
