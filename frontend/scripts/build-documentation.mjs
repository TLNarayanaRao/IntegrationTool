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
import { advancedFields, conditionText, conditionalHelp, connectionGuide, emptyTab, exampleBlocks, functionSections, loopNote, loops, loopStructure, menuPages, operationSummary, studioCommands, tabNote, tabNoteKeys, xpathPages } from './studio-documentation.mjs';
import { activityExample, exampleKeys, exampleProblems } from './activity-examples-documentation.mjs';
import { architectureDiagrams } from './architecture-diagrams.mjs';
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
const ARCHITECTURE = 'MINA Architecture';
// Shown right after the introduction, one tab for each "##" heading.
const architectureGuides = [
 'ARCHITECTURE.md', 'ARCHITECTURE_DEPLOYMENT.md', 'ARCHITECTURE_STUDIO.md', 'ARCHITECTURE_RUNTIME.md', 'ARCHITECTURE_PYTHON_ENGINE.md',
 'ARCHITECTURE_CONTROL_PLANE.md', 'ARCHITECTURE_DELIVERY.md', 'ARCHITECTURE_SECURITY.md', 'ARCHITECTURE_OPERATIONS.md', 'TECHNOLOGY_STACK.md',
];
const guides = [
 ['Control Plane', 'CONTROL_PLANE_GUIDE.md'], ['Control Plane', 'CONTROL_PLANE_SETUP.md'], ['Control Plane', 'CONTROL_PLANE_ACCESS.md'], ['Control Plane', 'CONTROL_PLANE_OPERATIONS.md'],
 ['Deployment', 'CICD_PIPELINE.md'], ['Deployment', 'LINUX_NO_SUDO.md'], ['Studio', 'STUDIO_SELF_HEALING.md'],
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
 // A third entry keeps the established topic address of a guide.
 ['Studio', 'STUDIO_WORKSPACE.md', 'workspace'], ['Studio', 'STUDIO_TASKS_AND_PROPERTIES.md', 'tasks'], ['Studio', 'STUDIO_MAPPING.md', 'mapping'],
 ['Studio', 'STUDIO_SCHEMAS.md'], ['Studio', 'STUDIO_RUN_AND_PACKAGE.md'], ['Studio', 'STUDIO_AI_BUILD.md', 'ai-development'],
 ['Studio', 'STUDIO_DATA_PATTERNS.md'], ['Studio', 'STUDIO_MESSAGING_RECOVERY.md'], ['Studio', 'STUDIO_TOOLS.md'],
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
 'frontend/scripts/sample-documentation.mjs', 'frontend/scripts/studio-documentation.mjs', 'frontend/scripts/field-details-documentation.mjs', 'frontend/scripts/activity-examples-documentation.mjs',
 'frontend/src/activityDefaults.ts', 'frontend/src/jbossMq.ts', 'frontend/src/securityActivities.ts', 'frontend/src/themeOptions.ts', 'frontend/src/function-help.json', 'frontend/src/mapper-function-examples.json',
 catalogPath, toolSampleSource, testCardSource,
 workbenchSuitePath, workbenchPath, routingSuitePath, routingProjectPath,
 ...sampleCatalog.map(sample => samplePath(sample.file)),
]));
const sources = new Map(await Promise.all(sourceFiles.filter(name => !updatingAiCatalog || name !== aiCatalogPath)
 .map(async name => [name, await read(name)])));
