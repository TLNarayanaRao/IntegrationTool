# Data and message patterns

This guide shows how to combine activities for common jobs. The page of each activity describes all its fields.

## Store and deliver later

Use a store when a target system may be down and the sender must not wait.

1. In the receiving task, add **Store Message** and answer the caller.
2. In a Timer task, add **Take Message** and continue only while `found` is true.
3. Deliver the message and call **Settle Message** with outcome `delivered`.
4. In the Catch path, call **Settle Message** with outcome `failed`.

After the last attempt, Take Message pauses the store, drops the message, or moves it to a fail store. The Control Plane shows each store under **Runtime operations > Message stores**. An operator can read a message, retry it, delete it, move it back and resume a paused store. Delivery is at least once: make the target accept a repeated message.

## Changed records only

**Find Changes** compares a full list of records with the last confirmed run and returns `added`, `updated` and `deleted`. Deliver them, then add **Confirm Changes** with the `changeToken`. If the flow fails before that, the next run returns the same changes again. Clear **Report missing records as deleted** when the source returns only part of its records.

## Golden records

**Match Golden Record** links records from several systems to one golden record. Write one match rule per line; fields separated by a comma must all match. The first rule that finds a golden record wins. Uncertain records wait in quarantine, where a data steward links, creates or rejects them in the Control Plane under **Runtime operations > Golden records**. **Get Golden Record** also translates the ID of one system into the ID of another.

Message stores, changes and golden records are kept in one file on each runtime host. Instances on that host share it; instances on other hosts do not. The Control Plane pages need a Python application on a host-based Data Plane that was exported with this version of Studio.

## Continue after a restart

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

### Run the sample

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

## Join and compare lists

Open **Samples → Projects → Join Records and Compare Record Sets**. Run or debug **Reconcile-Orders** with `{}`. Both left joins attach customer tiers before comparing by `record.id`. Inspect End for inserted order 104 (unmatched customer), updated order 101 (quantity 1 to 3), deleted order 102 and one unchanged order (103). Two current orders matched customers.

To test your own batches, supply `previousOrders`, `currentOrders` and `customers` as arrays in the initial JSON. Each order needs a unique `id` and a `customer` key. Customers use `id`. Omitted arrays use the sample task variables. Supply `[]` for an intentionally empty snapshot. The same customer list enriches both snapshots.

Select **Run-Order-Demo** as the one-shot starter when packaging. It includes the Reconcile-Orders subtask automatically. For large test inputs, export the sample as Engine Python and run `python join-compare-orders.pympkg --task main --input-file orders.json` with the actual archive filename. Use a UTF-8 JSON file with the three arrays. This option also works with `--qualify-task`. Use either `--input` or `--input-file`. The file avoids command-line length limits and still loads the full batch in memory.

Open **Samples → Tools** and click **Try Example** on **Record Join Preview** or **Record Set Diff**. Edit the sample JSON and run it to copy the output. Both tools send data to the configured Studio backend. Preview limits are 250,000 input characters and 1,000,000 output characters.

- **General → Join Records** enriches orders using a customer list. Map the order array to Records and the customer array to Reference rows. Set Record key to `customer.id` and Reference key to `id`. Each joined item contains `record` and `match`. Left keeps missing matches as null. Inner skips those pairs. Route on `unmatchedCount` in either mode. Many orders may reference one customer, but each reference key must be unique.
- **General → Compare Record Sets** takes two complete snapshots with unique keys. Map Previous snapshot and Current snapshot. Use `inserted` for new rows, `updated` for before/after pairs and `deleted` for removed rows. Check `unchangedCount` for rows without changes. Object field order is ignored and array order matters. A partial snapshot can report false deletions.

Keys default to `id` and support dotted paths. String and numeric keys are distinct. Use strings for identifiers with leading zeros or high precision. Null, blank, missing and duplicate reference or snapshot keys raise InvalidInputException. These activities work in memory. Keep batches bounded, especially when many records match a large reference row.

## Check totals

**Check Control Totals** compares a list with the count or the sum that the sender announced. Use it before you publish a batch.

1. Map **Records** to the list, for example `${Parse-Batch.lines}`.
2. Map **Expected count**, **Expected total** or both, for example `${Parse-Batch.lineCount}`.
3. Enter **Amount field** relative to one record, such as `pricing.net`. Leave it blank for a list of numbers.
4. Choose what happens on a mismatch: **Fail** raises `ControlTotalError`, and **Report** returns `valid`, `reason` and `errors`.

For example, amounts `"0.10"` and `"0.20"` with the total `"0.30"` are balanced. Use text for amounts to keep them exact.

## Messages that arrive twice

Most systems can deliver a message again after a failure. These activities keep their state in a store.

- **Deduplicate Message** claims a message by a stable key. A key that was completed before is reported as a duplicate.
- **Message Receipt** marks the claim as completed after your work, or as failed on the error path. Acknowledge the broker last.
- **Replay Messages** lists failed messages, or releases one key so that it can run again. With the action `list`, nothing is sent again.

Activities that work together need the same **Message namespace** and the same store. With **State backend** `sqlite`, the store is a file: copies on one host share it, copies on other hosts do not. With `postgresql`, all copies share the database that `MINA_MESSAGE_STATE_POSTGRES_DSN` names. Make the target accept a repeated write, because no activity can guarantee that an external system is written exactly once.

## Collect and split messages

