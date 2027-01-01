# MINA Studio debugging

Project Explorer highlights the open task, connection or package. The **Navigate** ribbon group keeps up to 15
previous locations for the open project. **Back** and **Forward** return to
tasks, selected activities, packages, connections, and schemas. Use **Recent
locations** beside them to jump directly to a previous location or one still
available through Forward. The dropdown lists the newest steps first and
omits the current location and any deleted destinations. **Up** opens
the selected Call Sub Task target. If a task calls several subtasks, select the
call you want to follow. Connection and schema editors also have these history
controls in their headers.

Open **Project Search** from the **Navigate** ribbon, the **Edit** menu, or
with **Ctrl+Shift+F** (**Cmd+Shift+F** on macOS). Search by name, folder, or
activity type, and select a result to open it. For a task, connection, schema,
or property, choose **Find References** to see configured usages. You can
also right-click a task, connection, or schema in Project Explorer. For
property-driven targets, results show the matching environments.

Choose **Contents** in Project Search, or **Search in Contents** in Commands,
to find text inside mappings, transition and loop conditions, activity and
connection settings, task variable values, property values, and schemas.
Each match shows the text around it. Select a match to open the exact Input
field, transition, loop, property, or connection. Passwords, secret
settings, and production properties are never searched. Select **Variable**
in the object type list to find task variables. **Find References** for a
variable lists every activity, loop, and transition in its task that reads
or writes it.

To rename a property or a task variable safely, choose **Rename…** on its
search result or in its Find References view. Type the new name to preview
every change: the property in every environment, or the variable
declaration, and each `${properties.…}`, `${connections.…}`,
`getMinaProperty('…')`, `${vars.…}` reference and Assign or Get Variable
setting. Studio refuses names that already exist or overlap another property,
names a loop variable shadows, and references it cannot rewrite with
certainty, such as script text, a variable name calculated at run time, or
an installed library task. Constants and saved history are never changed.
**Apply rename** makes one change, so **Undo** (**Ctrl+Z**) restores every
name at once.

Choose **Replace** in Project Search, or **Find and Replace** in Commands, to
replace text in the same places Search in Contents covers. Set **Match case**
and **Whole word** as needed; the replacement is inserted literally. The
preview lists every match with its before and after text. Clear the check box
of a match to leave it unchanged, then choose **Replace selected**. All
replacements are one change for **Undo**. Passwords, secret settings,
production properties, mapping constants, sample data and installed library
objects are never changed. Neither is the connection, schema or task an
activity has selected, or its built-in operation: change those in the activity.
Replace is unavailable while Run or Debug is active.

Choose **Unused** in Project Search, or **Unused Items** in the **Insights** menu, to list
connections, schemas, Subtasks and properties that nothing in the project
refers to. The report is conservative: an object whose ID, path or key
appears anywhere else in the project, including script text and expressions,
counts as used. Library objects, properties of disabled environments, and
the `runtime.*` and `advanced.*` settings the runtime reads itself are not
listed. Select an item to open it, or **Find References** to check it
before you delete it.

Choose **Property Usage** in the **Insights** menu to see every property with its
type, its value in the environment you choose, and each activity, loop, transition,
connection or property that reads it. Select a name to open that place. Use
**Show** to list properties without a direct use, properties an environment does
not have, or names that are used but not defined. Password values are never
shown. A script can still read a property by name, so check scripts before you
delete one. **Download CSV** exports the rows you see.

Right-click an empty place on the canvas and choose **Add note**, or run **Add Note**
from the **Edit** menu, to write down why a branch exists or what is still open. Drag
the note by its top edge, resize it at the lower right corner, and choose one of
five colours. Notes are saved with the task, appear in the task picture, the design
document, project search and the version history, and can be undone. Running a task
ignores them, and an exported Python engine does not contain them.

Choose **Task Picture** in the **Insights** menu to download the open task as a PNG
picture for a document or ticket: its activities, loops, transitions and labels
on a white background. It holds the design only, not values or test data.

