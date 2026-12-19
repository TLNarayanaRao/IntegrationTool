"""Upgrade compatibility for configuration and previously exported applications.

MINA names take precedence when nonempty. Legacy names remain wire/configuration
contracts, not product branding. Never log the values (they may be credentials).
"""
import os
import sys


def env_value(name, default=None):
    value = os.environ.get(name)
    if value is not None and value.strip():
        return value
    legacy = 'FABRIC_' + name.removeprefix('MINA_')
    return os.environ.get(legacy, default) if name.startswith('MINA_') else default


def required_env(name):
    value = env_value(name)
    if not value:
        raise ValueError(f'{name} is required')
    return value


def application_environment(values):
    """Emit identical managed settings for both new and existing archives."""
    result = dict(values)
    for name, value in values.items():
        if name.startswith('MINA_'):
            result['FABRIC_' + name.removeprefix('MINA_')] = value
    return result


def worker_environment():
    """Keep platform credentials and private library paths out of workers."""
    result = os.environ.copy()
    for name in ('ADMIN_KEY', 'MINA_ADMIN_API_KEY', 'FABRIC_ADMIN_API_KEY', 'MINA_ADMIN_SECRET_KEY',
                 'FABRIC_ADMIN_SECRET_KEY', 'MINA_AGENT_KEY', 'FABRIC_AGENT_KEY', 'MINA_AGENT_KEY_FILE',
                 'FABRIC_AGENT_KEY_FILE'):
        result.pop(name, None)
    # Control Plane settings (data directory, web root, keys, policy switches)
    # are not part of the worker contract. Removing them does not stop a
    # worker running as the same OS user from finding the data directory; see
    # the localhost isolation note in administrator/app/main.py:start_instance.
    for name in list(result):
        if name.upper().startswith(('MINA_ADMIN_', 'FABRIC_ADMIN_')):
            result.pop(name, None)
    if sys.platform.startswith('linux') and getattr(sys, 'frozen', False):
        original = result.pop('LD_LIBRARY_PATH_ORIG', None)
        if original is None:
            result.pop('LD_LIBRARY_PATH', None)
        else:
            result['LD_LIBRARY_PATH'] = original
    return result
