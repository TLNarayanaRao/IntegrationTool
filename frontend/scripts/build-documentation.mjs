// Build an offline reference from the same contracts used by Studio.
// Only checked-in product definitions and an explicit guide allowlist are read.
import fs from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash } from 'node:crypto';
import { spawnSync } from 'node:child_process';
import ts from 'typescript';
import { connectorDetails, connectorFieldHelp } from './connector-documentation.mjs';
import { developerPages, developerSources } from './developer-documentation.mjs';
import { fieldDescription, missingFieldDescriptions } from './field-documentation.mjs';
import { documentationPython } from './documentation-python.mjs';
import { sampleReference } from './sample-documentation.mjs';
import { Resvg } from '@resvg/resvg-js';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '../..');
const out = path.join(root, 'frontend/public/help');
// A checkout may use CRLF even though the generated help files use LF.
const normalizeLineEndings = text => text.replace(/\r\n/g, '\n');
const read = async name => normalizeLineEndings(await fs.readFile(path.join(root, name), 'utf8'));
const slug = text => String(text).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
const sha = text => createHash('sha256').update(text).digest('hex');
const readHelpAsset = async (directory, name) => {
 const bytes = await fs.readFile(path.join(directory, name));
 return /\.(json|js|svg)$/.test(name) ? Buffer.from(normalizeLineEndings(bytes.toString('utf8'))) : bytes;
};
const guides = [
 ['Operations', 'Runtime-Lookups.md'],
 ['Operations', 'RECENT_ACTIVITY_REGRESSION_2026-11-17.md'],
 ['Transformations', 'MAPPER_DOCUMENT_OPERATIONS.md'],
 ['Transformations', 'DATA_NESTED_STREAMING.md'],
 ['Transformations', 'DATA_GROUPS_VALIDATION.md'],
 ['Transformations', 'MAPPER_ASSISTED_MAPPING.md'],
 ['Transformations', 'TRANSFORM_RUNTIME_FEATURES.md'],
 ['Transformations', 'MAPPING_CONFORMANCE.md'],
 ['Connectors', 'KAFKA_ACTUAL_THROUGHPUT.md'],
 ['Connectors', 'PUBSUB_THROUGHPUT.md'],
 ['Connectors', 'JMS_BATCH_REUSE.md'],
 ['Operations', 'ACTIVITY_RESILIENCE.md'],
 ['Connectors', 'SENDER_PERFORMANCE.md'],
 ['Connectors', 'COMPLETE_FLOW_THROUGHPUT.md'],
 ['Connectors', 'MESSAGING_THROUGHPUT.md'],
 ['Connectors', 'LIVE_MESSAGING_VERIFICATION.md'],
 ['Operations', 'REMAINING_ACTIVITY_RESOURCE_VERIFICATION.md'],
 ['Connectors', 'HTTP_DATABASE_MEMORY_VERIFICATION.md'],
 ['Connectors', 'SFTP_WINDOWS_MEMORY_FIX.md'],
 ['Connectors', 'CONNECTOR_SOAK_RESULTS.md'],
 ['Connectors', 'FILE_TRANSFER_DATABASE_READINESS.md'],
 ['Getting started', 'DOCUMENTATION.md'],
 ['Studio', 'INTEGRATION_LIBRARIES.md'],
 ['Studio', 'PLATFORM_INTEGRATION.md'],
 ['Studio', 'MYPYUNIT.md'],
 ['Samples', 'STUDIO_SAMPLE_PROJECTS.md'],
 ['Studio', 'GROUPS.md'],
 ['Deployment', 'STUDIO_ONE_TIME_INSTALL_KEY.md'],
 ['Deployment', 'DEPLOYMENT_RECOVERY.md'],
 ['Connectors', 'TRADING_PARTNERS.md'],
 ['Studio', 'JIRA_STORY.md'],
 ['Data', 'PARSE_RENDER_ACTIVITIES.md'],
 ['Data', 'MAINFRAME_AND_PROTOBUF.md'],
 ['Studio', 'LOG_ACTIVITY.md'],
 ['Mapping', 'TRANSFORMATION_CAPABILITIES.md'], ['Studio', 'DEBUG_TESTING.md'], ['Studio', 'DEBUGGING.md'], ['Studio', 'execution-analytics.md'], ['Studio', 'FILE_UTILITIES.md'],
 ['Operations', 'RUNTIME_LOGGING.md'], ['Operations', 'LINUX_SETUP.md'],
 ['Deployment', 'PYTHON_EXPORT.md'], ['Deployment', 'CONTAINER_DEPLOYMENT.md'], ['Deployment', 'GITHUB_ACTIONS_EAR.md'], ['Deployment', 'BUILDING_AND_DISTRIBUTION.md'], ['Deployment', 'STUDIO_MULTIUSER_WINDOWS.md'],
 ['Deployment', 'VENDOR_DRIVERS.md'], ['Deployment', 'ENVIRONMENT_VARIABLES.md'],
 ['Connectors', 'SAP_INTEGRATION.md'], ['Connectors', 'EMS_RUN_CONNECTION_REUSE.md'],
 ['Connectors', 'KAFKA_PUBLISHING.md'], ['Connectors', 'HTTP_REST_CAPABILITIES.md'], ['Connectors', 'HTTP_REST_ACTIVITY_VERIFICATION.md'], ['Security', 'SECURITY_REVIEW_2026-09-22.md'],
 ['Security', 'WEB_DEPENDENCY_SECURITY.md'],
];
const sourceFiles = [...new Set(['frontend/src/main.tsx', 'frontend/src/ActivityPalette.tsx', 'frontend/src/canvasWires.ts', 'frontend/src/studioObjectName.ts', 'frontend/src/taskEntry.ts', 'frontend/src/starterOperations.json', 'frontend/src/routerSample.ts', 'frontend/src/ApiBlueprint.tsx', 'frontend/src/ActivityEditor.tsx', 'frontend/src/activities/integrationToolkit.ts', 'frontend/src/activities/messageStores.ts', 'frontend/src/activities/httpContracts.ts', 'frontend/src/activities/dataContracts.ts', 'frontend/src/WsdlPanel.tsx', 'frontend/src/activityDocumentation.ts', 'frontend/src/idocParser.ts','frontend/src/activityResilience.ts', 'frontend/src/ActivityPicker.tsx', 'frontend/src/mapper-functions.ts', 'frontend/package.json', 'backend/app/runtime.py', 'backend/app/flow_intake.py', 'backend/app/sap.py', 'backend/app/java_bridge.py', 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java', 'frontend/scripts/connector-documentation.mjs', 'frontend/scripts/build-documentation.mjs', 'scripts/build-documentation-pdf.py', 'frontend/public/help/documentation.js', 'frontend/public/help/documentation.css', 'frontend/public/help/index.html', ...developerSources, ...guides.map(([, f]) => `docs/${f}`)])];
const aiCatalogPath = 'backend/app/ai_activity_catalog.json';
const updatingAiCatalog = process.argv.includes('--update-ai-catalog');
const catalogPath = 'frontend/public/samples/catalog.json';
const sampleCatalog = JSON.parse(await read(catalogPath));
const samplePath = file => `frontend/public${file}`;
const toolSampleSource = 'frontend/src/toolSamples.ts';
const testCardSource = 'frontend/src/mypyUnitSampleCards.ts';
const routingProjectPath = 'frontend/public/samples/mypyunit-order-routing.json';
const routingSuitePath = 'frontend/public/samples/mypyunit-order-routing-suite.json';
const workbenchSuitePath = 'frontend/public/samples/mypyunit-test-workbench-suite.json';
const workbenchPath = 'frontend/public/samples/mypyunit-test-workbench.json';
sourceFiles.push(...new Set([
 'frontend/scripts/sample-documentation.mjs', catalogPath, toolSampleSource, testCardSource,
 workbenchSuitePath, workbenchPath, routingSuitePath, routingProjectPath,
 ...sampleCatalog.map(sample => samplePath(sample.file)),
]));
const sources = new Map(await Promise.all(sourceFiles.filter(name => !updatingAiCatalog || name !== aiCatalogPath)
 .map(async name => [name, await read(name)])));
sources.set('frontend/scripts/field-documentation.mjs', await read('frontend/scripts/field-documentation.mjs'));
sources.set('frontend/scripts/documentation-python.mjs', await read('frontend/scripts/documentation-python.mjs'));
sources.set('scripts/documentation-requirements.txt', await read('scripts/documentation-requirements.txt'));
const artwork = new Map();
for (const directory of ['frontend/public/activity-icons','frontend/src/assets/activity-icons']) {
 for (const name of (await fs.readdir(path.join(root,directory))).sort()) {
  if (/\.(svg|png)$/.test(name)) artwork.set(name, await readHelpAsset(path.join(root, directory), name));
 }
}
const fingerprint = sha([...sources].map(([name,body]) => `${name}\n${body}`).join('\n') + [...artwork].map(([name,body]) => `${name}:${sha(body)}`).join('\n'));
if (process.argv.includes('--check') && !updatingAiCatalog) {
 const receipt = JSON.parse(await read('frontend/public/help/documentation-build.json'));
 if (receipt.fingerprint !== fingerprint) throw new Error('Documentation is stale. Run npm run docs:build.');
 for (const [name, digest] of Object.entries(receipt.files)) {
  if (sha(await readHelpAsset(out, name)) !== digest) throw new Error(`Documentation artifact changed or missing: ${name}. Run npm run docs:build.`);
 }
 console.log('Documentation source coverage and PDF/web fingerprints verified.');
 process.exit(0);
}
// Extract named pure declarations with the TS parser, never regex-evaluate UI code.
function declarations(file, names, stripIcons = false) {
 const source = ts.createSourceFile(file, sources.get(file), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
 const found = new Map();
 for (const statement of source.statements) {
  if (ts.isFunctionDeclaration(statement) && statement.name && names.includes(statement.name.text)) found.set(statement.name.text, statement.getText(source).replace(/^export\s+/, ''));
  if (ts.isVariableStatement(statement)) for (const d of statement.declarationList.declarations) {
   if (ts.isIdentifier(d.name) && names.includes(d.name.text)) {
    let init = d.initializer;
    if (stripIcons && d.name.text === 'packs') {
     const transform = ts.transform(init, [ctx => node => {
      const visit = n => ts.isPropertyAssignment(n) && n.name.getText(source) === 'icon' ? undefined : ts.visitEachChild(n, visit, ctx);
      return ts.visitNode(node, visit);
     }]);
     init = transform.transformed[0];
    }
    found.set(d.name.text, `const ${d.name.text} = ${ts.createPrinter().printNode(ts.EmitHint.Expression, init, source)};`);
   }
  }
 }
 for (const name of names) if (!found.has(name)) throw new Error(`Documentation extractor cannot find ${name} in ${file}`);
 return names.map(name => found.get(name)).join('\n');
}
const contractNames = ['f', 'd', 'commonErrors', 'httpRequestFields', 'httpRequestOccurrences', 'httpInputMappings', 'HTTP_METHODS', 'isMapperActivity', 'activityContract', 'runtimeMappableInputs'];
const documentationNames = ['activityDocumentation'];
const resilienceNames = ['supportsOutboundRetry', 'supportsActivityCircuit', 'activityCircuitDefaults', 'activityCircuitErrors'];
const mainNames = ['packs', 'advancedDefaults', 'defaultProperties', 'amqpTlsEnabled', 'connectionFieldSets', 'connectionDefaults', 'groupConfigDefaults', 'connectorType', 'connectorPropertyPrefix', 'protocolPropertyTemplates'];
// Activity pack contracts that activityContract spreads in from frontend/src/activities.
const packContractNames = ['integrationToolkitContracts'];
const extracted = declarations('frontend/src/idocParser.ts', ['usesJidocLibrary']) + '\n' + declarations('frontend/src/activityResilience.ts', resilienceNames) + '\n' + declarations('frontend/src/activities/integrationToolkit.ts', packContractNames) + '\n' + declarations('frontend/src/activities/messageStores.ts', ['messageStoreContracts']) + '\n' + declarations('frontend/src/activities/httpContracts.ts', ['httpPagingFields', 'httpPagingOutputs', 'soapContract']) + '\n' + declarations('frontend/src/activities/dataContracts.ts', ['fileContract', 'jdbcContract']) + '\n' + declarations('frontend/src/ActivityEditor.tsx', contractNames) + '\n' + declarations('frontend/src/activityDocumentation.ts', documentationNames) + '\n' + declarations('frontend/src/main.tsx', mainNames, true) + '\nexport {' + [...contractNames, ...documentationNames, ...mainNames, ...resilienceNames].join(',') + '};';
const compile = code => ts.transpileModule(code, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext } }).outputText;
const load = code => import(`data:text/javascript;base64,${Buffer.from(compile(code)).toString('base64')}`);
const defs = await load(extracted);
// AI Build keys activities by type and operation; provider variants (JBoss MQ
// on the JMS engine) share their base entry, so only base entries are listed.
const aiCatalog = '[\n' + defs.packs.flatMap(pack => pack.items.filter(entry => !entry.variant).map(entry => {
 const node = {type:entry.type,config:{operation:entry.operation}};
 const contract = defs.activityContract(node);
 const required = [...contract.configuration,...defs.runtimeMappableInputs(node,contract)]
  .filter(field => field.required && field.key !== 'resourceId' && !field.when);
 return '  ' + JSON.stringify({
  type:entry.type,operation:entry.operation,label:entry.label,category:pack.name,
  resource:contract.configuration.find(field => field.key === 'resourceId')?.resourceType,
  required:Object.fromEntries(required.map(field => [field.key,field.label || field.key])),
 });
})).join(',\n') + '\n]\n';
if (updatingAiCatalog) {
 await fs.writeFile(path.join(root,aiCatalogPath),aiCatalog);
 process.exit(0);
}
if (await read(aiCatalogPath) !== aiCatalog) {
 throw new Error('AI Build activity coverage is stale. Run node scripts/build-documentation.mjs --update-ai-catalog.');
}
const { mapperFunctionCatalog } = await load(sources.get('frontend/src/mapper-functions.ts'));
const p = text => ({ kind: 'p', text });
const code = text => ({ kind: 'code', text });
const section = (title, blocks) => ({ title, blocks });
const table = (columns, rows) => ({ kind: 'table', columns, rows });
// Documentation describes driver setup without reproducing provider-owned class names.
// Preserve those identifiers in runtime configuration: they are not MINA branding.
const documentedDefault = field => ['connectionFactoryClass', 'jndiContextFactory'].includes(field.key.split('.').at(-1)) && field.defaultValue
 ? '[Provider-specific class supplied by the runtime; use the exact class from your driver documentation when overriding.]'
 : JSON.stringify(field.defaultValue);
const fields = (values, context={}) => table(['Field / key', 'Type / required', 'Details'], values.map(f => [
 `${f.label || f.key}\n${f.key}`,
 `${f.type || (f.password ? 'password' : f.options ? 'select' : 'text')}\n${f.required === true ? 'Required' : f.required === false ? 'Optional' : 'Configuration setting'}`,
 [fieldDescription(f, context), f.options?.length ? `Choices: ${f.options.join(', ')}` : '', f.defaultValue !== undefined ? `Default: ${documentedDefault(f)}` : '', f.when ? `Shown when: ${String(f.when)}` : '', f.resourceType ? `Connection type: ${f.resourceType}` : '', f.resourceTypes ? `Connection types: ${f.resourceTypes.join(', ')}` : '', f.placeholder ? `Example / hint: ${f.placeholder}` : '', f.readOnly ? 'Read-only' : ''].filter(Boolean).join('\n'),
 ]));
const errorPolicy = [p('On error: propagate (default), continue with an error document, or ignore and continue. Error output variable selects where the fault is exposed; Include activity input in fault is enabled by default. Including payloads in faults or logs may expose sensitive data. An empty declared-fault list does not guarantee that execution cannot fail.')];
const pages = [];
function add(id, title, category, sections, extra = {}) { pages.push({ id, title, category, sections, ...extra }); }
add('overview', 'MINA documentation', 'Getting started', [section('Overview', [p('Mediation, Integration and Automation. This installed reference covers Studio, activities, tasks, loops, mapping functions, shared connections, runtime, deployment and Control Plane. It is available offline and contains no project data or credentials.'), p('Activity fields are extracted from the Studio editor contracts. A shared field marked optional may still be needed for a selected mode or provider. Dynamic schemas are project-specific; the guide explains how Studio derives them rather than inventing their fields.'), p('Use the tree or search to choose a topic. Activity pages have Configuration, Input, Output, Advanced and Errors tabs. Download the complete PDF for the same reference in a portable format.'), p('Scope: this is a product reference, not a claim of provider certification or production security readiness. Read the Security section before shared or production deployment.')])]);
add('tasks', 'Tasks, sub-tasks and event starters', 'Studio', [
 section('Configuration', [p('New projects open with a callable Subtask containing Start and End. Add a Starter Task for a configured event such as an HTTP listener or scheduler. Give each task a unique name. Studio replaces spaces in object names with hyphens. Start and End define the Subtask input and output boundaries. Call Sub Task selects a target and may resolve a dynamic override at runtime. Keep an explicit fallback when packaging must discover a called task.'), p('Create activities on the canvas and connect transitions. For Success with condition, use Edit condition to browse Data, Functions, and Constants, insert operands, and test with sample JSON. The source activity output is last. Validate Task and Validate Project before Run or Debug. Nested calls are shown in the debug process/activity tree.')]),
 section('Input', [p('Declare the task input using an inline schema or a project schema. Call Sub Task maps into that interface. Event starters receive data from their configured system; they do not require mapping an inbound event from a preceding activity. Real providers still require valid connection and listener configuration.')]),
 section('Output', [p('Map the End activity to the task output interface. A waiting Call Sub Task publishes the called result. Spawn without waiting does not provide the synchronous business result. Project-selected schemas determine actual child fields.')]),
 section('Advanced', [p('Run and ordinary Debug keep continuous starters ready for events until stopped. Activity Testing opens a paused session without starting event listeners. Debug stepping and breakpoints affect the active job; test-bench Run once executes only the selected activity, not a complete process.')]),
 section('Errors', [p('Connect specific error paths or use Catch and Rethrow. Unhandled sub-task errors propagate to the caller. Missing task references, broken mappings, unavailable providers and malformed loop graphs require correction before reliable execution.')]),
]);
add('mapping', 'Input mapping, schemas and expressions', 'Studio', [section('Mapping workflow', [p('Select an activity and open Input. Drag Data fields, Functions or Constants onto a target, or type an expression. The expanded input editor provides more space and applies edits only after Apply mappings. For typed suggestions enter a dot in a data expression, or press Ctrl+Space; Enter or Tab accepts a suggestion.'), code('${input.customer.id}\n${properties.routing.destination}\n${Previous-Activity.result}\n${vars.currentElement}'), p('Use the Data tree for the actual saved reference names. A constant string is different from an expression; keep datatype conversion and quoting appropriate for the target. Structural schema nodes are populated through child fields; supported union/scalar targets accept whole values.'), p('Repeating targets support For Each and For Each Group. Conditional mappings support If, When/Otherwise and Choose. String literals require matching single or double quotes; numeric and boolean literals are unquoted. Invalid mappings appear dark red. Enter validates the field, keeps focus on an invalid value, and advances to the next field after success. Conditions support parentheses, not, and, or, comparisons and function calls; quoted text is preserved. For example: (${input.amount} > 10 and contains(${input.status}, \"ready\")) or false.'), p('Project functions use named parameters such as $value in their definitions, and custom:normalize(${input.name}) when called. Nested project functions work in DataCompose, activity Input mappings, Map & Test and Engine Python. Calls must supply the declared argument count; missing definitions and excessive recursion produce errors. Built-in function pages list signatures and insertion templates, not guaranteed outputs for every input datatype.'), p('JDBC named parameters such as :orderId create Input parameters.orderId after SQL analysis. Set the parameter datatype before mapping. SAP IDoc fields derive from fetched metadata; XML/JSON/flat data fields derive from the chosen schema. Call Sub Task fields derive from the selected task interface. Refresh metadata and validate after changing contracts.')])]);
add('schema-contracts', 'Transformation contracts and validation', 'Mapping', [section('Supported contracts', [p('DataCompose uses the current selected project schema. JSON schema trees resolve local references and nullable scalar types; recursive structures are bounded. Runtime contract checks support local references, required fields, scalar types, enum/const, additional properties, allOf/anyOf/oneOf/not, array size and uniqueness, tuple items, string length, numeric bounds and multipleOf. Patterns and patternProperties use the bounded regex dependency. Common string formats, conditional contracts, property names, dependencies and contains counts are validated. Remote references and complete JSON Schema conformance remain outside the supported subset.'), p('JSON Parse returns the parsed value directly. Duplicate-key policy supports First wins, Last wins or Error. JSON Render includes all mapped root fields and supports removing null properties. String constants use quotes; numbers, booleans and JSON object/array constants retain their types in Studio and Engine Python.'), p('SFTP uses system or configured known-hosts files and verifies host keys by default. Private-key files, passphrases, SSH agent selection and connection timeouts are shared by Studio and Python archives. Explicitly disabling host-key verification permits unknown hosts.')])]);
add('ai-intermediate-contracts', 'AI Build intermediate documents', 'Integration', [
 section('Describe the next input', [p('Add a named HTTPS lookup, then describe its output on a separate line using synthetic values. Select a result or a nested collection for a later request. Supply a concrete response example when the structure cannot be inferred.'),
 code('Customer: GET https://integration.example.org/customers/{customerId}\nCustomer returns JSON {"profile":{"addresses":[{"zip":"12345"}]}}\nNotify: POST https://integration.example.org/notify\nPass Customer.profile to Notify as input.')]),
 section('Check the flow', [p('Inspect Enrichment, each Call Sub Task and its Start. In MYPYUnit review AI Intermediate contracts. Replace example URLs and configure real connections before executing. Publication continues to use the transformed document.')])
]);
add('batch-control-totals', 'Check Control Totals', 'Integration', [
 section('Before publication', [p('Map Records to a single collection and supply an expected count or total. Enter a relative amount path such as pricing.net. A blank amount path works for numeric arrays. Use decimal text to preserve precision. Absolute tolerance defaults to zero and includes its boundary.')]),
 section('Handle mismatches', [p('Fail raises ControlTotalError. Report returns valid, reason, errors, actualCount, actualTotal and difference. A mismatch in an AI Build validation skips publication. Each execution checks one array.')]),
 section('Generate the step', [p('Attach a source contract and ask AI Build to reconcile batch totals. Review its field choices. Use explicit rules for ambiguous names.'),code('Check the count of lines against lineCount.\nValidate that the sum of lines.amount matches total within 0.01.')])
]);
add('ai-build-document-routing', 'AI Build routing and document roots', 'Mapping', [
 section('Describe each endpoint', [p('For example, read from GCP Pub/Sub topic name: shipments.in. Subscription ID: shipments.worker. Send to Kafka topic name which is shipments.out. Supply the subscription ID attached to the source topic. Review connection settings before starting.')]),
 section('Filter by business data', [p('If lines.unitCost is below 5 then skip the record otherwise process it. Process the request only if isHazardous is false. Use a separate sentence for each rule. In a Filters sheet use the Condition column. For a repeating path, a matching row filters the entire request. Use a qualified path when multiple fields have the same name.')]),
 section('Review mappings', [p('Generate a fresh draft to apply changes. Router parses once and passes the selected XSD root into Main. Inspect Start, Call Sub Task and Transformation End. Publication receives the transformed root. Existing projects keep their saved mappings.')])
]);
add('project-lookup-tables', 'Reusable lookup tables', 'Mapping', [
 section('Create and reuse', [p('Open Resources → Lookup Tables. Create a named table, add key and value pairs, then Save tables and save the project. Use text for identifiers with leading zeros. Select a source field in Input → Data and drag the table onto the target. The default expression uses input.code if no source is selected. Table names and keys are case-sensitive.'),
 p('Use All environments for common entries. Add overrides to change individual keys in one profile. Removing an override restores the common value. Existing activity tables take priority over the entire project table of the same name. Under Existing activity tables, choose Move to project to share a compatible local table. Review expressions before deleting a table.')]),
 section('Translations', [p('lookupTable(${input.country}, "Countries", "Unknown") uses a fallback. requireLookup(${input.country}, "Countries") raises an error for a missing key. A missing table is an error. reverseLookup("Canada", "Countries") returns its unique key and rejects ambiguous values.'),
 p('Use multiple keys stores ordered text parts. Call requireLookup(lookupKey(${input.country}, ${input.currency}), "Rates") with the same order. Use lookupIf(${input.country}, "Countries", equal(${input.active}, true), "Skipped") for a conditional translation.')]),
 section('AI Build', [p('Attach source and target examples. Define a worksheet named Lookup Codes with Key, Value and optionally Environment. Alternatively enter Lookup table Codes: {"A":"Active"} on its own prompt line. Add Map field status to label using look up in Codes, otherwise return "Unknown". Review the generated project table and sample results. A local preview checks the source example against each supplied profile when no mapping test files are attached.')]),
 section('Live updates', [p('In Control Plane, open Applications, select the deployment and open Lookup tables. Choose a project table and add a key and typed value. New jobs see saved overrides after the worker receives them. Running jobs keep their original values. Remove an override to restore the packaged behavior. Older deployments need a one-time export and deployment with the updated runtime. Keep credentials out of tables.')]),
 section('Transfer and publishing', [p('Import a JSON object or CSV or XLSX with Key and Value columns. The first worksheet is used. Type is optional and accepts text, number, boolean or json. Paste values instead of formulas. Duplicate keys cancel the import. Each layer supports 5,000 entries and file import accepts up to 4 MiB. Export the selected layer in any of these formats.'),
 p('Lookup tables belong to the project. Define each table under Resources → Lookup Tables. Reusable tasks resolve names against the consuming project and its active environment. Do not store secrets in translation tables.')])
]);
add('transformation-assets', 'Transformation tests, templates and durable mediation', 'Mapping', [section('Saved tests and assets', [p('Map & Test includes independently saved input/expected-output cases, field differences, project lookup tables under Resources, immutable exported template versions, local version history and contract baseline comparisons. Template imports clear project-specific schema IDs. Engine Python includes run_tests.py and transform_jsonl.py; the latter transforms JSON Lines without executing connectors.'), p('Use lookupTable(value, name, fallback), lookup(value, table, fallback), enrich(record, fields), joinBy(left, right, leftKey, rightKey) and chunks(records, size). Limits bound evaluation steps, execution duration and output size; workflow cancellation signals evaluation checkpoints. Input target search and collapse/expand controls help navigate large schemas.')]), section('Durable mediation', [p('General provides Deduplicate Message, Message Receipt, Replay Messages, Aggregate Messages and Split Records. Use the same explicit namespace and durable SQLite file for cooperating activities. Claims return fencing tokens; complete after successful work, fail on the error path and acknowledge the broker last. Replay lists failures or deliberately requeues one stable key. Purge removes expired completed records and retains failed/pending work.'), p('Aggregation requires a stable message ID, a correlation/window key and expected count. Duplicate IDs do not increase the count; forward only when ready=true. A timed-out group needs explicit flush to emit partial records. Use a new correlation/window key for a new group. Local SQLite coordinates processes on one host; use persistent storage in containers. External side effects must be idempotent because these activities do not guarantee exactly-once external writes.'), p('Payload limit is 1 MB, group limit is 64 MB and state capacity defaults to 256 MB. JSONL defaults to 16 MB per batch and 1 MB per output record. Pattern matching times out at 100 ms. These are bounded portable capabilities, not a distributed durable workflow engine or complete schema standards implementation.')])]);
add('ai-development', 'AI-assisted task and project development', 'Studio', [section('Workflow', [p('Open AI Build and select Add Tasks to generate designs in a package of the current project. Studio resolves task naming conflicts and updates calls between generated tasks. To rebuild existing work, select Replace Task or Replace Project.'), p('Add files in one or more selections. AI Build combines multiple mapping workbooks for the same contract pair and flags duplicate target assignments by file and row.'), p('Review Planning decisions and validation findings before applying. AI Build can combine a redundant default parser with schema validation. Save and Run are separate actions. Model-assisted generation can retry an invalid design once. Without a configured model key, MINA uses the local blueprint builder.'), p('Add up to five JSON or XML payloads to test the generated mapping locally. Attach an optional expected JSON or XML output to each sample. Review any mismatch and the actual generated output before applying.'), p('Add Delivery policy: confirmed to generate client acknowledgement, wait for Kafka or Pub/Sub publication, and acknowledge an EMS/JMS queue message after the linear delivery path succeeds.'), p('Keep credentials and confidential payloads out of AI prompts. Validate and test generated designs before enabling shared access.')])]);
add('workspace', 'Workspace, projects and samples', 'Studio', [section('Workspace', [p('Create, import, or open saved projects in the same Studio window. Choose a project tab to return to its tasks, undo history, and execution state. An active Run or Debug session can continue when you switch projects. Stop it from its own tab before closing that project. Close a dirty tab to save or discard its changes. When you exit Studio, each unsaved project gets a separate Save and close or Discard changes choice. Cancel stops the exit and leaves the remaining projects open.'), p('Use the project tree to manage Tasks, schemas, resources and environment properties. The palette and searchable activity picker add activities to the canvas. Select and move activities, edit their display names, and configure transition conditions. Use Window for the XML/JSON viewers and comparison workspace.'), p('Project export/import preserves editable design artifacts. Deployment export packages an executable application. Installed samples open as editable project copies. Samples marked connection setup need your own provider configuration and credentials.'), p('Open Deployment Explorer from the Deployment ribbon or File menu to view applications visible to your access key on a Control Plane. Studio retains named URLs for later use. It asks for the key again when reconnecting.'), p('Themes include Plain Classic and Plain Studio with light/dark variants. Layout panes can be shown or hidden from menus. The status/footer area exposes background work and execution state.')])]);
const dynamicNote = type => ({sap:'SAP IDoc listener/parser schemas change with selected IDoc metadata and JSON/XML output mode. Repeating segment fields follow the fetched schema. No live ECC schema is embedded in this generic guide.',jdbc:'Prepared SQL parameters and fetched output column metadata add typed fields to these base contracts. Dynamic SQL needs matching parameter names and values at runtime.',snowflake:'Entity/table metadata adds actual input record and result row columns.',xml:'The selected XSD or inline schema determines actual parse output or render input.',json:'The selected JSON schema determines actual parse output or render input.',flat:'The record schema determines child fields under records.',start:'The Task input schema replaces the generic payload boundary when configured.',end:'The Task output schema determines the result mapping.',call_task:'The selected Sub Task Start and End schemas replace generic payload/result fields.',mapper:'The selected target schema and mapping rules determine actual output fields.',transform:'The selected schema and transformation mapping determine the actual fields.'}[type] || 'The table is the base editor contract. Runtime values depend on mapped inputs, selected operation and provider response.');
const circuitSettings = {
 circuitEnabled: ['Enable circuit breaker', 'boolean', 'Reject connector attempts during an outage after the configured failure threshold.'],
 circuitFailureThreshold: ['Failures before opening', 'integer', 'Count qualifying failed connector attempts since the last success. Set 1 to 1000.'],
 circuitCooldownSeconds: ['Recovery delay (seconds)', 'number', 'Wait 1 to 86400 seconds before allowing a single recovery probe.'],
 circuitFaultTypes: ['Fault types or codes to count', 'string', 'Optional comma-separated fault types, codes, or exception class names. Blank counts all ordinary faults.'],
};
let activityCount = 0;
for (const pack of defs.packs) for (const entry of pack.items) {
 const node = { type: entry.type, config: { operation: entry.operation || '', ...(entry.variant ? { variant: entry.variant } : {}) } };
 let contract = defs.activityContract(node);
 if (!contract || !Array.isArray(contract.configuration)) throw new Error(`Missing activity contract: ${entry.type}/${entry.operation}`);
 const doc = defs.activityDocumentation[entry.type === 'rest' ? (entry.operation === 'invoke' ? 'rest_invoke' : 'rest_receiver') : ['http', 'basic'].includes(entry.type) && defs.activityDocumentation[entry.operation] ? entry.operation : entry.type];
 const advanced = defs.advancedDefaults(entry.type, entry.operation);
 if (defs.supportsActivityCircuit(entry.type, entry.operation)) {
  contract.errors = [...contract.errors, ...defs.activityCircuitErrors];
 }
 const detail = connectorDetails(entry.type, entry.operation, contract);
 if (['kafka','sap','ems'].includes(entry.type) && !detail) throw new Error(`Missing detailed activity guide: ${entry.type}/${entry.operation}`);
 if (detail) contract={...contract,configuration:detail.configuration,input:detail.input,output:detail.output};
 const mappedInputs=defs.runtimeMappableInputs(node,contract).map(f=>detail?{...f,help:connectorFieldHelp(f)}:f);
 const configuration = [...contract.configuration];
 if (['mapper','transform','ai_transform'].includes(entry.type)) configuration.push(
  {key:'targetSchemaId',label:'Target schema',type:'schema selection',help:'Select a schema from project Resources. Studio shows its name and derives the Input/Output trees, datatypes and cardinalities from its content. Select Inline schema to author a contract locally.'},
  {key:'targetSchemaText',label:'Inline target schema',type:'JSON Schema / XSD',help:'Paste the target JSON Schema or XSD when Inline schema is selected. Studio marks XSD choice alternatives as optional. DataCompose validates the selected branch, including nested choices, sequences and local named groups. Repeating choices whose nested alternatives each select one element appear as collections. Use a repeating wrapper element for repeated sequence records.'},
  {key:'nativeXmlOutput',label:'Render XML from target XSD',type:'boolean',defaultValue:false,help:'Render visual mapping output as XML at the selected XSD root. Output contains the mapped root data and xmlString. A configured stylesheet binding takes precedence.'},
  {key:'language',label:'Mapping dialect',type:'select',defaultValue:'XPath 2.0 / functions',options:['XPath 2.0 / functions','XPath 1.0 compatibility','JSONPath / functions','XSLT 2.0 compatibility'],help:'Select the expression dialect presented by the editor. Use MINA-supported mapping expressions and functions; a compatibility selection does not supply a complete external XPath/XSLT processor.'},
  {key:'nullPolicy',label:'Null and missing values',type:'select',defaultValue:'omit',options:['omit','preserve','empty-string','default'],help:'Choose whether an unresolved/null mapped value omits its target, preserves null, emits an empty string or uses Default null value. Individual mapping rules can override the policy.'},
  {key:'defaultValue',label:'Default null value',type:'value',when:'nullPolicy = default',help:'Fallback used for null/missing mapped values under the default policy. Supply a value compatible with the target datatype.'},
  {key:'typeCoercion',label:'Type coercion',type:'select',defaultValue:'safe',options:['strict','safe','off'],help:'Strict enforces target types; safe allows supported conversions; off leaves mapped values uncoerced. Target-output validation can still reject values that do not match the schema.'},
  {key:'onMappingError',label:'Mapping error behavior',type:'select',defaultValue:'fail',options:['fail','skip-field','use-null'],help:'Choose whether a field expression/conversion error fails the activity, omits that field or emits null. Continuing can produce incomplete output, so retain target validation where required.'},
  {key:'maxOutputSizeKb',label:'Maximum output size (KB)',type:'integer',defaultValue:0,help:'Bound the generated output size in kilobytes. Zero disables this bound; use a positive limit to reject oversized mapped documents.'},
  {key:'validateOutput',label:'Validate target output',type:'boolean',defaultValue:true,help:'Check the completed mapped result against the selected target contract. A schema mismatch fails validation even when individual expression evaluation succeeded.'},
  {key:'trimStrings',label:'Trim mapped strings',type:'boolean',defaultValue:false,help:'Remove leading/trailing whitespace from mapped strings before output. Leave disabled when whitespace carries business meaning.'},
  {key:'removeEmptyStructures',label:'Remove empty structures',type:'boolean',defaultValue:false,help:'Clean empty containers from the completed mapped result. Check required schema structures after enabling this policy.'},
  {key:'copyNil',label:'Copy nil semantics',type:'boolean',defaultValue:true,help:'Retain explicit nil/null semantics from mapped sources. Disable to omit nil values; combine with the null policy and target schema requirements.'}
 );
 add(`activity-${slug(entry.variant || entry.type)}-${slug(entry.operation || 'default')}`, entry.label, `Activities / ${pack.name}`, [
  section('Overview', [p(doc?.summary || `Runs ${entry.label} on the task execution path.`), ...(doc ? [p(doc.behavior)] : []), ...(entry.variant === 'jboss' ? [p('JBoss MQ activities run on the JMS engine with a JBoss MQ connection: a JMS shared connection whose provider is a JBoss preset (WildFly or EAP 7/8 with ActiveMQ Artemis, EAP 6 with HornetQ, or JBoss AS 4/5 with JBoss MQ). The connection looks up its connection factory in the JBoss naming service. Copy the JBoss client JAR into the JMS provider JAR directory. Destinations are broker queue or topic names, or JNDI names such as jms/queue/Orders when Look up destinations in JNDI is true.')] : []), p(`Activity type: ${entry.type}; operation: ${entry.operation || 'default'}${entry.variant ? `; variant: ${entry.variant}` : ''}.`)]),
  section('Configuration', [p('Choose the display name, operation settings, shared resources and applicable schemas here. A mapped Input value overrides its saved default.'), fields(configuration,{type:entry.type,section:'Configuration'})]),
  section('Input', entry.operation === 'get_shared_variable'
    ? [p('This operation reads the shared variable selected in Configuration and has no editable inputs.')]
    : [p('Map fields using the Data tree, functions, constants or environment properties. Edit the display name and saved defaults on the Configuration tab.'), p(dynamicNote(entry.type)), fields(mappedInputs,{type:entry.type,section:'Input'})]),
  section('Output', [p(dynamicNote(entry.type)), fields(contract.output,{type:entry.type,section:'Output'})]),
  section('Advanced', [fields(Object.entries(advanced).filter(([key]) => !(key in circuitSettings)).map(([key, defaultValue]) => ({key, label:key, type:['logPayload','retryEnabled','retryJitter'].includes(key)?'boolean expression':['retryBackoff','retryFaultTypes'].includes(key)?'string expression':'number expression', defaultValue, help:({logPayload:'Controls automatic payload logging; browse to choose another environment property. Avoid logging sensitive data.',retryCount:'Additional attempts after the first failure, between 0 and 100. Invalid or non-finite settings fail before execution.',retryBackoff:'Fixed preserves the base interval. Exponential doubles it after each failure, capped by the maximum interval.',retryMaxIntervalSeconds:'Upper bound on each wait, from 0 to 86400 seconds. Blank defaults to 300 seconds or the base interval, whichever is greater.',retryMaxElapsedSeconds:'Retry scheduling budget in seconds, up to one week. Zero disables the budget. Another retry is not scheduled if its delay reaches the budget; in-flight work is not interrupted.',retryJitter:'Randomize each wait between half and all of its calculated delay to spread concurrent reconnection attempts.',retryFaultTypes:'Optional comma-separated fault types, exception class names or fault codes. Blank retries all ordinary faults. Cancellation is never retried.'})[key] || 'Outbound retry policy resolved from the active environment. Retries may repeat external side effects; design for idempotency.'}))), p(defs.supportsOutboundRetry(entry.type,entry.operation) ? 'Outbound retry is available for this operation. Coordinate it with any Repeat-on-Error loop and connector-level retries to avoid multiplying attempts. An explicit Errors-tab retry policy takes precedence over Advanced retries.' : 'This operation does not expose outbound retry in the common Advanced settings.')]),
  ...(defs.supportsActivityCircuit(entry.type,entry.operation) ? [
   section('Activity circuit breaker', [p('Open Advanced to configure this policy. CircuitOpen can be routed through an Error transition or a Catch handler.'),
    fields(Object.entries(defs.activityCircuitDefaults).map(([key, defaultValue]) => {
     const [label, type, help] = circuitSettings[key];
     return {key, label, type, help, defaultValue};
    }))]),
  ] : []),
  section('Errors', [table(['Fault', 'Description'], contract.errors.map(e=>[e.type,e.description])), ...errorPolicy]),
 ], {type:entry.type,operation:entry.operation || 'default',source:'frontend/src/ActivityEditor.tsx',iconAsset:entry.asset});
 if(entry.type==='sftp')pages.at(-1).sections.find(s=>s.title==='Advanced').blocks.unshift(p('On Windows, lazy persistent SSH transport workers bound native cryptography thread state. Every operation still opens and closes its own authenticated connection. MINA_SFTP_TRANSPORT_WORKERS defaults to 32 (1–128); set it before the first connection and restart after changes. At capacity, a new connection waits up to its configured timeout, then fails without closing another session. Host-key verification, algorithms, authentication and socket/subsystem timeouts remain enabled. Other operating systems use the normal transport. See the Windows SFTP memory verification guide.'));
 if(detail){
  const page=pages.at(-1);
  page.detailLevel='operational';
  page.source='frontend/src/ActivityEditor.tsx; backend/app/runtime.py; backend/app/sap.py; backend/app/java_bridge.py; frontend/scripts/connector-documentation.mjs';
  for(const section of page.sections) section.blocks=[...(detail.sections[section.title] || []),...section.blocks];
 }
 activityCount++;
}
const groupDefs = [
 ['if','If','Evaluates condition before entry; false skips the loop.',['condition']],
 ['while','While True','Evaluates the condition before each iteration. The index and position() refer to the upcoming iteration, starting at 1.',['condition','maxIterations','indexVariable']],
 ['for_each','For Each','Resolves the collection at entry and runs once per item or batch. A numeric range uses inclusive start/end and a nonzero increment.',['iterationMode','source','start','end','increment','currentElementName','itemVariable','indexVariable','maxIterations','batchSize','preservePayload','accumulateOutput','accumulatorVariable']],
 ['iterate','Iterate','Resolves the collection once and iterates its elements or batches.',['source','currentElementName','itemVariable','indexVariable','maxIterations','batchSize','preservePayload','accumulateOutput','accumulatorVariable']],
 ['repeat','Repeat Until True','Runs once, checks condition at exit and repeats until true.',['condition','maxIterations','indexVariable']],
 ['repeat_on_error','Repeat on Error Until True','Retries the whole loop after an unhandled fault. A true stop condition or exhausted retry count propagates the fault. Isolated retries restore entry payload and variables.',['stopCondition','retryCount','retryIntervalSeconds','indexVariable','resetOnRetry']],
 ['scope','Scope','Runs the enclosed graph once. Local variables shadow outer variables until exit. The first matching fault handler continues with its mapped result or propagates the fault.',['localVariables','faultHandlers']],
 ['none','None','Runs the enclosed graph once; this is an execution boundary, not a separate transaction.',[]],
 ['critical_section','Critical Section','Holds a runtime-local named lock until completion, failure or cancellation. This is not a distributed lock across machines or separate runtime processes.',['lockName']],
 ['transaction_jdbc','JDBC Transaction','Uses one database connection for matching JDBC operations, commits on a successful or handled exit and rolls back on an escaping fault or cancellation. External side effects can survive rollback.',['resourceId','localVariables','faultHandlers']],
 ['pick_first','Pick First','Chooses the first eligible branch in transition evaluation order.',[]],
 ['parallel_for_each','Parallel For Each','Runs isolated iterations with bounded concurrency. Results are published in input order.',['source','batchSize','currentElementName','indexVariable','maxIterations','maxConcurrency','routeTimeoutSeconds']],
 ['scatter_gather','Scatter-Gather','Runs disjoint routes concurrently, waits for all, and publishes results in incoming transition order. A composite fault exposes failed routes and completed outputs.',['maxConcurrency','routeTimeoutSeconds']],
 ['first_successful','First Successful','Tries disjoint routes in incoming transition order, publishes the first success, and reports all route failures if none succeed.',['routeTimeoutSeconds']],
 ['async','Background Scope','Starts an independent job and passes the original payload downstream. The concurrency limit applies to this loop in the runtime.',['maxConcurrency','routeTimeoutSeconds']],
];
for (const [type,title,behavior,keys] of groupDefs) add(`group-${slug(type)}`,title,'Loops',[
 section('Configuration',[p(behavior),p('Set the loop name, parent loop, and direct activity membership. A member has one direct owner. Ordinary loops use one entry and one exit. Scatter-Gather and First Successful use unconditional transitions from one predecessor into disjoint routes with a shared continuation outside the loop.'),fields(keys.map(key=>({key,label:key,type:'expression / setting',defaultValue:defs.groupConfigDefaults(type)[key],help:'See the loop behavior and data-driven values below.'})))]),
 section('Input',[p('Conditions, collections, limits and retry intervals accept mapped earlier output, initial task input, properties, functions or constants. While/Repeat can inspect prior-iteration output. An initial condition cannot depend on output that has never executed.'),code(type==='repeat_on_error'?'${context.error}\n${properties.advanced.retryCount}\n${properties.advanced.retryIntervalSeconds}':type==='for_each'||type==='iterate'?'${input.records}\n${vars.currentElement}\n${vars.currentIndex}':'${input.enabled} == true')]),
 section('Output',[p(['for_each','iterate'].includes(type)?'The configured current element and one-based index are visible inside the loop. Optional accumulation records each successful loop-exit result under accumulatorVariable.':'Member activities publish their normal outputs. Loops do not have a separate universal output schema.')]),
 section('Advanced',[p('Iteration limits and retry counts provide runaway protection. Retries can repeat external writes. Debug steps over routed loops and shows execution logs. Routed loops, Pick First, and configured scope handlers or variables require the engine-backed Python archive.')]),
 section('Errors',[p('Missing members, cyclic parents, invalid expressions and invalid boundaries fail validation. Starter/event, End and Catch are task boundaries. Escaping exceptions unwind loop resources before propagating to task or caller handlers.')]),
],{source:'backend/app/runtime.py; frontend/src/main.tsx'});
for(const fn of mapperFunctionCatalog) add(`function-${slug(fn.name)}`,fn.name,`Functions / ${fn.category}`,[section('Overview',[p(fn.description)]),section('Signature',[code(fn.signature)]),section('Input / example',[p('Insertion template: replace $value and other placeholders with data expressions or typed constants for your mapping context.'),code(fn.template)]),section('Output',[p(fn.description)]),section('Errors and usage',[p('Use Map & Test with representative values. Invalid types, missing arguments or malformed patterns can fail evaluation. Optional arguments use the function implementation defaults; the signature is the authoritative editor insertion guide.')])],{source:'frontend/src/mapper-functions.ts'});
for(const [type, values] of Object.entries(defs.connectionFieldSets)) {
 const defaults = defs.connectionDefaults(type);
 add(`connection-${slug(type)}`,`${type.toUpperCase()} shared connection`,'Shared connections',[section('Configuration',[p('Create a shared resource in the project Resources tree, select it on activities, and use Test connection after resolving the active environment properties. Generated IDs are managed by Studio. Conditional fields below are shown only when their mode applies.'), fields(values.map(f=>({...f,defaultValue:defaults[f.key]})),{type,section:'Configuration'})]),section('Properties and credentials',[p('Browse an environment property to bind a field; inspect the resolved value in Studio. Provide real credentials locally or through deployment secrets; never put secrets in documentation, source control or AI prompts. A password-style field is a UI indication, not a guarantee that all exports are redacted.')]),section('Testing and prerequisites',[p('A connection test checks connectivity, not full application behavior, permissions for every operation, throughput or failover. Java-based connectors require their licensed driver JARs and bridge; SAP also requires a matching platform-native library. See Vendor Drivers and the connector guides.'),p(type==='ems'||type==='jms'?'Direct connections require a JMS URL. Blank JMS credentials use provider/factory defaults; explicit credentials are passed unchanged and the provider enforces authentication. JNDI requires its provider URL and connection factory instead of a direct URL; naming credentials are optional unless required by the naming provider. Generic JMS also requires its initial-context factory. Optional connection IDs are generated by the implementation.':type==='pubsub'?'Service Account JSON supplies Google authentication. Verify project/topic/subscription access and IAM permissions on the target environment.':'Authentication and mandatory fields depend on the selected provider/mode; validate in Studio and on the target runtime.')])],{source:'frontend/src/main.tsx'});
}
const environmentTemplates = [
 ...defs.defaultProperties.filter(item => !item.key.startsWith('connections.')),
 ...defs.protocolPropertyTemplates([...Object.keys(defs.connectionFieldSets), 'file']),
];
add('environment-properties','Environment property defaults','Shared connections',[section('Defaults',[p('New projects start with core runtime properties. Adding a shared connection or a protocol activity automatically creates the missing required and optional protocol properties in each environment. Existing values are preserved. Use the property picker to bind connection fields to those properties.'),p('The reference below lists the Studio templates. New connection settings supply non-secret values for new properties in the active environment. Other environments receive template defaults. Set password values separately for each environment.'),fields(environmentTemplates.map(x=>({key:x.key,label:x.key,type:x.data_type,defaultValue:x.data_type==='password'?'[supply securely]':x.value,help:x.description||''})))])]);
// Restricted Markdown-to-block parser; raw HTML stays plain text (no scripts).
function markdown(text) {
 const lines=text.split(/\r?\n/), blocks=[]; let pending=[];
 const flush=()=>{if(pending.length) blocks.push(p(pending.join(' ')));pending=[];};
 for(let i=0;i<lines.length;i++){
  const line=lines[i];
  if(line.startsWith('```')){flush();let content=[];while(++i<lines.length&&!lines[i].startsWith('```'))content.push(lines[i]);blocks.push(code(content.join('\n')));}
  else if(/^#{1,6} /.test(line)){flush();blocks.push({kind:'heading',text:line.replace(/^#+ /,'')});}
  else if(/^\s*[-*] |^\d+\. /.test(line)){flush();blocks.push({kind:'list',text:line.replace(/^\s*(?:[-*]|\d+\.) /,'')});}
  else if(line.trim().startsWith('|')){flush();const rows=[];while(i<lines.length&&lines[i].trim().startsWith('|')){const cells=lines[i].trim().replace(/^\||\|$/g,'').split('|').map(v=>v.trim());if(!cells.every(v=>/^:?-+:?$/.test(v)))rows.push(cells);i++;}i--;if(rows.length)blocks.push(table(rows[0],rows.slice(1)));}
  else if(!line.trim()){flush();}else pending.push(line.trim());
 }
 flush(); return blocks;
}
for(const [category,file] of guides){const text=sources.get(`docs/${file}`);add(`guide-${slug(file.replace(/\.md$/,''))}`,text.match(/^# (.+)$/m)?.[1]||file,category,[section('Guide',markdown(text))],{source:`docs/${file}`});}
const {toolSamples} = await load(sources.get(toolSampleSource));
const {mypyUnitSampleCards} = await load(sources.get(testCardSource));
const json = name => JSON.parse(sources.get(name));
pages.push(...sampleReference({
 catalog: sampleCatalog,
 projects: new Map(sampleCatalog.map(sample => [sample.file, json(samplePath(sample.file))])),
 tools: toolSamples,
 cards: mypyUnitSampleCards,
 workbench: json(workbenchPath),
 workbenchSuite: json(workbenchSuitePath),
 routingProject: json(routingProjectPath),
 routingSuite: json(routingSuitePath),
 p, section, table, code,
}));
const development=developerPages(pages.filter(p=>p.type),pages.filter(p=>p.id.startsWith('group-')),pages.filter(p=>p.id.startsWith('function-')),sources);
for (const activity of pages.filter(page=>page.iconAsset)) {
 const developer = development.pages.find(page=>page.id===`developer-${activity.id}`);
 if (developer) developer.iconAsset = activity.iconAsset;
}
pages.push(...development.pages);
const unique=new Set();for(const page of pages){if(unique.has(page.id))throw new Error(`Duplicate documentation ID: ${page.id}`);unique.add(page.id);}
const version=JSON.parse(sources.get('frontend/package.json')).version;
const model={version,fingerprint,counts:{activities:activityCount,groups:groupDefs.length,functions:mapperFunctionCatalog.length,connections:Object.keys(defs.connectionFieldSets).length,pages:pages.length},pages};
if (missingFieldDescriptions.size) throw new Error(`Missing authored field documentation:\n${[...missingFieldDescriptions].sort().join('\n')}`);
const python = documentationPython(root);
await fs.mkdir(out,{recursive:true});
const iconFiles = {};
await fs.mkdir(path.join(out,'activity-icons'),{recursive:true});
for (const page of pages.filter(page=>page.iconAsset)) {
 const name = page.iconAsset.includes('.') ? page.iconAsset : `${page.iconAsset}.png`;
 const bytes = artwork.get(name);
 if (!bytes) throw new Error(`Missing documentation icon: ${page.id} ${name}`);
 const prefix = `activity-icons/${sha(bytes).slice(0,12)}-${name}`;
 page.icon = prefix;
 page.iconPdf = name.endsWith('.svg') ? `${prefix}.png` : prefix;
 // Documentation displays small icons: retain SVGs and downsample legacy PNGs
 // instead of shipping multi-megabyte canvas artwork for each topic heading.
 const rasterSource = name.endsWith('.svg') ? bytes : Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${bytes.readUInt32BE(16)}" height="${bytes.readUInt32BE(20)}"><image width="100%" height="100%" href="data:image/png;base64,${bytes.toString('base64')}"/></svg>`);
 const raster = new Resvg(rasterSource,{fitTo:{mode:'width',value:144}}).render().asPng();
 iconFiles[page.icon] = name.endsWith('.svg') ? bytes : raster;
 iconFiles[page.iconPdf] = raster;
 delete page.iconAsset;
}
for (const [name,bytes] of Object.entries(iconFiles)) await fs.writeFile(path.join(out,name),bytes);
await fs.writeFile(path.join(out,'documentation-data.json'),JSON.stringify(model,null,2)+'\n');
await fs.writeFile(path.join(out,'documentation-data.js'),`window.MINA_DOCUMENTATION=${JSON.stringify(model).replace(/</g,'\\u003c')};\n`);
const result=spawnSync(python.command,[...python.args,path.join(root,'scripts/build-documentation-pdf.py'),path.join(out,'documentation-data.json'),path.join(out,'MINA-Documentation.pdf')],{stdio:'inherit'});
if(result.error||result.status!==0)throw new Error('Documentation PDF generation failed. '+(result.error||''));
const developerModel={...model,counts:{...model.counts,pages:development.pages.length},manual:'developer',title:'Developer Guide and Source Map',pages:development.pages};
await fs.writeFile(path.join(out,'developer-data.json'),JSON.stringify(developerModel,null,2)+'\n');
const developerResult=spawnSync(python.command,[...python.args,path.join(root,'scripts/build-documentation-pdf.py'),path.join(out,'developer-data.json'),path.join(out,'MINA-Developer-Guide.pdf')],{stdio:'inherit'});
if(developerResult.error||developerResult.status!==0)throw new Error('Developer PDF generation failed.');
const files={};for(const file of ['documentation-data.json','documentation-data.js','MINA-Documentation.pdf','developer-data.json','MINA-Developer-Guide.pdf',...Object.keys(iconFiles)]) files[file]=sha(await readHelpAsset(out,file));
await fs.writeFile(path.join(out,'documentation-build.json'),JSON.stringify({fingerprint,files,counts:model.counts},null,2)+'\n');
console.log(JSON.stringify(model.counts));