Choose **External Systems** in the **Insights** menu to list every host and port
the project connects to, with one column per environment. Use it for a firewall
request or before go-live. Addresses come from connections and from activities
with their own URL; user names, passwords and URL paths are never listed.
**Only what needs a look** keeps the rows where a property has no value, the
value is not an address, production points to this computer, or production uses
the same address as another environment. An address a task calculates is shown as
known only while the task runs. **Download CSV** exports the rows you see, one
line per address and environment. Ports not written in the project are the usual
port of that protocol.

Choose **Failure Handling** in the **Insights** menu to see what happens when one
of those systems is down. It lists every activity that calls another system, its
retries in the open environment, and where a failure goes: **Handled** by an
Error path, a Catch, a loop or the calling task, **Partly handled** when only some
fault types are, **Hidden** when the activity ignores errors and the task goes on,
or **Not handled**, so the job ends. A Subtask is followed to the tasks that call
it. Select an activity to open it. **Not handled** is not always wrong: a message
starter may rely on redelivery.

### MINA Review

Choose **MINA Review** in the **Insights** menu to review a whole application. It
combines Validate Project, Attention, Failure Handling, External Systems, Unused
Items and Call Map, and adds rules of its own. It reads the design only: nothing
runs, nothing is changed, and nothing is sent anywhere.

**Application** chooses what to review: the open project, a saved project, or a
project file you pick with **Choose a file…**. A file is read, not imported.

| Level | Meaning |
| --- | --- |
| **Must fix** | The application fails, cannot be packaged, or exposes a secret |
| **Should check** | It runs, but probably not as you intend |
| **Suggestion** | An improvement |

| Area | Examples |
| --- | --- |
| Mappings | Input mapping problems; a mapping that reads an activity a branch can skip |
| Properties | See below |
| Task flow | Conditions without an Otherwise path; Subtasks that call themselves |
| Activities | UPDATE or DELETE without WHERE; incomplete activities; two listeners on one port; messages that are never confirmed or answered |
| Failure handling | Calls with no path for a failure; errors that disappear; requests that can arrive twice |
| Connections | Incomplete in an environment; addresses that cannot be read |
| Security | Fixed passwords, passwords in a log, SQL built from message values, servers that are not verified |
| Environments | Different properties or types; production sharing an address |
| Performance | SELECT *; one call for each loop item |
| Maintenance, Tests, Project | Unused items, duplicate connections, tasks without a test, tests that use a removed activity, packaging details |

Filter by area, level or text. In the open project, **Open** goes to the place to
correct. **Download CSV** and **Download report** save the findings you see.
Password values are never shown. A suggestion is advice, not always right: a
service without authentication is fine behind an API gateway that checks callers.

**Properties** checks that a property you mapped is really used, in every
environment. The rules are the same for Run and Debug, a MINA package and the
Python engine:

- A mapped property that an environment does not have, or that is empty there.
- A name no environment has, with the likely name when only the case differs.
- A property written without `properties.`, or inside a constant: it is not read.
- A property that refers to a missing property, or back to itself.
- A value typed in although a property holds it, and properties nothing reads.

A property can be read as `${properties.name}`, as `${connections.name}` when its
name starts with `connections.`, or in XPath as `project:getMinaProperty('name')`.
A path such as `${properties.limits.max}` reads inside a JSON property. A mapped
property is always part of the package, also when it is empty, so you can give it a
value at deployment or in its Control Plane profile. A deployment does not stop
for an empty password: this review is where you see it.

### Version history

Each time you save a project, Studio keeps that version. Studio also saves
automatically after an edit; automatic saves made within 30 seconds are combined
into one version and never replace a version you saved. An unchanged save adds
none. The latest 200 versions per project are kept, and the oldest automatic
versions are removed first.

Find a version by task name, checkpoint name or date, or tick **Only versions I
saved**. **Restore task** beside a task brings back that task alone, with any
deleted connection or schema it uses. The rest of the project stays as it is. Choose **Version History** in
the **Insights** menu to list them. Each entry names the tasks and
other objects that the save changed. Select a version to see its changes as a
tree: the task, its activities, and what was done to each one, such as added,
renamed, moved, a field mapped or a setting changed. Connections, schemas,
properties and project settings are listed in the same way. **Changed in this
version** compares it with the version before it; **Changed since, until now**
compares it with the open project. **Details** shows the exact line-by-line
difference. Password property values are masked. **Restore this version** loads that version into the editor as a
normal change: **Undo** returns to the current project, and Studio saves the
restored project like any edit. Enter a name and choose **Save checkpoint** to
keep a named version of the last saved project. Checkpoints are listed by name
and are removed only when no older automatic version is left to remove. Versions are stored in the Studio
data folder (`project-versions.sqlite3`) and are removed with the project.
Set `MINA_PROJECT_VERSION_LIMIT` or `MINA_PROJECT_VERSION_COALESCE_SECONDS` to
change the limit or the combining window.

