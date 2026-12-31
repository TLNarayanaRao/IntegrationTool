"""Command-line options of an exported application.

The application and its preflight (``run.py --check``) read the same options, so
a misspelled one is refused by both. Only the standard library is imported: the
preflight runs before any package is installed."""
from __future__ import annotations

import argparse
import math
from typing import Iterable


_HELP_EPILOG = '''\
Without --task, --qualify-task, --check, --check-connections, --show-config,
--list-tasks, --version or --replay-file the application runs
its Starter Tasks (listeners, timers and one-shot tasks) until they finish or
a stop signal (Ctrl+C, Ctrl+Break, SIGTERM) arrives. Jobs in flight get
MINA_SHUTDOWN_GRACE_SECONDS to finish; a second signal cancels them at once.

Environment variables:
  MINA_ENVIRONMENT              packaged environment profile (default: --environment)
  MINA_PROP_<key>               override property <key>, for example MINA_PROP_api.port=9090
  MINA_SECRET_VALUES            JSON object of property and connection secret values
  MINA_SECRET_FILE              UTF-8 JSON file with the same object (MINA_SECRET_VALUES wins)
  MINA_HTTP_HOST, MINA_HTTP_PORT
                                bind address and port of every HTTP listener
  MINA_ENABLED_STARTERS         JSON list of Starter Task IDs to run (default: all)
  MINA_SAP_SHARED_PROGRAM_ID    1 lets several instances of this application on one machine
                                register the same SAP program ID, so that SAP spreads IDocs
                                and RFC calls over them; give them the same MINA_DATA_DIR
  MINA_JOB_TIMEOUT_SECONDS      longest time one job may take, as --job-timeout
                                (default 0: no limit)
  MINA_WORKER_THREADS           blocking calls (database, HTTP, SAP, files, custom Python) that
                                run at the same time (default 32, or the CPUs + 4 if more)
  MINA_SLOW_STEP_SECONDS        write a warning while a step is still running after this
                                time, and again each time it doubles (default 0: off)
  MINA_SHUTDOWN_GRACE_SECONDS   time jobs in flight get to finish on stop (default 30)
  MINA_LOG_LEVEL                DEBUG, INFO (default), WARNING, ERROR; DEBUG adds tracebacks
  MINA_LOG_FORMAT               text (default) or json: one JSON object per line
  MINA_LOG_FILE                 also write the log to this file, rotated by size
  MINA_LOG_MAX_BYTES            size at which MINA_LOG_FILE rotates (default 10485760)
  MINA_LOG_BACKUP_COUNT         rotated files kept (default 5)
  MINA_LOG_MAX_FILES            files kept in all, the active one included (1-100);
                                overrides MINA_LOG_BACKUP_COUNT; a busy file
                                (open in a viewer) delays rotation, never logging
  MINA_LOG_CONSOLE              0 writes the log to MINA_LOG_FILE only, not also to
                                the console (default 1)
  MINA_HEALTH_PORT              answer GET /live, /ready and /metrics (Prometheus text)
                                on this port (default: off); GET /jobs lists the jobs in work
                                with their current step, to clients on the same machine only
  MINA_HEALTH_HOST              address of the health port (default 127.0.0.1;
                                use 0.0.0.0 for container probes)
  MINA_DATA_DIR                local state (message receipts, watermarks; default ~/.mina)

Exit codes:
  0  completed, or stopped by a signal
  1  a task failed, or at least one line of --batch-file failed
  2  configuration error: unknown environment or task, invalid property
     override, unreadable input, listener settings; --check found a problem;
     --check-connections could not reach a server
  3  --qualify-task thresholds were not met
  4  --replay-file job failed
  130 interrupted while running --task, --qualify-task or --replay-file
'''


def _setting(text: str) -> tuple[str, str]:
    key, mark, value = text.partition('=')
    if not mark or not key.strip():
        raise argparse.ArgumentTypeError('expected <property>=<value>, for example api.port=9090')
    return key.strip(), value


def job_seconds(text: str) -> float:
    try:
        value = float(text)
        if not math.isfinite(value) or value < 0:
            raise ValueError
        return value
    except ValueError:
        raise argparse.ArgumentTypeError(f'expected a number of seconds, 0 or more, not {text!r}') from None


def build_parser(environments: Iterable[str], default_environment: str, *, preflight: bool = False) -> argparse.ArgumentParser:
    """``preflight``: --check may be added to the command line of any other mode, whose options it ignores."""
    parser = argparse.ArgumentParser(description='Run an exported Python integration application',
                                     epilog=_HELP_EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--environment', default=default_environment,
                        help=f'Packaged environment profile: {", ".join(environments)} (default %(default)s)')
    action = parser if preflight else parser.add_mutually_exclusive_group()
    action.add_argument('--task', help='Run an individual task')
    action.add_argument('--qualify-task', help='Exercise a task repeatedly using its configured connections')
    parser.add_argument('--set', action='append', type=_setting, default=[], metavar='KEY=VALUE', dest='settings',
                        help='Override property KEY for this run; repeat it for more. Wins over MINA_PROP_ and secret values and '
                             'refuses an unknown name. Other users can see the command line: supply secrets with MINA_SECRET_FILE')
    parser.add_argument('--job-timeout', type=job_seconds, metavar='SECONDS',
                        help='Stop a job that takes longer; it fails with JOB_TIMEOUT and other jobs go on. Background Sub Tasks are not limited (default: no limit)')
    parser.add_argument('--correlation-id', help='Correlation ID of the --task job in every log entry; a correlationId field of the input wins')
    parser.add_argument('--raw-output', action='store_true', help='Return the original value of a task, including arrays and scalars')
    parser.add_argument('--iterations', type=int, default=100)
    parser.add_argument('--concurrency', type=int, default=1)
    parser.add_argument('--duration-seconds', type=float, default=0)
    parser.add_argument('--max-error-rate', type=float, default=0)
    parser.add_argument('--max-p95-ms', type=float, default=0)
    parser.add_argument('--max-memory-growth-mb', type=float, default=0)
    inputs = parser if preflight else parser.add_mutually_exclusive_group()
    inputs.add_argument('--input', default='{}', help='Task input as JSON (default {})')
    inputs.add_argument('--input-file', help='Read task input from a UTF-8 JSON file instead of a command-line argument; - reads the standard input')
    inputs.add_argument('--batch-file', help='Run --task once per line of a JSON Lines file, --concurrency lines at a time')
    parser.add_argument('--output-file', help='Write --batch-file results here as JSON Lines instead of to the console')
    parser.add_argument('--resume', action='store_true',
                        help='Continue a stopped --batch-file run: lines with a result in --output-file are not run again')
    parser.add_argument('--timings', action='store_true',
                        help='After --task, --batch-file, --qualify-task or --replay-file, write the steps that took the most time to the standard error output')
    action.add_argument('--list-tasks', action='store_true', help='List the tasks of this application as JSON')
    action.add_argument('--version', action='store_true', help='Print the name and version of this application')
    action.add_argument('--check', action='store_true', help='Validate target runtime dependencies without starting the application')
    action.add_argument('--check-connections', action='store_true',
                        help='Connect to every server the packaged tasks use, without signing in, and report the result as JSON')
    action.add_argument('--show-config', action='store_true',
                        help='Print the effective properties and connection settings and where each value comes from; secrets are masked')
    parser.add_argument('--timeout-seconds', type=float, default=5, help='Longest wait per server of --check-connections (default 5)')
    action.add_argument('--replay-file', help='Run one job described by a MINA failed-job JSON file (Data Plane replay and run-now)')
    return parser
