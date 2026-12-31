import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { createRequire } from 'node:module';
import ts from 'typescript';

const require = createRequire(import.meta.url);
const source = fs.readFileSync(new URL('../src/TimerSchedule.tsx', import.meta.url), 'utf8');
const module = { exports: {} };
new Function('require', 'module', 'exports', ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.CommonJS, jsx: ts.JsxEmit.ReactJSX, target: ts.ScriptTarget.ES2022, esModuleInterop: true } }).outputText)(require, module, module.exports);
const { TimeZoneSelect, knownTimeZone, timeZoneNames, timerZone } = module.exports;
const React = require('react');
const { renderToStaticMarkup } = require('react-dom/server');
const html = config => renderToStaticMarkup(React.createElement(TimeZoneSelect, { config, set() {} }));

test('a cron schedule saved as local shows UTC, the zone it really uses', () => {
  assert.equal(timerZone({ scheduleMode: 'cron', timezone: 'local' }), 'UTC');
  assert.equal(timerZone({ scheduleMode: 'cron' }), 'UTC');
  assert.equal(timerZone({ scheduleMode: 'dateTime' }), 'local');
  assert.equal(timerZone({ scheduleMode: 'cron', timezone: 'Asia/Kolkata' }), 'Asia/Kolkata');
  assert.doesNotMatch(html({ scheduleMode: 'cron', timezone: 'local' }), /Machine local time/);
  assert.match(html({ timezone: 'local' }), /<option value="local" selected="">Machine local time/);
});

test('zones are offered by name, once each', () => {
  const names = timeZoneNames();
  for (const name of ['Asia/Kolkata', 'Europe/Berlin', 'America/New_York']) assert.equal(names.filter(item => item === name).length, 1);
  assert(!names.includes('Asia/Calcutta'));
});

test('a saved zone or expression that is not in the list stays selected', () => {
  assert.match(html({ timezone: '${properties.zone}' }), /<option value="\$\{properties.zone\}" selected="">/);
  assert.match(html({ timezone: 'Mars/Base' }), /aria-invalid="true".*Mars\/Base \(unknown\)/s);
});

test('only zones the engine can read are accepted', () => {
  for (const zone of [undefined, '', 'local', 'UTC', 'Europe/Berlin', '${properties.zone}']) assert(knownTimeZone(zone), String(zone));
  for (const zone of ['Mars/Base', '+05:30', 'not a zone']) assert(!knownTimeZone(zone), zone);
});
