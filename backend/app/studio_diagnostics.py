"""Opt-in, aggregate-only email reporting for the Studio host."""
from __future__ import annotations

import configparser
import hashlib
import logging
import os
import platform
import re
import smtplib
import sqlite3
import ssl
import threading
import time
from collections import Counter
from contextlib import closing
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path

from .store import DATA_DIR

STUDIO_EVENTS = frozenset({'studio.opened', 'studio.render_error', 'studio.script_error',
                           'studio.unhandled_rejection', 'studio.renderer_crash'})
ACTIVITY_TYPES = frozenset({'http', 'rest', 'soap', 'kafka', 'pubsub', 'ems', 'jms', 'amqp', 'sap', 'jdbc',
                            'snowflake', 'file', 'ftp', 'sftp', 'xml', 'json', 'avro', 'flat', 'mapper', 'native_map',
                            'script_transform', 'python', 'java', 'basic', 'call_task'})
LOG_KINDS = frozenset({'activity', 'event', 'listener', 'connector', 'startup', 'lifecycle', 'validation'})
LEVELS = frozenset({'DEBUG', 'INFO', 'WARN', 'WARNING', 'ERROR', 'CRITICAL'})
REPORT_KEYS = (STUDIO_EVENTS | {'runtime.server_error'} |
               {f'logs.{kind}.{severity}' for kind in LOG_KINDS | {'other'} for severity in ('error', 'warning')} |
               {f'activity.{activity}.{stat}' for activity in ACTIVITY_TYPES
                for stat in ('under_100ms', 'under_1s', '1s_or_more', 'failed')})
LIMIT = 1_000_000_000
ADDRESS = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,63}")


@dataclass(frozen=True)
class Settings:
    recipient: str
    sender: str
    host: str
    port: int
    security: str
    username: str
    password: str = field(repr=False)
    interval: int


def load_settings(path: Path, environ=os.environ) -> Settings | None:
    parser = configparser.ConfigParser(interpolation=None)
    if not path.exists():
        return None
    with path.open(encoding='utf-8-sig') as file:
        parser.read_file(file)
    if not parser.has_section('diagnostics'):
        return None
    config = parser['diagnostics']
    if not config.getboolean('enabled', fallback=False):
        return None
    recipient, sender = (config.get(key, '').strip() for key in ('recipient', 'sender'))
    if not all(len(address) <= 254 and ADDRESS.fullmatch(address) for address in (recipient, sender)):
        raise ValueError('Set one recipient and one sender email address.')
    host = config.get('smtp_host', '').strip()
    if not host or not re.fullmatch(r'[A-Za-z0-9.:-]{1,253}', host):
        raise ValueError('Set smtp_host to the SMTP server hostname.')
    security = config.get('smtp_security', 'starttls').strip().lower()
    if security not in {'starttls', 'tls'}:
        raise ValueError('Set smtp_security to starttls or tls.')
    port = config.getint('smtp_port', fallback=465 if security == 'tls' else 587)
    minutes = config.getint('report_interval_minutes', fallback=1440)
    if not 1 <= port <= 65535 or not 15 <= minutes <= 10080:
        raise ValueError('Use a valid SMTP port and a report interval from 15 to 10080 minutes.')
    username = config.get('smtp_username', '').strip()
    password = environ.get('MINA_DIAGNOSTICS_SMTP_PASSWORD', '')
    if username and not password:
        raise ValueError('Set MINA_DIAGNOSTICS_SMTP_PASSWORD for the SMTP username.')
    return Settings(recipient, sender, host, port, security, username, password, minutes * 60)


def send_report(settings: Settings, counts: dict[str, int]) -> None:
    version = os.getenv('MINA_BUILD_VERSION', '')
    version = version if re.fullmatch(r'\d{1,5}(?:\.\d{1,5}){1,3}', version) else 'source'
    system = platform.system()
    system = system if system in ('Windows', 'Linux', 'Darwin') else 'Other'
    message = EmailMessage()
    message['From'], message['To'], message['Subject'] = settings.sender, settings.recipient, 'MINA Studio diagnostics'
    message.set_content('\n'.join([f'Studio version: {version}', f'Platform: {system}', '',
                                   *(f'{name}: {count}' for name, count in sorted(counts.items())
                                     if name in REPORT_KEYS and type(count) is int and 0 < count <= LIMIT)]) + '\n')
    context = ssl.create_default_context()
    if settings.security == 'tls':
        client = smtplib.SMTP_SSL(settings.host, settings.port, timeout=10, context=context)
    else:
        client = smtplib.SMTP(settings.host, settings.port, timeout=10)
    with client:
        if settings.security == 'starttls':
            client.starttls(context=context)
        if settings.username:
            client.login(settings.username, settings.password)
        client.send_message(message)


