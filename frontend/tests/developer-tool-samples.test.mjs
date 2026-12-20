import assert from 'node:assert/strict';
import { createHash, createHmac } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import test from 'node:test';
import ts from 'typescript';

const load = async file => {
  const source = await readFile(new URL(`../src/${file}`, import.meta.url), 'utf8');
  const compiled = ts.transpileModule(source, { compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ES2022 } }).outputText;
  return { source, module: await import(`data:text/javascript;base64,${Buffer.from(compiled).toString('base64')}`) };
};
const { source: sampleSource, module: { toolkitSamples } } = await load('developerToolSamples.ts');
const { module: tools } = await load('developerTools.ts');
const { decodeJwt, decodeText, encodeText, hashText, convertInstant, explainCron, convertDocument, parseJson, inferJsonSchema,
  testRegex, diffJson, parseDocument, formatJson } = tools;
const dialog = await readFile(new URL('../src/DeveloperToolsDialog.tsx', import.meta.url), 'utf8');
const plain = value => JSON.parse(formatJson(value, 0));

// Dialog defaults: a sample only sets the fields it lists.
const defaults = { jwt: '', encodeInput: '', codec: 'base64', direction: 'encode', hashInput: '', algorithm: 'SHA-256', hmacKey: '', keyEncoding: 'text',
  time: '', unit: 'auto', zones: 'UTC', cron: '0 9 * * 1-5', cronCount: '5', document: '', from: 'json', to: 'yaml', rootName: 'root',
  schemaInput: '', regex: '', flags: 'g', regexInput: '', left: '', right: '', diffFormat: 'json' };
const fields = { jwt: ['jwt'], encode: ['encodeInput', 'codec', 'direction'], hash: ['hashInput', 'algorithm', 'hmacKey', 'keyEncoding'],
  time: ['time', 'unit', 'zones'], cron: ['cron', 'cronCount'], convert: ['document', 'from', 'to', 'rootName'], schema: ['schemaInput'],
  regex: ['regex', 'flags', 'regexInput'], diff: ['left', 'right', 'diffFormat'] };
const sample = (tab, label) => {
  const found = toolkitSamples[tab].find(item => item.label === label);
  assert.ok(found, `${tab}: ${label}`);
  return { ...defaults, ...found.values };
};
// Mirrors DeveloperToolsDialog.run() for every tab using the same pure helpers.
async function run(tab, values) {
  switch (tab) {
    case 'jwt': return decodeJwt(values.jwt, Date.parse('2026-12-19T00:00:00Z') / 1000);
    case 'encode': return values.direction === 'encode' ? encodeText(values.encodeInput, values.codec) : decodeText(values.encodeInput, values.codec);
    case 'hash': return hashText(values.hashInput, values.algorithm, values.hmacKey ? { value: values.hmacKey, encoding: values.keyEncoding } : undefined);
    case 'time': return convertInstant(values.time, values.zones.split(/[\n,]+/), values.unit);
    case 'cron': return explainCron(values.cron);
    case 'convert': return convertDocument(values.document, values.from, values.to, { rootName: values.rootName });
    case 'schema': return inferJsonSchema(parseJson(values.schemaInput));
    case 'regex': return testRegex(values.regex, values.flags, values.regexInput);
    case 'diff': return diffJson(parseDocument(values.left, values.diffFormat), parseDocument(values.right, values.diffFormat));
  }
}