### Activity snippets

To reuse a group of activities, select them on the canvas (Ctrl- or
Shift-click), choose **Activity Snippets** in the **Insights** menu, name the snippet and
choose **Save snippet**. Transitions between the selected activities and
loops wholly inside the selection are saved with them. Open **Activity
Snippets** in another task or project and choose **Insert into** to add a
copy to the open task, to the right of the existing activities. Inserted
activities get new unique names, and references between them (`${Name…}` and
`activities.Name.output`) follow the new names. Connect the copy to the flow
and check its connections and properties, which are referenced by name and
not copied. Snippets are stored for your Studio user profile; up to 50 are
kept and a snippet with the same name is replaced. **Undo** removes an
inserted snippet.

Choose **Commands** in the menu bar or press **Ctrl+Shift+P**
(**Cmd+Shift+P** on macOS) to find actions such as Validate Project, Debug
with Input, or Execution Analytics. Use the arrow keys to select an action,
**Enter** to run it, and **Esc** to close the palette. Use the menu-bar button
if your browser reserves the shortcut. **F5** runs the open Starter Task and
**F6** starts debugging when the task editor is open and execution is idle.
While paused, use **F8** to continue, **F7** to step in, **Shift+F8** to
step over, or **Shift+F7** to step out of a nested call. Use the ribbon
when a browser reserves a shortcut.

Use **Window → Reopen Closed Task Tab** or run the same command from the
palette to bring back a task tab. With all tabs closed, the designer offers
to reopen the last one. Studio keeps up to 15 recently closed tabs in the
current project for the session.

In the Canvas toolbar or the **View** menu, choose **Fit Task** to
bring the whole diagram into view, or **Fit Selection** to frame the
selected activities or transition. The zoom controls keep the center of the
current view in place. Click the zoom percentage to return to 100%.

MINA Studio supports interactive debugging for ordinary tasks and continuous event starters.

Open **Variables → Shared Variables** to inspect Application and Job values.
Application values remain visible between events in the same environment.
Job values belong to the active event or task execution and clear before the
next job. When **Run once** tests a Set or Get Shared Variable, including inside
a called subtask, it reads and writes a copy of the current values.
When you step into a synchronous Call Sub Task, the activity outputs and loop
focus follow that invocation. Job Shared Variables still belong to the calling
job. In a batch, use the **Execution task** selector to inspect each job.

## Executable loops

Select activities and choose **Loops**, or pick a type from the
activity picker's **Loops** list. **Setup** shows the options for the chosen
loop type. **Activities** lets you search the membership list and review the
entry and next activities before saving. **Advanced** contains nesting, loop
limits, local variables, and fault handlers where applicable. **Cancel** leaves
an unsaved loop off the canvas.

**Scope** and **JDBC transaction** accept local
variables and ordered fault handlers. A handler can continue at the loop's
unconditional exit with a mapped result, or propagate the fault. Existing
activity error transitions take priority. Retry loops can restore their
entry payload and variables on each attempt. External writes can still repeat.

**For Each** and **Iterate** support batches, output accumulation, and optional
preservation of the incoming payload. **Parallel For Each** runs a bounded
number of isolated iterations and publishes the results in input order.

For **Scatter-Gather** or **First Successful**, connect one preceding activity
to two or more disjoint routes with unconditional transitions. Enclose those
route activities in the loop and connect their exits to the same activity
outside it. Scatter-Gather waits for all routes. First Successful tries them
in incoming transition order until one succeeds. Pick First selects the
first eligible branch. Background Scope starts an independent job and passes
the main payload through. At its concurrency limit it waits for a slot first.

