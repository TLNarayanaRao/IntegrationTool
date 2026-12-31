import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';

const main = (await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8')).replace(/\r\n/g, '\n');
const commands = name => main.slice(main.indexOf(`const ${name}: StudioCommand[]`)).split('\n  ];')[0];

test('Insights is its own menu between View and Run, and is not repeated in File or View', async () => {
  assert.match(commands('insightCommands'), /label: "MINA Review"[\s\S]*label: "Call Map"[\s\S]*label: "Design Document"[\s\S]*label: "Compare Environments"[\s\S]*label: "Unused Items"[\s\S]*label: "Arrange Task"[\s\S]*label: "Version History"[\s\S]*label: "Activity Snippets"/);
  const bar = main.slice(main.indexOf('{([["Edit", "edit"'), main.indexOf('as const).map(([label, id, commands])'));
  assert.deepEqual([...bar.matchAll(/\["(\w+)", "\w+", \w+\]/g)].map(match => match[1]), ['Edit', 'View', 'Insights', 'Run', 'Tools', 'Window', 'Help']);
  assert.match(bar, /\["Insights", "insights", insightCommands\]/);
  const elsewhere = /Call Map|Design Document|Compare Environments|Unused Items|Arrange Task|Version History|Activity Snippets|INSIGHTS/;
  assert.doesNotMatch(await readFile(new URL('../src/FileMenu.tsx', import.meta.url), 'utf8'), elsewhere);
  for (const name of ['editCommands', 'viewCommands', 'windowCommands']) assert.doesNotMatch(commands(name), elsewhere);
});

test('Compare Environments lists every environment, including production', async () => {
  assert.match(main, /environments=\{Object\.keys\(project\.properties\)\} runnable=\{studioEnvironmentEnabled\}/);
  const dialog = await readFile(new URL('../src/EnvironmentCompareDialog.tsx', import.meta.url), 'utf8');
  assert.match(dialog, /name => !runnable\(name\)\)/);
  assert.doesNotMatch(commands('editCommands'), /Compare Environments/);
});

test('View has one Themes entry with a sub-menu, and Studio Commands still finds everything', () => {
  assert.match(main, /id === "view" && <StudioSubMenu label="Themes"/);
  assert.match(main, /\{ label: "Insights", commands: insightCommands \}/);
  assert.match(main, /\.\.\.themeCommands/);
});

test('Save is in the File menu only, and Ctrl+S and Studio Commands still save', async () => {
  assert.doesNotMatch(commands('editCommands'), /Save Changes|action: save\b/);
  assert.match(await readFile(new URL('../src/FileMenu.tsx', import.meta.url), 'utf8'), /Save Project<small>/);
  assert.match(main, /label: "Save Project"[^\n]*shortcut: "Ctrl\+S", action: save/);
});