test('every Developer Toolkit tab has two to four integration samples that load into its own fields', async () => {
  const tabs = [...dialog.matchAll(/\{ id: "([a-z]+)", label: "[^"]+", action: "[^"]+" \}/g)].map(match => match[1]);
  assert.deepEqual(tabs, ['jwt', 'encode', 'hash', 'time', 'cron', 'convert', 'schema', 'regex', 'diff']);
  assert.deepEqual(Object.keys(toolkitSamples), tabs);
  assert.match(dialog, /import \{ toolkitSamples \} from "\.\/developerToolSamples";/);
  assert.doesNotMatch(sampleSource, /^\s*import\s/m, 'sample data stays import-free');
  const main = await readFile(new URL('../src/main.tsx', import.meta.url), 'utf8');
  assert.doesNotMatch(main, /developerToolSamples/, 'samples load with the deferred toolkit dialog, not the main chunk');
  for (const tab of tabs) {
    const list = toolkitSamples[tab];
    assert.ok(list.length >= 2 && list.length <= 4, tab);
    assert.equal(new Set(list.map(item => item.label)).size, list.length, `${tab} labels are unique`);
    for (const item of list) {
      assert.ok(item.expected.length > 20, item.label);
      for (const key of Object.keys(item.values)) {
        assert.ok(fields[tab].includes(key), `${tab}/${item.label} sets ${key}`);
        assert.ok(dialog.includes(`value("${key}")`) || dialog.includes(`set("${key}")`), `the dialog has a ${key} field`);
      }
      await assert.doesNotReject(async () => run(tab, { ...defaults, ...item.values }), `${tab}/${item.label}`);
    }
    // The dialog recognises the loaded sample by comparing values, so samples of a tab must differ.
    assert.equal(new Set(list.map(item => JSON.stringify(item.values))).size, list.length, tab);
  }
  for (const codec of new Set(toolkitSamples.encode.map(item => item.values.codec))) assert.match(dialog, new RegExp(`<option value="${codec}">`), codec);
});

test('JWT samples decode to the documented claims and warnings', async () => {
  const hs = await run('jwt', sample('jwt', 'HS256 API token (expired)'));
  assert.equal(hs.algorithm, 'HS256');
  assert.deepEqual(plain(hs.claims), { iss: 'https://auth.example.test', sub: 'order-service', aud: 'mina-orders-api', scope: 'orders:read orders:write', iat: 1796832900, exp: 1796836500, jti: 'demo-7f3c2a' });
  assert.equal(hs.times.find(time => time.claim === 'iat').iso, '2026-12-09T16:15:00.000Z');
  assert.ok(hs.warnings.some(text => /expired/.test(text)));
  const [header, payload, signature] = sample('jwt', 'HS256 API token (expired)').jwt.split('.');
  assert.equal(signature, createHmac('sha256', 'demo-jwt-secret-not-for-production').update(`${header}.${payload}`).digest('base64url'), 'documented demo secret signs the token');
  const rs = await run('jwt', sample('jwt', 'RS256 OpenID Connect access token'));
  assert.equal(rs.algorithm, 'RS256');
  assert.equal(plain(rs.header).kid, 'demo-signing-key-2026');
  assert.deepEqual(plain(rs.claims).aud, ['mina-orders-api', 'mina-inventory-api']);
  assert.equal(rs.times.find(time => time.claim === 'exp').iso, '2030-01-01T00:00:00.000Z');
  assert.deepEqual(rs.warnings, []);
  const none = await run('jwt', sample('jwt', 'Unsigned token (alg none)'));
  assert.ok(none.warnings.some(text => /unsigned \(alg none\)/.test(text)));
  assert.equal(plain(none.claims).role, 'admin');
});

test('encoding samples decode to readable payloads', async () => {
  assert.equal(await run('encode', sample('encode', 'Base64 XML payload')),
    '<?xml version="1.0" encoding="UTF-8"?>\n<order id="PO-1001"><customer>ACME GmbH</customer><total currency="EUR">249.90</total></order>');
  assert.equal(await run('encode', sample('encode', 'URL-encoded OData query')), "$filter=Status eq 'OPEN' and Total gt 100&$top=50");
  assert.equal(await run('encode', sample('encode', 'Hex bytes of a file header')), '%PDF-1.7\n');
  const body = 'Guten Tag,\nIhre Bestellung PO-1001 über 249,90 € wurde heute aus München versandt – Lieferung voraussichtlich am 11.12.2026.\nMit freundlichen Grüßen\nIhr Versandteam';
  const qp = sample('encode', 'Quoted-printable email body');
  assert.equal(await run('encode', qp), body);
  assert.equal(encodeText(body, 'quoted-printable'), qp.encodeInput, 'the sample is what the encoder produces');
});

test('hash samples match Node crypto and the documented digests', async () => {
  for (const label of ['GitHub webhook signature (HMAC-SHA256)', 'Stripe-style signed payload', 'File checksum (SHA-256)']) {
    const values = sample('hash', label);
    const digest = await run('hash', values);
    const reference = values.hmacKey ? createHmac('sha256', values.hmacKey).update(values.hashInput).digest('hex') : createHash('sha256').update(values.hashInput).digest('hex');
    assert.equal(digest.hex, reference, label);
    assert.ok(toolkitSamples.hash.find(item => item.label === label).expected.includes(digest.hex), `${label} documents ${digest.hex}`);
  }
  assert.equal((await run('hash', sample('hash', 'File checksum (SHA-256)'))).bytes, 45);
});

