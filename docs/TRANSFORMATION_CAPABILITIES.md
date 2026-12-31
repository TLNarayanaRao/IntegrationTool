# Transformation and mediation capabilities

The DataCompose remains the transformation activity. General activities provide
durable message composition and recovery without reintroducing Mediation.

## DataCompose schemas and suggestions

Choose **Test cases** inside AI-assisted DataCompose to save named sample input
and expected output pairs for the current activity, then run one case or all
saved cases against the current mapping. Use synthetic data. Cases are saved
in local Studio browser storage and are scoped to the project, task, and activity.
Studio preserves the sample text when you save and reopen DataCompose. It sends
JSON samples as entered so large integer IDs reach the test runtime exactly.
JSON comparisons ignore object key order, preserve array
order, and compare numbers without rounding. XML and text comparisons ignore
only outer whitespace.
The test uses the mapping's output format. Leave the expected output blank to
test an empty text result. Enter `null` to expect a JSON null result.

### Select one XSD structure

After choosing a project XSD, use **Target structure** to select one global
element or named complex type. The Input and Output trees show only that entry
and its descendants. A named complex type receives a document wrapper named
after the type; choose an existing global element when its published XML root
name is required. Source schemas and named source views have the same selection.

This selection is also available for task input/return interfaces (including
Call Sub Task), Parse/Render XML, JSON and Data contracts, and HTTP/REST request
and response schemas. Each activity retains its own choice when saved,
reopened, run, debugged or exported as either Python archive format.

Selected project schemas display their filename and structure controls instead
of a populated XSD textbox. **Edit inline schema** explicitly opens inline
content editing. Opening an existing schema resource starts on **Schema
Structure**; **XSD Source** remains available for deliberate source editing.

MINA retains the original declarations for changing selections and resolving
references. Its selection metadata is a namespaced XSD annotation attribute;
validation compiles the selected declaration and its dependencies. Unselected
entry roots are excluded from the mapping tree and generated API schema.
Missing types used by the selected structure remain validation errors.

The DataCompose supports multiple named views of one source, each with its own
schema, optional XSD complex type, and occurrence range. Keep schema files
at their project-relative paths when importing or editing the contract.
The DataCompose resolves imports and includes from project assets. A repeating element
stays an array in the structured result even when the generated XML has one
occurrence; the XML itself retains the original element structure.

In **AI-assisted DataCompose → AI mapping options**, choose **Exact names** or a
similarity strategy. Select a source or target branch to limit matching to
that branch, then set each side's search depth from 1 to 10 (default 4).
Leave a side on **Entire schema** to search all fields on that side. Existing
manual mappings are preserved.

### Drop a repeating structure

On DataCompose **Input**, drag a repeating complex source onto a repeating complex target and choose **Finish** after selecting a mapping mode:

- **Make a copy of each** copies the whole collection. The target shows one **[Copy-Of]** row with its source expression and hides the children. Existing child mappings in that occurrence are replaced. Clear the copy to show the children again. Use this when the source items already match the target structure.
- **For each** adds a **[For-Each]** row for the collection and keeps the item and its children visible. Matching paths are filled in without regard to case. Children display expressions relative to the current item, such as `Name` or `Address.City`, and remain editable.
- **SmartMap** builds an editable loop and also matches child paths that differ by underscores or hyphens. Ambiguous matches are left unmapped.

The same three choices are available on other activity **Input** tabs and in **Edit mappings** when both structures expose repeating records. This includes **Call Sub Task** inputs and **End** return mappings when the task has a schema. Drops onto simple fields still map the value directly.

To add another source for a repeating target, right-click the row and choose **Duplicate mapping**. This works in DataCompose and other activity Input editors, including **Call Sub Task** and **End**. You can duplicate an unmapped repeating field too. The new occurrence starts with empty bindings. Drop a different collection onto it and choose a mapping mode for complex records. The original keeps its source and child bindings. At runtime the original items come first, followed by the configured duplicates in order. An occurrence with no source adds no items.

Right-click a complex element and choose **Delete mapping** to clear its binding and all mappings below it, even when only its children are mapped. Nested repeating occurrences within that branch are cleared too. The schema structure stays available for remapping. This works in DataCompose and other activity Input editors, including HTTP responses, Call Sub Task and End. Deleting a duplicate occurrence keeps the original and sibling occurrences unchanged.

