// Source-navigation guide. Anchors are verified during generation; no source code
// or customer files are served by the help site.
const p=text=>({kind:'p',text});
const code=text=>({kind:'code',text});
const section=(title,blocks)=>({title,blocks});
const table=(columns,rows)=>({kind:'table',columns,rows});
const rt='backend/app/runtime.py', ui='frontend/src/main.tsx', ed='frontend/src/ActivityEditor.tsx';
const raw='backend/app/raw_python.py';
const formats='backend/app/data_formats.py';
const avro='backend/app/avro_activity.py';
const java='backend/app/java_activity.py';
export const developerSources=[ui,ed,rt,raw,avro,java,
 'frontend/src/DebugToolsDialog.tsx','frontend/src/PackageDialog.tsx',
 'backend/app/mapping_documents.py','backend/tests/test_mapping_documents.py','backend/tests/test_mapping_records.py','scripts/mapper-standards-qa.py',
 'backend/app/mapper_document_xslt.py','backend/tests/test_mapper_document_xslt.py',
 'backend/app/mapper_assistant.py','backend/tests/test_mapper_assistant.py','scripts/mapper-assistant-qa.py',
  'frontend/src/MappingPlanReview.tsx','frontend/src/mapper-assistant-ui.ts','frontend/src/mapperSchemaSample.ts','frontend/scripts/mapper-assistant.test.mjs',
  'scripts/mapper-studio-saved-qa.py',
 'backend/app/transform_engine.py','backend/app/transform_libraries.py','backend/app/transform_stream.py','backend/app/transform_visual.py',
 'backend/tests/test_transform_features.py','scripts/transform-stream-qa.py','frontend/src/TransformerFeatures.tsx',
 'backend/tests/test_transform_semantics.py','backend/tests/test_transform_execution_parity.py',
 'backend/tests/test_xml_json_conformance.py','frontend/scripts/xml-json-contract.test.mjs',
 'scripts/kafka-local-qa.py',
 'scripts/pubsub-emulator-qa.py','backend/tests/test_pubsub_throughput.py',
 'backend/tests/test_jms_soak_gate.py',
 'backend/tests/test_jms_connection_auth.py','java-bridge/test/com/mina/bridge/MinaJavaBridgeAuthenticationTest.java','frontend/scripts/jms-connection-contract.test.mjs',
 'backend/tests/test_sender_settings.py',
 'scripts/flow-throughput.py','backend/tests/test_flow_throughput.py',
 'scripts/activity-throughput.py','backend/tests/test_messaging_throughput.py',
 'scripts/live-messaging-soak.py','scripts/live-messaging-verify.py','scripts/live-messaging-archive-soak.py','scripts/live-messaging-debug-soak.py','scripts/sap-production-soak.py',
 'backend/tests/test_live_messaging_regressions.py','backend/tests/test_live_soak_harness.py','backend/tests/test_live_messaging_services.py',
 'scripts/activity-resource-soak.py','backend/tests/test_remaining_activity_resources.py',
 'scripts/http-database-soak.py','backend/tests/test_http_database_resources.py','backend/app/http1_protocol.py',
 'scripts/connector-soak.py','scripts/connector-native-memory.py','backend/tests/test_soak_regressions.py','backend/tests/test_sftp_transport_workers.py','backend/app/ai_builder.py','backend/app/ai_build_service.py','backend/app/ai_flow_design.py','backend/app/ai_build_assets.py','backend/app/ai_workbook_rules.py','backend/app/ai_build_stages.py','backend/app/ai_build_transports.py','backend/app/ai_output_check.py','frontend/src/aiDraftTasks.ts',
 'backend/tests/test_file_transfer_memory.py',
 'backend/tests/test_connector_production.py','backend/tests/test_mysql_live.py','backend/tests/test_jdbc_callable.py','backend/tests/connector_fixtures.py',
 'backend/app/file_operations.py','backend/app/transfer.py','backend/app/sftp.py','backend/app/jdbc.py','backend/tests/test_input_xpath_and_connectors.py','backend/tests/test_transfer_network.py','frontend/src/MappingExpressionInput.tsx',
 'frontend/src/xpath-catalog.ts','frontend/src/xpathPalette.ts','frontend/src/XPathFunctionPalette.tsx','frontend/src/FunctionHelpDialog.tsx','frontend/src/mapper-function-examples.json','backend/app/mapper_xml.py','backend/tests/test_xpath_designer_palette.py','scripts/build-xpath-catalog.py','scripts/xpath_help_examples.py','scripts/xpath_help_details.py','scripts/builtin_help_details.py','frontend/src/FunctionTrial.tsx','frontend/src/FunctionReferenceDialog.tsx','frontend/src/functionTrialInputs.ts','frontend/src/function-help.json','backend/app/function_trial.py','frontend/src/callProperties.ts',
 'frontend/src/xsdSelection.ts','frontend/src/XsdStructurePicker.tsx','frontend/src/EndpointSchemaPicker.tsx','backend/app/xsd_catalog.py','backend/app/xsd_openapi.py','backend/tests/test_xsd_structure_selection.py',
 formats,'backend/app/excel_activity.py','backend/app/data_stream.py','backend/app/data_groups.py','backend/tests/test_data_groups.py','scripts/data-group-qa.py','backend/tests/test_data_stream.py','scripts/data-stream-qa.py','backend/app/faults.py','backend/app/schema_validation.py','backend/app/retry_policy.py','backend/tests/test_integration_resilience.py','backend/tests/test_format_activities.py','backend/tests/test_data_activity_gaps.py','backend/tests/test_http_dynamic_contracts.py',
 'frontend/scripts/developer-documentation.mjs','frontend/src/ActivityPicker.tsx','frontend/src/MapperStudio.tsx',
 'frontend/src/ModalLayer.tsx','frontend/src/modal-layer.css','frontend/src/FontControls.tsx','frontend/src/TransitionConditionEditor.tsx',
 'frontend/src/taskEditors.ts',
 'frontend/src/MypyUnitDialog.tsx','frontend/src/ToolSampleCards.tsx','frontend/src/SampleGallery.tsx','frontend/src/toolSamples.ts',
 'frontend/src/mypyUnitSampleCards.ts','frontend/scripts/sample-documentation.mjs',
 'backend/app/mypyunit.py','scripts/ci/test-project.py','scripts/ci/mypyunit-archive.py','backend/tests/test_mypyunit_streaming.py',
 'backend/app/file_batches.py','backend/app/watermark_state.py','backend/tests/test_file_batches.py','backend/tests/test_watermark_state.py',
 'frontend/src/TransformationTools.tsx','frontend/src/transformation-tools.css','backend/app/transformation.py','backend/app/message_state.py','backend/tests/test_transformation_capabilities.py','frontend/src/MappingExpressionInput.tsx','frontend/src/mappingCompletion.ts','frontend/src/mapper-functions.ts',
 'frontend/src/copyTask.ts','frontend/src/repairCopiedTask.ts','frontend/src/DebugJobData.tsx',
 'frontend/src/DebugActivityTree.tsx','frontend/src/debugTaskTree.ts','frontend/src/DebugPayloadEditor.tsx',
 'frontend/src/groups.css','frontend/src/activity-editor.css','frontend/src/canvas-selection.css',
 'backend/app/http_messages.py','backend/app/http_transport.py','backend/app/http_server.py','backend/app/rest_contract.py','backend/tests/test_http_capabilities.py',
 'backend/app/http_contracts.py','backend/app/http_policy.py','backend/app/http_listener.py','backend/app/http_streams.py','backend/app/http2_server.py','backend/app/http3_client.py','backend/tests/test_http_production.py','backend/tests/test_http_extended.py',
 'backend/tests/test_http_activity_e2e.py',
 'backend/app/api_blueprint.py','backend/tests/test_api_blueprint.py','frontend/src/ApiBlueprint.tsx','frontend/src/api-blueprint.css',
 'backend/app/api_docs.py','backend/app/api_docs_ui.py','backend/app/xsd_openapi.py','backend/app/debug_http.py','backend/tests/test_api_docs.py','frontend/scripts/sync-swagger-assets.mjs',
 'backend/app/main.py','backend/app/models.py','backend/app/store.py','backend/app/debugger.py','backend/app/debug_trace.py','frontend/src/DebugTraceDialog.tsx','frontend/src/debug-tools.css',
 'backend/app/mapper.py','backend/app/mapping_literals.py','backend/app/project_import.py','backend/app/sftp.py','backend/app/jdbc.py','backend/app/snowflake.py','backend/app/amqp.py',
 'backend/app/sap.py','backend/app/java_bridge.py','backend/app/google_pubsub.py','backend/app/script_transform.py',
 'backend/app/project_logging.py','backend/app/raw_python_support/engine_main.py','backend/run_deployment.py',
 'administrator/app/main.py','administrator/app/activity_metrics.py','administrator/app/activity_metric_wire.py',
 'administrator/agent/main.py','administrator/web/control-desk.js','scripts/linux/remote-data-plane-agent.py','frontend/src/DeploymentExplorer.tsx',
 'backend/app/ai_rule_inference.py','backend/app/ai_activity_catalog.py','backend/app/ai_activity_catalog.json',
 'java-bridge/src/com/mina/bridge/MinaJavaBridge.java',
 ...['activity_packs','amqp_jdbc_excel_command','debug_input_capture','debug_testing','debug_trace','engine_export',
 'groups_runtime','jms_publish_performance','mapper_code_general','project_logging','publisher_reuse',
 'raw_python','sap_idoc_arrays','sap_mapper','snowflake','tasks_runtime','google_pubsub']
 .map(name=>`backend/tests/test_${name}.py`)];

