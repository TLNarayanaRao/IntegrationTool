# Tasks, Sub Tasks and properties

A project consists of tasks. A task is a flow of activities on one canvas.

- A **Starter Task** begins with an activity that waits for an event: an HTTP request, a message, a file or a time.
- A **Sub Task** begins with **Start** and ends with **End**. Other tasks call it with the activity **Call Sub Task**.

Use Sub Tasks for logic that several tasks need, and to keep each canvas small.

## Create a task

Right-click **Tasks** or a package and choose **Create Task**. Enter **Task name** and **Task package**. For a starter, choose **How the task starts**: **Called over HTTP**, **On a schedule** or **When something arrives**. A task can have only one starter.

Select **Start** to describe the input of a Sub Task and **End** to describe its result. Then add the activities between them and connect them.

To call a Sub Task, drag it from the Project Explorer onto the canvas, or add **Call Sub Task** and choose the task on **Configuration**.

## Input and output

A Sub Task has an input structure and an output structure, like a function.

1. Select **Start** and open **Configuration**. Under **TASK INPUT INTERFACE**, choose a project schema or an inline schema in **Input schema**.
2. Select **End**. Under **TASK RETURN INTERFACE**, choose the schema of the result. On **Input**, map the result.
3. In the calling task, select **Call Sub Task**. Its **Input** tab shows the input structure of the Sub Task as target fields. Map them.
4. Later activities of the calling task read the result from **Call Sub Task**, for example `${Check-Order.status}`.

Start has no **Input** tab: the calling task maps the values on its **Call Sub Task** activity. A Start that already had
mappings which change the input keeps running them. Its Configuration lists them with a button to remove them.

| Tab of Start | Content |
| --- | --- |
| **Configuration** | The input structure, the names of the properties that callers send, and old mappings with **Remove these mappings** |
| **Output** | The task input fields and **Properties from the caller** |

### XSD structures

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

## Sub Task properties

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

### Example

The task **Receive-Order** calls the Sub Task **Store-Order** and wants the order number in every log line.

| Call Sub Task > Input | Mapping |
| --- | --- |
| **order** | `${Parse-Order.order}` |
| **Property 1 > Name** | `orderId` |
| **Property 1 > Value** | `${Parse-Order.order.id}` |

In **Store-Order**, a **Log** activity uses `concat("Stored order ", ${context.properties.orderId})`. Sample log: `Stored order SO-1001`.

### Questions

- **Property or input field?** Use an input field for data that the Sub Task works with. Use a property for information about the call, such as a business key or the name of the source system.
- **Property or environment property?** `${context.properties.orderId}` is sent with one call. `${properties.orders.host}` is a setting of the environment. They are separate.
- **Where are the names checked?** Nowhere at run time: a name that was not sent is empty. **MINA Review** compares the names that Studio can see. It cannot see a name that an expression calculates.
- **Do they reach a spawned Sub Task?** Yes, they are sent with the call.

## Call a Sub Task

- By default the caller waits. The result of End becomes the output of **Call Sub Task**, and a fault of the Sub Task follows the error path of the caller.
- **Spawn** starts the Sub Task as its own job. The caller goes on at once and gets only an acknowledgement.
- **DYNAMIC SUB TASK ROUTING** chooses the target while the task runs. Enter an expression for a task ID or name, for example `${properties.orders.handler}`. The selected Sub Task is used only when the expression is blank. A name that does not exist fails with `TASK_NOT_FOUND`.
- If two packages have a Sub Task with the same name, use the task ID or the qualified name, such as `Orders/Validate`.

A deployment package contains the selected Sub Task. If the routing expression is one environment property, the package also contains the Sub Task that the property names in each selected environment. With any other expression, select a Sub Task as well. Other possible targets are packaged only when something else calls them.

A Sub Task cannot call itself without end. Studio warns when calls lead back to the same task, and a job stops with a `TASK_RECURSION` fault after 100 nested calls.

**Insights > Call Map** shows which task calls which Sub Task, and Sub Tasks that no Starter Task reaches.

## Test a Sub Task

1. Choose **Run > Test Subtask**, or right-click the task and choose **Run Task** or **Debug Task**.
2. Choose the **Environment**.
3. Under **Input source**, choose **Start fields** to fill in a form. You can also paste or load JSON or XML, or choose **No input**. **Fill example** makes an example from the schema. **Omit** leaves a field out.
4. Enter **Properties from the caller** when the Sub Task reads them, for example `{"orderId": "42"}`.
5. Select **Run Subtask test**.

The Sub Task runs with its real connections. To run it without them, choose a suite in **Debug with mocks**, or use [MYPYUnit](MYPYUNIT.md). A MYPYUnit case has **Start input** and **Properties from the caller (optional)**, and **Record a case** makes a case from one real run.

