# XML, JSON, Data and Avro Parse and Render activities

All six Parse/Render XML, JSON and Data activities use one implementation in Studio, Engine Python archives. **Configuration** contains design selectors and checkboxes. Map documents, paths, encodings, delimiters, fixed offsets, root names, JSON formatting and other runtime values in **Input → formatOptions**. A mapped option takes precedence over the checkbox, activity default or shared Data Format value. Existing text settings appear as editable Input mappings; Studio migrates them when you edit the mappings. Attach project or inline schemas in the Input/Output Editor.

## Every error of an input in one report

Parse XML, Render XML, Parse JSON, Render JSON, Parse Data and Render Data check the
complete input before they fail. The error lists every problem with its place, so the
input can be corrected in one go:

```text
The input is not valid JSON: 3 errors
1. Line 2, column 9: "01" is not a valid JSON number; remove the leading zero, or write it as text in double quotation marks
2. Line 4, column 3: a comma is missing before this property
3. Schema: qty: 0 is less than the minimum of 1
```

- **Parse JSON and Parse XML** report every syntax error with its line and column. When a
  schema is checked, the schema errors follow in the same report, marked `Schema:`. If the
  syntax errors leave the structure unclear, such as an element that is never closed, the
  report says that the schema is checked after they are corrected.
- **Render JSON and Render XML** report every value or name that cannot be written, with its
  path, together with the schema errors of the input.
- **Parse Data and Render Data** report every wrong field of every record, with the record
  number, the line and the field name, and also header, quote and column-count errors. With
  **Stream large files**, the whole file is checked and no output file is written when it has
  errors. **Continue on record errors** still keeps the good records; the message of a
  rejected record now names all of its wrong fields.

One problem gives one line. A message shows the first 100 errors, and at most 1,000 are
collected. In a **Catch**, `details.errors` holds the list and `details.errorCount` its
length. Run, Debug, Python exports and the Control Plane give the same report. **Map & Test**
also lists every syntax error of a JSON sample.

## Import project schemas and samples

In Project Explorer, right-click **Schemas** and choose **Import Schema or Data Format**. JSON and XML sample files stay under their own file names. You can select them directly in the **Output** tab of Parse XML or Parse JSON, in the **Input** tab of Render XML or Render JSON, and as DataCompose source or target schemas. XSD and JSON Schema files are listed alongside the samples.

MINA derives an activity contract when you choose a sample. A retained sample remains sample data when edited, including JSON with properties named `type` or `properties`. XML samples use XSD structure, including their single namespace, attributes, and repeats. JSON samples use JSON Schema in Native JSON and DataCompose. For XML activities, MINA projects a JSON file's supported structure to XSD under a `root` element, with `item` elements inside arrays. This projection describes XML structure. Use an authored XSD for exact XML validation rules, multiple namespaces, qualified attributes, or JSON Schema structures the XML projection cannot represent. Parse JSON uses its XSD mode when you choose an XML sample or an XSD.

Saving an edited sample in **Schemas** refreshes its derived contracts in Parse XML, Parse JSON, Render XML, Render JSON, and DataCompose. Existing mappings stay in place. If a field was removed, renamed or changed type, review its mapping against the refreshed structure. If a linked contract cannot be inferred from the edit, Studio reports the error and keeps the previously saved sample and contracts. Choose **Infer Schema from Sample** to save a separate inferred schema to edit and reuse.

When moving a structured project folder, keep each schema's adjacent `.meta.json` file. It stores the schema identity, relative source path, and whether Studio imported the file as sample data. Renaming a sample in **Schemas** retains its activity links and mappings.

When a sample save removes a mapped field, changes its type or repeating structure, or leaves a new required input unmapped, Studio lists the affected activity and field. Select **Open mapping** to jump to its Input tab and focus the field. For a deleted target, **Mappings to removed fields** exposes the saved expression so you can remap it and remove the obsolete rule. Use **Sample mapping warnings** in the status bar to reopen the latest report during the Studio session. The report checks schema paths and direct references. Expressions that compute paths at runtime still need a test run.