test('timestamp samples convert Kafka, offset, SAP and multi-zone times', async () => {
  const kafka = await run('time', sample('time', 'Kafka record timestamp (epoch ms)'));
  assert.equal(kafka.iso, '2026-12-09T16:15:00.250Z');
  assert.deepEqual(kafka.zones.map(row => row.local), ['2026-12-09T16:15:00.250Z', '2026-12-09T17:15:00.250+01:00', '2026-12-09T11:15:00.250-05:00', '2026-12-09T21:45:00.250+05:30']);
  const dst = await run('time', sample('time', 'ISO time with offset at a DST change'));
  assert.equal(dst.iso, '2026-03-29T01:30:00.000Z');
  assert.deepEqual(dst.zones.map(row => row.offset), ['+00:00', '+02:00', '-04:00', '+05:30']);
  const sap = await run('time', sample('time', 'SAP timestamp (yyyyMMddHHmmss, UTC)'));
  assert.equal(sap.iso, '2026-12-09T14:30:00.000Z');
  const zones = await run('time', sample('time', 'Partner cut-off in other time zones'));
  assert.deepEqual(zones.zones.map(row => row.local), ['2026-07-01T17:00:00.000Z', '2026-07-01T18:00:00.000+01:00', '2026-07-01T12:00:00.000-05:00',
    '2026-07-02T02:00:00.000+09:00', '2026-07-02T03:00:00.000+10:00']);
});

test('cron samples are valid MINA scheduler expressions with the documented meaning', async () => {
  assert.equal((await run('cron', sample('cron', 'Weekdays at 09:00'))).summary, 'Runs at 09:00 UTC on Monday through Friday.');
  const business = await run('cron', sample('cron', 'Every 15 minutes in business hours'));
  assert.deepEqual(business.fields.map(field => field.meaning).slice(0, 2), ['every 15 minutes from 0', '8 through 17']);
  assert.match((await run('cron', sample('cron', 'First Monday of the month'))).summary, /day-of-month 1 through 7, on Monday\. The MINA scheduler requires both/);
  assert.equal((await run('cron', sample('cron', 'Quarter start at 02:30'))).summary, 'Runs at 02:30 UTC on day-of-month 1, in January, April, July, October.');
  for (const item of toolkitSamples.cron) assert.ok(Number(item.values.cronCount) >= 1 && Number(item.values.cronCount) <= 25);
});

