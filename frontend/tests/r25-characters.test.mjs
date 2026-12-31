import assert from 'node:assert/strict';
import test, { after } from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const { decodeText, readTextFile } = await load('textFile.ts');
const { validateMapping } = await load('mappingValidation.ts');
const { mappingCompletionPaths } = await load('ActivityEditor.tsx');
const { cleanNote, noteTitle } = await load('taskNotes.ts');

const SPECIAL = 'Grüße € “x” 😀👨‍👩‍👧🇮🇳 नमस्ते 日本𠮷 e\u0301 \u200f\u2028end';
const utf16 = (text, little = true, mark = true) => {
  const all = (mark ? '\ufeff' : '') + text, bytes = new Uint8Array(all.length * 2), view = new DataView(bytes.buffer);
  for (let index = 0; index < all.length; index++) view.setUint16(index * 2, all.charCodeAt(index), little);
  return bytes.buffer;
};
const latin = text => Uint8Array.from(text, character => character.charCodeAt(0)).buffer;

test('a chosen file is read in the encoding it was written in', async () => {
  const utf8 = new TextEncoder().encode(SPECIAL);
  assert.equal(decodeText(utf8.buffer), SPECIAL);
  assert.equal(decodeText(new TextEncoder().encode('\ufeff' + SPECIAL).buffer), SPECIAL);
  assert.equal(await readTextFile(new Blob([SPECIAL])), SPECIAL);
  for (const little of [true, false]) {
    assert.equal(decodeText(utf16(SPECIAL, little)), SPECIAL);
    assert.equal(decodeText(utf16('{"a":"😀"}', little, false)), '{"a":"😀"}');
  }
  assert.equal(decodeText(latin('Gr\xfc\xdfe \x80 \x93x\x94')), 'Grüße € “x”', 'Windows-1252');
  assert.equal(decodeText(latin('<?xml version="1.0" encoding="iso-8859-2"?><a>\xb3</a>')).at(-5), 'ł');
  assert.match(decodeText(new TextEncoder().encode('<?xml version="1.0" encoding="utf-16"?><a>é</a>').buffer), /é/, 'a wrong declaration');
  assert.match(decodeText(latin('<?xml version="1.0" encoding="no-such"?><a>\xe9</a>')), /é/, 'an unknown declaration');
  for (const text of ['', 'a', '{}', '7']) assert.equal(decodeText(latin(text)), text);
});

const names = ['größe', '名前', 'e\u0301', 'नाम', 'smile😀', 'thumb👍🏽', 'family👨‍👩‍👧', 'price€', 'first name', 'a&b', 'a/b', 'a+b', "o'neil", 'x"y', 'a(b)', '#tag', '@id', 'a-b', '1st'];
const paths = ['input', 'last', 'Start', ...names.map(name => `Start.${name}`), 'Start.item', 'Start.item.größe'];

test('a field can be mapped whatever its name contains', () => {
  for (const name of names) assert.equal(validateMapping('${Start.' + name + '}', 'string', paths), '', name);
  for (const name of names.filter(item => !/["'()]/.test(item))) assert.equal(validateMapping('upper-case(${Start.' + name + '})', 'string', paths), '', name);
  assert.equal(validateMapping('${Start.item[0].größe}', 'string', paths), '');
  for (const path of ['./größe', './नाम/名前', '../smile😀']) assert.equal(validateMapping(path, 'string', paths), '', path);
});

test('mistakes are still found', () => {
  for (const text of ['${Start.größ}', '${Start.smile}', '${Start.a + 1}', '${Start.first nam}', '${}', '${Start..x}', '${Start.item[x]}', '${ä.b}', "${Start.o'nei}", 'Hello 😀'])
    assert.notEqual(validateMapping(text, 'string', paths), '', text);
});

test('constants keep every character', () => {
  assert.equal(validateMapping(JSON.stringify(SPECIAL), 'string', paths), '');
  assert.equal(validateMapping(`concat("${'😀'}", ./größe)`, 'string', paths), '');
});

test('shortened text never ends in half an emoji', () => {
  const text = 'a'.repeat(3999) + '😀';
  assert.equal(cleanNote({ id: 'n', text }).text, 'a'.repeat(3999));
  for (let size = 1; size < 12; size++) assert.doesNotThrow(() => encodeURIComponent(noteTitle({ text: 'ab😀😀😀😀😀😀' }, size)));
  assert.ok(mappingCompletionPaths([]).includes('input'));
});