DataCompose uses relative project XSD imports and includes for **Map & Test** and mapped-output validation in Run, Debug, and Python exports. Validation checks fields declared in included and imported types while retaining the mapped object. Keep the entry XSD and its dependencies in **Schemas** with their relative paths intact.
Generated DataCompose XML bindings use the current selected source XSD in Map & Test, Run, Debug, and Python exports. A generated binding uses the selected root and the source XSD's namespace and element qualification rules.

## XML

Parse XML accepts text, base64 binary or dynamic input. Map binary input to `xmlBinary.bytes` and optionally supply `xmlBinary.forceEncoding` and `xmlBinary.byteCount`. Without an override, Parse XML uses the byte order mark or XML declaration. Attributes use `@name`, schema-defined repeating elements are arrays even with one occurrence, and ordered mixed text and child elements use `#content`.

Render XML accepts a parsed wrapper or a mapped schema tree. In Configuration, choose text or binary and set the default validation, declaration, indentation and namespace options. In Input, map `byteEncoding` for binary output and `formatOptions.cdataElements` for CDATA. The CDATA picker can insert paths from the selected input schema. Binary output includes `xmlBytes`, plus the existing MINA `binaryContent`, `bytes`, `byteCount` and `encoding` fields.

Validate parsed output and Validate input tree perform XSD validation, including required children, attributes and datatypes. Select the entry XSD as the activity schema. Keep its `xs:include` and `xs:import` dependencies as project schema assets with the relative filenames used by `schemaLocation`. An import without a location resolves only when there is one project XSD for that namespace. The schema tree and Engine Python archives use the same project assets.

The resolver is offline: URLs, local machine paths, traversal outside the project, DTDs, entities, XSD redefine and override are rejected. XML input is limited to 64 MiB; each XSD to 8 MiB and a dependency graph to 32 MiB. Namespace URIs and mixed text are preserved structurally; serialized prefixes, whitespace and lexical formatting need not match the original bytes.

Binary XML output preserves characters outside the selected encoding using numeric XML character references. For CDATA-selected text, references are emitted outside the CDATA sections so parsing restores the original value. Literal ampersands and `]]>` content retain their values. A CDATA selector can be a schema path such as `record.notes` or an expanded element name such as `{urn:example}notes`. Expanded names match both the namespace and local name. Imported binary render bindings can carry a mapped byte encoding alongside the XML document. MINA uses that encoding and serializes the document inside the binding. Schema-tree mappings with expanded namespace names are ordered according to the XSD and retain qualified attributes. Unknown input or output styles raise a validation error. Without a schema, Render XML rejects invalid element or attribute names (such as `a b` or `1`) and control characters XML 1.0 does not allow with an `XMLRenderException` that names the element. A list mapped straight to the root element is refused too: map it to a field below the root, such as `order`.

## JSON

Select the conversion mode under **Configuration → Schema type**:

- **Native JSON** is the existing MINA mode. It parses and renders objects, arrays and primitive values directly. It supports offline JSON Schema validation with local references, and can omit null object fields without changing array positions.
- **Generic** converts between a JSON string and an XML string without a schema. With Badgerfish selected, namespaces use `@xmlns`, attributes use `@name` and text uses `$`. Generic Render JSON treats XML text as strings unless **Infer numeric and boolean values** is enabled.
- **XSD** converts between JSON and a schema-defined XML tree. Select an XSD in Parse JSON's Output Editor or Render JSON's Input Editor. Validation is on by default. **Ignore additional JSON fields** filters unknown input fields when validation is enabled. An array declared by the XSD remains an array even when only one value is present.

New JSON activities default to **XSD**. Existing activities without a saved mode continue to use **Native JSON**. The JSON root styles are **None**, **JSON with Root** and **Anonymous Array**. For Anonymous Array in XSD mode, the root must have one repeating child. **Use null for empty values** represents empty containers as nil when there is an XML container. Parse JSON rejects malformed JSON and non-finite numbers; its duplicate-key policy supports First wins, Last wins and Error. Render JSON can format the result and exposes the serialized output as `jsonString`.

XSD simple-content types retain their primitive text datatype, including inheritance from another simple-content type. A type with attributes exposes its text as `#text` in XML schema-tree mappings, alongside `@attribute` fields. Parse JSON's normalized output aliases expose the same text as `$` and attributes without `@`; Studio source paths match those aliases. A simple-content value with no attributes is a primitive field. XML boolean text accepts the whitespace permitted by its XSD datatype.

