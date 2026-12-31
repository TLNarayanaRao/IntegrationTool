"""Install and run MINA with an ordinary Linux account (mina-control-plane.sh, mina-data-plane.sh).

No root, systemd, system account, firewall change or OS package. Everything is
below one folder (default ``$HOME/mina``)::

    software/  program files          config/  keys, certificate, settings (private)
    data/      Control Plane data     logs/    log files
    agent/     Data Plane state       run/     PID and lock files

``run`` stays in the foreground, so ``./mina-control-plane.sh &`` is the whole
start command. It does what a service manager would: one instance only, restart
after a crash, log rotation and a clean stop. The Control Plane runs from its
Python source in a private virtual environment, so no compiler tools are needed.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time

import control_plane_install as cpi

LOG_LIMIT_BYTES, LOG_COPIES = 50 * 1024 * 1024, 5
STOP_WAIT_SECONDS = {'control-plane': 60, 'data-plane': 330}  # an agent lets running jobs finish first
PLACEHOLDER = 'CHANGE_ME'
REMEMBERED = ('port', 'bind', 'tls_mode', 'tls_hostnames', 'local_runtime', 'pip_index_url', 'wheelhouse')
WRAPPERS = ('mina-control-plane.sh', 'mina-data-plane.sh')


def build_parser():
    parser = argparse.ArgumentParser(
        prog='mina-control-plane.sh | mina-data-plane.sh',
        description='Install and run MINA with your own account (no sudo, no systemd).')
    parser.add_argument('component', choices=('control-plane', 'data-plane'), help=argparse.SUPPRESS)
    parser.add_argument('command', nargs='?', default='run',
                        choices=('run', 'stop', 'status', 'key', 'install', 'upgrade', 'init', 'help'),
                        help='run (default): install if needed, then start; stop; status; key: show the owner key; '
                             'install: install without starting; upgrade: install the bundle next to the script; '
                             'init: write the Data Plane INI to fill in')
    parser.add_argument('--home', default=os.environ.get('MINA_HOME') or str(Path.home() / 'mina'), help='Installation folder (default $HOME/mina)')
    parser.add_argument('--config', type=Path, help='Data Plane INI (default <home>/data-plane.ini)')
    parser.add_argument('--port', type=int, help='Control Plane port, 1024 or higher (default 9443, or 9080 without HTTPS)')
    parser.add_argument('--bind', help='Listener address (default 0.0.0.0 with HTTPS, 127.0.0.1 without)')
    parser.add_argument('--tls-cert', help='Your own PEM certificate instead of a generated one')
    parser.add_argument('--tls-key', help='PEM private key for --tls-cert (unencrypted)')
    parser.add_argument('--tls-hostname', action='append', default=[], help='Extra name or IP in the generated certificate (repeatable)')
    parser.add_argument('--no-tls', action='store_true', help='Plain HTTP')
    parser.add_argument('--local-runtime', action='store_const', const=True, default=None,
                        help='Let the Control Plane machine run applications too (Data Plane "localhost")')
    parser.add_argument('--pip-index-url', help='Python package mirror')
    parser.add_argument('--wheelhouse', help='Folder with Python packages for offline installation')
    return parser


# --------------------------------------------------------------- processes --

def lock(path):
    """An open, locked handle, or None when another process holds it."""
    import fcntl
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(path, 'a')
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.close()
        return None
    return handle


def alive(pid_file, *needles):
    """PID in the file when that process still runs with these arguments (PIDs are reused)."""
    try:
        pid = int(Path(pid_file).read_text().strip())
        command = Path(f'/proc/{pid}/cmdline').read_bytes().split(b'\0')
    except (OSError, ValueError):
        return None
    return pid if all(str(needle).encode() in command for needle in needles) else None


def rotate(log):
    """Copy and truncate, so the program keeps writing to the same (append mode) file."""
    fresh = log.with_name(log.name + '.new')
    try:
        if log.stat().st_size < LOG_LIMIT_BYTES:
            return
        shutil.copyfile(log, fresh)  # first: on a full disk the older copies must stay
        for number in range(LOG_COPIES - 1, 0, -1):
            older = log.with_name(f'{log.name}.{number}')
            if older.exists():
                os.replace(older, log.with_name(f'{log.name}.{number + 1}'))
        os.replace(fresh, log.with_name(log.name + '.1'))
        os.truncate(log, 0)
    except OSError as error:
        try:
            fresh.unlink(missing_ok=True)
        except OSError:
            pass
        note(f'log rotation failed: {error}')


def say(message, stream=None):
    """Print, but never fail: a full disk or a closed terminal must not end the supervisor."""
    try:
        print(message, file=stream or sys.stdout, flush=True)
    except (OSError, ValueError):
        pass


def note(message):
    say(f'{time.strftime("%Y-%m-%d %H:%M:%S")} [mina] {message}')


def write_pid(path, pid):
    """Whether the PID file was written (a full disk: the caller tries again)."""
    try:
        path.write_text(str(pid), encoding='ascii')
        return True
    except OSError:
        return False


def supervise(command, env, log, child_pid, on_ready, stop_wait):
    """Run ``command`` until it is stopped; restart it when it crashes after a successful start."""
    log.parent.mkdir(parents=True, exist_ok=True)
    state = {'stop': False, 'child': None, 'ready': False}

    def request_stop(*_):
        state['stop'] = True
        child = state['child']
        if child is not None and child.poll() is None:
            child.terminate()
    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    signal.signal(signal.SIGHUP, signal.SIG_IGN)

    def announce(child):
        try:
            message = on_ready(child)
        except Exception as error:  # the program may still be starting: report, keep it running
            message = f'WARNING: {error}'
        if child.poll() is not None or state['stop']:
            return
        state['ready'] = True
        say(message)
        # The terminal may be closed from now on.
        with open(log, 'ab') as output:
            os.dup2(output.fileno(), 1)
            os.dup2(output.fileno(), 2)

    failures = 0
    while not state['stop']:
        started = time.monotonic()
        with open(log, 'ab') as output:
            # Own session: Ctrl+C or a closed terminal reaches this supervisor only.
            child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=output, stderr=subprocess.STDOUT, start_new_session=True)
        state['child'] = child
        recorded = write_pid(child_pid, child.pid)
        if state['stop']:
            child.terminate()
        if not state['ready']:
            threading.Thread(target=announce, args=(child,), daemon=True).start()
        stopping = None
        while True:
            try:
                code = child.wait(timeout=1)
                break
            except subprocess.TimeoutExpired:
                rotate(log)
                recorded = recorded or write_pid(child_pid, child.pid)
                if state['stop']:
                    stopping = stopping or time.monotonic()
                    if time.monotonic() - stopping > stop_wait:
                        note(f'not stopped after {stop_wait} s; killing it')
                        child.kill()
        child_pid.unlink(missing_ok=True)
        if state['stop'] or code in (0, -signal.SIGTERM):
            note('stopped')
            return 0
        if not state['ready']:
            tail = log.read_bytes()[-2000:].decode('utf-8', 'replace').strip()
            say(f'ERROR: it stopped during start (exit code {code}). Last lines of {log}:\n{tail}', sys.stderr)
            return 1
        failures = 1 if time.monotonic() - started > 600 else failures + 1
        delay = min(300, 2 ** failures)
        note(f'exited unexpectedly (code {code}); restarting in {delay} s')
        deadline = time.monotonic() + delay
        while time.monotonic() < deadline and not state['stop']:
            time.sleep(.5)
    return 0


# ---------------------------------------------------------------- software --

class Home:
    def __init__(self, root):
        self.root = Path(root).expanduser().absolute()
        if self.root in (Path('/'), Path.home()):
            raise ValueError('--home must be a folder of its own, for example ' + str(Path.home() / 'mina'))
        self.software, self.config, self.run = self.root / 'software', self.root / 'config', self.root / 'run'
        self.receipt = self.software / '.mina-transfer-sha256'

    def digest(self):
        try:
            return self.receipt.read_text(encoding='ascii').strip()
        except OSError:
            return ''

    def prepare(self):
        try:
            for folder in (self.root, self.config, self.run):
                folder.mkdir(parents=True, exist_ok=True)
                if folder != self.root:
                    os.chmod(folder, 0o700)
        except OSError as error:
            raise ValueError(f'Your account cannot write to {self.root} ({error.strerror}). Choose another folder with --home.') from None


def install_software(home, context, upgrade=False):
    """Unpack the bundle on the first run; replace it only on request, with nothing running.

    Returns True when the software was unpacked."""
    if not context['from_bundle']:
        if not home.software.is_dir():
            raise ValueError('Run the script next to MinaLinuxSetup.zip for the first installation')
        if upgrade:
            raise ValueError('Put the new MinaLinuxSetup.zip next to this script, then run upgrade')
        return False
    entry = Path(context['entry'])
    if home.digest() == cpi.sha256(entry):
        if upgrade:
            print('This version is already installed.')
        return False
    previous = None
    if home.software.is_dir() and any(home.software.iterdir()):
        if not home.digest():
            raise ValueError(f'{home.software} holds other files. Choose another folder with --home.')
        if not upgrade:
            print('NOTE: MinaLinuxSetup.zip next to this script is a different version. The installed version is '
                  'used; stop MINA and run "upgrade" to install the new one.', flush=True)
            return False
        for pid_file, program in ((home.run / 'control-plane.pid', 'administrator/run_admin.py'),
                                  *((path, 'scripts/linux/remote-data-plane-agent.py') for path in home.root.glob('agent/*/agent.pid'))):
            pid = alive(pid_file, home.software / program)  # also when its supervisor was killed
            if pid:
                raise ValueError(f'MINA is still running (PID {pid}). Stop it before the upgrade.')
        held = []
        for path in home.run.glob('*.lock'):
            handle = lock(path)
            if handle is None:
                raise ValueError(f'{path.stem} is running. Stop it before the upgrade.')
            held.append(handle)
        previous = home.root / f'.software-previous-{int(time.time())}'
        home.software.rename(previous)
    print(f'==> Unpacking MINA into {home.software}', flush=True)
    try:
        context['extract'](entry, home.software)
        context['normalize'](home.software)
    except BaseException:
        if previous:
            shutil.rmtree(home.software, ignore_errors=True)
            previous.rename(home.software)
        raise
    if previous:
        shutil.rmtree(previous, ignore_errors=True)
    launcher = home.software / 'scripts/linux/mina-user-run.sh'
    for name in WRAPPERS:
        shutil.copyfile(launcher, home.root / name)
        os.chmod(home.root / name, 0o755)
    return True


def pip_arguments(plan):
    return [*(['--index-url', plan['pip_index_url']] if plan['pip_index_url'] else []),
            *(['--no-index', '--find-links', plan['wheelhouse']] if plan['wheelhouse'] else [])]


def write_private(path, text):
    cpi.Runner().write(path, text, 0o600)


# ------------------------------------------------------------ Control Plane --

def control_plan(args, home, state):
    if bool(args.tls_cert) != bool(args.tls_key):
        raise ValueError('--tls-cert and --tls-key must be given together')
    if args.no_tls and args.tls_cert:
        raise ValueError('Use either --no-tls or --tls-cert')
    mode = 'supplied' if args.tls_cert else 'off' if args.no_tls else 'self-signed' if args.tls_hostname else state.get('tls_mode', 'self-signed')
    same = state.get('tls_mode') == mode
    port = args.port or (state.get('port') if same else None) or (cpi.PLAIN_PORT if mode == 'off' else cpi.TLS_PORT)
    if not 1024 <= port <= 65535:
        raise ValueError('--port must be 1024..65535: lower ports need root')
    bind = args.bind or (state.get('bind') if same else None) or ('127.0.0.1' if mode == 'off' else '0.0.0.0')
    return {'name': 'mina-control-plane', 'user': None, 'prefix': str(home.root), 'data_dir': str(home.root / 'data'),
            'log_dir': str(home.root / 'logs'), 'config_dir': str(home.config), 'bind': bind, 'port': port,
            'tls_mode': mode, 'tls_cert_source': args.tls_cert or '', 'tls_key_source': args.tls_key or '',
            'tls_hostnames': args.tls_hostname or state.get('tls_hostnames') or [],
            'local_runtime': bool(args.local_runtime if args.local_runtime is not None else state.get('local_runtime')),
            'pip_index_url': args.pip_index_url or state.get('pip_index_url') or '',
            'wheelhouse': args.wheelhouse or state.get('wheelhouse') or ''}


def install_control_plane(args, home):
    state = cpi.load_state(home.config)
    plan = control_plan(args, home, state)
    if cpi.port_in_use(plan['port'], cpi.probe_host(plan['bind'])):
        raise ValueError(f'Port {plan["port"]} is already in use; choose another with --port')
    runner = cpi.Runner()
    for folder in (plan['data_dir'], plan['log_dir']):
        runner.directory(folder, 0o700)
    env_path = home.config / cpi.ENV_FILE
    existing = cpi.parse_env_file(env_path.read_text(encoding='utf-8')) if env_path.is_file() else {}
    # Keys come from the installation only: a key left in the shell must not replace them.
    api_key, secret_key, generated = cpi.ensure_keys(existing, environ={} if existing else os.environ)
    # An explicit --tls-hostname asks for a new certificate; --tls-cert is installed once and then kept.
    if plan['tls_mode'] == 'supplied' and not args.tls_cert:
        files = (str(home.config / 'tls/control-plane.crt'), str(home.config / 'tls/control-plane.key'))
    else:
        files = cpi.prepare_tls(plan, state, runner, bool(args.tls_hostname))
    source, venv = home.software, home.root / 'control-plane/venv'
    requirements = source / 'administrator/requirements.txt'
    wanted = hashlib.sha256(requirements.read_bytes() + sys.version.encode()).hexdigest()
    marker, python = venv / '.mina-requirements', venv / 'bin/python'
    if not (python.exists() and marker.is_file() and marker.read_text() == wanted):
        print('==> Installing Python packages (first run: a few minutes)', flush=True)
        shutil.rmtree(venv, ignore_errors=True)
        subprocess.run([sys.executable, '-m', 'venv', str(venv)], check=True)
        subprocess.run([str(python), '-m', 'pip', 'install', '--quiet', '--disable-pip-version-check', *pip_arguments(plan), '-r', str(requirements)], check=True)
        marker.write_text(wanted)
    runtime = None
    if plan['local_runtime']:
        if state.get('runtime_release') != home.digest() or not (home.root / 'runtime/.venv/bin/python').exists():
            print('==> Installing the application runtime', flush=True)
            env = {**os.environ, 'MINA_INSTALL_ROOT': str(home.root), 'MINA_SOURCE_ROOT': str(source), 'MINA_PYTHON': sys.executable,
                   'MINA_DRIVER_HOME': str(home.root / 'drivers'), 'MINA_PYPI_INDEX_URL': plan['pip_index_url'], 'MINA_WHEELHOUSE': plan['wheelhouse'],
                   'MINA_INSTALL_DB2': 'false', 'MINA_BUILD_JAVA_BRIDGE': 'false', 'MINA_JAVA_BRIDGE_HOME': str(source / 'java-bridge/build')}
            subprocess.run(['bash', str(source / 'scripts/linux/install-runtime.sh')], env=env, check=True)
        runtime = cpi.runtime_environment(plan, source)
        for folder in (home.root / 'data/runtime', home.root / 'logs/runtime'):
            runner.directory(folder, 0o700)
    values = cpi.service_environment(plan, api_key, secret_key, files, runtime)
    write_private(env_path, cpi.env_file_text({**existing, **{key: '' for key in ('MINA_ADMIN_SSL_CERTFILE', 'MINA_ADMIN_SSL_KEYFILE')}, **values}))
    version = cpi.read_version(source) or '1.0.0'
    (source / 'administrator/build_info.json').write_text(json.dumps({'version': version, 'builtAt': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}), encoding='utf-8')
    write_private(home.config / cpi.STATE_FILE, json.dumps({**{key: plan[key] for key in REMEMBERED}, 'release': version,
                  'runtime_release': home.digest() if plan['local_runtime'] else ''}, indent=2) + '\n')
    return plan, api_key, files, generated


def run_control_plane(args, home, context):
    program = home.software / 'administrator/run_admin.py'
    child_pid, supervisor_pid = home.run / 'control-plane.pid', home.run / 'control-plane-supervisor.pid'
    orphan = alive(child_pid, program)
    if orphan:
        raise ValueError(f'The Control Plane is still running (PID {orphan}). Use "stop" first.')
    plan, api_key, files, generated = install_control_plane(args, home)
    if args.command == 'install':
        print(f'Installed. Start it with: {home.root}/mina-control-plane.sh &')
        return 0
    supervisor_pid.write_text(str(os.getpid()), encoding='ascii')
    log, env_path = home.root / 'logs/administrator.log', home.config / cpi.ENV_FILE
    # The settings file wins over variables left in the shell.
    settings = cpi.parse_env_file(env_path.read_text(encoding='utf-8'))
    env = {key: value for key, value in os.environ.items() if key not in settings and not key.startswith('MINA_ADMIN_SSL_')}
    env['MINA_ADMIN_CONFIG_FILE'] = str(env_path)

    def ready(child):
        cpi.health_check(plan, api_key, files[0] if files else None, log)
        lines = [f'\nMINA Control Plane is ready: {cpi.public_url(plan, cpi.certificate_names(plan)[0])}',
                 f'  owner key:  {home.root}/mina-control-plane.sh key', f'  stop:       {home.root}/mina-control-plane.sh stop',
                 f'  start:      {home.root}/mina-control-plane.sh &', f'  log:        {log}']
        if files:
            lines.append(f'  certificate for other machines and Studio: {files[0]}')
        if not cpi.is_loopback(plan['bind']):
            lines.append(f'  If other computers cannot open it, ask your administrator to allow TCP port {plan["port"]} in the firewall.')
        return '\n'.join(lines)
    print('==> Starting the Control Plane', flush=True)
    try:
        return supervise([str(home.root / 'control-plane/venv/bin/python'), '-u', str(program)], env, log, child_pid, ready, STOP_WAIT_SECONDS['control-plane'])
    finally:
        supervisor_pid.unlink(missing_ok=True)


# --------------------------------------------------------------- Data Plane --

def data_plane_template(home):
    """The bundled INI with this account's folders; values only the user knows are CHANGE_ME."""
    host = socket.gethostname()
    values = {('setup', 'install_root'): home.root, ('setup', 'source_root'): home.software, ('setup', 'python'): sys.executable,
              ('control-plane', 'control_plane_url'): PLACEHOLDER, ('control-plane', 'admin_key'): '',
              ('data-plane', 'agent_key'): PLACEHOLDER, ('data-plane', 'id'): PLACEHOLDER, ('data-plane', 'namespace'): PLACEHOLDER,
              ('data-plane', 'name'): host, ('data-plane', 'host'): host,
              ('runtime', 'driver_home'): home.root / 'drivers', ('runtime', 'java_bridge_home'): ''}
    state = cpi.load_state(home.config)
    if state:  # the Control Plane runs from the same folder
        scheme = 'http' if state.get('tls_mode') == 'off' else 'https'
        values[('control-plane', 'control_plane_url')] = f'{scheme}://{cpi.probe_host(state["bind"])}:{state["port"]}'
        if scheme == 'https':
            values[('control-plane', 'ca_bundle')] = home.config / 'tls/control-plane.crt'
    section, lines = '', []
    for line in (home.software / 'scripts/linux/mina-data-plane.ini').read_text(encoding='utf-8-sig').splitlines():
        if line.startswith('['):
            section = line.strip('[] ')
        key = line.split('=', 1)[0].strip()
        if '=' in line and not line.startswith('#') and (section, key) in values:
            line = f'{key}={values[(section, key)]}'
        lines.append(line)
    return '\n'.join(lines) + '\n'


