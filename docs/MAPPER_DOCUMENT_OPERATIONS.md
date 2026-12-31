# DataCompose document operations and record enrichment

DataCompose includes document and record functions for API updates, record matching,
snapshot reconciliation, grouped summaries
and explicit output masking. They use the same implementation in preview, Run,
Debug, generic activity Input mappings and Engine Python archives. Source values
are not modified by these functions.

## Route incomplete orders and calculate charges

In **Input → Functions → Collection**, drag **partitionRequired** to a
target object. For example, map `checks` with this expression.

```text
partitionRequired(${input.orders}, ["id", "customer.name", "lines[1].sku"])
```

The result contains `accepted` records in source order and a `rejected`
array. Each rejection includes its one-based `position`, the `missing` paths
and the original `record`. Null, blank strings, empty arrays and empty
objects are incomplete. Zero and false are valid. Use explicit positions
to check individual array entries. A check of `lines[1]` applies only to
the first line. The function allows up to 256 paths and one million
record and path combinations.

In the next activity, publish `${last.checks.accepted}` and route
`${last.checks.rejected}` to a restricted error destination. Log only the
positions and missing fields if the records contain sensitive data.
Use target schema validation for data types and business constraints.

Under **Number**, choose **decimalMath** for amounts that must preserve
trailing zeros. For example, `decimalMath("19.90", "multiply", "1.05", 2, "half-up")`
returns the string `"20.90"`. Supply precise inputs as decimal strings.
Choose `add`, `subtract`, `multiply` or `divide` with a scale from 0 to 28.
The default rounding mode is `half-even`. Use `half-up` for ties away from
zero or `truncate` to discard excess places toward zero. Division by zero
fails the mapping. Use a string target to preserve the exact result.
Both functions support visual mappings, pipelines and generated XSLT 3.0.
At the XML boundary, supply record arrays as JSON text in an element.

## Mapping limits and compatibility

The visual functions `matches`, `tokenize`, `split` and `replace` use the
Python `regex` dependency. Run the exported application's `--check` before
deployment. Patterns are limited to 8,192 characters. Matching has a
100 ms timeout and tokenization and replacement each have a 500 ms
timeout. Tokenization permits up to one million parts. Padding width
and cumulative replacement text are limited to 16,777,216 characters.
Mapping limits stop the transformation even when field errors are skipped.

`base64Decode` ignores ASCII spaces, tabs and line breaks but rejects
invalid Base64 and invalid UTF-8. Nested non-finite numbers now trigger
the mapping error policy before JSON publication.

## Activity Input mappings and task boundaries

An empty **Input** tab on Start, Call Sub Task or End keeps the normal
pass-through behavior. If you configure a projection and every field is
skipped, the boundary sends an empty object (`{}`). For example, an End
mapping guarded by a false **If** will no longer return the entire prior
message. Map the original message explicitly if you need that fallback.

Disabled and pending loops skip their children. **Choose** omits an unmatched
field unless you supply an **Otherwise** value. An explicit `null` is a value.
Mapping a child like `headers.region` retains configured sibling headers.
Mapping `headers` itself replaces the object. Nested outputs are independent
of the source and other mapped branches.

A blank duplicate is a placeholder. Once you bind it to a collection, an
empty collection contributes no rows. A plain top-level reference to an
absent request field returns an empty string. Set **Null and missing values** to
**Omit target field** to leave the field out instead. An explicit JSON null stays distinct from missing.

In an activity **Input** field, use `order-${input.id}-${input.region}`
to combine text and references. Within a For Each mapping, references to
the repeating source use the current row. A single reference such as
`${input.lines}` preserves the original type. To send literal placeholder
text, quote the full value, for example `"order-${input.id}"`.
In DataCompose, use `concat("order-", ${input.id})` for the same result.

### Nested collections and concurrent jobs

Inside an order's line loop, select `../notes` or `parent-item()/notes`
to iterate the enclosing order's notes for each line. A dragged field such
as `${input.orders.notes.text}` then reads just the current note.
`position()` starts at 1 for each new collection. An empty notes array
produces no note rows. To emit notes once per order, place the notes loop
beside the lines loop.

Studio and the runtime reuse mapping definitions within a job. Row values,
positions and result objects remain local to each execution. Repeating
Input mappings run on worker threads so other jobs can continue. Cancelling
a job discards unfinished results. Large in-memory arrays still require room
for both the source and the output. Use bounded batches for larger files
and keep the DataCompose execution limits in mind.

