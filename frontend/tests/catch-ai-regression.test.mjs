import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {dataContractsCode} from './data-contracts-source.mjs';

// Load the Build Catch analysis from ActivityEditor.tsx the same way catch-ai-scope.test.mjs does.
const source=await readFile(new URL('../src/ActivityEditor.tsx',import.meta.url),'utf8');
const main=await readFile(new URL('../src/main.tsx',import.meta.url),'utf8');
const ast=ts.createSourceFile('editor.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const names=['f','d','commonErrors','HTTP_METHODS','isMapperActivity','activityContract','httpRequestFields','possibleTaskExceptions',
 'runtimeFaultCatalog','unraisedFaultNames','runtimeActivityFaults','calledSubtaskFor','taskExceptionCache','emptyCacheKey','analyseTaskExceptions'];
const statements=ast.statements.filter(statement=>names.includes(statement.name?.text)||statement.declarationList?.declarations.some(item=>names.includes(item.name.text)));
const context=vm.createContext({});
vm.runInContext(await dataContractsCode(),context);
vm.runInContext(ts.transpileModule(statements.map(statement=>statement.getText(ast).replace('export ','')).join('\n'),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText,context);
let contractCalls=0;
context.resolvedActivityContract=activity=>{contractCalls++;return context.activityContract(activity);};
const handlersSource=await readFile(new URL('../src/catchAIHandlers.ts',import.meta.url),'utf8');
const handlers=await import('data:text/javascript,'+encodeURIComponent(ts.transpileModule(handlersSource,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText));

const popupCss=await readFile(new URL('../src/popup-enhancements.css',import.meta.url),'utf8');
// Copy results into this realm so deepStrictEqual compares plain arrays.
const pte=(...args)=>[...context.possibleTaskExceptions(...args)];
const task=(id,activities,extra={})=>({id,name:id,kind:'subtask',activities,transitions:[],...extra});
const activity=(type,config={},id=type)=>({id,name:id,type,config,position:{x:0,y:0}});
const offers=(type,operation,config={})=>{const current=task('t',[activity(type,{operation,...config})]);return pte(current,[current],[]);};
// activityReferenceName and uniqueActivityName, as used by main.tsx.
const helpers={
 referenceName:value=>String(value||'Activity').trim().replace(/[^A-Za-z0-9_-]+/g,'-').replace(/-+/g,'-').replace(/^-|-$/g,'')||'Activity',
 uniqueName:(requested,used)=>{let candidate=requested,suffix=2;while(used.has(candidate.toLowerCase()))candidate=`${requested}-${suffix++}`;used.add(candidate.toLowerCase());return candidate;},
 advanced:()=>({}),
};
const apply=(current,types,picked='new-handler')=>{
 const relevant=new Set(pte(current,[current],[]));
 const plan=handlers.planExceptionHandlers(current,picked,types,relevant,helpers);
 return plan?{...current,activities:plan.activities,transitions:plan.transitions,plan}:null;
};

test('offered fault types are the names the runtime raises',()=>{
 // File, FTP and SFTP raise Python class names; the documented FILE_NOT_FOUND never matches.
 assert.deepEqual(offers('file','read').filter(t=>t!=='RUNTIME').sort(),['FileExistsError','FileNotFoundError','OSError','PermissionError','ValueError']);
 assert(offers('file','checksum').includes('FileChecksumMismatchError'));
 assert(offers('ftp','get').includes('error_perm')&&offers('sftp','get').includes('AuthenticationException'));
 for(const [type,op] of [['ftp','get'],['sftp','put']]) assert(!offers(type,op).some(t=>['AUTHENTICATION','REMOTE_NOT_FOUND','TRANSFER','CONNECTIVITY','RETRY_EXHAUSTED','ConnectionError'].includes(t)));
 // Brokers, HTTP and databases wrap socket errors in their documented types.
 for(const [type,op,expected] of [['kafka','send','KafkaProducerException'],['pubsub','publish','GooglePublisherException'],['jms','send_message','JMSSendException'],
   ['http','request','HTTP_TIMEOUT'],['rest','invoke','HTTP_CONNECTIVITY'],['jdbc','query','JDBCSQLException'],['amqp','send','AMQPPluginException']]){
  const types=offers(type,op);
  assert(types.includes(expected),`${type} ${types}`);
  assert(!types.includes('TimeoutError')&&!types.includes('ConnectionError'),`${type} offers socket class names: ${types}`);
 }
 assert.deepEqual(offers('soap','request_reply').filter(t=>/^SOAP|^HTTP_/.test(t)).sort(),['HTTP_CLIENT_ERROR','HTTP_CONFIGURATION','HTTP_CONNECTIVITY','HTTP_SERVER_ERROR','HTTP_TIMEOUT','SOAP_FAULT']);
 for(const type of ['InvalidSQLTypeException','InvalidTimeZoneException','ActivityTimedOutException']) assert(offers('jdbc','query').includes(type),type);
 assert(!offers('jdbc','query').includes('LoginTimedOutException'));
 assert(offers('file','wait').includes('FileWaitTimeoutError'));
 assert(!offers('ems','send').some(t=>['ActivityTimedOutException','JMSInvalidInputException','JMSSessionCreateException'].includes(t)));
 // Snowflake reports the numbered JDBC error as the fault code, not the type.
 assert.deepEqual(offers('snowflake','bulk_load').filter(t=>/SNOWFLAKE/.test(t)).sort(),['SNOWFLAKE_CONNECTION','SNOWFLAKE_DATABASE_JDBC']);
 // SAP raises the documented SAP_* fault types (backend/app/sap.py SAP_FAULT_TYPES), not Python class names.
 const sapInvoke=offers('sap','invoke_rfc_bapi');
 for(const type of ['SAP_CONFIGURATION','SAP_CONNECTION','SAP_LOGON','SAP_COMMUNICATION','SAP_TIMEOUT','SAP_ABAP_EXCEPTION','SAP_RFC_ERROR','SAP_SESSION']) assert(sapInvoke.includes(type),`${type} ${sapInvoke}`);
 assert(!sapInvoke.some(t=>['RuntimeError','ValueError','JavaBridgeError','SAP_RFC','SAP_IDOC','SAP_TRANSACTION','SAP_SCHEMA','SAP_BAPI_RETURN'].includes(t)));
 assert(offers('sap','invoke_rfc_bapi',{failOnBapiReturnError:true}).includes('SAP_BAPI_RETURN'));
 assert.deepEqual(offers('sap','idoc_parser').filter(t=>/^SAP_/.test(t)),['SAP_CONFIGURATION','SAP_IDOC_PARSE']);
 assert.deepEqual(offers('sap','idoc_renderer').filter(t=>/^SAP_/.test(t)),['SAP_CONFIGURATION','SAP_IDOC_RENDER']);
 assert(offers('sap','post_idoc').includes('SAP_IDOC_RENDER')&&offers('sap','reply_rfc_bapi').includes('SAP_LISTENER'));
 // SAP listeners fail before a job starts; no Catch can see those faults.
 for(const op of ['idoc_listener','rfc_bapi_listener']) assert.deepEqual(offers('sap',op),['RUNTIME']);
 assert(!offers('mapper','map').some(t=>['MAPPING','SCHEMA_VALIDATION'].includes(t))&&offers('mapper','map').includes('ValueError'));
 assert(offers('basic','s3_get').includes('ActivityError')&&offers('basic','asyncapi_validate').includes('VALIDATION'));
 assert(offers('python','invoke').includes('PYTHON_INVOCATION')&&offers('java','invoke').includes('JAVA_TIMEOUT'));
 assert(offers('confirm','acknowledge').includes('ACKNOWLEDGEMENT_NOT_FOUND')&&offers('script_transform','transform').includes('SCRIPT_TRANSFORM_OUTPUT'));
 // Listener starters reject invalid requests before a job starts; only the general option remains.
 for(const [type,op] of [['http_listener','listen'],['rest','receiver'],['soap','service'],['log','write']]) assert.deepEqual(offers(type,op),['RUNTIME']);
 // No offered name is one the runtime never raises.
 for(const [type,op] of [['ftp','get'],['soap','request_reply'],['http','request'],['file','write']]) assert(!offers(type,op).some(t=>['CONNECTIVITY','RETRY_EXHAUSTED'].includes(t)));
});

test('dynamic Throw types and Sub Task, spawn and library calls follow runtime propagation',()=>{
 const dynamic=task('dyn',[activity('throw',{errorType:'${vars.kind}'}),activity('throw',{errorType:'Rejected'},'second')]);
 assert.deepEqual(pte(dynamic,[dynamic],[]).sort(),['RUNTIME','Rejected']);
 const child=task('child-id',[activity('kafka',{operation:'send'})],{name:'Orders Child',package_path:'Billing'});
 const viaPath=task('caller',[activity('call_task',{taskId:'Billing/Orders Child'})],{kind:'starter'});
 assert(pte(viaPath,[viaPath,child],[]).includes('KafkaProducerException'));
 const spawned=task('spawner',[activity('call_task',{taskId:'child-id',spawn:true})],{kind:'starter'});
 assert(!pte(spawned,[spawned,child],[]).some(t=>/Kafka/.test(t)));
 const library=task('lib-task',[activity('kafka',{operation:'send'})],{library_origin:{alias:'shared',version:'1.0.0'}});
 const consumer=task('consumer',[activity('call_task',{taskId:'lib-task'})],{kind:'starter'});
 const types=pte(consumer,[consumer,library],[]);
 assert(types.includes('LibraryTaskException')&&!types.some(t=>/Kafka/.test(t)),String(types));
 const sibling=task('lib-caller',[activity('call_task',{taskId:'lib-task'})],{library_origin:{alias:'shared',version:'1.0.0'}});
 assert(pte(sibling,[sibling,library],[]).includes('KafkaProducerException'));
 // A starter is not callable: the runtime raises TASK_NOT_FOUND instead of visiting it.
 const starter=task('starter-task',[activity('kafka',{operation:'send'})],{kind:'starter'});
 const callsStarter=task('c2',[activity('call_task',{taskId:'starter-task'})],{kind:'starter'});
 assert(!pte(callsStarter,[callsStarter,starter],[]).some(t=>/Kafka/.test(t)));
});

test('analysis is cached per task, task list and schemas and still merges evidence',()=>{
 const activities=Array.from({length:240},(_,i)=>activity(['kafka','http','json','jdbc','file','mapper'][i%6],{operation:['send','request','parse','query','read','map'][i%6]},`a${i}`));
 const tasks=Array.from({length:40},(_,i)=>task(`t${i}`,i?activities.slice(0,60):[...activities,activity('call_task',{taskId:'t1'},'call')]));
 const schemas=[];
 contractCalls=0;
 const first=pte(tasks[0],tasks,schemas);
 const analysed=contractCalls;
 assert(analysed>=240);
 const evidence=new Map([['KafkaProducerException',new Set(['earlier / site'])]]);
 const second=pte(tasks[0],tasks,schemas,evidence);
 assert.equal(contractCalls,analysed,'a repeated call must reuse the analysis');
 assert.deepEqual(second,first);
 assert(evidence.get('KafkaProducerException').has('earlier / site')&&evidence.get('KafkaProducerException').has('t0 / a0'));
 second.push('mutated');
 assert(!pte(tasks[0],tasks,schemas).includes('mutated'),'callers receive a copy');
 const edited={...tasks[0],activities:[...tasks[0].activities,activity('throw',{errorType:'Edited'},'edit')]};
 assert(pte(edited,tasks,schemas).includes('Edited'),'a changed task is analysed again');
});

test('Build Catch plans handlers without duplicates and reuses orphaned Catches',()=>{
 let current=task('main',[activity('json',{operation:'parse'},'parse'),activity('kafka',{operation:'send'},'send')],{kind:'starter'});
 current=apply(current,['JSONParserException','KafkaProducerException','NotOffered']);
 assert.deepEqual(current.plan.added,['JSONParserException','KafkaProducerException']);
 const catches=current.activities.filter(item=>item.type==='catch');
 assert.deepEqual(catches.map(item=>[item.id,item.config.catchAll,item.config.errorType]),[['Catch-JSONParserException',false,'JSONParserException'],['Catch-KafkaProducerException',false,'KafkaProducerException']]);
 const thrower=current.activities.find(item=>item.id==='Throw-JSONParserException');
 assert.equal(thrower.config.errorType,'JSONParserException');
 assert.deepEqual(Object.keys(thrower.config.inputMappings),['type','code','message','details','stackTrace']);
 assert.equal(thrower.config.inputMappings.details,'${Catch-JSONParserException.details}');
 // Re-running Build Catch never duplicates handled types.
 assert.equal(apply(current,['JSONParserException','KafkaProducerException']),null);
 assert.deepEqual([...handlers.handledExceptionTypes(current)].sort(),['JSONParserException','KafkaProducerException']);
 // Deleting the generated Throw leaves an orphan Catch: re-running reconnects it instead of adding a second, unreachable Catch.
 const withoutThrow={...current,activities:current.activities.filter(item=>item.id!=='Throw-JSONParserException'),
  transitions:current.transitions.filter(edge=>edge.target!=='Throw-JSONParserException')};
 const repaired=apply(withoutThrow,['JSONParserException']);
 assert.equal(repaired.activities.filter(item=>item.type==='catch'&&item.config.errorType==='JSONParserException').length,1);
 assert(repaired.transitions.some(edge=>edge.source==='Catch-JSONParserException'));
 // Deleting the whole handler lets Build Catch add it again with the same identity.
 const deleted={...current,activities:current.activities.filter(item=>!item.id.endsWith('-JSONParserException')),transitions:current.transitions.filter(edge=>!edge.source.endsWith('-JSONParserException'))};
 assert(apply(deleted,['JSONParserException']).activities.some(item=>item.id==='Catch-JSONParserException'));
});

test('RUNTIME becomes a Catch All placed last whose Throw keeps the caught type',()=>{
 const current=task('main',[activity('json',{operation:'parse'},'parse')],{kind:'starter'});
 const planned=apply(current,['RUNTIME','JSONParserException']);
 const generalCatch=planned.activities.find(item=>item.id==='Catch-All-Faults');
 assert.equal(generalCatch.config.catchAll,true);
 assert.equal(generalCatch.config.errorType,'');
 assert.equal(planned.activities.find(item=>item.id==='Throw-All-Faults').config.errorType,'');
 assert.deepEqual(planned.activities.slice(-2).map(item=>item.id),['Catch-All-Faults','Throw-All-Faults']);
 assert(handlers.handledExceptionTypes(planned).has('RUNTIME'));
 assert.equal(apply(planned,['RUNTIME']),null);
 // An existing connected Catch All (Catch All unset and no filter) already handles RUNTIME.
 const existing={...current,activities:[...current.activities,activity('catch',{},'MyCatch'),activity('end',{},'Done')],transitions:[{id:'x',source:'MyCatch',target:'Done',type:'success'}]};
 assert(handlers.handledExceptionTypes(existing).has('RUNTIME'));
});

test('existing Catch nodes, groups, unset Catch All and Unicode types',()=>{
 const base=task('main',[activity('throw',{errorType:'Ошибка'},'t1'),activity('throw',{errorType:'Fehler/Ü'},'t2'),activity('throw',{errorType:'Plain'},'t3'),
  activity('catch',{catchAll:true},'Picked')],{kind:'starter'});
 // The unconnected Catch selected on the canvas is reused for the first type.
 const planned=apply(base,['Ошибка','Fehler/Ü'],'Picked');
 const picked=planned.activities.find(item=>item.id==='Picked');
 assert.deepEqual([picked.config.catchAll,picked.config.errorType],[false,'Ошибка']);
 const ids=planned.activities.map(item=>item.id);
 assert.equal(new Set(ids.map(id=>id.toLowerCase())).size,ids.length,'generated IDs are unique');
 assert(ids.every(id=>/^[A-Za-z0-9_-]+$/.test(id)),String(ids));
 assert.equal(planned.activities.find(item=>item.type==='catch'&&item.config.errorType==='Fehler/Ü').id,'Catch-Fehler');
 // A Catch with Catch All unset and a type filter is specific (runtime.route_catch).
 const unset={...base,activities:[...base.activities,activity('catch',{errorType:'Plain'},'Typed'),activity('end',{},'Done')],transitions:[{id:'e',source:'Typed',target:'Done',type:'success'}]};
 assert(handlers.handledExceptionTypes(unset).has('Plain')&&!handlers.handledExceptionTypes(unset).has('RUNTIME'));
 // A Catch inside a group handles faults of that group only.
 const grouped={...unset,groups:[{id:'g',member_activity_ids:['Typed']}]};
 assert(!handlers.handledExceptionTypes(grouped).has('Plain'));
 assert.equal(handlers.catchesAll({catchAll:'false'}),false);
 assert.equal(handlers.catchesAll({catchAll:'',errorCode:'500'}),false);
});

test('Studio wiring: one undoable change, read-only tasks refused, dialog rules',()=>{
 const create=main.slice(main.indexOf('const createExceptionHandlers'),main.indexOf('const deleteSelectedActivity'));
 assert.equal((create.match(/mutateTask\(/g)||[]).length,1,'Build Catch applies one undoable mutation');
 assert(create.includes('if (catchAIUnavailable)'),'library or closed tasks are refused before claiming success');
 assert(main.includes('Library tasks are read-only. Build Catch can change only tasks in this project.'));
 const dialog=main.slice(main.indexOf('function CatchAIDialog'),main.indexOf('type AISampleOutput'));
 assert(dialog.includes('<ModalLayer'),'full-screen dialog uses ModalLayer');
 assert(dialog.includes('event.key === "Escape"'));
 // .runtime-modal caps the dialog to the viewport; its main area scrolls (popup-enhancements.css).
 assert(/\.runtime-modal \{[^}]*max-height: min\(90vh/.test(popupCss));
});

const errorsSource=await readFile(new URL('../src/aiRequestErrors.ts',import.meta.url),'utf8');
const aiErrors=await import('data:text/javascript,'+encodeURIComponent(ts.transpileModule(errorsSource,{compilerOptions:{target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.ES2022}}).outputText));
test('AI Build and AI Flow show validation, gateway and size errors',async()=>{
 // FastAPI 422 bodies list field errors; they used to collapse into a generic runtime message.
 const tooMany={detail:[{type:'too_long',loc:['body','flow','activities'],msg:'List should have at most 200 items after validation, not 201'}]};
 assert.equal(aiErrors.aiRequestError(422,tooMany,'fallback'),'The request was rejected: flow.activities: List should have at most 200 items after validation, not 201.');
 assert.equal(aiErrors.aiRequestError(422,{detail:'Describe the change you want to review.'},'fallback'),'Describe the change you want to review.');
 assert.match(aiErrors.aiRequestError(502,null,'AI Build could not generate a design.'),/did not respond \(HTTP 502\)/);
 assert.equal(await aiErrors.readJsonBody(new Response('<html>Bad gateway</html>',{status:502})),null);
 assert.match(aiErrors.aiFlowLimitError(201,10),/up to 200 activities/);
 assert.equal(aiErrors.aiFlowLimitError(200,500),'');
 const dialog=await readFile(new URL('../src/JiraStoryDialog.tsx',import.meta.url),'utf8');
 assert(dialog.includes('aiFlowLimitError(task.activities.length, task.transitions.length)'));
 const builder=main.slice(main.indexOf('function AIBuilderDialog'),main.indexOf('function StudioRibbon'));
 assert(builder.includes('Stop generating')&&builder.includes('request.current?.abort();'));
 assert(!builder.includes('<pre>{JSON.stringify(preview.proposal.project'),'large previews serialize lazily');
 // Generate and design-file inspection read error bodies without throwing a SyntaxError on HTML gateway pages.
 assert.equal(builder.split('const result = await readJsonBody(response);').length-1,2);
});