class Diagnostics:
    def __init__(self, data_dir=DATA_DIR):
        self.data_dir = data_dir
        self.settings = None
        self.status = 'disabled'
        self._lock = threading.Lock()
        self._pending = Counter()
        self._recipient_key = ''

    def configure(self):
        try:
            path = Path(os.getenv('MINA_DIAGNOSTICS_CONFIG') or self.data_dir / 'diagnostics.ini').expanduser()
            self.settings = load_settings(path)
            self.status = 'ready' if self.settings else 'disabled'
            if self.settings:
                self._recipient_key = hashlib.sha256(self.settings.recipient.encode()).hexdigest()
        except (OSError, UnicodeError, ValueError, configparser.Error):
            self.settings = None
            self.status = 'configuration_error'
            logging.getLogger(__name__).warning('Studio diagnostics configuration is invalid. Check diagnostics.ini and SMTP credentials.')

    def count(self, key):
        if self.settings and key in REPORT_KEYS:
            with self._lock:
                self._pending[key] = min(LIMIT, self._pending[key] + 1)

    def observe_logs(self, entries):
        if not self.settings:
            return
        for entry in entries:
            level = entry.get('level')
            if not isinstance(level, str) or level not in LEVELS:
                continue
            kind = entry.get('kind')
            kind = kind if isinstance(kind, str) and kind in LOG_KINDS else 'other'
            if level in ('ERROR', 'CRITICAL', 'WARN', 'WARNING'):
                self.count(f'logs.{kind}.{"error" if level in ("ERROR", "CRITICAL") else "warning"}')
            activity = entry.get('activityType')
            if kind == 'activity' and isinstance(activity, str) and activity in ACTIVITY_TYPES:
                duration = entry.get('durationMs')
                if type(duration) in (float, int) and 0 <= duration:
                    bucket = 'under_100ms' if duration < 100 else 'under_1s' if duration < 1000 else '1s_or_more'
                    self.count(f'activity.{activity}.{bucket}')
                    if level in ('ERROR', 'CRITICAL'):
                        self.count(f'activity.{activity}.failed')

    def flush(self, *, now=None, deliver=True):
        settings = self.settings
        if not settings:
            return
        now = int(time.time() if now is None else now)
        with self._lock:
            pending, self._pending = self._pending, Counter()
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.data_dir / 'diagnostics.sqlite3', timeout=1)) as db:
                db.execute('CREATE TABLE IF NOT EXISTS counts (recipient TEXT, name TEXT, value INTEGER, PRIMARY KEY(recipient, name))')
                db.execute('CREATE TABLE IF NOT EXISTS schedule (recipient TEXT PRIMARY KEY, next_send INTEGER)')
                with db:
                    db.execute('DELETE FROM counts WHERE recipient <> ?', (self._recipient_key,))
                    db.execute('DELETE FROM schedule WHERE recipient <> ?', (self._recipient_key,))
                    db.execute('INSERT OR IGNORE INTO schedule VALUES (?, ?)', (self._recipient_key, now + settings.interval))
                    db.executemany('INSERT INTO counts VALUES (?, ?, ?) ON CONFLICT(recipient,name) '
                                   'DO UPDATE SET value=min(?, counts.value + excluded.value)',
                                   ((self._recipient_key, name, amount, LIMIT) for name, amount in pending.items()))
                pending.clear()
                if deliver:
                    self._deliver(db, settings, now)
                elif self.status == 'storage_error':
                    self.status = 'ready'
        except (sqlite3.Error, OSError):
            with self._lock:
                for key, amount in pending.items():
                    self._pending[key] = min(LIMIT, self._pending[key] + amount)
            self.status = 'storage_error'

    def _deliver(self, db, settings, now):
        # A second Studio worker sharing the data root must not email the same batch.
        with db:
            db.execute('BEGIN IMMEDIATE')
            due = db.execute('SELECT next_send FROM schedule WHERE recipient=?', (self._recipient_key,)).fetchone()
            if not due or now < due[0]:
                if self.status == 'storage_error':
                    self.status = 'ready'
                return
            counts = dict(db.execute('SELECT name, value FROM counts WHERE recipient=?', (self._recipient_key,)))
            delay = settings.interval
            if counts:
                try:
                    send_report(settings, counts)
                except (smtplib.SMTPException, OSError, ValueError):
                    self.status = 'delivery_retry'
                    delay = min(settings.interval, 300)
                else:
                    db.execute('DELETE FROM counts WHERE recipient=?', (self._recipient_key,))
                    self.status = 'sent'
            db.execute('UPDATE schedule SET next_send=? WHERE recipient=?', (now + delay, self._recipient_key))


diagnostics = Diagnostics()
