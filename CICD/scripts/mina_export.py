"""Headless MINA Engine Python export for CI/CD (thin wrapper).

The logic lives in ``backend/app/cicd_export.py`` and reuses Studio's own
``build_deployment_archive``; see ``CICD/README.md`` for usage.

    python CICD/scripts/mina_export.py export --project 'integrations/*.json' --output-dir dist
    python CICD/scripts/mina_export.py verify --dist dist --python .venv/bin/python
    python CICD/scripts/mina_export.py secrets --dist dist --environment dev --out-dir /tmp/secrets
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path

# Studio writes archive entries with fixed timestamps, but some entry orders
# follow Python's per-process string hashing. A fixed hash seed makes the same
# commit produce byte-identical archives on every run, so a checksum proves
# that QA, PRE and PROD receive exactly what DEV tested.
if os.environ.get('PYTHONHASHSEED') != '0':
    environment = dict(os.environ, PYTHONHASHSEED='0')
    raise SystemExit(subprocess.run([sys.executable, *sys.argv], env=environment).returncode)

ROOT = Path(os.environ.get('MINA_ROOT') or Path(__file__).resolve().parents[2]).resolve()
BACKEND = ROOT / 'backend'
if not (BACKEND / 'app' / 'cicd_export.py').is_file():
    raise SystemExit(f'ERROR: MINA backend not found under {ROOT}; set MINA_ROOT to the MINA checkout')
# The Studio packager keeps a small amount of state (logs, key material) under
# MINA_DATA_DIR. A pipeline export must never touch a developer's backend/data.
os.environ.setdefault('MINA_DATA_DIR', tempfile.mkdtemp(prefix='mina-cicd-'))
os.environ.setdefault('OPENAI_API_KEY', '')
sys.path.insert(0, str(BACKEND))

from app.cicd_export import main  # noqa: E402

if __name__ == '__main__':
    raise SystemExit(main())