sources.set('frontend/scripts/field-documentation.mjs', await read('frontend/scripts/field-documentation.mjs'));
for (const name of ['frontend/scripts/diagram-renderer.mjs', 'frontend/scripts/architecture-diagrams.mjs', ...architectureGuides.map(file => `docs/${file}`)]) sources.set(name, await read(name));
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
const mainNames = ['packs', 'advancedDefaults', 'defaultProperties', 'amqpTlsEnabled', 'jmsJavaFields', 'connectionFieldSets', 'connectionDefaults', 'groupConfigDefaults', 'connectorType', 'connectorPropertyPrefix', 'protocolPropertyTemplates'];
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
const withoutImports = name => sources.get(name).replace(/^import .*$/gm, '');
const { defaultActivityConfig } = await load(['frontend/src/jbossMq.ts', 'frontend/src/securityActivities.ts', 'frontend/src/activityDefaults.ts'].map(withoutImports).join('\n'));
const { themeOptions } = await load(sources.get('frontend/src/themeOptions.ts'));
const functionHelp = JSON.parse(sources.get('frontend/src/function-help.json')), functionExamples = JSON.parse(sources.get('frontend/src/mapper-function-examples.json'));
const p = text => ({ kind: 'p', text });
const code = text => ({ kind: 'code', text });
const section = (title, blocks) => ({ title, blocks });
const table = (columns, rows) => ({ kind: 'table', columns, rows });
// Documentation describes driver setup without reproducing provider-owned class names.
// Preserve those identifiers in runtime configuration: they are not MINA branding.
const documentedDefault = field => ['connectionFactoryClass', 'jndiContextFactory'].includes(field.key.split('.').at(-1)) && field.defaultValue
 ? '[Provider-specific class supplied by the runtime; use the exact class from your driver documentation when overriding.]'
 : JSON.stringify(field.defaultValue);
