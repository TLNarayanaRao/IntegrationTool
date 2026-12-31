"""Reuse database sessions between standalone JDBC activities.

A shared connection with **Maximum pool size** above zero keeps finished
sessions for the next statement instead of signing in again each time. Only a
session that committed an ordinary statement is kept: anything that can leave
settings, temporary tables or locks behind closes its session, exactly as
without a pool. JDBC Transaction loops keep their own session.
"""
import atexit
import hashlib
import json
import logging
import re
import select
import threading
import time
from collections import deque

IDLE_SECONDS = 60           # above the minimum size
MAXIMUM_IDLE_SECONDS = 600  # every session
PING_AFTER_SECONDS = 30     # ask the server before reusing an older session
PING_SECONDS = 10           # a server that does not answer within this time is gone
REAP_SECONDS = 15

_ORDINARY = re.compile(r'(?:SELECT|WITH|INSERT|UPDATE|DELETE|MERGE|REPLACE|VALUES)\b', re.IGNORECASE)
_SESSION_STATE = re.compile(
    r'\b(?:set_config|pg_(?:try_)?advisory\w*|\w*_lock|sp_\w+|last_insert_id|lastval|currval|scope_identity|temp|temporary|execute|exec|into)\b|#\w|(?<!@)@\w|;',
    re.IGNORECASE)
_INSERT_INTO = re.compile(r'\b(?:INSERT|MERGE|REPLACE)(?:\s+(?:IGNORE|OVERWRITE))?\s+INTO\b', re.IGNORECASE)

_log = logging.getLogger(__name__)
_lock = threading.Lock()
_pools = {}
_reaping = False
_wake = threading.Event()


class PoolExhausted(TimeoutError):
    pass


def reusable(operation, *statements):
    """Whether a session is unchanged after these statements were committed."""
    if operation not in ('query', 'insert', 'update', 'delete'):
        return False
    for statement in statements:
        text = str(statement or '').strip().rstrip(';')
        if text and (not _ORDINARY.match(text) or _SESSION_STATE.search(_INSERT_INTO.sub('', text))):
            return False
    return True


def _alive(connection, idle):
    """Find a session the server closed; ask the server only after a long pause."""
    ping = getattr(connection, 'pool_ping', None)
    if ping is not None:  # Java session
        # Only the server can tell here whether the database was restarted; it costs one round trip.
        return bool(ping(idle >= 1))
    native = getattr(connection, '_mina_connection', connection)
    if getattr(native, 'closed', False) is True:
        return False
    sock = getattr(native, '_sock', None)  # PyMySQL
    if sock is None:
        try:
            sock = native.fileno()  # psycopg
        except Exception:
            sock = None
    if sock is not None:
        try:
            if select.select([sock], [], [], 0)[0]:
                return False  # end of file, or an unread server message
        except (OSError, ValueError):
            pass  # select cannot watch this descriptor; ask the server below
        else:
            if idle < PING_AFTER_SECONDS:
                return True
    elif idle < 1:
        return True
    module = type(native).__module__
    if module.startswith('psycopg'):
        return _postgres_answers(native)
    # A firewall may have dropped the connection without telling anyone: do not
    # wait for the statement timeout of the driver, which can be unlimited.
    limit = next((item for prefix, item in (('pymysql', ('_read_timeout', PING_SECONDS)), ('oracledb', ('call_timeout', PING_SECONDS * 1000)),
                                            ('pyodbc', ('timeout', PING_SECONDS))) if module.startswith(prefix)), None)
    def ask():
        cursor = connection.cursor()
        try:
            cursor.execute('SELECT 1 FROM DUAL' if module.startswith('oracledb') else 'VALUES 1' if module.startswith('ibm_db') else 'SELECT 1')
            cursor.fetchall()
        finally:
            cursor.close()
        connection.rollback()
        return True
    if not limit:
        # SQLite has no server, and its sessions stay in one thread.
        return ask() if module.startswith('sqlite3') else _within(ask, PING_SECONDS)
    previous = getattr(native, limit[0])
    setattr(native, *limit)
    try:
        return ask()
    finally:
        setattr(native, limit[0], previous)


