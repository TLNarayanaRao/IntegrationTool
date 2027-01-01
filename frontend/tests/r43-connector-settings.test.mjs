// Studio offers a setting only when the engine uses it, and shows it only when it applies.
import assert from 'node:assert/strict';
import {readFile, readdir} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';
import {dataContractsCode} from './data-contracts-source.mjs';

const source = await readFile(new URL('../src/ActivityEditor.tsx', import.meta.url), 'utf8');
const ast = ts.createSourceFile('editor.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const context = vm.createContext({
 f: (key, label, type = 'text', help = '') => ({key, label, type, help}),
 d: (key, label, type = 'string', required = false) => ({key, label, type, required}),
 isMapperActivity: () => false, commonErrors: [], HTTP_METHODS: JSON.parse(source.match(/export const HTTP_METHODS = (\[[^;]+);/)[1]),
});
vm.runInContext(await dataContractsCode(), context);
const node = ast.statements.find(item => item.name?.text === 'activityContract');
vm.runInContext(ts.transpileModule(node.getText(ast).replace(/^export /, ''), {compilerOptions: {target: ts.ScriptTarget.ES2022}}).outputText, context);
const contract = (type, operation, config = {}) => context.activityContract({type, config: {operation, ...config}});
const shown = (type, operation, config = {}) => contract(type, operation, config).configuration
 .filter(field => !field.when || field.when({operation, ...config})).map(field => field.key);
const inputs = (type, operation) => contract(type, operation).input.map(field => field.key);

test('AMQP offers sessions, durable subscriptions and redelivery after a failed job', () => {
 const fields = contract('amqp', 'receive').configuration;
 const acknowledge = fields.find(field => field.key === 'acknowledgeMode').options.map(option => option.value ?? option);
 assert.ok(acknowledge.includes('After job succeeds'), acknowledge.join());
 assert.ok(!contract('amqp', 'get').configuration.find(field => field.key === 'acknowledgeMode').options.some(option => (option.value ?? option) === 'After job succeeds'));
 const queue = shown('amqp', 'receive', {entityType: 'Queue'}), topic = shown('amqp', 'receive', {entityType: 'Topic'});
 assert.ok(!queue.includes('durableSubscription') && topic.includes('durableSubscription') && topic.includes('subscriptionName'));
 assert.ok(!queue.includes('receiveType') && shown('amqp', 'receive', {sessionEnabled: true}).includes('receiveType'));
 assert.ok(!shown('amqp', 'receive', {sessionEnabled: true}).includes('sessionId'));
 assert.ok(shown('amqp', 'receive', {sessionEnabled: true, receiveType: 'SpecificSession'}).includes('sessionId'));
 const plain = shown('amqp', 'dead_letter'), retry = shown('amqp', 'dead_letter', {useRetry: true});
 for (const key of ['maxAttempts', 'backoffTimeMsec', 'totalTimeoutSeconds']) assert.ok(!plain.includes(key) && retry.includes(key), key);
});

test('Kafka shows partitions only when they are chosen', () => {
 assert.ok(!shown('kafka', 'get').includes('partitionIds') && !shown('kafka', 'get').includes('seekPosition'));
 assert.ok(shown('kafka', 'get', {assignCustomPartition: true}).includes('partitionIds'));
 assert.ok(shown('kafka', 'receive', {assignCustomPartition: 'true'}).includes('partitionIds'));
});

test('Ordering keys and SAP queue names can be mapped', () => {
 assert.ok(inputs('pubsub', 'publish').includes('orderingKey'));
 for (const operation of ['post_idoc', 'invoke_rfc_bapi']) assert.ok(inputs('sap', operation).includes('queueName'), operation);
});

test('Settings that the engine never read are gone', async () => {
 const removed = {amqp: ['exchangeType', 'getMessageID', 'getCorrelationID', 'sharedSubscription', 'maxMessages', 'receiverMode', 'maxConcurrentSessions'], kafka: ['maxPollRecords'], basic: ['removeParameterQuotes']};
 for (const [type, operations] of [['amqp', ['receive', 'get', 'send', 'dead_letter']], ['kafka', ['receive', 'get', 'send']], ['basic', ['external_command']]])
  for (const operation of operations) for (const key of removed[type])
   assert.ok(!contract(type, operation).configuration.some(field => field.key === key), `${type} ${operation} ${key}`);
 const folder = new URL('../../backend/app/', import.meta.url), names = (await readdir(folder)).filter(name => name.endsWith('.py'));
 const engine = new Set((await Promise.all(names.map(name => readFile(new URL(name, folder), 'utf8')))).join('\n').match(/\w+/g));
 const reference = new Set(['sourceTopic', 'flatIdocInput', 'keySchemaSubject', 'valueSchemaSubject']);  // notes, a switch of the form, and names the engine builds
 for (const [type, operations] of Object.entries({amqp: ['receive', 'get', 'send', 'dead_letter'], kafka: ['receive', 'get', 'send'], pubsub: ['publish', 'subscribe'], snowflake: ['insert', 'query', 'update', 'delete', 'bulk_load'],
  sap: ['idoc_listener', 'idoc_parser', 'idoc_converter', 'idoc_reader', 'post_idoc', 'idoc_renderer', 'rfc_bapi_listener', 'invoke_rfc_bapi', 'reply_rfc_bapi', 'read_table', 'dynamic_connection', 'idoc_acknowledgment', 'idoc_confirmation']}))
  for (const operation of operations) for (const field of [...contract(type, operation).configuration, ...contract(type, operation).input]) {
   const key = field.key.split(/[.[]/)[0];
   assert.ok(engine.has(key) || reference.has(key), `${type} ${operation}: the engine never reads ${key}`);
  }
});