Debug steps over routed loops and shows their execution logs. Use the
engine-backed Python archive for routed loops, Pick First, and configured
scope variables or fault handlers. Engine Python also supports plain scopes, sequential batching and isolated retries.
Critical sections coordinate within one runtime. JDBC transactions use one
connection. Scope-local event handlers and distributed transactions are
outside this loop model.

## See what still needs attention

When you open a project, Studio checks its tasks, connections, environment values
and Integration Libraries. If something would stop it from running, the
**Attention** window opens and lists what to set up. Choose **Fix** beside an item
to go straight to it. The list updates as you edit.

- **Fix before running** lists missing settings and errors that would make a run fail.
- **Worth checking** lists empty values, connections no task uses, and problems in
  Integration Libraries. These never stop a run. Correct a library in its own
  project, or fill in its `library.<alias>` values here.

Open the window at any time from **Attention** in the status bar or **Run →
Attention**. It shows only the project you are working in. Clear **Show when I open
a project with something to fix** if you do not want it to open by itself.

Run and Debug check the selected tasks, and the subtasks they call, in the
environment you chose. If something is missing, Studio lists it and lets you cancel
or choose **Run anyway**. Runs that use a mock suite are not checked. The scan reads
your project only; use **Test connections** to contact the servers.

## Review validation findings

Choose **Validate Task** or **Validate Project** on the ribbon under **Design** to check the
design. Filter findings by severity or search by location, message, or
suggested fix. **Open** takes you to the affected activity, transition,
connection, schema, or project setting. Mapping findings can open the activity's
**Input** tab directly. Studio expands collapsed parents and focuses the
affected mapping. For a child supplied through a whole-object mapping, Studio
opens the closest visible target.

Use **Find target field** in Input to search the destination tree by label or
schema path. Results include their parent rows so you can tell similarly named
fields apart. Use **Expand all** or **Collapse all** to browse the complete
tree. Clear search to return to that tree.

Validation reports missing required Input fields by path, including named JDBC
parameters and required fields in the selected DataCompose or task schema.
Configured values and valid whole-object mappings can supply these fields. An
optional object may be omitted. Once you map part of it, validation checks its
required children. The runtime checks the actual values returned by dynamic
expressions.

After editing, choose **Review Findings** from the ribbon or the **Run** menu
to recheck the same task or project with your search and severity filter still
applied. Use **Revalidate** to rerun the checks while the list is open.

## Execution and logs pane

Click **Run** or **Debug** to open **Execution / Debug** automatically in the lower pane, replacing the activity Configuration and Input tabs. The canvas remains visible above it. Run logs update while the task executes; debug logs update as you step or continue. Listener endpoints and generated outputs appear beside the logs. When several tasks run or debug together, the list shows the endpoints and event receivers of every task that is still running, with the task name and its status. **Show this task** selects that task's logs. A refresh of the browser does not stop them: when you open the project again, Studio shows the running tasks and endpoints, and **Stop** works as before.

Live activity values start fresh for each Run, Debug, and listener job. When a
Subtask is called again, its live output reflects the latest invocation. An
activity skipped by that invocation does not display its earlier value. **Stop**
clears the live input and output views. Execution History retains past paths
and timing information.

The pane stays open while Debug is paused or a receiver is listening. It closes when execution completes or is stopped, restoring the selected activity tab. It stays open after a failure, so the error remains in view, and after a Debug session that never paused. Its splitter resizes the lower pane; the expand and full-screen controls provide more space. To inspect retained logs after a session ends, choose **Window → Execution & Debug**.

Click an activity on the canvas to replace the execution pane with that activity's **Configuration** tab. Its **Input** and **Output** tabs remain available for inspecting the mappings and schemas. Debugging continues in its current running or paused state; activity selection does not stop or restart the session. The **Debug** tab beside the configuration tabs returns to the live logs in one click (it is named **Run** for a Run). The configuration tabs also stay above the logs, so you can go back to the selected activity the same way. The dot on the tab shows whether the job is running, paused, failed or finished. **Execution Logs** on the debug ribbon and **Window → Execution & Debug** do the same.

When running Studio in a browser from a source checkout, the runtime serves `frontend/dist`. After updating the source, run `npm.cmd run build` from the `frontend` directory, then reload Studio in the browser (Ctrl+Shift+R in Firefox). A build written to a separate test output directory does not update the browser-served Studio. Short Run tasks can finish and close the pane immediately; use **Window → Execution & Debug** to review their retained logs, or set a breakpoint before debugging to keep the session paused.

