import assert from 'node:assert/strict';
import test, { after } from 'node:test';
import { createServer } from 'vite';

const vite = await createServer({ appType: 'custom', logLevel: 'silent', server: { middlewareMode: true, hmr: false }, optimizeDeps: { noDiscovery: true } });
after(() => vite.close());
const load = name => vite.ssrLoadModule(`/src/${name}`);
const { NOTE_COLORS, NOTE_LIMITS, NOTE_PAPER, addNote, changeNote, cleanNote, freeNotePlace, normalizeNotes, noteLines, noteTitle, notesFull, removeNote } = await load('taskNotes.ts');
const { taskPictureSvg } = await load('taskPicture.ts');
const { designDocument } = await load('designDocument.ts');
const { projectSearchIndex, projectSearchKinds } = await load('projectSearch.ts');
const { buildVersionTree } = await load('versionTree.ts');
const { diffProjects } = await load('projectVersions.ts');
const { copyTask } = await load('copyTask.ts');

const task = () => ({ id: 't', name: 'Load', kind: 'subtask', activities: [{ id: 'Start', name: 'Start', type: 'start', config: {}, position: { x: 80, y: 150 } }], transitions: [], groups: [] });

test('a note gets usable values whatever a file supplies', () => {
  assert.deepEqual(cleanNote({ id: 'n' }), { id: 'n', text: '', x: 80, y: 80, width: 200, height: 110, color: 'yellow' });
  assert.deepEqual(cleanNote({ id: 'n', text: 5, x: -10, y: 'abc', width: 1, height: 1e9, color: 'red' }),
    { id: 'n', text: '', x: 0, y: 80, width: NOTE_LIMITS.minWidth, height: NOTE_LIMITS.maxHeight, color: 'yellow' });
  for (const bad of [NaN, Infinity, null, '', {}, []]) assert.equal(cleanNote({ id: 'n', x: bad }).x, 80, String(bad));
  assert.equal(cleanNote({ id: 'n', x: '15.6' }).x, 16);
  assert.equal(cleanNote({ id: 'n', text: 'a'.repeat(9000) }).text.length, NOTE_LIMITS.text);
});

test('a note from the menu covers no activity and no other note', () => {
  const end = { position: { x: 400, y: 100 } }, clear = (note, box, width = 110, height = 100) =>
    note.x >= box.x + width || note.x + 200 <= box.x || note.y >= box.y + height || note.y + 110 <= box.y;
  assert.deepEqual(freeNotePlace({ activities: [] }, { x: 300, y: 90 }), { x: 300, y: 90 });
  assert.deepEqual(freeNotePlace({ activities: [{}] }, { x: -30, y: -5 }), { x: 0, y: 0 });
  let current = { ...task(), activities: [end] };
  for (let number = 0; number < 5; number++) current = addNote(current, `n${number}`, freeNotePlace(current, { x: 380, y: 90 }));
  current.notes.forEach((note, index) => {
    assert.ok(clear(note, end.position), `note ${index} covers the activity`);
    for (const other of current.notes.slice(index + 1)) assert.ok(clear(note, other, other.width, other.height), `note ${index} covers ${other.id}`);
  });
  const crowded = { activities: Array.from({ length: 900 }, (_, index) => ({ position: { x: index % 30 * 60, y: Math.floor(index / 30) * 60 } })) };
  assert.deepEqual(freeNotePlace(crowded, { x: 700, y: 700 }), { x: 700, y: 700 });
});

test('a project without notes stays as it is', () => {
  for (const value of [undefined, null, [], {}, 'x', [null, 3, 'text']]) assert.equal(normalizeNotes(value), undefined);
});

test('ids are filled in and made unique', () => {
  assert.deepEqual(normalizeNotes([{ text: 'a' }, { text: 'b' }, { id: 'note-2' }, { id: 'x' }, { id: 'x' }]).map(note => note.id), ['note', 'note-2', 'note-2-2', 'x', 'x-2']);
});

test('no more notes are kept than the backend accepts', () => {
  const many = Array.from({ length: 300 }, (_, index) => ({ id: `n${index}` }));
  assert.equal(normalizeNotes(many).length, NOTE_LIMITS.count);
  const full = { ...task(), notes: normalizeNotes(many) };
  assert.equal(notesFull(full), true);
  assert.equal(addNote(full, 'more', { x: 1, y: 1 }), full);
});

test('adding does not change the original and does not hide a note', () => {
  const start = task(), one = addNote(start, 'a', { x: 100, y: 100 }), two = addNote(one, 'b', { x: 104, y: 96 }), three = addNote(two, 'c', { x: 100, y: 100 });
  assert.equal(start.notes, undefined);
  assert.deepEqual(one.notes.map(note => [note.x, note.y]), [[100, 100]]);
  const places = three.notes.map(note => `${note.x},${note.y}`);
  assert.equal(new Set(places).size, 3);
  assert.notEqual(places[1], places[0]);
});

test('a new note takes the colour used last', () => {
  const blue = changeNote(addNote(task(), 'a', { x: 0, y: 0 }), 'a', { color: 'blue' });
  assert.equal(addNote(blue, 'b', { x: 300, y: 0 }).notes[1].color, 'blue');
  assert.equal(addNote(blue, 'b', { x: 300, y: 0 }, 'pink').notes[1].color, 'pink');
});

test('a change that changes nothing keeps the same task, so Undo gets no empty step', () => {
  const start = addNote(task(), 'a', { x: 10, y: 10 });
  assert.equal(changeNote(start, 'a', { x: 10 }), start);
  assert.equal(changeNote(start, 'a', { x: 10.2 }), start);
  assert.equal(changeNote(start, 'missing', { x: 99 }), start);
  assert.equal(removeNote(start, 'missing'), start);
  assert.notEqual(changeNote(start, 'a', { text: 'x' }), start);
});

