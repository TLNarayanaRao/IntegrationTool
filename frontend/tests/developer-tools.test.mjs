import assert from 'node:assert/strict';
import { createHmac, createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const source = await readFile(new URL('../src/developerTools.ts', import.meta.url), 'utf8');
assert.doesNotMatch(source, /^\s*import\s/m, 'developerTools.ts stays import-free');
assert.doesNotMatch(source, /\bfetch\s*\(|XMLHttpRequest|sendBeacon|WebSocket/, 'helpers never send data anywhere');
const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
const tools = await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`);
const { JsonNumber, parseJson, formatJson, canonicalNumber, base64ToBytes, bytesToBase64, describeDuration, decodeJwt,
  encodeText, decodeText, hashText, parseInstant, zoneOffset, convertInstant, explainCron, parseXml, xmlToJson, jsonToXml,
  toYaml, parseYaml, parseDocument, convertDocument, inferJsonSchema, testRegex, diffJson } = tools;
const plain = value => JSON.parse(formatJson(value, 0));
const b64url = value => Buffer.from(JSON.stringify(value)).toString('base64url');

test('lossless JSON parsing keeps exact numbers and rejects duplicates', () => {
  const value = parseJson('{"id":12345678901234567890,"amount":0.10,"list":[1e3,-0,true,null,"é\\u00e9"]}');
  assert.ok(value.id instanceof JsonNumber);
  assert.equal(formatJson(value, 0), '{"id":12345678901234567890,"amount":0.10,"list":[1e3,-0,true,null,"éé"]}');
  assert.equal(formatJson(parseJson('{"a":[],"b":{}}')), '{\n  "a": [],\n  "b": {}\n}');
  assert.throws(() => parseJson('{"a":1,"a":2}'), /Duplicate key "a"/);
  assert.throws(() => parseJson('{"a":1,}'), /line 1, column 8/);
  assert.throws(() => parseJson('[1] 2'), /Unexpected text/);
  assert.throws(() => parseJson('"\u0001"'), /Control character/);
  assert.throws(() => parseJson('['.repeat(600)), /too deep/);
  assert.equal(canonicalNumber('1.0'), canonicalNumber('1e0'));
  assert.equal(canonicalNumber('100'), canonicalNumber('1e2'));
  assert.notEqual(canonicalNumber('0.1'), canonicalNumber('0.10000000000000001'));
  assert.equal(canonicalNumber('-0.000'), '0');
});

test('Base64 helpers are binary safe and validate input', () => {
  const bytes = Uint8Array.from({ length: 256 }, (_, index) => index);
  assert.equal(bytesToBase64(bytes), Buffer.from(bytes).toString('base64'));
  assert.equal(bytesToBase64(bytes, true), Buffer.from(bytes).toString('base64url'));
  assert.deepEqual([...base64ToBytes(Buffer.from(bytes).toString('base64url'), true)], [...bytes]);
  assert.deepEqual([...base64ToBytes('YQ')], [97]);
  for (const bad of ['a', '@@@@', 'YQ=a']) assert.throws(() => base64ToBytes(bad), /valid Base64/);
});

test('JWT decoder explains times and warnings without verifying', () => {
  const now = 1_800_000_000;
  const claims = `{"sub":"order-service","exp":${now - 3700},"nbf":${now + 90},"iat":${now - 7200},"big":12345678901234567890}`;
  const token = `${b64url({ alg: 'HS256', typ: 'JWT' })}.${Buffer.from(claims).toString('base64url')}.c2ln`;
  const decoded = decodeJwt(`Bearer ${token}`, now);
  assert.equal(decoded.algorithm, 'HS256');
  assert.equal(plain(decoded.claims).sub, 'order-service');
  assert.equal(formatJson(decoded.claims.big), '12345678901234567890');
  assert.deepEqual(decoded.times.map(time => [time.claim, time.relative]),
    [['exp', '1 hour 1 minute ago'], ['nbf', 'in 1 minute 30 seconds'], ['iat', '2 hours ago']]);
  assert.equal(decoded.times[0].iso, new Date((now - 3700) * 1000).toISOString());
  assert.ok(decoded.warnings.some(item => /expired 1 hour 1 minute ago/.test(item)));
  assert.ok(decoded.warnings.some(item => /not valid for another/.test(item)));
  assert.match(decoded.note, /not verified/);
  const unsigned = decodeJwt(`${b64url({ alg: 'none' })}.${b64url({ exp: 'soon' })}.`, now);
  assert.ok(unsigned.warnings.some(item => /alg none/.test(item)));
  assert.ok(unsigned.warnings.some(item => /exp is not a NumericDate/.test(item)));
  assert.throws(() => decodeJwt('a.b'), /three dot-separated parts/);
  assert.throws(() => decodeJwt('a.b.c.d.e'), /encrypted JWE/);
  assert.throws(() => decodeJwt(`${b64url([1])}.${b64url({})}.x`), /JSON objects/);
  assert.throws(() => decodeJwt('###.e30.x'), /header is not Base64URL/);
  assert.equal(describeDuration(0), '0 seconds');
  assert.equal(describeDuration(-90061), '1 day 1 hour');
});

test('text codecs round-trip UTF-8 and report malformed input', () => {
  const text = 'Café & <tag> "quote" \'apos\' 😀 a+b=c/d?';
  for (const codec of ['base64', 'base64url', 'hex', 'url', 'url-form', 'html']) assert.equal(decodeText(encodeText(text, codec), codec), text, codec);
  assert.equal(encodeText('a b!', 'url'), 'a%20b%21');
  assert.equal(encodeText('a b', 'url-form'), 'a+b');
  assert.equal(encodeText('<a href="x">', 'html'), '&lt;a href=&quot;x&quot;&gt;');
  assert.equal(decodeText('&#x1F600;&#169;&copy;&unknown;&#xD800;', 'html'), '😀©©&unknown;&#xD800;');
  assert.equal(encodeText('é', 'hex'), 'c3a9');
  assert.throws(() => decodeText('%E0%A4%A', 'url'), /invalid percent escape/);
  assert.throws(() => decodeText('ff', 'hex'), /not valid UTF-8/);
  assert.throws(() => decodeText('abc', 'hex'), /complete pairs/);
});

test('quoted-printable follows RFC 2045 for UTF-8 email bodies', () => {
  assert.equal(decodeText(encodeText('Café & <tag> 😀 a=b\nline two ', 'quoted-printable'), 'quoted-printable'), 'Café & <tag> 😀 a=b\nline two ');
  assert.equal(encodeText('Grüße = 100 €', 'quoted-printable'), 'Gr=C3=BC=C3=9Fe =3D 100 =E2=82=AC');
  assert.equal(encodeText('trailing space \nnext', 'quoted-printable'), 'trailing space=20\nnext', 'whitespace at a line end is encoded');
  const long = encodeText('x'.repeat(200), 'quoted-printable');
  assert.ok(long.split('\n').every(line => line.length <= 76), 'soft line breaks keep lines within 76 characters');
  assert.equal(decodeText(long, 'quoted-printable'), 'x'.repeat(200));
  assert.equal(decodeText('soft=\r\nbreak=20  \r\nnext', 'quoted-printable'), 'softbreak \nnext', 'CRLF soft breaks join and transport padding is dropped');
  assert.throws(() => decodeText('bad =ZZ', 'quoted-printable'), /quoted-printable/);
  assert.throws(() => decodeText('=FF', 'quoted-printable'), /not valid UTF-8/);
});

test('hash and HMAC match Node crypto for every algorithm and key encoding', async () => {
  for (const [algorithm, node] of [['SHA-1', 'sha1'], ['SHA-256', 'sha256'], ['SHA-384', 'sha384'], ['SHA-512', 'sha512']]) {
    const digest = await hashText('payload é', algorithm);
    assert.equal(digest.hex, createHash(node).update('payload é').digest('hex'));
    assert.equal(digest.bytes, Buffer.byteLength('payload é'));
    const mac = await hashText('payload', algorithm, { value: 'secret', encoding: 'text' });
    assert.equal(mac.hex, createHmac(node, 'secret').update('payload').digest('hex'));
    assert.equal(mac.base64, createHmac(node, 'secret').update('payload').digest('base64'));
  }
  const key = Buffer.from([0, 1, 2, 255]);
  assert.equal((await hashText('m', 'SHA-256', { value: key.toString('hex'), encoding: 'hex' })).hex, createHmac('sha256', key).update('m').digest('hex'));
  assert.equal((await hashText('m', 'SHA-256', { value: key.toString('base64'), encoding: 'base64' })).hex, createHmac('sha256', key).update('m').digest('hex'));
  await assert.rejects(hashText('m', 'SHA-256', { value: 'xyz', encoding: 'hex' }), /hexadecimal pairs/);
});

test('timestamps convert between epoch units, ISO and time zones', () => {
  assert.equal(parseInstant('1796832900'), 1796832900000);
  assert.equal(parseInstant('1796832900250'), 1796832900250);
  assert.equal(parseInstant('1796832900.25', 'seconds'), 1796832900250);
  assert.equal(parseInstant('60', 'milliseconds'), 60);
  assert.equal(parseInstant('2026-12-09T09:15:00.250-07:00'), Date.parse('2026-12-09T16:15:00.250Z'));
  assert.equal(parseInstant('2026-12-09T09:15:00+0530'), Date.parse('2026-12-09T03:45:00Z'));
  assert.equal(parseInstant('2026-12-09 09:15:00'), Date.parse('2026-12-09T09:15:00Z'), 'zone-less input is UTC');
  assert.equal(parseInstant('2026-12-09T09:15:00.123456789Z'), Date.parse('2026-12-09T09:15:00.123Z'));
  assert.throws(() => parseInstant('yesterday'), /epoch seconds/);
  assert.throws(() => parseInstant('2026-02-31'), /not a valid date/);
  assert.throws(() => parseInstant('2026-02-29T00:00:00Z'), /not a valid date/);
  assert.equal(parseInstant('2028-02-29'), Date.parse('2028-02-29T00:00:00Z'));
  assert.throws(() => parseInstant('2026-13-01'), /not a valid date/);
  assert.throws(() => parseInstant('9'.repeat(20), 'milliseconds'), /outside/);
  const result = convertInstant('2026-07-01T12:00:00Z', ['UTC', 'America/New_York', 'Asia/Kolkata', 'Asia/Kathmandu', 'Not/AZone']);
  assert.equal(result.epochSeconds, Date.parse('2026-07-01T12:00:00Z') / 1000);
  assert.deepEqual(result.zones.map(row => [row.zone, row.local, row.offset]), [
    ['UTC', '2026-07-01T12:00:00.000Z', '+00:00'],
    ['America/New_York', '2026-07-01T08:00:00.000-04:00', '-04:00'],
    ['Asia/Kolkata', '2026-07-01T17:30:00.000+05:30', '+05:30'],
    ['Asia/Kathmandu', '2026-07-01T17:45:00.000+05:45', '+05:45'],
    ['Not/AZone', '', '']]);
  assert.equal(result.zones[4].error, 'Unknown time zone');
  assert.equal(zoneOffset(Date.parse('2026-01-15T12:00:00Z'), 'America/New_York'), '-05:00');
});

test('compact SAP timestamps and ISO basic times are not misread as epoch milliseconds', () => {
  assert.equal(parseInstant('20261209143000'), Date.parse('2026-12-09T14:30:00Z'), 'SAP yyyyMMddHHmmss is UTC');
  assert.equal(parseInstant('20261209T143000+0100'), Date.parse('2026-12-09T13:30:00Z'));
  assert.equal(parseInstant('20261209T143000.5Z'), Date.parse('2026-12-09T14:30:00.500Z'));
  assert.equal(parseInstant('20261209T143000'), Date.parse('2026-12-09T14:30:00Z'));
  assert.equal(parseInstant('20261209143000', 'milliseconds'), 20261209143000, 'an explicit unit keeps the epoch reading');
  assert.equal(parseInstant('99999999999999'), 99999999999999, 'a 14-digit number that is not a date stays epoch milliseconds');
  assert.equal(parseInstant('20260231143000'), 20260231143000, 'an impossible date stays epoch milliseconds');
  assert.throws(() => parseInstant('20260231T143000Z'), /not a valid date/);
  assert.throws(() => parseInstant('20261209T250000Z'), /not a valid date/);
});

test('cron explanations follow the MINA scheduler syntax', () => {
  const weekdays = explainCron('0 9 * * 1-5');
  assert.equal(weekdays.summary, 'Runs at 09:00 UTC on Monday through Friday.');
  assert.deepEqual(weekdays.fields.map(field => field.meaning), ['0', '9', 'every day of month', 'every month', 'Monday through Friday']);
  assert.match(explainCron('*/15 * * * *').summary, /every 15 minutes from 0 of every hour/);
  assert.match(explainCron('30 2 1,15 1-6/2 *').summary, /on day-of-month 1, 15, in January through June every 2/);
  assert.match(explainCron('0 0 13 * 5').summary, /requires both the day of month and the day of week/);
  for (const [expression, message] of [['* * * *', /five cron fields/], ['60 * * * *', /Minute: Cron value '60' is outside 0-59/],
    ['* * * * 7', /Day of week: Cron value '7'/], ['* * * JAN *', /Month: use numbers/], ['*/0 * * * *', /greater than zero/],
    ['5-1 * * * *', /outside/], ['L * * * *', /use numbers/]]) assert.throws(() => explainCron(expression), message, expression);
});

test('XML parsing and JSON conversion follow the attribute and text convention', () => {
  const xml = '<?xml version="1.0"?><!-- c --><order id="7" xmlns:x="urn:x"><item sku="A">2</item><item sku="B"/><note><![CDATA[<b>&</b>]]></note><x:tag>a &amp; b &#x41;</x:tag><empty/></order>';
  assert.deepEqual(plain(xmlToJson(xml)), { order: { '@id': '7', '@xmlns:x': 'urn:x', item: [{ '@sku': 'A', '#text': '2' }, { '@sku': 'B' }],
    note: '<b>&</b>', 'x:tag': 'a & b A', empty: '' } });
  assert.deepEqual(plain(xmlToJson('<a><b>1</b></a>')), { a: { b: '1' } });
  assert.deepEqual(plain(xmlToJson('<a><constructor>1</constructor><toString>2</toString></a>')), { a: { constructor: '1', toString: '2' } });
  assert.equal(formatJson(parseJson('{"__proto__":{"x":1},"y":2}'), 0), '{"__proto__":{"x":1},"y":2}');
  assert.deepEqual(inferJsonSchema(parseJson('[{"a":1},{"constructor":"x"}]')).items.properties.constructor, { type: 'string' });
  assert.deepEqual(plain(xmlToJson('<a><b>1</b><b>2</b><b>3</b></a>')), { a: { b: ['1', '2', '3'] } });
  for (const [bad, message] of [['<a><b></a>', /Expected <\/b>/], ['<a x="1" x="2"/>', /Duplicate attribute/], ['<!DOCTYPE a><a/>', /Document type/],
    ['<a/><b/>', /after the root/], ['<a>', /Missing <\/a>/], ['<a x=1/>', /quoted attribute/]]) assert.throws(() => parseXml(bad), message);
  const json = parseJson('{"order":{"@id":7,"item":[{"@sku":"A","#text":2},{"@sku":"B"}],"note":"<b>&</b>","amount":12345678901234567890,"none":null}}');
  const rendered = jsonToXml(json);
  assert.equal(rendered, '<?xml version="1.0" encoding="UTF-8"?>\n<order id="7">\n  <item sku="A">2</item>\n  <item sku="B"/>\n  <note>&lt;b&gt;&amp;&lt;/b&gt;</note>\n  <amount>12345678901234567890</amount>\n  <none/>\n</order>');
  assert.deepEqual(plain(xmlToJson(rendered)).order.item, [{ '@sku': 'A', '#text': '2' }, { '@sku': 'B' }]);
  assert.match(jsonToXml(parseJson('[1,2]'), 'rows'), /<rows>1<\/rows>\n<rows>2<\/rows>/);
  assert.throws(() => jsonToXml(parseJson('{"a b":1}')), /not a valid XML element name/);
});

test('namespaced XML round-trips through JSON and YAML', () => {
  const xml = '<ord:order xmlns:ord="urn:example:orders" xmlns="urn:example:default" xml:lang="de" id="1001"><ord:line sku="A-1">2</ord:line></ord:order>';
  assert.equal(convertDocument(xml, 'xml', 'xml'), '<?xml version="1.0" encoding="UTF-8"?>\n<ord:order xmlns:ord="urn:example:orders" xmlns="urn:example:default" xml:lang="de" id="1001">\n  <ord:line sku="A-1">2</ord:line>\n</ord:order>');
  const yaml = convertDocument(xml, 'xml', 'yaml');
  assert.match(yaml, /^ord:order:$/m);
  assert.deepEqual(plain(parseYaml(yaml)), plain(xmlToJson(xml)), 'keys with a colon parse back from YAML');
  assert.deepEqual(plain(parseYaml('items:\n  - ns:id: 7\n    url: http://example.test\n  - urn:x:y')), { items: [{ 'ns:id': 7, url: 'http://example.test' }, 'urn:x:y'] });
  for (const name of ['xmlfoo', 'xmlns']) assert.throws(() => jsonToXml(parseJson(`{"${name}":1}`)), /not a valid XML element name/, 'reserved element names stay rejected');
  assert.throws(() => jsonToXml(parseJson('{"a":{"@xmlfoo":1}}')), /not a valid XML attribute name/);
});

test('YAML keeps nested lists, quoted text and comments', () => {
  const round = text => convertDocument(convertDocument(text, 'json', 'yaml'), 'yaml', 'json', { indent: 0 });
  for (const value of ['', ' a', 'a: b', 'a #b', '- x', 'true', '07', '~', 'x\ny', "'q'", '"q"', 'a\\', 'a\\: "b" # c', '-', '[1', '{a}', '#'])
    for (const document of [value, [value], [[value]], [[[value], []], [1, 2]], { [value || 'e']: value }, [{ [value || 'e']: [value] }], { a: [[{ b: value, c: [value] }]] }])
      assert.equal(round(JSON.stringify(document)), JSON.stringify(document));
  assert.deepEqual(plain(parseYaml('- - 1\n  - 2\n-\n  - 3')), [[1, 2], [3]]);
  assert.deepEqual(plain(parseYaml('a: {note: "hi, name: Bob", to: 1}')), { a: { note: 'hi, name: Bob', to: 1 } });
  assert.deepEqual(plain(parseYaml('a: "C:\\\\" # drive')), { a: 'C:\\' });
});

test('YAML conversion round-trips JSON values and parses common block YAML', () => {
  const json = parseJson('{"name":"order: 7","id":12345678901234567890,"active":true,"none":null,"tags":["a","true","007"],"lines":[{"sku":"A","qty":2},{"sku":"B","nested":{"x":[]}}],"empty":{},"text":"line1\\nline2"}');
  const yaml = toYaml(json);
  assert.match(yaml, /^name: "order: 7"$/m);
  assert.match(yaml, /^id: 12345678901234567890$/m);
  assert.match(yaml, /^ {2}- "true"$/m);
  assert.match(yaml, /^ {2}- sku: A$/m);
  assert.equal(formatJson(parseYaml(yaml), 0), formatJson(json, 0));
  const handWritten = `# service
server:
  host: example.test   # comment
  port: 8443
  tls: yes-please
  paths: [ "/a", "/b" ]
  options: {retries: 3}
script: |
  first
  second
folded: >-
  one
  two
list:
  - plain
  - 'it''s'
  -
    nested: 1
`;
  assert.deepEqual(plain(parseYaml(handWritten)), { server: { host: 'example.test', port: 8443, tls: 'yes-please', paths: ['/a', '/b'], options: { retries: 3 } },
    script: 'first\nsecond\n', folded: 'one two', list: ['plain', "it's", { nested: 1 }] });
  assert.equal(parseYaml('just text'), 'just text');
  assert.equal(parseYaml(''), null);
  for (const [bad, message] of [['a: 1\na: 2', /duplicate key/], ['a: &x 1', /anchors/], ['a: 1\n---\nb: 2', /multiple YAML documents/],
    ['a:\n\tb: 1', /tabs/], ['a: 1\n   b: 2', /unexpected indentation/]]) assert.throws(() => parseYaml(bad), message);
});

test('document conversion connects every format', () => {
  const json = '{"order":{"@id":"7","item":["A","B"]}}';
  const xml = convertDocument(json, 'json', 'xml');
  const yaml = convertDocument(xml, 'xml', 'yaml');
  assert.equal(yaml, 'order:\n  "@id": "7"\n  item:\n    - A\n    - B');
  assert.equal(convertDocument(yaml, 'yaml', 'json', { indent: 0 }), json);
  assert.equal(formatJson(parseDocument('a: 1', 'yaml'), 0), '{"a":1}');
});

test('JSON Schema inference merges array items and detects formats', () => {
  const schema = inferJsonSchema(parseJson('{"id":7,"price":1.5,"email":"a@example.test","when":"2026-12-01T10:00:00Z","day":"2026-12-01","ref":"0f8fad5b-d9cb-469f-a165-70867728950e","site":"https://example.test","tags":["a"],"lines":[{"sku":"A","qty":1},{"sku":"B","qty":2.5,"note":null}],"mixed":[1,"x"],"empty":[]}'));
  assert.equal(schema.$schema, 'https://json-schema.org/draft/2020-12/schema');
  assert.deepEqual(schema.required, ['id', 'price', 'email', 'when', 'day', 'ref', 'site', 'tags', 'lines', 'mixed', 'empty']);
  const properties = schema.properties;
  assert.deepEqual([properties.id.type, properties.price.type], ['integer', 'number']);
  assert.deepEqual([properties.email.format, properties.when.format, properties.day.format, properties.ref.format, properties.site.format],
    ['email', 'date-time', 'date', 'uuid', 'uri']);
  assert.deepEqual(properties.lines.items.required, ['sku', 'qty'], 'only keys present in every item are required');
  assert.equal(properties.lines.items.properties.qty.type, 'number', 'integer and number merge to number');
  assert.equal(properties.lines.items.properties.note.type, 'null');
  assert.deepEqual(properties.mixed.items.type, ['integer', 'string']);
  assert.deepEqual(properties.empty.items, {});
  assert.equal(inferJsonSchema(parseJson('"x"')).type, 'string');
});

test('regex tester reports groups, named groups and zero-length matches safely', () => {
  const result = testRegex('(?<year>\\d{4})-(\\d{2})', 'g', 'from 2026-12 to 2027-01');
  assert.deepEqual(result.matches.map(match => [match.index, match.text, match.groups.map(group => `${group.name}=${group.value}`)]), [
    [5, '2026-12', ['1=2026', '2=12', 'year=2026']], [16, '2027-01', ['1=2027', '2=01', 'year=2027']]]);
  assert.equal(testRegex('\\d', '', 'a1b2').matches.length, 1, 'without g only the first match is listed');
  assert.equal(testRegex('x*', 'g', 'abc').matches.length, 4, 'empty matches advance');
  assert.equal(testRegex('', 'gu', '😀a').matches.length, 3, 'empty unicode matches advance by code point');
  assert.deepEqual(testRegex('(a)|(b)', 'g', 'b').matches[0].groups.map(group => group.value), [null, 'b']);
  const capped = testRegex('.', 'g', 'abcdef', 3);
  assert.equal(capped.matches.length, 3);
  assert.equal(capped.truncated, true);
  assert.throws(() => testRegex('(', '', 'x'), /Invalid pattern/);
  assert.throws(() => testRegex('a', 'gg', 'x'), /once each/);
  assert.throws(() => testRegex('a', 'q', 'x'), /Flags/);
});

test('payload diff lists structural differences as JSON Pointers', () => {
  const left = parseJson('{"id":1.0,"status":"new","items":[{"sku":"A"},{"sku":"B"}],"meta":{"a/b":1,"t~":2},"gone":true,"kind":1}');
  const right = parseJson('{"id":1,"status":"done","items":[{"sku":"A","qty":2}],"meta":{"a/b":1,"t~":3},"added":[1],"kind":"1"}');
  const { differences, truncated } = diffJson(left, right);
  assert.equal(truncated, false);
  assert.deepEqual(differences.map(item => [item.kind, item.path, item.before, item.after]), [
    ['changed', '/status', '"new"', '"done"'],
    ['added', '/items/0/qty', undefined, '2'],
    ['removed', '/items/1', '{"sku":"B"}', undefined],
    ['changed', '/meta/t~0', '2', '3'],
    ['removed', '/gone', 'true', undefined],
    ['type', '/kind', '1', '"1"'],
    ['added', '/added', undefined, '[1]'],
  ]);
  assert.deepEqual(diffJson(parseJson('12345678901234567890'), parseJson('12345678901234567891')).differences.map(item => item.kind), ['changed']);
  assert.deepEqual(diffJson(parseJson('{"a":1}'), parseJson('{"a":1}')).differences, []);
  assert.equal(diffJson(parseJson('[' + Array(20).fill(1) + ']'), parseJson('[' + Array(20).fill(2) + ']'), 5).differences.length, 5);
  assert.equal(diffJson(parseJson('[]'), parseJson('{}')).differences[0].path, '');
});