def missing_values(setup, config):
    pairs = [('control-plane', 'control_plane_url'), ('data-plane', 'id'), ('data-plane', 'namespace')]
    if setup.get(config, 'control-plane', 'admin_key') in ('', 'CHANGE_ME_OWNER_KEY'):
        pairs.append(('data-plane', 'agent_key'))
    return [f'[{section}] {key}' for section, key in pairs if setup.get(config, section, key).startswith(PLACEHOLDER) or not setup.get(config, section, key)]


def data_plane_config(args, home, setup):
    path = (args.config or home.root / 'data-plane.ini').expanduser().absolute()
    if not path.is_file():
        if args.config:
            raise ValueError(f'Configuration file not found: {path}')
        write_private(path, data_plane_template(home))
        print(f'Created {path}')
    os.chmod(path, 0o600)
    config = setup.read_config(path)
    return path, config, missing_values(setup, config)


def run_data_plane(args, home, context, setup):
    path, config, missing = data_plane_config(args, home, setup)
    if missing or args.command == 'init':
        print(f'Fill in these values in {path}: ' + (', '.join(missing) or 'nothing is missing')
              + '\nThe ID, namespace and agent key come from the Control Plane: Machines & data planes -> Add machine.'
              + '\nWith a generated certificate, copy control-plane.crt to this machine and set its full path as [control-plane] ca_bundle.'
              + f'\nThen start it with: {home.root}/mina-data-plane.sh &', flush=True)
        return 0 if args.command == 'init' else 1
    root, source, env = setup.settings(config, 'data-plane', path)
    if root != home.root.resolve() or source != home.software.resolve():
        raise ValueError(f'[setup] install_root and source_root in {path} must be {home.root} and {home.software}')
    setup.check_linux_prerequisites(config, 'data-plane', source, env)
    state = Path(env['MINA_AGENT_ROOT'])
    marker = state / '.installed-release'
    if not Path(env['MINA_PYTHON_EXECUTABLE']).is_file() or not env.get('MINA_AGENT_KEY') \
            or not marker.is_file() or marker.read_text() != home.digest():
        print('==> Checking the Control Plane and installing the application runtime (first run: several minutes)', flush=True)
        config.set('setup', 'start', 'false')
        setup.data_plane(config, path, 'setup', root, source, env)
        marker.write_text(home.digest())
    if args.command == 'install':
        print(f'Installed. Start it with: {home.root}/mina-data-plane.sh &')
        return 0
    command = setup.data_plane(config, path, 'prepare', root, source, env)
    name = f'data-plane-{setup.get(config, "data-plane", "id")}'
    supervisor_pid, log = home.run / f'{name}-supervisor.pid', state / 'agent.log'
    supervisor_pid.write_text(str(os.getpid()), encoding='ascii')

    def ready(child):
        for _ in range(8):
            if child.poll() is not None:
                break
            time.sleep(1)
        return (f'\nMINA Data Plane agent is running (PID {child.pid}). Check that the machine shows ONLINE in the Control Plane.'
                f'\n  stop:   {home.root}/mina-data-plane.sh stop\n  start:  {home.root}/mina-data-plane.sh &\n  log:    {log}')
    print('==> Starting the Data Plane agent', flush=True)
    try:
        return supervise(command, env, log, state / 'agent.pid', ready, STOP_WAIT_SECONDS['data-plane'])
    finally:
        supervisor_pid.unlink(missing_ok=True)


