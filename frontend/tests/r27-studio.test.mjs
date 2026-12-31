import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server, curl, placement;
before(async () => {
  server = await createServer({ configFile: false, root: fileURLToPath(new URL('..', import.meta.url)), server: { middlewareMode: true }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true, include: [] } });
  curl = await server.ssrLoadModule('/src/curlCommand.ts');
  placement = await server.ssrLoadModule('/src/activityPlacement.ts');
});
after(() => server.close());

const parse = text => curl.parseCurl(text);
const source = name => readFile(new URL(`../src/${name}`, import.meta.url), 'utf8');

test('the value of an option is not taken for the address', () => {
  for (const options of ['--max-redirs 5', '-D -', '-r 0-99', '--aws-sigv4 aws:amz:eu:s3', '--tls-max 1.2', '--noproxy "*"', '--an-option-of-tomorrow 5', '-K file.cfg']) {
    const request = parse(`curl ${options} https://api.example.com/orders`);
    assert.deepEqual([request.baseUrl, request.path], ['https://api.example.com', '/orders'], options);
  }
  assert.equal(parse('curl api.example.com/orders --max-redirs 5').baseUrl, 'http://api.example.com');
  assert.equal(parse('curl https://first.example.com https://second.example.com').baseUrl, 'https://first.example.com');
});

test('secrets in the address are left out and named', () => {
  for (const name of ['api_key', 'apikey', 'apiKey', 'access_token', 'accessToken', 'sig', 'X-Amz-Signature', 'client_secret', 'key', 'subscription-key', 'pwd']) {
    const request = parse(`curl 'https://api.example.com/x?${name}=KEEPOUT&page=2'`);
    assert.equal(request.query, `${name}=&page=2`, name);
    assert.ok(request.notes.some(note => note.includes(name) && note.includes('password property')), name);
  }
});

test('ordinary parameters stay', () => {
  const query = 'keyword=a&monkey=b&tokens=3&signed=1&pageKey=7&empty=&flag&secretary=x';
  const request = parse(`curl 'https://api.example.com/x?${query}'`);
  assert.equal(request.query, query);
  assert.deepEqual(request.notes, []);
});

test('secrets in a form or JSON body are left out, and the rest is unchanged', () => {
  const form = parse("curl https://a.example/token -d 'grant_type=client_credentials&client_id=me&client_secret=KEEPOUT&key=7'");
  assert.equal(form.body, 'grant_type=client_credentials&client_id=me&client_secret=&key=7');
  const json = parse(`curl https://a.example --json '{ "user": "me",  "password" : "KEEP\\"OUT", "key": "7", "n": {"apiKey":"KEEPOUT"}, "note": "a password: \\"x\\"" }'`);
  assert.equal(json.body, '{ "user": "me",  "password" : "", "key": "7", "n": {"apiKey":""}, "note": "a password: \\"x\\"" }');
  assert.deepEqual(JSON.parse(json.body).note, 'a password: "x"');
  assert.ok(!JSON.stringify([form, json]).includes('KEEP'));
  assert.equal(json.notes.length, 2);
});

test('-G and --url-query add to the address, without their secrets', () => {
  assert.equal(parse("curl https://a.example/x?p=1 -G -d a=1 -d token=KEEPOUT").query, 'p=1&a=1&token=');
  assert.equal(parse("curl https://a.example/x --url-query 'q=a b' --url-query '+raw=1'").query, 'q=a+b&raw=1');
});

test('"Accept:" takes the header away; "Accept;" sends it empty', () => {
  assert.deepEqual(parse("curl https://a.example -H 'Accept:'").headers, []);
  assert.deepEqual(parse("curl https://a.example -H 'X-Empty;'").headers, [{ name: 'X-Empty', value: '' }]);
});

test('an activity is never placed where the canvas cannot scroll', () => {
  assert.deepEqual(placement.insideCanvas({ x: 515, y: -28.75 }), { x: 515, y: 8 });
  assert.deepEqual(placement.insideCanvas({ x: -40, y: 300 }), { x: 8, y: 300 });
  assert.deepEqual(placement.insideCanvas({ x: 20, y: 30 }), { x: 20, y: 30 });
});

test('every way to add an activity uses that place, and a loop keeps its title bar in reach', async () => {
  const main = await source('main.tsx');
  assert.match(main, /const addActivity = \(d: Def, place\?[^\n]*\n\s*const pos = place && \{ \.\.\.place, \.\.\.insideCanvas\(place\) \};/);
  assert.match(await source('loopCanvas.ts'), /const x = Math\.max\(0, Math\.min\([^\n]*y = Math\.max\(0, Math\.min\(/);
});

test('windows and messages of a project behind another tab are out of sight, with their state kept', async () => {
  const React = (await import('react')).default, { renderToStaticMarkup } = await import('react-dom/server');
  const { WorkspaceFront, useFrontStyle } = await server.ssrLoadModule('/src/workspaceFront.ts');
  const Window = () => React.createElement('div', { style: useFrontStyle({ width: 5 }) });
  const shown = front => renderToStaticMarkup(React.createElement(WorkspaceFront.Provider, { value: front }, React.createElement(Window)));
  assert.equal(shown(true), '<div style="width:5px"></div>');
  assert.equal(shown(false), '<div style="width:5px;display:none"></div>');
  assert.equal(renderToStaticMarkup(React.createElement(Window)), '<div style="width:5px"></div>');
  for (const name of ['ModalLayer.tsx', 'ViewportMenu.tsx', 'StudioNotice.tsx', 'RuntimeStatus.tsx']) assert.match(await source(name), /useFrontStyle\(/, name);
  assert.equal((await source('main.tsx')).match(/<WorkspaceFront\.Provider value=/g).length, 2);
});

test('a canvas without room shows no overview map instead of a negative size', async () => {
  assert.match(await source('CanvasOverview.tsx'), /if \(!view \|\| view\.height < 90 \|\| view\.width < 120\) return null;/);
});
