# AI Build guide

**AI Build** makes an editable integration from a description in plain English. Attach schemas, samples and mapping workbooks to get complete mappings. You review the draft before Studio changes the project. Nothing is saved, run or deployed by itself.

Without a configured model, the local builder recognises activity names and common patterns. With a model, broader descriptions work. Keep passwords and personal data out of the description.

## Start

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

### Requirement examples

**Requirement examples** has ready descriptions, such as an Excel mapping or a file transfer. Search by the name of a system, select **Use this example**, and change the names and rules.

### Check how AI Build reads the text

**Explain my understanding** shows the reading before anything is built: sources, destinations, trigger, rules, field mappings, errors and retries.

1. Correct what is wrong, and add or remove rules and mappings.
2. Answer **Questions before building** and select **Apply answers**.
3. Select **Build from this understanding**. The build follows the corrected reading, not the text.
4. Under **Refine with a follow-up instruction**, type a change such as "change the schedule to hourly". The draft is built again, and **Draft impact** shows what was added, removed and changed.

If a rule reads the wrong field, choose the right one under **Fields used by the rules** and select **Use these fields and test again**.

## Autonomous developer

**Autonomous developer** plans the integration, builds it, runs the generated MYPYUnit tests in Run and Debug with mocks, and repairs failures. **Improve this project** does the same for a change to an existing project. It runs the existing tests before and after the change and reports regressions.

- **Quality** gives a score, and **Ready to deploy** or **Review before deploying**.
- **Assumptions** lists the choices that it made where the text left something open. Type a better answer and select **Rebuild with my answers**.
- **Production hardening** lists added safeguards. Each one is kept only if every test still passes.
- **Environment properties to supply** lists the values that you must enter.
- **Download delivery package** holds the project package, the Python engine export, a runbook, the test report and a change summary. It never contains secrets.
- **Apply draft** puts the result into the project. Nothing is saved or deployed before that.

If the project changes during the run, start a new run before you apply.

## Generated stages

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

Open each subtask's **Start → Configuration** to see its input structure and
**Output** to see the fields that later activities can read. A mapped object
carries all its child fields. Publication's Start emits the transformed value.
**Initial task input** in **Data** still includes the original parsed request.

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

## Rules: filters and validations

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

### Rules on nested fields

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

## Design files and mapping workbooks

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

Use **Add samples for local mapping or rule tests** to check up to five JSON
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

### Review a workbook mapping

Use **Mapping review** in the design preview to search the source and target paths, original transformation text, and row numbers. The editor shows 30 matches at a time. Enter expressions as text in the Transformation Rule column. Excel formulas that begin with an equals sign are rejected.

| Source | Target | Transformation Rule |
| --- | --- | --- |
| first | buyer | `CONCAT(TRIM(${first}), " ", ${last})` |
| amount | tier | `IF(${amount} >= 1000, "PRIORITY", "STANDARD")` |
| lines.qty | items.net | `ROUND(${lines.qty} * ${lines.price}, 2)` |

Supported functions are IF, CONCAT, COALESCE, UPPER, LOWER, TRIM, ROUND, ABS, NORMALIZE and FORMATDATE. Use quoted strings, boolean values, comparisons and arithmetic inside expressions. ROUND uses half-to-even rounding with 0–12 decimal places. Include the Source field in each calculation. For repeated records choose a Source field at the same repeating depth as the target. You can use other fields from the current item, an enclosing record or the root. Unrelated arrays require an explicit join before mapping.

### Build a flow from one workbook

In **AI Build**, expand **Build a flow from one Excel workbook** to download the example. Attach the workbook under **Add design files** without attaching schemas. Choose **Build from workbook**. A blank requirement produces a reusable transformation locally. To generate a starter and publication instead, describe the endpoints, for example “Receive orders from Kafka topic orders.in. Publish to GCP Pub/Sub topic orders.out.” Configure actual connections before live use.

Each mapping row needs **Source**, **Target** and **Transformation Rule**. Use dotted JSON paths with `[]` for each repeating record, such as `lines[].qty` and `shipment.items[].units`. Use consistent paths throughout the workbook. Each field used in a calculation must be declared in a source row. Optional **Source Type** and **Target Type** accept string, integer, number and boolean. Without a declared type, Studio uses the sample cell type or the copied field's type and reports defaults to string.

Complete **Sample Input** for every source field to run the mapping automatically with one example per repeating record. Complete **Sample Output** to compare the entire result. Use synthetic data and literal cells. A mismatch blocks Apply. Review inferred schemas, mapping rows and generated tests before applying. Use explicit contracts for XML, scalar arrays, required fields and detailed validation constraints. Existing Filters, Validations and lookup sheets can accompany the mapping.

### Translate codes with lookup sheets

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

In DataCompose, tables are edited under **Resources → Lookup Tables**. Run the mapping again after you change one.

In DataCompose or another activity input, use `requireLookup(${input.sku}, "Products")` to raise an error or `lookupTable(${input.sku}, "Products", "Unlisted")` to supply a default. Existing `lookupTable` expressions without a fallback still return null for missing keys.

Use **Resources → Lookup tables** to share translations across DataCompose, End, Call Sub Task and other activities. Existing activity-local tables take precedence. Use Control Plane to override deployed project entries. An unknown table name raises an error even when a fallback is supplied.

