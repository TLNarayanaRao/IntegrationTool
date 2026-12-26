import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { after, test } from 'node:test';
import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false, ws: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const { default: PropertyField, PropertyContext, literalSettings, numberSetting, propertyResolution } = await vite.ssrLoadModule('/src/PropertyField.tsx');
const read = path => readFile(new URL(path, import.meta.url), 'utf8');
const properties = [
  { key: 'api.host', value: 'dev.example.org', data_type: 'string' }, { key: 'api.timeout', value: 30, data_type: 'integer' },
  { key: 'api.key', value: 'typed-secret', data_type: 'password' }, { key: 'limits', value: { max: 5 }, data_type: 'json' },
];
const render = props => renderToStaticMarkup(createElement(PropertyContext.Provider, { value: { properties } },
  createElement(PropertyField, { label: 'Accept', name: 'accept', value: '', onChange() {}, ...props })));

test('text, number, date and long text settings all offer the environment properties', () => {
  for (const type of ['text', 'number', 'textarea', 'datetime-local']) {
    const html = render({ type });
    assert.match(html, /Browse environment properties for Accept/, type);
    assert.match(html, type === 'textarea' ? /<textarea/ : new RegExp(`type="${type}"`), type);
  }
  // The list is built when it opens: many settings times many properties would be slow.
  assert.doesNotMatch(render({}), /api\.host/);
  assert.doesNotMatch(render({ readOnly: true }), /Browse environment/);
  assert.doesNotMatch(render({ name: 'schemaText', type: 'textarea' }), /Browse environment/);
  // A number box has to show an expression, so it turns into a text box.
  assert.match(render({ type: 'number', value: '${properties.api.timeout}' }), /type="text"/);
});

test('a number setting stays a number, keeps an expression and never becomes NaN', () => {
  assert.equal(numberSetting('30'), 30);
  assert.equal(numberSetting('0'), 0);
  assert.equal(numberSetting(''), undefined);
  assert.equal(numberSetting('', ''), '');
  assert.equal(numberSetting('{properties.x}'), undefined);
  assert.equal(numberSetting('${properties.api.time'), '${properties.api.time');
});

test('the value used in this environment is shown, a missing name is reported and a secret is not', () => {
  assert.equal(propertyResolution('plain', properties), undefined);
  assert.equal(propertyResolution('${vars.x}', properties), undefined);
  assert.equal(propertyResolution('${properties.api.host}', properties).text, 'api.host = dev.example.org');
  assert.equal(propertyResolution('${properties.limits.max}', properties).text, 'limits.max = 5');
  assert.equal(propertyResolution('https://${properties.api.host}/v1', properties).text, '= https://dev.example.org/v1');
  assert.equal(propertyResolution('${properties.nowhere}', properties).missing, true);
  assert.doesNotMatch(render({ value: '${properties.api.key}' }), /typed-secret/);
  assert.equal(propertyResolution('Bearer ${properties.api.key}', properties), undefined);
  assert.match(render({ value: '${properties.nowhere}' }), /role="alert"[^>]*>No property named nowhere/);
});

test('settings without a picker are the ones the runtime takes literally', async () => {
  const runtime = await read('../../backend/app/runtime.py');
  const keys = [...runtime.match(/literal_keys = \{([^}]+)\}/)[1].matchAll(/'(\w+)'/g)].map(match => match[1]);
  assert.deepEqual([...literalSettings].sort(), keys.sort());
});

test('Configuration has no text box without a property picker', async () => {
  const editor = await read('../src/ActivityEditor.tsx');
  const field = editor.slice(editor.indexOf('function FieldEditor('), editor.indexOf('function useSourcePaneWidth('));
  assert.deepEqual([...field.matchAll(/<(?:input|textarea)[^>]*/g)].map(match => match[0]).filter(tag => !/type="checkbox"/.test(tag.replaceAll('\n', ' '))), []);
  const panels = await read('../src/ActivityPanels.tsx');
  for (const name of ['dynamicTaskId', 'scheduledDateTime', 'interval', 'cronExpression', 'maxOutputSizeKb', 'defaultValue']) assert.match(panels, new RegExp(`<PropertyField[^>]*name="${name}"`), name);
});
