import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const source=await readFile(new URL('../src/ActivityEditor.tsx',import.meta.url),'utf8');
const ast=ts.createSourceFile('editor.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const compile=text=>ts.transpileModule(text,{compilerOptions:{jsx:ts.JsxEmit.React,target:ts.ScriptTarget.ES2022}}).outputText;
const compileScript=text=>ts.transpileModule(text,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText;
const schemaAssetSource = await readFile(new URL('../src/schemaAssets.ts', import.meta.url), 'utf8');
const schemaAssetJs = ts.transpileModule(schemaAssetSource, {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText;
const moduleUrl = script => `data:text/javascript;base64,${Buffer.from(script).toString('base64')}`;
const schemaAssetsUrl = moduleUrl(schemaAssetJs);
const schemaAssets = await import(schemaAssetsUrl);
function all(node) {return node && typeof node==='object' ? [node,...(node.children||[]).flatMap(all)] : [];}

test('mapping context checks accept native JSON schemas and absent contracts', () => {
  assert.equal(schemaAssets.isXsdSchema({type:'object', properties:{amount:{type:'number'}}}), false);
  assert.equal(schemaAssets.isXsdSchema(undefined), false);
  assert.equal(schemaAssets.isXsdSchema('  <xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>'), true);
});

test('Input sources use the innermost local declaration and expose a repeat index', () => {
  const names = new Set(['activityGroupVariables', 'mappingFocusPaths']);
  const context = vm.createContext({});
  vm.runInContext(compile(ast.statements.filter(node => names.has(node.name?.text))
    .map(node => node.getText(ast).replace(/^export /, '')).join('\n')), context);
  const groups = [
    {id:'repeat',name:'Repeat',type:'repeat',member_activity_ids:[]},
    {id:'outer',name:'Outer',type:'scope',parent_group_id:'repeat',member_activity_ids:[], config:{localVariables:[{name:'code'}]}},
    {id:'inner',name:'Inner',type:'scope',parent_group_id:'outer',member_activity_ids:['target'],config:{localVariables:[{name:'code'}]}},
  ];
  const variables = context.activityGroupVariables({id:'target'}, {groups});
  assert.equal(variables.find(variable => variable.name === 'code').scope, 'Inner');
  const row = {kind:'field', field:{path:'value'}, ancestors:[]};
  assert.deepEqual([...context.mappingFocusPaths(row,new Map(),variables)], ['position()']);
});

test('the shared mapping dialog applies sort, local variables, and named children', () => {
  const dialog = ast.statements.find(statement => statement.name?.text === 'MappingToolsDialog');
  const options = {path:'Rows.Row',label:'Row',childPaths:[],openChildren:true,existingChildren:[]};
  const cases = [
    {mode:'sort', state:{0:'./rank',1:'descending'}, expected:{sortBy:'./rank',sortOrder:'descending'}},
    {mode:'variables', state:{2:[{name:'label',expression:'upper-case(./name)'}]},
      expected:{loopVariables:[{name:'label',expression:'upper-case(./name)'}]}},
    {mode:'child', state:{4:'Label',5:'${vars.label}'}, expected:['Rows.Row.Label','${vars.label}',true]},
  ];
  for (const {mode,state,expected} of cases) {
    let hook = 0, saved;
    const context = vm.createContext({ModalLayer:'ModalLayer',MappingExpressionInput:'MappingExpressionInput',
      React:{createElement:(tag,props,...children) => ({tag,props,children})},
      useState(initial) {
        const index = hook++;
        const value = Object.hasOwn(state,index) ? state[index] : typeof initial === 'function' ? initial() : initial;
        return [value, () => {}];
      }});
    vm.runInContext(compile(dialog.getText(ast)), context);
    const view = context.MappingToolsDialog({mode,menu:options,rule:{},close:() => {},
      save:patch => saved=patch, addChild:(...args) => saved=args});
    all(view).find(node => node.tag === 'form').props.onSubmit({preventDefault() {}});
    assert.deepEqual(JSON.parse(JSON.stringify(saved)),expected,mode);
  }
});

test('DataCompose pipeline preserves structured arguments and quoted commas', async () => {
  const studio = ts.createSourceFile('mapper.tsx', await readFile(new URL('../src/MapperStudio.tsx', import.meta.url), 'utf8'),
    ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const names = new Set(['splitPipeline', 'parseArgument', 'parseFunctions', 'formatFunctions']);
  const functions = studio.statements.filter(node => ts.isFunctionDeclaration(node) && names.has(node.name?.text));
  const {parseFunctions, formatFunctions} = await import(moduleUrl(compileScript(functions.map(node => node.getText(studio)).join('\n') +
    '\nexport {parseFunctions, formatFunctions};')));
  const pipeline = parseFunctions('trim, replace("old,new","\\n"), aggregateRecords(["/region","/store"],[{"name":"total","op":"sum","path":"/amount"}])');
  assert.deepEqual(pipeline, ['trim', {name:'replace',args:['old,new','\n']},
    {name:'aggregateRecords',args:[['/region','/store'],[{name:'total',op:'sum',path:'/amount'}]]}]);
  assert.deepEqual(parseFunctions(formatFunctions(pipeline)), pipeline);
  assert.throws(() => parseFunctions('trim,'), /after each comma/);
  assert.throws(() => parseFunctions('enrich({"id":9007199254740993})'), /field expression/);
  const catalog = await import(moduleUrl(compileScript(await readFile(new URL('../src/mapper-functions.ts', import.meta.url), 'utf8'))));
  for (const item of catalog.mapperFunctionCatalog) assert.ok(parseFunctions(item.pipeline).length, item.name);
});

test('DataCompose keeps legacy mappings and distinguishes independent copy occurrences', async () => {
  const {activeDataComposeRules, dataComposeRuleList} = await import(moduleUrl(compileScript(
    await readFile(new URL('../src/mapperLoopMappings.ts', import.meta.url), 'utf8'))));
  assert.deepEqual(dataComposeRuleList({id:'${input.id}'}), [{target:'id',source:'${input.id}'}]);
  const copy = {target:'rows',operator:'for-each',source:'${input.other}',occurrenceId:'second',duplicateOf:'primary'};
  const child = {target:'rows.id',source:'${vars.current.id}',occurrenceId:'second'};
  assert.deepEqual(activeDataComposeRules([
    {target:'rows',operator:'for-each',enabled:false,source:'${input.rows}'},
    {target:'rows.id',source:'${input.secret}'},
    {target:'draft',pending:true,enabled:true},
    copy, child,
  ]), [copy, child]);
});

test('sample save stages one contract per mode and changes only linked snapshots', async t => {
  const compileModule = async name => ts.transpileModule(await readFile(new URL(`../src/${name}.ts`, import.meta.url), 'utf8'),
    {compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ESNext}}).outputText;
  const {prepareSampleContractRefresh} = await import(moduleUrl((await compileModule('sampleContractRefresh'))
    .replace("'./schemaAssets'", JSON.stringify(schemaAssetsUrl))
    .replace("'./xsdSelection'", JSON.stringify(moduleUrl(await compileModule('xsdSelection'))))));
  const snapshot = '{"x-mina-document-contract":true,"properties":{"id":{"type":"integer"}}}';
  const updated = '{"x-mina-document-contract":true,"properties":{"code":{"type":"string"}}}';
  const sample = {id:'sample', name:'Order.json', content:'{"id":1}'};
  const edited = {...sample, content:'{"code":"new"}'};
  const mappings = [{target:'id', source:'${last.id}'}];
  const parse = {type:'json', config:{schemaId:'sample', schemaText:snapshot, inputMappings:{jsonString:'${input.body}'}}};
  const mapper = {type:'mapper', config:{sourceSchemaId:'sample', targetSchemaId:'sample', sourceSchemaText:snapshot, targetSchemaText:snapshot, mappings}};
  const inline = {type:'json', config:{schemaText:snapshot}};
  const tasks = [{id:'one', activities:[parse, mapper, inline]}, {id:'other', activities:[]}];
  const request = t.mock.method(globalThis, 'fetch', async (url, options) => {
    assert.equal(url, '/api/schemas/document-contract');
    assert.deepEqual(JSON.parse(options.body), {name:sample.name, content:edited.content, xml:false, sample:true});
    return {ok:true, json:async () => ({content:updated})};
  });
  const {asset, apply} = await prepareSampleContractRefresh(tasks, sample, edited);
  assert.equal(asset.sample, true);
  assert.equal(request.mock.callCount(), 1);
  const recentMappings = [...mappings, {target:'x', constant:'edited while preparing'}];
  const current = [{...tasks[0], activities:[parse, {...mapper, config:{...mapper.config, mappings:recentMappings}}, inline]}, tasks[1]];
  const result = apply(current);
  assert.equal(result[0].activities[0].config.schemaText, updated);
  assert.equal(result[0].activities[0].config.inputMappings, parse.config.inputMappings);
  assert.equal(result[0].activities[1].config.sourceSchemaText, updated);
  assert.equal(result[0].activities[1].config.targetSchemaText, updated);
  assert.equal(result[0].activities[1].config.mappings, recentMappings);
  assert.equal(result[0].activities[2], inline);
  assert.equal(result[1], tasks[1]);
  assert.equal(parse.config.schemaText, snapshot);
  request.mock.mockImplementation(async () => ({ok:false, json:async () => ({detail:'Invalid sample'})}));
  await assert.rejects(prepareSampleContractRefresh(tasks, sample, edited), /Invalid sample/);
  assert.equal(mapper.config.targetSchemaText, snapshot);

  const byName = [{...tasks[0], activities:[{...parse, config:{...parse.config, schemaId:sample.name}},
    {...mapper, config:{...mapper.config, sourceSchemaId:sample.name, targetSchemaId:sample.name}}]}];
  const renamed = {...sample, name:'Renamed.json'};
  const priorCalls = request.mock.callCount();
  const rename = await prepareSampleContractRefresh(byName, sample, renamed);
  assert.equal(request.mock.callCount(), priorCalls);
  const [parseConfig, mapperConfig] = rename.apply(byName)[0].activities.map(activity => activity.config);
  assert.equal(parseConfig.schemaId, sample.id);
  assert.equal(mapperConfig.sourceSchemaId, sample.id);
  assert.equal(mapperConfig.targetSchemaId, sample.id);
  assert.equal(parseConfig.schemaText, snapshot);
  assert.equal(mapperConfig.mappings, mappings);
  assert.equal(prepareSampleContractRefresh(byName, sample, renamed, undefined, [{...sample,id:'other'}, sample]), undefined);
  const selected = {...sample, id:sample.name, name:'Selected.json'};
  for (const schemas of [[sample, selected], [selected, sample]]) {
    assert.equal(prepareSampleContractRefresh(byName, sample, renamed, undefined, schemas), undefined);
    assert.equal(prepareSampleContractRefresh(byName, sample, edited, undefined, schemas), undefined);
  }
});

test('a JSON sample containing XSD text still uses document inference', async t => {
  const text = JSON.stringify({snippet:'<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"/>'});
  assert.equal(schemaAssets.isXsdSchema(text), false);
  const request = t.mock.method(globalThis, 'fetch', async (_url, options) => {
    assert.equal(JSON.parse(options.body).content, text);
    assert.equal(JSON.parse(options.body).sample, true);
    return {ok:true, json:async () => ({content:'inferred contract'})};
  });
  assert.equal(await schemaAssets.projectSchemaContract({name:'Payload.json', content:text, sample:true}), 'inferred contract');
  assert.equal(request.mock.callCount(), 1);
});

test('Mapper schema tree follows encoded local references and rejects negative indices', () => {
  const fn = ast.statements.find(statement => statement.name?.text === 'transformSchemaFields');
  const context = vm.createContext({mappingSchemaDefinition: schema => schema});
  vm.runInContext(compile(fn.getText(ast)), context);
  const schema = {type:'object', properties:{
    code: {$ref:'#/$defs/alias'},
    invalid: {$ref:'#/$defs/r%C3%A9sum%C3%A9~1item/anyOf/-1'},
  }, $defs:{alias:{$ref:'#/$defs/r%C3%A9sum%C3%A9~1item/anyOf/0'},
            'résumé/item':{anyOf:[{type:'integer'}]}}};
  const result = context.transformSchemaFields({targetSchema: schema});
  assert.equal(result.find(field => field.path === 'code').type, 'integer');
  assert.equal(result.find(field => field.path === 'invalid').type, 'any');
});

test('Mapper schema tree exposes choice alternatives as optional and repeating when permitted', () => {
  const element = (localName, attributes, children = []) => ({
    localName, children, getAttribute: key => attributes[key] ?? null,
    getAttributeNS: () => null, lookupNamespaceURI: () => null,
    namespaceURI: 'http://www.w3.org/2001/XMLSchema',
  });
  const buildDocument = (maxOccurs, namedGroup) => {
    const alternatives = [
      element('element', {name: 'email', type: 'xs:string'}),
      element('choice', {}, [
        element('element', {name: 'extension', type: 'xs:int'}),
        element('element', {name: 'mobile', type: 'xs:string'}),
      ]),
    ];
    const groups = [];
    if (namedGroup) {
      alternatives.push(element('group', {ref: 'Office'}));
      groups.push(element('group', {name: 'Office'}, [element('sequence', {}, [
        element('element', {name: 'building', type: 'xs:string'}),
      ])]));
    }
    const choice = element('choice', {maxOccurs}, alternatives);
    const root = element('schema', {}, [...groups, element('element', {name: 'contact'}, [element('complexType', {}, [choice])])]);
    const document = {documentElement: root, querySelector: () => null};
    const connect = (node, parent) => {
      Object.assign(node, {parentElement: parent, ownerDocument: document});
      node.children.forEach(child => connect(child, node));
    };
    connect(root, null);
    return document;
  };
  const fn = ast.statements.find(statement => statement.name?.text === 'transformSchemaFields');
  const context = vm.createContext({mappingSchemaDefinition: JSON.parse, XML_ORDER_FIELD: '#xmlOrder',
    DOMParser: class { parseFromString(value) { return buildDocument(value.includes('unbounded') ? 'unbounded' : '1', value.includes('group')); } }});
  vm.runInContext(compile(fn.getText(ast)), context);
  for (const maxOccurs of ['1', 'unbounded']) {
    const fields = context.transformSchemaFields({targetSchema: `<choice maxOccurs="${maxOccurs}"/>`});
    assert.deepEqual(Array.from(fields.filter(field => field.path !== 'contact.#xmlOrder').slice(1), field => [field.path, field.required, field.minOccurs, field.maxOccurs, field.repeating]),
      ['email', 'extension', 'mobile'].map(name => [`contact.${name}`, false, '0', maxOccurs, maxOccurs === 'unbounded']));
    assert.equal(fields.some(field => field.path === 'contact.#xmlOrder'), maxOccurs === 'unbounded');
  }
  const groupField = context.transformSchemaFields({targetSchema: '<group/>'}).find(field => field.path === 'contact.building');
  assert.equal(groupField.required, false);
  assert.equal(groupField.minOccurs, '0');
});

test('selected project schema renders only its selector; inline schema remains editable',()=>{
  const fn=ast.statements.find(s=>s.name?.text==='TransformSchemaEditor');
  const context=vm.createContext({React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},Braces:'icon',SchemaHierarchyPreview:'preview',InlineMapperFields:'fields',XsdStructurePicker:'structure-picker',selectedSchemaText:(value,snapshot)=>snapshot||value,selectXsdStructure:value=>value, useState:value=>[value,()=>{}], ...schemaAssets});
  vm.runInContext(compile(fn.getText(ast)),context);
  const render=config=>context.TransformSchemaEditor({config,schemas:[{id:'schema',name:'Order.xsd',content:'<schema/>'}],setConfig() {}});
  const selected=all(render({targetSchemaId:'schema',targetSchemaText:'<schema/>'}));
  assert.equal(selected.filter(n=>n.type==='textarea'||n.type==='preview').length,0);
  assert.equal(selected.find(n=>n.type==='select').props.value,'schema');
  assert.equal(all(render({targetSchemaText:'<schema/>'})).find(n=>n.type==='textarea').props.value,'<schema/>');
});

test('Start, End and Parse/Render imported schema cards hide the raw schema and preserve structure choices',()=>{
  const context=vm.createContext({React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
    Braces:'icon',XsdStructurePicker:'structure-picker',SchemaHierarchyPreview:'preview',
    StartCallProperties:'call-properties',receivedPropertyNames:()=>[],startOverrides:()=>[],
    selectedSchemaText:(value,snapshot)=>snapshot||value,selectXsdStructure:value=>value,sharedDataFormat:()=>undefined,
    activitySchemaAsset:(node,schemas)=>schemas.find(schema=>schema.id===node.config.schemaId),activitySchemaText:node=>node.config.schemaText, useState:value=>[value,()=>{}], ...schemaAssets});
  for(const name of ['TaskBoundarySchemaEditor','DataContractSchemaEditor']){
    vm.runInContext(compile(ast.statements.find(s=>s.name?.text===name).getText(ast)),context);
  }
  const schemas=[{id:'schema',name:'MultiRoot.xsd',content:'<schema/>'}];
  for(const type of ['start','end','xml','json','flat']){
    let patch;
    const boundary=['start','end'].includes(type),config=boundary?{interfaceSchemaId:'schema',interfaceSchemaText:'<selected/>'}:{schemaId:'schema',schemaText:'<selected/>'};
    const props={node:{type,config},config,schemas,direction:'input',setConfig:value=>patch=value};
    const tree=all(boundary?context.TaskBoundarySchemaEditor(props):context.DataContractSchemaEditor(props));
    assert.equal(tree.filter(node=>node.type==='textarea').length,0,type);
    assert.equal(tree.filter(node=>node.type==='call-properties').length,type==='start'?1:0,type);
    const picker=tree.find(node=>node.type==='structure-picker');assert.equal(picker.props.text,'<selected/>');
    picker.props.onChange('<another-structure/>');
    assert.equal(patch[boundary?'interfaceSchemaText':'schemaText'],'<another-structure/>');
    assert.equal(Object.keys(patch).length,1,'Changing structure retains the selected schema ID');
  }
  const json = {id:'json', name:'Order.schema.json', content:'{"type":"object"}'};
  const avro = {id:'avro', name:'Order.avsc', content:'"long"'};
  const config = {schemaType:'XSD', operation:'render'};
  let patch;
  const props = { node:{type:'json',config}, config, direction:'input', schemas:[json,avro], setConfig:value=>patch=value };
  const editor = all(context.DataContractSchemaEditor(props));
  assert.equal(editor.some(node=>node.type==='option'&&node.props.value==='avro'), false);
  editor.find(node=>node.type==='select').props.onChange({target:{value:'json'}});
  assert.equal(patch.schemaType,'Native JSON');
  assert.equal(patch.validateInput,true);
  assert.equal(patch.schemaId,'json');
});

test('Avro mapping projection preserves array fields and stops recursive named records', () => {
  const tree = schemaAssets.avroMappingSchema(JSON.stringify({type:'record',name:'Item',namespace:'org.demo',fields:[
    {name:'itemId',type:'long'}, {name:'children',type:{type:'array',items:'Item'},default:[]},
    {name:'optionalValue',type:['null','bytes'],default:null},
  ]}));
  assert.deepEqual(tree.properties.itemId,{type:'integer'});
  assert.deepEqual(tree.properties.children,{type:'array',items:{type:'object'}});
  assert.deepEqual(tree.required,['itemId']);
});

test('Parse XML and Parse JSON select project documents by their original names', async () => {
  const xsd = '<xs:schema xmlns:xs="http://www.w3.org/2001/XMLSchema"><xs:element name="root" type="xs:string"/></xs:schema>';
  const json = '{"type":"object","x-mina-document-contract":true}';
  const schemas = [{id:'sample-json', name:'Order.json', content:'{"id":1}'},
    {id:'sample-xml', name:'Order.xml', content:'<order><id>1</id></order>'}];
  const context = vm.createContext({
    React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
    Braces:'icon', XsdStructurePicker:'structure-picker', SchemaHierarchyPreview:'preview',
    selectXsdStructure:value=>value, sharedDataFormat:()=>undefined, activitySchemaAsset:()=>undefined,
    activitySchemaText:()=>'', useState:value=>[value,()=>{}], ...schemaAssets,
    projectSchemaContract:async (asset, xml) => xml || asset.id==='sample-xml' ? xsd : json,
  });
  vm.runInContext(compile(ast.statements.find(s=>s.name?.text==='DataContractSchemaEditor').getText(ast)),context);
  for (const type of ['xml','json']) {
    const config = {operation:'parse'};
    let patch;
    const tree = all(context.DataContractSchemaEditor({node:{type,config}, config, schemas, direction:'output', setConfig:value=>patch=value}));
    assert.deepEqual(tree.filter(node=>node.type==='option').slice(-2).map(node=>node.children[0]), ['Order.json','Order.xml']);
    for (const asset of schemas) {
      tree.find(node=>node.type==='select').props.onChange({target:{value:asset.id}});
      await Promise.resolve();
      assert.equal(patch.schemaId,asset.id);
      assert.equal(patch.schemaText,type==='xml'||asset.id==='sample-xml' ? xsd : json);
    }
  }
});

test('inline Mapper field controls edit children of a repeating object and update requiredness',()=>{
  const fn=ast.statements.find(s=>s.name?.text==='InlineMapperFields');
  const initial={type:'object',properties:{orders:{type:'array',items:{type:'object',properties:{id:{type:'string'}}}}}};
  const values=['orders.amount','number',true,false,'keep',''];
  let saved;
  const context=vm.createContext({React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
    useState:()=>[values.shift(),()=>{}]});
  vm.runInContext(compile(fn.getText(ast)),context);
  const tree=all(context.InlineMapperFields({text:JSON.stringify(initial),save:text=>saved=JSON.parse(text)}));
  const button=label=>tree.find(node=>node.type==='button'&&node.children.includes(label));
  button('Add or update field').props.onClick();
  assert.deepEqual(saved.properties.orders.items,{type:'object',properties:{id:{type:'string'},amount:{type:'number'}},required:['amount']});
});

test('XPath builder tests and applies the same quoted expression',async()=>{
  const fn=ast.statements.find(s=>s.name?.text==='MapperXPathBuilder');
  const values=['string(/orders/order[@id="2"])','<orders><order id="2">west</order></orders>','',false,'',[],''];
  let request, applied;
  const context=vm.createContext({React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
    designerXPathFunctions:()=>[],useState:()=>[values.shift(),()=>{}],useMemo:()=>[],useEffect:()=>{},fetch:async (_url,options)=>{request=JSON.parse(options.body);return {ok:true,json:async()=>({output:{value:'west'}})};}});
  const templates=ast.statements.find(s=>ts.isVariableStatement(s)&&s.declarationList.declarations.some(d=>d.name.getText(ast)==='xpathTemplates'));
  vm.runInContext(compile(`${templates.getText(ast)}\n${fn.getText(ast)}`),context);
  const nodes=all(context.MapperXPathBuilder({config:{xpathVersion:'2.0'},target:'region',apply:value=>applied=value}));
  const button=label=>nodes.find(node=>node.type==='button'&&node.children.includes(label));
  await button('Test XPath').props.onClick();
  button('Apply to ').props.onClick();
  assert.equal(applied,request.mappings[0].source);
  assert.equal(request.options.xpathVersion,'2.0');
  assert.equal(request.input,'<orders><order id="2">west</order></orders>');
});

test('duplicating a repeating structure creates an independent empty occurrence even before mapping',async()=>{
  const helper=await readFile(new URL('../src/mapperLoopMappings.ts',import.meta.url),'utf8');
  const compiled=ts.transpileModule(helper,{compilerOptions:{module:ts.ModuleKind.ESNext}}).outputText;
  const {emptyRepeatOccurrence}=await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
  const naming=await readFile(new URL('../src/studioObjectName.ts',import.meta.url),'utf8');
  const names=ts.createSourceFile('studioObjectName.ts',naming,ts.ScriptTarget.Latest,true);
  const createId=names.statements.find(node=>node.name?.text==='newStudioId').getText(names).replace('export ','');
  let declaration;
  function visit(node) {if(ts.isVariableDeclaration(node)&&node.name.getText(ast)==='duplicateOccurrence') declaration=node;ts.forEachChild(node,visit);}
  visit(ast);
  for(const operator of [undefined,'copy-of','for-each','for-each-group']) {
    const parent=operator && {target:'Record',operator,source:'${input.rows}',select:'${input.rows}',groupBy:'name',functions:['trim'],constant:'old',condition:'true'};
    const child={target:'Record.Name',source:'${input.rows.Name}',autoGenerated:true};
    const mappings=parent ? [parent,child] : [];
    let result;
    const context=vm.createContext({fields:[{path:'Record',repeating:true,type:'RecordType[]'}],mappings,emptyRepeatOccurrence,crypto:{getRandomValues:bytes=>bytes.fill(37)},setMappings:v=>result=v});
    vm.runInContext(compile(`${createId}\nconst ${declaration.getText(ast)}; duplicateOccurrence('Record'); duplicateOccurrence('Record.Name');`),context);
    assert.equal(result.length,mappings.length+1);
    mappings.forEach((rule,index)=>assert.equal(result[index],rule));
    const copy=result.at(-1);assert.equal(copy.source,'');assert.equal(copy.operator,operator === 'for-each-group' ? operator : 'for-each');
    assert.equal(copy.occurrenceId,`occurrence-${'25'.repeat(16)}`);assert.equal(copy.duplicateOf,'primary');
    for(const key of ['select','constant','condition','autoGenerated']) assert.equal(copy[key],undefined);
    assert.equal(copy.functions.length,0);
    if(operator==='for-each-group') assert.equal(copy.groupBy,'');
  }
});

test('the context menu offers Duplicate mapping for an unmapped repeat and follows target and group rules',()=>{
  const fn=ast.statements.find(s=>s.name?.text==='MappingContextMenu');
  const context=vm.createContext({
    React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
    ViewportMenu:'viewport-menu', DataNodeIcon:'icon', ConnectedMappingItem:'connected-mapping',
    useRef:()=>({current:null}), useState:()=>[null,()=>{}], useEffect:()=>{}, mappingSource:value=>value,
  });
  const grouped=ast.statements.find(s=>s.name?.text==='defaultGroupedLoopSource');
  vm.runInContext(compile(`${fn.getText(ast)}\n${grouped.getText(ast)}`),context);
  const parent={key:'group',kind:'loop',rule:{operator:'for-each-group'}};
  assert.equal(context.defaultGroupedLoopSource({ancestors:['group']},[parent]),'current-group()');
  assert.equal(context.defaultGroupedLoopSource({ancestors:['group'],loopKey:'group'},[parent]),undefined);
  let copies=0, rule;
  const menu=(label,canDuplicate, options={})=>all(context.MappingContextMenu({menu:{label:'Record',x:0,y:0,...options},canDuplicate,
    duplicate:()=>copies++,change:value=>rule=value,close() {}})).find(node=>node.type==='button'&&node.children.includes(label));
  assert.equal(menu('Duplicate mapping',true).props.disabled,false);
  menu('Duplicate mapping',true).props.onClick();
  assert.equal(copies,1);
  assert.equal(menu('Duplicate mapping',false).props.disabled,true);
  assert.equal(menu('If…',true,{required:true}).props.disabled,true);
  assert.ok(!menu('If…',true,{required:false}).props.disabled);
  menu('For Each…',true,{defaultLoopSource:'current-group()'}).props.onClick();
  assert.equal(rule.source,'current-group()');
});


test('complex context menu can delete descendant bindings without a direct value',()=>{
 const fn=ast.statements.find(s=>s.name?.text==='MappingContextMenu');
 const context=vm.createContext({React:{createElement:(type,props,...children)=>({type,props,children:children.flat(Infinity)})},
  ViewportMenu:'viewport-menu',DataNodeIcon:'icon',ConnectedMappingItem:'connected-mapping',
  useRef:()=>({current:null}),useState:()=>[null,()=>{}],useEffect:()=>{},mappingSource:value=>value});
 vm.runInContext(compile(fn.getText(ast)),context);
 let removed=0,closed=0;
 const render=canDelete=>all(context.MappingContextMenu({menu:{label:'root',x:0,y:0},value:undefined,canDelete,
  remove:()=>removed++,close:()=>closed++})).find(node=>node.type==='button'&&node.children.includes('Delete mapping'));
 assert.equal(render(true).props.disabled,false);
 render(true).props.onClick();assert.equal(removed,1);assert.equal(closed,1);
 assert.equal(render(false).props.disabled,true);
});


test('Mapper complex target rows open their context menu even without a direct binding',()=>{
 const editor=ast.statements.find(s=>s.name?.text==='TransformInputEditor');
 let menu;
 function visit(node) {if(ts.isVariableDeclaration(node)&&node.name.getText(ast)==='showMenu') menu=node;ts.forEachChild(node,visit);}
 visit(editor);
 let opened,prevented=false,selected=false;
 const field = {path:'root',name:'root',type:'object'};
 const childOptions = ast.statements.find(statement => statement.name?.text === 'mappingChildOptions');
 const context=vm.createContext({field, visualMapping:true, config:{}, row:{field,ancestors:[]},displayRows:[],
  mappingSource:()=>undefined,isXsdSchema:()=>false,selectRow:()=>selected=true,setContextMenu:value=>opened=value,defaultGroupedLoopSource:()=>undefined});
 vm.runInContext(compile(`${childOptions.getText(ast)}\nconst ${menu.getText(ast)}; globalThis.openMenu=showMenu;`),context);
 context.openMenu({preventDefault:()=>prevented=true,clientX:20,clientY:30});
 assert.equal(prevented,true);assert.equal(selected,true);assert.equal(opened.path,'root');
 assert.equal(opened.openChildren,true);
});
