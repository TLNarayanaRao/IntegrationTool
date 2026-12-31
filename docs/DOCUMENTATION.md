# MINA documentation site and PDF

Open **Help > MINA Documentation** in Studio, or visit `/help/index.html` on the same host and port as Studio. No separate documentation service is required. Installed desktop Studio uses its existing local runtime address; do not assume a fixed port.

The documentation includes a searchable, expandable index and deep links to individual topics and tabs. Use **Download PDF** for the complete offline manual, or **Print topic** for the selected topic, including all its tabs. Light and dark display modes are supported.

## Coverage and accuracy

Open the [Studio samples and flow walkthroughs](STUDIO_SAMPLE_PROJECTS.md) for a route through design, testing, execution and deployment. The [installed project catalog](../frontend/public/help/index.html#project-sample-catalog), [tool examples](../frontend/public/help/index.html#tool-sample-catalog) and [MYPYUnit examples](../frontend/public/help/index.html#mypyunit-sample-catalog) are built from the catalogs used by Studio. In the PDF, look for the same titles in the Samples chapter.

Activity Configuration, Input, Output, Advanced and Errors sections are generated from Studio's base contracts and documentation definitions. Tasks, loops, mapping, functions, shared connections, deployment, debugging, administration and security guides are included. Project-selected schemas, provider modes and JDBC parameters can change the fields shown in Studio: the reference does not substitute for those project-specific schemas. Provider prerequisites and production qualification still apply.

Select an activity on the orchestration canvas to open **Configuration**.

### Settings from environment properties

Every setting you can type in **Configuration**, including numbers and long text, has a
property button beside it. Use it to avoid a fixed value:

- Choose a property from the list. The setting then uses the value of the environment
  that runs, and the line below shows the value for the active environment.
- **Insert at the cursor** keeps the text around the property, for example
  `https://${properties.orders.host}/v1`. **Replace the value** uses only the property.
- **New property** makes a property from the current value, adds it to every environment and
  uses it. Then set each environment's value in Properties. A secret is moved to the
  active environment only.

A red line means the active environment has no property with that name. The retry, circuit breaker
and logging boxes on **Advanced** work the same way. Pasted schemas and scripts are used exactly
as written and have no property button. For a value that changes with each message, map
the field on **Input**.
The heading uses the activity's built-in palette name, such as **Parse JSON**
or **HTTP Request**. **Display name** shows the name assigned to that activity
in the flow.

Only explicitly selected product source files and guides are read. The generator does not inspect project data, environment credentials or user payloads. Existing implementation limitations are documented, not claimed as implemented.

## Project Explorer and task canvas

Open a Studio menu with a click or the Down Arrow. Right-click an item in Project Explorer, a task tab, or the canvas for its commands. Menus stay in front and shift inside the window near an edge. If the full list exceeds the window height, scroll inside the menu or use the arrow keys, Home, and End to reach a command. Press Enter to activate the command or Escape to close the menu.

Type in **Find in explorer…** above the tree to show only the tasks, connections, schemas and properties whose name or package contains every word you enter. The two buttons beside the box expand or collapse all folders. Select a row to use the keyboard:

- **Up**, **Down**, **Home** and **End** move between rows. **Right** opens a folder and **Left** closes it.
- **F2** renames the item and **Delete** removes it after the reference check. **Ctrl+C**, **Ctrl+V** and **Ctrl+D** copy, paste and duplicate it.

These keys act on the explorer row, not on the activity selected in the canvas. Drag an item onto a package to move it there. Drag a Sub Task onto the canvas to add a **Call Sub Task** activity that already points to it. You can paste a task, connection or schema into another open project. Studio links it to connections, schemas and Sub Tasks that have the same name there, and lists the ones it could not find.

On the canvas, hold **Ctrl** or **Shift** and click to add an activity to the selection or take it out. The arrow keys move the selected activities; hold **Shift** for larger steps. Right-click an activity and choose **Select Following Activities** or **Select Previous Activities** to select everything connected after or before it.

**Ctrl+C**, **Ctrl+X** and **Ctrl+V** also copy and move canvas activities between open projects. Studio links the pasted activities to connections, schemas and Sub Tasks that have the same name there, and lists the objects and properties it could not find.

An activity that you drop inside a loop box becomes part of the innermost loop at that place. Studio notes this in the log.

Right-click a task and choose **Task Details** to edit its description and to see which tasks call it and which tasks it calls. **New Starter Task** lists every installed activity that can start a task.

To move an arrow, select it, then drag the round handle at either end onto another activity. Dragging the end where the arrow starts changes its source, and dragging the arrowhead changes its target. The type, condition, label and color stay. Press **Escape** to keep the arrow where it was. The button that starts a new arrow is at the upper right of an activity, clear of existing arrows.

A Sub Task cannot call itself without end. Studio warns when calls lead back to the same task, and a job stops with a `TASK_RECURSION` fault after 100 nested calls.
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

### Mapping assistant

In an activity's **Input** tab, select **+** on a target field, or right-click
it and choose **Mapping assistant (guided)…**. The assistant opens under the
field. Choose an action:

- **Map a field**: pick a source from the searchable list, drag one from
  **Data**, or type a path.
- **Fixed value**: always write the same value.
- **Only if…**: write the value only when a condition is true. Otherwise the
  field is left out.
- **If / else**: the first true condition chooses the value. **Otherwise** is optional.
- **Repeat for each…** and **Group…**: only repeating sources are listed. Child
  fields with matching names are mapped. You can choose a grouping key and sort order.
- **Use a function…**: search or filter by category, then fill each input.
  The **?** button opens the function's examples.

Build each condition from a field, an operator and a value. Operators include
equals, greater than, is empty, contains and is one of (`FR, DE`). Inside a
loop, conditions and inputs can use loop paths such as `./qty` or `current()/sku`.
**Edit as expression** switches to text, and **Use guided builder** switches
back when the text is a simple condition.

While you type in a mapping field, Studio suggests functions, source fields and
project properties. Any part of a name in any letter case is enough: `mina`,
`GETMINA` and `property` all find `getMinaProperty`. **Enter** or **Tab** inserts
the highlighted suggestion and selects its first argument.

**Result** shows the calculated value, not the text you typed, and **Mapping**
shows the expression that is saved. When the expression reads source fields,
enter values under **Try with**; they start with the values of the last run and
are never saved. Properties are read from the selected environment. A password
property is never sent, so its result is not shown. In a DataCompose activity,
**Test with sample data** runs the rule on the activity's sample input. Values that
read the current loop item only have a value inside the loop, so check those with
**Map & Test**.

**Apply** or **Ctrl+Enter** saves the change. In a text field, **Escape**
only leaves the field; press **Escape** again to close the assistant without
changes. A field that already has conditions shows **Edit…** to reopen them
in the assistant. Use the undo and redo buttons beside **Target schema mapping**
or **Activity input**, or **Ctrl+Z**, **Ctrl+Y** and **Ctrl+Shift+Z** outside
text fields, to undo or redo mapping edits.

To see every kind of rule in one place, open the **Mapping Assistant Patterns**
sample and select **Edit…** or **+** on its fields. The
[sample walkthrough](STUDIO_SAMPLE_PROJECTS.md#parsing-mapping-assistant-and-edi-samples)
lists each field's rule and its result.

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

Within a task's repeating loop, `current-element()`, `current()`, and `.`
refer to the current item, and `position()` gives the one-based iteration.
If the current item is a sequence, `.[1]` returns its first value.
In nested task loops, `..` and `parent-item()` refer to the enclosing
iteration's item. For example, give the outer loop an orders collection and
set the inner loop's collection to `current-element()/lines/line` if that is
the repeating path in your schema. Inside the inner loop,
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
initial value. Type **String** values as plain text, without quotes. **Boolean**
offers true and false. **Object**, **Array** and **Any JSON value** take JSON,
such as `{"count": 0}` or `null`. If a value does not match its type, Studio
moves to that variable and says what to enter. The copy button beside a variable
duplicates it, and lists of more than five variables have a search box.
Optionally select a file from **Schemas**. JSON schemas and samples use JSON
values. XML and XSD use XML text, and an XSD with multiple document roots
lets you choose which root to validate. The selected schema validates the
initial value and each Assign update. Click **Save variables** and save the project.
For JSON-backed declarations, Studio exposes structure fields in Assign and
Get Task Variable, and under **Data → Task and Loop Variables**.
Use **Use sample value** to fill the initial value from a JSON or XML sample.
Validate Task reports missing schema assets and variable activities that
still need a variable selected.

Each starter job and subtask call initializes its own values. Parallel
branches within a task start with separate copies of the values at the fork.
Branch-local changes end with the branch. Pass values through task inputs
and outputs when another task needs them.
Each variable shows the activities that use it. Give a used variable a new name
and save to update its references as well; Undo restores the previous name.
Studio does not remove a variable while something uses it.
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
**Task and Loop Variables** in Input tabs. In Debug, open **Variables**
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
document root. Enter the initial value for its data type, or as XML text for XML and XSD
assets. **Use sample value** fills the initial value from a sample asset.
Scroll through the declarations while keeping **Cancel** and **Save variables**
in the footer.
Keep any XSD imports and includes in the workspace. Engine Python archives
carry the offline schema dependencies used by Task and Shared Variables.
JSON Schema references can use a relative project path or an ID declared
by another schema in the project. Validation resolves these references
locally in Studio, Run, Debug, and Engine Python archives.
Choose the declaration in the **Shared variable resource** dropdown on Set
and Get Shared Variable. The declaration determines the scope for all linked
activities. Edit the scope in Resources to change those activities together.
The initial value applies when the scope has no assigned value. Set validates
the new value before storing it. Names can be reused across the two scopes.
Get Shared Variable returns the value in **Output**. Existing name-and-scope
bindings still execute, including flows that resolve a name at runtime.
A published library carries the name, scope and initial value of the Shared
Variables its Subtasks use, and keeps its values separate from the project's.
Studio checks legacy literal bindings before removing a declaration. Saving
Shared Variables links matching literal bindings to the resource ID so those
activities follow later changes to the resource.
Get Task Variable also accepts an
optional default in its Input tab. Variable values and defaults can be
strings, numbers, booleans, arrays, objects, or null.
Use **Local variables** on a Scope loop to initialize values when the loop
starts. A local variable with the same name as a task variable takes
precedence inside that scope. Assign and Get Task Variable show the variable
available at the activity. The prior value is restored on exit. Fault details
are available through `${context.error}`. If you declare a Task Variable
named `error`, `${vars.error}` still refers to that variable. Both
Python archives support local variables. Export scopes with fault handlers
using the engine-backed format.

Click **Tracked fields** (tag symbol) on the task toolbar to record business
values, such as an order number, with every job. Give each field a **Name**,
such as `orderNumber`, and a **Value reference** to one value:
`${input.order.id}`, `${vars.total}`,
`${activities.Parse.output.records[0].id}` or the short form
`${Parse.records[0].id}`. Properties and resources are not allowed because they
can hold credentials. Select **Mask value** for sensitive values: only a
SHA-256 digest and the last 4 characters are kept. A task can have up to 20
fields. Run, Debug and the exported Python engine read the values when the job
ends, including failed jobs. A missing value is skipped. A reference to a list
or object, or one that cannot be read, logs a warning and never fails the job.
Values longer than 200 characters are cut. Run and Debug results, **Run
history** and the Control Plane **Insight hub** show the values, and Run history
and the Insight hub execution explorer can search by business key.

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

Use **Import existing project** on the home screen, or **Open** or **Import** on the Project ribbon. A pop-up asks what to open: `.mpackage`, `.mpkg`, ZIP, JSON, a structured project folder or an Integration Library (`.mlib`). A library is added to the library catalog; in an open project, Studio then offers **Add to project**. **Save** writes back to the opened project file or folder. For a workspace-only project, Save updates the Studio workspace. **Export** creates a separate copy and keeps the existing Save destination. Deployment archives imported for editing are saved in the workspace.

Click or drag an item from the Activity Palette to add it to the open task. Type in **Find activity** to search every group by name; press **Enter** to add the activity when one matches. Right-click an activity to keep it in **Favorites** at the top of the palette, and right-click it again to remove it. Favorites belong to your browser, not to the project. Click an activity’s **+** handle to add and connect its successor, or drag the handle to position the successor on the canvas. To connect two existing activities, click the arrow handle and then the target activity, or drag the arrow handle to the target. Press **Escape** to cancel. In the Input editor, open **Functions → New** to enter the function name, parameters, and expression in one dialog.

New projects start with a Sub Task containing Start and End. Use a Starter Task when an external event, such as HTTP, a timer, or a message, starts the workflow. Use **Call Sub Task** to invoke reusable logic. Starter and Sub Task icons distinguish the two in Project Explorer.

Subtasks and **Call Sub Task** use the same process-network-and-bent-arrow symbol in Project Explorer, task tabs, creation menus, the activity picker, and the canvas. Starter tasks use the process network with a play symbol.

The canvas, activity palette, and activity picker share one activity icon catalog. Shared connections use the same protocol or vendor artwork in Project Explorer and connection creation menus. Imported legacy DataCompose activities retain the DataCompose symbol; an unrecognized activity uses a neutral process symbol instead of a Start or End icon.

Tasks, shared connections, and schemas belong to packages. Right-click their category or an existing package and choose **New Package** to create a top-level or nested folder. Choose the package when creating an item. **Default** is available for each category. Right-click an existing item and choose **Move to Package** to organize it without changing its references. Studio replaces spaces with hyphens in object names.

To rename a package, right-click the folder under **Tasks**, **Resources → Connections**, or **Schemas** and choose **Rename Package**. Its nested folders and items move with it, keeping task, connection, and schema references intact. Under **Packaging**, right-click the deployment artifact and choose **Rename Package** to update its name for future exports while keeping its version and settings. Save the project to keep these changes.

To remove a package, right-click it and choose **Remove Package**. Nothing in it is deleted: its items and nested packages move up one level, or to **Default** for a top-level package. Studio keeps the package when a moved item would have the same name as an existing one. **Default** cannot be removed. Items of installed libraries are listed under **Resources → Libraries**, not in the package trees.

Click an environment under **Properties** to edit its values. Use **Find a property** to search a long list by name or value. If you remove a property that is still used, Studio lists where before it applies the change. Right-click an environment and choose **Duplicate** to start a new one from its values. A project keeps at least one environment that is not production.

Task, connection, and schema names must be unique within the same package. Studio ignores case and treats spaces as hyphens when checking a name. You can reuse a name in a different package. For dynamic **Call Sub Task** routing, use the task ID or the qualified name (for example, `Orders/Validate`) if more than one subtask has the same name. **Validate Project** reports conflicts already present in older projects.

Package contents appear below their folder. If a name is shortened in a narrow Project Explorer, hover over it to see the full name or drag the pane divider to widen it.

Before changing an activity's output, right-click it on the canvas and choose
**Find Output References**. You can also use **Find References** on the activity
in **Project Search**. Select a result to open the consuming Input field,
activity configuration, loop, or transition condition. The search covers
explicit references within the task. To follow implicit values such as
`${last}`, inspect the execution path in Debug.

Open a JSON or XML file under **Schemas** to see a syntax-highlighted **Preview**. Use the arrows beside nested objects, arrays, or XML elements to expand and collapse them. **Expand all** shows the complete formatted document. Use **Source** to edit or copy the original file.

When you first add a protocol activity or shared connection, Studio adds the relevant missing environment properties. Connection setup also offers those properties for binding. Review the generated defaults in the active environment before running the task.

Use **Magnify orchestrator** on the canvas and hover to see a 2× preview. Press Escape to turn it off. Select a transition to set its **Line color** or choose **Reset color** to restore the default. Close task tabs individually or use **Close All** to clear the canvas. If a task has unsaved changes, including a moved icon, Studio asks first: **Save and close** saves the project, **Discard changes** restores that task's last saved version, and **Cancel** keeps the tab open.

**Developer tools**

Find these utilities under **Tools** next to **Run** on the menu bar or in the ribbon's **Tools** section.

Open the **Tools** menu next to **Run**. Commands are listed alphabetically.

- **Query String Builder** encodes names and values for a URL query. Add one row per parameter. Repeated names stay in order and empty values are preserved. Use percent-encoded spaces or form-style plus signs.
- **Checksum** calculates SHA-256, SHA-384, or SHA-512 locally for UTF-8 text or a file up to 16 MiB. Paste an expected hexadecimal checksum to check for a match. The browser needs a localhost or HTTPS Studio address.
- **UUID Generator** creates up to 100 random version 4 UUIDs at a time. Copy the results one per line for fixtures and correlation IDs.

- **XML Editor**, **JSON Editor**, **Compare Files**, and **Large File Viewer** open in the same file workspace. Large File Viewer handles logs, text, and binary files in bounded windows. [File utilities guide](FILE_UTILITIES.md)
- **URL Inspector** shows the origin, path, raw query and fragment of an HTTP or HTTPS URL. It decodes query parameters in order and keeps duplicate names. Inspection runs locally.
- **CSV Preview** accepts pasted text or a text file up to 2 MiB. Choose comma, semicolon, or tab and preview the first 100 records with source line numbers. Quoted delimiters and multiline values stay inside their fields.

- **Schedule Lab** previews a five-field Timer cron expression. Enter an optional UTC starting time and choose how many triggers to show. Schedule Lab, Run, Debug, and both Python archive formats validate the same cron syntax and calculate triggers in UTC. The display time zone is a second view of those same instants, useful when checking daylight-saving changes. Export the result as JSON to share the expression and timestamps.
- **Payload Budget** measures a pasted UTF-8 payload or an on-disk file. Enter the destination's byte limit and any envelope or header overhead. The tool shows the raw and padded Base64 totals, remaining space, and the maximum raw payload for each encoding. It measures files from their byte size and runs locally in Studio.
- **Payload Masking** prepares a JSON test fixture or incident sample for sharing. Paste JSON or load a file. Enter one case-sensitive field path per line, such as `/customer/email` or `/orders/*/shipTo/phone`, and a replacement JSON value. Use `*` for each child, `~1` for `/`, `~0` for `~`, and `~2` for a literal `*` in a key. Preview the match count and unmatched paths, review the output, then copy or download the masked JSON. The tool uses the paths you enter and preserves the formatting and numeric precision of untouched values. Payloads stay in the dialog and processing runs locally.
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

Each transition has one of four types:

- **Success** runs whenever the source activity completes, also beside a condition that is true.
- **Success with condition** runs when its condition is true. When several conditions are true, all of them run in parallel.
- **Otherwise** runs when no condition on the same source activity is true.
- **Error** runs when the source activity fails. Without it, the failure goes to a loop fault handler, then to **Catch**.

Run, Debug, the exported Python engine and the Control Plane follow the same rules. **Validate Current Task** and **Validate Project** warn about a transition that can never run: a second **Error** from one activity, **Otherwise** beside a plain **Success** with no condition, or anything except **Error** that leaves **End** or **HTTP Send Response**. An arrow from **HTTP Send Response** to **End** is fine.
For branching, select a transition, choose **Success with condition**, then
select **Edit condition**. Browse **Data**, **Functions**, and **Constants**
as in an activity’s Input tab. Drag an operand into the expression, or
select it and choose **Insert selected**. The source activity’s output is
`${last}`. Earlier outputs, environment properties, and applicable loop
variables are also available. Double-click a function for its help.

Select **Evaluate condition** with a JSON sample context to check the rule.
Use `last` for source output, `input` for task input, and `activities` for
earlier records keyed by activity ID, each with an `output` member. Select
**Apply condition** to save the edit to the transition, or **Cancel** to
discard it.

Use the **Theme** selector to change how Studio looks and feels. **Compact Workbench** uses a shorter ribbon and denser explorer rows. **Blueprint Board** uses a drafting grid and framed canvas activities. **Reading Room** uses larger labels, wider spacing, and a paper-like canvas. Existing themes are still available, and Studio remembers your choice.

Select **MINA Phoenix** at the top of the list for glossy glass panels over crimson and gold ribbons, with the MINA phoenix behind the task canvas. Use **Light** and **Dark** beside the selector to change its appearance. A soft light follows the pointer and embers drift in the background; use **Theme motion** to stop this movement. If animated themes are disabled, or the system asks for reduced motion, the theme stays available without movement. Transition colors that you chose yourself are kept.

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
**View → Themes → Disable animated themes**, to hide the animated choices and switch an
active animated theme to Midnight Studio. Re-enable the options from the same
control. Studio saves these preferences for the user and respects the system's
reduced-motion setting.

The bottom-right **Runtime status** shows startup stages, current Studio operations, and the activities running in the active project. Click it for the designer and runtime details, including parallel activities and the latest detected slow UI operation on supported browsers. Startup progress counts completed stages; an animated bar means the operation has no reliable percentage. The Windows startup screen also shows the current stage before the designer is ready.

The footer and details use the same live runtime health check. If an older runtime does not provide activity-progress details, Studio reports that limitation separately. It does not mark a healthy runtime as unavailable.

**Move a pop-up window.** Drag any pop-up window by its title bar to see the Studio behind it, which stays clear
and is not greyed out. Double-click the title bar to centre the window again. The title bar always stays within
reach. The Studio behind the window accepts clicks again after you close the window.

The welcome screen shows packets moving along the integration routes. Use the **Live MINA** controls below the diagram to pause or play the route animation. Until you choose a setting, the packets follow the Windows or browser reduced-motion preference. Studio remembers your choice. Morning Sun and Night Moon use a still diagram.

### Sub Task input and properties

Choose the input structure of a Sub Task in **Start > Configuration > Task input interface**. Start has no
**Input** tab: the calling task maps the values on its **Call Sub Task** activity. A Start that already had
mappings which change the input keeps running them. Its Configuration lists them with a button to remove them.

A call can also send **properties**, an optional list of names and values beside the input. Use them for
business keys such as an order number, without adding them to the input structure.

1. Select the **Call Sub Task** activity and open **Input**.
2. Next to **Properties**, click **Add property**.
3. Map **Name** and **Value**. The name can be fixed, such as `orderId`, or an expression.

Inside the Sub Task, read a property with `${context.properties.orderId}`. The **Data** panel shows the task input
once, under **Start**, with **Properties from the caller** below its fields. It lists the names that callers in the
project send. Mappings that use `${last...}` or `${input...}` keep working and point to the same fields.
The **Output** tab of Start lists the same names under **Properties from the caller**. You also find them in
**Task Details**, in the project's design document, and while debugging in the **Properties from the caller** panel.
`${context.properties}` is the whole list. Properties go to the called Sub
Task only. To hand all of them to the next Sub Task, map `${context.properties}` to **Properties** there.
A property that was not sent is empty, and a value without a name is left out with a warning in the log.

To try a Sub Task on its own, enter **Properties from the caller** in the Run or Debug window, for example
`{"orderId": "42"}`. A MYPYUnit case has the same field under **Start input**, and **Record a case** sends and keeps
it. Run, Debug and exported Python engines treat properties in the same way.

**Insights > MINA Review** reports a property that a Sub Task reads but no caller sends, for example because of a
spelling mistake, and a property that is sent but never read.

### Notes on the canvas

A note rests on the canvas as a grey label with its first words, so it does not cover the activities. Move the mouse
over it, or select it with the keyboard, to read and edit the whole note.

- **−** and **+** make the text smaller or larger, from 10 to 40 points. The label and the task picture use the same
  size, and a new note starts with the size you chose last.
- The dots at the top left move the note, the circles change its colour, and **×** deletes it.

### Find your way in a large task

- Hold **Ctrl** and turn the mouse wheel to zoom at the pointer. The activity under the pointer stays where it is.
- **View > Show Task Overview**, or the map button above the canvas, opens a small map of the whole task. The frame
  shows the visible part. Click or drag in the map to move the canvas. Studio remembers whether the map is open.
- **Attention** has a search box when it lists more than 12 problems. Enter words of the message, the task or the
  activity. A section shows its first 200 problems; **Show more** lists the rest.

### Saved projects

**Saved projects** lists the project you changed last at the top, with the time of the change and the number of tasks.
Choose **Name** under **Sort by** for an alphabetical list. The search also finds the short ID that tells projects with
the same name apart.

The copy button saves a project under a new name. The copy has its own ID and its own artifact name, and keeps the
connections with their encrypted passwords. The original does not change.

### HTTP request from a cURL command

API guides and the network tools of a browser offer a request as a cURL command. Choose **Edit > HTTP Request from
cURL**, paste the command, check what Studio read, and choose **Add**. Studio adds a **REST API Invoke** activity with
the method, path, query, headers and body, and connects it to the HTTP connection for that server. If the project has no
connection for the same address and sign-in, Studio creates one. Connect the new activity to the flow afterwards.

Commands written for Bash, the Windows command prompt and PowerShell are accepted.

- Passwords, tokens, API keys and cookies are not copied, also when a parameter of the address or a field of a form or JSON
  body has such a name, for example `api_key` or `client_secret`. **Still to do** lists each one; enter it in the connection
  or in a password property. Studio goes by the name, so check the body for secrets under other names.
- `-k` is ignored: the certificate check stays on. Add the server's certificate to the connection instead.
- Files that the command reads, for example `-d @order.json`, are named so that you can map their content.

### Emojis and special characters

Every character is kept as it arrives, wherever it is in a message: in values, field names, XML text, attributes and
CDATA, CSV columns and file content. This includes emojis with skin tones, families, flags, accents,
right-to-left text and rare Asian characters.

- A field can be mapped whatever its name contains, for example `${Start.größe}`, `${Start.名前}` or `./smile😀`.
- Studio reads a file you choose in the encoding it was written in: UTF-8, UTF-16, the encoding named in the XML
  declaration, or Windows-1252.
- XML does not allow some characters, such as spaces and ❤, in element names. Parse Data keeps the exact column names in
  its records and writes `_` for such characters in its XML text. If two columns would then have the same name, the
  second gets `_2`.
- A fixed-width field that is too short for its text is cut before an emoji or accented letter, never inside it.
- Text that arrives without a declared character set is read as UTF-8, then as Windows-1252. Set **Encoding** when the
  source uses another one. For binary messages choose Bytes or Byte Array.
- An older single-byte encoding cannot hold an emoji. In XML and JSON over HTTP it is sent as a reference such as
  `&#127801;`, which the receiver reads as the same character. In other text the activity stops with an error that names
  the character. Use UTF-8 when the receiving system allows it.
- XML cannot hold a few control characters. Render XML stops and names the character and the field. To keep it, set
  **Characters not allowed in XML** to **Escape**: it is written as `_x0001_`, and a Parse XML with **Escape** turns it
  back. The setting is also on the JSON activities that use the Generic or XSD schema type.
- SAP counts an emoji as two positions of a field. A value longer than its SAP field is cut to the length that SAP defines.

### Try a function before you use it

The help of every function lists its signature, inputs, possible results and examples. Type your own values
in **Try it** and the result appears below, calculated by the same code that runs your flow. **Help > Function
Reference** lists all functions with a search. For example, `compare('A', 'A')` is `0`, `compare('B', 'A')` is
`1` and `compare('A', 'B')` is `-1`.

## Manage the Resources folder

**Resources** in Project Explorer holds **Connections**, **Libraries**, **Lookup Tables**, **Shared Variables** and **Task Variables**. The number beside each folder counts its items. Click an item to open it. Right-click it for its commands, such as **Find References**. Project Search also finds libraries, lookup tables and variables by name. Studio offers to show where an item is used instead of removing it while something depends on it; for connections it warns first.

**Connections.** Right-click **Connections** to create a connection or to choose **Test All Connections**. Right-click a connection for **Test Connection**, **Duplicate** and **Rename**. A setting bound to an environment property shows the property's value and cannot be typed over; choose **Enter a value instead** to remove the binding. For PostgreSQL, a **JDBC URL** takes the place of Host, Port and Database name. Leave it blank to use those fields. **Test Connection** checks the unsaved settings with the active environment's values, and **Stop test** ends a slow one. FTP and SFTP tests sign in and open the working directory. Kafka tests use the same certificates and client properties as the activities. An SAP TID test checks that the storage file's folder exists and is writable. Closing a dialog with unsaved changes asks before discarding them.

**Lookup Tables.** Use **Rename** to change a table's name and every expression that uses it, or **Duplicate** to copy a table with its environment overrides. Select **Replace existing keys** before an import that should update entries. A row in an environment layer shows the common value it overrides. An entry you typed must be added or cleared before **Save tables**.

**Libraries.** Open an installed library to see its contents and where the project uses it. When the catalog has a newer release, **Update to** opens the version review for it. **Delete from catalog** removes a release you published or imported from this Studio; projects that use it keep their copy, and libraries supplied with Studio cannot be deleted. To publish again, open **Create a library** and choose the library under **Start from**. Studio fills in its exports and the next version number.

## Design XSD and JSON Schema files

In Project Explorer, right-click **Schemas** and choose **New Schema**, or
open an XSD or JSON Schema file from the project. Samples, Avro and other
documents open in the text editor.

To build a new schema by hand, open **Design**. Choose **XSD** or **JSON
Schema**, type the name of the root, press Enter, and add the fields one after
another.

**Quick create** makes a schema with little typing. Choose **XSD** or **JSON
Schema**, then type an outline, or paste a JSON, XML or CSV sample. The schema
appears next to it while you type. An outline has one field per line, and the
fields of a structure are indented:

```text
order
  @version?: string
  orderId: string(1..30)
  status: "NEW" | "PAID"
  lines+
    sku: string
    quantity: integer(1..999)
  note?: string  // Free text from the customer
```

`?` means optional, `*` a list, `+` at least one, `{2,5}` an exact range and
`@` an attribute. In JSON samples, values in quotes stay text. In XML and CSV
samples, a value with leading zeros such as `007` also stays text. Review
which fields are optional, because a sample shows only what it contains.

**Design** shows the schema as a diagram or a grid:

- Press **Enter** to add the next field, **Insert** to add one inside, **F2**
  to rename, **Delete** to remove, **Alt+Up** and **Alt+Down** to move, and
  **Ctrl+D** to duplicate. Names accept the outline notation, for example
  `price: decimal?`. Leave a new name empty to stop adding.
- Drag a field onto another to move it before, after or inside.
- **Properties** sets the type, how often a field occurs, its description,
  restrictions such as allowed values, lengths, ranges and patterns, a default
  value, and whether it may be null.
- **Share as type** turns a structure into a type that other fields can use.
  Changes to a shared type apply everywhere it is used.
- Dashed boxes are optional. Boxes with a second edge can repeat.
- **Default structure** selects the entry structure of an XSD. Each activity
  can still choose its own.

**Source** edits the text, with suggestions as you type or with
**Ctrl+Space**. The designer changes only the part you edit: comments and
parts that it does not know stay as they are. List and union types, wildcards
and imports are edited in Source.

**Example & test** makes an example document and checks a document against the
schema. **Convert** creates a new file in the other format and keeps the
original. Rules without a counterpart are left out, and Studio lists what to
review.

Studio checks the schema while you work, including the project files that it
imports. Select the problem count to go to a problem. You can save a schema
with problems after a confirmation, but not one that is incomplete XML or
JSON. An XSD with many hundreds of optional or repeating fields is fully
checked when you save.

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

## Delete and rename safely

Before Studio deletes a task, activity, loop, transition, connection, schema, environment, package, lookup table or variable, it searches the project for places that use it. If there are any, a pop-up lists them. Select a row to open the place, choose **Delete anyway**, or cancel.

When you rename an activity that other places use, Studio lists the references it will update. Confirm to rename the activity and update them, or cancel to keep the name. Places that Studio cannot change safely, such as a name inside a script or a name that two activities share, are listed for you to check. Names that already have a meaning in expressions, such as `input`, `last` and `vars`, cannot be used.

## Deliver messages later with a message store

Use a store when a target system may be down and the sender must not wait.

1. In the receiving task, add **Store Message** and answer the caller.
2. In a Timer task, add **Take Message** and continue only while `found` is true.
3. Deliver the message and call **Settle Message** with outcome `delivered`.
4. In the Catch path, call **Settle Message** with outcome `failed`.

After the last attempt, Take Message pauses the store, drops the message, or moves it to a fail store. The Control Plane shows each store under **Runtime operations > Message stores**. An operator can read a message, retry it, delete it, move it back and resume a paused store. Delivery is at least once: make the target accept a repeated message.

## Send only changed records

**Find Changes** compares a full list of records with the last confirmed run and returns `added`, `updated` and `deleted`. Deliver them, then add **Confirm Changes** with the `changeToken`. If the flow fails before that, the next run returns the same changes again. Clear **Report missing records as deleted** when the source returns only part of its records.

## Keep one golden record per customer or product

**Match Golden Record** links records from several systems to one golden record. Write one match rule per line; fields separated by a comma must all match. The first rule that finds a golden record wins. Uncertain records wait in quarantine, where a data steward links, creates or rejects them in the Control Plane under **Runtime operations > Golden records**. **Get Golden Record** also translates the ID of one system into the ID of another.

Message stores, changes and golden records are kept in one file on each runtime host. Instances on that host share it; instances on other hosts do not. The Control Plane pages need a Python application on a host-based Data Plane that was exported with this version of Studio.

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

## Run the Loop Operations sample

Open **Samples → Loop Operations**. Under **Tasks → Loop-Examples**, select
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

Select a loop’s gear icon and choose **Show data and functions** to inspect
task input, variables from enclosing loops, the current loop variables,
and earlier activity outputs. Use one-based bracket indexes to select a
specific item, for example `${Parse-Orders.orders.order[1].id}`.

These examples are subtasks so each can be tested independently. To deploy
one, call it from a Starter Task in your project. Use the engine-backed Python
archive for routing examples and sequential loops.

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

### Pass an intermediate document to a custom task

Use **AI Build → Pass an intermediate document to a custom task**. Define named HTTP or database steps and reference the producing step and field. For example, attach a source JSON sample containing customerId and orderId, then enter the following lines.

```text
Receive JSON from Kafka topic orders.in.
Customer: GET https://integration.example.org/customers/{customerId}
Customer returns JSON {"profile":{"id":12,"addresses":[{"zip":"12345"}]}}
Notify: POST https://integration.example.org/notify
Pass Customer.profile to Notify as input.
POST https://integration.example.org/orders
```

Use synthetic examples with no credentials. The response line describes the result structure for the designer. It does not replace a live response. Replace the example URLs and configure connections before running.

- Customer receives customerId. Notify receives the profile object and sends it as its HTTP body. An explicitly linked HTTP body that is absent or empty stops the request.
- Use **Pass request.customer to Notify as input** for an object inside the parsed source. Use **Pass Customer output to Notify as input** for the complete lookup response.
- Use **Use Inventory.rows.0.qty as Quote.quantity** for a SQL result bound to a URI or SQL parameter. Index zero selects the first row. Select a scalar for a URI parameter.
- A parallel task passes each branch its own fields. A dependent step waits for its producer. Circular references and dependencies within the same parallel block are rejected.
- Transformation can access the named results under enrichment. Publication keeps the transformed document. Attach the target contract and mappings when a different target structure is required.

Review **Call Sub Task → Input**, the called **Start**, and **MYPYUnit → AI Intermediate contracts** for generated checks. A field with no declared response shape may remain untyped. Supply a response example to describe nested fields. Explicitly configured task interfaces take precedence.

### Reconcile batch totals before delivery

Open **AI Build → Reconcile a batch before publication**. Attach a JSON or XML example or an XSD and include “Reconcile batch totals.” in the requirement. Review the inferred collection, amount and declared fields before applying the draft. Choose explicit paths for ambiguous fields, currency conversions or totals including tax and fees. Reconciliation sums the amounts supplied and does not calculate tax or convert currencies.

Example input

```json
{"lineCount":2,"total":"0.30","lines":[{"amount":"0.10"},{"amount":"0.20"}]}
```

Example requirements

```text
Host POST /orders using an HTTP Listener. Parse JSON.
Check the count of lines against lineCount.
Validate that the sum of lines.amount matches total within 0.01.
Send to Kafka topic orders.out.
```

AI Build inserts **Check Control Totals** in Validation. Filters run first. A mismatch follows the validation-failed branch and skips publication. Generated HTTP flows return 422 for this outcome. Review the balanced and mismatch fixtures in MYPYUnit. Generated routing tests use simulated external calls. Configure real connections before deploying.

For manual use drag **General → Check Control Totals** into a flow. Map Records to one array, then map Expected count, Expected total or both. Amount field is relative to each record, such as pricing.net. Leave it blank for numeric arrays or count-only checks. Values can be decimal text or numbers, including zero or negative amounts. Use decimal text for precision. Each value supports up to 38 significant digits and 18 decimal places. The absolute tolerance is inclusive and defaults to zero. Actual total and difference are returned as decimal text.

On mismatch defaults to Fail, raising ControlTotalError. Report returns valid, reason and errors for custom routing. A malformed amount identifies the first invalid record without printing its value. Empty batches reconcile against zero. This activity checks the current array. For multiple reader batches, use a separate whole-file check or accumulate totals before comparing with the trailer.

### HTTP connection retries and recovery

With OAuth2, a server can refuse a token before it expires, for example after a restart of the sign-in server. MINA then
requests a new token and sends the request once more, also a POST with its body or files, because an answer of 401 means
that the server did not process it. After a second 401 the activity fails.

For HTTP Request, REST API Invoke and SOAP requests, enabling respect for Retry-After prevents an early connection retry. If the server asks for a longer delay than the configured maximum, the activity handles the original response according to the configured status policy. Renewing a refused OAuth session does not use up a connection retry.

The connection circuit breaker allows one recovery request after cooldown. That probe does not retry or replay after authentication failure. Older requests still in flight cannot clear a newer failure. Healthy idle routes release their circuit entries. Activity-level retry settings remain separate from connection retries.

### Connections recover by themselves

Connections come back however long the other system was away or how old the connection is, so an application does not
need a restart. This applies in Run, in exported applications and in applications that the Control Plane deployed.

- **Listeners** (Kafka, Pub/Sub, EMS and other JMS brokers, SAP, RabbitMQ and AMQP, MQTT, files) check a quiet
  connection regularly, so a connection that a firewall dropped is noticed without any traffic. They try again without
  a limit on the number of attempts. **Intake controls** in the Control Plane shows *waiting: reconnecting* meanwhile.
- **Senders, database sessions, Redis and HTTP** check a kept connection before they use it again and open a new one if
  it is gone.
- Renewed certificates, tokens and changed server addresses are picked up while the application runs.
- If a password is refused, MINA tries more slowly so that the account is not locked, and continues once it is
  corrected.
- A write whose result is unknown, for example because the link broke while a database was committing, is reported as
  failed and is not repeated automatically. Messages that were not acknowledged are delivered again, so a job should
  tolerate a repeated message.
- For RabbitMQ and AMQP 1.0, **Host** accepts several hosts separated by commas. Each one is tried.

The log has one error when a connection is lost, a warning every five minutes while it is away, and one line with the
length of the outage when it is back. The defaults suit most systems. These environment variables change them:

| Variable | Meaning | Default |
| --- | --- | --- |
| `MINA_RECONNECT_INITIAL_SECONDS` | Wait before the second attempt; it doubles from there | 1 |
| `MINA_RECONNECT_MAX_SECONDS` | Longest wait between attempts | 30 |
| `MINA_RECONNECT_SIGNIN_SECONDS` | First wait after a refused sign-in; it grows to ten times this | 30 |
| `MINA_RECONNECT_LOG_SECONDS` | Time between warnings during an outage | 300 |
| `MINA_JMS_PROBE_SECONDS` | Time between checks of a quiet JMS or EMS connection; 0 turns them off | 60 |

### Multipart attachment names

HTTP Request and REST API Invoke expose the attachment name through RestOutputResponse.mimeEnvelopeElement.mimePart.fileName when supplied by the sender. Directory prefixes are removed. Treat this as untrusted metadata and choose the local output path separately.

### Tabular activity headers

Render Data treats dotted keys as literal column names unless nested records are enabled. For example, a single column named customer.id stays intact in flat mode.

Excel uses column numbers for blank headings, such as column2. Give each column a unique name. With nested headings enabled, avoid combining a field such as customer with customer.id. Excel reports the sheet and conflicting columns. Use positive whole numbers for row positions. Maximum rows is per sheet and zero reads all rows.

Transform accepts UTF-8 CSV with or without a byte order mark. Both streaming and in-memory inputs require nonblank, unique headers and the same number of fields in every row. Quote multiline values and use an explicit empty cell for a missing value.

### Empty and binary activity inputs

Write File accepts an empty Base64 mapping for a zero-byte file. A missing or null direct binary source stops a file or S3 write before it can overwrite existing data. If you map both text and empty binary content, choose Binary to write the empty file. Create CloudEvent stores raw bytes in data_base64. Parse CloudEvent accepts a structured JSON object, text or UTF-8 bytes. A binary event retains its Base64 field when read.

S3 Write Object accepts bytes, text, JSON or explicitly mapped Base64. Enable **Write only if the key does not exist** to prevent replacing an existing object. S3 Read Object checks the byte limit and verifies the downloaded size against ContentLength when available. Cloud limits and wait settings require whole numbers.

### Task context and command inputs

Get Process Context exposes a correlation ID in Run and Debug. An incoming correlationId or correlation_id takes precedence. A called task inherits its caller's ID when the mapped request omits both fields. Each Debug listener event without an ID gets its own. Checkpoint with process state enabled snapshots the current output, variables and context in memory for the execution.

External Command accepts UTF-8 standard input or raw bytes. Output encoding applies to stdout, stderr and the output file. Specify a positive timeout in seconds (default 300), supply environment variables as an object or comma-separated NAME=value pairs, and provide a nonempty token for token splitting. Invalid settings are checked before the process starts. When the timeout expires or the job is stopped, the command and every process it started are stopped.

### Data lifetime between jobs

Each root execution gets fresh task and activity output maps. Synchronous subtasks and branches can still use their current job's data. Job variables reset between deliveries. Application shared variables, durable watermarks and explicitly saved history retain their configured lifetimes.

When Debug returns to listening, the last completed result remains available for inspection. Idle expressions cannot read it as a live activity or task. Stop clears the live frames and result maps. An intake failure releases unconfirmed workflow-managed deliveries.

A cancelled JDBC connection attempt can take until the driver finishes opening before cleanup completes. A commit failure triggers a rollback attempt and the connection is closed. Idle critical-section locks are released when no caller holds or waits for them.

### Local message redelivery

In memory mode, a send captures the message at that point in the flow. Changing a delivered object does not change its contents on redelivery. When one job releases multiple unconfirmed messages together, they return to the front of each queue in delivery order. Confirmed messages stay removed. Separate jobs may finish in different orders. Live brokers apply their own delivery policies.

### Mapping messages and Kafka offsets

Messaging activities evaluate the input mapping once. Expression-like text inside the resulting message stays literal. In-memory AMQP queues are isolated by connection. Unconfirmed client deliveries return to that queue when the workflow ends.

Kafka Send accepts a mapped partition ID, including zero. Kafka Get accepts a partition and an absolute offset. Mapped values override configured ranges and seek positions. An offset alone uses the configured partitions or partition zero. Current uses the consumer group's stored position. Custom ranges allow up to 10,000 assignments across topics. The first record supplies the batch metadata. Use messages for individual records. Memory mode consumes queued records and cannot replay previously removed records.

### Choosing when a message is acknowledged

| Starter | Default | A failed job |
| --- | --- | --- |
| Kafka Receive | Commits the offset when the job succeeds | Reads the record again |
| Pub/Sub Subscriber | Acknowledges when the job succeeds | Gets the message again |
| EMS and JMS receivers | **Auto** acknowledges on receipt | Loses the message |
| EMS and JMS receivers set to **After job succeeds** | Acknowledges when the job succeeds | Gets the message again |
| MQTT Receive | **Auto** acknowledges on receipt | Loses the message |
| MQTT Receive set to **After job succeeds** | Acknowledges when the job succeeds | Gets the message again |

MQTT Receive also offers **Client**, which waits for **Confirm Message**. Both later modes need **Quality of service** 1, a **Client ID** and **Clean session** off, because the broker otherwise forgets the message when the connection closes. **MINA Review** reports a receiver without them.

Kafka **Enable auto commit** and Pub/Sub **Acknowledge on receipt** switch back to acknowledging before the job ends. New Kafka receivers have auto commit off. A project saved earlier keeps its own setting, so turn it off there if no record may be lost. A Debug session acknowledges on receipt.

A message that always fails is delivered again and again. Set a delivery limit or a dead-letter destination on the broker, or handle the error in the task.

**Running jobs at the same time.** Set **Consumer count** (Kafka), **Session count** (EMS and JMS) or **Jobs at the same time** (Pub/Sub). The limit is 32. With 1, messages are processed in order. On TIBCO EMS, also lower the queue's **prefetch** on the server when jobs are slow, because EMS gives each session several messages in advance.

**Kafka and Avro.** Choose **Avro Schema** as the serializer or deserializer and set the Schema Registry URL on the connection. MINA reads and writes the Confluent format. It uses registered schemas and does not register new ones.

**EMS and JMS message types.** Text carries text, JSON or XML. Bytes carries binary data, Map carries an object of simple values, and Stream carries a list. Received Map and Stream messages become an object or a list. MINA does not open Java Object messages, because that would run code from the message. Number and boolean properties keep their type in selectors.

**Durable topic subscribers.** Turn on **Durable subscriber**, enter a subscription name, and set a **Client ID** on the connection. Messages published while the application is stopped are then delivered when it starts.

**Values longer than their SAP field.** Post IDoc, IDoc Renderer and IDoc Reader have the option **Value longer than its SAP field**. **Cut and warn**, the default, sends the shortened value and names the segment, the field and both lengths in the job log. **Fail** stops before the IDoc is sent. RFC and BAPI parameters are not checked.

**SAP tables inside structures.** Map a list where the function expects a table, at any level. MINA fills table parameters declared under Tables, Import or Changing.

### Confirming a batch of messages

For Kafka manual acknowledgement or Pub/Sub client acknowledgement, map the receiver's **Batch acknowledgement handles** (`ackIds`) to **Confirm Message → Multiple acknowledgement handles** after successful processing. For a single message use `ackId`. Confirm each handle once. A blank, repeated or unknown handle fails validation before the first confirmation in that list. A provider failure can still occur after other confirmations have succeeded.

Kafka advances each partition only through consecutive confirmed deliveries in that batch. If the third delivery is confirmed first, it waits for the earlier deliveries. An unconfirmed gap can cause later records to be delivered again. Make downstream writes idempotent. On job cleanup, unconfirmed Pub/Sub deliveries are released for redelivery and manual Kafka consumers close without committing past gaps.

**Split Records** accepts a whole batch size from 1 through 10,000. A blank size defaults to 100. **Sleep** accepts a finite nonnegative duration in milliseconds, seconds or minutes. Message and correlation keys can include the number zero. To inspect failed messages without their bodies or error text, enable **Metadata only** in Replay Messages.

### Join and compare record batches

Open **Samples → Projects → Join Records and Compare Record Sets**. Run or debug **Reconcile-Orders** with `{}`. Both left joins attach customer tiers before comparing by `record.id`. Inspect End for inserted order 104 (unmatched customer), updated order 101 (quantity 1 to 3), deleted order 102 and one unchanged order (103). Two current orders matched customers.

To test your own batches, supply `previousOrders`, `currentOrders` and `customers` as arrays in the initial JSON. Each order needs a unique `id` and a `customer` key. Customers use `id`. Omitted arrays use the sample task variables. Supply `[]` for an intentionally empty snapshot. The same customer list enriches both snapshots.

Select **Run-Order-Demo** as the one-shot starter when packaging. It includes the Reconcile-Orders subtask automatically. For large test inputs, export the sample as Engine Python and run `python join-compare-orders.pympkg --task main --input-file orders.json` with the actual archive filename. Use a UTF-8 JSON file with the three arrays. This option also works with `--qualify-task`. Use either `--input` or `--input-file`. The file avoids command-line length limits and still loads the full batch in memory.

Open **Samples → Tools** and click **Try Example** on **Record Join Preview** or **Record Set Diff**. Edit the sample JSON and run it to copy the output. Both tools send data to the configured Studio backend. Preview limits are 250,000 input characters and 1,000,000 output characters.

- **General → Join Records** enriches orders using a customer list. Map the order array to Records and the customer array to Reference rows. Set Record key to `customer.id` and Reference key to `id`. Each joined item contains `record` and `match`. Left keeps missing matches as null. Inner skips those pairs. Route on `unmatchedCount` in either mode. Many orders may reference one customer, but each reference key must be unique.
- **General → Compare Record Sets** takes two complete snapshots with unique keys. Map Previous snapshot and Current snapshot. Use `inserted` for new rows, `updated` for before/after pairs and `deleted` for removed rows. Check `unchangedCount` for rows without changes. Object field order is ignored and array order matters. A partial snapshot can report false deletions.

Keys default to `id` and support dotted paths. String and numeric keys are distinct. Use strings for identifiers with leading zeros or high precision. Null, blank, missing and duplicate reference or snapshot keys raise InvalidInputException. These activities work in memory. Keep batches bounded, especially when many records match a large reference row.

### Generate business rules and document mappings

Write one instruction per sentence. For example, use these instructions with a shipment schema.

```text
Read the data from GCP Pub/Sub topic name: shipments.in.
Subscription ID: shipments.worker.
If lines.unitCost is below 5 then filter the record otherwise process it.
Use the Kafka topic name which is shipments.out.
```

Use field names from your own schema. For example, a separate rule could say “Process the request only if isHazardous is false and warehouse_code is NY.” Unambiguous labels can match camelCase, underscored and hyphenated names. Qualify ambiguous paths with their parent names. Quote multiword literal values. A matching item in a repeating collection filters the whole request. Use the Condition column on a Filters worksheet for workbook rules.

The Pub/Sub subscriber needs the subscription associated with the topic. Studio shows the source topic for reference. Review the subscription ID and broker connections before running. AI Build does not provision brokers.

With selected XSDs, inspect the generated Start and Call Sub Task mappings for the document root. The transformation returns the target document for Publication. A direct root binding copies the subtree including repeated children. Existing projects retain their configured mappings. Generate a new draft to review revised bindings.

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
Transformation → Publication**. Publication starts with the output of Transformation.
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
Choose **Create sample** to fill in an example instead. It follows the JSON
source schema, or holds the fields that your mappings read when there is no
schema. Change the values as needed; **Reset** brings the saved input back.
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

AND and OR accept two to eight boolean arguments and evaluate only as far as required. NOT accepts one. AI Build creates only referenced tables in **Resources → Lookup tables**. The workbook is unnecessary at runtime. Each worksheet supports 5,000 entries and the combined generated tables must fit in 1 MiB.

Optionally add an **Environment** column after Value. Blank and * define common values. Use local, dev, qa, pre or production for overrides. A key can appear once in each environment. The source example runs locally for each supplied profile when no separate mapping test input was supplied. This exercises the generated transformation without contacting any deployed environment.

For a workbook-free example attach source JSON `{"status":"A"}` and target JSON `{"label":"Active"}`. Enter the following lines in AI Build.

```text
Host POST /orders using a REST receiver. Parse JSON. Transform the request and return JSON.
Lookup table Codes: {"A":"Active","I":"Inactive"}
Lookup table Codes for qa: {"A":"Test"}
Map field status to label using look up in Codes, otherwise return "Unknown"
```

The common result is Active, the QA result is Test and an unmatched key returns Unknown. Omitting the fallback makes the lookup strict. You can also use the same plain-English rule in the Transformation Rule column. Quote text defaults, including numeric-looking identifiers. Use distinct names when defining separate tables. Studio blocks a conflicting table in the current project so you can resolve it before applying the draft.

In **DataCompose → Map & Test → Lookup tables and execution limits**, choose or create a table, enter individual pairs or paste two columns without headers, and select the value type. Search to preview an exact match. A duplicate key stops the entire paste. Run the mapping again after editing. In the visual mapping dialog, use **Save mappings** to keep your edits. The advanced JSON editor remains available for complex values.

In DataCompose or another activity input, use `requireLookup(${input.sku}, "Products")` to raise an error or `lookupTable(${input.sku}, "Products", "Unlisted")` to supply a default. Existing `lookupTable` expressions without a fallback still return null for missing keys.

Use **Resources → Lookup tables** to share translations across DataCompose, End, Call Sub Task and other activities. Existing activity-local tables take precedence. Use Control Plane to override deployed project entries. An unknown table name raises an error even when a fallback is supplied.

Input expressions evaluate only the selected branch of `ifThenElse`. Both `default` and `coalesce` stop at the first value that is neither null nor an empty string. For example, `coalesce(${input.description}, requireLookup(${input.sku}, "Products"))` only checks the table when the description is absent or empty. Zero and false are valid values.

#### Deliver individual records or batches

In **AI Build**, expand **Send individual records or batches** and try this prompt.

> Receive JSON from Kafka topic orders.in. Publish each item in orders in batches of 25 to GCP Pub/Sub topic orders.out.

With 53 orders, Publication sends three arrays of 25, 25 and 3 records. Without “in batches of 25”, each send carries one record. DataCompose For Each builds a collection inside the document. A separate Iterate loop in Publication controls the number of outgoing messages. A repeating field alone keeps the document together.

When mapping with a workbook, specify the **target** collection. For example, map `lines.qty` to `shipment.items.net` with `ROUND(${lines.qty} * ${lines.price}, 2)`. Add a worksheet named **Delivery Plan** with one instruction.

| Collection | Batch Size |
| --- | --- |
| shipment.items | 25 |

Use a dotted path without indexes and a whole number from 1 through 9999. A blank size means 1. With the worksheet, simply say “Send to GCP Pub/Sub topic orders.out.” Alternatively, omit the sheet and say “Send each record in batches of 25 to GCP Pub/Sub topic orders.out.” AI Build can infer one unambiguous outer target array. Name it explicitly when several exist. Conflicting instructions stop generation.

Use one Kafka, Pub/Sub, EMS, JMS or RabbitMQ destination and a structured array. Nested arrays inside each record travel with it. Flattening across multiple repeating parents, rendering before splitting and conditional multi-destination publication require a separate design. An empty array skips sends. A missing or non-array value fails the generated loop.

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
**Transformation** column blank for copies. A rule column titled **Rule**,
**Mapping Rule**, **Logic** or **Transformation Logic** is read the same way
when the worksheet has no **Transformation Rule** column.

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