## Execution controls

- **Continue** runs until completion, an enabled breakpoint, a handled exception when pause-on-error is enabled, or a manual pause.
- Right-click an activity and choose **Before**, **After**, or **Both** under **Toggle breakpoint**. The left marker pauses before the activity runs. The right marker pauses after it returns. Choose **Both** to enable or clear the two rules together.
- **Ignore Breakpoints** continues for this command without checking breakpoints or logpoints. Pause-on-error still applies, and the command does not advance match counters.
- **Pause** waits for the in-flight activity to finish and stops at the next activity boundary. **Pausing…** shows that the request is pending.
- **Step In** opens a Call Sub Task frame. **Step Over** executes through the call until the caller is ready to continue. **Step Out** resumes until the caller is reached. Breakpoints and pause-on-error can interrupt a call.
- **Run to Selected** targets the selected activity in its task. **Go to Current Activity** opens the activity the debugger is about to execute or is executing.
- **Break on Next Event** pauses after a live starter receives one event and before the downstream path executes. Continue to finish processing the delivery and re-arm the listener. For HTTP, a caller may time out while the debug session is paused.
- **Stop** cancels the debug driver and listener, rolls back open transaction loops, and releases owned native processes.

Click **Run** or **Debug** on the ribbon, or press **F5** or **F6**, to open
**Execution Setup**. Select one or more Starter Tasks or Subtasks and choose an
environment. You can choose up to 50 eligible tasks in the current project,
including when all task tabs are closed. Scroll the task list to reach more
tasks. Use **Configure task** to set each
selected task's input before confirming the launch. All tasks in a batch use
the same launch environment. The workspace environment stays selected for
editing. The execution panel and saved-log controls use the launch
environment. **Readiness** reviews all selected tasks and their statically
referenced subtasks, shared connections, missing or empty environment
properties, and flow and mapping findings. Open a finding to edit it or open
a connection to run its connection test using the selected profile.

Studio starts selected tasks concurrently. Use **Execution task** near the
ribbon to see each task's status, logs, output, and Debug controls. Debug
commands apply to the displayed session. **Stop** ends the entire batch.
HTTP, REST and SOAP Starter Tasks may use the same connection. Studio then
opens the port once and sends each request to the task whose path and method
match, as an exported application does. Each task keeps its own Debug session,
and the canvas moves to the task that pauses on a request. Two tasks cannot
answer the same method and path, and one port cannot be used with two host names.
SAP program registrations must differ for each task in a batch.
Use each task's preview URL from the execution panel when listeners on
different ports have the same route path.

To test a Subtask by itself, select it in **Run**, or choose **Run → Test
Subtask**. The setup shows the Start activity's selected input structure
and offers four input sources. **Start fields** shows editable controls based on
the input structure, including booleans and JSON editors for repeated values.
**Paste or edit JSON** accepts a complete payload. **Load JSON file** previews
a local fixture, with **Edit as JSON** available for changes. **No input**
sends an empty object. Choose **Validate input** to check the selected source
without running the flow. For an XSD-backed Start activity, **Paste or edit XML**
and **Load XML file** accept an XML document. Studio shows the expected root
and validates its namespace, root, and schema before running. The Subtask
receives the validated document as a JSON object keyed by the selected root,
with repeating elements represented as arrays. You can also supply that
structure through the JSON options. **Run Subtask
test** validates again before the first activity. The execution panel stays open
with selectable output and logs. If Start has no input schema, leave the input empty to
execute the task with an empty object. The Subtask uses the selected
environment and its activities run with their configured connections.

In **Run** mode, live receivers take input from their senders and schedules
take input from the timer. For a one-shot entry, paste or load a JSON object.
**Debug** uses configured breakpoints and starts live receivers and schedules.
Choose **Debug with Input** in Execution Setup or the Run menu
to start a Starter Task or Subtask paused with a sample JSON object. The
paused launch leaves listeners unopened. Use the Activity Test Bench to
preview the starter, supply mock output, or explicitly test the real activity.
**Record thread paths** controls path detail for the session. Metrics are
collected in either setting.