const optionText = option => { const value = typeof option === 'object' ? option.label || option.value : option; return value === '' ? '(blank)' : value; };
const hasOption = (field, value) => !field.options?.length || field.options.some(option => String(typeof option === 'object' ? option.value : option) === String(value));
// "starts" holds the settings of a new activity; "siblings" are the settings that conditions read.
const fields = (values, { siblings = values, base = {}, starts = {}, ...context } = {}) => {
 const row = f => {
  const when = conditionText(f.when, siblings, base), required = typeof f.required === 'function' ? conditionText(f.required, siblings, base) : '';
  const start = f.defaultValue === undefined ? starts[f.key] : undefined;
  const need = f.required === true ? 'Required' : required ? `Required when ${required}` : f.required === false ? 'Optional' : '';
  return [
   `${f.label || f.key}\n${f.key}`,
   [f.type || (f.password ? 'password' : f.options ? 'select' : 'text'), need].filter(Boolean).join('\n'),
   [fieldDescription({ ...f, help: conditionalHelp(f.help, siblings, base) }, context), f.options?.length ? `Choices: ${f.options.map(optionText).join(', ')}` : '',
    f.defaultValue !== undefined && f.defaultValue !== '' && hasOption(f, f.defaultValue) ? `Default: ${documentedDefault(f)}` : '',
    start !== undefined && start !== '' && typeof start !== 'object' && hasOption(f, start) ? `A new activity starts with: ${start}` : '',
    when ? `Shown when: ${when}` : '', f.resourceType ? `Connection type: ${f.resourceType}` : '', f.resourceTypes ? `Connection types: ${f.resourceTypes.join(', ')}` : '', f.placeholder ? `Example / hint: ${f.placeholder}` : '', f.readOnly ? 'Read-only' : ''].filter(Boolean).join('\n'),
  ];
 };
 return table(['Field / key', 'Type / required', 'Details'], values.map(row));
};
const errorPolicy = [{kind:'heading',text:'What happens after a fault'}, table(['On error', 'Effect'], [
 ['Propagate to error transition', 'Default. The Error transition of the activity is followed. Without one, the fault goes to a Catch of the task and then to the calling task.'],
 ['Continue with error document', 'The task goes on. The output of the activity is the error document with type, code, message and details.'],
 ['Ignore and continue', 'The task goes on as if the activity had succeeded, without its result.'],
]), p('**Error output variable** names the variable that holds the fault. **Include activity input in fault** adds the mapped input to the error document; turn it off for confidential data. In a Catch or an error branch, read ${context.error.type}, ${context.error.code} and ${context.error.message}.')];
const pages = [];
function add(id, title, category, sections, extra = {}) { pages.push({ id, title, category, sections, ...extra }); }
add('overview', 'MINA documentation', 'Getting started', [
 section('Overview', [
  p('MINA stands for Mediation, Integration and Automation. You design integrations in **Studio**, run them with the Python runtime, and deploy and watch them with the **Control Plane**. This documentation is installed with the product and works offline.'),
  table(['Chapter', 'Content'], [
   ['MINA Architecture', 'How the parts work together, with diagrams, and the technology that each part uses'],
   ['Getting started', 'How to find a topic and how to use this documentation'],
   ['Studio', 'The window, tasks, Sub Tasks and properties, mapping, schemas, AI Build, debugging and tests'],
   ['Activities', 'One page for each activity: what it does, every field, the output, retries, errors and an example'],
   ['Loops', 'One page for each loop type'],
   ['Functions', 'One page for each mapping function, and the XPath functions'],
   ['Shared connections', 'One page for each connection type, and the default environment properties'],
   ['Samples', 'Installed example projects, tools and tests'],
   ['Deployment, Control Plane and Operations', 'Packages, pipelines, containers, administration and monitoring'],
  ]),
 ]),
 section('First steps', [
  p('1. Open **Samples** in Studio and open an example, for example one that needs no connection.'),
  p('2. Select its task, press **F5**, choose the environment and select **Run**. Read the result in the execution pane.'),
  p('3. Select an activity and look at its **Input** and **Output**. The **Documentation** tab explains every field.'),
  p('4. Make your own project: create a Sub Task, describe its input on **Start**, map the result on **End**, and run it with **Test Subtask**.'),
  p('5. Add a Starter Task that calls the Sub Task, and build a package with **Package**.'),
 ]),
 section('How to read a page', [
  p('Activity pages have the same tabs as the editor: **Configuration**, **Input**, **Output**, **Advanced** and **Errors**. The field tables show the name in the window and, below it, the key that a mapping uses.'),
  p('A field can be optional in general and still be needed for one mode or provider. The table then says when. Fields that come from your own schema, SQL or SAP structure are not listed, because they differ in each project.'),
  p('This is a product reference. It does not certify a provider or a production setup. Read the Security chapter before you share an installation.'),
 ]),
]);
const dynamicNote = type => ({sap:'The fields of an IDoc come from the metadata that you fetched, in the JSON or XML form you selected. Repeating segments appear as lists.',jdbc:'Each :name in the SQL becomes an Input field, and each fetched result column an Output field.',snowflake:'After you download the metadata of a table, its columns appear as record fields and result columns.',xml:'With an XSD selected, its elements appear here as fields.',json:'With a schema selected, its fields appear here by name.',flat:'The fields of the record schema appear below records.',mapper:'The fields of the target schema appear here.'}[type]);
const circuitSettings = {
 circuitEnabled: ['Enable circuit breaker', 'boolean', 'Reject connector attempts during an outage after the configured failure threshold.'],
 circuitFailureThreshold: ['Failures before opening', 'integer', 'Count qualifying failed connector attempts since the last success. Set 1 to 1000.'],
 circuitCooldownSeconds: ['Recovery delay (seconds)', 'number', 'Wait 1 to 86400 seconds before allowing a single recovery probe.'],
 circuitFaultTypes: ['Fault types or codes to count', 'string', 'Optional comma-separated fault types, codes, or exception class names. Blank counts all ordinary faults.'],
};
let activityCount = 0;
const unusedExamples = new Set([...exampleKeys, ...tabNoteKeys]);
for (const pack of defs.packs) for (const entry of pack.items) {
 const node = { type: entry.type, config: { operation: entry.operation || '', ...(entry.variant ? { variant: entry.variant } : {}) } };
 let contract = defs.activityContract(node);
 if (!contract || !Array.isArray(contract.configuration)) throw new Error(`Missing activity contract: ${entry.type}/${entry.operation}`);
 const doc = defs.activityDocumentation[`${entry.type}_${entry.operation}`] || defs.activityDocumentation[entry.type === 'rest' ? (entry.operation === 'invoke' ? 'rest_invoke' : 'rest_receiver') : ['http', 'basic'].includes(entry.type) && defs.activityDocumentation[entry.operation] ? entry.operation : entry.type];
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
  {key:'language',label:'Mapping dialect',type:'select',defaultValue:'JSONPath / functions',options:['XPath 2.0 / functions','XPath 1.0 compatibility','JSONPath / functions','XSLT 2.0 compatibility'],help:'Select the expression dialect presented by the editor. Use MINA-supported mapping expressions and functions; a compatibility selection does not supply a complete external XPath/XSLT processor.'},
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
 const tabFields = {Configuration:configuration,Input:entry.type==='start'?[]:entry.type==='call_task'?[...mappedInputs,{key:'$properties.name',label:'Properties / Name',type:'string',required:false},{key:'$properties.value',label:'Properties / Value',type:'any',required:false}]:mappedInputs,Output:contract.output};
 const example = activityExample(entry.type, entry.operation, {configuration,input:mappedInputs,output:contract.output});
 unusedExamples.delete(`${entry.type} ${entry.operation || 'default'}`);
 if (!example && !detail) exampleProblems.push(`${entry.type} ${entry.operation}: no example`);
 const starts = defaultActivityConfig(entry, {resources:[],callTarget:'',advanced:{}});
 // Own notes, the field table (when there are fields) and the worked example of one tab.
 const tab = title => {
  const notes = tabNote(entry.type, entry.operation, title), rows = tabFields[title];
  return [...notes.map(p), ...(rows.length ? [fields(rows,{type:entry.type,operation:entry.operation,section:title,siblings:configuration,base:node.config,starts:title==='Configuration'?starts:{}})] : notes.length ? [] : [p(emptyTab(title))]), ...exampleBlocks(example, title, {p,code})];
 };
 add(`activity-${slug(entry.variant || entry.type)}-${slug(entry.operation || 'default')}`, entry.label, `Activities / ${pack.name}`, [
  section('Overview', [p(operationSummary(entry.type, entry.operation) || doc?.summary || `Runs ${entry.label} on the task execution path.`), ...(doc ? [p(doc.behavior)] : []), ...(entry.variant === 'jboss' ? [p('JBoss MQ activities run on the JMS engine with a JBoss MQ connection: a JMS shared connection whose provider is a JBoss preset (WildFly or EAP 7/8 with ActiveMQ Artemis, EAP 6 with HornetQ, or JBoss AS 4/5 with JBoss MQ). The connection looks up its connection factory in the JBoss naming service. Copy the JBoss client JAR into the JMS provider JAR directory. Destinations are broker queue or topic names, or JNDI names such as jms/queue/Orders when Look up destinations in JNDI is true.')] : []), p(`Activity type: ${entry.type}; operation: ${entry.operation || 'default'}${entry.variant ? `; variant: ${entry.variant}` : ''}.`)]),
  section('Configuration', [p('**Display name** is the name on the canvas and in expressions: spaces become hyphens, for example ${Read-Order.rows}. A value that is mapped in Input replaces the setting of the same name here.'), ...tab('Configuration')]),
  section('Input', [...(tabFields.Input.length ? [p('Drag fields, functions or constants onto a target, or type an expression. The names below are the targets.')] : []), ...(dynamicNote(entry.type) ? [p(dynamicNote(entry.type))] : []), ...tab('Input')]),
  section('Output', [...(dynamicNote(entry.type) ? [p(dynamicNote(entry.type))] : []), ...tab('Output')]),
  section('Advanced', [fields(advancedFields(entry.type, Object.fromEntries(Object.entries(advanced).filter(([key]) => !(key in circuitSettings))))), p(defs.supportsOutboundRetry(entry.type,entry.operation) ? 'Retries can repeat an effect in the other system. Use them for reads, or for writes that the other system can recognise as duplicates. Do not combine them with a Repeat on Error loop or with retries of the connection, because the attempts multiply.' : 'This activity has no retry settings. To repeat it, place it in a Repeat on Error loop.')]),
  ...(defs.supportsActivityCircuit(entry.type,entry.operation) ? [
   section('Activity circuit breaker', [p('Open Advanced to configure this policy. CircuitOpen can be routed through an Error transition or a Catch handler.'),
    fields(Object.entries(defs.activityCircuitDefaults).map(([key, defaultValue]) => {
     const [label, type, help] = circuitSettings[key];
     return {key, label, type, help, defaultValue};
    }))]),
  ] : []),
  section('Errors', [contract.errors.length ? table(['Fault', 'Description'], contract.errors.map(e=>[e.type,e.description])) : p('This activity declares no faults of its own. A wrong mapping or an unavailable variable can still fail it.'), ...errorPolicy]),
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
exampleProblems.push(...[...unusedExamples].map(name => `${name}: no such activity`));
if (exampleProblems.length) throw new Error(`Documentation examples do not match the activities:\n${exampleProblems.join('\n')}`);
const groupDefs = loops;
for (const loop of loops) {
 const defaults = defs.groupConfigDefaults(loop.type);
 add(`group-${slug(loop.type)}`,loop.title,'Loops',[
  section('Overview',[p(loop.summary),p('To create it, select the activities on the canvas and use **Loops** in the task toolbar or **Add to Loop…** in the right-click menu. The pencil on the frame of a loop opens its settings. Drag its title to move it.'),p(loopStructure)]),
  section('Configuration',[p(loopNote),...(loop.fields.length?[fields(loop.fields.map(f=>({...f,defaultValue:f.defaultValue??defaults[f.key]})))]:[p('This loop has no further settings.')])]),
  section('Example',[code(loop.example)]),
  section('Output',[p(loop.output)]),
  section('Debug and errors',[p('In Debug, the variables of the loop and the number of the pass are shown in **Variables**. Routes that run at the same time cannot be stepped one by one; read their execution logs instead.'),p('Validation reports missing members, wrong entries or exits and a loop that is its own parent. A fault that no handler inside the loop catches leaves the loop. It then goes to the Catch of the task or to the calling task.')]),
 ],{source:'backend/app/runtime.py; frontend/src/main.tsx'});
}
for(const fn of mapperFunctionCatalog) add(`function-${slug(fn.name)}`,fn.name,`Functions / ${fn.category}`,functionSections(fn,functionHelp.builtin[fn.name],functionExamples[fn.name],{p,code,section,table}),{source:'frontend/src/mapper-functions.ts'});
for(const page of xpathPages(functionHelp,{p,code,section,table})) add(page.id,page.title,'Functions / XPath',page.sections,{source:'frontend/src/function-help.json'});
for(const page of menuPages(studioCommands(sources.get('frontend/src/main.tsx'),['editCommands','viewCommands','insightCommands','runCommands','windowCommands','toolCommands','menuToolCommands','helpCommands']),themeOptions,{p,section,table})) add(page.id,page.title,'Studio',page.sections,{source:'frontend/src/main.tsx'});
for(const [type, values] of Object.entries(defs.connectionFieldSets)) {
 const defaults = defs.connectionDefaults(type);
 const guide = connectionGuide(type, values);
 add(`connection-${slug(type)}`,guide.title,'Shared connections',[
  section('Overview',[p(guide.purpose),p('Create it under **Resources → Connections** in the Project Explorer, or with the plus button beside the connection field of an activity. Every activity of the project can use it.'),{kind:'heading',text:'Example'},code(guide.example)]),
  section('Configuration',[p('A setting appears only when its condition is met.'),fields(values.map(f=>({...f,defaultValue:defaults[f.key]})),{type,section:'Configuration',base:defaults})]),
  section('Properties and credentials',[p('Bind a setting to an environment property to use another value in each environment, for example ${properties.connections.'+(type==='sap_tid'?'sapTid':type)+'.host}. Studio shows the value of the active environment. Give every password a protected property and set its real value in the environment, not in the connection. An application package leaves protected values out.')]),
  section('Testing and prerequisites',[p('**Test connection** in the connection window, or in the right-click menu, uses the active environment. It checks that the system can be reached and accepts the sign-in. It does not check the permission for every operation.'),p(type==='ems'||type==='jms'?'With Direct, enter the server address. With JNDI, enter the provider address and the connection factory instead. Leave user name and password blank to use the defaults of the provider.':type==='pubsub'?'The service account needs the Pub/Sub roles for the topics and subscriptions that you use.':['sap','sap_tid'].includes(type)?'Install the SAP Java Connector and its native library on the computer that runs the task. See the vendor drivers guide.':type==='jdbc'?'Java drivers must be installed on the computer that runs the task. See the vendor drivers guide.':'Test it again from the computer that runs the application, because firewalls and certificates can differ.')]),
 ],{source:'frontend/src/main.tsx'});
}
const environmentTemplates = [
 ...defs.defaultProperties.filter(item => !item.key.startsWith('connections.')),
 ...defs.protocolPropertyTemplates([...Object.keys(defs.connectionFieldSets), 'file']),
];
add('environment-properties','Environment property defaults','Shared connections',[section('Defaults',[p('A project starts with the properties of the runtime. When you add a connection or an activity of a protocol, Studio adds the properties of that protocol to each environment. It keeps existing values. Use the property button beside a field to bind it to a property.'),p('The table lists these properties with their default values. The active environment gets the values that you typed in the connection; the other environments get the defaults. Set each password in each environment yourself.'),fields(environmentTemplates.map(x=>({key:x.key,label:x.key,type:x.data_type,defaultValue:x.data_type==='password'?'[supply securely]':x.value,help:x.description||''})))])]);
// Restricted Markdown-to-block parser; raw HTML stays plain text (no scripts).
// The only pictures are the product's own diagrams: ![description](diagram:id).
function markdown(text) {
 const lines=text.split(/\r?\n/), blocks=[]; let pending=[];
 const flush=()=>{if(pending.length) blocks.push(p(pending.join(' ')));pending=[];};
 for(let i=0;i<lines.length;i++){
  const line=lines[i];
  if(line.startsWith('```')){flush();let content=[];while(++i<lines.length&&!lines[i].startsWith('```'))content.push(lines[i]);blocks.push(code(content.join('\n')));}
  else if(line.startsWith('![')){flush();const id=/^!\[[^\]]*\]\(diagram:([a-z0-9-]+)\)\s*$/.exec(line)?.[1],diagram=architectureDiagrams.get(id);if(!diagram)throw new Error(`Unknown diagram: ${line}`);blocks.push({kind:'diagram',src:`diagrams/${id}.svg`,pdf:`diagrams/${id}.png`,title:diagram.title,text:diagram.alt,width:diagram.width,height:diagram.height});}
  else if(/^#{1,6} /.test(line)){flush();blocks.push({kind:'heading',text:line.replace(/^#+ /,'')});}
  else if(/^\s*[-*] |^\d+\. /.test(line)){flush();blocks.push({kind:'list',text:line.replace(/^\s*(?:[-*]|\d+\.) /,'')});}
  else if(line.trim().startsWith('|')){flush();const rows=[];while(i<lines.length&&lines[i].trim().startsWith('|')){const cells=lines[i].trim().replace(/^\||\|$/g,'').split('|').map(v=>v.trim());if(!cells.every(v=>/^:?-+:?$/.test(v)))rows.push(cells);i++;}i--;if(rows.length)blocks.push(table(rows[0],rows.slice(1)));}
  else if(!line.trim()){flush();}
  // An indented line under a list item is the rest of that item.
  else if(!pending.length&&/^\s/.test(line)&&lines[i-1]?.trim()&&blocks.at(-1)?.kind==='list')blocks.at(-1).text+=` ${line.trim()}`;
  else pending.push(line.trim());
 }
 flush(); return blocks;
}
// Splits a guide into tabs at its "##" headings.
function tabs(text) {
 const parts=text.split(/^## (.+)$/m), result=[];
 const intro=markdown(parts[0].replace(/^# .+$/m,''));
 if(intro.length)result.push(section('Overview',intro));
 for(let i=1;i<parts.length;i+=2)result.push(section(parts[i].trim(),markdown(parts[i+1])));
 return result;
}
{
 const start=pages.length;
 for(const file of architectureGuides){const text=sources.get(`docs/${file}`);add(`guide-${slug(file.replace(/\.md$/,''))}`,text.match(/^# (.+)$/m)[1],ARCHITECTURE,tabs(text),{source:`docs/${file}`,manual:'architecture'});}
 const added=pages.splice(start);
 pages.splice(pages.findIndex(page=>page.id==='overview')+1,0,...added);
}
// These guides are long: each "##" heading is a tab.
const tabbedGuides = new Set(['DOCUMENTATION.md','GROUPS.md','DEBUGGING.md']);
for(const [category,file,id] of guides){const text=sources.get(`docs/${file}`);add(id||`guide-${slug(file.replace(/\.md$/,''))}`,text.match(/^# (.+)$/m)?.[1]||file,category,id||tabbedGuides.has(file)||/^STUDIO_(SCHEMAS|RUN|DATA|MESSAGING|TOOLS)/.test(file)?tabs(text):[section('Guide',markdown(text))],{source:`docs/${file}`});}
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
await fs.rm(path.join(out,'diagrams'),{recursive:true,force:true});
await fs.mkdir(path.join(out,'diagrams'),{recursive:true});
const usedDiagrams = new Set(pages.flatMap(page=>page.sections.flatMap(part=>part.blocks.filter(block=>block.kind==='diagram').map(block=>block.src))));
for (const [id,diagram] of architectureDiagrams) {
 if (diagram.problems.length) throw new Error(`Diagram layout:\n${diagram.problems.join('\n')}`);
 if (!usedDiagrams.has(`diagrams/${id}.svg`)) throw new Error(`Diagram ${id} is not shown in any guide.`);
 iconFiles[`diagrams/${id}.svg`] = Buffer.from(diagram.svg);
 iconFiles[`diagrams/${id}.png`] = new Resvg(diagram.svg,{fitTo:{mode:'width',value:1500}}).render().asPng();
}
for (const [name,bytes] of Object.entries(iconFiles)) await fs.writeFile(path.join(out,name),bytes);
await fs.writeFile(path.join(out,'documentation-data.json'),JSON.stringify(model,null,2)+'\n');
await fs.writeFile(path.join(out,'documentation-data.js'),`window.MINA_DOCUMENTATION=${JSON.stringify(model).replace(/</g,'\\u003c')};\n`);
const result=spawnSync(python.command,[...python.args,path.join(root,'scripts/build-documentation-pdf.py'),path.join(out,'documentation-data.json'),path.join(out,'MINA-Documentation.pdf')],{stdio:'inherit'});
if(result.error||result.status!==0)throw new Error('Documentation PDF generation failed. '+(result.error||''));
const architecturePages=pages.filter(page=>page.manual==='architecture');
const architectureModel={...model,counts:{...model.counts,pages:architecturePages.length},manual:'architecture',title:'Architecture',pages:architecturePages};
await fs.writeFile(path.join(out,'architecture-data.json'),JSON.stringify(architectureModel,null,2)+'\n');
const architectureResult=spawnSync(python.command,[...python.args,path.join(root,'scripts/build-documentation-pdf.py'),path.join(out,'architecture-data.json'),path.join(out,'MINA-Architecture.pdf')],{stdio:'inherit'});
if(architectureResult.error||architectureResult.status!==0)throw new Error('Architecture PDF generation failed.');
const developerModel={...model,counts:{...model.counts,pages:development.pages.length},manual:'developer',title:'Developer Guide and Source Map',pages:development.pages};
await fs.writeFile(path.join(out,'developer-data.json'),JSON.stringify(developerModel,null,2)+'\n');
const developerResult=spawnSync(python.command,[...python.args,path.join(root,'scripts/build-documentation-pdf.py'),path.join(out,'developer-data.json'),path.join(out,'MINA-Developer-Guide.pdf')],{stdio:'inherit'});
if(developerResult.error||developerResult.status!==0)throw new Error('Developer PDF generation failed.');
const files={};for(const file of ['documentation-data.json','documentation-data.js','MINA-Documentation.pdf','developer-data.json','MINA-Developer-Guide.pdf','architecture-data.json','MINA-Architecture.pdf',...Object.keys(iconFiles)]) files[file]=sha(await readHelpAsset(out,file));
await fs.writeFile(path.join(out,'documentation-build.json'),JSON.stringify({fingerprint,files,counts:model.counts},null,2)+'\n');
console.log(JSON.stringify(model.counts));