An exported Python engine contains the same tasks. Its input and property rules are the same as in Studio. See [Engine Python export](PYTHON_EXPORT.md).

## Task Variables

A Task Variable holds a value while one task runs, for example a counter or a collected list. Read it with `${vars.total}`.

### Declare a variable

1. Open **Resources → Task Variables → Manage task variables** and select the **Owning task**, or use **Task Variables** on the canvas toolbar.
2. Select **Add variable** and enter a name.
3. Choose a **Data type**. To describe the structure, select a file under **Schema** instead.
4. Enter the initial value. **Use sample value** takes it from a JSON or XML sample.
5. Select **Save variables** and save the project.

| Data type | Initial value |
| --- | --- |
| **String** | Plain text without quotes |
| **Integer**, **Number** | A number. **Number** also accepts decimals |
| **Boolean** | true or false |
| **Object**, **Array** | JSON, for example `{"count": 0}` |
| **Any JSON value** | Any JSON, also `null`. The type is not checked |
| With an XML or XSD schema | XML text. An XSD with several roots lets you choose one |

The schema checks the initial value and every later change. Its fields appear in **Assign**, **Get Task Variable** and **Data → Task and Loop Variables**.

### Use a variable

- **Assign** changes a variable. Choose it in **Task variable** on **Configuration**. A value of the wrong type is refused: an Integer accepts `7`, but not `"7"` or `true`.
- **Get Task Variable** returns the value in its type. You can map a default on **Input**.
- Every job and every call of a Sub Task starts with the initial values. Send values to another task through its input, its properties or a Shared Variable.
- Branches that run in parallel get their own copy. A change in one branch ends with the branch.
- To keep details of a fault, use **Assign** on the error path. The fault is also in `${context.error}`. If you declare a variable named `error`, `${vars.error}` is that variable.
- In Debug, open **Variables** to see the values of the active task and thread.

### Change a variable

The window shows which activities use each variable. If you change its name and save, the references change too. Undo brings the old name back. Studio does not remove a variable that is in use. A list of more than five variables has a search box, and the copy button makes a duplicate. **Validate Task** reports a missing schema, and variable activities without a selected variable.

### Local variables of a loop

**Local variables** on a **Scope** loop start with the loop. Inside the loop, a local variable hides a Task Variable with the same name. The earlier value returns when the loop ends. The same is true for the accumulator of a loop. Python exports support local variables; use the engine-backed format for scopes with fault handlers.

## Shared Variables

A Shared Variable passes a value between tasks.

| Scope | Who shares the value | When it ends |
| --- | --- | --- |
| **Job** | The tasks and branches of one job, with the Sub Tasks that the job waits for | With the job. A new event, a new run and a spawned Sub Task start with empty Job values |
| **Application** | All jobs of the project in one environment and one running process | When the application stops or the project is deleted. After a restart, and in another worker process, the initial values apply |

### Declare and use

1. Open **Resources → Shared Variables → Manage shared variables** and select **Add variable**.
2. Choose the **Scope**, then **Constant (no schema)** or a JSON, XML or XSD file of the project.
3. Enter the initial value, or use **Use sample value**. Select **Save variables**.
4. In **Set Shared Variable** and **Get Shared Variable**, choose the declaration in **Shared variable resource**. It decides the scope of all activities that use it.

- The initial value applies until **Set Shared Variable** stores another one. A new value is checked against the schema first.
- **Get Shared Variable** has no input fields. The value is on its **Output**.
- The two scopes can have variables with the same name.
- Older activities that name a variable and a scope without a declaration still work. When you save Shared Variables, Studio links the ones that match.
- After you change an Application declaration, the next execution starts that variable from its new initial value. Executions that are running keep the old one.
- In Debug, **Variables → Shared Variables** shows both scopes. The Activity Test Bench works with a copy.
- Keep the files that an XSD imports in the project. JSON Schema references can use a path inside the project or the ID of another schema. Exported Python engines contain what they need.
- A published library brings its Shared Variables with it. Their values are separate from the values of the project.

If branches that run in parallel call the same Sub Task, read each result from its own **Call Sub Task** activity.

### Try it

In Studio **Samples**, open **Shared and Task Variables** and select both
**Run-North-Job** and **Run-South-Job** in Run or Debug. The two timers fire once
in **local** with built-in inputs. Each job calls **Inspect-Batches** twice in
parallel. Check each job's End output for the caller's Job code, the other
job's Application status, and the positions of lines inside their batches.

### Long numbers

An environment property of type `long`, `integer` or `json` keeps every digit, also above 9007199254740991.
A `number` property is a decimal number of about 16 digits. Studio refuses a longer whole part, such as
`12345678901234567.89`, instead of rounding it; use the `string` type for such a value. The same
applies to the initial value of a task or shared variable.

## Tracked fields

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