## Thread paths and metrics

Open **Thread Paths** or **Debug Metrics** from the ribbon. After completion or Stop, open **Run → Debug Trace & Metrics** to review the latest session in the current project.

- Each received event or one-shot flow has a job number. The trace shows its workflow threads for the entry flow, parallel branches, partial joins, and called subtasks. Select a thread to see its parent and its recorded path. Debug steps parallel branches in order and inspects Call Sub Task inline, including calls configured to spawn in Run. Worker TID identifies the thread that recorded the step. Connector internals and their worker threads have separate instrumentation.
- The trace lists visits, elapsed offsets, taken transitions by ID, error paths, loop/retry redirects, forks through their child threads, joins, and subtask calls and returns. Older Events pages through retained entries. Click an activity to open its canvas and Configuration. The canvas highlights recent transitions taken in the current task.
- Metrics include completed, failed and stopped jobs, last and longest job times, completed jobs per active and elapsed second, activity visits per active second, and activity totals, averages, minimums and maximums. An activity visit records failures, mocks and received events separately. Rates count workflow jobs and visits. A job may process a batch of business records.
- Active time includes activity and scheduler time while the debugger is driving the workflow. It excludes time paused, idle between listener events, and spent in standalone tests. The elapsed window runs from the first job start to the last job finish, or to the current time while a job is active. It includes pauses and delivery gaps inside that window. Subtask body time is attributed to the child activities, and the call row measures setup.
- **Download report (JSON)** includes retained thread summaries, events, and aggregate metrics. It includes activity and transition metadata. The report excludes captured payloads, variables and connector configuration.

Trace data is kept in the runtime session. `MINA_DEBUG_TRACE_LIMIT` controls recent event capacity and defaults to 5,000. Up to 500 thread summaries and 1,000 per-activity counters are retained per session. The pane reports when older details expire. Session totals continue accumulating. Export a report before the session expires or the runtime restarts.

## Debug Tools

Open **Debug Tools** from the debug bar to use the following features:

- Right-click a canvas activity and choose **Before**, **After**, or **Both**. Rules belong to the activity in its task, including when two tasks share an activity name. **After** pauses on successful completion before the next transition. Continuing from that pause advances the flow without executing the activity again. For listeners, use **After** to inspect accepted data or **Break on Next Event** to pause before downstream processing.
- Open **Debug Breakpoints** before starting a session or **Breakpoints** in the Debug ribbon to configure the rules. Conditions use transition expressions such as `${last.amount} > 100`. **Every N matches** acts on each Nth condition match and shows the running count for the session. Changing a rule resets its count. **Log only** records a brief value from the optional log expression in the execution log while the flow continues. An After logpoint can read the activity output through `${last}`.
- Enable or disable pause-on-error. In Studio it pauses on handled error and retry paths and also on an error nothing catches: the session stops on the failing activity with reason `unhandled-exception` so you can inspect its variables, and the next Continue or Step fails the job as Run would. API clients get the unhandled stop only when they send `pause_on_unhandled: true`.
- Add watch expressions such as `${input.orderId}`, `${last.customer.id}`, or `${vars.retryCount}`.
- Inspect the current input, previous output, task variables, process context, call stack, loop iterations, and last exception.
- Evaluate an expression without modifying the running task. Write `${...}` templates, conditions, function calls, or a bare path such as `input.orderId` or `vars.total`. A path with an unknown root, or text that is not an expression, is reported as an error instead of being echoed back.
- While paused, change a value under `input.*`, `last.*`, or `vars.*`. JSON values are typed; other input is stored as text. Each declared Task Variable has an **Edit** button. A declared variable keeps its type and schema: a value of the wrong type is refused, and it cannot be removed.
- Set the Run-once timeout from 0.1 to 60 seconds in the Activity Test Bench. Preview and mock actions leave external connectors untouched.
- **Pause only on these error types or codes** limits pause-on-error to the listed fault types or codes, such as `HTTP_ERROR, TimeoutError`. Matching is case-insensitive. Leave it empty to pause on every error. **Add last error type** copies the type of the last exception. The list also applies to unhandled errors; an error that is not listed fails the job as in Run.