On Render JSON, explicitly mapped schema-tree fields take precedence over a predecessor's serialized XML wrapper. Mapping only `formatOptions` changes formatting or conversion settings without replacing the payload. **Use empty values for null** substitutes empty containers for schema-typed nil objects/arrays; nil primitives remain JSON `null`, including primitive items in repeating fields, preserving array positions. Empty simple-content strings with attributes remain explicit text values.

## Delimited and fixed-width Data

Parse Data accepts a string or runtime file path with a selected encoding. Map `text` or `fileName` in Input. Use `skipHeaderCharacters` to bypass a preamble, `noOfRecords` to limit a batch (`-1` means all records), and `startRecord` for a zero-based manual offset. If you leave the offset unmapped, each batch advances the same activity's cursor within that task execution. Use `done` to exit a loop and `nextRecord` when supplying your own offset. **Continue on record errors** returns invalid field values or column counts in `ErrorRows.error`; an invalid document structure, such as an unterminated quoted field, still fails.

Configure the format inline or add a JSON schema asset under **Project Explorer → Schemas** with a `dataFormat` object. Select it as **Shared Data Format** on both activities. For example:

```json
{"dataFormat":{"format":"delimited","delimiter":",","header":true,"fields":"id,name","fieldTypes":"integer,string","strictColumns":true}}
```

An optional `schemaId` links the shared format to a project row schema. Parse Data exposes typed `records`, `Rows.schema`, record counts and the XML representation. Render Data accepts mapped records and exposes the rendered value as `text`, `Text` and `content`.

To reuse an existing layout, right-click **Schemas** and choose **Import XSD or Data Format**. Select a Data Format XML resource (`.dataformat`, `.dataformatresource` or `.dataformatsharedresource`) or a ZIP containing it and its companion XSDs. ZIP entries retain their relative paths. The importer converts delimited and fixed layouts into reusable MINA assets and links supported Parse/Render Data references in imported processes.

A source module property bound to the Data Format column separator becomes a MINA environment property and an editable **Input → formatOptions → Column separator** mapping. Import the ZIP with its `default.substvar` and, if available, `local.substvar`, `dev.substvar`, `qa.substvar`, `pre.substvar` or `production.substvar`. A profile value overrides the default, which falls back to the resource's literal separator if present. If no value is available, set the imported property before running. Select the imported Data Format on both activities to add its mapping without overwriting custom mappings. Unsupported substitution targets and ambiguous or secret profile values are reported during import.

Quoted CSV values retain delimiters, escaped quotes and embedded line breaks. Enter `\t` or `Tab` as the separator for tab-separated files. Literal multi-character delimiters and any-character separator sets also support quoting. Render Data exposes both `content` and `text` for mapping into HTTP bodies, files or subsequent activities. Headers, line endings and final separators are configurable.

Parse Data also accepts binary input (for example an HTTP body), decoded with the selected file encoding (UTF-8 with an optional BOM by default). Typed fields are strict: integers and decimals use ASCII digits only (`1_000`, `1,000` and `NaN` are rejected), booleans accept `true/false`, `yes/no`, `y/n` and `1/0`, and empty typed fields become `null`. Errors name the record, line and field, for example `Record 3 (line 4): field 'qty': invalid integer 'x'` or `Line 7: Unterminated quoted field`; with **Continue on record errors** each `ErrorRows.error` entry carries `recordNumber` and `lineNumber`. Render Data writes booleans as `true`/`false`, objects and arrays as compact JSON, and `null` as an empty field. Database and Excel values are written as text: a date as `2026-01-02`, a date with time as `2026-01-02 03:04:05`, binary as Base64 and a number with all its digits, never as `1E+2`. Render JSON and Render XML write a date with time as `2026-01-02T03:04:05`. Without configured field names, the columns are every key that appears in any record (first-appearance order). Non-finite numbers fail with `RenderDataException` naming the record. Render Data does not escape spreadsheet formulas: values starting with `=`, `+`, `-` or `@` are written as-is.

