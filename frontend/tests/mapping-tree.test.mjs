import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const source = await readFile(new URL('../src/mappingTree.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { mappingTreeRows } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const fields = [
  {path:'Orders',name:'Orders',depth:0},
  {path:'Orders.Order',name:'Order',depth:1},
  {path:'Orders.Order.ProductName',name:'ProductName',depth:2},
  {path:'Orders.Order.Price',name:'Price',depth:2},
];
test('shared activity mappings wrap target and children under a For-Each', () => {
  const rows = mappingTreeRows(fields, {'Orders.Order':{$rule:'for-each',source:'${input.orders}'},'Orders.Order.Price':'${input.orders.price}'});
  assert.deepEqual(rows.map(row=>[row.kind,row.depth]),[['field',0],['loop',1],['field',2],['field',3],['field',3]]);
  assert.equal(rows[4].rule.source,'${input.orders.price}');
  assert.ok(rows[4].ancestors.includes(rows[1].key));
});
test('For-Each-Group places an editable Grouping row before the target', () => {
  const rows = mappingTreeRows(fields, [{target:'Orders.Order',operator:'for-each-group',source:'${input.orders}',groupBy:'ProductName'}]);
  assert.deepEqual(rows.slice(1,4).map(row=>row.kind),['loop','grouping','field']);
  assert.equal(rows[2].rule.groupBy,'ProductName');
});
test('leaf repeats expose an item-value row in their own loop and parent scope', () => {
  const nested = [...fields, {path:'Orders.Order.Tags',name:'Tags',depth:2,repeating:true}];
  const rows = mappingTreeRows(nested, [
    {target:'Orders.Order',operator:'for-each-group',source:'${input.orders}'},
    {target:'Orders.Order.Tags',operator:'for-each',source:'current-group()/tag',itemExpression:'position()'},
    {target:'Orders.Order.Tags',operator:'for-each',source:'current-group()/other',itemExpression:'.',
      occurrenceId:'copy',duplicateOf:'primary'},
  ]);
  const [original, copy] = rows.filter(row=>row.kind==='item');
  assert.equal(original.rule.itemExpression,'position()');
  assert.ok(original.ancestors.includes('primary:Orders.Order.Tags:loop'));
  assert.ok(original.ancestors.includes('primary:Orders.Order:loop'));
  assert.equal(copy.rule.itemExpression,'.');
  assert.ok(copy.ancestors.includes('copy:Orders.Order.Tags'));
  assert.ok(!copy.ancestors.includes('primary:Orders.Order.Tags:loop'));
});
test('duplicate occurrences contain independent, editable child trees', () => {
  const rows = mappingTreeRows(fields, [
    {target:'Orders.Order',operator:'for-each',source:'${input.first}'},
    {target:'Orders.Order.Price',source:'${input.first.price}'},
    {target:'Orders.Order',operator:'for-each',source:'${input.second}',occurrenceId:'second'},
    {target:'Orders.Order.Price',source:'${input.second.price}',occurrenceId:'second'},
  ]);
  const duplicate = rows.filter(row=>row.occurrenceId==='second');
  assert.deepEqual(duplicate.map(row=>row.kind),['field','field','field']);
  assert.equal(duplicate[2].rule.source,'${input.second.price}');
  assert.equal(duplicate[0].duplicateRoot,true);
  assert.equal(duplicate[0].depth,rows.find(row=>row.kind==='field' && row.field.path==='Orders.Order' && !row.occurrenceId).depth);
  assert.equal(duplicate[0].loopKey,undefined);
  assert.equal(new Set(rows.map(row=>row.key)).size,rows.length);
  assert.ok(!duplicate[2].ancestors.includes('primary:Orders.Order:loop'));
});

test('keeps a saved item expression editable after the schema gains child fields', () => {
  const rows = mappingTreeRows(fields, {'Orders.Order':{$rule:'for-each',source:'${input.orders}',itemExpression:'.'}});
  const item = rows.find(row=>row.kind==='item');
  assert.equal(item?.key,'primary:Orders.Order:item');
  assert.equal(item?.rule.itemExpression,'.');
  assert.ok(rows.some(row=>row.key==='primary:Orders.Order.Price'));
});

test('a custom child is only shown in the occurrence that defines it', () => {
  const rows = mappingTreeRows(fields, [
    {target:'Orders.Order', operator:'for-each', source:'${input.orders}'},
    {target:'Orders.Order', operator:'for-each', source:'${input.other}', occurrenceId:'copy', duplicateOf:'primary'},
    {target:'Orders.Order.Note', source:'current()/note', customChild:true, occurrenceId:'copy'},
  ]);
  assert.equal(rows.find(row => row.key === 'copy:Orders.Order.Note')?.rule.source, 'current()/note');
  assert.ok(!rows.some(row => row.key === 'primary:Orders.Order.Note'));
});

test('large schemas use indexed lookups rather than scanning every field for each row', () => {
  let pathReads = 0;
  const largeFields = [{path:'root',name:'root',depth:0}, ...Array.from({length:3000}, (_,i) => ({
    get path() { pathReads++; return `root.field${i}`; }, name:`field${i}`, depth:1,
  }))];
  const rows = mappingTreeRows(largeFields, []);
  assert.equal(rows.length,3001);
  assert.ok(pathReads < 3000 * 12, `Expected linear field access; observed ${pathReads} reads`);
});

test('an unmapped repeat can have an empty copy and nested copies stay in their parent occurrence', () => {
  const rows = mappingTreeRows(fields, [
    {target:'Orders.Order',operator:'for-each',source:'',occurrenceId:'outer',duplicateOf:'primary'},
    {target:'Orders.Order.Price',operator:'for-each',source:'',occurrenceId:'inner',duplicateOf:'outer',parentOccurrenceId:'outer'},
  ]);
  const outer = rows.find(row => row.duplicateRoot && row.occurrenceId === 'outer');
  const inner = rows.find(row => row.duplicateRoot && row.occurrenceId === 'inner');
  assert.ok(outer && inner);
  assert.ok(inner.ancestors.includes(outer.key));
  assert.equal(inner.rule.source, '');
});

test('Copy-Of hides its own children without hiding a sibling duplicate tree', () => {
  const rules = [
    {target:'Orders.Order',operator:'copy-of',source:'${input.first}'},
    {target:'Orders.Order',operator:'for-each',source:'',occurrenceId:'blank',duplicateOf:'primary'},
    {target:'Orders.Order',operator:'copy-of',source:'${input.third}',occurrenceId:'third',duplicateOf:'primary'},
  ];
  const rows = mappingTreeRows(fields,rules);
  assert.deepEqual(rows.filter(row=>row.duplicateRoot).map(row=>row.occurrenceId),['blank','third']);
  assert.deepEqual(rows.filter(row=>row.field.path.endsWith('.Price')).map(row=>[row.occurrenceId,row.rule]),[['blank',undefined]]);
});
