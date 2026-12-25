import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const scriptUrl = source => 'data:text/javascript;base64,' + Buffer.from(
  ts.transpileModule(source, {compilerOptions: {module: ts.ModuleKind.ESNext}}).outputText,
).toString('base64');
const names = scriptUrl(await readFile(new URL('../src/studioObjectName.ts', import.meta.url), 'utf8'));
const mapperRules = scriptUrl(await readFile(new URL('../src/mapperLoopMappings.ts', import.meta.url), 'utf8'));
const lookups = scriptUrl(await readFile(new URL('../src/lookupReferences.ts', import.meta.url), 'utf8'));
const sharedVariables = scriptUrl(await readFile(new URL('../src/sharedVariableResources.ts', import.meta.url), 'utf8'));
const refactor = scriptUrl(await readFile(new URL('../src/studioRefactor.ts', import.meta.url), 'utf8'));
const source = await readFile(new URL('../src/projectSearch.ts', import.meta.url), 'utf8');
const {projectSearchIndex, searchProject, projectReferences} = await import(scriptUrl(source
  .replace('"./studioObjectName"', JSON.stringify(names))
  .replace('"./studioRefactor"', JSON.stringify(refactor))
  .replace('"./lookupReferences"', JSON.stringify(lookups))
  .replace('"./sharedVariableResources"', JSON.stringify(sharedVariables))
  .replace('"./mapperLoopMappings"', JSON.stringify(mapperRules))));

const fixture = {
  active_environment: 'local',
  tasks: [
    {id:'main', name:'Orders', kind:'starter', package_path:'Inbound', activities:[
      {id:'publish', name:'Publish Order', type:'kafka', config:{operation:'publish', resourceId:'bus', inputMappings:{topic:'${properties.orders.topic}'}}},
      {id:'call', name:'Dispatch', type:'call_task', config:{taskId:'Fulfillment/Validate', dynamicTaskId:'${properties.route.task}'}},
      {id:'parse', name:'Parse CSV', type:'flat', config:{operation:'parse', dataFormatId:'format'}},
    ], groups:[{name:'Transaction',config:{resourceId:'database'}}], transitions:[{id:'filter',source:'publish',condition:'${properties.orders.topic}'}]},
    {id:'validate',name:'Validate',kind:'subtask',package_path:'Fulfillment',activities:[]},
    {id:'alternate',name:'Alternate',kind:'subtask',activities:[]},
    {id:'sealed',name:'Shared API',kind:'subtask',library_origin:{alias:'ops',public:true},activities:[{id:'internal',name:'Hidden Implementation',type:'kafka',config:{resourceId:'bus'}}]},
    {id:'private',name:'Private Asset',kind:'subtask',library_origin:{alias:'ops',public:false},activities:[]},
  ],
  resources:[{id:'bus',name:'Order Broker',type:'kafka',config:{password:'hidden-password'}},{id:'database',name:'Orders DB',type:'jdbc'}],
  schemas:[{id:'format',name:'Records.json',content:'{"dataFormat":{"schemaId":"document"}}'},{id:'document',name:'Order.xsd'}],
  properties:{local:[{key:'orders.topic',value:'unpublished-value'},{key:'route.task',value:'alternate'}],qa:[{key:'route.task',value:'validate'}]},
};

test('project search filters by metadata without indexing protected internals or property values', () => {
  const index = projectSearchIndex(fixture,{tasks:['Inbound','Fulfillment']});
  assert.deepEqual(searchProject(index,'inbound kafka','Activity').map(row=>row.name),['Publish Order']);
  assert.deepEqual(searchProject(index,'inbound','Folder').map(row=>row.name),['Inbound']);
  assert.equal(searchProject(index,'shared api','Task')[0].location.kind,'library');
  for (const query of ['hidden implementation','private asset','hidden-password','unpublished-value']) {
    assert.deepEqual(searchProject(index,query,''),[]);
  }
});

