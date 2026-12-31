import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { createServer } from 'vite';

let server, curl;
before(async () => {
  server = await createServer({ configFile: false, root: new URL('..', import.meta.url).pathname.replace(/^\/([A-Z]:)/i, '$1'), server: { middlewareMode: true }, appType: 'custom', logLevel: 'error', optimizeDeps: { noDiscovery: true, include: [] } });
  curl = await server.ssrLoadModule('/src/curlCommand.ts');
});
after(() => server.close());

const parse = text => curl.parseCurl(text);
const header = (request, name) => request.headers.find(item => item.name.toLowerCase() === name.toLowerCase())?.value;

test('a plain address becomes a GET request', () => {
  const request = parse('curl https://api.example.com/orders');
  assert.deepEqual([request.method, request.baseUrl, request.path, request.query, request.body, request.authentication, request.notes],
    ['GET', 'https://api.example.com', '/orders', '', undefined, 'None', []]);
});

test('method, query, headers and JSON body are read', () => {
  const request = parse(`curl -X PUT 'https://api.example.com:8443/v1/orders/7?region=eu&full=1' \\
    -H 'Content-Type: application/json' -H "X-Trace: abc def" --data-raw '{"note": "höhe 🌹", "n": 1}'`);
  assert.equal(request.method, 'PUT');
  assert.equal(request.baseUrl, 'https://api.example.com:8443');
  assert.equal(request.path, '/v1/orders/7');
  assert.equal(request.query, 'region=eu&full=1');
  assert.equal(header(request, 'content-type'), 'application/json');
  assert.equal(header(request, 'x-trace'), 'abc def');
  assert.equal(request.body, '{"note": "höhe 🌹", "n": 1}');
});

test('data without a method is a form POST, as curl sends it', () => {
  const request = parse('curl example.com/form -d a=1 -d b=2 --data-urlencode "c=x y&z" --data-urlencode "=ä"');
  assert.deepEqual([request.method, request.baseUrl, header(request, 'content-type'), request.body],
    ['POST', 'http://example.com', 'application/x-www-form-urlencoded', 'a=1&b=2&c=x+y%26z&%C3%A4']);
});

test('--json sets both media types', () => {
  const request = parse(`curl --json '{"a":1}' https://x.test`);
  assert.deepEqual([request.method, request.path, header(request, 'content-type'), header(request, 'accept'), request.body], ['POST', '/', 'application/json', 'application/json', '{"a":1}']);
});

test('-G sends the data in the address', () => {
  const request = parse('curl -G "https://x.test/find?a=1" -d b=2 --data-urlencode "q=a b"');
  assert.deepEqual([request.method, request.query, request.body], ['GET', 'a=1&b=2&q=a+b', undefined]);
});

test('short options can be joined with each other and with their value', () => {
  const request = parse('curl -sSLkXPOST -HAccept:text/plain -m30 https://x.test/a');
  assert.deepEqual([request.method, header(request, 'accept'), request.followRedirects, request.timeoutSeconds, request.path], ['POST', 'text/plain', true, 30, '/a']);
  assert.match(request.notes.join(), /certificate check/);
  assert.equal(request.verifyTls, true, 'the certificate check is never switched off silently');
});

test('no password, token or cookie is copied', () => {
  const secret = 'S3cr3t-Value';
  for (const command of [
    `curl -u raja:${secret} https://x.test`, `curl --user=raja:${secret} https://x.test`, `curl https://raja:${secret}@x.test/`,
    `curl -H 'Authorization: Bearer ${secret}' https://x.test`, `curl --oauth2-bearer ${secret} https://x.test`,
    `curl -H 'Authorization: Basic ${btoa(`raja:${secret}`)}' https://x.test`, `curl -H 'Authorization: Custom ${secret}' https://x.test`,
    `curl -H 'X-Api-Key: ${secret}' https://x.test`, `curl -H 'x-auth-token:${secret}' https://x.test`,
    `curl -b 'session=${secret}' https://x.test`, `curl -H 'Cookie: session=${secret}' https://x.test`,
  ]) {
    const request = parse(command);
    const all = JSON.stringify([request, curl.connectionConfig(request), curl.requestMappings(request)]);
    assert.ok(!all.includes(secret) && !all.includes(btoa(secret).slice(0, 10)), command);
    assert.ok(request.notes.length, `the user is told: ${command}`);
  }
});

test('the sign-in goes to the connection', () => {
  const basic = parse('curl -u raja:x https://x.test');
  assert.deepEqual([basic.authentication, basic.username], ['Basic', 'raja']);
  assert.deepEqual([parse('curl --digest -u raja:x https://x.test').authentication, parse('curl --ntlm -u raja:x https://x.test').authentication], ['Digest', 'NTLM']);
  assert.equal(parse("curl -H 'authorization: bearer abc' https://x.test").authentication, 'Bearer');
  assert.deepEqual(curl.connectionConfig(basic), { connectorMode: 'client', baseUrl: 'https://x.test', authentication: 'Basic', verifyTls: true, tlsEnabled: true, username: 'raja' });
});