## Find and use the functions

Open **Input → Functions**. **Document** contains JSON Pointer/Patch/Merge Patch
and change generation. **Collection** includes indexed joins, deduplication,
`aggregateRecords` rollups and `reconcileRecords` snapshot comparison.
**Privacy** contains explicit key redaction and text masking. Drag a function
onto a target or type its name for suggestions, then supply the intended source
and arguments. The Visual DataCompose function library exposes the same entries.

| Function | Purpose |
| --- | --- |
| `jsonPointer(document, pointer, default?)` | Select one exact JSON member or array item |
| `jsonPatch(document, operations)` | Apply an ordered sequence of conditional updates |
| `jsonMergePatch(document, patch)` | Merge objects, remove members with null and replace arrays/scalars |
| `jsonDiff(before, after)` | Generate a repeatable JSON Patch describing changes |
| `joinRecords(left, right, leftKeys, rightKeys, mode?)` | Match records with composite keys using an index |
| `deduplicateRecords(records, keys, keep?)` | Keep the first or last occurrence of each key |
| `aggregateRecords(records, keys, metrics)` | Calculate named count/sum/average/min/max values for composite-key groups |
| `reconcileRecords(before, after, keys)` | Separate inserted, updated, deleted and unchanged records between snapshots |
| `redactKeys(document, fieldNames, replacement?)` | Replace explicitly named fields throughout nested objects/arrays |
| `maskText(text, visibleSuffix?, marker?)` | Retain a chosen suffix and mask the preceding characters |

## Exact paths with JSON Pointer