test('find references resolves calls by qualified name and indicates property-driven environments', () => {
  const validate = projectReferences(fixture,{kind:'task',id:'validate'});
  assert.deepEqual(validate.map(row=>row.name),['Dispatch']);
  assert.match(validate[0].detail,/taskId.*dynamicTaskId \(qa\)/);
  const alternate = projectReferences(fixture,{kind:'task',id:'alternate'});
  assert.match(alternate[0].detail,/dynamicTaskId \(local\)/);
});

test('find references includes configured groups, Data Formats and property expressions', () => {
  const db = projectReferences(fixture,{kind:'resource',id:'database'});
  assert.equal(db[0].kind,'Loop');
  assert.deepEqual(projectReferences(fixture,{kind:'resource',id:'bus'}).map(row=>row.name),['Publish Order']);
  assert.deepEqual(projectReferences(fixture,{kind:'schema',id:'format'}).map(row=>row.name),['Parse CSV']);
  assert.deepEqual(projectReferences(fixture,{kind:'schema',id:'document'}).map(row=>row.name),['Records.json']);
  assert.deepEqual(projectReferences(fixture,{kind:'property',id:'orders.topic'}).map(row=>row.name),['Publish Order','Transition condition']);
});

test('activity output references open exact Input fields, group configuration, and transitions', () => {
  const project = structuredClone(fixture);
  const task = project.tasks[0];
  task.activities.push({id:'map',name:'Map Output',type:'mapper',config:{mappings:[
    {target:'result.id',source:'${Publish-Order.records[2].id}',occurrenceId:'dup'},
    {target:'result.disabled',source:'${Publish-Order.records[1].id}',enabled:false},
    {target:'result.literal',constant:'${Publish-Order.records[1].id}'},
  ]}});
  task.activities.push({id:'end',name:'End',type:'end',config:{
    inputMappings:{'body.id':'${activities.publish.output.id}', '$occurrences':[
      {target:'body.lines.id',source:'${Publish-Order.id}', occurrenceId:'line-copy'},
    ]},
    message:'Order ${publish.id}',
  }});
  task.groups.push({id:'gate', name:'Order gate', config:{condition:'${Publish-Order.ok} = true'}});
  task.transitions.push({id:'after',source:'publish',target:'map',condition:'${publish.ok} = true'});
  task.transitions.push({id:'literal',source:'map',target:'end',condition:'"${Publish-Order.ok}" = "true"'});
  const index = projectSearchIndex(project,{});
  const target = index.find(row => row.kind === 'Activity' && row.name === 'Publish Order').target;
  assert.deepEqual(target,{kind:'activity',taskId:'main',id:'publish'});
  const results = projectReferences(project,target);
  assert.deepEqual(results.map(row=>row.location), [
    {kind:'inputMapping',taskId:'main',activityId:'map',field:{path:'result.id',occurrenceId:'dup'}},
    {kind:'inputMapping',taskId:'main',activityId:'end',field:{path:'body.id',occurrenceId:undefined}},
    {kind:'inputMapping',taskId:'main',activityId:'end',field:{path:'body.lines.id',occurrenceId:'line-copy'}},
    {kind:'task',id:'main',activityId:'end'},
    {kind:'group',taskId:'main',id:'gate'},
    {kind:'transition',taskId:'main',id:'after'},
  ]);
  assert.equal(new Set(results.map(row=>row.key)).size,results.length);
});

test('activity output references distinguish task-local IDs, similar names, and other namespaces', () => {
  const project = structuredClone(fixture);
  project.tasks[0].activities.push({id:'local',name:'Local',type:'end',config:{inputMappings:{
    alias:'${Publish-Order-2.id}', property:'${properties.publish.id}', metadata:'${activities.publish.timing}',
  }}});
  project.tasks[1].activities.push({id:'publish',name:'Publish Order',type:'kafka',config:{}},
    {id:'end',name:'End',type:'end',config:{inputMappings:{body:'${publish.id}'}}});
  // Every path below activities.<name> belongs to the activity; the other two only look like it.
  assert.deepEqual(projectReferences(project,{kind:'activity',taskId:'main',id:'publish'}).map(row=>row.location.field?.path),['metadata']);
  assert.deepEqual(projectReferences(project,{kind:'activity',taskId:'validate',id:'publish'}).map(row=>row.name),['End']);
});
