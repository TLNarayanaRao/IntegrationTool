"""R11 concurrency: a forced sidecar exit must not orphan its child processes.

When Studio closes the runtime's stdin lifeline and Uvicorn's shutdown hangs,
run_sidecar ends the process with os._exit after the grace period. os._exit
skips every cleanup (atexit closes JMS sender JVMs, shutdown handlers close
SAP listener JVMs and XSLT workers), so those children kept running, holding
broker sessions and SAP Program IDs, after Studio had quit. The forced path
now kills the runtime's descendants first."""
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None


def _alive(pid):
    if psutil is not None:
        try:
            process = psutil.Process(pid)
            return process.is_running() and process.status() != psutil.STATUS_ZOMBIE
        except psutil.Error:
            return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


class SidecarForcedExitTest(unittest.TestCase):
    def test_forced_exit_after_lifeline_closes_kills_children(self):
        folder = Path(tempfile.mkdtemp(prefix='r11-sidecar-'))
        import shutil
        self.addCleanup(shutil.rmtree, folder, True)
        pid_file = folder / 'child.pid'
        script = folder / 'runtime.py'
        script.write_text(textwrap.dedent(f"""
            import subprocess, sys, time
            sys.path.insert(0, {str(BACKEND)!r})
            import importlib.util
            spec = importlib.util.spec_from_file_location('sidecar_under_test', {str(BACKEND / 'run_sidecar.py')!r})
            sidecar = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(sidecar)
            child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'], stdin=subprocess.DEVNULL)
            open({str(pid_file)!r}, 'w').write(str(child.pid))
            class HungServer:  # shutdown never finishes
                should_exit = False
            sidecar.watch_parent_lifeline(HungServer(), sys.stdin.buffer, grace_seconds=0.2)
            time.sleep(30)
        """), encoding='utf-8')
        environment = {**os.environ, 'PYTHONPATH': os.pathsep.join([str(BACKEND), os.environ.get('PYTHONPATH', '')]),
                       'OPENAI_API_KEY': '', 'MINA_RUNTIME_LOG_DIR': str(folder / 'logs')}
        runtime = subprocess.Popen([sys.executable, str(script)], cwd=str(BACKEND), env=environment,
                                   stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        child_pid = None
        try:
            deadline = time.monotonic() + 60
            while not pid_file.exists() and time.monotonic() < deadline and runtime.poll() is None:
                time.sleep(0.05)
            time.sleep(0.2)
            self.assertTrue(pid_file.exists(), 'the runtime did not start its child')
            child_pid = int(pid_file.read_text())
            runtime.stdin.close()  # Studio quit
            runtime.wait(15)
            deadline = time.monotonic() + 5
            while _alive(child_pid) and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertFalse(_alive(child_pid), 'the forced exit orphaned the runtime child process')
        finally:
            if runtime.poll() is None:
                runtime.kill()
                runtime.wait(5)
            if child_pid and _alive(child_pid) and psutil is not None:
                psutil.Process(child_pid).kill()


if __name__ == '__main__':
    unittest.main()