test('Ctrl+S saves from a text field and never reaches the browser', () => {
  const start = main.indexOf('const projectFileShortcuts'), keys = main.slice(start, main.indexOf('window.addEventListener("keydown", projectFileShortcuts)', start));
  // Only the debug step keys stay out of text fields.
  assert.equal(keys.split('eventBelongsToEditableControl').length, 2);
  assert.match(keys, /dispatchEvent\(new FocusEvent\("focusout", \{ bubbles: true \}\)\)[\s\S]+saveLatest\(\)/);
  assert.match(keys, /viewport-modal-layer"\)\) \{[\s\S]{0,200}saveKey[^\n]+preventDefault/);
  // AltGr+S types a letter on some keyboards.
  assert.match(keys, /!event\.altKey && event\.key\.toLowerCase\(\) === "s"/);
});

test('clicking anywhere outside an open menu closes it, including its sub-menu', async () => {
  const source = await readFile(new URL('../src/StudioMenu.tsx', import.meta.url), 'utf8');
  assert.match(source, /document\.addEventListener\("pointerdown", outside, true\)/);
  assert.match(source, /popup\.current\?\.contains\(target\) \|\| trigger\.current\?\.contains\(target\) \|\| target\.closest\("\.studio-sub-menu"\)/);
  assert.match(source, /document\.removeEventListener\("pointerdown", outside, true\)/);
});

test('run and debug results are in the Run menu once, and not in Window', () => {
  for (const label of ['Execution & Debug', 'Execution History', 'Debug Trace & Metrics', 'Execution Analytics']) {
    assert.equal(commands('runCommands').split(`label: "${label}"`).length, 2, label);
    assert.ok(!commands('windowCommands').includes(label), label);
  }
});

test('the Run menu is grouped, with Continue and Stop near the top', () => {
  const run = commands('runCommands');
  const order = [...run.matchAll(/label: "([^"]+)"/g)].map(match => match[1]);
  assert.deepEqual(order.slice(0, 4), ['Run Task', 'Start Debugging', 'Continue', 'Stop Execution']);
  assert.deepEqual([...run.matchAll(/section: "([^"]+)"/g)].map(match => match[1]), ['RUN AND DEBUG', 'RESULTS', 'TEST AND VALIDATE']);
  assert.equal(new Set(order).size, order.length);
});

test('every theme declares whether it is light or dark', async () => {
  const css = await readFile(new URL('../src/themes.css', import.meta.url), 'utf8');
  assert.match(css, /:where\(body\) \{ color-scheme: dark; \}/);
  assert.doesNotMatch(css, /select\{color-scheme/);
});

test('File shows its commands in two columns, so a laptop screen shows them without scrolling', async () => {
  const fileMenu = (await readFile(new URL('../src/FileMenu.tsx', import.meta.url), 'utf8')).replace(/\r\n/g, '\n');
  const [, first, second] = fileMenu.split('<div className="menu-column">');
  assert.match(first, /<b>PROJECT<\/b>[\s\S]*Delete Project[\s\S]*Exit</);
  assert.match(second, /^\n\s*<b>INTEGRATION LIBRARIES<\/b>[\s\S]*<b>WORKSPACE<\/b>/);
  assert.match(await readFile(new URL('../src/studio-ribbon.css', import.meta.url), 'utf8'), /:has\(> \.menu-column\) \{\s*display: grid;\s*grid-template-columns: repeat\(auto-fit, minmax\(230px, 1fr\)\)/);
});

test('long menus are split in two, at a section heading near the middle', async () => {
  const ts = (await import('typescript')).default;
  const code = ts.transpileModule(await readFile(new URL('../src/menuColumns.ts', import.meta.url), 'utf8'), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  const { menuColumns } = await import(`data:text/javascript;base64,${Buffer.from(code).toString('base64')}`);
  const list = (size, sections = []) => Array.from({ length: size }, (_, index) => ({ label: String(index), section: sections.includes(index) ? 'S' : undefined }));
  const sizes = commands => menuColumns(commands).map(column => column.length);
  assert.deepEqual(sizes(list(10)), [10]);
  assert.deepEqual(sizes(list(19, [0, 9, 13])), [9, 10], 'Run: split where Results starts');
  assert.deepEqual(sizes(list(27)), [14, 13], 'Tools: no headings');
  assert.deepEqual(sizes(list(20, [0, 2])), [10, 10], 'a heading far from the middle is ignored');
  assert.deepEqual(menuColumns(list(19, [0, 9])).flat().map(item => item.label), list(19).map(item => item.label), 'nothing lost or reordered');
  assert.match(main, /<MenuCommands commands=\{commands\} dismiss=/);
});

test('every Edit and Insights item has its own icon', () => {
  const icons = ['editCommands', 'insightCommands'].flatMap(name => [...commands(name).matchAll(/icon: (\w+)/g)].map(match => match[1]));
  assert.equal(icons.length, 21);
  assert.equal(new Set(icons).size, icons.length, icons.join(', '));
});
