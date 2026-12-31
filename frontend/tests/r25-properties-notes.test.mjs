import assert from 'node:assert/strict';
import test, { after } from 'node:test';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const { NOTE_FONT, addNote, changeNote, cleanNote, noteFont, noteLines, normalizeNotes } = await load('taskNotes.ts');
const { taskPictureSvg } = await load('taskPicture.ts');
const { designDocument } = await load('designDocument.ts');
const { default: CanvasNotes } = await load('CanvasNotes.tsx');
const { default: ActivityEditor } = await load('ActivityEditor.tsx');

const at = { x: 0, y: 0 };
const start = { id: 'Start', name: 'Start', type: 'start', config: {}, position: at };
const log = { id: 'Log', name: 'Log', type: 'log', config: { inputMappings: {} }, position: at };
const sub = { id: 'main', name: 'Main', kind: 'subtask', activities: [start, log], transitions: [{ source: 'Start', target: 'Log' }], groups: [] };
const caller = { id: 'caller', name: 'Caller', kind: 'starter', transitions: [], groups: [], activities: [{ id: 'Call', name: 'Call', type: 'call_task', position: at, config: { taskId: 'main',
  inputMappings: { '$properties.0.name': 'orderId', '$properties.0.value': '${input.id}', '$properties.1.name': 'region', '$properties.1.value': 'EU' } } }] };
const editor = (task, tasks, node = start, tab = 'output') => renderToStaticMarkup(React.createElement(ActivityEditor, { tab, node, task, tasks, resources: [], schemas: [], properties: [], update() {} }));

test('Start lists the properties its callers send on the Output tab', () => {
  const html = editor(sub, [sub, caller]);
  for (const text of ['Initial task payload', 'Properties from the caller', 'orderId', 'region', '${context.properties.orderId}']) assert.ok(html.includes(text), text);
});

test('the Output tab says so when nobody sends properties', () => {
  const html = editor(sub, [sub]);
  assert.match(html, /Properties from the caller/);
  assert.match(html, /No caller in this project sends properties yet/);
});

test('every Start shows them, other activities do not', () => {
  assert.match(editor({ ...sub, kind: 'starter' }, [sub]), /Properties from the caller/);
  assert.doesNotMatch(editor(sub, [sub, caller], log), /Properties from the caller/);
});

test('the design document names the properties of a Sub Task', () => {
  assert.match(designDocument({ name: 'P', tasks: [sub, caller], resources: [], properties: {} }), /Properties from callers: orderId, region/);
  assert.doesNotMatch(designDocument({ name: 'P', tasks: [sub], resources: [], properties: {} }), /Properties from callers/);
});

test('the text size of a note is kept, limited and only stored when it was changed', () => {
  assert.equal('fontSize' in cleanNote({ id: 'n' }), false);
  assert.equal(cleanNote({ id: 'n', fontSize: 500 }).fontSize, NOTE_FONT.max);
  assert.equal(cleanNote({ id: 'n', fontSize: 1 }).fontSize, NOTE_FONT.min);
  assert.equal(normalizeNotes([{ id: 'n', fontSize: 20 }])[0].fontSize, 20);
  const task = addNote({ ...sub }, 'a', { x: 5, y: 5 }), larger = changeNote(task, 'a', { fontSize: 18 });
  assert.equal(noteFont(task.notes[0]), NOTE_FONT.normal);
  assert.equal(larger.notes[0].fontSize, 18);
  const back = changeNote(larger, 'a', { fontSize: NOTE_FONT.normal });
  assert.notEqual(back, larger, 'going back to the normal size is a change');
  assert.equal('fontSize' in back.notes[0], false);
  assert.equal(addNote(larger, 'b', { x: 400, y: 5 }).notes[1].fontSize, 18, 'a new note takes the size used last');
});

test('a picture uses the text size and breaks lines for it', () => {
  const note = cleanNote({ id: 'n', text: 'one two three four five six seven', width: 200, height: 400 });
  assert.ok(noteLines({ ...note, fontSize: 30 }).length > noteLines(note).length);
  const svg = taskPictureSvg({ name: 'T', activities: [{ id: 'a', name: 'A', position: at }], transitions: [], loops: [], notes: [{ ...note, fontSize: 30 }] }).svg;
  assert.match(svg, /font-size:29px/);
});

test('a note is a label with the text, and + and - for the size', () => {
  const props = { zoom: 1, onFocused() {}, onChange() {}, onRemove() {} };
  const note = cleanNote({ id: 'n', text: 'Ask the owner 😀' });
  const html = renderToStaticMarkup(React.createElement(CanvasNotes, { ...props, notes: [note] }));
  assert.match(html, /note-label[^>]*>.*Ask the owner 😀/);
  assert.match(html, /aria-label="Smaller text"/);
  assert.match(html, /aria-label="Larger text"/);
  assert.match(html, /--note-font:14px/);
  assert.match(renderToStaticMarkup(React.createElement(CanvasNotes, { ...props, notes: [cleanNote({ id: 'n', fontSize: 40 })] })), /<button[^>]*aria-label="Larger text"[^>]*disabled/);
  assert.match(renderToStaticMarkup(React.createElement(CanvasNotes, { ...props, notes: [cleanNote({ id: 'n' })] })), /note-label.*<span>Note<\/span>/);
  assert.doesNotMatch(renderToStaticMarkup(React.createElement(CanvasNotes, { ...props, readOnly: true, notes: [note] })), /Larger text/);
});