- **Aggregate Messages** collects messages with the same correlation key until the expected count is reached. Go on only when `ready` is true. A repeated message ID does not count twice. A group that never becomes complete needs a flush.
- **Split Records** divides a list into parts of a given size. Use **Iterate** or **For Each** to send each part.

A payload can have up to 1 MB and a group up to 64 MB.

## Bytes, text and archives

Use an activity’s **Input** tab to map runtime values. Enter
values that stay the same, such as a listener route or a file path, on
**Configuration**.
**Get Shared Variable** has no editable inputs. Use its Configuration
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

### Empty and binary values

Write File accepts an empty Base64 mapping for a zero-byte file. A missing or null direct binary source stops a file or S3 write before it can overwrite existing data. If you map both text and empty binary content, choose Binary to write the empty file. Create CloudEvent stores raw bytes in data_base64. Parse CloudEvent accepts a structured JSON object, text or UTF-8 bytes. A binary event retains its Base64 field when read.

S3 Write Object accepts bytes, text, JSON or explicitly mapped Base64. Enable **Write only if the key does not exist** to prevent replacing an existing object. S3 Read Object checks the byte limit and verifies the downloaded size against ContentLength when available. Cloud limits and wait settings require whole numbers.

## Tables and spreadsheets

Render Data treats dotted keys as literal column names unless nested records are enabled. For example, a single column named customer.id stays intact in flat mode.

Excel uses column numbers for blank headings, such as column2. Give each column a unique name. With nested headings enabled, avoid combining a field such as customer with customer.id. Excel reports the sheet and conflicting columns. Use positive whole numbers for row positions. Maximum rows is per sheet and zero reads all rows.

Transform accepts UTF-8 CSV with or without a byte order mark. Both streaming and in-memory inputs require nonblank, unique headers and the same number of fields in every row. Quote multiline values and use an explicit empty cell for a missing value.

## Databases

Use `:name` parameters for Query, Update, and Insert, and map each value under **Input → parameters**. To execute multiple records together, enable **Batch update** and map **records**. An empty list writes zero rows. For **Insert if record does not exist**, map an INSERT statement to **InsertStatement** and provide the parameters used by both statements. MINA runs the INSERT only when the UPDATE affects zero rows. If you need an atomic upsert across concurrent executions, use your database's native upsert statement.

To page through a query, enable **Process result in subsets** and use a stable `ORDER BY`. Start with **Row offset** zero. Pass the previous result's **nextRowOffset** to the next call and stop when **lastSubset** is true. **Maximum rows** caps the total rows across those pages. Each call re-executes the query.

### PostgreSQL samples

1. Run the script `/samples/postgresql-setup.sql` of the Studio address in a disposable PostgreSQL database. It creates `mina_demo.orders` and the `mina_demo.order_total` procedure.
2. In Studio **Samples**, open **PostgreSQL CRUD** or **PostgreSQL Procedure and Paging**. Set the JDBC URL, username, and password in the local environment. Use **Debug** to run the example Sub Task or run it by task ID in an exported Python archive.
3. CRUD upserts a demo row, updates it with a version guard, queries the JSONB field, and deletes that row. The other sample reads the first page and calls the procedure with an INOUT numeric argument.

PostgreSQL accepts libpq connection strings and JDBC-style PostgreSQL URLs. Configure **PostgreSQL TLS mode** and a trusted root certificate for verified TLS. A configured **Schema** becomes the search path. Use named `:parameter` bindings to avoid ambiguity with PostgreSQL's JSONB question-mark operator. Declare JSON or JSONB, ISO date/time, and decimal types for driver adaptation. To retain exact decimal digits from a mapped value, provide it as a string. Use JDBC Query with `SELECT` for PostgreSQL functions and Call Procedure for `CALL` operations. PostgreSQL statement timeout applies when configured on the activity.

## Loops sample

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
specific item, for example `${Parse-Orders.orders.order[1].id}`. `[*]` stands for
every item: `orders[*].id` and `orders.id` are the same. `sum`, `min`, `max` and
`avg` also accept values from nested lists, such as the price of every line of
every order: `sum(${Parse-Orders.orders.lines.price})`.

A quoted constant can span several lines. A backslash starts an escape such as
`\n` or `\t`; write `\\` for a backslash itself, as in `"C:\\temp"`.

Text can stand around fields without quotes or `concat`, as in
`Order ${Parse-Orders.orders.id} for ${input.customer}`. This works the same in
DataCompose and in the **Input** tab of every activity. A missing field gives empty
text, `true` and `false` stay as they are, and objects and lists are written as JSON.
It is text only: `${input.count} + 1` gives `5 + 1`. Use the math functions to
calculate. Conditions and loop sources do not accept such text.

These examples are subtasks so each can be tested independently. To deploy
one, call it from a Starter Task in your project. Use the engine-backed Python
archive for routing examples and sequential loops.

## Context and commands

Get Process Context exposes a correlation ID in Run and Debug. An incoming correlationId or correlation_id takes precedence. A called task inherits its caller's ID when the mapped request omits both fields. Each Debug listener event without an ID gets its own. Checkpoint with process state enabled snapshots the current output, variables and context in memory for the execution.

External Command accepts UTF-8 standard input or raw bytes. Output encoding applies to stdout, stderr and the output file. Specify a positive timeout in seconds (default 300), supply environment variables as an object or comma-separated NAME=value pairs, and provide a nonempty token for token splitting. Invalid settings are checked before the process starts. When the timeout expires or the job is stopped, the command and every process it started are stopped.
