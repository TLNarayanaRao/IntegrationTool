# Mapping and transformation qualification

## Scope

The follow-up [runtime feature guide](TRANSFORM_RUNTIME_FEATURES.md) documents
libraries, multiple targets, bounded file streaming, script synchronization and
schema enforcement added after the initial measurements below. The original
reports remain historical evidence; current feature qualification is separate.

MINA provides a schema-driven DataCompose and a scripted Transformer. The tests
use local migration fixtures and cover MINA behavior and performance.

## XML namespaces and imports

New generated DataCompose bindings declare the XPath function namespaces used by
their expressions, including expressions inside Choose and Otherwise branches.
Saved bindings reopen with their declared compatible function namespaces.
Studio checks that the stylesheet still matches its editable mapping rules.

Project import identifies process extensions from the XML elements and
attributes that use them. A conflicting process or an unreadable XML asset
appears under **Review required** while other supported assets are imported.
Namespace declarations are resolved locally.

## Changes from this review

### Parent records in nested loops

Visual DataCompose can reference the enclosing record with `parent-item()`.
For example, inside an order line loop, `jsonPointer(parent-item(), "/id")`
copies the enclosing order's ID onto the line. Studio suggests the function
in nested mapping rows. It requires visual mapping execution.

A null item inside a repeating source stays in that iteration's scope.
Reading a child field on that item follows the configured null policy.
`round`, `roundHalfToEven`, `floor`, `ceiling`, and `abs` preserve the
precision of large integer inputs and integer text.

### Typed collections and source isolation

Visual DataCompose converts members of typed repeating fields individually.
With **Safe coercion**, a single mapped value supplies one member. **Strict**
requires a collection for a direct mapping to a typed array. **Copy-Of** keeps
the array shape, including when duplicate occurrences append more members.
**For Each** on a scalar array can run a function pipeline for each member.

Structured output values are detached from their source. For example, mapping
an object and overriding a child field in a later rule leaves the original
object available to other rules. If a child rule targets a field below a scalar,
the error names the conflicting target path.

Preview, Run, Debug, and Python exports preserve explicit field references such
as `${true}` and `${1}`, even in older target-to-expression mappings. Function
pipeline arguments that contain reference-shaped text stay literal in visual
mappings. Use a field expression when an argument should be resolved at runtime.

### Draft mappings and function pipelines

Pending rules and children of disabled repeating mappings remain editable.
Preview, Run, Debug, and generated XML skip them until the rule is approved
or the loop is enabled. An independently configured duplicate keeps its own
source and runs under its parent scope.

In **AI Mapping**, type a comma-separated function pipeline, such as
`trim, replace("old,new","new"), upperCase`. Arguments can include JSON arrays
and objects. Press **Enter** or leave the field to apply a complete pipeline.
**Escape** reverts the edit, and Studio highlights unfinished pipelines
before running a preview or saving. Older projects that store mappings as
target-to-expression objects open in the same editors.

### Grouping formulas, conditional mappings, and integer precision

In DataCompose **Input**, choose **For Each Group** for a repeating target and
enter a field path or formula in **Grouping key**. For example,
`lowerCase(trim(${vars.current.region}))` groups rows by normalized region.
Groups and their members preserve first-seen order. Visual mappings keep
different scalar types separate, so the number `1` and the string `"1"` form
different groups. Map `${vars.groupKey}` or `current-grouping-key()` to retrieve
the key. Both are available inside nested member mappings. Generated XML
bindings use text keys and support relative XML field paths, `trim`,
`normalizeSpace`, `upperCase`, and `lowerCase` in grouping formulas.

**If**, **When / Otherwise**, `ifThenElse()`, `default()`, and `coalesce()` only
evaluate the expressions needed to produce the selected value. For visual
mappings, **Skip failed field** and **Map null and continue** handle expression,
pipeline, and conversion errors in individual fields. Lookup tables are also
available in repeating pipelines. Collection selection errors, grouping errors,
execution limits, and target schema validation still fail the activity.

Integer literals entered in **Input** and integer operands to `add`,
`subtract`, `multiply`, `mod`, `sum`, `min`, and `max` preserve large IDs.
`toInteger` truncates decimal text without rounding through floating point.
Division, averages, and arithmetic with fractional operands use floating point.

### DataCompose preview and saved tests

**Map & Test** sends JSON sample text to the runtime without rounding large
integer IDs. Editing or resetting the sample clears the previous generated
output. **Reset** restores the saved sample, including raw XML.

Open **Saved transformation tests** in **Map & Test** and choose **Use current
test input** to start a repeatable case from the current JSON or XML sample.
Enter the expected runtime output as JSON or review the value filled by **Use
generated output**. To test rejection, select **Expect a mapping or
validation error** and enter text that identifies the diagnostic. The match is
case-insensitive. A successful transformation or a malformed JSON test fixture
cannot satisfy an expected error. Older saved cases keep working.