Use **Map & Test** to check the generated result before running or exporting the flow.
For visual mapping rules, one test run lists up to 100 individual rule errors
with the target path, source expression, and any configured functions. A path
such as `items[1].amount` points to the first item in a repeating structure.
A missing or null value passed to a numeric function appears beside the
affected target. Fix the source expression or supply a fallback, then run the
test again. If the configured mapping error policy skips a field or uses null,
the test shows the diagnostic alongside the recovered output. Malformed JSON
reports the input line and column. Non-finite calculated numbers, such as
`NaN` or infinity, appear as errors on their target fields.

### XML expressions and bindings

In any activity's **Input → Functions → XPath functions**, choose XPath 1.0 or 2.0,
expand a category, select a function and fill its XPath arguments. Quote text
arguments, for example `'text'`; XML paths and numeric expressions need no text
quotes. Drag the prepared expression onto a target. Type a function prefix in a
field for XPath suggestions. DataCompose has additional XML source/namespace settings;
other inputs can pass an explicit XML source with `xpath2("expression", ${input.xmlString})`.

The designer includes the complete supported catalog even when the runtime
palette request is unavailable: 49 XPath 1.0 signatures and 201 XPath 2.0
signatures, including overloads. Categories include strings, regular
expressions, numbers, sequences, booleans, date/time, nodes/namespaces, URI
encoding and XML Schema constructors. The general DataCompose functions remain
available in the same Functions tab.

The **XPath expression builder** offers the same categorized inventory, search,
argument labels and descriptions. **Expression XPath version** selects the
version for that field; applying it saves an explicit `xpath1(...)` or
`xpath2(...)` expression. Existing fields keep their saved XPath versions.
Use operators such as `+`, `-`, `*`, `div`, `mod`, `=`, `!=`, `<` and `>` directly
in the expression. Functions that retrieve external documents or collections
are not exposed by this offline runtime.

In DataCompose **Configuration**, choose the XPath version and expand **XML
expressions and runtime binding**. Set the XML source to a mapping path such as
`${last.xmlString}`, or leave it empty to use the previous activity's XML
output. Add namespace prefixes and variables as JSON objects. For example,
`{"ord":"urn:orders"}` binds a namespace and
`{"minimum":"${input.minimum}"}` binds a value to `$minimum`.

In **Input**, enter an expression such as
`xpath('string(/ord:orders/ord:order[@id=$minimum]/@id)')`.
The **XPath expression builder** can test a raw formula against sample XML or
a JSON envelope. Select an editable target field or loop and choose
**Apply to** to save the expression to that mapping. If the DataCompose's XML source
points to a field such as `${last.body}`, supply a JSON sample with a `body`
field. Choose a function to
display its arguments. Drag a sample XML field into an argument, or select the
field and use the argument's button. In XPath 2.0, the target cast action wraps
the current formula in the target's supported XML Schema constructor.
XPath node selections return sequences. Use an XPath scalar function when the
target expects one value. Map & Test accepts raw XML or a JSON input envelope.
XPath resource loading is disabled. XPath 2.0 regex functions run in an isolated
worker with a deadline.

Import an `.xsl` or `.xslt` file or edit the binding directly to select manual
XSLT. A manual XSLT 1.0 or 2.0 binding publishes `xmlString` and
structured XML values. Select a target XSD to validate the generated XML.
Referenced XSDs must be present in project schemas under their declared
locations. Stylesheets run with file and network access disabled. XML inputs,
stylesheets, and parsed results are limited to 8 MiB per document. XSLT 2.0
runs in a separate SaxonC worker with a scrubbed environment and a deadline.
The configured XML variables also supply stylesheet parameters. XSLT 2.0
accepts XML-valued parameters as document nodes.

In **Configuration**, use **Source type overrides** to coerce specific source
paths before formulas and XML parameter binding. For example,
`{"input.order.amount":"decimal"}` converts the input amount to a number.

In **Input → Source views**, create a named mapping source with its own
occurrence rules. Choose or drop a source path from the Data pane, or enter it
manually. Set optional, exactly one, repeating, or at least one. For example,
set an order to **Repeating** to map it as a list whether the source holds one
order or several. Select a
project schema to copy its contract into the view, or enter an inline contract.
For XML, a named complex type must be valid for the source element's declaration.
For JSON, the selected contract validates each occurrence. Choose a view or one
of its fields under **Source views** in the Data pane. Occurrence ranges and
type validation apply when a rule reads that view. Use **Map & Test** to run
the mapping with sample data. A plain sample can represent the referenced
activity's output. For several distinct activity outputs, provide an
`activities` object keyed by activity ID, with each record's data under
`output`. Both Input tools are available in visual mapping mode, including in
**Edit mappings**. Apply the expanded editor's changes together or cancel them.