Input expressions evaluate only the selected branch of `ifThenElse`. Both `default` and `coalesce` stop at the first value that is neither null nor an empty string. For example, `coalesce(${input.description}, requireLookup(${input.sku}, "Products"))` only checks the table when the description is absent or empty. Zero and false are valid values.

## Delivery and routing

### Send single records or batches

In **AI Build**, expand **Send individual records or batches** and try this prompt.

> Receive JSON from Kafka topic orders.in. Publish each item in orders in batches of 25 to GCP Pub/Sub topic orders.out.

With 53 orders, Publication sends three arrays of 25, 25 and 3 records. Without “in batches of 25”, each send carries one record. DataCompose For Each builds a collection inside the document. A separate Iterate loop in Publication controls the number of outgoing messages. A repeating field alone keeps the document together.

When mapping with a workbook, specify the **target** collection. For example, map `lines.qty` to `shipment.items.net` with `ROUND(${lines.qty} * ${lines.price}, 2)`. Add a worksheet named **Delivery Plan** with one instruction.

| Collection | Batch Size |
| --- | --- |
| shipment.items | 25 |

Use a dotted path without indexes and a whole number from 1 through 9999. A blank size means 1. With the worksheet, simply say “Send to GCP Pub/Sub topic orders.out.” Alternatively, omit the sheet and say “Send each record in batches of 25 to GCP Pub/Sub topic orders.out.” AI Build can infer one unambiguous outer target array. Name it explicitly when several exist. Conflicting instructions stop generation.

Use one Kafka, Pub/Sub, EMS, JMS or RabbitMQ destination and a structured array. Nested arrays inside each record travel with it. Flattening across multiple repeating parents, rendering before splitting and conditional multi-destination publication require a separate design. An empty array skips sends. A missing or non-array value fails the generated loop.

For selective retries, add a separate sentence such as “Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.” Use fixed or exponential backoff and up to ten fault conditions. Conditions match the fault type or code raised by the connector. Verify which faults the real destination raises. Open **MYPYUnit → AI Retry checks** on eligible single-send flows to see final-attempt recovery, excluded faults and simulated waits. See [Resilience Lab](MYPYUNIT.md) to generate more outage tests.

Studio Router designs add Catch and Rethrow when no explicit handler exists. Processing failures bypass success confirmation. A retry or source redelivery can replay earlier batches. Use stable record keys and an idempotent consumer. Review the connection settings and inspect **AI Delivery checks** and **AI Failure checks** before connecting live systems.

### Confirm after delivery

Add `Delivery policy: confirmed` to a flow with one linear delivery path. The draft then waits until Kafka or Pub/Sub has confirmed the message, and acknowledges the EMS or JMS queue message last.

### Route a transformed message by business rules

Put a delivery decision on its own line after the input and mapping instructions. For example:

```text
Host POST /orders using a REST receiver. Parse JSON.
Skip orders when status is CANCELLED. Amount must be positive.
Use source schema "source.json" and target schema "target.json" with workbook "mapping.xlsx".
If amount is at least 1000, send to Kafka topic orders.priority, otherwise send to GCP Pub/Sub topic orders.standard.
```

The single decision in Publication reads the original parsed request. Each branch sends the transformed document. Use two named Kafka or Pub/Sub topics, EMS queues or topics, JMS queues or RabbitMQ queues. The destinations can share a broker. Review the generated success condition and otherwise links, then configure the connections. **AI Router checks** uses mocks to verify that each reachable accepted branch calls one destination and skips the other. The sample mapping preview runs DataCompose on the supplied sample.

## Intermediate documents and totals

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

## Choose activities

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

### Build Catch

Choose **AI → Build Catch**. Matching fault entries from the current task’s available execution logs come first. Other suggestions use explicit throws, activity contracts, configured retries and the number of affected activities, including called tasks. These rankings are estimates. Search by task, activity or exception and use **Top 3** for a starting selection. **Handle selected** adds mapped Catch and Throw routes before any catch-all handler. Connected handlers stay in place. Cancel leaves the flow untouched.

## Test the result

Try “Ingest orders from Kafka topic orders.in, parse JSON, then push the validated orders to GCP Pub/Sub topic orders.out. Retry publication twice every 0 seconds.” Review the generated source and destination, then configure the connection details before live use. The retry instruction applies to eligible outbound Publication activities. Select retry counts that fit the destination’s duplicate handling.

After applying the design, open **MYPYUnit → Project suite → AI Router checks**. The suite uses synthetic mocks for transport, parsing and transformation. It checks the Router call, ordered stage execution, outbound calls and acknowledgement order. Filtered and invalid cases verify the rejection status and skipped Publication. The generator includes these paths when it can infer passing fixtures. Short publication retries can also generate a simulated failure followed by success. Review the preview for missing fixtures. Use the mapping preview for actual transformation outputs.

## Project insights

**Project insights** in the AI Build window describes the open project. The results are calculated in Studio. Nothing is sent to an AI provider, and secrets are not shown.

| Insight | Use |
| --- | --- |
| Explain | Describes the steps, branches and error handling of the project |
| Acceptance criteria | Paste the requirement. Shows which acceptance criteria are covered, and by which tests |
| Change impact | Enter a field such as `customer.id`. Lists every place and test that uses it |
| Volume & latency | Enter **Messages per day**. Estimates calls and duration |
| Fix a failed run | Paste the fault, or select **Use the latest**. Suggests fixes for the failing activity |
| Design document | Creates a document that you can download as Markdown |
