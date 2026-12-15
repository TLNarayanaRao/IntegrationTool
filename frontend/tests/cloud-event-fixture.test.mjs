import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/cloudEventFixture.ts', import.meta.url), 'utf8');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext } }).outputText;
const { createCloudEventFixture, fixtureHttpRequest, MAX_EVENT_DATA_BYTES } = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);

const metadata = { id: 'evt-1001', source: '/orders', type: 'com.example.order.created' };

test('structured and binary fixtures preserve the same event ID and exact JSON data', () => {
  const data = '{"id":12345678901234567890,"amount":0.00000000000000000001}';
  const { structured, binary } = createCloudEventFixture(metadata, data);
  assert.deepEqual(structured.headers, [['Content-Type', 'application/cloudevents+json']]);
  assert.ok(structured.body.includes(data));
  assert.equal(JSON.parse(structured.body).id, metadata.id);
  assert.equal(JSON.parse(structured.body).datacontenttype, 'application/json');
  assert.equal(binary.body, data);
  assert.deepEqual(Object.fromEntries(binary.headers), {
    'Content-Type': 'application/json', 'ce-specversion': '1.0', 'ce-id': metadata.id,
    'ce-source': metadata.source, 'ce-type': metadata.type,
  });
});

test('distinguishes an absent event body from a JSON null', () => {
  const absent = createCloudEventFixture(metadata, ' ');
  assert.equal('data' in JSON.parse(absent.structured.body), false);
  assert.equal('Content-Type' in Object.fromEntries(absent.binary.headers), false);
  assert.equal(absent.binary.body, '');
  const present = createCloudEventFixture(metadata, 'null');
  assert.equal(JSON.parse(present.structured.body).data, null);
  assert.equal(present.binary.body, 'null');
});

test('percent encodes CloudEvents HTTP metadata and generates a runnable request template', () => {
  const subject = '100% "café" 😀';
  const fixture = createCloudEventFixture({ ...metadata, subject, source: '/orders/a%20b' }, '[]');
  assert.equal(JSON.parse(fixture.structured.body).subject, subject);
  const request = fixtureHttpRequest(fixture.binary);
  assert.ok(request.startsWith('@endpoint = https://example.invalid/events\n\nPOST {{endpoint}}\n'));
  assert.match(request, /ce-source: \/orders\/a%2520b/);
  assert.match(request, /ce-subject: 100%25%20%22caf%C3%A9%22%20%F0%9F%98%80\n\n\[\]/);
});

test('rejects invalid metadata, invalid JSON and oversized payloads', () => {
  for (const value of [{ id: ' ' }, { subject: 'line\nbreak' }, { type: '\uD800' }, { source: 'http://[' }, { source: '/bad%q' }]) {
    assert.throws(() => createCloudEventFixture({ ...metadata, ...value }, '{}'));
  }
  assert.throws(() => createCloudEventFixture(metadata, '{broken'), /valid JSON/);
  assert.throws(() => createCloudEventFixture(metadata, `"${'é'.repeat(MAX_EVENT_DATA_BYTES / 2)}"`), /1 MiB/);
});