test('text, place, size and colour change within the limits', () => {
  const start = addNote(task(), 'a', { x: 10, y: 10 });
  const next = changeNote(start, 'a', { text: 'Why?', x: -5, width: 9999, height: 2, color: 'green' }).notes[0];
  assert.deepEqual(next, { id: 'a', text: 'Why?', x: 0, y: 10, width: NOTE_LIMITS.maxWidth, height: NOTE_LIMITS.minHeight, color: 'green' });
  assert.equal(start.notes[0].text, '');
});

test('removing the last note removes the list', () => {
  const two = addNote(addNote(task(), 'a', { x: 0, y: 0 }), 'b', { x: 300, y: 0 });
  assert.deepEqual(removeNote(two, 'a').notes.map(note => note.id), ['b']);
  assert.equal('notes' in removeNote(removeNote(two, 'a'), 'b'), false);
});

test('titles are one short line', () => {
  assert.equal(noteTitle({ text: '  Ask\n the  owner ' }), 'Ask the owner');
  assert.equal(noteTitle({ text: ' \n ' }), '(empty)');
  assert.equal(noteTitle({}), '(empty)');
  assert.equal(noteTitle({ text: 'x'.repeat(50) }).length, 40);
});

test('lines of a picture fit the note and keep every word', () => {
  const note = { ...cleanNote({ id: 'n', width: 200, height: 300 }), text: 'The partner sends the file twice, so duplicates are dropped here.\n\nOwner: finance' };
  const lines = noteLines(note);
  assert.ok(lines.length > 3);
  assert.ok(lines.every(line => line.length <= Math.floor(180 / 6.1)));
  assert.equal(lines.join(' ').replace(/\s+/g, ' '), note.text.replace(/\s+/g, ' '));
  assert.ok(lines.includes(''));
});

test('a long word is broken and too much text ends in an ellipsis', () => {
  const small = { ...cleanNote({ id: 'n', width: 120, height: 64 }), text: 'https://example.test/a/very/long/address/without/spaces '.repeat(5) };
  const lines = noteLines(small);
  assert.equal(lines.length, 2);
  assert.ok(lines.at(-1).endsWith('…'));
  assert.deepEqual(noteLines({ ...small, text: '' }), []);
});

test('every colour has light paper with readable dark text', () => {
  const light = hex => [1, 3, 5].map(at => parseInt(hex.slice(at, at + 2), 16) / 255).map(part => part <= .03928 ? part / 12.92 : ((part + .055) / 1.055) ** 2.4)
    .reduce((sum, part, index) => sum + part * [.2126, .7152, .0722][index], 0);
  for (const color of NOTE_COLORS) for (const ink of ['#22303b', '#5b6872'])
    assert.ok((light(NOTE_PAPER[color][0]) + .05) / (light(ink) + .05) >= 4.5, `${ink} on ${color}`);
});

test('the task picture shows notes and makes room for them', () => {
  const base = { name: 'Load', activities: [{ id: 'a', name: 'Start', position: { x: 80, y: 150 }, icon: '' }], transitions: [], loops: [] };
  const plain = taskPictureSvg(base), noted = taskPictureSvg({ ...base, notes: [cleanNote({ id: 'n', text: 'a <b> & c', x: 900, y: 600, color: 'pink' })] });
  assert.ok(noted.width > plain.width + 600 && noted.height > plain.height + 400);
  assert.ok(noted.svg.includes('a &#60;b&#62; &#38; c'));
  assert.ok(noted.svg.includes(NOTE_PAPER.pink[0]));
  assert.equal(taskPictureSvg({ ...base, notes: [] }).svg, plain.svg);
});

test('the design document lists written notes only', () => {
  const page = notes => designDocument({ name: 'P', tasks: [{ ...task(), notes }] }, new Date(0));
  assert.ok(page([{ text: 'Check <this>' }, { text: ' ' }]).includes('<h3>Notes</h3><ul><li class="note">Check &#60;this&#62;</li></ul>'));
  assert.equal(page([{ text: ' ' }]), page(undefined));
});

test('project search finds a note and opens its task', () => {
  const project = { tasks: [{ ...task(), notes: [cleanNote({ id: 'n', text: 'Ask\nfinance' }), cleanNote({ id: 'e' })] }], resources: [], schemas: [], properties: {}, active_environment: 'local' };
  const rows = projectSearchIndex(project, {}).filter(row => row.kind === 'Note');
  assert.deepEqual(rows.map(row => [row.name, row.location]), [['Ask finance', { kind: 'task', id: 't' }]]);
  assert.ok(projectSearchKinds.includes('Note'));
});

test('the version history names the note', () => {
  const project = notes => ({ id: 'p', name: 'P', tasks: [{ ...task(), ...(notes ? { notes } : {}) }], resources: [], schemas: [], properties: {} });
  const one = cleanNote({ id: 'n', text: 'Ask finance' });
  const actions = (before, next) => JSON.stringify(buildVersionTree(diffProjects(project(before), project(next))));
  assert.match(actions(undefined, [one]), /Note “Ask finance” added/);
  assert.match(actions([one], [{ ...one, x: 300 }]), /Note “Ask finance” changed/);
  assert.match(actions([one], undefined), /Note “Ask finance” removed/);
});

test('a copied task has its own notes', () => {
  const source = addNote(task(), 'a', { x: 0, y: 0 }), copy = copyTask(source, 'u', 'Load 2');
  copy.notes[0].text = 'changed';
  assert.equal(source.notes[0].text, '');
});