To map with the whole window, choose **Full screen** at the top of the activity
panel. It works on every tab, and changes go straight into the project as they
do in the docked panel. Choose **Exit full screen** or press Escape to go back;
the open branches and scroll position stay as they were.

In the XPath builder, use **Check XPath 1.0 quick fix** or **Check XPath 2.0
quick fix** to compare the two evaluations. Apply a passing fix to the selected
visual mapping. Other mappings keep their existing XPath version. A matching
sample result does not establish equivalence for every possible input.

In **Input → Open AI-assisted DataCompose**, use **Download XSLT** to save the active
stylesheet or generate XSLT 2.0 from direct rules. Generation supports XML element
paths, scalar constants, If, Choose, For-Each, For-Each-Group, nested loops,
and duplicate loop occurrences with mapped children. It supports trim,
normalize space, and case conversion. A selected
XSD must have one root and a uniform element qualification policy. Supply an
XML sample with the named document root for testing. Use **Open XSLT** to restore
the editable mappings from a generated file. **Use generated XSLT** binds
execution to the current visual rules. **Generated XML binding preferences**
controls optional field existence checks, suppression when a nil source maps
to an optional non-nillable target, and copying `xsi:nil` to nillable targets.
Generated conditions accept XML field paths, scalar literals, comparisons,
and logical operators. Custom functions and mapping statements outside this
subset require a handwritten stylesheet.

The XPath builder provides extension functions such as `ext:trim`,
`upper-case`, `lower-case`, `left`, `right`, `concat-sequence`, `xor`,
`substring-before-last`, `substring-after-last`, `timestamp`,
`base64-to-hex`, and `hex-to-base64`.
`project:getMinaProperty('name')` reads scalar MINA project
properties supplied to the execution. In a mapping you can also write
`getMinaProperty('name')` on its own, without `xpath1` or `xpath2`. Importing a TIBCO process renames its
property function to this one. Java system properties, proprietary
extensions, and custom Java XPath functions require a separate migration.

### Legacy process import

Open a compatible process file or ZIP through Studio's project
import. Supported sequences, simple scopes, conditional XPath links,
no-match links, error links, static subtask calls, DataCompose bindings, XML render,
file activities, and basic outbound HTTP requests become MINA activities.
Supported HTTP, JMS and Timer event definitions become native starters.
HTTP XML reply bindings become response activities. The importer also reads
supported HTTP client and server settings, non-XA JDBC resources and static
SQL activities, and JMS text-message activities with direct or JNDI connections.
Passwords are represented by empty deployment properties. Project XSDs are included. Check the
import messages in Studio for processes and settings that need review.
Unsupported processes can contribute standalone DataCompose tasks for their
recoverable bindings. Supply original activity variables as task input for
these standalone tasks. REST/SOAP service descriptors, explicit BPEL join
expressions, XA transactions, vendor-specific JDBC/JMS features, and proprietary
transport policies still need manual conversion.

### Shared Smart Mapping learning

Use **Share reviewed mappings** in AI-assisted DataCompose after reviewing direct
field mappings. The Studio server stores field paths and schema fingerprints.
Recommendations for the same source and target schema rank shared field pairs
first. Disabled rules, pending suggestions, formulas, and literal values
are excluded from learning. The catalog is stored in the Studio server's
data directory and is available to Studio users connected to that server.

Both Python archive formats list XML binding dependencies in
`application/requirements.py`. Run `python run.py --check` after extraction
or `python path/to/application.pympkg --check` before running the workflow.

## DataCompose tests, templates and contracts

Open **Map & Test** and expand **Saved transformation tests**. Give each case a
name, an input JSON value and an independently reviewed expected JSON value.
Save the case and run the suite. Failures show field paths, expected/actual
values and contract errors in dark red. Tests remain in the activity config and
survive project save/export/import. They do not call connectors.

**Versioned templates and schema changes** exports a `.mtemplate.json` file
containing schemas, mapping rules, lookup tables, execution policies, custom
functions and test cases. Templates have a format version and content checksum;
the checksum detects corruption, not authenticity. Import a template into another
DataCompose. Project schema IDs are cleared because IDs are project-specific. Local
history retains the last 20 exported versions; changed content requires a new
version. Restore a version, review its contract and rerun its tests.