Breakpoints, logpoints, watches, pause-on-error and the error type list are kept per project in this Studio profile. They are restored when you reopen or switch to the project. Rules for deleted tasks or activities are dropped.

### Skip or move the next activity

While paused before an activity, **Skip Activity** passes the current payload through as that activity's output without executing it, and the flow takes the activity's normal success transitions. The execution log and trace mark the activity as skipped.

**Set Next Activity** makes the selected canvas activity the next one to execute in the paused task, without running anything in between. Select an activity in the same task and outside parallel branches, and in the same loop as the paused activity. Activities that were not executed leave no output, so expressions that read them see empty values. Use it to retry an activity after editing a variable, or to jump past a section you have already verified.

### Debug with mocks

In **Execution Setup** for **Debug**, open **Debug with mocks**, choose a **MYPYUnit suite** and optionally one **Case**. Debug then answers the mocked activities with the suite's outputs, faults and sequences instead of calling them, and the remaining activities run normally. Without a case, Studio uses the mocks of every case; when two cases mock the same activity, the first is used. **Block unmocked connector activities** stops the session with an error at any connector activity that has no mock, so nothing outside Studio is called. Control activities such as Start, Log, Mapper and Call Sub Task still run. The Debug status shows **Mocks · suite** and the log names each mocked activity. Breakpoints, stepping and evaluation work as in a normal session.

### Compare two runs

In **Execution History**, select a run and choose another run of the same project in **Compare with**. The comparison lists each activity with its outcome, invocation count and duration in both runs, plus the duration difference. **Only activities that differ** hides identical rows. Activity outputs are compared, with the changed JSON paths listed, when both runs were saved with **Save input in execution history**. Studio keeps up to 16 KB per activity and 512 KB per run; larger outputs are stored as a preview and compared by size only.

### Generated input cases

In the Debug ribbon, open **Input Cases** and choose a task in the Test Bench.
**Generate and check cases** uses a Start JSON Schema or XSD, or the JSON
request contract of an HTTP or REST starter. It checks representative inputs,
supported boundaries, and invalid inputs such as missing required fields or
wrong types. Tasks without an applicable schema show an unchecked fixture.
Timer fixtures include a synthetic schedule event.

Choose a case to inspect its payload and validation result. **Load in Test
Bench** copies it into the activity test input. When paused at a plain Start,
**Use as paused task input** loads a passing case into the task. For a
supported event entry in an activity-testing session, **Mock starter and
step** feeds the fixture into the downstream flow. These actions are
separate from schema checks. Continuing a real Debug flow uses its configured
activities and connections.

**Download cases** saves a JSON suite with expected acceptance or rejection.
Use **Check saved cases** in a later debug session to check the same payloads
against the selected task's current schema and spot changed results.

Environment properties and connector credentials are intentionally excluded from the live-variable editor.

## Continuous starters

An EMS/JMS, Kafka, Pub/Sub, SAP, timer, or file listener displays **ready · waiting for event** until an event arrives. Breakpoints, watches, and pause-on-error remain active for every event. When one event's job fails, the session logs "Event job failed; the listener is waiting for the next event" and keeps listening, as a deployed listener does; a failing HTTP request no longer ends an HTTP debug session. Stopping the session also stops the listener and prevents it from re-arming.

### Warnings and limits

- A breakpoint that cannot pause is reported once in the log when the session starts or the rules change: the activity no longer exists, or it sits inside a Parallel For Each, Scatter-Gather, First Successful or Async loop, which run as one step.
- A breakpoint in a sub task that the debugger cannot step into (a library task, a spawned call, or one the call policy runs as one step) is reported when the call runs.
- **Run to Selected** logs a warning when the job ends without reaching the selected activity.
- Run and Debug do not overlap: starting a Run stops the project's open debug session, and Debug refuses to start while a Run of the project is still executing.
- A paused or listening session with no Studio request for 30 minutes is stopped, which releases its transactions, locks and deliveries. Set `MINA_DEBUG_IDLE_TIMEOUT` (seconds, `0` to disable) to change this.
- Studio loads the outputs of a paused, listening or finished Run or Debug once, and again only after something changes. A job with a large payload does not slow down the events that follow it. While a job runs, and for sessions with watches or Shared Variables, the values are refreshed each time.

