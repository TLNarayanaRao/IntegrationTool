import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import test from 'node:test';

const editor = readFileSync(new URL('../src/ActivityEditor.tsx', import.meta.url), 'utf8');

test('Parse/Render Data help matches the r13 runtime behaviour', () => {
  // Fault types Build Catch offers must stay the ones data_formats.py raises.
  for (const fault of ['ParseDataException', 'RenderDataException', 'XMLParseException', 'XMLRenderException',
                       'JSONParserException', 'JSONRenderException']) assert.ok(editor.includes(`"${fault}"`), fault);
  assert.match(editor, /Record 3 \(line 4\): field 'qty': invalid integer 'x'/);
  assert.match(editor, /no 1_000 or thousands separators/);
  assert.match(editor, /render as true\/false/);
  assert.match(editor, /invalid element name or a control character XML 1\.0 does not allow/);
});
