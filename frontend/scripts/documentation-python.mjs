import { spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import path from 'node:path';

const supportedPython = 'import sys; sys.exit(sys.version_info < (3, 9))';
const pdfDependencies = 'import reportlab, pypdf; from PIL import Image';

const succeeds = (command, args) => spawnSync(command, args, { stdio: 'ignore' }).status === 0;

function run(command, args, failure) {
 const result = spawnSync(command, args, { stdio: 'inherit' });
 if (result.status !== 0) {
  throw new Error(result.error ? `${failure} ${result.error.message}` : failure);
 }
}

export function documentationPython(root) {
 const override = process.env.MINA_DOCS_PYTHON;
 if (override) {
  if (!succeeds(override, ['-c', supportedPython])) {
   throw new Error('MINA_DOCS_PYTHON must point to a working Python 3.9 or newer interpreter.');
  }
  if (!succeeds(override, ['-c', pdfDependencies])) {
   throw new Error('Install scripts/documentation-requirements.txt into the Python environment specified by MINA_DOCS_PYTHON.');
  }
  return { command: override, args: [] };
 }

 const windows = process.platform === 'win32';
 const directory = path.join(root, 'backend', 'build', 'docs-venv');
 const command = path.join(directory, ...(windows ? ['Scripts', 'python.exe'] : ['bin', 'python']));
 const args = ['-I'];
 const requirements = path.join(root, 'scripts', 'documentation-requirements.txt');
 const stamp = path.join(directory, '.requirements-sha256');
 const digest = createHash('sha256').update(readFileSync(requirements)).digest('hex');
 const usable = succeeds(command, [...args, '-c', `import pip; ${supportedPython}`]);
 if (!usable) {
  const candidates = windows ? [['python'], ['py', '-3'], ['python3']] : [['python3'], ['python']];
  const launcher = candidates.find(([name, ...flags]) => succeeds(name, [...flags, '-I', '-c', supportedPython]));
  if (!launcher) {
   throw new Error('Install Python 3.9 or newer with venv and pip, then rerun npm run docs:build.');
  }
  const [name, ...flags] = launcher;
  console.log('Creating the MINA documentation Python environment in backend/build/docs-venv.');
  run(name, [...flags, '-I', '-m', 'venv', directory],
   'Could not create the documentation Python environment. Verify that the selected Python includes venv and ensurepip.');
 }

 const current = usable && existsSync(stamp) && readFileSync(stamp, 'utf8') === digest;
 if (!current || !succeeds(command, [...args, '-c', pdfDependencies])) {
  console.log('Installing MINA documentation dependencies.');
  run(command, [...args, '-m', 'pip', 'install', '--disable-pip-version-check', '--no-input',
   ...(current ? ['--force-reinstall'] : []), '-r', requirements],
   'Could not install the documentation dependencies. Check pip access to your configured package index or wheel cache.');
  run(command, [...args, '-c', pdfDependencies], 'The documentation PDF dependencies could not be imported.');
  writeFileSync(stamp, digest);
 }
 return { command, args };
}