export function developerPages(activities,groups,functions,sources){
 const pages=[], refs=[];
 const locate=(file,needle,label)=>{
  const text=sources.get(file);
  if(text===undefined)throw new Error(`Developer guide source missing: ${file}`);
  const index=needle?text.indexOf(needle):0;
  if(index<0)throw new Error(`Developer guide anchor missing: ${file} :: ${needle}`);
  const ref={file,line:text.slice(0,index).split('\n').length,symbol:needle||'(module)',role:label};
  refs.push(ref);return ref;
 };
 const refTable=items=>table(['Responsibility','Source location / search anchor'],items.map(r=>[r.role,`${r.file}:${r.line}\n${r.symbol}`]));
 const r=(file,needle,label)=>locate(file,needle,label);
 const add=(id,title,category,sections,sourceRefs=[])=>pages.push({id,title,category:`Developer guide / ${category}`,sections,developer:true,sourceRefs});
 const tests=(...names)=>names.map(n=>r(`backend/tests/test_${n}.py`,'',`Regression suite: ${n}`));
 const common=[r(ui,'const packs:','Palette labels, types, operations and icons'),r(ui,'const addActivity =','Create a canvas activity and its initial config'),r(ed,'export function activityContract(','Configuration/Input/Output/Errors contract'),r(ed,'function resolvedActivityContract(','Project-specific schema resolution'),r(ed,'function runtimeMappableInputs(','Configuration keys exposed for mapping'),r(ed,'function FieldEditor(','Shared configuration field renderer'),r(ed,'function InputEditor(','Input mappings editor'),r(ed,'function OutputEditor(','Output schema editor'),r(ed,'function AdvancedEditor(','Advanced logging/retry UI'),r(ed,'function ErrorEditor(','Error handling UI')];
 const execution=[r('backend/app/models.py','class Activity(','Persisted activity model'),r('backend/app/main.py',"async def run(project_id:",'Run HTTP API'),r(rt,'async def run(self,','Graph scheduler'),r(rt,'async def execute_with_policy(','Retry/logging policy wrapper'),r(rt,'def resolve_activity_config(','Resolve configuration and input mappings'),r(rt,'async def execute(self,','Activity dispatch'),r(rt,'def record_activity_output(','Publish outputs and captured inputs'),r('backend/app/debugger.py','async def step(','Debug stepping over the runtime')];
 add('developer-overview','Developer guide: where to change MINA','Start here',[
  section('Architecture',[p('This is a source-maintenance guide, separate from the activity user manual. Frontend code is React/TypeScript, core engine code is Python, and native connector work can execute in Java. Paths are relative to your repository checkout, not the installed program directory. Line numbers are regenerated from verified anchors and refer to this documentation build.'),code('Palette / canvas -> ActivityEditor -> saved Project\nRun API -> WorkflowRuntime.run -> execute_with_policy\n -> resolve_activity_config -> execute -> adapter / native bridge\n -> record_activity_output -> Run result / Debug Job Data\n\nEngine Python export -> engine_python_files -> generated task modules\n -> WorkflowRuntime -> adapters / bridge'),p('The source tables tell you where to start, not that every option is fully implemented. Read the operational guide for known behavior gaps. A passing unit test or this code index does not establish provider certification.')]),
  section('How to navigate',[p('Expand Developer guide > Activities for one page per palette activity. Features covers tasks, loops, Run, Debug, mapping, functions and drag-and-drop. Each source table provides a file:line plus a stable search anchor. Use your editor Go to File and Go to Line; if your checkout differs, search the anchor. The site deliberately does not expose source files or local filesystem URLs.'),code('Example from repository root:\nrg -n "def resolve_activity_config" backend/app/runtime.py\nrg -n "file_activity" backend/app/file_operations.py'),p('Do not edit frontend/dist, installed app.asar, generated task archives or packaged engine copies as the permanent fix. Edit repository sources, regenerate/rebuild, and redistribute. Preserve saved activity IDs and config keys when changing labels.')]),
  section('Change checklist',[p('1. Decide whether the change is visual, schema, runtime, transport or export behavior. 2. Follow the relevant source map. 3. Preserve existing project defaults/aliases or add an explicit migration. 4. Update the runtime and verify Engine Python packaging. 5. Add normal, error, cancellation and legacy-project tests. 6. Regenerate docs, build and test a newly packaged install.'),code('cd backend\npython -m unittest discover -s tests\ncd ../frontend\nnpm run docs:build\nnode --test scripts/documentation.test.mjs\nnpm run build'),p('Use a development environment with the project dependencies installed. Provider tests require isolated test infrastructure and licensed drivers. Never use production queues, write APIs or secrets in documentation fixtures.')]),
 ],[...common,...execution]);

 const adapters={
  file:[rt,"if activity.type == 'file':",'Dispatch file I/O off the event loop to the shared file adapter'],
  ftp:[rt,'def ftp(','FTP operations using the selected operation'],
  sftp:[rt,'def sftp(','SFTP operations using the selected operation'],
  jdbc:['backend/app/jdbc.py','def execute(','JDBC adapter; uses transaction when supplied'],
  snowflake:['backend/app/snowflake.py','def execute(','Snowflake operation adapter'],
  amqp:['backend/app/amqp.py','def send(','AMQP send adapter; get handles receives'],
  sap:['backend/app/sap.py','def execute(','SAP operation dispatch; listeners use receive_idoc'],
  ems:[rt,'async def messaging(','EMS operation routing and body/ack handling'],
  jms:[rt,'async def messaging(','JMS operation routing and body/ack handling'],
  kafka:[rt,'async def messaging(','Kafka producer/consumer operation dispatch'],
  pubsub:[rt,'async def messaging(','Pub/Sub publish/receive dispatch'],
  xml:[formats,'def parse_xml_activity(','XML parse; render_xml_activity handles render'],
  json:[formats,'def json_activity(','JSON parse/render and validation'],
  avro:[avro,'def run_avro(','Avro container and binary datum encoding, decoding and schema resolution'],
  flat:[formats,'def flat_data(','Flat record parse/render'],
  excel:['backend/app/excel_activity.py','def read_excel(','Workbook reading'],
  mapper:['backend/app/mapper.py','def execute(','Schema mapping engine'],
  script_transform:['backend/app/script_transform.py','def execute_details(','Transformation script parser and evaluator'],
  java:[rt,'async def java_worker(','Java invocation worker'],
  python:[rt,'async def python_worker(','Python invocation worker'],
  http:[rt,"if activity.type == 'http' or",'HTTP client request'],
  rest:[rt,"if activity.type == 'http' or",'REST outbound request; inbound path enters invoke_listener'],
  soap:[rt,"if activity.type == 'soap' and",'SOAP outbound request; service path enters invoke_listener'],
 };
 const testFamily={http:'http_capabilities',rest:'http_capabilities',http_listener:'http_capabilities',file:'activity_packs',ftp:'activity_packs',sftp:'activity_packs',jdbc:'amqp_jdbc_excel_command',snowflake:'snowflake',amqp:'amqp_jdbc_excel_command',sap:'sap_mapper',ems:'jms_publish_performance',jms:'jms_publish_performance',kafka:'publisher_reuse',pubsub:'google_pubsub',xml:'activity_packs',json:'activity_packs',flat:'activity_packs',excel:'amqp_jdbc_excel_command',mapper:'mapper_code_general',script_transform:'mapper_code_general',java:'mapper_code_general',python:'mapper_code_general',basic:'mapper_code_general'};
 for(const a of activities){
  const {type,operation}=a;
  const relevant=[...common,...execution];
  const text=sources.get(ed);const needle=`if (n.type === "${type}")`;
  if(text.includes(needle))relevant.push(r(ed,needle,`Contract branch: ${type}; select operation ${operation}`));
  const adapter=adapters[type];
  if(adapter){relevant.push(r(...adapter));}
  else{
   const dispatch=`if activity.type == '${type}':`;
   relevant.push(r(rt,sources.get(rt).includes(dispatch)?dispatch:'async def execute(self,',`Engine ${type} dispatch; operation ${operation}`));
  }
  if(type==='file')relevant.push(r('backend/app/file_operations.py','def file_activity(','Shared filesystem guards and I/O implementation'));
  if(type==='file'&&operation==='read')relevant.push(r('backend/app/file_operations.py','def decode_text(','Text decoding implementation'),r('backend/app/file_operations.py','def _read_bytes(','Bounded binary and decompression reader'));
  if(['ftp','sftp'].includes(type))relevant.push(r('backend/app/transfer.py','def transfer(','Shared transfers, verified TLS, size limits and cleanup'),r('backend/tests/test_transfer_network.py','class TransferNetworkTests','Loopback server and export coverage'));
  if(type==='xml'&&operation==='render')relevant.push(r(formats,'def render_xml_activity(','XML render implementation'));
  if(type==='amqp'&&operation!=='send')relevant.push(r('backend/app/amqp.py','def get(','Receive adapter and acknowledgement callback'));
  if(type==='sap'&&operation.includes('listener'))relevant.push(r('backend/app/sap.py','async def receive_idoc(','Inbound SAP adapter'),r('backend/app/main.py','async def _continuous_sap_event_loop(','Continuous SAP jobs'));
  if(['ems','jms','sap','java'].includes(type))relevant.push(r('backend/app/java_bridge.py','', 'Python/native worker lifecycle'),r('java-bridge/src/com/mina/bridge/MinaJavaBridge.java','', 'Native Java connector implementation'));
  if(type==='pubsub')relevant.push(r('backend/app/google_pubsub.py','def create_client(','Credential/channel client factory'));
  if(['http_listener','http_response','rest','soap'].includes(type))relevant.push(r('backend/app/main.py','async def invoke_listener(','Inbound HTTP/REST/SOAP hosting and response boundary'),r('backend/app/raw_python_support/engine_main.py','async def run_application(','Engine application hosting'));
  if(['start','end','call_task'].includes(type))relevant.push(r('backend/app/models.py','class ProcessDefinition(','Task graph and interface schema'));
  relevant.push(r(raw,'def engine_python_files(','Engine task generation'),r(raw,'def _activity_capabilities(','Export capability selection'),...tests(testFamily[type]||'tasks_runtime','raw_python','engine_export'));
  const changed=type==='file'&&operation==='read'
   ? 'Example: adding a streaming/size-limit option requires a palette default if needed, a Configuration field in activityContract, mapping exposure via runtimeMappableInputs, a check before read_text/read_bytes in WorkflowRuntime.execute, and a test using the exported application. Keep existing textContent/content/binaryContent/fileInfo keys compatible. Current reads materialize whole contents; changing the output to a stream changes the contract and cannot be a silent replacement.'
   : `When changing ${a.title}, select type=${type} and operation=${operation}, not merely the displayed label. The shared dispatcher may serve several activities. Add/adjust editor fields, resolved input values and returned output keys together; preserve behavior of the other operations sharing this handler.`;
  add(`developer-${a.id}`,`${a.title}: source map`,`Activities / ${a.category.replace('Activities / ','')}`,[
   section('Trace',[p(`Saved identity: type=${type}; config.operation=${operation}. ${a.title} is a palette definition rendered by shared React components, not necessarily its own frontend file or Python module.`),code(`main.tsx packs -> addActivity -> ActivityEditor\nProject.tasks[].activities[] -> Run API / DebugManager\nWorkflowRuntime.execute_with_policy -> execute\n${adapter?`${adapter[0]} :: ${adapter[1]}`:`${rt} :: execute (${type})`}\nrecord_activity_output -> downstream mappings / Job Data`),p('For event starters the API/listener loop supplies event_output before the graph continues; a manual single-activity test is not equivalent to the continuous listener lifecycle.')]),
   section('Source locations',[refTable(relevant)]),
   section('What to change',[p(changed),p('Configuration tab: activityContract and FieldEditor. Input tab: runtimeMappableInputs/InputEditor; mappings persist as config.inputMappings and are resolved before execute. Output tab: contract/resolved schema plus actual returned keys. Advanced tab: advancedDefaults/AdvancedEditor and execute_with_policy. Errors tab: declared faults/ErrorEditor plus real exceptions and run/debug propagation. UI declarations do not automatically implement runtime behavior.'),p('For provider operations, inspect the adapter and Java bridge where listed. Moving work to a thread does not automatically make native I/O cancellable. Preserve acknowledgement, session ownership and worker cleanup when changing performance or timeouts.')]),
   section('Tests and exports',[p(`Relevant suites are starting points, not a claim of exhaustive coverage of ${operation}. Add a regression that executes this exact type/operation with resolved mappings and asserts the returned shape. Exercise empty input, invalid values, provider errors and cancellation as applicable.`),code(`cd backend\npython -m unittest tests.test_${testFamily[type]||'tasks_runtime'} tests.test_raw_python tests.test_engine_export`),p('Engine-based export reuses/prunes engine modules. Engine Python links the same runtime with the selected modules. Re-export a fixture and execute it in a clean test environment. Do not patch only an already-generated archive.')]),
  ],relevant);
 }

 const feature=(id,title,description,flow,change,locations)=>add(`developer-${id}`,title,'Features',[
  section('Responsibility',[p(description),code(flow)]),section('Source locations',[refTable(locations)]),section('Safe change procedure',[p(change),p('Add tests at the affected boundary, not only the UI. Regenerate this source guide after edits: anchors are checked during docs:build and participating source changes invalidate docs:check.')])
 ],locations);
 feature('tasks','Tasks, sub-tasks, persistence and copy','Tasks own activity/transition/loop graphs. Calls use saved task references; activity IDs also participate in mapping expressions.',
  'Task editor -> normalizeProject -> persistProject -> API -> store.save_project\nCall Sub Task -> runtime call_task branch -> child run -> caller output',
  'For a new task setting, change both the frontend Task representation and ProcessDefinition validation/defaults. Preserve IDs during a copy or rewrite references consistently. Test nested calls, failed children, interfaces, old imports and missing referenced tasks. A renamed label must not silently break expressions.',[
   r(ui,'const normalizeProject =','Loaded-project normalization'),r(ui,'const persistProject =','Browser save API'),r('frontend/src/copyTask.ts','export function copyTask','Task cloning'),r('frontend/src/repairCopiedTask.ts','', 'Legacy copy reference repair'),r('backend/app/models.py','class ProcessDefinition(','Python task schema'),r('backend/app/store.py','def save_project(','Disk persistence'),r(rt,"if activity.type == 'call_task':",'Nested execution'),...tests('tasks_runtime')]);
 feature('run','Run, continuous events and Stop','Run coordinates application listeners/jobs while WorkflowRuntime schedules activities and groups.',
  'main.tsx run -> POST /projects/{id}/run -> listener registration or runtime.run\nStop -> stop_project -> cancel jobs -> connector cleanup',
  'Distinguish a one-shot run from a long-lived event starter. Preserve transport context and acknowledgement timing when spawning jobs. For Stop, test active I/O, idle listeners and worker cleanup. Do not equate cancelling an asyncio task with undoing an external send.',[
   r(ui,'const run = async','Run action'),r('backend/app/main.py','async def run(project_id:','Run API'),r('backend/app/main.py','async def _continuous_event_loop(','Broker/event polling lifecycle'),r('backend/app/main.py','async def _continuous_sap_event_loop(','SAP event lifecycle'),r('backend/app/main.py','async def stop_project(','Stop endpoint'),r(rt,'async def run(self,','Graph execution'),r('backend/run_deployment.py','', 'Packaged engine command-line host'),...tests('tasks_runtime','publisher_reuse')]);
 feature('debug','Debug controls, paths, metrics and test bench','Debug maintains sessions, frames, breakpoints, watches, captured inputs/outputs and isolated activity tests. Workflow thread paths and aggregate timings have separate retention from the debug log.',
  'DebugRibbon / DebugToolsDialog -> debugAction -> DebugManager.action\n -> step / runtime.execute_with_policy -> DebugManager.view -> Job Data\nDebugTraceDialog -> GET /api/debug/{session_id}/trace -> bounded DebugTrace report',
  'Change the Studio action, DebugAction model and command handler together. Test pause at activity boundaries, nested frames, real activity tests and stop during I/O. Record the transition when its branch is activated. Keep payload data out of the diagnostics report.',[
   r(ui,'debug = async','Start debug request'),r(ui,'debugAction = async','Debug action transport'),r(ui,'function DebugRibbon(','Ribbon controls'),r('frontend/src/DebugToolsDialog.tsx','function DebugToolsDialog(','Test bench/tools'),r('frontend/src/DebugJobData.tsx','', 'Input/output/variables viewer'),r('frontend/src/DebugActivityTree.tsx','', 'Activity-selection tree'),r('frontend/src/debugTaskTree.ts','', 'Nested task traversal'),r('frontend/src/DebugPayloadEditor.tsx','', 'Test payload editor'),r('frontend/src/DebugTraceDialog.tsx','export default function DebugTraceDialog','Trace and metrics views'),r('backend/app/main.py','async def start_debug(','Debug API'),r('backend/app/main.py','async def debug_trace(','Trace and metrics API'),r('backend/app/debug_trace.py','class DebugTrace','Bounded session telemetry'),r('backend/app/debugger.py','async def action(','Debug commands'),r('backend/app/debugger.py','async def step(','Frame execution'),r('backend/app/debugger.py','async def stop(','Session cleanup'),r('backend/app/debugger.py','def view(','Serializable debug state'),r(rt,'def record_activity_output(','Resolved input/output capture'),...tests('debug_testing','debug_input_capture','debug_trace')]);
 feature('mapping','Input mapping, schema mapper and suggestions','The generic input editor and dedicated schema mapper share scoped condition evaluation. Parentheses, logical precedence, negation and comparisons preserve quoted literals and references. The same evaluator is packaged for Engine Python transitions and control groups.',
  'DataSourcePane -> MappingBinding / InputEditor -> config.inputMappings\nresolve_activity_config -> map_input_values -> evaluate_mapping / resolve\nMapper activity -> mapper.execute -> output validation',
  'For a new expression syntax update completion/parser/runtime together. Preserve structured mapping rules and array cardinality; never turn expression strings into unrestricted eval. Compare Map & Test with Run, Debug and Engine Python behavior using the same fixture.',[
   r(ed,'export function upstreamActivitySources(','Available upstream Data tree'),r(ed,'export function DataSourcePane(','Data/functions/properties browser'),r(ed,'function MappingBinding(','Target field control'),r(ed,'function ExpandedInputMappingDialog(','Expanded mapping popup'),r('frontend/src/MapperStudio.tsx','export default function MapperStudio','Dedicated schema mapper'),r('frontend/src/MappingExpressionInput.tsx','', 'Completion UI/keyboard behavior'),r('frontend/src/mappingCompletion.ts','export function mappingPathSuggestions','Suggestion matching'),r(rt,'def map_input_values(','Input mapping evaluation'),r(rt,'def evaluate_mapping(','Structured rule evaluation'),r(rt,'def resolve(self,','Reference/expression resolution'),r('backend/app/mapper.py','def execute(','Transformation mapping'),r('backend/app/main.py','def mapper_test(','Map & Test endpoint'),...tests('mapper_code_general','sap_idoc_arrays')]);
 feature('xsd-entry','XSD element and complex-type selection','Schema pickers retain one selected entry while keeping original declarations available for references and later choices.',
  'Schema selector -> XsdStructurePicker -> selected XSD snapshot -> schema trees / runtime validation / Engine Python',
  'Keep selected-entry metadata when resolving project assets. Do not expose unrelated global roots or remove types needed for validation. Verify asset edits, includes, missing types and Engine Python.',[
   r('frontend/src/xsdSelection.ts','export function selectXsdStructure(', 'Persist selected entry'),r('frontend/src/XsdStructurePicker.tsx','export default function XsdStructurePicker','Structure control'),r('frontend/src/EndpointSchemaPicker.tsx','export default function EndpointSchemaPicker','HTTP and REST contracts'),r('backend/app/xsd_catalog.py','def inherit_schema_selection(', 'Reload selected project asset'),r('backend/app/xsd_catalog.py','    def compile(self):','Compile selected dependencies'),r('backend/app/xsd_openapi.py','class XsdProjection:','Selected API schema'),r('backend/tests/test_xsd_structure_selection.py','','Cross-layer sample and export verification')]);
 feature('xpath-palette','XPath designer function catalog','Drag a function from the XPath 1.0/2.0 catalog onto a target field to insert an editable expression. Click a function to fill its arguments before dragging a completed expression. The checked-in catalog is available offline.',
  'mapper_xml.xpath_function_palette -> scripts/build-xpath-catalog.py -> xpath-catalog.ts -> Functions tab / MapperXPathBuilder -> xpath1 or xpath2 mapping expression',
  'Regenerate the inventory when changing supported XPath functions. Keep version and overload arity in the function identity. Preserve existing expression versions and offline document-access restrictions. Verify Map and Test, Run, Debug and Engine Python.',[
   r('frontend/src/XPathFunctionPalette.tsx','export default function XPathFunctionPalette','Functions tab browser and arguments'),r('frontend/src/xpathPalette.ts','export function designerXPathFunctions','Live/fallback catalog merge'),r(ed,'function MapperXPathBuilder(','Per-expression version and preview'),r('backend/app/mapper_xml.py','def xpath_function_palette(','Executable function inventory'),r('backend/tests/test_xpath_designer_palette.py','','Function catalog and archive parity tests')]);
 feature('functions','Built-in and project functions','The function catalog controls discoverability; Python evaluation controls results. Project custom functions are available in DataCompose, generic Input mappings, Map & Test and Engine Python, including nested calls and repeating-element scope. Calls enforce declared arity and a recursion limit.',
  'mapper-functions.ts template -> expression mapping -> evaluate_function_expression\n -> mapper.apply_function / project custom-function expression',
  'Add the editor signature, description and insertion template; implement its Python semantics and input validation; update export dependencies if necessary. Test nulls, coercion, arrays, timezone/encoding and invalid arity. Maintain matching semantics in Engine Python.',[
   r('frontend/src/mapper-functions.ts','', 'All builtin catalog entries'),r(ed,'export function DataSourcePane(','Function picker and custom function editing'),r('backend/app/mapper.py','def apply_function(','Builtin implementation dispatch'),r(rt,'def evaluate_function_expression(','Function expression evaluation'),r('backend/app/models.py','class Project(','Persisted custom functions'),r(raw,'def engine_python_files(','Export function usage'),...tests('mapper_code_general','raw_python')]);
 feature('drag-drop','Canvas and mapper drag-and-drop','Palette creation, moving canvas nodes, connecting transitions and mapping data are different gestures and data-transfer contracts.',
  'Palette onDragStart -> canvas onDrop -> addActivity -> task.activities\nNode pointer drag -> coordinates / selection -> saved position\nDataSourcePane drag -> MappingBinding drop -> inputMappings',
  'Do not change only the drop handler. Check source MIME/data payload, zoom/scroll coordinate conversion, event propagation, nested-loop coordinates and undo/persistence. Preserve keyboard input by excluding editable controls from global shortcuts. Verify drag/drop in browser and packaged desktop, plus mapping into the expanded popup.',[
   r('frontend/src/ActivityPalette.tsx','onDragStart={event =>','Palette drag source, search and favorites'),r(ui,'onDrop={(e) =>','Canvas drop target'),r(ui,'const addActivity =','Activity creation'),r(ui,'function editableControlFromEvent(','Editable-control shortcut guard'),r('frontend/src/canvasWires.ts','function activityWireGeometry(','Transition geometry'),r('frontend/src/ActivityPicker.tsx','export default function ActivityPicker','Picker insertion'),r(ed,'export function DataSourcePane(','Mapping drag sources'),r(ed,'function MappingBinding(','Mapping drop targets'),r(ui,'function GroupExpressionTarget(','Loop condition drop target'),r('frontend/src/canvas-selection.css','', 'Selection visuals')]);
 feature('groups','Loops: editor, graph boundaries and runtime state','A loop includes visual membership plus scheduling, iteration variables, failure handling and resource lifecycle.',
  'GroupEditor -> GroupDefinition -> compile_groups\nenter_group_boundaries -> _begin_group -> activities\nleave_group_boundaries / recover_group_fault -> _finish_group',
  'Keep editor defaults, parent_group_id/member_activity_ids validation and runtime plans aligned. Test nested entry/exit, skip branches, retries, cancellation and restoration of loop variables. Transaction loops must close the exact owned connection on every exit. Critical sections are runtime-local, not distributed locks.',[
   r(ui,'const addGroup =','Create loop'),r(ui,'function groupConfigDefaults(','Editor defaults'),r(ui,'function GroupEditor(','Loop configuration'),r('frontend/src/groups.css','', 'Loop rendering'),r('backend/app/models.py','class GroupDefinition(','Saved loop schema'),r(rt,'def compile_groups(','Loop graph plans'),r(rt,'async def _begin_group(','Enter resources/conditions/iteration'),r(rt,'async def _finish_group(','Commit/rollback/release'),r(rt,'async def leave_group_boundaries(','Iteration and nested exit'),r(rt,'async def recover_group_fault(','Scoped handlers and retry'),r(rt,'async def _execute_group_routes(','Isolated routing scopes'),r('backend/app/jdbc.py','class JavaJdbcTransaction','Native transaction session'),r(raw,'def _engine_task_source(','Engine loop generation'),...tests('groups_runtime','raw_python')]);
 for(const g of groups){
  const refsForGroup=[r(ui,'function groupConfigDefaults(',`${g.title} defaults; match loop type ${g.id.replace('group-','')}`),r(ui,'function GroupEditor(','Loop-specific condition/iteration controls'),r(rt,'async def _begin_group(','Type-specific entry branch'),r(rt,'async def leave_group_boundaries(','Type-specific loop/exit branch'),r(rt,'async def recover_group_fault(','Error/retry handling'),r(rt,'async def _execute_group_routes(','Route execution'),r(rt,'async def _finish_group(','Resource release'),r(raw,'def _engine_task_source(','Export loop membership and parent links'),...tests('groups_runtime','raw_python')];
  add(`developer-${g.id}`,`${g.title}: source map`,'Loops',[section('Behavior to preserve',[...g.sections.find(s=>s.title==='Configuration').blocks.filter(b=>b.kind==='p'),p('Use the loop type branch in these shared methods. Do not create a UI-only loop option; update validation, runtime entry and exit, and export compatibility.')]),section('Source locations',[refTable(refsForGroup)]),section('Regression focus',[p('Test zero/one/multiple iterations or selected branches as applicable; nested loops; an activity fault; cancellation; and a saved/archive round trip. Verify variables, locks and sessions are restored or released at scope exit.')])],refsForGroup);
 }
 feature('export','Engine Python packaging','Studio and CI share one Python generator.',
  'PackageDialog -> build_deployment_archive -> engine_python_files -> named task modules and linked runtime',
  'Test a minimal archive and a mixed task with nested loops. Use --check for dependencies and --qualify-task for repeatable testing with QA connections.',[
   r('frontend/src/PackageDialog.tsx','function PackageDialog(','Packaging UI'),r('backend/app/main.py','def build_deployment_archive(','Archive orchestration'),r(raw,'def engine_python_files(','Engine archive generation'),r(raw,'def _engine_module_files(','Engine module pruning'),r('backend/app/raw_python_support/engine_main.py','async def run_application(','Application lifecycle'),...tests('engine_export','tasks_runtime')]);
 feature('transformation-assets','Portable transformation tests and durable mediation','DataCompose assets and message-state activities have the same implementation in Studio and Engine Python.',
  'TransformationTools -> mapper suite/template/schema-impact APIs -> transformation.py\nGeneral activity -> message_state.operate -> SQLite transaction\nraw_python._transformation_tools -> run_tests.py / transform_jsonl.py',
  'Preserve fixture expectations independently of observed output. Keep checksums and template versions consistent. Test cancellation, iterator laziness, fencing tokens, restart recovery, duplicate aggregation deliveries and timeout flushing. Changes must execute in Engine Python.',[
   r('frontend/src/TransformationTools.tsx','export default function TransformationTools','Asset editing and test reports'),r('backend/app/transformation.py','def run_cases(','Regression suite execution'),r('backend/app/transformation.py','def execute_batches(','Bounded streaming batches'),r('backend/app/message_state.py','def operate(','Durable claim/replay/aggregation operations'),r('backend/app/mapper.py','async def execute_async(','Cooperative cancellation'),r(raw,'def _transformation_tools(','Portable test and JSONL tooling'),r('backend/tests/test_transformation_capabilities.py','class TransformationCapabilityTests','End-to-end capability regressions')]);
 feature('live-messaging','Live Kafka, JMS and AMQP qualification','Keep live broker checks separate from unit doubles and from cloud/vendor qualification.',
  'live-messaging-verify.py -> Run / Debug / generated CLI applications -> dedicated broker destinations\nlive-messaging-soak.py -> bounded workers -> payload checks + resource gates',
  'Use fresh dedicated test topics/queues and a protected connection file. Inspect failed reports as well as successful ones. A local Artemis JMS pass is not an EMS pass; cloud Pub/Sub and SAP require their actual approved environments. A bounded-rate soak does not qualify a failed unpaced high-rate case.',[
   r('scripts/live-messaging-verify.py','def verify(','Live execution through four modes'),r('scripts/live-messaging-soak.py','def run(','Declared-rate round-trip and resource qualification'),r('scripts/live-messaging-archive-soak.py','class ArchiveRuntime:','Generated ZIP workers and per-process resource/shutdown gates'),r('scripts/sap-production-soak.py','def main(','Operator-supplied SAP qualification with bounded metrics'),r('backend/tests/test_live_messaging_regressions.py','class MessagingExportRegressions','Alias pruning and actual Proton SDK regressions'),r('backend/tests/test_live_soak_harness.py','class SoakHarnessTests','Bounded SAP instrumentation tests, not live SAP evidence')]);
 feature('connector-soak','Connector concurrency, garbage collection and native memory','Qualify functional correctness and resource stability separately; a passing flow does not establish a flat native heap.',
  'connector-soak.py -> disposable server process + parallel activity workers -> checksum/SQL checks + resource gates\nconnector-native-memory.py -> fresh control/crypto subprocesses -> native thread-allocation comparison',
  'Keep server metrics separate from client metrics. Compare warmed quiescent handles and threads, track Python allocations and RSS, and retain failed gate results. Native JDBC branches sharing one transaction serialize on the session-owned lock. Windows SFTP uses bounded persistent workers through transport_factory, opening and closing a fresh authenticated connection for every operation. Keep that pool bounded and release completed job targets. Do not use global OpenSSL cleanup or RSS trimming as a per-operation leak fix. See the follow-up Windows SFTP verification for the bounded-worker mitigation and native control results.',[
   r('scripts/activity-resource-soak.py','def run(','Local format, DataCompose, scripted Transform, Excel and Python resource gates'),r('backend/tests/test_remaining_activity_resources.py','class RemainingActivityResources','AMQP settlement ownership, publisher bounds, Excel Run/Debug/archive and Java cleanup regressions'),r('scripts/connector-soak.py','def run(','Concurrent sustained workload and gates'),r('scripts/http-database-soak.py','def run(','HTTP/HTTPS/REST and database sustained workload'),r('backend/tests/test_http_database_resources.py','class HttpDatabaseResourceTests','HTTP gates, schema isolation, listener startup, cursor and file cleanup'),r('backend/app/http_transport.py','def _acquire_route(','Active/waiter ownership without idle route history'),r('backend/app/http1_protocol.py','def connection_lost(','Unconditional disconnect timer cleanup'),r('backend/app/schema_validation.py','def _cached_validator_type(','Bounded type reuse with per-call budgets'),r('scripts/connector-native-memory.py','def probe(','Network-free native memory controls'),r('backend/app/sftp.py','class _TransportWorkers:','Bounded Windows native crypto execution'),r('backend/app/sftp.py','def _windows_transport_type(','Single factory per module/process'),r('backend/tests/test_sftp_transport_workers.py','class SftpTransportWorkerTests','Worker, key-auth, capacity and GC tests'),r('backend/app/jdbc.py','class JdbcConnection:','Session-owned transaction serialization'),r('backend/tests/test_soak_regressions.py','class SoakRegressionTests','GC and shared-session regressions'),r('backend/tests/test_mysql_live.py','def test_live_failed_sessions_release_sockets_before_traceback_gc','Live failed-session cleanup')]);
 feature('logging','Logs, faults and observable execution data','Log activity output, activity-policy payload logs and persistent project log files are separate responsibilities.',
  'execute_with_policy / Log activity -> runtime.log -> project_logging\nAPI runtime-state / logs -> Studio panels',
  'Keep secrets and large payloads out of logs by default. Preserve timestamps, activity identity, error codes, environment path selection and rolling-file behavior. Test write permissions and failure logging as well as successful execution.',[
   r(rt,'def log(self,','Runtime event emission'),r(rt,"if activity.type == 'log':",'Log activity body'),r(rt,'def fault_payload(','Fault envelope'),r('backend/app/project_logging.py','', 'Persistent log files/rotation'),r('backend/app/main.py','def project_logs(','Logs API'),...tests('project_logging','debug_input_capture')]);
 feature('samples','Sample projects and tool fixtures','The gallery opens editable project copies, preloads tool examples and selects named cases from the MYPYUnit workbench.',
  'Project catalog and project JSON -> SampleGallery\ntoolSamples -> ToolSampleCards -> tool dialog\nMYPYUnit cards -> workbench project and suite -> MYPYUnit dialog',
  'Keep catalog task names and example input aligned with the shipped project. Update the tool’s action, input and expected result together. Both Studio Help and the PDF extract the same definitions.',[
   r('frontend/src/SampleGallery.tsx','export default function SampleGallery(','Project, tool and test tabs'),
   r('frontend/src/ToolSampleCards.tsx','export default function ToolSampleCards','Runnable tool fixtures'),
   r('frontend/src/toolSamples.ts','export const toolSamples','Input and expected results'),
   r('frontend/src/mypyUnitSampleCards.ts','export const mypyUnitSampleCards','Named workbench cases'),
   r('frontend/scripts/sample-documentation.mjs','export function sampleReference','Shared documentation generation')]);
 feature('mypyunit','MYPYUnit suite execution and portable reports','Each case starts with fresh runtime state. Validate the suite before execution, then measure outcomes and attempted invocations through the probes.',
  'MypyUnitDialog -> suite validation and execution -> probes and result report\nCI runner -> Studio modes or the generated archive adapter',
  'Test each case in Run and Debug and exercise Engine Python for portable suites. Keep mock outcome consumption and assertion scope consistent across retry, error paths and nested calls. Use deliberate failed cases to test report and rerun behavior.',[
   r('frontend/src/MypyUnitDialog.tsx','export default function MypyUnitDialog','Suite editor, mode selection and reports'),
   r('backend/app/mypyunit.py','def validate_suite(','Suite schema, task IDs and mock targets'),
   r('backend/app/mypyunit.py','class Probes:','Attempt and assertion tracking'),
   r('scripts/ci/test-project.py','','CI runner and report generation'),
   r('scripts/ci/mypyunit-archive.py','async def run(','Archive test entry'),
   r('backend/tests/test_mypyunit_streaming.py','','Suite and stream regressions')]);
 feature('batch-resume','File batch cursors and durable watermarks','File readers track cursors within an invocation. Watermarks store application checkpoints across restarts and protect writes with an expected version.',
  'Repeat Until True -> read_file_batch -> records and endOfFile\nDownstream write succeeds -> Save Watermark -> expected version check',
  'Cover final nonempty batches, empty files, source changes between batches and cursor cleanup. Test restart from a persisted watermark, concurrent saves and safe replay of downstream writes in Engine Python.',[
   r('backend/app/file_batches.py','def read_file_batch(','Bounded file readers and per-activity cursors'),
   r('backend/app/watermark_state.py','def execute(','Durable state and version checks'),
   r('backend/tests/test_file_batches.py','','File reader cases'),
   r('backend/tests/test_watermark_state.py','','Watermark cases')]);
 feature('deployment-recovery','Deployment health and rolling recovery','The Control Plane samples deployment health, exposes it to operators and can replace exited workers under the configured localhost policy.',
  'Health sampling -> worker state -> restart policy\nRolling redeploy -> replace a slot -> check readiness -> continue or restore',
  'Keep operator Stop separate from unexpected exits. Verify liveness across Control Plane restart, a failed replacement, and a successful rolling update with multiple worker slots.',[
   r('administrator/app/main.py','def sample_deployment_health()','Health sampling'),
   r('administrator/app/main.py','def roll_local_workers(','Rolling replacement and recovery'),
   r('administrator/web/control-desk.js','','Operator controls')]);
 add('developer-function-index','Every built-in function: implementation index','Functions',[
  section('Where to edit',[p('Every catalog function is listed below. Most built-ins share apply_function rather than having one Python function per name. Search the quoted function name or its aliases inside apply_function; changing the catalog does not add execution support. Runtime expression parsing and custom functions also pass through evaluate_function_expression.'),refTable([r('backend/app/mapper.py','def apply_function(','Implementation/aliases'),r(rt,'def evaluate_function_expression(','Expression call parsing'),r('frontend/src/mapper-functions.ts','', 'Signatures/templates')])]),
  section('Catalog index',[table(['Function / signature','Frontend definition / backend entry'],functions.map(fn=>{const name=fn.title;const ref=r('frontend/src/mapper-functions.ts',`"${name}"`,`Function catalog: ${name}`);return [name+'\n'+fn.sections.find(s=>s.title==='Signature').blocks[0].text,`${ref.file}:${ref.line}\nbackend/app/mapper.py :: apply_function\nSearch literal/alias: ${name}`];}))]),
 ]);
 return {pages,refs};
}
