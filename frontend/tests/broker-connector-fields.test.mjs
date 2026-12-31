import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {dataContractsCode} from './data-contracts-source.mjs';

const read=name=>readFile(new URL('../src/'+name,import.meta.url),'utf8');
const source=await read('ActivityEditor.tsx');
const ast=ts.createSourceFile('editor.tsx',source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TSX);
const context=vm.createContext({
 f:(key,label,type='text',help='')=>({key,label,type,help}),
 d:(key,label,type='string',required=false,help='')=>({key,label,type,required,help}),
 commonErrors:[],HTTP_METHODS:[],
});
vm.runInContext(await dataContractsCode(),context);
const declaration=ast.statements.find(item=>item.name?.text==='activityContract');
vm.runInContext(ts.transpileModule(declaration.getText(ast).replace(/^export /,''),{compilerOptions:{target:ts.ScriptTarget.ES2022}}).outputText,context);

const keys=fields=>Array.from(fields,field=>field.key);
const contract=(type,operation)=>context.activityContract({type,config:{operation}});
const shown=(type,operation,config)=>keys(contract(type,operation).configuration.filter(field=>!field.when||field.when(config)));

test('message receivers offer acknowledgement after success, and only fields the engine uses',()=>{
 for(const [type,operation] of [['ems','queue_receiver'],['ems','topic_subscriber'],['jms','receive_message']]){
  const fields=contract(type,operation).configuration;
  assert.ok(fields.find(field=>field.key==='acknowledgeMode').options.includes('After job succeeds'),operation);
  assert.ok(!keys(fields).includes('flowLimit'),operation);
  assert.ok(keys(contract(type,operation).output).includes('bodyType'),operation);
 }
 const send=contract('ems','send').configuration.find(field=>field.key==='messageType');
 assert.deepEqual(Array.from(send.options),['Text','XML Text','Bytes','Map','Stream','Simple']);
 assert.ok(!shown('ems','topic_subscriber',{}).includes('subscriptionName'));
 assert.ok(shown('ems','topic_subscriber',{durable:true}).includes('subscriptionName'));
 assert.ok(!shown('jms','receive_message',{messagingStyle:'Queue',durable:true}).includes('durable'));
 assert.ok(shown('jms','receive_message',{messagingStyle:'Topic'}).includes('durable'));
});

test('Kafka shows Schema Registry fields for Avro only',()=>{
 assert.ok(!shown('kafka','send',{valueSerializer:'JSON'}).includes('schemaRegistryUrl'));
 for(const key of ['useRegistry','schemaRegistryUrl','valueSchemaSubject'])assert.ok(shown('kafka','send',{valueSerializer:'Avro Schema'}).includes(key),key);
 assert.ok(!shown('kafka','send',{valueSerializer:'Avro Schema'}).includes('keySchemaSubject'));
 assert.ok(shown('kafka','receive',{valueDeserializer:'Avro Schema'}).includes('schemaRegistryUrl'));
 assert.ok(shown('kafka','receive',{}).includes('maxMessages'));
});

test('Pub/Sub has a data format, parallel jobs and delivery details',()=>{
 const subscriber=contract('pubsub','subscribe');
 for(const key of ['valueDeserializer','maxConcurrentMessages','ackDeadlineSeconds'])assert.ok(keys(subscriber.configuration).includes(key),key);
 for(const key of ['OrderingKey','DeliveryAttempt'])assert.ok(keys(subscriber.output).includes(key),key);
 for(const key of ['sequenceKey','customJobId'])assert.ok(!keys(subscriber.configuration).includes(key),key);
 assert.ok(keys(contract('pubsub','publish').configuration).includes('valueSerializer'));
});

test('SAP activities no longer show settings that never did anything',()=>{
 for(const [operation,...gone] of [['idoc_acknowledgment','successMessage','errorMessage'],['idoc_confirmation','confirmationMode'],['idoc_reader','sourceDestination','confirmationMode'],['reply_rfc_bapi','listenerActivity']])
  for(const key of gone)assert.ok(!keys(contract('sap',operation).configuration).includes(key),operation+' '+key);
});

test('new Kafka receivers commit after the job succeeds',async()=>{
 assert.match(await read('activityDefaults.ts'),/enableAutoCommit: d\.operation !== "receive"/);
});

test('the Kafka connection asks for the OAuth settings the engine reads',async()=>{
 const main=await read('main.tsx');
 for(const key of ['oauthTokenUrl','oauthScope','schemaRegistryCaLocation'])assert.ok(main.includes('{ key: "'+key+'"')&&main.includes('"connections.kafka.'+key+'"'),key);
 for(const key of ['jaasConfigFile','loginCallbackHandler','useXa','heartbeatOutgoingMs','"websocket"'])assert.ok(!main.includes(key),key);
});