def _within(ask, seconds):
    """The answer of ``ask``, or False after ``seconds``: Db2 and some other drivers have no time limit of their own."""
    answers = []
    def run():
        try:
            answers.append(ask())
        except Exception:
            answers.append(False)
    worker = threading.Thread(target=run, name='mina-jdbc-check', daemon=True)
    worker.start()
    worker.join(seconds)
    return bool(answers and answers[0])


def _postgres_answers(native):
    """One empty round trip with a time limit; psycopg itself waits without one."""
    server, deadline = native.pgconn, time.monotonic() + PING_SECONDS
    server.send_query(b'')
    while True:
        writing = server.flush()
        while not writing and not server.is_busy():
            if server.get_result() is None:
                return True
        ready = select.select([server.socket], [server.socket] if writing else [], [], max(0, deadline - time.monotonic()))
        if not (ready[0] or ready[1]):
            return False
        if ready[0]:
            server.consume_input()


def _close(connection):
    try:
        connection.close()
    except Exception:
        _log.debug('A pooled database session did not close cleanly', exc_info=True)


class Pool:
    def __init__(self, minimum, maximum):
        self.minimum, self.maximum = min(minimum, maximum), maximum
        self.idle = deque()  # (session, time it became idle); most recent last
        self.used = 0
        self.stopped = False
        self.changed = threading.Condition(threading.Lock())

    def borrow(self, opener, wait):
        """Return (session, reused)."""
        deadline = time.monotonic() + wait
        while True:
            with self.changed:
                while not self.idle and self.used >= self.maximum:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise PoolExhausted(f'All {self.maximum} pooled database sessions were busy for {wait:g} seconds')
                    self.changed.wait(remaining)
                self.used += 1
                entry = self.idle.pop() if self.idle else None
            if entry is None:
                try:
                    return opener(), False
                except BaseException:
                    self._release()
                    raise
            try:
                alive = _alive(entry[0], time.monotonic() - entry[1])
            except Exception:
                alive = False
            if alive:
                return entry[0], True
            # The other sessions have been idle for longer, so they are gone as well: waiting for
            # each of them would take longer than a new session. Closing may block on a dead network.
            with self.changed:
                gone = [entry[0], *(item[0] for item in self.idle)]
                self.idle.clear()
            threading.Thread(target=lambda: [_close(item) for item in gone], name='mina-jdbc-close', daemon=True).start()
            self._release()

    def _release(self):
        with self.changed:
            self.used -= 1
            self.changed.notify()

    def give_back(self, connection, keep):
        with self.changed:
            self.used -= 1
            keep = keep and not self.stopped
            if keep:
                self.idle.append((connection, time.monotonic()))
            self.changed.notify()
        if keep:
            _start_reaper()
        else:
            _close(connection)

    def expired(self, everything=False):
        now, closing = time.monotonic(), []
        with self.changed:
            while self.idle:
                age = now - self.idle[0][1]
                spare = len(self.idle) + self.used > self.minimum
                if not (everything or age >= MAXIMUM_IDLE_SECONDS or (spare and age >= IDLE_SECONDS)):
                    break
                closing.append(self.idle.popleft()[0])
            if everything:
                self.stopped = True
        return closing


def pool(config, minimum, maximum):
    """The pool of one shared connection: same settings, same sessions."""
    settings = {key: value for key, value in config.items() if not str(key).startswith('_')}
    key = hashlib.sha256(json.dumps(settings, sort_keys=True, default=str).encode()).hexdigest()
    with _lock:
        found = _pools.get(key)
        if found is None:
            found = _pools[key] = Pool(minimum, maximum)
        return found


def _start_reaper():
    global _reaping
    with _lock:
        if _reaping:
            return
        _reaping = True
    threading.Thread(target=_reap, name='mina-jdbc-idle-cleanup', daemon=True).start()


def _reap():
    global _reaping
    while True:
        _wake.wait(REAP_SECONDS)
        _wake.clear()
        with _lock:
            pools = list(_pools.values())
        for item in pools:
            for connection in item.expired():
                _close(connection)
        with _lock:
            if not any(item.idle for item in _pools.values()):
                # The next session that becomes idle starts the thread again.
                _reaping = False
                return


def close_pools():
    """Close idle sessions; sessions in use close when their statement ends."""
    with _lock:
        pools = list(_pools.values())
        _pools.clear()
    for item in pools:
        for connection in item.expired(everything=True):
            _close(connection)
    _wake.set()


atexit.register(close_pools)