test('commands copied from Windows and PowerShell are read', () => {
  const cmd = parse('curl ^"https://x.test/a?b=1^&c=2^" ^\r\n  -X ^"POST^" ^\r\n  -H ^"content-type: application/json^" ^\r\n  --data-raw ^"^{^\\^"a^\\^":1^}^"');
  assert.deepEqual([cmd.method, cmd.query, cmd.body], ['POST', 'b=1&c=2', '{"a":1}']);
  const shell = parse('curl.exe `\r\n  -X DELETE `\r\n  "https://x.test/a"');
  assert.deepEqual([shell.method, shell.path], ['DELETE', '/a']);
});

test('quotes and escapes follow the shell', () => {
  assert.deepEqual(curl.shellWords(`a 'b c' "d \\"e\\" $x" f\\ g '' $'h\\n\\u00e9\\'i' j'k'"l"`), ['a', 'b c', 'd "e" $x', 'f g', '', "h\né'i", 'jkl']);
  assert.equal(parse(`curl https://x.test -d 'it'\\''s'`).body, "it's");
});

test('every emoji form survives', () => {
  for (const text of ['🌹', '❤️', '👩‍👩‍👧‍👦', '🇮🇳', '👍🏽', '😀😁😂', '\u2028x\u0085'])
    assert.equal(parse(`curl https://x.test --data-raw '${text}'`).body, text);
  assert.equal(parse("curl https://x.test --data-raw $'\\ud83c\\udf39'").body, '🌹', 'Chrome writes an emoji as two escapes');
});

test('what follows the command is ignored', () => {
  const request = parse('$ curl -s https://x.test/a | jq .items > out.json');
  assert.deepEqual([request.path, request.headers, request.body], ['/a', [], undefined]);
});

test('files and parts that cannot be copied are named', () => {
  assert.match(parse('curl https://x.test -d @order.json').notes.join(), /order\.json/);
  assert.match(parse('curl https://x.test -F file=@a.pdf').notes.join(), /form fields and files/);
  assert.deepEqual([parse('curl https://x.test -F a=b').method, parse('curl -T a.bin https://x.test').method, parse('curl -I https://x.test').method], ['POST', 'PUT', 'HEAD']);
});

test('text that is not a complete command gives a clear message', () => {
  assert.throws(() => parse('wget https://x.test'), /starts with curl/);
  assert.throws(() => parse('curl'), /no address/);
  assert.throws(() => parse("curl 'https://x.test"), /quoted text/);
  assert.throws(() => parse('curl https://x.test -H'), /needs a value/);
  assert.throws(() => parse('curl ftp://x.test/a'), /http and https/);
});

test('an existing connection is used again only for the same server and sign-in', () => {
  const request = parse('curl -u raja:x https://X.test/a');
  const connection = (config, more = {}) => ({ id: JSON.stringify(config), type: 'http', name: 'c', config: { connectorMode: 'client', baseUrl: 'https://x.test/', ...config }, ...more });
  const good = connection({ authentication: 'Basic', username: 'raja' });
  assert.equal(curl.connectionFor(request, [connection({}), connection({ authentication: 'Basic', username: 'other' }), good]), good);
  for (const other of [connection({ authentication: 'Basic', username: 'raja', connectorMode: 'server' }), connection({ authentication: 'Basic', username: 'raja', baseUrl: 'https://x.test/api' }), { ...good, type: 'jdbc' }])
    assert.equal(curl.connectionFor(request, [other]), undefined);
});

test('the mappings are fixed texts for the Input tab', () => {
  const mappings = curl.requestMappings(parse(`curl -L -m 5 'https://x.test/a?b=1' -H 'Accept: application/json' -H 'X-Trace: t' -H 'X-Api-Key: k' -d '{"v":"\${amount}"}'`));
  assert.deepEqual(mappings, {
    'RestInputRequest.Config.requestURI': '"/a"', 'RestInputRequest.Config.Method': '"POST"', 'RestInputRequest.Config.QueryString': '"b=1"',
    'RestInputRequest.Config.RequestBody': '__mina_constant__:"{\\"v\\":\\"${amount}\\"}"', 'RestInputRequest.Config.bodyFormat': '"text"',
    'RestInputRequest.Config.followRedirects': 'true', 'RestInputRequest.Config.activityTimeoutSeconds': '5',
    'RestInputRequest.Headers.accept': '"application/json"', 'RestInputRequest.Headers.content-type': '"application/x-www-form-urlencoded"',
    'RestInputRequest.CustomHeaders.0': '{}', 'RestInputRequest.CustomHeaders.0.name': '"X-Trace"', 'RestInputRequest.CustomHeaders.0.value': '"t"',
    'RestInputRequest.CustomHeaders.1': '{}', 'RestInputRequest.CustomHeaders.1.name': '"X-Api-Key"',
  });
});

test('a connection name can be made from every address', () => {
  assert.equal(curl.hostLabel(parse('curl https://api.example.com:8443')), 'api-example-com-8443');
  assert.equal(curl.hostLabel(parse('curl http://[::1]:80/')), '1-80');
});
