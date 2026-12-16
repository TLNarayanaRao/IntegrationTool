# MINA documentation site and PDF

Open **Help > MINA Documentation** in Studio, or visit `/help/index.html` on the same host and port as Studio. No separate documentation service is required. Installed desktop Studio uses its existing local runtime address; do not assume a fixed port.

The documentation includes a searchable, expandable index and deep links to individual topics and tabs. Use **Download PDF** for the complete offline manual, or **Print topic** for the selected topic, including all its tabs. Light and dark display modes are supported.

## Coverage and accuracy

Open the [Studio samples and flow walkthroughs](STUDIO_SAMPLE_PROJECTS.md) for a route through design, testing, execution and deployment. The [installed project catalog](../frontend/public/help/index.html#project-sample-catalog), [tool examples](../frontend/public/help/index.html#tool-sample-catalog) and [MYPYUnit examples](../frontend/public/help/index.html#mypyunit-sample-catalog) are built from the catalogs used by Studio. In the PDF, look for the same titles in the Samples chapter.

Activity Configuration, Input, Output, Advanced and Errors sections are generated from Studio's base contracts and documentation definitions. Tasks, groups, mapping, functions, shared connections, deployment, debugging, administration and security guides are included. Project-selected schemas, provider modes and JDBC parameters can change the fields shown in Studio: the reference does not substitute for those project-specific schemas. Provider prerequisites and production qualification still apply.

Select an activity on the orchestration canvas to open **Configuration**.
The heading uses the activity's built-in palette name, such as **Parse JSON**
or **HTTP Request**. **Display name** shows the name assigned to that activity
in the flow.

Only explicitly selected product source files and guides are read. The generator does not inspect project data, environment credentials or user payloads. Existing implementation limitations are documented, not claimed as implemented.

## Project Explorer and task canvas

Open a Studio menu with a click or the Down Arrow. Right-click an item in Project Explorer, a task tab, or the canvas for its commands. Menus stay in front and shift inside the window near an edge. If the full list exceeds the window height, scroll inside the menu or use the arrow keys, Home, and End to reach a command. Press Enter to activate the command or Escape to close the menu.

In **Samples → Projects**, open **Router–Main Integration Template**.
Select a starter to import an editable copy with that activity at the head of
Router, or select **Import as is** to keep Router callable from **Test Subtask**.
The imported Main and its child tasks stay intact. Configure the chosen transport
before running. The File Poller routes the file-event metadata. Add Read File when
you need file contents. The sample's JSON transports expect a JSON body. For SQS
and S3 notification queues set `router.queueUrl`. For PostgreSQL CDC set
`router.cdcChannel` and the runtime CDC connection setting. The sample chooser
closes after a successful import and keeps errors visible for retry.

In **Input → Functions**, double-click a built-in, XPath or project function to open its reference. You can also focus the function and press **F1**. Use **Close** or **Escape** to return to your mapping. Drag a function onto a target to use it.

- **Built-in functions** show the signature, named sample inputs with their data types, an example expression and its result. A question mark marks an optional argument. Time and UUID examples vary with each run.
- **XPath functions** show the selected version and argument count. For example, `substring('MINA', 2)` returns `"INA"` and `substring('MINA', 2, 2)` returns `"IN"`. When the example needs XML or project properties, the reference includes them. In the XPath expression builder, select a function and choose **Function help** or double-click its description.
- **Project functions** show the saved expression. Enter a JSON array of arguments in signature order and select **Evaluate example**. For example, a function defined as `upperCase(trim($value))` accepts `["  Ada  "]` and returns `"ADA"` in the result field.
- In **AI-assisted DataCompose → Executable function library**, click once to append a function to the selected rule. Double-click or press **F1** to inspect it without changing the pipeline.
- In an activity's **Documentation → Mapping function reference**, double-click a function description or select **View example**.

In an activity's **Input** tab, drag a complex field from **Data** onto a complex
target with a schema tree. Studio maps corresponding leaves throughout the subtree,
preserves existing rules, and creates loops for matching nested collections. The
mapping notice lists the fields that still need attention. Select a field in the
notice to find it in the target tree. When the dropped root itself repeats,
**For Each** and **SmartMap** build editable fields. **Copy-Of** copies the whole
collection. Changing a For Each source refreshes automatically generated bindings
while preserving manually edited mappings. Automatically mapped fields with missing
source values stay absent, including in Call Sub Task inputs and End outputs.

Inside **For Each** or **For Each Group**, type `.` or `current()` to map the
current item. Use `./quantity` or `current()/quantity` for one of its fields.
`position()` gives the one-based position in the current loop. In a nested
loop, `..`, `../id`, and `current()/../id` refer to the enclosing loop item.
In an outer loop with a source path such as `${input.order.lines}`, `..`
refers to the object that owns that collection.
You can select a nested collection with `./lines` or `current()/lines` and
drag fields from either the line or its enclosing order. Each mapping reads
the field from the active item at that level. Removing a loop with its **×**
button clears its mappings and keeps separate sibling occurrences.
Inside **For Each Group**, `current-group()` gives all items in the group,
`current-group()/quantity` gives their quantities, and
`current-group()[1]/quantity` gets the first item's quantity.
`current-grouping-key()` returns the group key. A nested loop can select
`current-group()` as its source. These expressions work in repeating Input
mappings and conditions across activities. The Input editor suggests them
within the relevant loop. A grouping key such as `./category` or `position()`
also works when For Each Group has no child mappings and returns its groups
as `key` and `items`.
For a repeating input with no child fields, use **Item value** under the
loop to map each output item. For example, `concat(position(), "-", .)`
prefixes each input string with its position. Leave **Item value** blank
to keep the existing copy or group behavior.
If a schema change adds child fields to an existing loop, **Item value**
stays editable. Clear it before mapping child fields in that loop.

Right-click a target loop in DataCompose or an activity's **Input** tab to use
**Sort**, **Add variable**, or **Add child**. **Sort** orders the items or groups
by an expression such as `./amount` or `current-grouping-key()`. Equal keys
keep their input order, missing keys sort last, and `position()` in the output
reflects the new order. **Add variable** evaluates named expressions for each
item or group, in the order shown. For example, define `label` as
`upper-case(./name)` and use `${vars.label}` in child mappings. **Add child**
maps a declared field or adds a named field to an open object. These actions
apply to visual mappings. A separate XSLT stylesheet can define its own sort
and variables.

Within a task's repeating group, `current-element()`, `current()`, and `.`
refer to the current item, and `position()` gives the one-based iteration.
If the current item is a sequence, `.[1]` returns its first value.
In nested task loops, `..` and `parent-item()` refer to the enclosing
iteration's item. For example, give the outer group an orders collection and
set the inner group's collection to `current-element()/lines/line` if that is
the repeating path in your schema. Inside the inner group,
`current-element()/sku` reads the line and `parent-item()/orderId` reads the
order. In the Input tab, open **Data → Iteration Context** to drag the current
or parent item into a mapping. The parent item is available in nested loops.
Batch size `1` visits every item individually. Larger batch sizes make
`current-element()` an array, including on the final partial batch.

Each pass starts with fresh activity outputs inside the
loop. Use Task Variables or accumulated output to carry values across passes.
An inner accumulator with the same name as an outer one is local to the inner
loop. The outer accumulator is restored when the inner loop exits.
`current-group()` and `current-grouping-key()` refer to a **For Each Group**
mapping and remain available to nested mappings inside it.

In Project Explorer, go to **Resources → Task Variables → Manage task variables**
and select the **Owning task**. The task toolbar and the Configuration pane for a
blank canvas also open this editor with the current task selected.
Studio uses a boxed code symbol for Task Variables, a timer for Job Shared
Variables, blocks for Application Shared Variables, and sliders for
environment Properties. The same symbols identify these values in the Input
mapping tree and the variable scopes in Debug. If a Shared Variable’s scope is
determined at runtime, the mapping tree shows the general Shared Variables symbol.
Each declaration has its own section with a full-width initial value editor.
**Add variable** stays in the footer and focuses the new variable's name.
Click **Add variable**, enter a name, select a **Data type**, and enter an
initial JSON value such as `"new"`, `0`, or `{"count": 0}`. The initial value
must match the selected type. **Any JSON value** also accepts `null`.
Optionally select a file from **Schemas**. JSON schemas and samples use JSON
values. XML and XSD use XML text, and an XSD with multiple document roots
lets you choose which root to validate. The selected schema validates the
initial value and each Assign update. Click **Save variables** and save the project.
For JSON-backed declarations, Studio exposes structure fields in Assign and
Get Task Variable, and under **Data → Task and Group Variables**.
Use **Use sample value** to fill the initial value from a JSON or XML sample.
Validate Task reports missing schema assets and variable activities that
still need a variable selected.

Each starter job and subtask call initializes its own values. Parallel
branches within a task start with separate copies of the values at the fork.
Branch-local changes end with the branch. Pass values through task inputs
and outputs when another task needs them.
Update the task's mappings before removing or renaming a variable they use.
When a loop accumulator has the same name as a task variable, the task value
is restored when the loop exits.
In **Assign** and **Get Task Variable**, choose the variable from the **Task
variable** dropdown in **Configuration**. The list shows declarations on the
current task. **Assign** rejects values of the wrong type before it changes the
variable. For example, an Integer accepts `7` and rejects `"7"` and `true`.
**Get Task Variable** returns the stored JSON value in its declared type.
Use **Assign** on the error path to update a declared Task Variable from a
fault. An activity's error output variable can store the fault separately.
**Number** accepts both integers and decimals. Existing bindings remain
available, and variables declared as **Any JSON value** retain flexible typing.
You can also read a variable
with `${vars.name}`. Declarations and assignments appear under
**Task and Group Variables** in Input tabs. In Debug, open **Variables**
to inspect the active task and thread under **Task Variables**. Use **Set Shared
Variable** and **Get Shared Variable** with the same name and scope when
another task needs the value. **Job** scope is shared with synchronous subtasks
and branches in the same job. A new listener event, Run, or spawned subtask
starts with empty Job scope. Each call starts with its own Task Variables,
activity outputs, and iteration focus. If parallel branches call the same task,
map downstream values from each **Call Sub Task** activity's output to select
the intended invocation. **Spawn** returns an acknowledgement while the
subtask runs independently. **Application** scope shares values across jobs
in a project, environment, and running runtime process. Stopping the application
or deleting the project clears those values. A restarted runtime or another
worker starts with its own values.
When Studio starts a new execution after an Application declaration changes,
the edited variable starts from its new declaration. Other Application
variables keep their assigned values. Executions already in progress keep
their original declaration and state.
In Debug, **Variables → Shared Variables** shows both scopes. The Activity
Test Bench uses an isolated copy of the two scopes.
To declare a reusable value, open **Resources → Shared Variables → Manage
shared variables**. Choose **Application** or **Job**, then select **Constant
(no schema)** or a project JSON, XML, or XSD asset. For an XSD, choose the
document root. Enter the initial value as JSON, or as XML text for XML and XSD
assets. **Use sample value** fills the initial value from a sample asset.
Scroll through the declarations while keeping **Cancel** and **Save variables**
in the footer.
Keep any XSD imports and includes in the workspace. Both Python archives
carry the offline schema dependencies used by Task and Shared Variables.
JSON Schema references can use a relative project path or an ID declared
by another schema in the project. Validation resolves these references
locally in Studio, Run, Debug, and both Python archives.
Choose the declaration in the **Shared variable resource** dropdown on Set
and Get Shared Variable. The declaration determines the scope for all linked
activities. Edit the scope in Resources to change those activities together.
The initial value applies when the scope has no assigned value. Set validates
the new value before storing it. Names can be reused across the two scopes.
Get Shared Variable returns the value in **Output**. Existing name-and-scope
bindings still execute, including flows that resolve a name at runtime.
Studio checks legacy literal bindings before removing a declaration. Saving
Shared Variables links matching literal bindings to the resource ID so those
activities follow later changes to the resource.
Get Task Variable also accepts an
optional default in its Input tab. Variable values and defaults can be
strings, numbers, booleans, arrays, objects, or null.
Use **Local variables** on a Scope group to initialize values when the group
starts. A local variable with the same name as a task variable takes
precedence inside that scope. Assign and Get Task Variable show the variable
available at the activity. The prior value is restored on exit. Fault details
are available through `${context.error}`. If you declare a Task Variable
named `error`, `${vars.error}` still refers to that variable. Both
Python archives support local variables. Export scopes with fault handlers
using the engine-backed format.

In Studio **Samples**, open **Shared and Task Variables** and select both
**Run-North-Job** and **Run-South-Job** in Run or Debug. The two timers fire once
in **local** with built-in inputs. Each job calls **Inspect-Batches** twice in
parallel. Check each job's End output for the caller's Job code, the other
job's Application status, and the positions of lines inside their batches.

XSD task interfaces use the selected root and resolve project imports and includes
relative to the schema file. Studio shows the namespace beside same-named XML
fields when it needs to distinguish them. A repeating element stays a collection
when only one item is present. For a choice that accepts one alternative at a
time, automatic mapping fills multiple alternatives only when the source schema
also makes them mutually exclusive. Otherwise, Studio lists the competing fields
so you can choose an alternative or add conditions.

Repeating XSD choices preserve the original sequence of different child elements.
Studio adds an **XML child order** binding when you drag a matching complex
structure. **Call Sub Task**, **End**, and visual DataCompose mappings carry this
binding with the mapped values. Structured XML includes the sequence as an
optional `#xmlOrder` array of child names. Native JSON Parse and Render carry the
array as data. Render XML uses it to place the current mapped values in their
original order, including when the child names were mapped to a different case or
namespace. For an existing field-by-field mapping, drop the complex element again
to add the order binding while keeping the existing field bindings. Preserving this sequence requires visual mapping execution.

Use **Import** on the Project ribbon to open a project file. Use **Open** and choose **Structured project folder** to open a folder in desktop Studio. **Save** writes back to the opened project file or folder. For a workspace-only project, Save updates the Studio workspace. **Export** creates a separate copy and keeps the existing Save destination. Deployment archives imported for editing are saved in the workspace.

Click or drag an item from the Activity Palette to add it to the open task. Click an activity’s **+** handle to add and connect its successor, or drag the handle to position the successor on the canvas. To connect two existing activities, click the arrow handle and then the target activity, or drag the arrow handle to the target. Press **Escape** to cancel. In the Input editor, open **Functions → New** to enter the function name, parameters, and expression in one dialog.

New projects start with a Sub Task containing Start and End. Use a Starter Task when an external event, such as HTTP, a timer, or a message, starts the workflow. Use **Call Sub Task** to invoke reusable logic. Starter and Sub Task icons distinguish the two in Project Explorer.

Subtasks and **Call Sub Task** use the same process-network-and-bent-arrow symbol in Project Explorer, task tabs, creation menus, the activity picker, and the canvas. Starter tasks use the process network with a play symbol.

The canvas, activity palette, and activity picker share one activity icon catalog. Shared connections use the same protocol or vendor artwork in Project Explorer and connection creation menus. Imported legacy DataCompose activities retain the DataCompose symbol; an unrecognized activity uses a neutral process symbol instead of a Start or End icon.

Tasks, shared connections, and schemas belong to packages. Right-click their category or an existing package and choose **New Package** to create a top-level or nested folder. Choose the package when creating an item. **Default** is available for each category. Right-click an existing item and choose **Move to Package** to organize it without changing its references. Studio replaces spaces with hyphens in object names.

To rename a package, right-click the folder under **Tasks**, **Resources → Connections**, or **Schemas** and choose **Rename Package**. Its nested folders and items move with it, keeping task, connection, and schema references intact. Under **Packaging**, right-click the deployment artifact and choose **Rename Package** to update its name for future exports while keeping its version and settings. Save the project to keep these changes.

Task, connection, and schema names must be unique within the same package. Studio ignores case and treats spaces as hyphens when checking a name. You can reuse a name in a different package. For dynamic **Call Sub Task** routing, use the task ID or the qualified name (for example, `Orders/Validate`) if more than one subtask has the same name. **Validate Project** reports conflicts already present in older projects.

Package contents appear below their folder. If a name is shortened in a narrow Project Explorer, hover over it to see the full name or drag the pane divider to widen it.

Before changing an activity's output, right-click it on the canvas and choose
**Find Output References**. You can also use **Find References** on the activity
in **Project Search**. Select a result to open the consuming Input field,
activity configuration, group, or transition condition. The search covers
explicit references within the task. To follow implicit values such as
`${last}`, inspect the execution path in Debug.

Open a JSON or XML file under **Schemas** to see a syntax-highlighted **Preview**. Use the arrows beside nested objects, arrays, or XML elements to expand and collapse them. **Expand all** shows the complete formatted document. Use **Source** to edit or copy the original file.

When you first add a protocol activity or shared connection, Studio adds the relevant missing environment properties. Connection setup also offers those properties for binding. Review the generated defaults in the active environment before running the task.

Use **Magnify orchestrator** on the canvas and hover to see a 2× preview. Press Escape to turn it off. Select a transition to set its **Line color** or choose **Reset color** to restore the default. Close task tabs individually or use **Close All** to clear the canvas.

**Developer tools**

Find these utilities under **Tools** next to **Run** on the menu bar or in the ribbon's **Tools** section.

Open the **Tools** menu next to **Run**. Commands are listed alphabetically.

- **Query String Builder** encodes names and values for a URL query. Add one row per parameter. Repeated names stay in order and empty values are preserved. Use percent-encoded spaces or form-style plus signs.
- **Checksum** calculates SHA-256, SHA-384, or SHA-512 locally for UTF-8 text or a file up to 16 MiB. Paste an expected hexadecimal checksum to check for a match. The browser needs a localhost or HTTPS Studio address.
- **UUID Generator** creates up to 100 random version 4 UUIDs at a time. Copy the results one per line for fixtures and correlation IDs.

- **XML Editor**, **JSON Editor**, **Compare Files**, and **Large File Viewer** open in the same file workspace. Large File Viewer handles logs, text, and binary files in bounded windows. [File utilities guide](FILE_UTILITIES.md)
- **URL Inspector** shows the origin, path, raw query and fragment of an HTTP or HTTPS URL. It decodes query parameters in order and keeps duplicate names. Inspection runs locally.
- **CSV Preview** accepts pasted text or a UTF-8 file up to 2 MiB. Choose comma, semicolon, or tab and preview the first 100 records with source line numbers. Quoted delimiters and multiline values stay inside their fields.

- **Schedule Lab** previews a five-field Timer cron expression. Enter an optional UTC starting time and choose how many triggers to show. Schedule Lab, Run, Debug, and both Python archive formats validate the same cron syntax and calculate triggers in UTC. The display time zone is a second view of those same instants, useful when checking daylight-saving changes. Export the result as JSON to share the expression and timestamps.
- **Payload Budget** measures a pasted UTF-8 payload or an on-disk file. Enter the destination's byte limit and any envelope or header overhead. The tool shows the raw and padded Base64 totals, remaining space, and the maximum raw payload for each encoding. It measures files from their byte size and runs locally in Studio.
- **Payload Masking** prepares a JSON test fixture or incident sample for sharing. Paste JSON or load a UTF-8 file. Enter one case-sensitive field path per line, such as `/customer/email` or `/orders/*/shipTo/phone`, and a replacement JSON value. Use `*` for each child, `~1` for `/`, `~0` for `~`, and `~2` for a literal `*` in a key. Preview the match count and unmatched paths, review the output, then copy or download the masked JSON. The tool uses the paths you enter and preserves the formatting and numeric precision of untouched values. Payloads stay in the dialog and processing runs locally.
- **Event Fixture Lab** creates a CloudEvents 1.0 sample with JSON data. Structured HTTP mode puts metadata and data in one JSON envelope. Binary HTTP mode places metadata in `ce-*` headers and uses the JSON data as the body. Export the JSON envelope or an `.http` file, then replace the example endpoint with your test listener in your HTTP client. Keep the same source and event ID to test duplicate delivery. Generate a new ID to test a distinct event. The lab creates files locally. [CloudEvents HTTP binding](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/bindings/http-protocol-binding.md)
- **Encoding Lab** converts UTF-8 text, Base64, Base64URL, and hex locally. It reports the byte count and gives you copyable output. Use hex or Base64 for binary data that cannot be decoded as UTF-8.
- **Retry Planner** estimates the time a sequence of attempts could take if all reach their timeout. Set the retry count after the first attempt, the per-attempt timeout, and the fixed or exponential delay with a cap. An optional deadline shows the time left or the amount by which the plan exceeds it. The planner calculates a timeline without applying settings to the project.
- **Timestamp Converter** converts between ISO timestamps with explicit offsets, Unix seconds, and Unix milliseconds. Results include UTC and a time zone of your choice. Select the epoch unit explicitly and use up to three fractional digits for seconds.
- **JSON Lines Validator** checks pasted records or a UTF-8 `.jsonl` or `.ndjson` file up to 2 MiB. It reports invalid records by line number, can ignore blank lines or require JSON objects, and can export just the valid lines. Export preserves record order and the original JSON values, including large numbers.
- **JSON Pointer Inspector** extracts a value from pasted JSON up to 2 MiB. Use a pointer such as `/orders/0/id`, or leave it blank to select the root. Escape slashes in keys with `~1` and tildes with `~0`. The tool returns the original JSON text for the selected value, preserving large numbers and formatting.
- **Line Ending Converter** counts CRLF, LF, and CR line endings in pasted text or a UTF-8 file up to 2 MiB and downloads a copy with LF or CRLF endings. Load the file directly to count its original endings. Conversion preserves the UTF-8 BOM and whether the input ends with a newline.
- **TCP Port Check** opens one TCP connection to a hostname or IPv4/IPv6 address and port from the local Studio runtime. It reports whether the connection succeeded, was refused, timed out, or failed during hostname resolution or connection setup. Enter a timeout from 1 to 10 seconds. This is the port-reachability check you would use `nc -z` for. It sends no application data and checks connectivity from the machine running Studio.

Open **Samples → Tools** for examples of all 21 tools. Select **Try Example** to open the tool with sample input or files loaded. Expand an example to see the expected result and download its sample files where available.
- **Password Encryption** encrypts or decrypts Password properties with the current Studio runtime key. In **Properties**, choose the **password** data type, enter the value, select **Apply**, and save the project. Studio saves an encrypted `mina-password:v1:` value to workspace files, saved project folders, JSON and `.mpackage` exports. To reveal it, copy the full encrypted value from the file or Properties editor, then choose **Tools → Password Encryption → Decrypt**. You can also encrypt a value in the tool and paste the result into a Password property. Legacy plaintext Password properties are rewritten on the next save.

To protect a connector credential through this workflow, bind the connector field to a Password property with `${properties.yourKey}`. Run and Debug resolve the property using the Studio key. Deployment packages keep their existing secret injection workflow. Keep the Studio key separate from project files and backups. A different workspace needs the original key to read these values. [Studio key configuration](ENVIRONMENT_VARIABLES.md)

For branching, select a transition, choose **Success with condition**, then
select **Edit condition**. Browse **Data**, **Functions**, and **Constants**
as in an activity’s Input tab. Drag an operand into the expression, or
select it and choose **Insert selected**. The source activity’s output is
`${last}`. Earlier outputs, environment properties, and applicable group
variables are also available. Double-click a function for its help.

Select **Evaluate condition** with a JSON sample context to check the rule.
Use `last` for source output, `input` for task input, and `activities` for
earlier records keyed by activity ID, each with an `output` member. Select
**Apply condition** to save the edit to the transition, or **Cancel** to
discard it.

Use the **Theme** selector to change how Studio looks and feels. **Compact Workbench** uses a shorter ribbon and denser explorer rows. **Blueprint Board** uses a drafting grid and framed canvas activities. **Reading Room** uses larger labels, wider spacing, and a paper-like canvas. Existing themes are still available, and Studio remembers your choice.

Under **Dynamic themes**, choose **Autumn Leaves**, **Winter Snowfall**,
**Firefly Night**, **Spring Petals**, **Gentle Rain**, **Rising Bubbles**,
**Northern Lights**, **Meteor Shower**, **Ocean Tides**, or **Lantern Glow**
to animate one continuous backdrop across Home, the ribbon, Project Explorer,
the task canvas, editor panels, and dialogs. **Autumn Leaves** pairs natural
foliage with silver-grey glass. **Winter Snowfall** uses icy blue-grey glass,
while **Gentle Rain** uses slate-grey glass under a cloudy sky. **Autumn Glass**
and **Snowy Morning** provide still versions of the autumn and winter scenes.
Select **Morning Sun** under **Other themes** for pearl-grey glass with static sunlight and rays. This theme is available when animated themes are disabled.
Select **Night Moon** in the same list for dark glossy panels and a still white moon glow. It is also available when animated themes are disabled.
The activity **Documentation** tab uses the same glossy palette. Contract details wrap below the field name in narrow editor panels.
Use **Theme motion** to pause an active theme. Use **Animated themes** beside the selector, or
**View → Disable animated themes**, to hide the animated choices and switch an
active animated theme to Midnight Studio. Re-enable the options from the same
control. Studio saves these preferences for the user and respects the system's
reduced-motion setting.

The bottom-right **Runtime status** shows startup stages, current Studio operations, and the activities running in the active project. Click it for the designer and runtime details, including parallel activities and the latest detected slow UI operation on supported browsers. Startup progress counts completed stages; an animated bar means the operation has no reliable percentage. The Windows startup screen also shows the current stage before the designer is ready.

The footer and details use the same live runtime health check. If an older runtime does not provide activity-progress details, Studio reports that limitation separately. It does not mark a healthy runtime as unavailable.

The welcome screen shows packets moving along the integration routes. Use the **Live MINA** controls below the diagram to pause or play the route animation. Until you choose a setting, the packets follow the Windows or browser reduced-motion preference. Studio remembers your choice. Morning Sun and Night Moon use a still diagram.

## Transform payload bytes inside a flow

Use an activity’s **Input** tab to map runtime values. Open **Input defaults and
setup** in the same tab to edit saved values such as a listener route, SQL
statement, or file path. Saved listener settings are available at startup.
**Configuration** shows the activity name, resource selectors and operation
choices. **Get Shared Variable** has no editable inputs. Use its Configuration
tab to choose the resource or rename the activity.

Open the **Data** activity palette to use these activities between a mapping and
a connector.

- **Compress Payload** accepts text or Base64 bytes and produces GZIP or Zlib
  bytes. Map a rendered document as text or pass an upstream binary field as
  Base64. Map the result's `binaryContent` to the destination's binary input.
- **Decompress Payload** reads GZIP or Zlib bytes from a Base64 input. Select
  **Text** if the next step needs decoded text for parsing. The binary result is
  available as `binaryContent` in either mode. GZIP supports concatenated
  members. Invalid, truncated or over-limit streams raise a payload codec fault.
- **Transcode Text** decodes Base64 bytes using the source encoding and encodes
  the text using the target encoding. It returns the decoded `text` and the
  re-encoded `binaryContent`. Use UTF-8, UTF-16LE, UTF-16BE, ISO-8859-1,
  Windows-1252 or EBCDIC CP037. Unrepresentable characters raise a fault so the
  flow can route the original message for review.
- **Pack ZIP Archive** maps repeating file names and either UTF-8 text or
  Base64 content. **Unpack ZIP Archive** reads Base64 archive bytes and returns
  repeating file records with their relative paths, sizes and Base64 content.
  It checks the archive’s paths and declared expanded size before reading files.

Each activity reports the input and output byte counts before Base64
serialization. The default input and output limit is 16 MiB each, adjustable
on **Input** up to 64 MiB. Decompression enforces its output limit while
expanding the stream. For HTTP integrations, set any required **Content-Encoding**
header in the HTTP activity.

## Resume incremental imports with watermarks

Open **Explore sample projects → Incremental Import with Watermarks**, then run
**Import-Next-Page**. The sample takes two orders at a time from a five-order
fixture and writes each page as JSON. With empty input it stores the database
and page files in `~/.mina-samples/watermark-import`. Use **sampleDirectory**
in the task input to choose a fresh writable directory and keep using that
same directory after a restart.

1. Run the task with `{}`. On a fresh store, it writes orders 1 and 2 and
   returns `status: "saved"`, `watermark: 2`, and `version: 1`.
2. Restart the runtime or archive process. Run with
   `{"simulateConflict":true}` and the same store. The flow resumes at offset
   2, writes orders 3 and 4, then simulates a competing save. The original save
   returns a conflict with the winning offset 4 and version 2.
3. Run again with `{}`. It reads the winning offset, writes order 5, and
   advances to offset 5. Subsequent runs return `status: "up-to-date"`
   without writing another page or advancing the version.

The sample uses a deterministic filename per page. If a page is retried, it
replaces the same sample output file. With your own sink, choose an equivalent
idempotency strategy before advancing the watermark.

Use **Read Watermark** and **Save Watermark** in the **General** activity
palette to keep a processing position between executions. Use a stable
namespace for the integration and a key for each source feed or partition.
Both activities must use the same database, namespace and key.

1. **Read Watermark** returns the saved cursor, timestamp, offset or JSON
   value. When a key is new, it returns `found: false` and `version: 0`.
   Use your source's initial position for the first run.
2. Fetch data after that position and complete the downstream writes.
3. **Save Watermark** takes the new position and the version returned by
   Read Watermark. Save advances the version by one. If another execution
   saved a newer version first, the activity returns `saved: false` and the
   current position and version. Use a conditional transition to handle the
   conflict. To try again, read the source again from the returned position.

The store uses a local SQLite file and retains its state across runtime
restarts and archive executions. Back the file with a persistent local volume
for deployed flows. Each value can contain up to 16 KiB of JSON. Store position
metadata and keep credentials in your secret configuration. Version checking
protects the saved position. Downstream operations still need idempotency if
executions can overlap or stop after writing and before saving the watermark.
[Watermark store configuration](ENVIRONMENT_VARIABLES.md)

## Run the Group Operations sample

Open **Samples → Group Operations**. Under **Tasks → Group-Examples**, select
any of the 15 subtasks and choose **Run** or **Debug**. Each task supplies its
own XML and validates it against **Orders.xsd**, which repeats both orders and
order lines. The JDBC Transaction task uses an in-memory SQLite connection
and creates its own table.

**For-Each** visits each order and its lines in nested loops. **Iterate**
processes batches of two orders. **Parallel-For-Each** returns results in
input order. **While-True** and **Repeat-Until-True** each make three passes.
While True checks the upcoming one-based position before entering each pass.
Repeat Until True checks the completed pass. **Repeat-on-Error** deliberately
fails on the first attempt and succeeds on the second. In Debug, use
**Continue** to let the configured retry handle the sample fault.
**Background-Scope** passes the original orders to End while its enclosed
activity runs independently.

Select a group’s gear icon and choose **Show data and functions** to inspect
task input, variables from enclosing groups, the current loop variables,
and earlier activity outputs. Use one-based bracket indexes to select a
specific item, for example `${Parse-Orders.orders.order[1].id}`.

These examples are subtasks so each can be tested independently. To deploy
one, call it from a Starter Task in your project. Use the engine-backed Python
archive for the routing examples. Direct Python supports sequential groups
with supported wiring.

## JDBC query and writes

Use `:name` parameters for Query, Update, and Insert, and map each value under **Input → parameters**. To execute multiple records together, enable **Batch update** and map **records**. An empty list writes zero rows. For **Insert if record does not exist**, map an INSERT statement to **InsertStatement** and provide the parameters used by both statements. MINA runs the INSERT only when the UPDATE affects zero rows. If you need an atomic upsert across concurrent executions, use your database's native upsert statement.

To page through a query, enable **Process result in subsets** and use a stable `ORDER BY`. Start with **Row offset** zero. Pass the previous result's **nextRowOffset** to the next call and stop when **lastSubset** is true. **Maximum rows** caps the total rows across those pages. Each call re-executes the query.

### PostgreSQL samples

1. Run [postgresql-setup.sql](/samples/postgresql-setup.sql) in a disposable PostgreSQL database. It creates `mina_demo.orders` and the `mina_demo.order_total` procedure.
2. In Studio **Samples**, open **PostgreSQL CRUD** or **PostgreSQL Procedure and Paging**. Set the JDBC URL, username, and password in the local environment. Use **Debug** to run the example Sub Task or run it by task ID in an exported Python archive.
3. CRUD upserts a demo row, updates it with a version guard, queries the JSONB field, and deletes that row. The other sample reads the first page and calls the procedure with an INOUT numeric argument.

PostgreSQL accepts libpq connection strings and JDBC-style PostgreSQL URLs. Configure **PostgreSQL TLS mode** and a trusted root certificate for verified TLS. A configured **Schema** becomes the search path. Use named `:parameter` bindings to avoid ambiguity with PostgreSQL's JSONB question-mark operator. Declare JSON or JSONB, ISO date/time, and decimal types for driver adaptation. To retain exact decimal digits from a mapped value, provide it as a string. Use JDBC Query with `SELECT` for PostgreSQL functions and Call Procedure for `CALL` operations. PostgreSQL statement timeout applies when configured on the activity.

## Updating the guide

Install Python 3.9 or newer with `venv` and pip available. From the repository root:

```powershell
cd frontend
npm.cmd ci
npm.cmd run docs:build
npm.cmd run docs:check
node --test scripts/documentation.test.mjs
```

On Linux or macOS, use `npm` in place of `npm.cmd`. The first `docs:build` creates
`backend/build/docs-venv` and installs `scripts/documentation-requirements.txt`
using the configured pip package index or cache. Later builds reuse that
environment. Set `MINA_DOCS_PYTHON` only to use a different interpreter with
the documentation dependencies already installed. `docs:check` verifies the
generated files without starting Python.

`npm run build` checks that the generated documentation matches the selected source files. After changing those sources, regenerate the guide. The site and PDF are copied from `frontend/public/help` to `frontend/dist/help` by Vite and included in the normal Studio distribution. Rebuild the frontend and installer to deliver updated documentation to installed machines. Keep the whole help directory together when copying it for offline use; opening `index.html` directly also works without a server.

The guide is local to the Studio host. Making it reachable on a shared enterprise URL requires publishing these static assets through your approved web server and access controls; this change does not create a public internet endpoint.
## AI Build

To start a new project from the welcome screen, select **AI Build or Jira Story**.
In the **AI Build** tab, enter a project name. Choose **Integration requirements**
to generate and review a design, or choose **MINA template** to open an editable
copy of the Router–Main Integration Template. Choose a **Router starter** to
create Router as a Starter Task, or choose **Import as is** to keep it as a
callable Subtask. Select **Create project** and save the draft from Studio.
In the **Jira** tab, paste a story or read a Jira Cloud
issue, then choose **Continue to AI Build**. The same builder opens with the
story and issue title filled in. The design records the Jira issue key when
available. File roles, root elements, mapping worksheets, and sample tests are
available for both sources.

Open **AI → AI Build** in Studio. Include the trigger, route or input, the
activities in execution order, and the required response. For example,
“Host POST /orders using a REST receiver, parse JSON, log, catch errors,
and send response with status 201.”

Local blueprint mode recognizes common activity names and generates editable
flows. It maps a listener’s request body into the first parser and adds an
HTTP Send Response terminal. Runtime model configuration enables model-assisted
designs for broader requirements. Keep credentials out of prompts. Review
the generated project JSON and the findings for missing connection settings,
SQL, schemas, or mappings before running the draft.

**Add Tasks** is the default. Select the destination task package and generate
a preview. The draft adds tasks, connections, and schemas to the open project.
If a generated task name or ID conflicts, Studio assigns a distinct identity
and updates calls between generated tasks. Review the generated tasks and
validation findings before applying.

**Replace Task** rebuilds the current task as the Router entry while retaining its identity and
package. It adds Main and the five supporting stages. **Replace Project** rebuilds the open project design. Apply updates
Studio. Save and Run are separate actions. If a model-assisted design fails
structural validation, including placement into the generated stages, MINA
requests one corrected design before showing a generation error.

Generated project calls use fixed targets. MINA resolves subtask names to their
generated IDs and checks for missing, ambiguous, or cyclic calls before preview.
A named mapping worksheet must contain at least one field mapping.

Use **Review or Extend Flow** in AI Build to compare requirements with an
existing task or preview an insertion on a selected success transition.
Jira's review and extension use the same checks. The local review compares
activity types. It cannot verify that the existing settings or mappings meet
the acceptance criteria.

### Generated integration stages

AI Build **Add Tasks** and **Replace Project**, and Jira Story **New project**, create
**Router**, **Main**, and five stage subtasks. Router owns the listener or Start,
parses the request, calls Main, and handles confirmation or the response at the
transport boundary. Main calls **Filters → Validation → Enrichment →
Transformation → Publication**. Each stage receives the original parsed request.
With source and target schemas attached, **Start → Configuration → Payload
schema** shows the linked project schema and the fields exposed to mappings.
Main, Filters, Validation, Enrichment, and Transformation receive the source
structure. Publication receives the transformed target structure as its
working value. XML fields, attributes, and repeating elements remain
structured across task calls. For an XSD target, Publication renders XML
before a generated publisher sends it or Router returns it in an HTTP
response. JSON publishers receive the mapped JSON value directly.

Describe the trigger and destination in plain English. For example, “Listen
on Amazon SQS and publish to Amazon S3,” “Watch for incoming files and upload
to SFTP,” or “Receive the data from a Kafka topic and send the data to a
GCP Pub/Sub topic.” This last request creates a Kafka starter in Router
and a Pub/Sub publisher in Publication. Add `Source topic: orders.in` and
`Target topic: orders-out` to set the topic names. AI Build uses the
Studio activity palette to choose the starter and publication activities.
Name an exact activity when a connector has several variants, such as
**EMS Topic Subscriber** or **RFC BAPI Listener**. To state the roles directly,
use `Source transport: ...` and `Target transport: ...`.

Router owns the receiving activity. Publication receives the Transformation
return value and binds it to the outbound payload when the connector has a
document input. Review **Activity eligibility and setup** for missing connection settings,
paths, endpoints, or connector-specific inputs. For a Scheduler, supply
`First run: 2030-01-15T09:00:00-07:00` or a quoted five-field
`Cron expression: "0 9 * * 1-5"`. You can also describe a repeat interval,
such as “Run every 5 minutes.”

If the requested starter or publisher is unavailable, the preview lists the
protocol under **Activity eligibility and setup**. Router remains a starter task with a
**Configure-Source-Transport** placeholder, or Publication contains a
**Configure-Target-Transport** placeholder. Add an event activity to Router
to replace its placeholder. Use the target placeholder’s add-activity control
to replace it in Publication, then map the transformed input. Studio can save
the design while these placeholders remain. Run, Debug, and deployment export
require the placeholders in the selected flow to be resolved.

Open **Input** on Call Main or any stage call to see the request bindings.
Open each subtask's **Start → Input** to see the task input tree and its
**Payload** binding. Child fields marked **Mapped through** are carried by
the enclosing object mapping. Publication's Start emits the transformed value.
Its **Initial task input** still includes the original parsed request.

When the source message is JSON and the selected contract is an XSD, specify
**Parse JSON** or `Source format: JSON` in the requirement. Router parses the
JSON once against that XSD. Transformation End shows the return mapping.
In **DataCompose → Map & Test**, paste the original XML or JSON, including
root arrays, to test the generated rules without starting the transport.
AI Build and Jira Build use DataCompose for generated visual mappings.
For an XSD target, DataCompose can render and validate XML directly from the
visual mappings. Use **Render XML from target XSD** in its transformation policies.
For an XML flow generated from an XSD, Map & Test also accepts a matching
JSON object with or without the XSD root wrapper. It validates and prepares
the sample before running the formulas. **Copy errors** copies the error
summary and the reported field diagnostics.

Under **Saved transformation tests**, select **Use current input and generated output** after a successful run. This captures the pair for review. Give the case a unique name and select **Save case**. Saving under an existing case name updates it. Keep sensitive production data out of saved fixtures. **Run case** checks one example, **Run saved suite** checks all examples, and **Rerun failed cases** checks the failures from the last run. The report shows how many cases ran. Rerun the complete suite before deployment.

Expected output accepts JSON or XML. JSON checks distinguish missing values from null, preserve integer identifiers and show the first 100 differences. XML checks compare element and attribute namespaces, child order, values and repeated elements. Prefix spelling and indentation between elements can differ. An XML mismatch reports the first differing path. Exported Python projects can run these saved checks with `python run_tests.py` from the extracted project directory.

Use `indexBy(${last.orders}, "id")` to create an object keyed by order ID. It rejects missing and duplicate keys. Supply `"first"` or `"last"` as the third argument to choose which duplicate to keep. Integer keys become strings. Use `sumBy(${last.orders}, "cost.amount")` to total a numeric field. It skips missing and null amounts and reports the record number for invalid values. Text numbers require an explicit conversion first.
AI Build uses the selected contract to discover nested fields and repeats.
XSD attributes use `@name` and simple content uses `#text`. XML and JSON
samples for an XSD-generated mapping use the same field names for these
values. Generated rules preserve null values for required nillable XML
elements and serialize them as `xsi:nil`. For JSON Schema, the mapper uses local JSON Pointer references and
exposes fields from `allOf`, `anyOf`, and `oneOf` in the field tree. The
declared schema still validates the complete document. Root arrays and
primitive JSON documents appear under `value` for mapping and retain their
original shape at the task boundary.

The planner supports up to 5,000 mapping rules per design and bounds schema
analysis to 64 levels. Recursive definitions are shown to their recursive
reference boundary. Split a contract into smaller mapping stages when a
shape exceeds those bounds.
When a request names a transformation without mapping
rules or contracts, the local builder supplies an editable pass-through rule.

Router sets the transaction ID in **Call Main → Input**. Add
`Transaction ID: transactionId` to select an input field, or let AI Build use a
recognized transaction ID from the source contract. A missing ID gets a UUID.
Add `Business keys: orderId, customerId` to log selected request fields with that ID.
The bundled JSON template includes a **Confirm Message** step. Its Start-based
test can finish without an acknowledgement handle.

**Enrichment** contains requested database and API lookups. Use `Enrichment URL:`
for an HTTP lookup in local blueprint mode, with optional `Enrichment Method:`.
Lookup data is available to later stages alongside the request. Without a lookup,
the subtask contains Start and End. **Transformation** compiles the workbook field
mapping. **Publication** runs the selected target connector. HTTP replies and queue
acknowledgements run on the entry task that owns the transport.

Use optional **Filters** and **Validations** worksheets with a **Condition** column
and an optional **Message** column. Use `${request.status} = "CANCELLED"` to filter
an order and `${request.amount} <= 0` to reject an invalid order. Conditions can
use `${request.field}` and `${enrichment.field}`, comparisons, and `and`, `or`,
and `not`. The first matching row logs its reason and transaction ID, then ends
the request before Transformation and Publication. HTTP flows return 204 for a
filtered request and 422 for a failed validation. A rules-only workbook can be
attached without contracts if the flow already parses the request fields it needs.
When a rule reads the body from a listener or connector, add Parse JSON or Parse XML
or supply design contracts so Router can decode it. Rules that use enrichment fields
run immediately after the lookup in Enrichment. A separate rules-only workbook can accompany a workbook with a
named mapping sheet. For a source JSON Schema that disallows extra fields, a rule
that refers to a missing field reports its workbook, worksheet, and row during
generation.

In a project-level AI Build requirement or Jira new-project description, write
rules in plain English. **Filters** runs before **Validation**. Rules within
each stage run in written order, followed by workbook rules for that stage.

Attach a JSON or XML sample, JSON Schema or XSD as **Source**. For filters alone you can leave **Target** empty. Choose the XSD root when the document declares several roots. AI Build adds the Router parser if needed.

```text
Host POST /orders using an HTTP Listener.
If orders.orderitem.qty=0 skip that request and end the flow.
```

Alternatively, attach an Excel workbook with a **Filters** worksheet. Enter plain text in the Condition column. Message is optional.

| Condition | Message |
| --- | --- |
| orders.orderitem.qty=0 | Order contains a zero quantity |
| Skip requests when orders.status is CANCELLED | Order was cancelled |

The generated `any-item(...)` condition checks repeated items. If any item matches, the whole request stops. The same item must match both comparisons in `orders.orderitem.qty=0 and orders.orderitem.status is NEW`. Numeric comparisons accept numeric XML text. Quote a value to compare it as text. An empty collection has no matching item. The filtered path logs the reason, skips downstream work and returns HTTP 204 or follows the existing message confirmation path.

```text
Host POST /orders using an HTTP Listener. Parse JSON.
Skip orders when status is CANCELLED. Amount must be positive.
```

Use field comparisons such as `country is "United States"`, `amount is at most
zero`, or `customer.id is missing`. Join comparisons with `and` or `or`. Text
values are case-sensitive. Use backticks around a field name to preserve its
spelling at the start of a sentence, as in `` `Amount` must be positive ``.
For explicit rules, start a line with `Filter when:` or `Reject when:` and
optionally add `=>` followed by a message.

```text
Host POST /orders using an HTTP Listener. Parse JSON.
Filter when: ${request.status} = "CANCELLED" => Skip cancelled orders
Reject when: ${request.amount} <= 0 => Amount must be positive
```

AI Build shows the inferred conditions and generates sample fixtures for accepted,
filtered, and rejected outcomes where it finds matching inputs. It checks the
fixtures against the generated rule tasks. If no sample is found for an outcome,
the preview shows a coverage gap. A gap can occur when an earlier filter
intercepts requests before a validation rule can reject them.

To test an additional rule outcome in AI Build, upload a JSON fixture such as
`{"request":{"status":"OPEN","amount":0}}` and select **Validation failed**
for that sample. Choose **Accepted** or **Filtered** for other fixtures. Supply
an `enrichment` field when the rules read lookup results. The `request` field
represents the parsed document from Router. These are rule-stage tests. They
skip full request schema validation, listeners, lookups, and publication.
You can mix rule and mapping tests in one preview. A failed test blocks Apply.

Draft a flow with an ordered success path. Jira's existing-flow insertion remains scoped to the existing task.

### Automated Router testing

Try “Ingest orders from Kafka topic orders.in, parse JSON, then push the validated orders to GCP Pub/Sub topic orders.out. Retry publication twice every 0 seconds.” Review the generated source and destination, then configure the connection details before live use. The retry instruction applies to eligible outbound Publication activities. Select retry counts that fit the destination’s duplicate handling.

After applying the design, open **MYPYUnit → Project suite → AI Router checks**. The suite uses synthetic mocks for transport, parsing and transformation. It checks the Router call, ordered stage execution, outbound calls and acknowledgement order. Filtered and invalid cases verify the rejection status and skipped Publication. The generator includes these paths when it can infer passing fixtures. Short publication retries can also generate a simulated failure followed by success. Review the preview for missing fixtures. Use the mapping preview for actual transformation outputs.

#### Build a flow from one Excel workbook

In **AI Build**, expand **Build a flow from one Excel workbook** to download the example. Attach the workbook under **Add design files** without attaching schemas. Choose **Build from workbook**. A blank requirement produces a reusable transformation locally. To generate a starter and publication instead, describe the endpoints, for example “Receive orders from Kafka topic orders.in. Publish to GCP Pub/Sub topic orders.out.” Configure actual connections before live use.

Each mapping row needs **Source**, **Target** and **Transformation Rule**. Use dotted JSON paths with `[]` for each repeating record, such as `lines[].qty` and `shipment.items[].units`. Use consistent paths throughout the workbook. Each field used in a calculation must be declared in a source row. Optional **Source Type** and **Target Type** accept string, integer, number and boolean. Without a declared type, Studio uses the sample cell type or the copied field's type and reports defaults to string.

Complete **Sample Input** for every source field to run the mapping automatically with one example per repeating record. Complete **Sample Output** to compare the entire result. Use synthetic data and literal cells. A mismatch blocks Apply. Review inferred schemas, mapping rows and generated tests before applying. Use explicit contracts for XML, scalar arrays, required fields and detailed validation constraints. Existing Filters, Validations and lookup sheets can accompany the mapping.

#### Translate product codes with workbook tables

In AI Build, select a source and target contract and a mapping workbook. Add a worksheet named **Lookup Products**. Use **Key** and **Value** in the first row, then enter pairs such as `AB` and `Coffee`. Format keys as text so codes like `001` keep their leading zeros. Use one value type per table, either text, numbers or booleans. Table names and keys are case-sensitive. Use distinct names across selected workbooks. Lookup sheets are excluded from the mapping worksheet selector.

Write these as literal text in **Transformation Rule**, without an Excel equals prefix. Set **Source** to a field used by the expression and **Target** to the destination field.

| Rule | Behavior |
| --- | --- |
| `LOOKUP(UPPER(TRIM(${lines.sku})), "Products", "Unlisted")` | Normalize each SKU and return the matching name or Unlisted. |
| `LOOKUP(${lines.sku}, "Products")` | Report a mapping error for any unknown key. |
| `IF(AND(${lines.active}, OR(${lines.total} >= 100, NOT(${lines.region} = "US"))), "Priority", "Standard")` | Select the output using multiple conditions within each record. |

AND and OR accept two to eight boolean arguments and evaluate only as far as required. NOT accepts one. Only referenced tables are copied into the generated DataCompose activity. The workbook is unnecessary at runtime. Each table supports 5,000 entries and the combined embedded tables must fit in 1 MiB. Rebuild or edit the saved tables to change translations.

In **DataCompose → Map & Test → Lookup tables and execution limits**, choose or create a table, enter individual pairs or paste two columns without headers, and select the value type. Search to preview an exact match. A duplicate key stops the entire paste. Run the mapping again after editing. In the visual mapping dialog, use **Save mappings** to keep your edits. The advanced JSON editor remains available for complex values.

In DataCompose or another activity input, use `requireLookup(${input.sku}, "Products")` to raise an error or `lookupTable(${input.sku}, "Products", "Unlisted")` to supply a default. Existing `lookupTable` expressions without a fallback still return null for missing keys.

For other activities, open **Input → Lookup tables**, create the table and add its key/value pairs. Each activity owns its tables. A table created in DataCompose is unavailable to End or Call Sub Task unless you also define it there. An unknown table name raises an error even when a fallback is supplied.

Input expressions evaluate only the selected branch of `ifThenElse`. Both `default` and `coalesce` stop at the first value that is neither null nor an empty string. For example, `coalesce(${input.description}, requireLookup(${input.sku}, "Products"))` only checks the table when the description is absent or empty. Zero and false are valid values.

#### Deliver individual records or batches

In **AI Build**, expand **Send individual records or batches** and try this prompt.

> Receive JSON from Kafka topic orders.in. Publish each item in orders in batches of 25 to GCP Pub/Sub topic orders.out.

With 53 orders, Publication sends three arrays of 25, 25 and 3 records. Without “in batches of 25”, each send carries one record. DataCompose For Each builds a collection inside the document. A separate Iterate group in Publication controls the number of outgoing messages. A repeating field alone keeps the document together.

When mapping with a workbook, specify the **target** collection. For example, map `lines.qty` to `shipment.items.net` with `ROUND(${lines.qty} * ${lines.price}, 2)`. Add a worksheet named **Delivery Plan** with one instruction.

| Collection | Batch Size |
| --- | --- |
| shipment.items | 25 |

Use a dotted path without indexes and a whole number from 1 through 9999. A blank size means 1. With the worksheet, simply say “Send to GCP Pub/Sub topic orders.out.” Alternatively, omit the sheet and say “Send each record in batches of 25 to GCP Pub/Sub topic orders.out.” AI Build can infer one unambiguous outer target array. Name it explicitly when several exist. Conflicting instructions stop generation.

Use one Kafka, Pub/Sub, EMS, JMS or RabbitMQ destination and a structured array. Nested arrays inside each record travel with it. Flattening across multiple repeating parents, rendering before splitting and conditional multi-destination publication require a separate design. An empty array skips sends. A missing or non-array value fails the generated group.

For selective retries, add a separate sentence such as “Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.” Use fixed or exponential backoff and up to ten fault conditions. Conditions match the fault type or code raised by the connector. Verify which faults the real destination raises. Open **MYPYUnit → AI Retry checks** on eligible single-send flows to see final-attempt recovery, excluded faults and simulated waits. See [Resilience Lab](MYPYUNIT.md#resilience-lab) to generate more outage tests.

Studio Router designs add Catch and Rethrow when no explicit handler exists. Processing failures bypass success confirmation. A retry or source redelivery can replay earlier batches. Use stable record keys and an idempotent consumer. Review the connection settings and inspect **AI Delivery checks** and **AI Failure checks** before connecting live systems.

### Build Catch

Choose **AI → Build Catch**. Matching fault entries from the current task’s available execution logs come first. Other suggestions use explicit throws, activity contracts, configured retries and the number of affected activities, including called tasks. These rankings are estimates. Search by task, activity or exception and use **Top 3** for a starting selection. **Handle selected** adds mapped Catch and Throw routes before any catch-all handler. Connected handlers stay in place. Cancel leaves the flow untouched.

### Choose activities in AI Build

Use **Insert activity from palette** to add the exact activity name to the requirement. The menu identifies automatic, contextual and manual activities. For example, ask AI Build to use
**AMQP Receive Message**, **Parse JSON**, and **Snowflake Insert**. Use
**Script Transform** when requesting MINA's script-based Transform activity.
Use explicit settings such as `Source queue: "orders.in"` and
`Target URL: "https://api.example.com/orders"` where applicable.

The preview lists **Activity eligibility and setup**. It checks every palette
operation and shows which generated activities still need inputs or connection
settings. An operation may depend on flow context, such as HTTP Response within
an inbound request flow, or Call Sub Task with a resolvable target. For the local
builder, create the Sub Task calls in Studio or request a complete call chain
with model assistance. Add Java Activity, Python Invoke, and External Command
directly in Studio with your own implementation.

For a CloudEvents flow, try “Host POST /events using an HTTP Listener. Parse
JSON. Create CloudEvent. Event type: orders.received. Event source: /orders.”
Connection authentication, partner agreements, schemas and provider-specific
settings still need to be reviewed before running the flow.

### Generate from schemas and an Excel mapping workbook

Use **Mapping review** in the design preview to search the source and target paths, original transformation text, and row numbers. The editor shows 30 matches at a time. Enter expressions as text in the Transformation Rule column. Excel formulas that begin with an equals sign are rejected.

| Source | Target | Transformation Rule |
| --- | --- | --- |
| first | buyer | `CONCAT(TRIM(${first}), " ", ${last})` |
| amount | tier | `IF(${amount} >= 1000, "PRIORITY", "STANDARD")` |
| lines.qty | items.net | `ROUND(${lines.qty} * ${lines.price}, 2)` |

Supported functions are IF, CONCAT, COALESCE, UPPER, LOWER, TRIM, ROUND, ABS, NORMALIZE and FORMATDATE. Use quoted strings, boolean values, comparisons and arithmetic inside expressions. ROUND uses half-to-even rounding with 0–12 decimal places. Include the Source field in each calculation. For repeated records choose a Source field at the same repeating depth as the target. You can use other fields from the current item, an enclosing record or the root. Unrelated arrays require an explicit join before mapping.

### Route a transformed message by business rules

Put a delivery decision on its own line after the input and mapping instructions. For example:

```text
Host POST /orders using a REST receiver. Parse JSON.
Skip orders when status is CANCELLED. Amount must be positive.
Use source schema "source.json" and target schema "target.json" with workbook "mapping.xlsx".
If amount is at least 1000, send to Kafka topic orders.priority, otherwise send to GCP Pub/Sub topic orders.standard.
```

The single decision in Publication reads the original parsed request. Each branch sends the transformed document. Use two named Kafka or Pub/Sub topics, EMS queues or topics, JMS queues or RabbitMQ queues. The destinations can share a broker. Review the generated success condition and otherwise links, then configure the connections. **AI Router checks** uses mocks to verify that each reachable accepted branch calls one destination and skips the other. The sample mapping preview runs DataCompose on the supplied sample.

You can also describe field mappings directly. Attach or select source and
target contracts and put one instruction per line, as in
`Map field orderId to id using uppercase` and `Map field quantity to units`.
AI Build compiles these with the same transformation rules as workbook rows.
It reports conflicts if both inputs map the same target field.
When both roles are clear from filenames such as `incoming.json` and
`outgoing.json`, AI Build assigns them regardless of upload order. Explicit
role selections take precedence.

When the selected source contract comes from a JSON or XML example, AI Build
automatically tests the mapping with that document. The test runs locally
without opening a listener or publishing messages. A target example supplies
the output structure. Upload a separate expected-output sample to compare
business values. Explicit mapping samples take precedence over the automatic
source example.

Select **Add Tasks** or **Replace Project** and attach design files in **AI → AI Build**. You
can select the uploaded **Source schema** and **Target schema** under **Design
file roles** and check each mapping workbook to include. Either role can use a
plain JSON or XML example, an XSD, or a JSON Schema. AI Build infers structure
from an example and saves the inferred contract with the draft. The preview
identifies inferred contracts so you can review fields, optionality, and repeats.
Use `.schema.json` for an explicit JSON Schema or `.sample.json` to treat
schema-shaped JSON as sample data.
JSON examples can be objects or root arrays. Use a nonempty array example
to infer the items. A root array appears under `value` in the mapping editor
and is sent as an array to the destination. In a mapping workbook, use
`value.fieldName` to refer to a field in a root array item.

After selecting an XML file or XSD, choose its source or target root when needed.
Plain XML uses the root of the sample. Use XSDs for documents that use multiple
namespaces or qualified attributes. For each checked workbook,
choose its **Mapping worksheet**. Selections take precedence over filenames,
root names, and worksheet names in the requirement. Keep supporting XSD imports and
includes attached. If you leave both schema roles on inference, AI Build uses
the requirement and upload order as before.

You can also refer to a saved project schema by name or to a design file by a
path relative to the saved project's folder. Use the relative path when saved
schemas in different folders have the same filename. Each set of contracts and
workbooks belongs to one entry flow. Generate independent entry flows separately.
Use **Design files** for files
elsewhere on your computer. Quote paths with spaces. File References and
documentation may contain user data, so keep credentials out of the prompt.

An example requirement is “Host POST /orders with a REST receiver. Source
schema `order.xsd`, source root `Order`, target schema `delivery.xsd`, target
root `Delivery`. Use workbook `mapping.xlsx`. Return the mapped XML.” The XSD
root selections are required when more than one root is available. Add XSD
imports and includes as design files or as project schemas. In the requirement,
`Source sample:` and `Target sample:` identify example files.

Add design files in one selection or in several passes. Remove a file
individually to replace it. AI Build can combine several workbooks for the
same source and target contracts. Assign each target field in one workbook.
If two workbooks assign the same target, the error identifies both files
and rows.

Use **Source**, **Source Type**, **Sample Input**, **Target**, **Target Type**,
**Transformation Rule**, **Sample Output**, and **Rule Notes** as workbook
headers. Only **Source**, **Target**, and **Transformation Rule** are required.
The other columns are for reference. AI Build uses the attached contracts for
field types. The header can follow a title or notes within the first 32 rows.
For each mapping row, enter a literal source and target path, such as
`Order.item` and `Delivery.product`. **Source XSD Element** and **Target XSD
Element** also work, including namespace-prefixed slash paths. Existing
**Source Field / Target Field** workbooks can leave their legacy
**Transformation** column blank for copies.

Leave the selector on inference to use the worksheet
named in the requirement or the workbook’s first mapping worksheet. AI Build
reads **Filters** and **Validations** from checked workbooks separately.
The **Transformation Rule** column accepts Copy, Trim, Uppercase, Lowercase,
and supported text rules for whitespace, code lookups, dates, rounding,
booleans, and nullable strings. For example, `Trim, uppercase, then map
PAID→CONFIRMED; PENDING→OPEN` rejects unknown codes. `Recalculate as net + tax`
uses the values produced by other mapped numeric target fields. Unrecognized
rules report the workbook row for review. The build validates workbook paths and reports
the row for unresolved or conflicting mappings. Without a workbook, it
proposes high-confidence matches and shows required target fields for review.

For a repeating collection, use paths such as `Order.lines[*]` and
`Delivery.items[]` in the **Source** and **Target** columns.

| Transformation Rule | Generated mapping |
| --- | --- |
| `For Each` | Iterates the source collection and maps its child rows. If the workbook has no child rows for that collection, AI Build maps unambiguous matching child paths. |
| `Copy-Of` or `Map-Copy` | Copies the entire collection when the item layouts match. A child row under the same copied target reports a conflict. |
| `Copy` on a collection | Uses Copy-Of for matching item layouts, or For Each when the records need child mappings. |
| `For Each; Trim` | Trims each item of a repeating string field. Put record-field transformations on child rows. |

Child rows can also imply For Each. AI Build derives the nested loops from the
source and target schemas and reports conflicting collection sources with their
workbook row. When mapped XSD choice alternatives interleave, it creates an
**XML child order** binding and carries the sequence through Transformation
and Publication. A JSON contract can expose the optional `#xmlOrder` field
as an array of strings when JSON must carry that sequence.

For a numeric target, the same column can contain a text calculation such as
`${quantity} * (${unitPriceCents} - ${discountCentsPerUnit})`. Include the
row's Source Field among the referenced input paths. Calculations support
non-repeating numeric fields, numeric literals, parentheses, and the four
arithmetic operators. Enter the calculation as text in Transformation.
Studio Samples includes **AI Build · EMS to Pub/Sub Orders** and a download
with the workbook, contracts, example input and output, and setup steps.

Use **Add sample payloads for local mapping tests** to check up to five JSON
or XML files before applying the draft. Each sample runs separately against
the generated parsing and mapping subtask in the local runtime. The preview
shows output or a validation failure for each file. Sample data stays local
and is discarded when the preview closes.

To check the result against a known answer, attach an **Expected output** file
under the corresponding sample. JSON comparisons ignore property order and
preserve array order and value types. XML comparisons ignore namespace prefix
spelling and indentation between elements. They preserve child order and
significant text and recognize equivalent numeric values for typed XSD
elements. A mismatch shows its location and the actual output. Resolve failed
tests before applying the draft. Expected files stay in the local preview.

**Planning decisions** shows the chosen contracts, workbook inputs, and
structural checks. In projects generated by AI Build or Jira Build, Router
parses the inbound request and applies the selected source contract there.
Main passes the parsed document as one structured value. Filters, Validation,
Enrichment, and Transformation receive the whole request, and Publication receives
the transformed document along with the original request context. When the flow
already specifies a parser for that format, Router retains explicit source field
bindings and format options with the selected contract.

Generated EMS, JMS, Kafka, Pub/Sub, and AMQP starters receive one message
at a time with manual acknowledgement. Router runs **Confirm Message**
after Main completes, including publication. Generated Kafka and Pub/Sub
publishers in these flows wait for broker confirmation. Kafka commits the
source offset at Confirm. An unhandled processing failure leaves the message
unconfirmed for redelivery. A message deliberately handled by a generated
filter or validation rejection is acknowledged.

SQS and S3 notification starters use **SQS Acknowledge Message**, and
PostgreSQL CDC starters use **Acknowledge Change**, with the receipt from
the source. SAP continues to settle the provider transaction through its
listener lifecycle. HTTP, file, and timer starters use their own completion
mechanisms. EMS and JMS require the Java bridge built from this version
because **Confirm Message** waits for the provider's settlement result.
Apply a new generated draft to adopt this acknowledgement policy in an
existing project.

The draft keeps the transport flow separate from its schema mapping subtask.
A linear local flow with multiple delivery steps can get a delivery subtask.
Model-assisted projects can also organize larger designs into separate tasks.
File and remote paths, HTTP methods and URLs, and messaging destinations can
be supplied in the requirement. For example, `Target protocol: file` and
`Target path: "out/orders.xml"` configure a file delivery. Review endpoint
configuration and mappings in the preview before applying the project.

Local file flows pass the read text into parsers and use rendered content for
file writes. In a linear flow with multiple supported deliveries, File Write
and Kafka, Pub/Sub, and EMS publishers receive the same document instead of
the previous delivery’s result. Provider connections and destinations still
need to be verified in the target environment.

Schema and workbook contents are processed locally. Model-assisted generation
receives the requirement and contract roles for orchestration. It does not
receive the attached documents or workbook rows.
## Diagnostic email reporting

The Studio host administrator can opt in to periodic diagnostic email. In Studio,
open **Help → Diagnostic Reporting** to check configuration and delivery status.
The application works with reporting disabled by default.

1. Select **Download configuration template** in that dialog and save it as
   `diagnostics.ini` in the Studio runtime data directory. The source template
   is at `frontend/public/diagnostics.example.ini`. For the installed Windows app, use
   `%APPDATA%\MINA Studio\workspace-data\diagnostics.ini` after the first launch.
   For a standalone browser Studio, use `<MINA_DATA_DIR>/diagnostics.ini`,
   which defaults to `backend/data/diagnostics.ini` in a source checkout.
   Set `MINA_DIAGNOSTICS_CONFIG` on the Studio host to use another absolute path.
2. Under `[diagnostics]`, set `recipient` to the email address that should
   receive reports. Set `sender`, `smtp_host`, `smtp_port`, and
   `smtp_security` for your mail relay. Use `starttls` with port 587 or
   `tls` with port 465 when those match your relay. The relay must present
   a certificate trusted by the Studio host.
3. For authenticated SMTP, set `smtp_username` in the INI and provide
   `MINA_DIAGNOSTICS_SMTP_PASSWORD` in the environment of the process that
   launches Studio. For example, start the Windows app from the same
   PowerShell session after setting the variable. A Windows service can
   receive it from its service environment. Keep credentials out of projects
   and the INI.
4. Set `enabled = true` and restart Studio. The interval defaults to 1440
   minutes (daily) and accepts values from 15 to 10080 minutes. For a
   configuration check, use a dedicated inbox and the 15-minute interval,
   open Studio to generate an event, and review the status and inbox.

Studio aggregates opened screens, renderer error categories, backend server
errors, project log warning/error categories, and duration buckets for
known activities. The email also identifies the product version and
operating system family. Raw logs, stack traces, user and machine names,
project identifiers, URLs, payloads, and credentials stay local. The relay
and recipient can still see normal email routing metadata, including the
configured sender.

The local runtime collects counters in the background and keeps unsent
aggregates in `diagnostics.sqlite3` under the runtime data directory. It sends
nonempty reports while Studio is running, retries SMTP failures after five
minutes, and keeps pending counters across restarts. Configuration and
delivery failures are shown in Help. Set `enabled = false` and restart
to stop collection and delivery. This feature covers Studio and its local
Run and Debug sessions. Deployments use their separate runtime monitoring.
