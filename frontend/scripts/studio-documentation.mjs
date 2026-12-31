// Reference text for Studio screens, derived from the Studio sources where possible.
// build-documentation.mjs combines it with the activity, connection and function contracts.
import ts from 'typescript';

const literal = value => value === true || value === 'true' ? 'on' : value === false || value === 'false' ? 'off'
  : value === undefined || value === '' ? 'blank' : String(value);
const list = (words, joiner) => words.length < 2 ? words.join('') : `${words.slice(0, -1).join(', ')} ${joiner} ${words.at(-1)}`;
const isSwitch = field => /^(boolean|checkbox|switch)/.test(field?.type || '') || field?.options?.length === 2 && field.options.every(option => ['true', 'false'].includes(String(option)));

/** Every setting a condition reads, with the values worth trying for each of them. */
function conditionDomains(when, siblings, base) {
  const source = String(when), keys = new Set();
  const read = values => new Proxy(values, { get(target, key) { if (typeof key === 'string') keys.add(key); return target[key]; } });
  const text = new Set([...source.matchAll(/(["'])((?:(?!\1).)*)\1/g)].map(match => match[2]));
  const domain = key => {
    // A form can offer the same setting twice with different choices, one for each provider.
    const same = siblings.filter(item => item.key === key), field = same[0];
    if (!field) return key === 'apiBlueprintId' ? ['', 'x'] : [base[key]];
    if (same.length > 1 && same.every(item => item.options?.length)) return [...new Set(same.flatMap(item => item.options.map(option => typeof option === 'object' ? option.value : option)))];
    if (isSwitch(field)) return field.options?.length ? field.options : [true, false];
    if (field.options?.length) return field.options.map(option => typeof option === 'object' ? option.value : option);
    return [...new Set(['', ...[...text].filter(value => value && source.includes(key)), 'x'])];
  };
  for (let size = -1; keys.size !== size;) {
    size = keys.size;
    let samples = [{}];
    for (const key of keys) samples = samples.flatMap(sample => domain(key).map(value => ({ ...sample, [key]: value }))).slice(0, 4000);
    for (const sample of samples) try { when(read({ ...sample })); } catch { /* A sample without a needed value is not a real configuration. */ }
  }
  return [...keys].map(key => ({ key, fields: siblings.filter(item => item.key === key), values: domain(key) }));
}
const combinations = domains => domains.reduce((all, { key, values }) => all.flatMap(sample => values.map(value => ({ ...sample, [key]: value }))), [{}]);

function describeSet({ fields, key, values }, allowed) {
  const field = fields.find(item => item.options?.includes(allowed[0])) || fields[0];
  const name = field?.label || (key === 'apiBlueprintId' ? 'API Blueprint' : key);
  if (isSwitch(field)) return `${name} is ${literal(allowed[0])}`;
  if (!field?.options?.length) {
    const named = allowed.filter(value => value !== '' && value !== 'x');
    if (!allowed.includes('')) return allowed.includes('x') || !named.length ? `${name} has a value` : `${name} is ${list(named, 'or')}`;
    return allowed.includes('x') ? `${name} is not ${list(values.filter(value => !allowed.includes(value)), 'or')}` : `${name} is blank`;
  }
  const rest = values.filter(value => !allowed.includes(value));
  return allowed.length > rest.length && rest.length < 4 ? `${name} is not ${list(rest.map(literal), 'or')}` : `${name} is ${list(allowed.map(literal), 'or')}`;
}
function describe(domains, matching) {
  if (!domains.length) return '';
  const per = domains.map(({ key, values }) => values.filter(value => matching.some(sample => sample[key] === value)));
  if (matching.length === per.reduce((total, values) => total * values.length, 1)) {
    return domains.map((domain, index) => per[index].length === domain.values.length ? '' : describeSet(domain, per[index])).filter(Boolean).join(' and ');
  }
  const [first, ...others] = domains, groups = new Map();
  for (const value of per[0]) {
    const text = describe(others, matching.filter(sample => sample[first.key] === value));
    groups.set(text, [...(groups.get(text) || []), value]);
  }
  // When one group needs nothing else, the others hold without naming the first setting.
  const always = groups.has('');
  return [...groups].sort(([one]) => one === '' ? -1 : 0).map(([text, values]) => always && text ? text : [describeSet(first, values), text].filter(Boolean).join(' and ')).join(', or ');
}

/** The condition under which a field is shown, in words. '' means it is always shown. */
export function conditionText(when, siblings = [], base = {}) {
  if (!when) return '';
  if (typeof when !== 'function') return String(when);
  const domains = conditionDomains(when, siblings, base);
  const matching = combinations(domains).filter(sample => { try { return when(sample); } catch { return false; } });
  return describe(domains, matching);
}
/** Help text that depends on other settings, as one sentence per case. */
export function conditionalHelp(help, siblings = [], base = {}) {
  if (typeof help !== 'function') return help;
  const domains = conditionDomains(help, siblings, base), groups = new Map();
  for (const sample of combinations(domains)) {
    const text = help(sample);
    if (text) groups.set(text, [...(groups.get(text) || []), sample]);
  }
  return [...groups].map(([text, samples]) => { const when = describe(domains, samples); return when ? `When ${when}: ${text}` : text; }).join('\n');
}

const settings = {
  condition: ['Condition', 'true or false', 'Expression that is true or false. Select **Show data and functions** to browse data, functions and constants.'],
  maxIterations: ['Maximum iterations', 'number', 'Safety limit. A blank value or 0 uses the property advanced.groupMaxIterations (10,000 when it is missing). A larger collection or a further pass fails with GROUP_ITERATION_LIMIT.'],
  indexVariable: ['Index variable', 'name', 'Variable that holds the number of the pass, starting at 1. Read it as ${vars.index}. ${vars.currentIndex} always holds the same number.'],
  source: ['Collection to iterate', 'list', 'The list to process, for example ${Read-Orders.records}. It is read once, when the loop starts. A single object counts as a list with one item. An empty list runs no pass.'],
  currentElementName: ['Current element name', 'name', 'Variable that holds the current item. Read it as ${vars.currentElement} or, in a path, current-element(). When Batch size is larger than 1, it holds a list of items.'],
  batchSize: ['Batch size', 'number', 'Number of items per pass. The default 1 gives one item at a time.'],
  preservePayload: ['Preserve incoming payload', 'on or off', 'On passes the payload from before the loop to the activity after it. Off passes the result of the last pass.'],
  accumulateOutput: ['Accumulate iteration output', 'on or off', 'On collects the result of every successful pass in one list.'],
  accumulatorVariable: ['Accumulated output variable', 'name', 'Variable for the collected list. If it is declared as a Task Variable, its data type must be array or any. Shown when Accumulate iteration output is on.'],
  localVariables: ['Local variables', 'list of name and value', 'Variables that exist only inside this scope. A local variable hides a Task Variable of the same name until the scope ends.'],
  faultHandlers: ['Fault handlers', 'ordered list', 'The first handler whose **Fault types or codes** match runs. An empty filter matches every fault. **Continue after loop** goes on with **Continuation output** (the fault document when blank). **Propagate fault** passes the fault on.'],
  maxConcurrency: ['Maximum concurrency', 'number', 'How many run at the same time, from 1 to 64.'],
  routeTimeoutSeconds: ['Route timeout (seconds)', 'number', 'Longest time for one route or item. 0 means no limit.'],
};
const setting = (key, extra = {}) => ({ key, label: settings[key][0], type: settings[key][1], help: settings[key][2], ...extra });
const common = 'Every loop also has a **Loop name**, a **Loop type** and a **Parent loop** (Top level, or another loop for nesting).';

/** Loop pages: what the loop does, its settings, an example, its result and its faults. */
export const loops = [
  { type: 'if', title: 'If', summary: 'Runs the enclosed activities once when its condition is true. When it is false, the task goes on with the activity after the loop.',
    fields: [setting('condition', { label: 'If condition', help: 'Evaluated once, before the loop starts.' })],
    example: 'If condition\n${Start.amount} > 1000\n\nTrue:  Create-Approval runs, then Send-Order.\nFalse: only Send-Order runs.',
    output: 'The last activity inside the loop provides the output. When the loop is skipped, the payload from before the loop continues.' },
  { type: 'while', title: 'While True', summary: 'Checks the condition before every pass and repeats while it is true. It can run zero times.',
    fields: [setting('condition', { label: 'While True condition', help: 'Evaluated before every pass. The index refers to the pass that is about to start.' }), setting('maxIterations'), setting('indexVariable')],
    example: 'While True condition\n${vars.hasMore} == true\n\nInside the loop\nRead-Page  → Input: page = ${vars.index}\nAssign hasMore = ${Read-Page.nextPage}',
    output: 'The last pass provides the output. Give a variable that the condition reads a value before the loop, because the first check runs before any activity inside it.' },
  { type: 'for_each', title: 'For Each', summary: 'Runs the enclosed activities once for each item of a list, or once for each number in a range.',
    fields: [{ key: 'iterationMode', label: 'For Each source', type: 'choice', defaultValue: 'collection', help: '**Collection elements** goes through a list. **Counter range** counts from a start to an end number.' }, setting('source'),
      { key: 'start', label: 'Start counter', type: 'number', help: 'First number. Shown for a counter range.' }, { key: 'end', label: 'End counter', type: 'number', help: 'Last number, included. Shown for a counter range.' },
      { key: 'increment', label: 'Increment', type: 'number', help: 'Step between numbers, 1 when blank. A negative step counts down. 0 is an error. Shown for a counter range.' },
      setting('batchSize'), setting('currentElementName'), setting('indexVariable'), setting('maxIterations'), setting('preservePayload'), setting('accumulateOutput'), setting('accumulatorVariable')],
    example: 'Collection to iterate\n${Read-Orders.records}\n\nInside the loop\nSend-Order → Input: message = ${vars.currentElement}\nLog        → message = concat("Order ", ${vars.currentElement.orderId}, " is number ", ${vars.index})',
    output: 'The last pass provides the output. To keep every result, turn on **Accumulate iteration output** and read the list from its variable, for example ${vars.results}.' },
  { type: 'iterate', title: 'Iterate', summary: 'Runs the enclosed activities once for each item or batch of a list. It works like For Each without the counter range.',
    fields: ['source', 'batchSize', 'currentElementName', 'indexVariable', 'maxIterations', 'preservePayload', 'accumulateOutput', 'accumulatorVariable'].map(key => setting(key)),
    example: 'Collection to iterate\n${Read-Customers.rows}\nBatch size\n100\n\nInside the loop\nInsert-Customers → Input: records = ${vars.currentElement}   (a list of up to 100 rows)',
    output: 'The last pass provides the output. To keep every result, turn on **Accumulate iteration output**.' },
  { type: 'repeat', title: 'Repeat Until True', summary: 'Runs the enclosed activities at least once, then repeats them until the condition is true, or a fixed number of times.',
    fields: [{ key: 'mode', label: 'Repeat mode', type: 'choice', help: '**Until a condition is true** checks a condition after each pass. **Fixed number of times** uses a count.' },
      setting('condition', { label: 'Repeat Until True condition', help: 'Evaluated after every pass. It can read the output of the activities inside the loop.' }),
      { key: 'count', label: 'Repeat count', type: 'number', help: 'Number of passes. Shown for Fixed number of times.' }, setting('maxIterations'), setting('indexVariable')],
    example: 'Repeat Until True condition\n${Check-Status.body.status} == "DONE"\n\nInside the loop\nSleep 5 seconds → Check-Status',
    output: 'The last pass provides the output.' },
  { type: 'repeat_on_error', title: 'Repeat on Error Until True', summary: 'Runs the enclosed activities again when one of them fails and nothing inside the loop handles the fault. Studio lists it as **Repeat on Error**.',
    fields: [{ key: 'stopCondition', label: 'Repeat-on-error stop condition', type: 'true or false', help: 'Evaluated after each fault. True stops retrying and passes the fault on. false retries until the retry limit.' },
      { key: 'retryCount', label: 'Maximum retry count', type: 'number', help: 'Further attempts after the first failure. Blank uses the property advanced.retryCount (3 when it is missing).' },
      { key: 'retryIntervalSeconds', label: 'Retry interval (seconds)', type: 'number', help: 'Wait before each further attempt. It cannot be negative.' },
      { key: 'resetOnRetry', label: 'Restore input and variables on retry', type: 'on or off', help: 'On starts every attempt with the payload and variables from before the loop.' }, setting('indexVariable')],
    example: 'Repeat-on-error stop condition\n${context.error.code} == "INVALID_ORDER"\n\nMaximum retry count       3\nRetry interval (seconds)  10',
    output: 'The first successful attempt provides the output. After a successful retry, ${context.error} no longer holds the earlier fault. If all attempts fail, the last fault goes to the Catch of the task or to the calling task.' },
  { type: 'scope', title: 'Scope', summary: 'Runs the enclosed activities once as a unit with its own variables and fault handlers.', fields: [setting('localVariables'), setting('faultHandlers')],
    example: 'Local variables\nattemptId = createUUID()\n\nFault handler\nFault types or codes: HTTP_TIMEOUT, HTTP_CONNECTION\nBehavior: Continue after loop\nContinuation output: ${context.error}',
    output: 'The last activity provides the output. When a handler continues, its **Continuation output** is passed on instead.' },
  { type: 'none', title: 'None', summary: 'Runs the enclosed activities once. Use it to group activities visually and to move them together. It is not a transaction.', fields: [],
    example: 'Validate → Enrich → Map\ninside a loop named Prepare-Order', output: 'The last activity provides the output.' },
  { type: 'critical_section', title: 'Critical Section', summary: 'Lets one job at a time run the enclosed activities. Other jobs wait until it is free.',
    fields: [{ key: 'lockName', label: 'Shared lock name', type: 'name', help: 'Loops with the same name exclude each other, also in different tasks. Blank gives this loop its own lock.' }],
    example: 'Shared lock name\ncustomer-master-file\n\nInside the loop\nRead-File → Change → Write-File',
    output: 'The last activity provides the output. The lock is released when the loop completes, fails or is stopped. The same job can enter the lock again, for example in a Sub Task. The lock works inside one runtime process, not across several machines or processes.' },
  { type: 'transaction_jdbc', title: 'JDBC Transaction', summary: 'Runs all enclosed JDBC activities of one database connection in one transaction. It commits when the loop completes and rolls back when a fault leaves it.',
    fields: [{ key: 'resourceId', label: 'JDBC shared connection', type: 'connection', help: 'Connection of the transaction. When all enclosed JDBC activities use one connection, Studio offers that member connection.' }, setting('localVariables'), setting('faultHandlers')],
    example: 'Insert-Order → Insert-Order-Lines → Update-Stock\nall with the same Database Connection\n\nA fault in Update-Stock also removes the order and its lines.',
    output: 'The last activity provides the output. Work outside the database, such as a sent message or a written file, is not rolled back.' },
  { type: 'pick_first', title: 'Pick First', summary: 'When several transitions match at the same point, follows only the first one instead of all of them.', fields: [],
    example: 'From Read-Order\nSuccess with condition: ${Read-Order.priority} == "HIGH"  → Express\nSuccess with condition: ${Read-Order.amount} > 1000       → Approval\n\nAn order that matches both goes to Express only.',
    output: 'The chosen branch provides the output. Transitions are tried in their order in the task.' },
  { type: 'parallel_for_each', title: 'Parallel For Each', summary: 'Runs the enclosed activities for several items of a list at the same time and returns the results in the order of the list.',
    fields: [setting('source'), setting('batchSize'), setting('maxConcurrency', { defaultValue: 4 }), setting('routeTimeoutSeconds', { defaultValue: 0 }), setting('currentElementName'), setting('indexVariable'), setting('maxIterations')],
    example: 'Collection to iterate   ${Read-Orders.records}\nMaximum concurrency     4\n\nInside the loop\nGet-Price → Input: sku = ${vars.currentElement.sku}\n\nAfter the loop\n${last}  is the list of all results, in the order of the orders',
    output: 'The result is a list with one entry per item, in input order. If an item fails, the others still finish. Then the loop raises GROUP_ROUTES_FAILED with the failed and the completed results in its details.' },
  { type: 'scatter_gather', title: 'Scatter-Gather', summary: 'Sends the same payload to several separate routes at the same time, waits for all of them and collects their results.',
    fields: [setting('maxConcurrency', { defaultValue: 4 }), setting('routeTimeoutSeconds', { defaultValue: 0 })],
    example: 'Start → Get-Customer  ┐\nStart → Get-Orders    ├ inside the loop → Build-Reply after it\nStart → Get-Invoices  ┘\n\nIn Build-Reply\n${last.0} customer, ${last.1} orders, ${last.2} invoices',
    output: 'The result is a list with one entry per route, in the order of the transitions into the loop. If a route fails, the others still finish. Then the loop raises GROUP_ROUTES_FAILED.' },
  { type: 'first_successful', title: 'First Successful', summary: 'Tries separate routes one after another and stops at the first one that succeeds. Use it for a main system with fallbacks.',
    fields: [setting('routeTimeoutSeconds', { defaultValue: 0 })],
    example: 'Start → Call-Main-Service    (tried first)\nStart → Call-Backup-Service  (only if the main service fails)\nStart → Read-Last-Known-Copy (only if both fail)',
    output: 'The first successful route provides the output. If every route fails, the loop raises GROUP_ROUTES_FAILED with the fault of each route.' },
  { type: 'async', title: 'Background Scope', summary: 'Starts the enclosed activities as a separate background job. The task goes on at once and does not wait for the result.',
    fields: [setting('maxConcurrency', { defaultValue: 4, help: 'How many background jobs of this loop may run at the same time, from 1 to 64. When the limit is reached, the task waits until one ends.' }), setting('routeTimeoutSeconds', { defaultValue: 0 })],
    example: 'Receive-Order → [Background Scope: Write-Audit → Send-Notification] → Send-Reply\n\nThe reply does not wait for the notification.',
    output: 'The payload from before the loop goes on unchanged. The result and any fault of the background job appear in its own job, not in this task. The loop must be at the top level.' },
];
export const loopNote = common;
export const loopStructure = 'An ordinary loop needs one entry and one exit. Error transitions may leave it. A conditional transition that leaves it from a branching activity ends the loop early. Start, End, Catch and event activities cannot be inside a loop. Activities belong to one loop; nest loops with **Parent loop**.';

const value = item => item === undefined ? '' : typeof item === 'string' ? JSON.stringify(item) : JSON.stringify(item);
const shorten = text => text.length > 600 ? `${text.slice(0, 600)}…` : text;

/** Sections of one mapping function page, from the examples that Studio's function help shows. */
export function functionSections(fn, help, sample, { p, code, section, table }) {
  const call = args => `${fn.name}(${args.map(value).join(', ')})`;
  const cases = help?.cases || [];
  const context = [sample?.variable && 'The first example also reads sample data of the function trial.', sample?.lookupTables && `The first example uses the lookup table ${JSON.stringify(sample.lookupTables)}.`].filter(Boolean);
  return [
    section('Overview', [p(fn.description), ...(help?.returns ? [p(`Returns: ${help.returns}`)] : [])]),
    section('Signature', [code(fn.signature), p('To insert it, open **Functions** in the Input tab or in Map & Test, and drag the function onto a target field. Studio inserts this template. Replace each placeholder with a field or a constant.'), code(fn.template)]),
    section('Input / example', [
      ...(help?.parameters?.length ? [table(['Argument', 'Needed', 'Meaning'], help.parameters.map(item => [item.name, item.optional ? 'Optional' : 'Required', item.about]))] : [p('This function has no arguments.')]),
      ...(sample ? [p('Example'), code(`${call(sample.args)}\n→ ${shorten(value(sample.result))}`), ...context.map(p)] : []),
      ...(cases.length ? [table(['Expression', 'Result', 'Why'], cases.map(item => [shorten(call(item.args)), item.error ? `Error: ${item.error}` : shorten(value(item.result)), item.note || '']))] : []),
      p('The arguments above are constants. In a mapping you normally pass fields, for example ${Read-Order.amount}.'),
    ]),
    section('Output', [p(help?.returns || fn.description)]),
    section('Errors and usage', [p('A missing required argument or a value of the wrong type fails the mapping. The error names the target field. **Mapping error behavior** of DataCompose decides whether the activity fails, the field is skipped or null is used.'),
      p('To try the function with your own values, open **Help → Function Reference**, search for it and change the values, or select **View example** beside it on the Documentation tab of an activity.')]),
  ];
}

/** One table per XPath version with every function that the XPath palette offers. */
export function xpathPages(help, { p, code, section, table }) {
  return Object.keys(help.xpath).sort().map(version => {
    const entries = Object.entries(help.xpath[version]).sort(([one], [two]) => one.localeCompare(two, 'en'));
    const groups = [['A to C', /^[a-c]/i], ['D to F', /^[d-f]/i], ['G to M', /^[g-m]/i], ['N to R', /^[n-r]/i], ['S to Z', /^[s-w]|^[yz]|^x(?!s:)/i], ['Type conversions (xs:)', /^xs:/i]];
    const row = ([key, item]) => {
      const [name, count] = key.split('#'), example = item.cases?.[0];
      return [`${name}\n${count === '0' ? 'no arguments' : `${count} argument${count === '1' ? '' : 's'}`}`, item.returns, example ? `${example.expression}\n→ ${example.error ? `Error: ${example.error}` : example.result}` : ''];
    };
    return { id: `xpath-${version.replace('.', '-')}-functions`, title: `XPath ${version} functions`, sections: [
      section('Overview', [p(`These ${entries.length} functions are available in XPath ${version} expressions: in the XPath palette of the mapper and in **Help → Function Reference** when you choose XPath ${version}.`),
        p('The examples read this sample document.'), code(help.xml)]),
      ...groups.map(([title, pattern]) => section(title, [table(['Function', 'What you get back', 'Example'], entries.filter(([key]) => pattern.test(key)).map(row))])).filter(part => part.blocks[0].rows.length),
    ] };
  });
}

/** Menu commands as Studio defines them: {name: [{label, detail, shortcut, section}]}. */
export function studioCommands(text, names) {
  const source = ts.createSourceFile('main.tsx', text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX), found = new Map();
  const words = node => !node ? '' : ts.isStringLiteralLike(node) ? node.text
    : ts.isConditionalExpression(node) ? list([...new Set([words(node.whenTrue), words(node.whenFalse)])].filter(Boolean), 'or') : '';
  const collect = (node, into) => {
    if (ts.isObjectLiteralExpression(node)) {
      const part = name => node.properties.find(item => ts.isPropertyAssignment(item) && item.name.getText(source) === name)?.initializer;
      const label = words(part('label'));
      if (label) into.push({ label, detail: words(part('detail')), shortcut: words(part('shortcut')), section: words(part('section')) });
      return;
    }
    if (!ts.isArrowFunction(node)) ts.forEachChild(node, child => collect(child, into));
  };
  const visit = node => {
    if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name) && names.includes(node.name.text) && node.initializer) {
      const commands = [];
      collect(node.initializer, commands);
      found.set(node.name.text, commands);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  for (const name of names) if (!found.get(name)?.length) throw new Error(`Documentation cannot find the Studio commands ${name}`);
  return Object.fromEntries(found);
}

/** Title, purpose and sample settings of each shared connection type. The keys must exist in the connection form. */
const connectionGuides = {
  http: ['HTTP connections', 'Studio offers two kinds in **Resources → Connections**. **HTTP Client Connection** holds the address, sign-in, TLS, proxy and pool for calls to other systems; HTTP Request, REST API Invoke, SOAP Request Reply, GraphQL Invoke and OData Query use it. **HTTP Server Connection** holds the host, port, worker threads, TLS and sign-in for services that MINA offers; HTTP Listener, REST API Receiver and SOAP Service use it. An **HTTP Connection** from an older project can hold both parts. Its **Connector mode** decides which settings are shown: client for outgoing calls, server for incoming requests, both for all.', { baseUrl: 'https://api.example.org', authentication: 'Bearer', bearerToken: '${properties.connections.http.bearerToken}' }],
  ftp: ['FTP Connection', 'Server, sign-in and transfer settings for the FTP activities. Turn on TLS for FTPS.', { host: 'ftp.example.org', port: '21', username: '${properties.connections.ftp.username}' }],
  sftp: ['SFTP Connection', 'Server, sign-in and host key check for the SFTP activities. Sign in with a password or a private key.', { host: 'sftp.example.org', port: '22', username: '${properties.connections.sftp.username}', privateKeyFile: '/opt/mina/keys/id_ed25519' }],
  ems: ['EMS Connection', 'Server, sign-in and driver for the EMS queue and topic activities. The EMS client JAR files must be on the computer that runs the task.', { serverUrl: 'tcp://ems.example.org:7222', username: '${properties.connections.ems.username}' }],
  jms: ['JMS Connection', 'Any JMS provider, including ActiveMQ and JBoss MQ. Choose the provider first: presets fill in the class names and naming settings. The provider JAR files must be on the computer that runs the task.', { connectionFactoryType: 'Direct', serverUrl: 'tcp://mq.example.org:61616' }],
  kafka: ['Kafka Connection', 'Brokers, security protocol and sign-in for the Kafka activities.', { bootstrapServers: 'broker1:9092,broker2:9092', securityProtocol: 'SASL_SSL', authenticationType: 'SCRAM-SHA-512' }],
  pubsub: ['Pub/Sub Connection', 'Google Cloud project and sign-in for the Pub/Sub activities. The emulator can be used for local tests.', { projectId: 'my-project', authenticationType: 'Application Default Credentials' }],
  jdbc: ['Database Connection', 'Database driver, address, sign-in and pool for the JDBC activities. The driver decides which settings are shown.', { driver: 'postgresql', host: 'db.example.org', port: '5432', database: 'orders', username: '${properties.connections.jdbc.username}' }],
  snowflake: ['Snowflake JDBC Connection', 'Account, warehouse, sign-in and pool for the Snowflake activities. The connection window can download table and view definitions, which the activities then offer as fields.', { account: 'myorg-myaccount', warehouse: 'LOAD_WH', database: 'SALES', schema: 'PUBLIC', authenticationType: 'Key Pair Authentication' }],
  amqp: ['AMQP Connection', 'Broker, protocol version and sign-in for the AMQP activities. It supports RabbitMQ, Qpid, ActiveMQ, AMQ and Azure Service Bus.', { brokerType: 'RabbitMQ', hostPort: 'mq.example.org:5672' }],
  sap: ['SAP ECC Connection', 'SAP system, sign-in and pools for the IDoc, RFC, BAPI and table activities. The SAP Java Connector must be on the computer that runs the task. **Retrieve IDoc types** loads the metadata of an IDoc type.', { connectionType: 'dedicated', applicationServerHost: 'sap.example.org', systemNumber: '00', client: '100', username: '${properties.connections.sap.username}' }],
  sap_tid: ['SAP TID Manager', 'Keeps the transaction IDs of tRFC calls and IDocs, so that a repeated delivery is recognised.', { mode: 'active', storageFile: 'data/sap-tids.properties' }],
  trading_partner: ['Trading Partner', 'AS2 names, certificates, addresses and EDI rules of one partner. The AS2 activities use it. **Test connection** checks the profile and its certificates.', { localAs2Id: 'MYCOMPANY', partnerAs2Id: 'PARTNER', endpointUrl: 'https://as2.partner.example' }],
  smtp: ['SMTP Connection', 'Outgoing mail server for Send Email. Use SMTPS or STARTTLS.', { host: 'smtp.example.org', port: '587', security: 'starttls' }],
  imap: ['IMAP Connection', 'Mailbox server for Receive Email.', { host: 'imap.example.org', port: '993', security: 'ssl' }],
  ldap: ['LDAP Connection', 'Directory server for LDAP Search and LDAP Modify, over LDAPS or StartTLS.', { url: 'ldaps://ldap.example.org:636', bindDn: 'cn=mina,ou=services,dc=example,dc=org' }],
};
export function connectionGuide(type, fields) {
  const [title, purpose, example] = connectionGuides[type] || [];
  if (!title) throw new Error(`Documentation has no guide for the connection type ${type}`);
  return { title, purpose, example: Object.entries(example).map(([key, value]) => {
    const field = fields.find(item => item.key === key);
    if (!field) throw new Error(`Documentation example of the ${type} connection names an unknown field: ${key}`);
    return `${field.label || key}: ${value}`;
  }).join('\n') };
}

const retry = {
  logPayload: ['Log Payload', 'true or false', 'On writes the input and output of this activity to the execution log. Payloads can contain personal data.'],
  retryEnabled: ['Retry enabled', 'true or false', 'On runs the activity again when it fails. Turn it on for writes only when the other side can handle duplicates.'],
  retryCount: ['Retry count', 'number', 'Further attempts after the first failure, from 0 to 100.'],
  retryIntervalSeconds: ['Retry interval (seconds)', 'number', 'Wait before the next attempt.'],
  retryBackoff: ['Retry backoff', 'choice', 'Fixed interval waits the same time each time. Exponential backoff doubles the wait after each failure, up to the maximum interval.'],
  retryMaxIntervalSeconds: ['Maximum retry interval (seconds)', 'number', 'Longest wait between two attempts. Blank uses 300 seconds or the retry interval, whichever is greater.'],
  retryMaxElapsedSeconds: ['Retry time budget (seconds, 0 unlimited)', 'number', 'No further attempt starts after this time. An attempt that is running is not interrupted.'],
  retryJitter: ['Randomize retry delay', 'on or off', 'On waits between half and all of the calculated time, so that many jobs do not try again at the same moment.'],
  retryFaultTypes: ['Retry fault types or codes', 'text', 'Only these faults are tried again, for example 429, 503 or HTTP_TIMEOUT. Blank tries again after every fault.'],
};
/** The settings of the Advanced tab with the labels of the editor. */
export const advancedFields = (type, defaults) => [...Object.entries(defaults).map(([key, defaultValue]) => {
  if (!retry[key]) throw new Error(`Documentation has no text for the Advanced setting ${key}`);
  const [label, kind, help] = retry[key];
  return { key, label, type: kind, help, ...(defaultValue === '' ? {} : { defaultValue }) };
}), ...('retryEnabled' in defaults && ['http', 'rest', 'soap'].includes(type) ? [{ key: 'retryRespectRetryAfter', label: 'Honor Retry-After from the server', type: 'on or off', defaultValue: false, help: 'On waits as long as the server asks for in its Retry-After header.' }] : [])];

const callerProperties = 'A calling task can also send **properties**: free name and value pairs beside the input, such as region = EU. They are not part of the input schema. Read one as ${context.properties.region} and the whole list as ${context.properties}, in every mapping, condition, script and log message of this task. A property that the caller did not send is empty.';
/** What a tab shows when the contract has no field table for it, or needs more than the table. */
const tabNotes = {
  'start start': {
    Configuration: ['**TASK INPUT INTERFACE** defines what the task receives. Under **Input schema**, select a project schema or enter an inline schema. The fields of the schema then appear on every Call Sub Task that calls this task, and in the Data tree of this task.',
      '**Properties (optional)** lists the properties that callers in this project send, for example Sent by callers in this project: region, priority. You do not declare them here. Add them on Call Sub Task.'],
    Input: ['Start has no Input tab. A Sub Task gets its input from the Call Sub Task that calls it. A task that you start yourself gets it from the Run window, the Debug window or a MYPYUnit case.', callerProperties,
      'For a test, enter properties in **Properties from the caller** in the Run and Debug windows, or as properties in the **Start input** of a MYPYUnit case.'],
    Output: ['Start passes on the input of the task. With an input schema, each field appears by name. **Properties from the caller** lists the property names that callers in this project send. Drag one onto a target to map ${context.properties.region}.'],
  },
  'end end': {
    Configuration: ['End defines what the task returns. Select a project schema or enter an inline schema as the output schema. The Input tab then shows one target for each field. Without a schema, map one value as the result.'],
    Input: ['Map the result of the task here. A calling task reads these fields from its Call Sub Task activity.'],
    Output: ['The mapped result is the output of the task. A task that was started over HTTP or by a message does not send it anywhere by itself; use HTTP Response, Reply Message or a send activity for that.'],
  },
  'call_task call': {
    Configuration: ['Choose the target in **Sub Task**. Double-click the activity on the canvas to open that task. **DYNAMIC SUB TASK ROUTING** chooses the target at run time: the dynamic expression counts first, and the selected Sub Task is used when the expression is blank. A name that does not exist raises TASK_NOT_FOUND.'],
    Input: ['The Input tab has two parts: the input fields of the called task, and **Properties**.',
      '**Properties** are optional name and value pairs that travel beside the input. Add a property, enter its **Name**, and map its **Value**. Names must be different. The called task reads the value as ${context.properties.name} without any change to its input schema.',
      'Map ${context.properties} onto the **Properties** row to pass on every property that this task received itself. Properties are not passed on to deeper calls by themselves.',
      'Use the input schema for business data that the called task needs. Use properties for technical extras such as a region, a priority or a trace ID.'],
    Output: ['The output is the result that the End of the called task returns, with the fields of its output schema. With **Spawn without waiting**, it only says that the task was started. Properties are not returned; map a value onto End when the caller needs it.'],
  },
  'timer schedule': { Input: ['The Scheduler starts the task, so nothing is mapped into it.'] },
  'file poll': { Input: ['File Poller starts the task, so nothing is mapped into it. All settings are on the Configuration tab.'] },
  'http_listener listen': { Input: ['HTTP Listener starts the task when a request arrives, so nothing is mapped into it.'] },
  'jdbc health_check': { Input: ['The activity needs only its connection.'] },
  'avro parse': { Configuration: ['Select the writer schema from the project schemas and the Avro mode: container for files, datum or single-object for one value. A reader schema is optional; it adds defaults and renamed fields of a newer schema version. A container carries its own writer schema.'] },
  'script_transform transform': { Configuration: ['Write the script in **Transform script**, or begin with one of the **STARTING POINTS**. Select the input and output format and, if you have one, schemas for both sides. Turn on several outputs to return more than one document. Test it on the **Map & Test** tab.'] },
  'rethrow rethrow': { Configuration: ['Rethrow has no settings. Place it after Catch, or in a fault handler.'], Output: ['Rethrow never continues, so it has no output.'] },
  'throw throw': { Output: ['Throw never continues, so it has no output.'] },
  'basic get_shared_variable': { Configuration: ['Choose the variable in **Shared variable resource**. Its scope (Job or Application) and data type come from Resources → Shared Variables. **Manage shared variables** opens that list.'], Input: ['The activity reads the variable that you select on the Configuration tab. Nothing is mapped into it.'] },
  'basic set_shared_variable': { Configuration: ['Choose the variable in **Shared variable resource**. Its scope (Job or Application) and data type come from Resources → Shared Variables. **Manage shared variables** opens that list.'] },
  'basic edi_split': { Configuration: ['There is nothing to set. Map the file in Input.'] },
  'basic edi_ack_read': { Configuration: ['There is nothing to set. Map the document in Input. The activity recognises 997, 999, TA1 and CONTRL by the document itself.'] },
  'basic cloudevent_encode': { Configuration: ['Enter the attributes of the event: **CloudEvent source**, **CloudEvent type**, **CloudEvent subject** and **CloudEvent datacontenttype**. They are locked while Event attributes is mapped in Input.'] },
  'basic cloudevent_decode': { Configuration: ['There is nothing to set. Map the event in Input.'] },
  'basic asyncapi_validate': { Output: ['The checked payload goes on unchanged. Read it with ${last} or from the activity that produced it.'] },
};
export const tabNoteKeys = Object.keys(tabNotes);
export const tabNote = (type, operation, tab) => tabNotes[`${type} ${operation || 'default'}`]?.[tab] || [];

const operationSummaries = new Map(`
file read|Reads a whole file as text or as Base64. For very large files, use one of the Read File in Batches activities.
file read_batch_delimited|Reads a delimited or fixed-width file in parts, so that a very large file never has to be in memory at once. Each run returns the next batch. Repeat it until endOfFile is true.
file read_batch_text|Reads a text file in parts. Each run returns the next lines. Repeat it until endOfFile is true.
file read_batch_xml|Reads the repeating elements of a large XML file in parts. Each run returns the next elements. Repeat it until endOfFile is true.
file read_batch_json|Reads the records of a large JSON file in parts. Each run returns the next records. Repeat it until endOfFile is true.
file write|Writes text or Base64 content to a file. It can add to the end of a file, replace a file and create missing folders.
file list|Lists the files and folders that match a name pattern.
file delete|Deletes a file, or the files that match a pattern. This cannot be undone.
file rename|Moves or renames a file.
file copy|Copies a file.
file checksum|Calculates a checksum of a file and, if you want, compares it with an expected value.
file compare_content|Tells whether two files hold exactly the same bytes.
file mkdir|Creates a folder.
file exists|Tells whether a file or folder exists. A missing file is not an error.
file path_parts|Splits a path into folder, name and extension. It does not open the file.
file wait|Waits until a file appears, changes or disappears.
file poll|Starts a task when files in a folder are created or changed.
ftp get|Downloads a file from an FTP server.
ftp put|Uploads a file to an FTP server.
ftp delete|Deletes a file on an FTP server.
ftp dir|Lists a folder on an FTP server.
ftp change_dir|Checks that a folder on an FTP server can be opened and returns its path.
sftp get|Downloads a file from an SFTP server.
sftp put|Uploads a file to an SFTP server.
sftp delete|Deletes a file on an SFTP server.
sftp dir|Lists a folder on an SFTP server.
sftp change_dir|Checks that a folder on an SFTP server can be opened and returns its path.
soap service|Starts a task for each request to a SOAP service that MINA offers.
soap request_reply|Calls an operation of a SOAP web service and returns its reply.
jms get_queue_message|Reads messages from a JMS queue in the middle of a task. When the queue stays empty, received is false after the timeout.
jms receive_message|Starts a task for each message on a JMS queue or topic.
jms request_reply|Sends a JMS message and waits for the reply to it.
jms send_message|Sends a message to a JMS queue or topic.
jms reply_message|Answers a JMS message at the reply address that it carries.
jms wait_request|Waits in the middle of a task for a JMS request, up to the time limit.
pubsub subscribe|Starts a task for each message of a Google Cloud Pub/Sub subscription.
pubsub publish|Publishes a message to a Google Cloud Pub/Sub topic.
jdbc insert|Inserts one row, or a batch of rows, into a database table.
jdbc update|Changes rows of a database table. It can insert the row when none matched.
jdbc query|Reads rows from a database.
jdbc metadata|Lists the tables and columns of a database schema.
jdbc health_check|Checks that the database can be reached and accepts the sign-in.
jdbc truncate|Removes all rows of a database table.
jdbc delete|Deletes rows of a database table.
jdbc call|Calls a stored procedure or function and returns its output parameters and result sets.
jdbc dynamic|Runs SQL that is known only at run time.
snowflake insert|Inserts rows into a Snowflake table.
snowflake query|Reads rows from Snowflake.
snowflake update|Changes rows of a Snowflake table, or merges rows into it.
snowflake delete|Deletes rows of a Snowflake table.
snowflake bulk_load|Loads files into a Snowflake table through a stage.
amqp receive|Starts a task for each message of an AMQP queue or subscription.
amqp get|Reads messages from an AMQP queue in the middle of a task.
amqp send|Sends a message to an AMQP queue, topic or exchange.
amqp dead_letter|Moves a received message to the dead-letter queue, with a reason.
xml parse|Turns XML text into fields that you can map.
xml render|Turns mapped fields into XML text.
json parse|Turns JSON text into fields that you can map.
json render|Turns mapped fields into JSON text.
avro parse|Reads Apache Avro data into records.
avro render|Writes records as Apache Avro data.
flat parse|Reads CSV and other delimited or fixed-width text into records.
flat render|Writes records as CSV or other delimited or fixed-width text.
excel read|Reads the sheets of an Excel workbook as records.
excel write|Writes records to an Excel workbook (.xlsx).
`.trim().split('\n').map(line => line.split('|')));
/** What one operation does, for activity types that share a summary. */
export const operationSummary = (type, operation) => operationSummaries.get(`${type} ${operation}`);

const fallbackTexts = {
  Configuration: 'This activity has no settings of its own beyond its display name.',
  Input: 'Nothing is mapped into this activity.',
  Output: 'This activity returns no fields of its own.',
};
export const emptyTab = tab => fallbackTexts[tab];

/** The Example blocks of one activity tab. */
export function exampleBlocks(example, tab, { p, code }) {
  if (!example) return [];
  const rows = example[tab.toLowerCase()];
  if (tab === 'Output') return rows.length ? [{ kind: 'heading', text: 'Example' }, code(rows.map(([expression, meaning]) => `${expression}\n    ${meaning}`).join('\n'))] : [];
  return [...(rows.length ? [{ kind: 'heading', text: 'Example' }, code(rows.join('\n'))] : []),
    ...(tab === (example.input.length || !example.configuration.length ? 'Input' : 'Configuration') ? example.notes.map(p) : [])];
}

/** Menus, commands, shortcuts and themes as Studio lists them. */
export function menuPages(commands, themes, { p, section, table }) {
  // The detail of this command is the name of the tab that was closed last.
  const details = { 'Reopen Closed Task Tab': 'Open the task tab that was closed last', 'Rename Application': 'Change the name of the project', 'Edit Environment Properties': 'Open the properties of the active environment' };
  const rows = list => list.map(item => [item.label, details[item.label] || item.detail || '', item.shortcut || '']);
  commands = { ...commands, menuToolCommands: [...(commands.menuToolCommands || []), ...(commands.toolCommands || [])].sort((left, right) => left.label.localeCompare(right.label, 'en')) };
  const menus = [['Edit menu', 'editCommands'], ['View menu', 'viewCommands'], ['Insights menu', 'insightCommands'], ['Run menu', 'runCommands'], ['Tools menu', 'menuToolCommands'], ['Window menu', 'windowCommands'], ['Help menu', 'helpCommands']];
  return [
    { id: 'studio-commands', title: 'Menus and commands', sections: [
      section('Overview', [p('Every command of the Studio menus, with what it does and its shortcut. Press Ctrl+Shift+P to open **Commands** and find them by name. The commands of the **Tools** menu are not in that list. The File menu and the ribbon are described in the Studio workspace guide.')]),
      ...menus.filter(([, name]) => commands[name]).map(([title, name]) => section(title, [table(['Command', 'What it does', 'Shortcut'], rows(commands[name]))])),
    ] },
    { id: 'studio-themes', title: 'Themes', sections: [section('Overview', [
      p('Choose a theme in the **Theme** list at the top of Studio or in **View**. The choice is kept on this computer. MINA Phoenix has **Light** and **Dark** buttons beside the list. **Theme motion** pauses the movement of an animated theme. If your system asks for reduced motion, themes hold still.'),
      table(['Theme', 'Look'], themes.map(item => [item.label, item.detail || '']))])] },
  ];
}