test('document conversion samples produce the documented structures', async () => {
  const order = JSON.parse(await run('convert', sample('convert', 'Namespaced XML order to JSON')))['ord:PurchaseOrder'];
  assert.equal(order['@xmlns:ord'], 'urn:example:orders:v2');
  assert.equal(order['@orderNumber'], 'PO-1001');
  assert.deepEqual(order['ord:Line'].map(line => [line['@sku'], line['ord:Quantity']['#text'], line['ord:Price']]), [['A-100', '2', '99.95'], ['B-200', '1.5', '33.33']]);
  assert.equal(order['addr:ShipTo']['addr:City'], 'München');
  assert.equal(order['ord:Note'], 'Deliver to dock 3 & call ahead');
  const xml = sample('convert', 'Namespaced XML order to JSON');
  assert.match(convertDocument(xml.document, 'xml', 'xml'), /<ord:PurchaseOrder xmlns:ord="urn:example:orders:v2" xmlns:addr="urn:example:address" orderNumber="PO-1001"/, 'namespaced XML round-trips');
  assert.deepEqual(plain(parseDocument(convertDocument(xml.document, 'xml', 'yaml'), 'yaml')), plain(parseDocument(xml.document, 'xml')), 'namespaced keys survive YAML');
  const rendered = await run('convert', sample('convert', 'JSON order to XML'));
  assert.match(rendered, /^<\?xml version="1.0" encoding="UTF-8"\?>\n<order id="PO-1002" status="OPEN">/);
  assert.equal(rendered.match(/<line sku="/g).length, 2);
  assert.match(rendered, /<price>250.00<\/price>/);
  assert.match(rendered, /<giftWrap\/>/);
  const deployment = JSON.parse(await run('convert', sample('convert', 'Kubernetes YAML to JSON')));
  assert.equal(deployment.spec.replicas, 3);
  assert.equal(deployment.metadata.annotations['prometheus.io/scrape'], 'true');
  const [container] = deployment.spec.template.spec.containers;
  assert.equal(container.image, 'registry.example.test/integration/order-api:1.4.2');
  assert.deepEqual(container.ports, [{ containerPort: 8080, name: 'http' }]);
  assert.deepEqual(container.env.map(item => item.value), ['info', 'kafka.integration.svc:9092']);
  assert.deepEqual(container.resources.limits, { cpu: '500m', memory: '512Mi' });
});

test('JSON Schema samples infer nested, optional, date and decimal fields', async () => {
  const order = await run('schema', sample('schema', 'Nested order with optional fields'));
  const properties = order.properties;
  assert.deepEqual([properties.orderUuid.format, properties.orderDate.format, properties.createdAt.format, properties.customer.properties.email.format,
    properties.customer.properties.website.format], ['uuid', 'date', 'date-time', 'email', 'uri']);
  assert.deepEqual(properties.lines.items.required, ['sku', 'quantity', 'unitPrice']);
  assert.equal(properties.lines.items.properties.quantity.type, 'number');
  assert.equal(properties.lines.items.properties.note.type, 'null');
  assert.deepEqual([properties.total.type, properties.priority.type, properties.tags.items.type], ['number', 'boolean', 'string']);
  const event = await run('schema', sample('schema', 'CloudEvents order shipped event'));
  assert.deepEqual([event.properties.id.format, event.properties.source.format, event.properties.time.format], ['uuid', 'uri', 'date-time']);
  const shipment = event.properties.data.properties.shipments.items.properties;
  assert.deepEqual([shipment.trackingNumber.type, shipment.weightKg.type, shipment.delivered.type], ['string', 'number', 'boolean']);
});

test('regex samples find exactly the documented matches', async () => {
  const groups = match => Object.fromEntries(match.groups.filter(group => !/^\d+$/.test(group.name)).map(group => [group.name, group.value]));
  const emails = await run('regex', sample('regex', 'Email addresses'));
  assert.deepEqual(emails.matches.map(match => match.text), ['orders@example.test', 'J.Doe+edi@partner.example.co.uk']);
  assert.equal(groups(emails.matches[1]).domain, 'partner.example.co.uk');
  const ibans = await run('regex', sample('regex', 'IBAN (one per line)'));
  assert.deepEqual(ibans.matches.map(match => groups(match).country), ['DE', 'GB', 'NL']);
  assert.equal(groups(ibans.matches[0]).account, '3704 0044 0532 0130 00');
  const dates = await run('regex', sample('regex', 'ISO dates'));
  assert.deepEqual(dates.matches.map(match => match.text), ['2026-12-09', '2026-12-31']);
  const files = await run('regex', sample('regex', 'Order number from a file name'));
  assert.deepEqual(files.matches.map(groups), [{ partner: 'ACME', order: 'PO-1001', date: '20261209' }, { partner: 'GLOBEX42', order: 'PO-20877', date: '20261210' }]);
});

test('payload diff samples list the documented JSON and XML changes', async () => {
  const json = await run('diff', sample('diff', 'Order JSON before and after shipping'));
  assert.deepEqual(json.differences.map(item => [item.kind, item.path]), [['changed', '/status'], ['removed', '/customer/email'], ['changed', '/lines/0/qty'],
    ['added', '/lines/2'], ['changed', '/total'], ['type', '/priority'], ['added', '/trackingNumber']]);
  const xml = await run('diff', sample('diff', 'Invoice XML revisions'));
  assert.deepEqual(xml.differences.map(item => [item.kind, item.path, item.before, item.after]), [
    ['changed', '/Invoice/DueDate', '"2026-12-31"', '"2027-01-15"'], ['changed', '/Invoice/Line/1/Qty', '"1"', '"2"'],
    ['changed', '/Invoice/Line/1/Amount', '"33.33"', '"66.66"'], ['changed', '/Invoice/Total', '"233.23"', '"266.56"'],
    ['added', '/Invoice/PaymentTerms', undefined, '"NET30"']]);
  assert.match(dialog, /parseDocument\(value\("left"\), diffFormat\)/, 'the dialog diffs in the selected format');
});
