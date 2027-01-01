# MINA developer guide and source map

Open Studio's installed documentation and select **Developer guide** in the tree,
or open `/help/index.html#developer-overview` on the Studio host. The **Developer
PDF** button downloads the separate source-maintenance manual. The product manual
remains separate.

The source map covers every palette activity, every loop type and the built-in
function catalog, plus tasks, Run/Stop, continuous listeners, Debug/test bench,
Job Data, mapping, suggestions, drag-and-drop, persistence, logs and both Python
archive modes. It also traces the sample gallery and tool fixtures, MYPYUnit
execution, file batch cursors, watermarks and Control Plane rolling recovery.
Source paths are relative to the repository. Line numbers are
computed at documentation build time; use the accompanying symbol/search anchor
if you have a different checkout. No source file contents are served by the site.

## Read File: where to start

1. `frontend/src/main.tsx`: `packs` defines the File palette entry (`type=file`,
   `operation=read`). `addActivity` creates the saved canvas node.
2. `frontend/src/ActivityEditor.tsx`: `activityContract` defines the File tab
   fields; `FieldEditor` renders configuration and `InputEditor` stores mappings.
3. `backend/app/models.py`: `Activity.config` stores those values. Project saves
   go through `backend/app/main.py` to `backend/app/store.py`.
4. `backend/app/main.py`: the Run API selects the task and invokes the engine.
   `backend/app/debugger.py` invokes the same execution layer for stepping.
5. `backend/app/runtime.py`: `WorkflowRuntime.resolve_activity_config` resolves
   mappings; `WorkflowRuntime.execute` enters the `activity.type == 'file'`
   branch. After the explicit write/list/delete/rename/copy/poll branches, Read
   File uses `Path.read_text` or `Path.read_bytes`, or returns metadata only.
6. `backend/app/raw_python_support/activities.py`: `file_activity` is the separate
   direct-export implementation. `backend/app/raw_python.py` generates and selects
   the exported code. A change only to `runtime.py` can leave direct export behind.
7. Add a regression in `backend/tests/test_activity_packs.py` and exported-code
   tests in `test_raw_python.py` / `test_engine_export.py`. Check encoding, missing
   file, binary content, metadata-only reads and mapping/output compatibility.

## Maintenance workflow

Edit source, not `frontend/dist`, installed executable resources or generated
archive copies. For a new setting, update UI/defaults, persisted compatibility,
resolved inputs, engine behavior, direct-export behavior and tests together.
Use isolated infrastructure for connector tests; tests may write to external
systems. Changing labels must not break saved activity IDs or mapping references.

From an environment with project and documentation dependencies installed:

```text
cd backend
python -m unittest discover -s tests
cd ../frontend
npm run docs:build
node --test scripts/documentation.test.mjs
npm run build
```

### Activity regression suite

`backend/tests/inventory_cases.py` and `inventory_servers.py` hold at least one working flow for every activity of the palette, with the
values it must produce. The same flows run in every area:

| Test module | What it runs |
| --- | --- |
| `test_inventory_core` | Files, data formats, logic, security, databases and code in Run, four Debug modes and the exported application. It fails when a palette activity has no flow |
| `test_inventory_messaging` | Kafka, Pub/Sub, EMS, JMS, AMQP, SAP and web starters in the same areas |
| `test_inventory_network` | HTTP, FTP, SFTP, AWS, mail, LDAP, MQTT, HL7 and gRPC against local servers in the same areas |
| `test_inventory_worker` | All flows as starters of one Control Plane worker and one exported application, with real requests, and a starter stopped and started |
| `test_inventory_ems` | EMS and JMS with a Java bridge: message types, headers, acknowledge modes, topics, lost connections and throughput |
| `test_inventory_recovery` | Kafka to Pub/Sub and back through a broker outage and a restart, without a lost message |
| `test_inventory_performance` | A time budget for each flow, and no growth of threads or memory over many jobs |
| `test_inventory_inputs` | Every activity with missing or wrong settings; a job must fail with a clear message |
| `frontend/tests/r44-inventory.test.mjs` | The settings, defaults, choices and outputs of every palette activity in Studio |

Run them from `backend` with `python -m unittest discover -s tests -p "test_inventory_*.py"`. They need no external system. SAP uses the mock
connection, and the EMS tests are skipped without a JDK. After adding an activity, add a flow to `inventory_cases.py`.

The developer-map definitions are in
`frontend/scripts/developer-documentation.mjs`. Its references are checked during
generation, and covered source changes invalidate `docs:check`. Add a map for any
new activity family, update its tests, regenerate both manuals, then rebuild the
installer/deployment artifacts needed by your users. A source map is navigation
guidance, not proof that every exposed option is implemented or provider-tested.

Starter classification, event handoff and timer continuation live in
`backend/app/flow_intake.py`. After adding a starter, regenerate the Studio
lookup with `python backend/app/flow_intake.py frontend/src/starterOperations.json`
from the checkout root. `test_flow_intake_reuse.py` checks the generated lookup
and exercises the same timer, library and acknowledgement contracts across modes.

## Check connections and task calls

**Test All Connections** (Run menu) tests every shared connection with the values of the environment you choose, four at a time. A connection that uses an undefined property or lacks a required value is shown as **Not set up** and is not contacted. **Edit** opens the connection with that environment's values. The tests contact the real servers.

**Call Map** (**Insights** menu) shows which task calls which Subtask, starting at each Starter Task. It marks a Subtask that calls itself again, a call to a Subtask that does not exist, and a target that is only known while running. Subtasks no Starter reaches are listed last. Click a task or an activity to open it.