# ----------------------------------------------------------------- commands --

def processes(args, home, setup):
    """(name, supervisor PID, program PID) of the selected component."""
    if args.component == 'control-plane':
        return 'control-plane', alive(home.run / 'control-plane-supervisor.pid', 'user', 'control-plane'), \
            alive(home.run / 'control-plane.pid', home.software / 'administrator/run_admin.py')
    path = (args.config or home.root / 'data-plane.ini').expanduser().absolute()
    if not path.is_file():
        raise ValueError(f'No Data Plane is configured ({path} not found)')
    config = setup.read_config(path)
    identifier = setup.get(config, 'data-plane', 'id')
    state = Path(setup.get(config, 'data-plane', 'state_dir') or home.root / 'agent' / identifier)
    name = f'data-plane-{identifier}'
    return name, alive(home.run / f'{name}-supervisor.pid', 'user', 'data-plane'), \
        setup.plane_alive(state / 'agent.pid', home.software / 'scripts/linux/remote-data-plane-agent.py', state / 'data-plane.ini')


def stop(args, home, setup):
    name, supervisor, program = processes(args, home, setup)
    target = supervisor or program
    if not target:
        print(f'{name} is not running')
        return 0
    os.kill(target, signal.SIGTERM)
    print(f'Stopping {name}' + (' (running jobs may finish first)' if args.component == 'data-plane' else '') + '...', flush=True)
    for _ in range(STOP_WAIT_SECONDS[args.component] + 15):
        _, supervisor, program = processes(args, home, setup)
        if not supervisor and not program:
            print('Stopped')
            return 0
        time.sleep(1)
    raise ValueError(f'{name} did not stop (PID {supervisor or program})')