Fixed-width records use positive widths or zero-based `start:end` offsets (end excluded), so columns can have gaps. The optional fixed line length includes the separator. Numeric fields use left padding and preserve significant trailing zeroes. Strict mode rejects every over-width value. Permissive mode cuts text to the field, but a number that does not fit always fails, because `12345` must not become `1234`. Single-character delimited and fixed-width files are read record by record; the multi-character delimiter reader has a 64 MiB limit. Use DataCompose for hierarchy and complex transformations.

## Data validation and layout safeguards

Parse Data and Render Data now have an optional **Validate records against
selected XSD** checkbox. The equivalent dynamic Input options are
`formatOptions.validateOutput` for parsing and `formatOptions.validateInput`
for rendering. Validation uses the complete record XML and selected project or
inline XSD, including packaged imports/includes, required fields, numeric
facets, string constraints and namespaces. Validation is off by default for
existing Data activities. Enabling it without an XSD fails explicitly. JSON
Schema field inference does not substitute for XSD record validation.

Validation runs on the parsed batch or on the structured render input before
formatting. It does not validate the truncated text of a permissive fixed-width
render; enable strict mode to prevent truncation. If all records are rejected or
the batch is empty, an XSD requiring at least one row can reject the batch.

Declared field names and types are matched by name when a CSV header is in a
different order. Under **Require exact record fields**, headers must contain
the declared names, with no missing/extra fields; a different order is allowed.
Without strict mode, legacy unmatched headers retain positional type fallback.
Empty or duplicate field/header names are rejected. A separator at the end of the
header line (`id,name,`) is not a column, unless exact record fields are required.
Without a schema, the names in **Field names** (or in the shared Data Format)
appear under `records` in the Output tab and the mapping trees. A header can hold
more columns than that, so mappings to other `records` fields are accepted. Header names remain case
sensitive. This prevents an integer type intended for `id` being applied to
the `name` column merely because the source changed column order.

Strict rendering requires every declared field and rejects extra fields for
single-character, multi-character and fixed layouts. An explicit null field
remains distinct from a missing mapping and renders empty/padded text under
existing rules. Fixed numeric zero-fill keeps a negative sign at the front
(`-12` at width five becomes `-0012`).

Automatic batch cursors now reset when field types, fixed offsets/length,
trimming, fill, strictness, validation/schema or record-error handling changes,
as well as when the source/header/separator changes. Changing batch size alone
continues from the current position. Task runs retain separate cursor state.

Unknown format, separator rule, blank-line policy and line-separator options
fail rather than silently falling back to a different interpretation. Supported
line-separator selectors are Auto, LF, CRLF and CR.

**Nested record structures** preserves parent paths and repeating JSON-valued
columns. **Stream large files** parses to JSON Lines or renders JSON Lines to a
formatted file in byte/count-bounded batches, returning file/count metadata.
Multi-character separators use the same bounded reader. **Continue on record
errors** now supports bounded malformed-quote recovery and physical-line mode,
with explicit rejected-record reporting. Recovery cannot remove the inherent
ambiguity of missing quotes; select the policy matching the source contract.
See [nested records and streaming](DATA_NESTED_STREAMING.md) for Input mappings,
validation scope, limits, atomic output behavior and complete-flow measurements.
Streaming activities also support explicit **Group header/detail/trailer
records**, **Validate whole-file rules** and **Validate complete file against
XSD**. Map role layouts, trailer controls, file counts/totals, unique keys and
root attributes dynamically in Input. Global XSD validation runs through EOF
before publication, replacing batch-only checks for that stream. See the
[HDT and whole-file guide](DATA_GROUPS_VALIDATION.md).

See [gap verification](validation/mapper-data-gaps-summary-2026-11-16.json)
and [changed files](MAPPER_DATA_GAPS_CHANGED_FILES.md).

## Dynamic HTTP and REST invocation settings

HTTP Request and REST Invoke Configuration keeps the display name and shared connection selector. Request-specific settings are mapped in **Input → RestInputRequest**:

```text
RestInputRequest
  Config
    host, port, scheme, requestURI, Method, RequestBody, bodyFormat
    QueryParameters, URIParameters, QueryString, FilePath
    timeout, activityTimeoutSeconds, followRedirects, raiseForStatus
    openApiDocument, operationId, openApiBaseUrl
    openApiReferenceDocuments, openApiAllowedRefOrigins
    validateRequest, requestSchema, validateResponse, responseSchema
  Headers
    accept, content-type, Accept-Charset, Accept-Encoding, Cookie, pragma
  CustomHeaders[] → name, value
  mimeEnvelopeElement
    mimePart[] → mimeHeaders, binaryContent | textContent | fileName
```

Map constants, properties, upstream values or functions. String literals require quotes; booleans use `true`/`false`. Contract/schema fields accept JSON objects or quoted JSON/YAML/XSD text as appropriate. Operation IDs select the contract operation, whose method/path are authoritative. Empty custom schema overrides use the contract.

Previously saved Configuration values appear as typed Input mappings without a manual migration. Listener routing, server connections and security policies remain startup settings because they must exist before a request arrives. Keep external-reference origins restricted to trusted values; empty disables network reference retrieval.

## Verification

The tests cover binary encoding overrides, CDATA, XML namespaces, XSD import/include resolution and access boundaries, Generic and XSD JSON conversion, Data Format import, dynamic Input mappings, rejected records, batching, multiline CSV and fixed offsets. All six activities run in fresh Direct and Engine archives and are compared with Studio Run and Debug.

### Imported processes

Import a compatible process ZIP from Studio. MINA can retain XML and JSON Parse/Render steps and their original XSLT input bindings. Selected XSD elements are resolved by namespace and local name, including schemas embedded in the process. When a connector blocks full process conversion, the import can recover supported DataCompose and format activities as separate subtasks. Supply each recovered activity's original input variables by name. Studio reports unbound Parse Data resources and empty input bindings.

From `backend`, with its Python environment:

```text
python -m unittest tests.test_format_activities tests.test_http_dynamic_contracts tests.test_ai_exception_data tests.test_raw_python tests.test_engine_export tests.test_activity_packs -q
```

References: [Python CSV newline handling](https://docs.python.org/3/library/csv.html) and [lxml parsing and validation](https://lxml.de/apidoc/lxml.etree.html).
## Selecting the XSD entry structure

When an XSD contains several global elements or named complex types, choose the
required **Structure** beside the schema selector. This choice controls the
activity's Input/Output tree, XML root, schema-derived record fields and runtime
validation. Other declarations stay available as dependencies and as choices;
they are not shown as additional mapping roots. The selected entry is retained
in Run, Debug and both Python export formats. Imported schema text is hidden;
inline source editing is available explicitly through **Edit inline schema**.
## Apache Avro

Add **Render Avro** or **Parse Avro** from **Data** in the activity picker. In **Input**, select a project `.avsc` writer schema or map an Avro schema object or JSON text dynamically. A mapped schema overrides the project selection. Parse Avro also accepts a project reader schema. Studio uses the selected contract to show the record fields in the mapping tree.

| Mode | Render Avro | Parse Avro |
| --- | --- | --- |
| `container` (default) | Writes one record or an array of records as an Avro Object Container File. Map `avroCodec` to `deflate` for compression. | Reads the writer schema from the container and returns an array under `value`. |
| `datum` | Writes a single uncompressed binary value with the mapped schema. | Requires the writer schema in `avroSchema` and reads one value. Bytes after the datum raise a fault. |
| `single-object` | Writes one binary value with an Avro single-object header and schema fingerprint. | Requires the writer schema and rejects a marker or fingerprint mismatch before decoding. |

Map `avroBytes` from Render Avro to Parse Avro, or map base64 file or message content. Render Avro also returns `byteCount` and `recordCount`. Parse Avro returns `recordCount` with the decoded value. An optional `avroReaderSchema` resolves compatible schema changes and reader defaults. Avro byte fields appear as base64 in parsed output, and Avro date and timestamp values appear as ISO strings. Render input values must match the Avro writer schema.

Each activity processes up to 64 MiB of encoded Avro and 100,000 container records. Run and Debug use the same codec as both Python archive formats. Archive qualification reports the existing `fastavro` dependency for flows that use these activities.
