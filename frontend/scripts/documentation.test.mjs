import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import vm from 'node:vm';
import ts from 'typescript';
const base = new URL('../public/help/', import.meta.url);
const read = name => fs.readFileSync(new URL(name, base), 'utf8');
const model = JSON.parse(read('documentation-data.json'));
test('all topics have unique, linkable IDs and populated sections', () => {
 assert.equal(new Set(model.pages.map(p => p.id)).size, model.pages.length);
 assert.equal(model.counts.pages, model.pages.length);
 for (const p of model.pages) {
  assert.match(p.id, /^[a-z0-9-]+$/);
  assert.ok(p.title && p.category && p.sections.length);
  for (const s of p.sections) assert.ok(s.title && s.blocks.length);
 }
});
test('every activity has all six reference tabs', () => {
 const activities = model.pages.filter(p => p.id.startsWith('activity-'));
 assert.equal(activities.length, model.counts.activities);
 for (const p of activities) {
  const tabs = p.sections.map(s => s.title);
  const circuitBreaker = tabs.indexOf('Activity circuit breaker');
  if (circuitBreaker !== -1) {
   assert.equal(tabs[circuitBreaker - 1], 'Advanced', p.id);
   tabs.splice(circuitBreaker, 1);
  }
  assert.deepEqual(tabs, ['Overview','Configuration','Input','Output','Advanced','Errors'], p.id);
 }
});

test('every activity bundles its Studio icon for web and PDF documentation', () => {
 for (const page of model.pages.filter(p=>p.id.startsWith('activity-'))) {
  assert.match(page.icon, /^activity-icons\/[a-zA-Z0-9_.-]+$/);
  assert.match(page.iconPdf, /^activity-icons\/[a-zA-Z0-9_.-]+$/);
  assert.ok(fs.statSync(new URL(page.icon,base)).size>0,page.id);
  assert.ok(fs.statSync(new URL(page.iconPdf,base)).size>0,page.id);
 }
});

test('field reference tables contain authored guidance rather than missing-help notices', () => {
 assert.doesNotMatch(JSON.stringify(model), /No additional field description is supplied|Requiredness can also depend/i);
 for (const page of model.pages.filter(p=>p.id.startsWith('activity-')||p.id.startsWith('connection-'))) {
  for (const section of page.sections) for (const block of section.blocks.filter(b=>b.kind==='table'&&b.columns.at(-1)==='Details')) {
   for (const row of block.rows) {
    assert.ok(row[2].trim(),`${page.id}: ${row[0]}`);
    assert.doesNotMatch(row[2], /^See the .*procedure/,`${page.id}: ${row[0]}`);
   }
  }
 }
});

test('DataCompose Configuration documents its custom schema and policy controls', () => {
 const mapper=model.pages.find(p=>p.type==='mapper');
 assert.equal(mapper.title,'DataCompose');
 assert.equal(mapper.id,'activity-mapper-map');
 const rows=mapper.sections.find(s=>s.title==='Configuration').blocks.find(b=>b.kind==='table').rows;
 for (const key of ['targetSchemaId','targetSchemaText','nullPolicy','typeCoercion','onMappingError','maxOutputSizeKb','validateOutput','trimStrings','removeEmptyStructures','copyNil']) {
  assert.ok(rows.some(row=>row[0].endsWith(`\n${key}`)),key);
 }
});
test('DataCompose documents its XSD XML output as a single activity', () => {
 assert.ok(!model.pages.some(page => page.type === 'native_map'));
 const compose = model.pages.find(page => page.type === 'mapper');
 assert.equal(compose?.title, 'DataCompose');
 const rows = compose.sections.find(section => section.title === 'Configuration').blocks.find(block => block.kind === 'table').rows;
 assert.ok(rows.some(row => row[0].endsWith('\nnativeXmlOutput')));
 assert.ok(rows.some(row => row[0].endsWith('\ntargetSchemaId')));
});