Capture a contract baseline before changing the selected schema. Compare the
current contract to see added/removed/changed fields, affected target mappings
and raw contract changes. This reports changes; it is not a full backward
compatibility proof for every schema dialect.

The portable validator now checks JSON `pattern`, `patternProperties`, common
formats, conditional contracts (`if`/`then`/`else`), dependent required fields,
property names and `contains` counts, in addition to the previous checks.
Supported asserted formats are date, date-time, time, IPv4, IPv6, UUID, email,
hostname and URI; unknown formats remain annotations. Pattern matching has a
100 ms timeout and requires the `regex` package, declared in deployment
qualification when a schema uses patterns. XSD restrictions support enumeration,
length bounds, numeric bounds and digit constraints. XSD patterns use the
portable regex dialect with full matching; XML Schema-specific regex syntax
and complete JSON Schema/XSD conformance are not claimed.

## Lookups, enrichment and joins

Save named lookup tables under **Resources → Lookup Tables**. As JSON, they look like this:

```json
{"countries": {"US": "United States", "IN": "India"}}
```

Use `lookupTable(${input.country}, "countries", "Unknown")` in DataCompose, or
append a `lookupTable("countries", "Unknown")` pipeline step. Keys are
case-sensitive. `lookup(value, table, default)` accepts an object table directly;
`enrich(record, fields)` merges objects with enrichment fields taking precedence;
`joinBy(left, right, leftKey, rightKey)` produces matching merged records;
`chunks(records, size)` splits an array into batches. Missing join keys do not
match. Many-to-many joins stop at 100,000 result records.

## Large data and cancellation

DataCompose has evaluation-step, execution-time and output-size limits. Defaults are
100,000 evaluation steps and 30 seconds. Execution runs in a worker thread;
workflow cancellation signals the evaluator at subsequent evaluation checks.
These are cooperative limits, not preemption of every individual function or
vendor call. Input has target-field search and collapse/expand controls, so
users can focus on a small portion of a large schema without losing mappings.

Both Python archive formats include:

```powershell
python run_tests.py
Get-Content records.jsonl | python transform_jsonl.py --activity main/map --batch-size 100
```

`run_tests.py` runs saved suites and exits nonzero when any case fails or no
saved suites exist. `transform_jsonl.py` processes one JSON record per line and
prints one mapped JSON record per line. It runs DataCompose alone, without connectors.
Records are limited to 1 MB; batches default to 16 MB of serialized input/output
and mapped records default to a 1 MB output limit. Use a smaller batch if the
batch quota is exceeded. Output written before an error remains written; stage
the output before publishing if all-or-nothing delivery is needed.

### Function behaviour on XML-shaped and edge data (December 2026)

DataCompose, activity Input mappings, Run, Debug and the exported Python engine
share these rules:

- **Numeric text compares as a number.** `greaterThan`, `lessThan`,
  `greaterOrEqual`, `lessOrEqual`, `equal` and `notEqual` compare numeric text
  (typical for XML and CSV) with a number numerically, the same as conditions do.
  So `greaterThan("10", 9)` is true and `equal("200", 200)` is true. Text compared
  with text is still compared as text, and `deepEqual` is unchanged.
