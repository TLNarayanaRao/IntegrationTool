# Common Logging and Exception Handling library

The MINA version of the BusinessWorks shared module `petm-common-logging-exception.shared` 1.0.3. It gives every integration one transaction context and one format for log, audit and exception entries.

## Files

| File | Use |
|---|---|
| `common-logging-exception-1.2.0.mlib` | The library. Import it into Studio and add it to your projects. |
| `Common-Logging-Exception.mpkg` | The library's source project. Open it to change the library and publish a new version. |
| `Orders-With-Common-Logging.mpkg` | An example that uses the library. |

## Add it to a project

1. In the Studio ribbon, choose **Libraries → Import Integration Library**, then **Import .mlib file** and select `common-logging-exception-1.2.0.mlib`.
2. Enter the alias `common-logging` and select **Add to project**.
3. Add a **Call Sub Task** activity and choose one of the tasks below.

To change the library, open `Common-Logging-Exception.mpkg`, edit it and choose **Libraries → Create Integration Library** with a new version number.

Import the `.mlib` before you open `Orders-With-Common-Logging.mpkg`. The example refers to that exact release.

## Tasks

| Task | BusinessWorks process | Use |
|---|---|---|
| **SetTransactionContext** | `interface.context.SetTransactionContext` | Call once at the start of a flow. Call again to add headers or search keys. |
| **GetTransactionContext** | `interface.context.GetTransactionContext` | Returns the context. Creates one if none was set. |
| **LogEvent** | `interface.log.LogEvent` | A log entry, with an optional payload. |
| **AuditEvent** | `interface.log.AuditEvent` | Records a state such as `RECEIVED` or `DELIVERED`. |
| **ExceptionEvent** | `interface.log.ExceptionEvent` | One ERROR entry per exception. |
| LogEntry (private) | `internal.LogEntry` | Writes the line. The other tasks call it. |

The seven public XSD files and the 41 public module properties are included. Use a constant as `${properties.library.common-logging.CommonLogging.TransactionStates.Delivered}`.

## How it transforms data

Every transformation is a **DataCompose** activity, so you can open it and see or change each field mapping. There are no script steps.

| Task | DataCompose activity | What it maps |
|---|---|---|
| LogEvent, AuditEvent | `Build-Log-Entry` | Your input and the transaction context to the entry's `Fields`. |
| ExceptionEvent | `Collect-Exceptions` | `AppExceptions`, or the caught `fault`, to one list. |
| ExceptionEvent | `Build-Log-Entry` | One entry per exception, inside For-Each-Exception. |
| SetTransactionContext | `Collect-Search-Keys`, `Build-Context` | New values merged with the existing context. |
| GetTransactionContext | `Create-Context` | A new context when none was set. |
| LogEntry | `Prepare-Values` | Minimum level, masking and size limit. |
| LogEntry | `Merge-Custom-Keys` | Caller's keys, with clashes moved to `customFields`. |
| LogEntry | `Serialize-KeyValue-Pairs` | The final JSON line and its indexed fields. |
| All public tasks | `Build-Internal-Exception` | The entry written when logging itself fails. |

To log another standard field, add it to `Fields` in `Build-Log-Entry`, and to the field list in `Prepare-Values` and the LogEntry input. For one-off values, pass `KeyValuePair` or `businessKeys` instead; no library change is needed.

## Typical flow

`SetTransactionContext → AuditEvent (RECEIVED) → your steps → AuditEvent (DELIVERED)`

In the error path: `Catch → ExceptionEvent → AuditEvent (ERROR)`. Map the whole output of the Catch activity to `fault`.

### Business keys

Every task accepts the original `KeyValuePair` list. `businessKeys` is a simpler choice when you map by hand: map a value straight to `businessKeys.orderNumber`. Keys set on `SearchContext` in SetTransactionContext appear in every later entry of the job.

## Settings

Set these in **Properties**, per environment. Each name starts with `library.common-logging.common-logging.`

| Setting | Default | Meaning |
|---|---|---|
| `minimumLevel` | `DEBUG` | Entries below this level are skipped. Use `INFO` or `WARN` in production to reduce volume. |
| `maskedFields` | password, token, … | Keys whose values are written as `****`. Case, spaces, `-` and `_` are ignored. |
| `maxValueLength` | `32768` | Longer values are cut, and the entry says how much is missing. `0` means no limit. |
| `applicationName` | `auto` | The name in `service` and `loggerName`. `auto` uses the project name. |

## What was fixed compared with the original

| Original behaviour | Now |
|---|---|
| Elapsed time subtracted clock digits (`HHmmssSSS`), so it was wrong whenever a job crossed a minute, and negative after midnight. | Real milliseconds. |
| Only `"` was escaped, so a backslash or a tab produced invalid JSON. Line breaks were deleted, which joined stack trace lines. | Every line is valid JSON and keeps the full text. |
| The escaping needed a custom function (`petm:replaceAll`) that isn't in the project. | No external dependency. |
| A caller's key such as `message` was written twice in the same line. | The standard field stays, and the caller's value is kept under `customFields`. |
| SetTransactionContext without a transaction ID stored an empty one, and a new ID was then generated. | A missing ID uses the job's correlation ID, so entries match the job in the execution history. |
| Calling SetTransactionContext again could reset the start time and drop headers. | The start time is kept and headers are merged. |
| When logging itself failed, the entry left out the transaction context, and a second failure was silently ignored. | The entry has the job's correlation ID. A second failure writes a plain "Common logging could not write an entry" line. |
| ExceptionEvent ignored the error message, code and class in `ErrorReport`. | They are logged as `errorMessage`, `errorCode` and `errorClass`. |
| Source system and search keys appeared only in audit entries. | They appear in log and exception entries too. |
| Secrets were logged as they were, and payloads had no size limit. | Masked and limited, see Settings. |
| Callers couldn't tell whether an entry was written. | Each log task returns `logStatus`: `WRITTEN`, `SKIPPED` or `FAILED`. |

As in the original, a logging problem never fails the calling flow.

## Differences to know when you move dashboards

- `requestStartTime` is a full UTC timestamp instead of `HHmmssSSS`.
- `appSpace` holds the MINA environment and `appNode` holds the host name.
- Each line also contains `loggerName`: `_log.<application>`, `_audit.<application>` or `_exception.<application>`.
- Internal logging failures use `_exception.<application>`. The original used `<application>.exception`.
- Two constant names had typing mistakes and are corrected: `VersionNotSupported505` and `GatewayTimeout504`.
- Transaction IDs and the start time are never shortened by `maxValueLength`.
- A message or payload over 2 million characters is always shortened, and a key name over 128 characters ends in `...`.
- If logging itself fails, the fallback entry leaves out `KeyValuePair` and `businessKeys` values, because they may hold secrets.
- Values inside a payload aren't masked, because a payload is logged as one text. Don't log payloads that contain secrets.