## Monitor Run and Debug logs

### Details of every step in Debug

Each step in the Debug log shows the data that it worked with. Select a line to open it, or use **Expand details** to open all of them. The search box also finds text in the details.

| Detail | Shown for |
| --- | --- |
| Event data | A request or message that started the job |
| Input | The mapped input values, or the payload that the activity received |
| Configuration | The settings as you entered them, with the name of the connection |
| Output | The result of the activity, Sub Task or job |
| Variables changed | The Task Variables that the step set |
| Error | The type, code, message and cause of a failure |

A `Transition` line (level DEBUG) names the path that was taken, its condition, and the paths that were not taken.

- Password properties and fields with names such as password, token, API key or Authorization show `••••••`.
- Long texts, lists and documents are shortened. The Output tab of the activity has the full value.
- The session keeps the details of its latest 200 steps. Older entries keep their message.
- Details are shown only in the open session. They are not written to the log files, and Run does not collect them.

### Use the monitor

Select **Execution Monitor** in the Studio ribbon to reopen the monitor during or after a run. Turn on **Keep open after execution** to inspect logs after a Run or Debug session completes, fails, or stops. During Debug, use the current activity button in the monitor to open its configuration.

Open **Runtime → Execution History** or use the history button in the Execution Monitor to reopen a past Run or Debug execution. History survives a runtime restart and is scoped to the project. It retains the latest 50 entries, each with up to 1,500 path events. A Debug session can contain several listener jobs. Select a job to see its path and thread IDs, or use **Open failed activity** to jump to the failure. Run paths show selected edges, loop redirects, and branch joins. Enable Debug trace capture to retain its transitions and thread paths.

Turn on **Save input in execution history** in **Execution Setup** to retain the submission for a later rerun. Inputs up to 256 KiB are kept in the local runtime data directory. Empty input is eligible automatically. Live listener payloads and runtime variable edits are excluded from replay. Choose **Review saved input** and confirm the rerun to use the same submission with the current task and original environment. A rerun can repeat external writes and sends.

When the Studio or Debug ribbon runs out of space, sections collapse into dropdowns. Select a section to see its commands, or widen the window to expand the sections that fit.

Open the execution panel to filter logs by severity or search messages and identifiers. Click a correlation ID to isolate that execution while a listener continues to receive events. Use **Open activity** on an entry with a matching task and activity to jump to its configuration.

Use **Run or Debug job** to isolate one execution in Logs, Problems, or Activity timings. The selector lists up to 100 recent executions represented in the available logs. Debug jobs include individual listener deliveries. Debug activity logs show their workflow thread when tracing is enabled, and the panel reports when older Debug log entries have rolled out of memory.

Switch **Execution view** to **Problems** to group errors and warnings by task, activity, and severity. Each group shows its entry count and latest message. Select **Show logs** to review all matching entries for that group or **Open activity** to inspect the configuration. The counts represent log entries, so messages written by a Log activity at Warning or Error level are included.

The panel initially shows the latest 200 matching entries. **Show older matches** reveals more entries from the available log buffer. Scroll back or turn off **Following latest** to inspect earlier entries. Open **Payload** on a row to view captured data. **Export metadata** downloads timing and identifiers for all matches as NDJSON, omitting log messages and payloads.

Switch **Execution view** to **Activity timings** to compare invocation and failure counts, average and longest duration, and total time for matching activity logs. Sort by longest invocation, total time, or failures. **Show logs** filters the monitor to that activity and **Open activity** takes you to its configuration. Call setup and event handoff are shown as separate timing groups when the runtime records them.

For a hosted HTTP or REST endpoint, **Download HTTP requests** creates a `.http` file with a request for each advertised method. Fill in path variables and any required query parameters, headers, authentication, and body in your HTTP client before sending.

Select **Load saved project logs** to inspect saved logs for the current execution environment. Use **Return to execution logs** to switch back to the latest Run or Debug output.

## Studio trace filters

In **Debug Trace & Metrics**, select a job or a workflow thread, then turn on
**Faults only** to find failed activity visits and error transitions. Older and
newer pages stay within this view. Download a filtered JSON report to save the
matching retained events. The metrics tab and report metrics summarize the
whole debug session.