test('Studio Help includes the automated testing, streaming and recovery walkthroughs', () => {
 for (const title of ['MYPYUnit automated flow testing', 'Transformation libraries, outputs, streaming and contracts', 'Rolling deployment and worker recovery']) {
  assert.ok(model.pages.some(page => page.title === title), title);
 }
});
test('installed sample, tool and MYPYUnit catalogs are fully represented in Studio Help', async () => {
 const catalog = JSON.parse(fs.readFileSync(new URL('../public/samples/catalog.json', import.meta.url), 'utf8'));
 const page = id => model.pages.find(topic => topic.id === id);
 const projectRows = page('project-sample-catalog').sections.flatMap(section =>
  section.blocks.flatMap(block => block.rows ?? []));
 assert.equal(projectRows.length, catalog.length);
 for (const sample of catalog) {
  const row = projectRows.find(row => row[0].split('\n')[0] === sample.name);
  assert.ok(row, sample.name);
  const project = JSON.parse(fs.readFileSync(new URL(`../public${sample.file}`, import.meta.url), 'utf8'));
  assert.equal(row[2].split('\n').length, project.tasks.length, sample.name);
  for (const task of project.tasks) {
   assert.ok(row[2].split('\n').some(text => text.startsWith(task.name + ' (')), task.name);
   const activities = new Set(task.activities.map(activity => activity.id));
   for (const transition of task.transitions) {
    assert.ok(activities.has(transition.source) && activities.has(transition.target), `${sample.name} / ${task.name}: ${transition.source} → ${transition.target}`);
   }
  }
 }
 const load = file => {
  const source = fs.readFileSync(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const {outputText} = ts.transpileModule(source, {compilerOptions:{module:ts.ModuleKind.ESNext}});
  return import('data:text/javascript,' + encodeURIComponent(outputText));
 };
 const {toolSamples} = await load('toolSamples.ts');
 const toolSections = page('tool-sample-catalog').sections.slice(1);
 assert.equal(toolSections.length, toolSamples.length);
 for (const tool of toolSamples) {
  const section = toolSections.find(section => section.title === tool.name);
  assert.ok(section?.blocks.some(block => block.kind === 'code' && block.text === tool.input), tool.name);
  assert.ok(section?.blocks.some(block => block.text.endsWith(tool.expected)), tool.name);
 }
 const {mypyUnitSampleCards} = await load('mypyUnitSampleCards.ts');
 const caseRows = page('mypyunit-sample-catalog').sections.find(section => section.title === 'Workbench cards').blocks[0].rows;
 assert.deepEqual(caseRows.map(row => row[0]), mypyUnitSampleCards.map(card => card.title));
 for (const [index, card] of mypyUnitSampleCards.entries()) {
  for (const name of card.cases) assert.ok(caseRows[index][1].includes(name + ' ('), name);
 }
});
test('function, connection and group coverage matches generated counts', () => {
 for (const [prefix,key] of [['group-','groups'],['function-','functions'],['connection-','connections']]) {
  assert.equal(model.pages.filter(p=>p.id.startsWith(prefix)).length,model.counts[key]);
 }
 const picker=fs.readFileSync(new URL('../src/ActivityPicker.tsx',import.meta.url),'utf8');
 const groupSource=picker.slice(picker.indexOf('const groupEntries'),picker.indexOf('].map'));
 for(const match of groupSource.matchAll(/\["[^"]+", "([^"]+)"\]/g)) {
  assert.ok(model.pages.some(p=>p.id===`group-${match[1].replaceAll('_','-')}`));
 }
});
test('offline data script and JSON contain identical documentation', () => {
 const context={window:{}};vm.runInNewContext(read('documentation-data.js'), context);
 assert.equal(JSON.stringify(context.window.MINA_DOCUMENTATION),JSON.stringify(model));
 assert.equal(fs.readFileSync(new URL('MINA-Documentation.pdf',base)).subarray(0,5).toString(),'%PDF-');
});
test('Kafka, EMS and SAP each have activity-specific operational documentation', () => {
 const covered=model.pages.filter(p=>['kafka','ems','sap'].includes(p.type));
 assert.equal(covered.length,22);
 for(const p of covered){
  assert.equal(p.detailLevel,'operational',p.id);
  assert.ok(p.sections.find(s=>s.title==='Input').blocks.some(b=>b.kind==='code'),p.id);
  assert.ok(p.sections.find(s=>s.title==='Output').blocks.some(b=>b.kind==='code'),p.id);
  assert.ok(p.sections.find(s=>s.title==='Errors').blocks.some(b=>b.text==='Acceptance test'),p.id);
  assert.ok(p.sections.find(s=>s.title==='Advanced').blocks.some(b=>b.text==='Implemented behavior and limitations'),p.id);
  assert.doesNotMatch(JSON.stringify(p),/No additional field description is supplied/);
 }
});
test('viewer assets are bundled and text is not injected as HTML', () => {
 for(const name of ['documentation.css','documentation.js','documentation-data.js','MINA-Documentation.pdf']) assert.ok(fs.existsSync(new URL(name,base)));
 assert.doesNotMatch(read('documentation.js'), /\.innerHTML\s*=|\beval\(/);
 assert.match(read('documentation.js'), /textContent/);
});
test('developer source map covers every activity and group with verified locations', () => {
 for(const p of model.pages.filter(p=>p.type||p.id.startsWith('group-'))){
  const guide=model.pages.find(d=>d.id===`developer-${p.id}`);
  assert.ok(guide?.developer,p.id);
  assert.ok(guide.sourceRefs.length>0,p.id);
 }
 for(const page of model.pages.filter(p=>p.developer)) for(const ref of page.sourceRefs||[]){
  const source=fs.readFileSync(new URL(`../../${ref.file}`,import.meta.url),'utf8');
  assert.ok(ref.line>0);
  if(ref.symbol!=='(module)') assert.ok(source.split(/\r?\n/)[ref.line-1].includes(ref.symbol),`${ref.file}:${ref.line}`);
 }
 for(const key of ['tasks','run','debug','mapping','functions','drag-drop','groups','export','logging','function-index']) assert.ok(model.pages.some(p=>p.id===`developer-${key}`));
});
test('separate developer PDF model contains only developer topics', () => {
 const dev=JSON.parse(read('developer-data.json'));
 assert.equal(dev.manual,'developer');
 assert.ok(dev.pages.length>100);
 assert.ok(dev.pages.every(p=>p.developer));
 assert.equal(fs.readFileSync(new URL('MINA-Developer-Guide.pdf',base)).subarray(0,5).toString(),'%PDF-');
});

test('Studio guides document Sub Task properties and every activity has an example', () => {
 const page = id => { const found = model.pages.find(item => item.id === id); assert.ok(found, id); return found; };
 const words = (id, tab) => JSON.stringify(tab ? page(id).sections.find(item => item.title === tab) : page(id));
 for (const [id, tab] of [['tasks', 'Sub Task properties'], ['activity-start-start', 'Configuration'], ['activity-start-start', 'Output'], ['activity-call-task-call', 'Input']]) {
  assert.match(words(id, tab), /propert/i, `${id} ${tab}`);
 }
 assert.match(words('tasks'), /context\.properties\.orderId/);
 assert.match(words('mapping'), /context\.properties\./);
 for (const id of ['workspace', 'ai-development', 'studio-commands', 'studio-themes', 'xpath-1-0-functions', 'xpath-2-0-functions']) page(id);
 for (const activity of model.pages.filter(item => item.type)) {
  const text = JSON.stringify(activity);
  assert.doesNotMatch(text, /Configuration setting|\([a-z]+: any\) =>/, activity.id);
  // Rethrow has no settings to show; its example is a sentence.
  if (activity.detailLevel !== 'operational' && activity.type !== 'rethrow') assert.match(text, /"text":"Example"/, activity.id);
 }
});