Preview, saved suites, and the Python archive test runner use the same sample
evaluation. Whole-input references such as `${last}` work inside functions, and
an explicit nested sample field takes precedence over an upstream-name fallback.
Each Python archive contains a `run_tests.py` runner for the saved cases.
Generated XML bindings and their local schema assets are retained in
transformation templates.

DataCompose validates JSON Schemas that contain constraints without an explicit
`type`, including `prefixItems`, `additionalProperties`, and length limits.
`dependentSchemas` applies a subschema to the complete object when its trigger
property is present. Legacy `dependencies` supports both required-property
lists and dependent subschemas. This applies to the source and target runtime
validation paths. [JSON Schema applicator keywords](https://json-schema.org/draft/2020-12/json-schema-core.html#section-10.2.2.4)

Local JSON Schema `$ref` pointers support percent-encoded UTF-8 names, escaped
slashes and tildes, and array positions. Studio's schema tree, automatic mapping,
and runtime validation resolve the same local pointers. A malformed pointer or
nonexistent array index fails runtime validation. [JSON Pointer URI fragments](https://www.rfc-editor.org/rfc/rfc6901.html#section-6)

Numeric validation uses the exact decimal value for JSON Schema `multipleOf`,
including large integers and fractional divisors. DataCompose accepts numeric
exclusive bounds and the legacy draft-04 boolean flags paired with `minimum`
or `maximum`. XSD decimal digit limits are checked at full precision.
[JSON Schema numeric validation](https://json-schema.org/draft/2020-12/draft-bhutton-json-schema-validation-01#section-6.2.1)

For an XSD choice made up of element alternatives, DataCompose checks that a
single choice selects at most one branch. For repeating choices whose
alternatives each declare one element, it counts mapped occurrences across
all branches and checks each item's type. A scalar counts as one occurrence
and an empty array supplies none. Studio marks each alternative as optional
and shows the repeated alternatives as collections in the mapping tree.

DataCompose follows nested choices, sequence branches and named groups declared
in the same XSD. It validates the selected branch and reports missing fields
inside it. Optional sequences can be absent, and their required fields are
checked once the sequence is mapped. A repeating choice can contain nested
single-occurrence choices when every alternative ultimately selects one
element. For multiple occurrences of a branch containing a sequence, use
a repeating wrapper element around the sequence to keep each record's
fields together. [W3C XML Schema model groups](https://www.w3.org/TR/xmlschema-1/#Model_Groups)

Map & Test uses the selected root and XSD element order in Generated
Output. It preserves local namespace overrides on the previewed XML.

- Equality no longer executes unrelated relational operators, and Boolean values
  are distinguished from numbers in structured comparisons.
- If/else, default, and logical operators skip evaluation of unneeded expressions
  while still checking their syntax. Empty and null collections skip lambda
  execution; null-capable collection operations preserve null.
- Object mapping supports value/key/index parameters, anonymous `$`/`$$`/`$$$`
  parameters and dynamic object keys. `filterObject`, `minBy`, `maxBy`, `zip`,
  `unzip`, `mod` and `pow` are available. DataCompose functions remain a separate palette.
- Quoted Unicode text, subtraction without spaces, exponent-form numbers and
  trailing whitespace work. Unknown identifiers/coercions and unsupported module
  imports, writer properties, language headers and output formats raise errors
  rather than silently changing behavior.
- XML input retains attributes on leaf elements and handles MIME parameters.
  The internal representation uses `@attribute` and `#text`; this is a MINA value
  representation, not an implementation of every XML selector in another language.
  XML output understands that representation. DTDs and external entities are
  disabled, parsing has normal tree limits, and XML input is capped at 8 MiB.
- Repeated formulas reuse immutable token lists in a 128-entry cache. Payloads,
  lambda environments and results are never cached. Expressions are capped at
  64 KiB. This is token reuse, not compiled streaming execution.
- Script execution runs off the async event loop in Run/Debug, matching the direct
  archive's scheduling behavior. A regression verifies other async work can proceed.
- The direct exporter accepts the Transformer's default operation, matching Run,
  Debug and the engine archive. The pre-fix failed benchmark is retained as evidence.
  Both archives declare the XML reader's existing `lxml` dependency in their
  generated deployment checks, including scripts that select XML at runtime.
- Studio includes object-filter and highest-score script starting points, with
  updated activity help describing the embedded language subset.

## Capability assessment

| Area | Schema-driven DataCompose | Scripted Transformer | Qualification / remaining boundary |
| --- | --- | --- | --- |
| Schema trees and target editing | Selected XSD roots/types, inline contracts, occurrence markers and source views | Source/target schema selection for script generation | Not a claim of identical designer controls; script schema selection is not full source/output validation |
| Direct, conditional and repeating mappings | Copy-Of, For-Each, grouping, If/Choose and independent duplicate occurrences | Objects/arrays, conditions, defaults and collection lambdas | Existing DataCompose regressions plus new scripted semantic cases |
| Expressions and functions | General functions, XPath 1.0/2.0 catalogs, custom functions and lookup tables | Configured module imports, constants, multiline functions and listed built-in modules | Not all proprietary extensions or every external library/overload |
| XML bindings | Offline XSLT 1.0/2.0, generated binding round-trips within the documented subset | Basic XML read/write | Not full namespace-aware script selectors, mixed content, writer settings or proprietary parallel XSLT extensions |
| Format conversion | Use schema mapping with Parse/Render activities | JSON, XML, CSV and plain text paths | Not every binary, Java object, spreadsheet, copybook or flat-file format supported by other engines |
| Source/target metadata | Schema validation, source coercions and occurrence overrides | JSON Schema/XSD source and target enforcement with packaged local references | Validation now applies in preview and all execution modes; richer inference remains distinct |
| Multiple output targets | Mapping rules build one structured activity output | Atomic independently scripted payload, attributes and named-variable targets | Streaming multiple targets use per-record JSON envelopes |
| Visual/source synchronization | Supported visual rules can generate and restore XSLT | Object-field synchronization and whole-expression graph nodes | Unsupported syntax is preserved; arbitrary code is not inferred as detailed field connections |
| Preview and tests | Map & Test, saved cases, expected output comparison | Map & Test using the shared embedded engine | API-level preview verified; installed desktop mouse interaction not automated in this review |
| Large inputs / streaming | Bounded file-record execution and explicit batch helpers | Incremental JSON array/JSONL/CSV input and atomic file output | Not arbitrary live connector stream objects or all external reader/writer conventions |
| Migration | Supported process/binding imports with diagnostics | Supported expression subset | Not lossless conversion of arbitrary projects, modules or proprietary code |

The stated boundaries remain real. Installing more function names or presenting a script
as accepted would not make those semantics equivalent. Scripts using unsupported
features should be migrated explicitly; do not treat an accepted small sample as
proof that every input or external project is compatible.

## Verification and performance

`backend/tests/test_transform_semantics.py` checks documented control-flow,
collection and string behavior. `test_transform_execution_parity.py` checks eight
independently reviewed cases through preview, Run, Debug and both generated
archives, plus event-loop responsiveness. Existing DataCompose tests cover schema,
cardinality, repeated structures, bindings and archive behavior. Installed sample
bindings are imported and exercised with `test_bw613_vendor_samples.py`; this
executes their converted representation in MINA, not the installed vendor engine.

The benchmark runs an eight-field transformation of 100,000 approximately 1 KiB
records with four workers, batches of 1,000 and a 600-second deadline per mode.
Every output is checked against a separately constructed expected record, including
trim/uppercase normalization and an array sum. Run/Debug log bookkeeping remains
enabled. Generated archive startup, import, IPC and final cleanup are included.
This common workload is narrower than the entire capability matrix and is not a
long-duration memory soak or a comparison against another runtime.

Measured on 2026-11-16, all eight cases completed with 100,000 unique payloads
verified per case (800,000 records total):

| Activity | Run seconds | Debug seconds | Direct archive seconds | Engine archive seconds |
| --- | ---: | ---: | ---: | ---: |
| DataCompose | 38.91 | 41.95 | 11.72 | 18.61 |
| Transformer | 27.50 | 30.72 | 9.08 | 15.05 |

See the [aggregate evidence](validation/mapping-conformance-summary-2026-11-16.json)
for exact values and individual report filenames. The original direct archive
default-operation failure is retained in
`validation/mapping-transformer-python-direct-before-default-export-fix-2026-11-16.json`.
The shared harness's older reports use a generic DataCompose scope label even for the
Transformer workload; the `family` field selects the activity actually executed.

From the repository root with backend/test dependencies available:

```text
python scripts/flow-throughput.py --family mapper --mode run --records 100000 --deadline 600 --output tmp/mapper-run.json --diagnostics tmp/mapper-run-logs
python scripts/flow-throughput.py --family transformer --mode run --records 100000 --deadline 600 --output tmp/transformer-run.json --diagnostics tmp/transformer-run-logs
```

Repeat each with `debug`, `python-direct` and `python-engine` and fresh output paths.
No broker or network service is required. Keep temporary generated files out of Git.