def main(argv, *, entry, from_bundle, extract, normalize, setup):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == 'help':
        parser.print_help()
        return 0
    if sys.platform != 'linux':
        raise ValueError('This setup runs on Linux')
    os.umask(0o077)
    home = Home(args.home)
    context = {'entry': entry, 'from_bundle': from_bundle, 'extract': extract, 'normalize': normalize}
    if args.command == 'stop':
        return stop(args, home, setup)
    if args.command == 'status':
        name, supervisor, program = processes(args, home, setup)
        print(f'{name}: ' + (f'RUNNING (PID {program})' if program else f'RESTARTING (PID {supervisor})' if supervisor else 'STOPPED'))
        return 0 if program or supervisor else 3
    if args.command == 'key':
        path = home.config / cpi.ENV_FILE
        if not path.is_file():
            raise ValueError('The Control Plane is not installed yet')
        print(cpi.parse_env_file(path.read_text(encoding='utf-8')).get('MINA_ADMIN_API_KEY', ''))
        return 0
    home.prepare()
    if args.command == 'upgrade':
        if install_software(home, context, upgrade=True):
            print('Upgrade finished. Your data, keys and settings are unchanged. Start MINA again.')
        return 0
    install_software(home, context)
    if args.component == 'control-plane':
        name = 'control-plane'
    else:
        _, config, missing = data_plane_config(args, home, setup)
        name = 'data-plane' if missing else f'data-plane-{setup.get(config, "data-plane", "id")}'
    held = lock(home.run / f'{name}.lock')
    if held is None:
        raise ValueError(f'{name} is already running (or being installed)')
    with held:
        return run_control_plane(args, home, context) if args.component == 'control-plane' else run_data_plane(args, home, context, setup)