- **One XML occurrence is one item.** When an element occurs once, XML-to-JSON
  produces an object rather than a one-item array. `count` of such an object is
  1 (it used to be the object's number of fields), and `first`/`last` return the
  object (they used to fail). `first`/`last` of a single text value return the
  whole text: `first("Ada")` is `"Ada"`, not `"A"`.
- **`substring` uses XPath positions.** Fractional positions round half up
  (`substring("hello", 1.5, 2)` is `"el"`), numeric text is accepted as a position,
  and a start of 0 or less still uses up the length (`substring("hello", 0, 3)` is
  `"he"`, as in `fn:substring`).
- **Text arguments.** `prefix`, `suffix`, `contains`, `startsWith`, `endsWith` and
  `compare` treat a null argument as `""` and booleans as `true`/`false`, the same
  as `concat`. They used to produce `None`/`True`.
- **More than two operands.** `add(a, b, c)` and `multiply(a, b, c)` combine every
  operand; the extra operands used to be ignored. `subtract` and `divide` with more
  than two operands are now an error.
- **Exactness.** `clamp` keeps large integers and exact decimals, and `average` of
  integers larger than 2^53 is exact. Integer results are limited to 4,096 digits.
- **Daylight saving.** `parseDate` with a time zone moves a local time that a
  spring-forward change skips (02:30 in New York on 8 March 2026) to the valid
  time with its real offset (`03:30-04:00`). An ambiguous autumn time takes the
  first occurrence.
- **Clear failures.** `inf`, `nan` or out-of-range numeric text in arithmetic
  is an error instead of a NaN result. Overflow in `power`, `sqrt`, `round...` and
  similar functions names the function. JSON nested too deeply for `jsonParse`
  stops the transformation as an execution limit, even with **Skip field**.
- **Input mappings.** A function argument whose path crosses an array, such as
  `join(${input.orders.id}, "|")` or `sum(${input.orders.amount})`, is the sequence
  of values, as in DataCompose; it used to be `""`. A missing field used as a
  function argument is null.

### Integration data rules and record shaping (round 17, December 2026)

Behaviour changes (Map & Test, Input mappings, Run, Debug and the exported engine):

- **One occurrence is a one-item sequence for every sequence and record function.**
  `join`, `distinctValues`, `sort`, `top`, `flatten`, `subsequence`, `group`/`groupBy`,
  `filterBy`, `partitionBy`, `sortBy`, `pluck`, `indexBy`, `sumBy`, `orderBy`, `zip`,
  `minBy`, `maxBy`, `averageBy`, `countBy`, `chunks`, `joinBy`, `partitionRequired`
  and the JSON record functions treat a single XML element (an object) or a single
  text as one item, and a missing value as an empty sequence. Before,
  `join(${Order.Item.Code}, ",")` with one `<Item>` returned `"A,B,C"` for `ABC`,
  `groupBy` grouped the object's field names, and the record functions failed
  with "requires an array".
- **Exact amounts in record functions.** Values that JSON parsing keeps exact
  (HTTP, Kafka and GraphQL bodies with more digits than a float holds) and NUMERIC
  database columns are accepted by `sumBy` (exact total), `filterBy`/`partitionBy`/
  `sortBy` ordering, a loop's **Sort by**, and `aggregateRecords`, `joinRecords`,
  `deduplicateRecords`, `pivotRecords`, `unpivotRecords`, `reconcileRecords`,
  `jsonPointer`, `jsonPatch`, `jsonMergePatch`, `jsonDiff` and `redactKeys`. They
  used to fail with "must be a finite number" or "A JSON value is required".
- **Boolean text.** XML, CSV and query strings carry booleans as text. A condition
  `${active} = true` (and `equal`/`notEqual`) now matches the text `true`/`false`
  (any case) and `1`/`0`, as an XPath 2.0 `xs:boolean` cast does. A quoted literal
  (`${active} = "true"`) still compares as text.
- **`renderXml`** writes `true`/`false` and exact decimals, never Python's
  `True`/`False`.
- **Large integers.** `add`, `subtract` and `multiply` of an integer beyond 2^53 with
  a decimal keep every digit (`add(9007199254740993, 0.5)` is
  `9007199254740993.5`, not `9007199254740994.0`).
- **Errors name the field.** Run, Debug and the exported engine report the failing
  target with its loop positions, as Map & Test does:
  `rows[1].lines[2].qty: Cannot coerce empty text to number. Use default(value, 0)
  or nullIf(value, "") for blank source values.` The exception class is unchanged,
  so Catch `cause` matching still works. A blank or non-numeric value for a number
  or integer target no longer reports Python's "could not convert string to float".

New functions (catalog, help example and **Try it** in the editor; visual mapping
execution only, so a generated XSLT binding names them as unsupported):

| Function | Use |
|---|---|
| `nestRecords(records, keys, childName, childFields?)` | Flat rows (CSV lines, SQL join results) to one header per key with a child array: `nestRecords(${rows}, ["orderId", "customer"], "lines")`. Groups and children keep input order; keys match by value; a missing key groups with null. |
| `flattenObject(value, separator?, arrays?)` | Nested object to one level of path keys (`customer.name`, `lines[1].sku`) for CSV columns or flat APIs. An array of objects flattens each record. `arrays` is `"index"` (default) or `"keep"`. Two fields that flatten to one key are an error. |
| `unflattenObject(value, separator?)` | The inverse: path keys to nested objects; one-based `[n]` positions build arrays and positions not given are null. Conflicting keys are an error. |
| `validateRecords(records, rules, maxErrors?)` | Validate Document rules (`required`, `pattern`, `range`, `allowed`, `compare`) per record. Returns `accepted`, `rejected` (`position`, every `errors` entry with `path`, `rule`, `message`, and the `record`) and `errorCount`. Rules can come from a property as JSON text. |

Measured on 100,000 six-field rows (Windows laptop, one core): `nestRecords` 0.46 s,
`flattenObject` 0.35 s, `unflattenObject` 1.42 s, `validateRecords` with 3 rules
0.85 s, `sumBy` over exact amounts 0.08 s. All are linear and bounded to 1,000,000
records. Validate Document rule paths and patterns are now parsed once per rule
text instead of once per record.

### XPath results

- In XPath 2.0, a decimal result such as `round-half-to-even(2.345, 2)` is a number, not text.
- In XPath 2.0, `current-dateTime()`, `current-date()` and `current-time()` give UTC.
- `lang()` uses the `xml:lang` of the element or of the nearest element around it.
- Text beside child elements (mixed content) is kept as `#content`.

## Durable message activities

Use an explicit **Message namespace** for each integration and the same
**Durable state file** for cooperating activities. `MINA_MESSAGE_STATE_FILE`
can provide the file globally; the default is `message-state.sqlite3` under
`MINA_DATA_DIR` or the user's `.mina` folder. SQLite transactions coordinate
processes sharing the same local file. For containers, mount durable storage.
Use PostgreSQL for multi-host execution and keep SQLite on local storage.
See [Shared message recovery](PLATFORM_INTEGRATION.md#shared-message-recovery).
Payloads are capped at 1 MB, aggregate groups at 64 MB and state capacity defaults
to 256 MB. Size accounting is an approximate SQLite page budget.

1. **Deduplicate Message** claims a stable message key and returns `accepted`
   and `claimToken`. Route on `accepted`: process accepted messages, skip or
   acknowledge duplicate deliveries according to the connector policy.
2. **Message Receipt** completes the exact claim token after downstream success
   or marks it failed on an error path. Stale/expired tokens cannot complete a
   newer claim. Acknowledge the broker only after successful work and receipt.
3. **Replay Messages** lists failed/expired candidates. `requeue` makes one
   explicit key claimable again; it does not execute downstream activities.
   Feed the returned stored payload back through the normal task deliberately.
   `purge` removes expired completed keys and old completed aggregates; it keeps
   failed and pending messages. Completed keys default to seven-day retention.
4. **Aggregate Messages** appends messages with a stable message ID and
   correlation key. Duplicate IDs do not increase the group count. When the
   expected count is reached, `ready=true` returns the records once; subsequent
   deliveries do not emit again. Check `ready` before forwarding. After a timeout,
   `flush` explicitly emits a partial group. A completed group needs a new
   correlation/window key for the next aggregation. A flush may omit the
   expected count and group capacity to use the stored settings. Retention
   starts when the group completes or is flushed. For groups completed by
   older runtimes, cleanup still uses the stored timeout deadline.
   Aggregate Messages uses the correlation key when both keys are present.
   Flows with only a message key continue to use it. When an older group
   already exists under the message key and no group exists under the
   correlation key, the runtime resumes the older group. After purging,
   the next group uses the correlation key.
5. **Split Records** creates record batches from an array for use with the
   existing For Each group. It is an in-memory activity; use the JSONL tool for
   streaming file transformations.

These primitives support reliable processing but cannot guarantee exactly-once
external side effects. A crash between an external write and its receipt may
require replay; make the downstream write idempotent using the stable key.
Live broker/provider qualification remains necessary for production deployment.

## Visual mapper and generated previews

Open AI-assisted DataCompose from DataCompose Configuration. The left pane contains editable source test data and available source paths, the middle pane contains saved mappings and the complete selected target schema field list, and the right pane displays generated output after Run mapping test. Named XSD types and local JSON Schema references use the same field parser as the Input tab. Source expressions remain editable, including upstream activity references and functions. Schema text is available under the collapsed schema sections.

Map & Test also displays generated output directly after running. JSON targets show formatted JSON; XSD targets show an XML preview with repeating elements and the target namespace. The preview does not change the DataCompose runtime object or exported archive behavior; use Render XML or render-xml when the downstream activity requires a serialized XML value. Test data and the latest output are retained when saving the visual mapper.
