import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';
const source=await readFile(new URL('../src/mapperLoopMappings.ts',import.meta.url),'utf8');
const {activityMappingRules,activityMappingsFromRules,autoMapLoopChildren,emptyRepeatOccurrence,mapActivityRepeatingDrop,mapComplexSubtree,mapRepeatingDrop,remainingComplexFields,relativeLoopExpression,expandLoopExpression,removeRepeatOccurrence,removeMappingSubtree}=await import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(source,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText).toString('base64')}`);
const fields=[{path:'Record',type:'object[]',repeating:true},{path:'Record.Name',type:'string'},{path:'Record.Address',type:'object'},{path:'Record.Address.City',type:'string'},{path:'Record.Marks',type:'number'}];
const sources=[{activity:{id:'s',type:'start',name:'Read'},reference:'Read',distance:1,fields:[{key:'rows.name'},{key:'rows.address.city'},{key:'rows.MARKS'}]}];

test('reconstructed input rules retain grouping, conditions, drafts and explicit fallbacks', () => {
  const rules = [
    {target:'groups',operator:'for-each-group',groupBy:'sku',source:'${input.rows}',enabled:false},
    {target:'optional',operator:'if',source:'"x"',condition:'false',pending:true},
    {target:'choice',operator:'choose',whens:[{condition:'false',source:'0'}],otherwise:null},
  ];
  const saved = activityMappingsFromRules(rules);
  for (const {target,operator,...settings} of rules) {
    assert.equal(saved[target].$rule,operator);
    for (const [key,value] of Object.entries(settings)) assert.deepEqual(saved[target][key],value);
  }
  assert.deepEqual(activityMappingsFromRules(activityMappingRules(saved)),saved);
});

test('constant fields keep their type when rebuilding and saving activity mappings', () => {
  for (const constant of [false, 0, null, '', '${input.id}', {items:[]}]) {
    const saved = JSON.parse(JSON.stringify(activityMappingsFromRules([{target:'value', constant}])));
    assert.deepEqual(saved.value, {$rule:'direct',constant});
    assert.deepEqual(activityMappingsFromRules(activityMappingRules(saved)), saved);
  }
});

test('retargeting a loop preserves sort and local variables in activity inputs', () => {
  const loopVariables = [{name:'normalized', expression:'upper-case(./name)'}];
  const settings = {sortBy:'./name', sortOrder:'descending', loopVariables};
  const input = activityMappingsFromRules([{target:'Record', operator:'for-each', source:'${input.rows}', ...settings}]);
  const retargeted = mapActivityRepeatingDrop(fields, input, 'Record', '${Read.rows}', sources, 'for-each');
  assert.equal(retargeted.Record.source, '${Read.rows}');
  assert.equal(retargeted.Record.sortBy, settings.sortBy);
  assert.equal(retargeted.Record.sortOrder, settings.sortOrder);
  assert.deepEqual(retargeted.Record.loopVariables, loopVariables);
});

test('complex drops map deeply nested siblings, preserve manual rules and report unmatched required fields', () => {
  const folder = Array.from({length:75}, (_, i) => 'part' + i).join('.');
  const manual = {target:'Target.manual',constant:'keep'};
  const blank = {target:'Target.blank',source:''};
  const target = [{path:`Target.${folder}.amount`,type:'number'}, {path:'Target.manual',type:'string'},
    {path:'Target.blank',type:'string'}, {path:'Target.ambiguous',type:'string'},
    {path:`Target.${folder}.missing`,type:'integer',required:true}, {path:'Target.conflict',type:'boolean'}];
  const result = mapComplexSubtree(target,[manual,blank],'Target','${input.Order}',[{prefix:'input',fields:[
    {key:`Order.${folder}.Amount`,type:'int'}, {key:'Order.blank',type:'string'}, {key:'Order.manual',type:'string'},
    {key:'Order.Ambiguous',type:'string'}, {key:'Order.AMBIGUOUS',type:'string'}, {key:'Order.conflict',type:'string'},
  ]}]);
  assert.equal(result.rules[0],manual);
  assert.equal(result.rules.length,3);
  assert.equal(result.rules.find(rule=>rule.target.endsWith('.amount')).source,`\${input.Order.${folder}.Amount}`);
  assert.equal(result.rules.find(rule=>rule.target==='Target.blank').source,'${input.Order.blank}');
  assert.deepEqual(new Set(result.report.unmatched.map(field=>field.path)), new Set([
    'Target.ambiguous',`Target.${folder}.missing`,'Target.conflict',
  ]));
  assert.equal(result.report.unmatched.find(field=>field.path.endsWith('.missing')).required,true);
});

test('complex drops create nested loops and keep incompatible cardinalities unmapped', () => {
  const fields = [
    {path:'Target.groups',type:'object',repeating:true}, {path:'Target.groups.groupId',type:'string'},
    {path:'Target.groups.items',type:'object',repeating:true}, {path:'Target.groups.items.id',type:'string'},
    {path:'Target.groups.items.notes',type:'string',repeating:true}, {path:'Target.groups.items.region',type:'string'},
  ];
  const upstream = [{prefix:'Read',fields:[
    {key:'source.groups',type:'array'}, {key:'source.groups.groupId',type:'string'},
    {key:'source.groups.items',type:'array'}, {key:'source.groups.items.id',type:'string'},
    {key:'source.groups.items.notes',type:'string[]'}, {key:'source.groups.items.region',type:'string[]'},
  ]}];
  const {rules,report} = mapComplexSubtree(fields,[],'Target','${Read.source}',upstream);
  const activity = activityMappingsFromRules(rules);
  assert.equal(activity['Target.groups'].$rule,'for-each');
  assert.equal(activity['Target.groups.items'].select,'${Read.source.groups.items}');
  assert.equal(activity['Target.groups.items.id'].source,'${Read.source.groups.items.id}');
  assert.equal(rules.find(rule=>rule.target.endsWith('.notes')).targetType,'string[]');
  assert.equal(report.mapped,3);
  assert.deepEqual(report.unmatched.map(field=>field.path),['Target.groups.items.region']);
  const materialized = {target:'Parent',source:'${input.Parent}'};
  const protectedDrop = mapComplexSubtree(fields.map(field=>({...field,path:'Parent.'+field.path})),[materialized],
    'Parent.Target','${Read.source}',upstream);
  assert.deepEqual(protectedDrop.rules,[materialized]);
  assert.equal(protectedDrop.report.blocked,true);
});

test('complex drops reserve exact matches and report case-only collisions', () => {
  const target = ['sku', 'SKU', 'Meta.zip', 'Meta.state'].map(path => ({path:'Order.'+path, type:'string'}));
  const sources = [{prefix:'input', fields:[{key:'Source.sku',type:'string'}]}];
  const {rules,report} = mapComplexSubtree(target,[],'Order','${input.Source}',sources);
  assert.deepEqual(rules.map(rule=>rule.target),['Order.sku']);
  assert.deepEqual(report.unmatched.map(field=>field.path),['Order.SKU','Order.Meta.zip','Order.Meta.state']);
  const wholeMeta = {target:'Order.Meta',source:'${input.meta}',operator:'copy-of'};
  assert.deepEqual(remainingComplexFields(report,[...rules,wholeMeta]).map(field=>field.path),['Order.SKU']);
  assert.equal(remainingComplexFields(report,[{...wholeMeta,occurrenceId:'duplicate'}]).length,3);
});

test('QNames retain their namespace when only one side has a local-name collision', () => {
  const target = [
    {path:'target.Q~urn%3Aa~detail',xmlName:'detail',xmlNamespace:'urn:a',type:'int'},
    {path:'target.Q~urn%3Ab~detail',xmlName:'detail',xmlNamespace:'urn:b',type:'string'},
  ];
  const sources = [{prefix:'input',fields:[{key:'source.detail',xmlName:'detail',xmlNamespace:'urn:b',type:'string'}]}];
  const {rules,report} = mapComplexSubtree(target,[],'target','${input.source}',sources);
  assert.deepEqual(rules.map(rule=>[rule.target,rule.source]),[[target[1].path,'${input.source.detail}']]);
  assert.deepEqual(report.unmatched,[target[0]]);
});

test('single-occurrence XSD alternatives need mutually exclusive source arms', () => {
  const target = ['email','postal'].map((name,arm) => ({path:'target.'+name,type:'string',xmlChoices:[{id:1,arm}]}));
  const source = ['email','postal'].map(name => ({key:'source.'+name,type:'string'}));
  const plan = (fields,rules=[]) => mapComplexSubtree(target,rules,'target','${input.source}',[{prefix:'input',fields}]);
  const conflicting = plan(source);
  assert.deepEqual(conflicting.rules,[]);
  assert.deepEqual(conflicting.report.unmatched,target);
  assert.equal(conflicting.report.choiceConflicts,true);
  const exclusive = plan(source.map((field,arm)=>({...field,xmlChoices:[{id:3,arm}]})));
  assert.equal(exclusive.report.mapped,2);
  assert.deepEqual(exclusive.report.unmatched,[]);
  const manual = {target:target[0].path,source:'"manual"'};
  const partial = plan(source,[manual]);
  assert.deepEqual(partial.rules,[manual]);
  assert.deepEqual(partial.report.unmatched,[target[1]]);
});

test('complex drops carry XML child order and translate matched sibling keys', () => {
  const target = [
    {path:'Target.row',type:'object[]',repeating:true},
    ...['note','tag','#xmlOrder'].map(key=>({path:'Target.row.'+key,type:'string[]',repeating:true})),
    {path:'Target.row.unmatched',type:'string'},
  ];
  const sources = [{prefix:'Start',fields:[
    {key:'Source.row',type:'object[]',repeating:true},
    ...['NOTE','tag','#xmlOrder','ignored'].map(key=>({key:'Source.row.'+key,type:'string[]',repeating:true})),
  ]}];
  const {rules,report} = mapComplexSubtree(target,[],'Target','${Start.Source}',sources);
  const order = activityMappingsFromRules(rules)['Target.row.#xmlOrder'];
  assert.deepEqual(order,{$rule:'direct',source:'${Start.Source.row.#xmlOrder}',autoGenerated:true,
    omitMissing:true,xmlOrderAliases:{NOTE:'note',tag:'tag'}});
  assert.equal(report.mapped,2);
  assert.deepEqual(report.unmatched.map(field=>field.path),['Target.row.unmatched']);

  const legacy = rules.filter(rule=>!rule.xmlOrderAliases);
  const refreshed = mapComplexSubtree(target,legacy,'Target','${Start.Source}',sources);
  assert.equal(refreshed.report.mapped,0);
  assert.equal(refreshed.report.orderBindings,1);
  assert.deepEqual(activityMappingsFromRules(refreshed.rules)['Target.row.#xmlOrder'],order);
});

test('changing a complex loop source rechecks types and retains independently mapped nested loops', () => {
  const target = [
    {path:'Order',type:'object[]',repeating:true}, {path:'Order.count',type:'int'},
    {path:'Order.lines',type:'object[]',repeating:true}, {path:'Order.lines.name',type:'string'},
    {path:'Order.flags',type:'string[]',repeating:true},
  ];
  const sources = [{prefix:'New', fields:[
    {key:'orders.count',type:'string'}, {key:'orders.flags',type:'string'},
    {key:'orders.lines',type:'object[]'}, {key:'orders.lines.name',type:'string'},
  ]}];
  const old = {target:'Order.count',source:'${Old.orders.count}',autoGenerated:true};
  const loop = {target:'Order.lines',operator:'for-each',select:'${New.other.lines}'};
  const name = {target:'Order.lines.name',source:'${New.other.lines.name}',autoGenerated:true};
  const result = autoMapLoopChildren(target,[old,loop,name],'Order','${New.orders}',sources);
  assert.deepEqual(result,[loop,name]);
});

test('loop-relative names expand only for real schema fields; plain string literals remain subject to quote validation',()=>{
  const paths=['activities.s.output.rows.name','Read.rows.name'];
  for(const scope of ['${activities.s.output.rows}','${Read.rows}']) {
    assert.equal(expandLoopExpression('name',scope,paths),scope.slice(0,-1)+'.name}');
    assert.equal(expandLoopExpression('sdfsf',scope,paths),'sdfsf');
    assert.equal(expandLoopExpression('123',scope,paths),'123');
    assert.equal(expandLoopExpression('"name"',scope,paths),'"name"');
  }
});

test('dragged collections map matching children without regard to case for every reference format',()=>{
  for(const expression of ['${Read.rows}','${activities.s.output.rows}','${input.rows}','${last.rows}']) {
    const rules=autoMapLoopChildren(fields,[{target:'Record',operator:'for-each',source:expression}],'Record',expression,sources);
    assert.deepEqual(rules.slice(1).map(r=>r.target),['Record.Name','Record.Address.City','Record.Marks']);
    assert.equal(rules[1].source,expression.slice(0,-1)+'.name}');
    assert.equal(rules[2].source,expression.slice(0,-1)+'.address.city}');
  }
});
test('automatic mapping preserves explicit mappings and keeps duplicate occurrences independent',()=>{
  const manual={target:'Record.Name',constant:'manual'};
  const other={target:'Record.Marks',constant:42,occurrenceId:'copy'};
  const rules=autoMapLoopChildren(fields,[manual,other],'Record','${Read.rows}',sources);
  assert.equal(rules.find(r=>r.target==='Record.Name'),manual);
  assert.equal(rules.find(r=>r.occurrenceId==='copy'),other);
  assert.equal(rules.find(r=>r.target==='Record.Marks'&&!r.occurrenceId).source,'${Read.rows.MARKS}');
});
test('ambiguous case matches are skipped and unmatched child fields stay unmapped',()=>{
  const rules=autoMapLoopChildren(fields,[],'Record','${Read.rows}',[{...sources[0],fields:[{key:'rows.name'},{key:'rows.NAME'}]}]);
  assert.deepEqual(rules,[]);
});
test('short paths are display-only and expand back to the correct collection scope',()=>{
  const scope='${Read.rows}';
  assert.equal(relativeLoopExpression('${Read.rows.address.city}',scope),'address.city');
  assert.equal(expandLoopExpression('address.city',scope),'${Read.rows.address.city}');
  assert.equal(expandLoopExpression('Q~urn%3Aa~detail.#text',scope),'${Read.rows.Q~urn%3Aa~detail.#text}');
  for(const value of ["'literal'",'123','true','upperCase(name)','${Other.name}','']) assert.equal(expandLoopExpression(value,scope),value);
  assert.equal(relativeLoopExpression('${Other.name}',scope),'${Other.name}');
});

test('changing a loop source refreshes generated children but retains manual values',()=>{
  const manual={target:'Record.Name',constant:'custom'};
  const first=autoMapLoopChildren(fields,[manual],'Record','${Read.rows}',sources);
  const newSources=[...sources,{activity:{id:'other',name:'Other'},reference:'Other',fields:[{key:'records.name'},{key:'records.Address.City'},{key:'records.marks'}]}];
  const updated=autoMapLoopChildren(fields,first,'Record','${Other.records}',newSources);
  assert.equal(updated.find(r=>r.target==='Record.Name'),manual);
  assert.equal(updated.find(r=>r.target==='Record.Marks').source,'${Other.records.marks}');
  assert.equal(updated.filter(r=>r.target==='Record.Marks').length,1);
});

test('Copy-Of replaces descendants in its occurrence but preserves the separate copy of the same collection',()=>{
  const rules = [{target:'Record.Name', source:'old'}, {target:'Record.Address.Lines', operator:'for-each', occurrenceId:'child',duplicateOf:'primary'},
    {target:'Record.Address.Lines.Value', occurrenceId:'child', source:'old'},
    {target:'Record',operator:'for-each',occurrenceId:'other',duplicateOf:'primary'}, {target:'Record.Name',occurrenceId:'other',source:'independent'}];
  const copied=mapRepeatingDrop(fields,rules,'Record','${Read.rows}',sources,'copy-of');
  assert.deepEqual(copied.slice(0,-1),rules.slice(-2));
  assert.equal(copied.at(-1).operator,'copy-of');
  assert.equal(copied.at(-1).source,'${Read.rows}');
});

test('SmartMap matches normalized paths within the dropped collection and skips ambiguous matches',()=>{
  const target=[...fields,{path:'Record.FirstName',type:'string'},{path:'Record.LastName',type:'string'}];
  const source=[{prefix:'coerced.orders',fields:[{key:'rows.name'},{key:'rows.first_name'},{key:'rows.last_name'},{key:'rows.last-name'}]}];
  const map = (mode) => mapRepeatingDrop(target,[],'Record','${coerced.orders.rows}',source,mode);
  assert.deepEqual(map('for-each').map(r=>r.target),['Record','Record.Name']);
  assert.deepEqual(map('smart-map').map(r=>r.target),['Record','Record.Name','Record.FirstName']);
  assert.equal(map('smart-map').at(-1).source,'${coerced.orders.rows.first_name}');
});

test('duplicating a copy or loop starts empty and replacing it keeps its identity and the primary bindings',()=>{
  const source = [...sources,{prefix:'coerced.other',fields:[{key:'rows.Name'}]}];
  for (const operator of ['copy-of','for-each']) {
    const primary = {target:'Record',operator,source:'${Read.rows}'};
    const originals = operator === 'for-each' ? [primary,{target:'Record.Name',source:'${Read.rows.name}'}] : [primary];
    const blank = emptyRepeatOccurrence('Record','object[]','second',undefined,primary);
    assert.equal(blank.source,'');
    assert.equal(blank.duplicateOf,'primary');
    const rules = [...originals, blank, emptyRepeatOccurrence('Record','object[]','third')];
    for (const mode of ['copy-of','for-each']) {
      const updated = mapRepeatingDrop(fields,rules,'Record','${coerced.other.rows}',source,mode,'second');
      assert.deepEqual(updated.slice(0,originals.length),originals);
      assert.equal(updated[originals.length].duplicateOf,'primary');
      assert.equal(updated[originals.length].source,'${coerced.other.rows}');
      assert.equal(updated.find(r=>r.target==='Record.Name' && r.occurrenceId==='second')?.source,
        mode === 'for-each' ? '${coerced.other.rows.Name}' : undefined);
      assert.deepEqual(removeRepeatOccurrence(updated,'second'),[...originals,rules.at(-1)]);
    }
  }
});

test('activity drop rules preserve unrelated mappings and replace fixed rows with dynamic bindings',()=>{
  const initial={status:'"ok"','Record.0.Name':'"old"'};
  const target=[...fields,{path:'Record.FirstName',type:'string'}];
  const upstream=[{prefix:'vars.orders',fields:[{key:'Name'},{key:'first_name'}]}];
  const map=(mode,mappings=initial,source='${vars.orders}')=>mapActivityRepeatingDrop(target,mappings,'Record',source,upstream,mode);
  const copied=map('copy-of');
  assert.deepEqual(copied,{status:'"ok"',Record:{$rule:'copy-of',source:'${vars.orders}'}});
  const loop=map('for-each',copied);
  assert.equal(loop['Record.Name'].source,'${vars.orders.Name}');
  assert.equal(loop['Record.FirstName'],undefined);
  const smart=map('smart-map',loop);
  assert.equal(smart['Record.FirstName'].source,'${vars.orders.first_name}');
  assert.equal(smart.Record.mapChildren,true);
  assert.equal(map('smart-map',smart,'')['Record.FirstName'],undefined);
});

test('activity duplicate scopes survive reload, remapping and deletion without touching the original',()=>{
  const original={Record:{$rule:'copy-of',source:'${input.first}'},'Record.0.Name':'"fixed"'};
  const blank=activityMappingsFromRules([...activityMappingRules(original),emptyRepeatOccurrence('Record','object[]','second')]);
  const loaded=JSON.parse(JSON.stringify(blank));
  assert.equal(loaded.$occurrences[0].source,'');
  const mapped=mapActivityRepeatingDrop(fields,loaded,'Record','${Read.rows}',sources,'for-each','second');
  assert.deepEqual(mapped.Record,original.Record);
  assert.equal(mapped['Record.0.Name'],original['Record.0.Name']);
  assert.equal(mapped.$occurrences.find(rule=>rule.target==='Record.Name').source,'${Read.rows.name}');
  assert.deepEqual(activityMappingsFromRules(removeRepeatOccurrence(activityMappingRules(mapped),'second')),original);
});


test('complex root deletion clears descendants and nested occurrences without requiring a root binding',()=>{
 const rules=[{target:'response.root.payloadMsg',source:'"hello"'},
  {target:'response.root.rows',operator:'for-each',occurrenceId:'nested',duplicateOf:'primary'},
  {target:'response.root.rows.value',occurrenceId:'nested',source:'value'},
  {target:'response.root.rows.children',occurrenceId:'deep',parentOccurrenceId:'nested',duplicateOf:'nested'},
  {target:'response.root.rows.children.value',occurrenceId:'deep',source:'child'},
  {target:'response.rootOther',source:'keep'}, {target:'headers.status',source:'200'}];
 assert.deepEqual(removeMappingSubtree(rules,'response.root'),rules.slice(-2));
 const inputs=activityMappingsFromRules(rules);
 assert.deepEqual(activityMappingsFromRules(removeMappingSubtree(activityMappingRules(inputs),'response.root')),
  {'response.rootOther':'keep','headers.status':'200'});
});

test('subtree deletion preserves separate sibling occurrences, and deleting a duplicate leaves the original intact',()=>{
 const rules=[{target:'Record',operator:'for-each',source:'original'},
  {target:'Record.Name',source:'original name'},
  {target:'Record',occurrenceId:'copy',duplicateOf:'primary',operator:'copy-of',source:'other'},
  {target:'Record.Name',occurrenceId:'copy',source:'other name'},
  {target:'Record.Lines',occurrenceId:'nested',parentOccurrenceId:'copy',duplicateOf:'copy'},
  {target:'Record.Lines.Value',occurrenceId:'nested',source:'line'}];
 assert.deepEqual(removeMappingSubtree(rules,'Record'),rules.slice(2));
 assert.deepEqual(removeMappingSubtree(rules,'Record','copy',true),rules.slice(0,2));
 assert.deepEqual(removeMappingSubtree(rules,'Record.Name','copy'),rules.filter((_,i)=>i!==3));
 assert.deepEqual(removeMappingSubtree(rules,'Record.NoMapping'),rules);
 assert.deepEqual(removeMappingSubtree([{target:'value',constant:0},{target:'other',constant:false}],'value'),[{target:'other',constant:false}]);
});

test('a loop field is shortened only when the short form reads back as the same field', () => {
  const scope = '${input.orders}', field = '${input.orders.orderId}';
  assert.equal(relativeLoopExpression(field, scope, ['input', 'input.orders', 'input.orders.orderId']), 'orderId');
  // A task without a declared input lists only "input"; the full reference stays.
  assert.equal(relativeLoopExpression(field, scope, ['input', 'last']), field);
  for (const paths of [['input'], ['input', 'input.orders.orderId']])
    assert.equal(expandLoopExpression(relativeLoopExpression(field, scope, paths), scope, paths), field);
});
