import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import { createServer } from 'vite';
const vite = await createServer({ server: { middlewareMode: true }, appType: 'custom', logLevel: 'silent' });
const helpers = Object.assign({}, ...await Promise.all(['canvasWires.ts', 'taskCalls.ts', 'httpRoutes.ts', 'idocParser.ts'].map(name => vite.ssrLoadModule(`/src/${name}`))));
test.after(() => vite.close());

const source=await readFile(new URL('../src/ActivityEditor.tsx',import.meta.url),'utf8');
const ast=ts.createSourceFile('editor.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const validation=await readFile(new URL('../src/mappingValidation.ts',import.meta.url),'utf8');
const {validateMapping,markOpenPaths,openPathsOf}=await import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(validation,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText).toString('base64')}`);
const repeatBindings=await readFile(new URL('../src/mapperLoopMappings.ts',import.meta.url),'utf8');
const {activeDataComposeRules,dataComposeRuleList,activityMappingRules}=await import(`data:text/javascript;base64,${Buffer.from(ts.transpileModule(repeatBindings,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText).toString('base64')}`);
const names=['activityMappingIssues','activityInputMappingTypes','mapperSchemaFields'];
const code=ts.transpileModule(ast.statements.filter(s=>names.includes(s.name?.text)).map(s=>s.getText(ast).replace('export ','')).join('\n'),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
const context=vm.createContext({validateMapping,activeDataComposeRules,dataComposeRuleList,activityMappingRules,isMapperActivity:type=>type==='mapper',transformSchemaFields:config=>config.fields,
  runtimeMappableInputs:(node,contract)=>contract.input,resolvedActivityContract:node=>({input:node.fields||[]}),dataTreeRows:fields=>fields,
  mappingCompletionPaths:()=>['input','last'],upstreamActivitySources:()=>[]});
vm.runInContext(code,context);

test('packaging checks Mapper literals and conditional branches against schema types',()=>{
  const node={type:'mapper',config:{fields:[{path:'name',type:'string'},{path:'amount',type:'number'}],mappings:[
    {target:'name',source:'bare',targetType:'number'}, {target:'amount',source:'"123"'},
    {target:'name',operator:'choose',whens:[{condition:'true',source:'bad'}],otherwise:'"good"'}]}};
  assert.equal(context.activityMappingIssues(node,{},[],[],[]).length,3);
  node.config.mappings=[{target:'name',constant:'good'},{target:'amount',source:'123'}];
  assert.equal(context.activityMappingIssues(node,{},[],[],[]).length,0);
  node.config.mappings.push({target:'name',source:'unapproved',enabled:true,pending:true});
  assert.equal(context.activityMappingIssues(node,{},[],[],[]).length,0);
});

test('all-activity Input mappings use current schema types, not stale stored metadata',()=>{
  const node={type:'end',fields:[{path:'result.name',type:'string'},{path:'result.count',type:'integer'}],config:{inputMappingTypes:{'result.name':'number'},inputMappings:{'result.name':'bare','result.count':'"123"'}}};
  assert.equal(context.activityInputMappingTypes(node,{},[],[],[])['result.name'],'string');
  assert.equal(context.activityMappingIssues(node,{},[],[],[]).length,2);
  node.config.inputMappings={'result.name':"'correct'",'result.count':123};
  assert.equal(context.activityMappingIssues(node,{},[],[],[]).length,0);
});

test('Python package validation checks a subtask only in profiles that can call it',async()=>{
  const source=await readFile(new URL('../src/main.tsx',import.meta.url),'utf8');
  const ast=ts.createSourceFile('studio.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
  const declaration=ast.statements.find(statement=>statement.declarationList?.declarations.some(
    item=>item.name.getText(ast)==='validateProjectDefinition'));
  const validate=ts.transpileModule(declaration.getText(ast),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText;
  const names=await readFile(new URL('../src/studioObjectName.ts',import.meta.url),'utf8');
  const {studioEnvironmentEnabled}=await import('data:text/javascript;base64,'+Buffer.from(
    ts.transpileModule(names,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText).toString('base64'));
  assert.equal(studioEnvironmentEnabled('PROD'),false);
  assert.equal(studioEnvironmentEnabled('production'),false);
  for(const name of ['PRD','prod-eu','Production EU','eu_prod2']) assert.equal(studioEnvironmentEnabled(name),false,name);
  for(const name of ['pre','pre-prod','non_prod','product-test','local']) assert.equal(studioEnvironmentEnabled(name),true,name);
  const definition=vm.runInNewContext(validate+'\nvalidateProjectDefinition',{
    ...helpers, fillProperties:value=>value, studioEnvironmentEnabled,
    validateTaskDefinition:(_project,task,environment)=>task.id==='database-task'&&!['qa',undefined].includes(environment)
      ? [{id:'missing-connection',severity:'error',message:'Database connection is missing'}] : [],
    declaredProperties:()=>new Set(),
    propertyReferences:([configs])=>(configs || []).flatMap(config=>config?.keys || []),
    workspaceNameConflict:()=>undefined,
    packagePath:()=> 'Default',
  });
  const project={
    name:'Orders',packaging:{artifact_name:'orders',version:'1.0.0'},resources:[],schemas:[],
    tasks:[{id:'starter',activities:[],transitions:[]},{id:'database-task',activities:[{type:'jdbc',config:{keys:['database']}}],transitions:[]}],
    properties:{local:[],qa:[{key:'database'}],broken:[]},
  };
  const scope={includedTaskIds:['starter','database-task'],environments:['local','qa','broken'],
    taskIdsByEnvironment:{local:['starter'],qa:['starter','database-task'],broken:['starter','database-task']}};
  const issues=definition(project,scope);
  assert.deepEqual(Array.from(issues,item=>item.id),['broken:missing-connection','mapping-broken-database']);
});

test('schemaless Parse JSON returns the document itself to downstream mappings', () => {
  const declaration = ast.statements.find(s => s.name?.text === 'mappingCompletionPaths');
  const compiled = ts.transpileModule(declaration.getText(ast).replace('export ', ''), {
    compilerOptions: {target: ts.ScriptTarget.ES2022}
  }).outputText;
  const pathsFor = vm.runInNewContext(compiled + '\nmappingCompletionPaths', {
    completionPathCache: new WeakMap(),
    dataTreeRows: fields => fields.map(field => ({path: field.key})),
    activityReferenceName: name => name, markOpenPaths, openPathsOf,
  });
  const source = {activity: {type: 'json', id: 'parse', name: 'Parse-JSON', config: {operation: 'parse'}},
    distance: 1, fields: [{key: 'value', type: 'json'}]};
  const dynamic = pathsFor([source]);
  assert.equal(validateMapping('string(coalesce(${Parse-JSON.transactionId}, uuid()))', 'string', dynamic), '');
  assert.equal(validateMapping('${last.orders[0].id}', 'string', dynamic), '');
  assert.match(validateMapping('${Other.id}', 'string', dynamic), /Unknown mapping source/);
  const bound = pathsFor([{...source, fields: [...source.fields, {key: 'orders.id', type: 'string'}]}]);
  assert.equal(validateMapping('${Parse-JSON.orders[0].id}', 'string', bound), '');
  assert.match(validateMapping('${Parse-JSON.orders[0].typo}', 'string', bound), /Source field not found/);
  const declared = pathsFor([{...source, activity: {...source.activity, config: {operation: 'parse', schemaId: 's'}}}]);
  assert.match(validateMapping('${Parse-JSON.typo}', 'string', declared), /Source field not found/);
  // A Start without an interface returns whatever the caller sends; with one, only its fields.
  const start = {activity: {type: 'start', id: 'Start', name: 'Start', config: {}}, distance: 1, fields: [{key: 'payload', type: 'object'}], inputFields: []};
  for (const name of ['Start.id', 'last.id', 'input.id', 'activities.Start.output.id'])
    assert.equal(validateMapping('${' + name + '}', 'string', pathsFor([start])), '', name);
  const described = [{key: 'id', type: 'string'}, {key: 'name', type: 'string'}];
  assert.match(validateMapping('${Start.typo}', 'string', pathsFor([{...start, fields: described, inputFields: described}])), /Source field not found/);
});
