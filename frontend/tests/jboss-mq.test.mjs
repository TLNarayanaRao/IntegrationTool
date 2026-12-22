import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const read = path => readFile(new URL(path, import.meta.url), 'utf8');
const load = async path => {
  const compiled = ts.transpileModule(await read(path), { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return import('data:text/javascript;base64,' + Buffer.from(compiled.replace(/^import .*activityIconUrl.*$/m, 'const activityIconUrl = x => x;')).toString('base64'));
};
const jboss = await load('../src/jbossMq.ts');
const icons = await load('../src/studioIcons.ts');
const WILDFLY = 'JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)';

test('JBoss presets match the runtime presets', async () => {
  const bridge = await read('../../backend/app/java_bridge.py');
  for (const [provider, preset] of Object.entries(jboss.JBOSS_PROVIDERS)) {
    const block = bridge.slice(bridge.indexOf(`"${provider}": {`));
    assert.ok(block.length < bridge.length, `${provider} is a runtime preset`);
    for (const key of ['jndiContextFactory', 'jndiProviderUrl', 'connectionFactory']) {
      assert.match(block.slice(0, block.indexOf('},')), new RegExp(`"${key}": "${preset[key].replace(/[.*+?^${}()|[\]\\/]/g, '\\$&')}"`), `${provider} ${key}`);
    }
  }
  assert.deepEqual(jboss.JMS_PROVIDER_OPTIONS, ['Generic JMS 2.0', ...Object.keys(jboss.JBOSS_PROVIDERS)]);
  // The connection fields in main.tsx list the same providers (inlined: tests and docs evaluate them alone).
  const main = await read('../src/main.tsx');
  const options = main.match(/\{ key: "provider", label: "JMS provider", options: (\[[^\]]+\])/);
  assert.deepEqual(JSON.parse(options[1]), jboss.JMS_PROVIDER_OPTIONS);
  for (const provider of Object.keys(jboss.JBOSS_PROVIDERS)) assert.ok(provider.startsWith('JBoss'), provider);
});

test('choosing a JBoss provider fills JNDI settings but keeps typed values', () => {
  const blank = jboss.applyJmsProvider({ connectionFactoryType: 'Direct', connectionFactory: 'ConnectionFactory' }, WILDFLY);
  assert.equal(blank.connectionFactoryType, 'JNDI');
  assert.equal(blank.jndiContextFactory, 'org.wildfly.naming.client.WildFlyInitialContextFactory');
  assert.equal(blank.jndiProviderUrl, 'http-remoting://localhost:8080');
  assert.equal(blank.connectionFactory, 'jms/RemoteConnectionFactory');
  const typed = jboss.applyJmsProvider({ jndiProviderUrl: 'http-remoting://jboss-qa:8080' }, WILDFLY);
  assert.equal(typed.jndiProviderUrl, 'http-remoting://jboss-qa:8080');
  // Switching between JBoss versions replaces the previous preset values.
  const legacy = jboss.applyJmsProvider(blank, 'JBoss AS 4/5 (JBoss MQ)');
  assert.equal(legacy.jndiContextFactory, 'org.jnp.interfaces.NamingContextFactory');
  assert.equal(legacy.jndiProviderUrl, 'jnp://localhost:1099');
  assert.equal(legacy.connectionFactory, 'ConnectionFactory');
  // A generic provider changes nothing else.
  assert.deepEqual(jboss.applyJmsProvider({ serverUrl: 'tcp://b:61616' }, 'Generic JMS 2.0'), { serverUrl: 'tcp://b:61616', provider: 'Generic JMS 2.0' });
});

test('new activities pick a connection of their own kind', () => {
  const generic = { id: 'g', type: 'jms', config: { provider: 'Generic JMS 2.0' } };
  const wildfly = { id: 'w', type: 'jms', config: { provider: WILDFLY } };
  assert.equal(jboss.preferredJmsConnection([generic, wildfly], true)?.id, 'w');
  assert.equal(jboss.preferredJmsConnection([wildfly, generic], false)?.id, 'g');
  assert.equal(jboss.preferredJmsConnection([generic], true), undefined);
  assert.equal(jboss.preferredJmsConnection([wildfly], false)?.id, 'w');
});

test('the palette has JBoss MQ send and receive activities with their own icons', async () => {
  const main = await read('../src/main.tsx');
  const block = main.slice(main.indexOf('name: "JBoss MQ"'), main.indexOf('name: "Kafka"'));
  for (const label of ['JBoss MQ Receive Message', 'JBoss MQ Send Message', 'JBoss MQ Get Queue Message', 'JBoss MQ Request Reply', 'JBoss MQ Reply', 'JBoss MQ Wait for Request']) assert.ok(block.includes(label), label);
  assert.match(block, /type: "jms", operation, label, asset, variant: "jboss"/);
  for (const asset of block.matchAll(/"(jboss-[a-z-]+\.svg)"/g)) await read(`../src/assets/activity-icons/${asset[1]}`);
  // Canvas icon and heading follow the variant.
  const catalog = new Map([['jms', [
    { type: 'jms', operation: 'send_message', label: 'JMS Send Message', asset: 'jms-send.svg' },
    { type: 'jms', operation: 'send_message', label: 'JBoss MQ Send Message', asset: 'jboss-send.svg', variant: 'jboss' },
  ]]]);
  const send = { type: 'jms', config: { operation: 'send_message' } };
  assert.equal(icons.activityIconAsset(send, catalog), 'jms-send.svg');
  assert.equal(icons.activityIconAsset({ ...send, config: { ...send.config, variant: 'jboss' } }, catalog), 'jboss-send.svg');
  assert.equal(icons.builtInActivityLabel({ ...send, config: { ...send.config, variant: 'jboss' } }, catalog), 'JBoss MQ Send Message');
});
