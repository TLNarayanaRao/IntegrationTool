"""Audit installed Python packages and CycloneDX inventory using an isolated pip-audit."""
import argparse
from collections import defaultdict
from importlib.metadata import distributions
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


def inventory(path):
    if path.is_dir():
        for package in distributions(path=[str(path)]):
            yield package.name, package.version
    else:
        document = json.loads(path.read_text(encoding='utf-8-sig'))
        if document.get('bomFormat') != 'CycloneDX':
            raise ValueError(f'Expected a CycloneDX inventory in {path}')
        for component in document['components']:
            if component.get('purl', '').startswith('pkg:pypi/'):
                yield component['name'], component['version']


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', nargs='+', type=Path, help='site-packages directory or payload SBOM')
    parser.add_argument('--report', type=Path)
    args = parser.parse_args()
    versions = defaultdict(set)
    origins = defaultdict(list)
    for path in args.paths:
        packages = set(inventory(path))
        if not packages:
            raise ValueError(f'No Python packages found in {path}')
        for name, version in packages:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]*', name) or not re.fullmatch(r'[0-9][A-Za-z0-9.!+_-]*', version):
                raise ValueError(f'Invalid package metadata in {path}')
            name = re.sub('[-_.]+', '-', name).lower()
            versions[name].add(version)
            origins[f'{name}=={version}'].append(str(path))
        print(f'{path} contains {len(packages)} packages', flush=True)

    # Each invocation accepts only one version per distribution.
    results = {}
    with TemporaryDirectory() as directory:
        pins = Path(directory) / 'pins.txt'
        for i in range(max(map(len, versions.values()))):
            selected = {f'{name}=={sorted(values)[i]}' for name, values in versions.items() if len(values) > i}
            pins.write_text('\n'.join(sorted(selected)) + '\n', encoding='utf-8')
            process = subprocess.run([sys.executable, '-m', 'pip_audit', '--strict', '--no-deps',
                                      '--disable-pip', '--progress-spinner', 'off', '--format', 'json',
                                      '-r', str(pins)], stdout=subprocess.PIPE, check=False)
            if process.returncode not in (0, 1) or not process.stdout:
                raise RuntimeError('Python advisory lookup failed')
            rows = json.loads(process.stdout)['dependencies']
            if any(row.get('skip_reason') for row in rows):
                raise RuntimeError('Python advisory lookup skipped a package')
            batch = {f"{row['name']}=={row['version']}": row['vulns'] for row in rows}
            if set(batch) != selected or bool(process.returncode) != any(batch.values()):
                raise RuntimeError('Incomplete or inconsistent audit result')
            results.update(batch)
    advisories = {item['id'] for issues in results.values() for item in issues}
    if args.report:
        args.report.write_text(json.dumps({'packages': origins, 'findings': results},
                                          sort_keys=True, indent=2), encoding='utf-8')
    for key, issues in sorted(results.items()):
        if issues:
            print(key, ', '.join(issue['id'] for issue in issues))
    print(f'{len(results)} distinct package versions checked, {len(advisories)} distinct advisories')
    return int(bool(advisories))


if __name__ == '__main__':
    raise SystemExit(main())