Paths follow [RFC 6901](https://www.rfc-editor.org/info/rfc6901/).
An empty pointer selects the document, `/` selects an object member whose name
is empty, and `/rows/0/id` selects an array member. Encode `~` as `~0` and `/`
inside a member name as `~1`. Dots are literal member-name characters, avoiding
ambiguity between an object key containing a dot and a nested path. URI-fragment
forms such as `#/customer/id` are accepted by `jsonPointer` too.

```text
jsonPointer(${input.document}, "/customer/id")
jsonPointer(${input.document}, "/optional", "fallback")
```

A supplied default handles a missing member/index, not malformed pointer syntax.
An existing JSON null remains null. Array indices cannot have leading zeros;
the append marker `-` has no readable value.

## Conditional document updates and generated changes

`jsonPatch` implements the `add`, `remove`, `replace`, `move`, `copy` and `test`
operations defined by [RFC 6902](https://www.rfc-editor.org/info/rfc6902/).
The function works on a private tree. A failed test, missing target or invalid
operation fails the call without changing its source or returning a partial patch.
Numeric equality treats 1 and 1.0 alike while distinguishing true from 1.

```text
jsonPatch(${input.document}, ${input.patch})
```

Example operations:

```json
[
  {"op":"test","path":"/version","value":7},
  {"op":"replace","path":"/status","value":"approved"},
  {"op":"add","path":"/tags/-","value":"reviewed"}
]
```

Root add/replace/remove are supported. A remove with `"path":""` deletes the
document. Inside that patch, a subsequent test, replace, copy/move from, nested
add or second remove fails because the root no longer exists. A subsequent root
add recreates the document. If it remains removed at the end, the function returns
JSON null at MINA's value boundary. DataCompose's **Null and missing values** policy
then applies: the default omits the target field; **Preserve null / xsi:nil**
retains null. This representation does not turn the absent root into an existing
null during patch evaluation. Patch paths
use pointer strings rather than URI fragments. Moving a value into its own
descendant is rejected. Copying a subtree creates independent values.

`jsonMergePatch` follows [RFC 7396](https://www.rfc-editor.org/info/rfc7396/).
Object members with null values are removed; nested objects merge; arrays and
non-object patches replace the selected value. A root null patch returns null.

```text
jsonMergePatch(${input.document}, ${input.changes})
jsonDiff(${input.before}, ${input.after})
```

`jsonDiff` produces deterministic operations with escaped pointer paths. It
replaces changed arrays as a whole instead of attempting an expensive minimal
edit sequence. Applying its result to `before` reconstructs `after`.
An empty operation array means there is no change.

These are local document transformations. To send generated operations to an API,
map them to the request body and choose the provider's supported content type,
such as `application/json-patch+json` or `application/merge-patch+json`. The remote
API must implement the corresponding update behavior; DataCompose does not change it.
These functions execute in native DataCompose rules and generated XSLT bindings.

## Filter, split, sort and extract records

In **DataCompose → Input → Functions → Collection**, select an upstream array and drag a function onto a target. Double-click its name for a working example. You can also append these functions to a rule in the executable function library.

For example, suppose the previous activity returns this object.

```json
{"lines":[{"sku":"A","qty":0},{"sku":"B","qty":2},{"sku":"C","qty":5},{"sku":"D"}]}
```

| Mapping expression | Result |
|---|---|
| `filterBy(${last.lines}, "qty", "gt", 0)` | The original records for B and C |
| `partitionBy(${last.lines}, "qty", "gt", 0)` | An object containing B and C in `matched`, A and D in `unmatched` |
| `sortBy(${last.lines}, "qty", "desc")` | Records C, B, A, D |
| `pluck(${last.lines}, "qty")` | `[0,2,5,null]` |

To produce a priority list of SKUs for fulfillment, map this expression to an array field in **Map & Test**. The result is `["C","B"]`.

```text
pluck(sortBy(filterBy(${last.lines}, "qty", "gt", 0), "qty", "desc"), "sku")
```

Use `eq` or `ne` for typed equality or inequality. Use `gt`, `gte`, `lt` or `lte` for ordered comparisons between numbers or between strings. Numeric strings are not converted. Absent and null fields fail all six comparisons, including `ne`. Use `filterBy(${last.lines}, "qty", "missing")` to collect them. Use `exists` to keep present values including zero, false and empty text. These two operators take no comparison value.

Sorting defaults to `asc`. Equal keys keep their original order and missing or null keys come last. Use explicit positions such as `prices[1].net` for nested arrays. These operations act on the supplied array, so streaming batches are processed independently. In generated XSLT 3.0 bindings the source XML field contains a JSON array and the output field contains JSON text.

### Using selected records in nested loops

When a **For Each** iterates over `sortBy(${input.orders}, "id", "desc")`, a child mapping dragged from `${input.orders.id}` reads the current order ID. For a nested loop over `filterBy(current()/lines, "qty", "gt", 0)`, map `${input.orders.lines.sku}` to read the current line, `parent-item()/id` to read the enclosing order and `position()` for the one-based position within the filtered lines. This also works in activity inputs such as End. A projection such as `pluck()` changes the item shape. Map `current()` to read the projected value.

If an optional source field is missing, a direct mapping with omission enabled leaves it out. Inside a function, the absent field is null. For example, `exists(${input.label})` returns false and `coalesce(${input.label}, "Unknown")` returns `"Unknown"`.

### Dynamic comparisons in generated XSLT

For `filterBy(${input.lines}, "qty", "gt", ${input.minimum})`, the XML element `lines` holds the JSON records and the XML element `minimum` supplies the comparison value. Generated bindings read the comparison element as a number or boolean when all non-null field values have that type. Otherwise they use its text. An invalid numeric or boolean threshold produces an error. Quoted string literals retain their original type. Reopen and regenerate older editable bindings to include this behavior in their standalone stylesheet.

## Matching JSON values in collections

Use `distinctValues(${input.rows})` to keep the first copy of each record, including nested objects and arrays. Object field order does not affect matching. Array order does. For example, `distinctValues([true, 1, 1.0, "1", false, 0])` returns `[true, 1, "1", false, 0]`.

The same rules apply to equality, grouping, `indexOf` and `joinBy` keys. A numeric ID of 1 now joins with 1.0. A boolean flag does not match the number 1. If an existing mapping deliberately treats flags as numbers, use `ifThenElse(${input.flag}, 1, 0)` before comparing. Missing or null join keys are skipped.

In **Map & Test → Saved transformation tests**, use **Expect a mapping or validation error** for negative cases such as division by zero. Invalid fixture JSON fails the test even if its error text matches. **Rerun failed cases** keeps the original case positions, including unnamed cases and cases with duplicate names. Load a specific duplicate before saving changes to it.

## XSLT bindings for document functions

**Use generated XSLT** detects document and record functions in source expressions and
pipeline descriptors. It embeds their implementations in a self-contained
**XSLT 3.0** stylesheet; no Python callback, extension function or external import
is required. Bindings without these functions continue to use XSLT 2.0. Manual
XSLT 1.0, 2.0 and 3.0 bindings are accepted. MINA executes 2.0/3.0 with its isolated
Saxon worker and includes the Saxon requirement in both Python archive formats.
Generated bindings can be reopened as editable visual rules; hand-editing them
continues to switch to manual binding mode.

Use `sumBy(${input.rows}, "prices[1].net")` to total the first price in each record.
Use `indexBy(${input.rows}, "product.id", "last")` to build a JSON lookup object.
In a generated binding, the source XML element `rows` contains a JSON array of
objects. Both functions accept dotted paths. Bracket positions start at one.
Missing and null amounts are skipped. Numeric strings cause an error. Duplicate
keys fail by default. Choose `"first"` or `"last"` to keep one record per key.
These functions also work as pipeline steps. Generated bindings use the same
100,000-record and 8 MiB document limits as the other record functions.

For visual mappings with a JSON output limit, Studio and the runtime count
compact UTF-8 JSON bytes, including escaped characters. A limit of 1 KB allows
1,024 bytes. XML limits apply to the serialized XML. Numeric conversions reject
NaN and infinity so the activity's mapping error policy can handle them.

JSON has maps, arrays and nulls that do not have a direct XML text-field type.
For these functions, supply JSON document/record arguments as JSON text inside
source XML elements. For example:

```xml
<input>
  <document>{"name":"Ada","password":"secret"}</document>
  <changes>[{"op":"remove","path":"/password"}]</changes>
</input>
```

```text
jsonPointer(jsonPatch(${input.document}, ${input.changes}), "/name")
```

This generates a target XML text value `Ada`. Object/array/null results become
JSON text in the target XML field, such as `{"name":"Ada"}` or `null`;
strings, numbers and Booleans use scalar text. Choose a string-valued target XSD
field for JSON document results. The functions do not invent an XML element
schema from JSON keys. `maskText` takes ordinary source text. Literal JSON
arguments, nested document calls and existing text pipeline functions can be
combined. Source-path arguments in expressions, or `${...}` pipeline arguments,
are evaluated dynamically.

The embedded functions also expose their palette names under
`urn:mina:mapper:documents:1`. When authoring a manual binding from a generated
one, use `md:jsonPatch($document, $operations)`, `md:joinRecords(...)`, etc.
These return XDM values, so serialize maps/arrays explicitly when placing them in
an XML text field. The generated binding handles this boundary automatically.
The self-contained stylesheet is verified directly with Saxon 13, as well as
through MINA; this is not a certification for every third-party XSLT processor.
It uses XSLT 3.0 maps/arrays and JSON functions described by the
[W3C recommendation](https://www.w3.org/TR/xslt-30/). Numeric parsing uses Saxon's
documented `number-parser` option to preserve large integer/decimal values rather
than forcing JSON numbers through double precision; see the
[Saxon JSON parsing options](https://www.saxonica.com/html/documentation13/functions/fn/json-doc.html).
An external processor needs a compatible numeric parsing option to preserve that
precision behavior.

## Composite-key enrichment and reconciliation

```text
joinRecords(${input.orders}, ${input.customers}, ["/customerId", "/region"], ["/id", "/region"], "left")
deduplicateRecords(${input.records}, ["/id", "/region"], "last")
```

`joinRecords` supports **inner**, **left**, **right**, **full**, **semi** and
**anti** modes. Key arguments may be one pointer string or equal-length arrays
of pointers. Comparisons are type-sensitive: strings and Booleans do not match
numbers. Numerically equal integer/floating values match. Missing or null key
components never match. Normalize text keys explicitly when case folding is needed.

Inner/left/right/full joins produce `{left: ..., right: ...}` envelopes, using
null for an unmatched side. This preserves conflicting field names instead of
silently overwriting them. Semi/anti joins return the selected left records.
Repeated keys produce every matching pair. Left encounter order and right-match
order are stable; unmatched right records follow in right encounter order.

The right side is indexed once. Joins still materialize their inputs and result;
they are not constant-memory streaming joins. Choose batch sizes appropriate to
your data and retain the documented output limits for high-cardinality matches.

Deduplication keeps first or last keyed records and preserves the encounter order
of the retained occurrences. Records with missing/null key components are retained
separately, preventing accidental deletion of incomplete data. No durable cross-run
deduplication is implied; use the durable message-state activity for that purpose.

## Pivot and unpivot records

Use **pivotRecords** to turn rows with a metric name and value into one sparse object per composite key. The output preserves the order in which groups first appear. Each group contains a `key` array and a `values` object. A duplicate column within a group raises a mapping error so a measurement cannot silently replace another.

```text
pivotRecords(${input.lines}, ["/order/id", "/region"], "/metric", "/amount")
```

Use **unpivotRecords** to turn selected fields of an object into one row per field. Each row contains `key`, `column`, and `value`. Input row order and the requested column order are preserved. Missing columns are skipped and explicit nulls are emitted.

```text
unpivotRecords(${input.orders}, ["/order/id", "/region"], "/values", ["net", "tax"])
```

Both functions accept JSON Pointer paths and require non-null scalar key values. Column names are case-sensitive, nonempty strings up to 128 characters. Unpivot accepts up to 128 distinct column names. The functions use the document limits of 100,000 records and 8 MiB. Find them under **Collection** in the Input function palette, or import them from `mina::Records`. They also work in generated XSLT 3.0 bindings.

## Grouped summaries for integration batches

```text
aggregateRecords(${input.orders}, ["/region", "/currency"], [
  {"name":"total","op":"sum","path":"/amount"},
  {"name":"average","op":"average","path":"/amount"},
  {"name":"presentAmounts","op":"count","path":"/amount"},
  {"name":"orders","op":"count"}
])
```

Each group returns a record like:

```json
{"key":["US","USD"],"count":3,"values":{"total":30,"average":15,"presentAmounts":2,"orders":3}}
```

Group order follows the first appearance of each key. Include currency, tenant
or other business boundaries in the key to avoid combining unrelated amounts.
Keys use one to sixteen JSON Pointers and must be present, non-null scalar values.
String `"1"`, number `1` and Boolean `true` identify different groups. Duplicate
keys are expected in a rollup. Input rows must be record objects.

Supply one to sixteen metrics with unique names (1–128 characters). `sum`,
`average`, `min` and `max` require a `path`. Missing/null metric values are
ignored. An all-missing group returns zero for `sum` and null for average/min/max.
`count` without a path counts every row; with a path it counts non-null present
values. Numeric text and Booleans are rejected by numeric metrics; normalize
them explicitly before grouping. Unknown operations and misspelled metric
configuration fields fail validation, including on an empty batch.

Numeric results are ordinary JSON numbers. Summation uses decimal arithmetic
internally to avoid the usual `0.1 + 0.2` accumulation artifact; fractional
results still have JSON/runtime numeric precision. This does not add a monetary
rounding policy. Apply the business-required rounding explicitly. Numeric
sum/average inputs are bounded to 1,000 significant digits.

Numeric minimum/maximum results also normalize integral values to JSON integers.
Large numeric comparisons use lexical decimal values consistently with portable
XSLT; for example JSON `1e30` and integer `1000000000000000000000000000000`
do not produce a false snapshot update or JSON Diff merely because Python's
binary float representation differs. This does not recover precision already
lost by a caller before supplying a JSON number. Booleans remain distinct.

## Reconcile source and target snapshots

```text
reconcileRecords(${input.previous}, ${input.current}, ["/id", "/tenant"])
```

The result contains four arrays:

- `inserted`: current records whose key did not exist previously.
- `updated`: `{key:[...],before:{...},after:{...}}` records with the same key
  but different values.
- `deleted`: previous records whose key is absent from the current snapshot.
- `unchanged`: current records equal to their previous version.

Inserted, updated and unchanged rows follow current-snapshot order; deleted
rows follow previous-snapshot order. Object member order does not create an
update; array order does. Boolean and numeric values compare differently,
while numerically equal integer/floating key values match.

Keys must uniquely identify every row in each snapshot. Missing, null,
non-scalar or duplicate keys cause an error instead of silently generating
ambiguous changes. The whole function fails without modifying either input.
An empty current snapshot classifies every previous row as deleted: supply
complete snapshots, not an incomplete page or failed source fetch.

Map `jsonPointer(${last.changes}, "/inserted")` (or the corresponding result
path) into downstream database, messaging or other activity inputs. These are
change classifications only: the DataCompose does not issue writes, retain durable
CDC state, enforce transactions or guarantee delivery. Keep those responsibilities
in the appropriate integration activities.

Both functions are available in the shared Input-tab drag/drop and suggestion
palette, Visual DataCompose pipelines/expressions, `mina::Records` script imports,
preview, Run, Debug and Engine Python archives. Generated XSLT embeds standalone
XSLT 3.0 implementations; downloaded bindings need no MINA callbacks. XML fields
carry JSON text at that boundary. Inputs and results are bounded to 8 MiB,
100,000 rows per input array and the existing nesting/work limits. They
materialize snapshots/groups rather than maintaining constant-memory streams.
Result growth is checked while appending rows, including expanded before/after
envelopes. For large datasets, partition by complete key groups/snapshots.

Reproduce the complete-flow and standalone XSLT checks with:

```text
python -m unittest backend.tests.test_mapping_records backend.tests.test_mapper_document_xslt -v
```

See [record capability verification](validation/mapper-records-summary-2026-11-16.json)
and [changed files](MAPPER_RECORDS_CHANGED_FILES.md).

## Explicit masking of mapped output

```text
redactKeys(${input.document}, ["password", "accessToken"])
maskText(${input.accountNumber}, 4, "*")
```

Key redaction matches whole field names case-insensitively at any depth, including
records in arrays. The default replacement is `[REDACTED]`; a third argument can
provide a different JSON value. It does not guess which fields contain sensitive
data. Replacing a value can change its type, so verify the selected target schema.

Text masking retains four trailing characters by default. A suffix of zero masks
the complete string; a suffix longer than the text exposes the whole short value.
The marker must be one character. JSON null is preserved. This modifies mapped
output; it is not encryption and does not remove source data from separately
configured input/execution logs.

## Script modules

Transformer scripts can import these same implementations:

```text
%mina 2.0
import jsonMergePatch from mina::Documents
import redactKeys from mina::Privacy
output application/json
---
redactKeys(jsonMergePatch(payload, vars.changes), ["password"])
```

`mina::Documents` exports the four document functions, `mina::Records` exports
joinRecords/deduplicateRecords/aggregateRecords/reconcileRecords, and
`mina::Privacy` exports redactKeys/maskText.
These are MINA extensions, not claims about another engine's standard modules.

## Limits, errors and verification

Document arguments and results are restricted to JSON values with string object
keys, finite numbers, depth at most 128 and serialized size at most 8 MiB.
Native functions also enforce cumulative work limits (four million visited nodes and
128 MiB of serialized intermediate checks). XSLT checks each document against the
depth/byte limits and four million nodes, and runs within MINA's existing isolated
worker timeout, concurrency and 8 MiB XML input/output limits. It preflights join
and redaction expansion before constructing the output. Additional limits are 10,000 patch
operations, 100,000 input/result records, 16 key components, 8,192-character
pointers, 1,024 redaction field names and 65,536-character masking inputs.
Combined limits can reject a workload before an individual maximum is reached.
Expanding joins and redaction replacements are checked before retaining oversized
outputs. These limits are JSON-size/work guards, not an operating-system RSS quota.

An additional fix makes terminal End/HTTP Send Response mapping failures fail the
task instead of being reported as successful completion. Generic Input function
arguments now parse JSON arrays/objects consistently with DataCompose expressions.

Tests cover all patch operations, pointer escapes/defaults, immutable sources,
typed equality, diff round-trips, six join modes, deduplication, redaction/masking,
limits, preview, generic Input mappings, failure propagation and both archives.
The XSLT suite additionally covers all eight functions, generated-binding
round-trips, standalone Saxon execution, manual bindings, target XSD validation,
Unicode names/fragments, large integers, absent-root transitions and relative ZIP
import execution. Invalid patches fail the task in all four execution modes.

The repeatable bulk benchmark is:

```text
python scripts/mapper-standards-qa.py --records 100000 --output-dir tmp/mapper-standards-qa-new
```

This executes Start → one DataCompose joining two record collections → End. Every
joined row is audited; archive generation/startup/IPC and cleanup are included.
It measures bulk collection processing rather than per-message orchestration,
broker throughput or a long-duration soak. Actual interpreter RSS samples include
fixture data, materialized results and runtime/logging overhead.

On 2026-11-16, each mode audited 100,000 unique joined records from two
100,000-record input collections:

| Mode | Elapsed seconds | Sampled peak interpreter RSS MiB |
| --- | ---: | ---: |
| Run | 4.09 | 287.93 |
| Debug | 4.23 | 548.63 |
| Direct Python archive | 2.42 | 184.41 |
| Engine Python archive | 5.33 | 456.71 |

The bulk operation is fast but materializes substantial data, especially with
Debug snapshots and archive IPC. These measurements are not a constant-memory
claim. See the [qualification report](validation/mapper-standards-summary-2026-11-16.json)
and linked per-mode evidence for exact values.
