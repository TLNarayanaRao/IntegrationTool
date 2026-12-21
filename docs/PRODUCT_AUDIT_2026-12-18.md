# Product audit: 18 December 2026

A review of the whole of MINA: Studio (React/Electron), the Python runtime and connectors, the HTTP API, and the Administrator (Control Plane and Data Plane agents). Every finding was traced through the code. Findings marked **✔ verified** were also checked a second time. One reported finding turned out to be false and was removed (see the end).

## Remediation status (19 December 2026)

**Every finding below has been fixed**, except the three partial items listed under *Still open*. Each fix has unit tests. After the fixes, a second independent review of the changed code found 24 regressions or remaining gaps; those were fixed too, with tests (see *Second review*).

### Test results after the fixes

| Suite | Before | After |
|---|---|---|
| Backend unittest (`backend\.venv\Scripts\python.exe -m unittest discover -s backend\tests`, run from the repo root with `PYTHONPATH=backend;.`) | 1345 run; 59 errors, all environmental | **1534 run, all pass** (27 skipped, mostly live-broker tests) |
| Administrator unittest (`-s administrator\tests`, repo root on `PYTHONPATH`) | 61 / 61 | 91 / 91 |
| Linux setup tests (`-s scripts\tests`) | 18 / 18 | 22 / 22 |
| Frontend `node --test` | 357 / 357 | 359 / 359 |
| Control Plane desktop tests | 8 / 8 | 8 / 8 |
| `tsc -b`, `npm run build` (docs check, licences, Vite) | pass | pass |
| `eslint .` | 0 errors, 21 warnings | 0 errors, 6 deliberate warnings (pointer-drag effects and schema memos) |

**Live check:** the rebuilt Studio was started with `uvicorn` and checked in a browser:
- The CSP is applied, with no violations.
- A project revision stays the same between GET and PUT.
- A stale `If-Match` returns 409 `project_revision_conflict`.
- Re-importing an existing project returns 409 `project_exists`.
- Same-origin writes pass.
- The Create project dialog fits a 900×520 window with its buttons reachable.
- No server errors were logged.

### Still open (partial)

- **Kafka consumer reuse.** Each receive still creates a consumer. Group receives now wait for partition assignment (`assignmentTimeout`, default 10 s). Pooling consumers needs a separate redesign.
- **Conditions comparing a number with non-numeric text** (`5 > "text"`) still return false, because existing parity tests require it. A warning is now logged.
- **Not tested against live systems.** SAP, MySQL TLS, Pub/Sub lease extension and the Electron crash/close behaviour are covered by mock and unit tests only. No live SAP, MySQL or Pub/Sub server was available, and the packaged Electron app was not launched.

### Behaviour changes for release notes

- **Snowflake:** Update/Delete without parameter columns is refused unless *Allow all rows* is ticked. Bulk-load stage files are removed unless *Keep stage files* is ticked.
- **Kafka/Pub/Sub "Auto" acknowledge:**
  - The message that starts a job is now acknowledged only after the job succeeds; a failed job releases it for redelivery.
  - Receives inside a job body still acknowledge on receive.
  - Pub/Sub leases are extended while a job runs.
- **Numbers:**
  - Conditions compare numeric text numerically (`"200" = 200` is true).
  - Exact decimals are preserved end to end: integral numbers stay integers, and high-precision decimals keep every digit in JSON and XML output.
  - Unquoted mapping literals with leading zeros (`00012345`) stay text.
- **Parallel branches:** a fault in a branch is handled once, by the parent flow. Branch variable writes are merged after the join.
- **Studio API:**
  - It accepts only loopback host names. Set `MINA_ALLOWED_HOSTS` for other names, such as the container image.
  - Cross-site writes are refused.
  - Import asks before replacing a project and backs up the old one.
  - Saves detect conflicting edits.
- **Deployed property overrides:**
  - `MINA_PROP_<key>` always wins.
  - Plain variable names still work, except reserved OS names such as `PATH`, `HOME` and `USERNAME`.
  - Generated Kubernetes manifests inject properties only with the `MINA_PROP_` prefix.
- **Administrator:**
  - Data Plane agents use per-plane agent keys. Planes registered before this change keep working with a warning until a key is issued.
  - The Linux agent requires HTTPS unless explicitly allowed.
  - Package versions cannot be overwritten while deployed.
  - New team tokens expire after 90 days.
  - Delivery teams cannot add new localhost scopes.
  - Agents re-download packages once after the upgrade.
- **Electron:**
  - Links open in the system browser.
  - Files are written only to locations the user chose in a dialog during the session, so a remembered location prompts once after a restart.

### Second review

A fresh review of the changed code found these problems in the first round of fixes. All are fixed and tested.

**Runtime**
- Kafka loops re-read the same messages.
- A failed confirm settled the same message twice.
- Decimal values crashed Kafka, Pub/Sub, JMS, HTTP and file output and the Studio receiver.
- Pub/Sub messages had no lease extension.
- A failed confirmation marked an already-finished job as failed.
- MySQL REQUIRED/VERIFY modes could fall back to plaintext.
- An evicted SAP worker raised raw errors.
- Token-style secret keys were not protected.
- Nested decimals in templates were rendered as text.
- The Studio listener backoff never grew.

**Administrator**
- A transient Kubernetes error deleted healthy workloads.
- A profile edit restarted unrelated remote deployments.
- Linux restart wiped the agent key.
- The global lock was held during process start/stop and froze the API.
- Version revert only worked for local, healthy deployments.
- Teams with existing localhost scopes could not be edited.
- Agents registered before this change were locked out on upgrade.
- Setup accepted an `http://` URL that the agent then refused.
- Pod labels could collide.
- A rolling-update conflict killed the restored workers.

**Studio**
- An API contract update left a stale revision, so the next save conflicted.
- Import offered to replace a project it would then refuse.
- Errors showed as "[object Object]".
- The Kubernetes manifest copied properties into container variables such as `PATH`.
- The Kubernetes health probe was blocked by the new Host check.

## Activity-by-activity audit (19 December 2026)

All 150 activities and 15 group types were reviewed in seven families. Each activity was run with real sample data: real files and a temporary folder, a local SFTP server, local HTTP and WebSocket servers, a real subprocess and JDK, and SQLite for JDBC. Message brokers, AWS, SAP and Snowflake were replaced by the same fakes the existing tests use. Every field in the editor was compared with what the runtime does. **50 bugs were fixed. Each has a regression test in the seven `backend/tests/test_activity_audit_*.py` files, 88 tests in all.** After this round, the full backend suite ran 1622 tests and all passed (27 skipped). Administrator (91), Linux scripts, frontend (359), Control Plane (8), TypeScript, ESLint and the production build also passed.

**Control flow (7)**
- Number variables rejected exact decimals.
- A Catch All placed first hid more specific Catches.
- A new Catch with an exception type still caught every fault.
- A failing Sub Task reached the parent as a generic `RuntimeError` instead of its real fault. A missing Sub Task is now `TASK_NOT_FOUND`.
- Confirm never raised its documented fault types.
- External Command sent object standard input as Python text instead of JSON.
- Timer ignored "Time zone = UTC" for date/time schedules.

**Data and formats (9)**
- JSON parse rounded large decimals and failed on a byte-order mark.
- Flat file parse crashed on precise decimal fields.
- A byte-order mark became part of the first header.
- Flat JSON columns lost precision and crashed on render.
- Flat render rejected extra fields even when not in strict mode.
- Decimals were rounded or rejected in Script Transform, the mapper's `jsonParse`, replay, aggregate and watermarks.
- Join and Compare mishandled decimal keys and values.
- Python Invoke and Java Invoke never raised their documented faults, and ignored Source mode.
- `.xls` Excel cells came back as serial numbers and floats.
- Parse, render and script fault types now match the documentation.

**B2B and cloud (6, plus 3 follow-ups)**
- S3, SQS and CDC raised undeclared fault types.
- CDC Ack with no change ID crashed only after connecting to the database.
- Event-contract activities raised undeclared fault types.
- CloudEvent decode accepted infinite numbers and duplicate attributes.
- CloudEvents attributes broke spec limits: integers over 32 bits, empty `subject`.
- A failed asynchronous AS2 send stayed "awaiting MDN" forever.
- EDI format and acknowledgement type had no "automatic" choice in the editor.
- Follow-ups:
  - JSON Schema `multipleOf` crashed on exact decimals.
  - SQS Send crashed on byte payloads.
  - Every general-purpose activity's help page described External Command.

**Files and transfer (6)**
- A wildcard in a List or Poll path returned nothing.
- A folder that briefly disappeared made File Poller deliver every file again.
- Renaming only the letter case failed on Windows.
- A blank SFTP host-key setting switched off host-key verification.
- FTPS data transfers were refused by vsftpd and FileZilla, which require TLS session reuse.
- A missing destination folder gave an unclear error.

**HTTP, REST and SOAP (6)**
- CR/LF in repeated headers or `Last-Event-ID` gave the wrong fault type. Nothing was injected.
- SOAP 1.2 requests were sent as SOAP 1.1, and `SOAPAction` was not quoted.
- SOAP faults surfaced as plain HTTP 500 instead of `SOAP_FAULT`.
- Hosted SOAP replies were labelled `text/plain`.
- An encoded slash (`%2F`) in a URI parameter returned 404.
- SOAP replies in the Studio preview were broken.

**Messaging (9)**
- Kafka, Pub/Sub, JMS and EMS never raised their documented fault types.
- A bad Kafka JSON record gave the wrong fault.
- Kafka's String serializer sent Python text for bytes and booleans.
- RabbitMQ and Azure sent object bodies as Python text.
- Azure Dead Letter ignored its reason and description.
- A blank Pub/Sub ordering key broke every publish.
- One failed ordered Pub/Sub publish blocked that key until restart.
- Pub/Sub published `null` for empty data and crashed on `bytearray`.
- JMS sent and replied with binary bodies as Python text.

**Databases and SAP (4)**
- Invoke RFC/BAPI ignored its mapped import, changing and table parameters.
- Synchronous SAP calls ran as asynchronous tRFC, so Read Table returned no rows.
- Read Table sent WHERE clauses over 72 characters as one line, crashed on a blank delimiter, and shifted columns when a value contained the delimiter.
- Snowflake Query bound a mapped parameter object incorrectly, and a literal `%` broke binding.

**Behaviour changes from this round**
- **Fault types.** Many activities now raise their documented fault types instead of Python class names, for example `KafkaConsumerException`, `SOAP_FAULT`, `ActivityError`, `VALIDATION` and `PYTHON_INVOCATION`. The original class name is kept in the fault's `cause`. A retry rule or Catch that matched a Python class name such as `TimeoutError` for these activities must use the documented type.
- **Catch.**
  - Specific Catches are tried before Catch All.
  - An unset Catch All with a type filter catches only that type.
  - New Catch activities start with Catch All on.
- **SFTP.** An activity whose "Verify host key" is unset now follows the shared connection's setting.
- **Synchronous SAP calls and bgRFC.** Synchronous SAP calls no longer use the tRFC default meant for IDoc posting. Invoke set to bgRFC now runs as synchronous RFC.

**Left as found (needs a product decision or a live system)**
- **Kafka receive "commit after the job succeeds".** New Kafka receive starters default `enableAutoCommit` to on, so the deferred commit does not apply to them. Changing the default affects offset commits for Gets inside the job.
- **Timer cron in "Machine local time"** still runs in UTC. Changing it would move existing schedules.
- **File, FTP and SFTP activities** still report Python class names instead of their documented fault types (`FILE_NOT_FOUND`, `TRANSFER`, …).
- **File Poller** has no stable-size check and no move-after-processing.
- **SFTP "Verify host key" checkbox** cannot show "inherit from connection".
- **HTTP and listener JSON bodies** are still parsed as floats.
- **Unverified against live systems:**
  - IDoc renderer HLEVEL numbering.
  - Snowflake bulk-load column order and NULL keys in update/delete.
  - JDBC fields with no runtime effect (`useNil`, `ServerTimeZone`).
  - Bad numbers in group settings give `ValueError` instead of `GROUP_VALIDATION`.

## AI Build and AI Catch regression (19 December 2026)

Before any change, the AI regression passed: 152 backend tests and 19 frontend tests. Three reviewers then exercised AI Build end to end through `/api/ai/generate`, using the offline local-blueprint provider and a mocked OpenAI transport:
- **Requirements:** Kafka→JDBC, REST→SAP IDoc, File→SFTP, Scheduler→HTTP, workbook-driven mappings, and empty, garbage, huge, Unicode and credential-bearing requirements.
- **Workbooks and assets:** real workbooks and hostile assets.
- **AI Catch:** the generated handlers, run against faults injected into the real runtime.

**AI Build pipeline (6 fixed)**
- **Trailing full stop:** a declared value kept the sentence's full stop, for example `…00:00:00.`. The scheduler then rejected it.
- **File Write path:** File Write inherited the source file path, so it failed, or would overwrite the input when overwrite was on.
- **Inline credentials:** credentials in a URL, `api key:` or `password=` were copied into the generated project and the model request. They are now refused with 422, before the provider is called.
- **Provider failures:** a non-JSON, array, deeply nested or 30 MB provider response gave 422 or 500. It now gives 502, and provider responses are capped at 8 MiB.
- **Model-supplied fields:** the model could supply `verification`, `deliveryChecks` and `planningDecisions` itself. Only `summary` and `project` are now accepted from the model.
- **Malformed `current_task`:** the error blamed the AI design instead of the request.

**AI Build design assets and inference (10 fixed)**
- **Workbooks:**
  - A hidden first sheet became the default mapping sheet.
  - Formatted blank rows counted towards the 5,000 mapping, 250 rule and 5,000 lookup limits. The same applied to lookup-table uploads.
  - Non-UTF-8 parts (EBCDIC, UTF-7, UTF-32) could bypass the DTD check and crashed with a 500.
  - Malformed sheet XML crashed instead of returning a validation error.
- **Upload names:** an upload name pointing outside the project failed the whole request instead of that one file.
- **Exact values:**
  - Decimal digits were rounded in formula literals, calculations, inferred rules and inferred contracts.
  - Leading-zero codes such as `007` became the number 7.
  - Date columns produced timestamps.
- **Recursive task calls:** a task calling itself aborted contract inference.

**AI Catch (Build Catch) and AI user interface (9 fixed)**
- **Offered fault names:** Build Catch offered names the runtime never raises, so the generated Catches never fired. Examples are `FILE_NOT_FOUND` (the runtime raises `FileNotFoundError`), `TimeoutError` on Kafka (wrapped as `KafkaProducerException`), numbered Snowflake types, `CONNECTIVITY` and `SAP_*`. It now offers a runtime fault catalog checked against the real runtime.
- **RUNTIME choice:** "RUNTIME" created a Catch for a type that never exists. It is now a Catch All, placed last, that keeps the original fault type.
- **Sub Task, spawn and library calls:** these did not follow real fault propagation. Library calls raise `LibraryTaskException`, and faults in spawned children never reach the caller.
- **Duplicates and reuse:** handler detection missed Catches with Catch All left unset and counted group-level Catches. Deleting only a generated Throw and re-running created an unreachable duplicate. Planning is now one undoable change that reuses orphaned handlers.
- **Library and closed tasks:** Build Catch reported success on a library task or a closed task even though nothing changed.
- **Route prediction:** `ai_resilience` predicted handler routes in canvas order and reset Sub Task faults to `RuntimeError`.
- **Error messages:**
  - AI Build/Flow 422 responses showed a generic message.
  - A non-JSON 502 raised a script error.
  - Oversized flows were sent anyway; their size is now checked before sending.
- **Dialog controls:** generation had no Stop button. The Build Catch dialog ignored Escape.

**Retries generated by AI Build (2 fixed in this pass)**
- **Retry matching:** Kafka, Pub/Sub, JMS and EMS errors are now wrapped in their documented fault types. A retry rule written with the original Python class name, such as `TimeoutError`, silently stopped matching them. Retry matching now also checks the fault's original cause.
- **Retry fault names:** "Retry … only on timeouts / connection errors" produced `TimeoutError` / `ConnectionError` for every publisher, but HTTP faults are `HTTP_TIMEOUT` / `HTTP_CONNECTIVITY`. Each publisher now gets the names its own faults carry.

**Performance**

| Measurement | Before | After |
|---|---|---|
| AI Build preview (`build_design`) | ≈76 ms | ≈36 ms |
| `test_ai_build_stages` (43 tests) | 47 s | 33 s |
| `test_ai_advanced` (11 tests) | 35 s | 22 s |
| Mapper assistant `plan`, 4,000 fields / 3,000 mappings | 1.3–1.5 s | 0.09 s |
| Rule field checks, 250 rules on 4,000 fields | 11.1 s | 0.8 s |
| Asset preparation, 4,000-row workbook | 50.5 s | 13.4 s |
| Build Catch dialog render, 5,000-activity project | 255 ms | 2.4 ms |

Causes of the improvements:
- **Fault stack traces:** these are now built without Python 3.14 caret markers. The caret rendering scanned the bytecode of large runtime functions and re-parsed their source for every fault. The text is otherwise identical.
- **Engine export:** the relative-import scan, lazy-import rewrite and syntax check are now cached by source text, so exported archives are byte-identical. The mapper assistant, rule checks and workbook field resolution no longer re-scan everything for each row.
- **Large previews:** AI Build previews now serialize their JSON only when opened.

**Results after these fixes**

| Suite | Result |
|---|---|
| Full backend suite | 1670 tests, all pass (27 skipped); 758 s, down from 1269 s in the previous full run |
| Frontend | 367 / 367 |
| Control Plane | 8 / 8 |
| Administrator | pass |
| Linux scripts | 22 / 22 |
| TypeScript, ESLint (0 errors), docs check, production build | pass |

**Not changed (needs a decision or is outside AI)**
- **XSD compile time (denial-of-service risk):** an XSD with thousands of optional elements (`minOccurs="0"`) takes minutes to compile in libxml2: 1,000 optional elements take 2.4 s, 3,000 take 71 s. The file is only about 200 KB, well under the 2 MiB upload limit. A hard cap would also reject real enterprise schemas such as large SAP IDoc XSDs, so the right limit is a product decision.
- **OpenAPI uploads:** an OpenAPI `.json` uploaded as a design asset is treated as a sample payload.
- **Schema check cost:** `jsonschema` schema checking is the largest remaining cost in asset preparation.
- **Mapper numeric literals:** the mapper runtime evaluates numeric expression literals as floats. AI Build now keeps the exact text, but evaluation still rounds.
- **Activity Errors lists:** the per-activity Errors lists in the editor and documentation still name some types the runtime does not raise, such as File `FILE_NOT_FOUND` and SAP `SAP_*`. Build Catch now uses the runtime catalog, but either the runtime or the documentation should be aligned.
- **Prose rules:** sentences such as "Reject orders over 1000" or "When an error occurs, reject the message" are not inferred as rules.
- **Generated SQL identifiers:** these are not quoted, so a reserved word such as `order` produces invalid SQL.

## Autonomous AI developer, mapper and SAP (19 December 2026)

### AI Build as an autonomous integration developer
**Endpoints** (in-memory jobs: at most 2 running, 16 finished kept for 15 minutes):
- `POST /api/ai/develop` starts a job and returns its id (202, or 429 when two jobs are already running).
- `GET /api/ai/develop/{id}` returns the job's progress.
- `POST /api/ai/develop/{id}/cancel` stops it.

**In the Studio:** the AI Build dialog has an **Autonomous developer** mode for a new project, and **Improve this project** for an existing one.

**Plan.** The requirement becomes flows, connections, contracts and a test strategy, together with stated assumptions and open questions. Only blocking ambiguity, or credentials pasted into the prompt, stops the run.

**Build.** It reuses `build_design` and the existing AI Build stages.

**Verify.** Each failure is reported with its task, activity, field, fault, and expected versus actual values. The checks are:
- the project model;
- activity setup checks;
- `${…}` references;
- catch and retry fault names against the runtime fault catalog;
- credentials and missing error handlers;
- every MYPYUnit suite in Run and Debug, with mocks;
- an offline smoke run of each task.

**Repair.**
- Deterministic repairs come first:
  - required fields filled from the requirement;
  - the mapper's source bound;
  - wrong names and references corrected by closest match;
  - fault names aligned with the runtime;
  - missing connections and error handlers added;
  - secrets removed.
- Then, only when `OPENAI_API_KEY` is set, up to 2 model repair rounds on a redacted copy of the design.
- The loop stops when all checks pass, when a round makes no progress, or when it runs out of iterations (default 5) or time (default 90 s). It never tries the same repair twice.

**Improve mode.** It runs the project's existing test suites before and after the change and reports any regression, which blocks the `verified` status. It also produces a change summary.

**Deliver.**
- The result is a draft only: it never deploys, never stores credentials, and switches a `production` environment to `dev`.
- The report covers plan, assumptions, iterations, tests, regressions and remaining issues, with status `verified`, `partially verified` or `needs input`.
- Apply goes through the normal draft path and its revision checks.

**Proven.** 16 backend tests and 7 frontend tests cover:
- a clean requirement verified in one iteration;
- injected defects repaired;
- stopping when no progress is made;
- regression detection;
- cancel;
- job limits;
- malformed model replies;
- credential safety.

Live: Kafka → Pub/Sub with retries was verified in about 1 s, with 48/48 generated tests passing in Run and Debug.

### Mapper (11 bugs fixed, 31 functions added, 3 editor features)
**Bugs fixed**
- **Long numeric literals:** these were rounded, for example `multiply(x, 1.123456789012345678901)`. Arithmetic is now exact Decimal when either operand is a Decimal. Plain float results are unchanged.
- **Leading zeros:** an unquoted `007` became 7.
- **Number targets:**
  - `"100"` became `100.0`.
  - Decimal sources became floats.
  - An integer target silently truncated `12.5`; it now raises an error.
- **Exact sums and averages:** `average([0.1,0.2,0.3])` gave `0.1999…`.
- **Text output:** booleans and objects were rendered as Python text (`True`, `{'a': 1}`).
- **`count(null)`** returned 1.
- **Error messages:** raw Python errors from `hash`, `padLeft`, `sort` and date parsing were replaced with clear messages.
- **Date patterns:** `formatDate` ignored `MMM`, `yy`, `SSS`, `a`, `EEE` and `XXX`.
- **XSLT errors:** unsupported functions in generated XSLT gave a misleading "invalid XML field path" error.
- **Large outputs:** copying them was twice as slow as needed.
- **Decimal helpers:** `roundHalfToEven` and `decimalAdd` lost exactness.

**New functions** (Studio and exported engines; not translated to generated XSLT, which now says so by name):
- **String:** `regexExtract`, `regexExtractAll`, `titleCase`, `camelCase`, `snakeCase`, `kebabCase`, `splitTrim`, `stripAccents`, `truncate`.
- **Date and time:**
  - `convertTimeZone` (IANA zones and daylight saving), `toEpoch`, `fromEpoch`, `addBusinessDays`, `businessDaysBetween` (with holidays), `isoWeek`, `dayOfWeek`, `lastDayOfMonth`, `isDate`.
  - Pattern and time-zone support in `parseDate`, `formatDate` and `formatDateTime`.
- **Number:** `roundDecimal` (HALF_UP, HALF_EVEN, HALF_DOWN, UP, DOWN, CEILING, FLOOR), `formatNumber` (patterns and about 30 locales), and `parseNumber` (locale-aware, exact, with a default).
- **Conditional:** `switchCase` (lazy), `nullIf`, `isBlank`.
- **Collections:** `orderBy` (multiple keys, stable), `zip`, `minBy`, `maxBy`, `averageBy`, `countBy`.
- **Encoding:** `hmac`.

**Editor features**
- **Try it:** evaluate any function from its help dialog.
- **XSLT support:** the help dialog shows whether a function works in generated XSLT.
- **Coverage banner:** Mapper Studio shows how many required target fields are unmapped.

### SAP activities
**Fault model.** Each SAP fault has its own type: `SAP_CONFIGURATION`, `SAP_CONNECTION`, `SAP_LOGON`, `SAP_COMMUNICATION`, `SAP_TIMEOUT`, `SAP_ABAP_EXCEPTION` (ABAP key as code), `SAP_RFC_ERROR`, `SAP_BAPI_RETURN`, `SAP_SESSION`, `SAP_LISTENER`, `SAP_IDOC_PARSE` and `SAP_IDOC_RENDER`. JCo exception groups map to these in both the bridge and Python. The editor Errors lists, the Build Catch catalog and the documentation all use these names.

**New options and changed behaviour**
- **BAPI return errors:** new opt-in `failOnBapiReturnError` raises `SAP_BAPI_RETURN` for RETURN rows of type E or A, and rolls back instead of committing.
- **Timeout:** the editor's `timeout` (ms) is now honoured.
- **bgRFC:** removed from the editor because it was never implemented. A saved bgRFC now fails clearly instead of silently running as synchronous RFC.
- **IDoc hierarchy levels:** IDoc HLEVEL follows EDI_DD40, where the control record is level 01 and top-level segments are 02. Parse then render now keeps the original levels.

**Bugs fixed**
- **Auto commit:** an Auto-commit BAPI ran its commit in a different pooled SAP session, so the update was lost.
- **RFC output values:**
  - Nested tables came back as one row.
  - Dates and times came back as Java text.
  - Decimals could print as `1E+3`.
- **RFC listener:** CHANGING parameters were dropped, and duplicate or late replies were not detected.
- **Incoming tRFC:** a retry arriving while the first attempt was still running was treated as already done.
- **Dynamic Connection:**
  - It failed right after a close.
  - Session limits were checked only after starting a JVM.
  - The SAP password file stayed on disk for the worker's lifetime.
- **IDoc parsing and posting:**
  - Status records were parsed as data.
  - UTF-8 IDocs were sliced by bytes.
  - `validateIdocType: "false"` was ignored.
  - A blank DIRECT/TABNAM on posting was not filled in.
- **Acknowledgement and confirmation:** these flattened the whole payload into RFC imports.
- **Read Table:**
  - Multi-character delimiters are now rejected.
  - New `readTableFunction` option (`BBP_RFC_READ_TABLE` and validated customer copies).
  - New opt-in `convertTypes` for dates, times and numbers; NUMC keeps leading zeros.
  - `DATA_BUFFER_EXCEEDED` now gives a hint.

**Behaviour change for existing projects.** A Catch set to `RuntimeError` no longer catches SAP faults; switch it to the matching `SAP_*` type. Retry rules still match `RuntimeError`, because retry matching also checks the original cause.

**Not verified against a live SAP system.** This applies to the in-flight TID check, code-page handling, and real `BBP_RFC_READ_TABLE` / `DATA_BUFFER_EXCEEDED` behaviour.

### Results after this round

| Suite | Result |
|---|---|
| Full backend | 1746 tests, all pass (27 skipped) |
| Frontend | 380 / 380 |
| Control Plane | 8 / 8 |
| Administrator | pass |
| Linux scripts | 22 / 22 |
| TypeScript, ESLint (0 errors), docs, production build | pass |
| Java bridge rebuild | pass |

## New activities and developer tools (19 December 2026)

MINA now has 173 activities, up from 150. Each new one is wired into:
- the runtime and the editor;
- the palette and icons;
- the generated help;
- AI Build and the autonomous developer;
- Build Catch's runtime fault catalog;
- exported Python engines, which link each new module only when a flow uses it.

Each one has tests that run it for real against local test servers, mocks or real files. No external system is contacted.

### Connectivity (new "Email and Directory" pack, plus HTTP and Data entries)
| Activity | What it does | Faults |
|---|---|---|
| Email Send (`email_send`) | SMTP over STARTTLS or SMTPS (TLS verified by default). To, Cc and Bcc (Bcc never appears in headers), text and HTML bodies, attachments, custom headers. Line breaks in addresses, subject and headers are rejected. Reports accepted and rejected recipients. | VALIDATION, EMAIL_AUTHENTICATION, EMAIL_SEND |
| Email Receive (`email_receive`) | IMAP over TLS: search by unseen, sender, subject and date, with a message limit. After reading it marks messages seen (default), moves them, deletes them, or leaves them untouched (mailbox opened read-only). | VALIDATION, EMAIL_AUTHENTICATION, EMAIL_RECEIVE |
| Email Parse (`email_parse`) | Raw .eml text or Base64 to headers, text, HTML and attachments. No network. | VALIDATION |
| GraphQL Invoke (`graphql_invoke`) | Queries and mutations sent through MINA's existing HTTP transport, so authentication, OAuth, TLS, proxy, retries and redirects all apply. GraphQL errors raise `GRAPHQL_ERROR` unless partial data is allowed. | GRAPHQL_ERROR, HTTP_* |
| LDAP Search / Modify (`ldap_search`, `ldap_modify`) | Active Directory and LDAP over LDAPS or StartTLS (plain text refused). Values in a filter are escaped. Paged search; add, modify and delete. | LDAP_AUTHENTICATION, LDAP_ERROR, VALIDATION |
| Write Excel Workbook (`excel/write`) | Writes typed .xlsx sheets that read back with Excel Read. Formula injection is blocked: text starting with = + - @ is stored as text. Numbers with more than 15 digits are stored as text so no digits are lost. | EXCEL_WRITE |

There are new shared connections for SMTP, IMAP and LDAP, each with a connection test.

### Security and data quality (new "Security and Data Quality" pack)
**Keys and secrets.** Keys must be bound to protected environment properties. Inline keys, or keys mapped from Input, are rejected at design time and at run time. Keys, plaintext and salts never appear in outputs, logs or fault text.

| Activity | What it does | Faults |
|---|---|---|
| Sign JWT / Verify JWT | HS, RS, PS, ES and EdDSA algorithms. Verify requires a list of allowed algorithms. `none`, and lists that mix HS with public-key algorithms, are rejected, which blocks algorithm-confusion attacks. Keys come from a static key or an HTTPS JWKS URL with kid rotation. | JWT_INVALID, JWT_EXPIRED, JWT_SIGNATURE, JWT_KEY_UNAVAILABLE, SECURITY_CONFIGURATION |
| Encrypt / Decrypt Payload | AES-256-GCM, optionally with an RSA-OAEP envelope for public-key recipients. The envelope header is bound into the integrity check. A wrong key or tampering fails without ever returning partial plaintext. | DECRYPTION_FAILED |
| Sign Payload / Verify Payload Signature | Detached HMAC, RSA-PSS, ECDSA or Ed25519 signatures over canonical bytes, with exact decimals. HMAC is compared in constant time. | SIGNATURE_INVALID |
| Mask Sensitive Data | Targets JSON paths with wildcards and/or detectors: email, phone, Luhn-checked card numbers, checksum-checked IBANs, SSN and IP. Can mask, redact, remove, hash with a salt, or tokenize. The input is never modified, and the report contains counts only. | DATA_MASK_CONFIGURATION |
| Validate Document | JSON Schema or XSD, either from a project schema or inline, plus business rules (required, pattern, range, allowed values, cross-field comparison). Collects every error with its path. `fail` mode raises `VALIDATION`; `report` mode passes the payload through. | VALIDATION, VALIDATION_CONFIGURATION |

### Integration patterns (new "Integration Patterns" pack)
| Activity | What it does | Faults |
|---|---|---|
| Cache Get / Put / Delete | Key/value cache with expiry, scoped to the application and environment. The default store is a bounded in-process cache; Redis is optional. Values keep exact decimals. | CACHE_CONFIGURATION, CACHE_VALUE_TOO_LARGE, CACHE_UNAVAILABLE |
| Rate Limit | Token bucket shared by every job of the application. `wait` serves jobs in arrival order and can be cancelled. `reject` raises `RATE_LIMITED` with retry-after details. Redis uses an atomic Lua script. | RATE_LIMITED, RATE_LIMIT_CONFIGURATION, RATE_LIMIT_UNAVAILABLE |
| Claim Check Store / Retrieve / Delete | Parks a large payload in a local folder (atomic writes, no path traversal), S3 or the cache, and returns a small ticket. Retrieve checks the SHA-256 checksum, size and expiry. | CLAIM_CHECK_NOT_FOUND, CLAIM_CHECK_INTEGRITY, CLAIM_CHECK_INVALID_TICKET, CLAIM_CHECK_STORE |
| Resequence | Releases messages in sequence order for each correlation key, with a bounded buffer and gap timeouts. State is held in SQLite. | RESEQUENCE_BUFFER_FULL, RESEQUENCE_CONFIGURATION, RESEQUENCE_STORE |

### Developer Toolkit (Tools → Developer Toolkit)
- **JWT decoder:** decodes only and never sends the token anywhere.
- **Encoders and decoders:** Base64, Base64URL, hex, URL and HTML.
- **Hash and HMAC calculator.**
- **Timestamp converter:** epoch ↔ ISO across time zones.
- **Cron explainer:** uses the runtime's own rules, and the next run times come from the server's schedule preview.
- **JSON ↔ XML ↔ YAML converter.**
- **JSON Schema generator:** builds a schema from a sample.
- **Regex tester.**
- **Payload diff.**

All processing is local. The dialog fits 900×520, and 420×520 with large fonts.

### Studio bundle
The new editor definitions pushed the activity-editor chunk to 475.8 kB, over its 450 kB budget. Two pieces of the editor now load only when opened: the activity Documentation tab (with its reference text) and the DataCompose Map & Test tab. The chunk is now 446.9 kB.

### Limitations
- **OpenPGP** is not included; no library is installed.
- **Email Receive** is an in-flow poll, not a listener, and supports username and password only (no OAuth mail login).
- **JWKS** supports RSA and EC keys only.
- **Business rules** in Validate Document apply to JSON documents only.
- **Redis** paths for Cache and Rate Limit are tested against fakes, because no Redis server was available.
- **Resequence** supports SQLite state only.
- **Claim expiry:** S3 and folder claims expire only when someone reads them, so S3 buckets need a lifecycle rule.

### Results after this round
| Suite | Result |
|---|---|
| Full backend | 1823 tests, all pass (27 skipped) |
| Frontend | 393 / 393, including the bundle budget |
| Control Plane | 8 / 8 |
| Administrator | pass |
| Linux scripts | 22 / 22 |
| TypeScript, ESLint (0 errors), docs (173 activities), production build | pass |
| Live Studio | Mask → Cache Put/Get → Rate Limit → Excel Write ran end to end; the lazily loaded Documentation tab works at 900×520 |

## Integration flows, AI Build language and DataCompose (19 December 2026)

### Activities tested as end-to-end integrations
29 flow tests run realistic chains through the real runtime, and the main ones also through the exported engine. They are in `test_integration_flows_messaging.py`, `test_integration_flows_control.py` and `test_integration_flows_http_data.py`. The flows:
- an order API (listener → validate → map → JDBC transaction → 201/400/500, with 20 concurrent requests);
- Kafka routing with a dead-letter queue and commit only after success;
- Pub/Sub acknowledgement and redelivery;
- JMS request/reply;
- a claim check across a queue;
- the resequencer into ordered writes;
- three-level Call Task fault chains;
- transaction groups around Call Task;
- faults in loops and parallel branches;
- timer → watermark → JDBC delta → REST with retries;
- JWT → mask → log with no personal data in the logs;
- cache and rate limit under 50 concurrent jobs;
- CSV poll → Excel → email → archive;
- GraphQL → LDAP enrichment → JDBC;
- stopping a job mid-transaction;
- a 1,000-job soak with no leaks.

**Bugs found only by combining activities (all fixed, each with a test):**
1. **Lost messages in the test-mode broker:** Kafka and Pub/Sub messages vanished when their job failed. They are now settled only by the job's outcome.
2. **Rounded decimals in message and HTTP bodies:** Kafka JSON, JMS bodies (4 places), HTTP listener and REST client JSON, and GraphQL text responses all rounded exact decimals. All now keep the exact value.
3. **Call Task outside the transaction:** inside a transaction group, a Call Task's database writes ignored the group's transaction. They committed separately, and on SQLite they locked the database. Fixed in Run, the exported engine and Debug.
4. **Deadlock under load:** concurrent transaction groups deadlocked once 20 requests filled every shared worker thread. Each transaction now has its own dedicated thread.
5. **File poller dropped failed files:** a file whose job failed was never picked up again. It is now redelivered; set `redeliverFailedFiles: false` to turn this off.

### DataCompose (mapping and transformation)
**18 bugs fixed, each with a test.**

Exact numbers:
- Arithmetic drifted in binary float (`add(0.1, 0.2)`, `19.99 × 3`, mod).
- `round(2.675, 2)` gave 2.67.
- Number literals lost precision.
- `007` became 7.
- Saved test cases rounded their expected values.
- Integer conversion rejected `"12.0"`.

Loops, streaming and schemas:
- Loops over paths that cross arrays returned `[]`.
- Streaming lost exact decimals and wrote nested CSV values as Python text.
- XSD choice and optional members were marked required.
- Repeating groups did not mark their members as repeating.

Paths and references:
- Functions raised raw Python errors; they now raise clear mapping errors.
- A missing `${...}` reference silently became `''`. It is now null, and `nullPolicy` applies.
- `[-1]` indexes now work.
- `[0]` and paths across arrays now behave consistently.
- The editor rejected valid Unicode, `#text` and namespaced paths.

**Parity.** Map & Test, input mappings, Run, Debug and the exported engine give identical output on a shared case set. Plain mapping rules and the generated XSLT produce the same XML. User values cannot become XSLT code, and DTD, XXE and file-access functions are blocked.

**Performance.** 10k orders take 1.75 s (was 2.1 s); 50k take 8.5 s (was 10.7 s). Growth is linear, and a guard test enforces it.

**Behaviour change.** A missing reference in an input mapping is now null instead of `''`.

### AI Build: plain-English understanding
**How it works.** A new deterministic language layer (`ai_language.py`) handles:
- typo correction ("postgress", "kafak");
- vendor and synonym lexicons, with REST fallback for vendors that have no native connector;
- clause segmentation and source/destination roles;
- conditions and negations;
- worded schedules converted to cron ("every weekday at 7am" → `0 7 * * 1-5`);
- field-mapping phrases;
- clarifying questions for ambiguous requests.

**Accuracy, measured on a 140-requirement tuned set and a 45-requirement held-out set never used for tuning:**

| | Before (held-out) | After (held-out) |
|---|---|---|
| Sources / destinations | 11% / 7% | 82% / 80% |
| Trigger / schedule | 16% / 0% | 96% / 100% |
| Rules / conditions | 82% / 80% | 91% / 89% |
| Mappings | 93% | 98% |
| Ambiguity → questions | 9% | 84% |

The tuned set scores 100% on every dimension. Every unambiguous tuned requirement builds a project whose generated tests all pass.

**New features:**
- **Explain my understanding:** an editable interpretation; the build uses your corrections.
- **Clarifying questions** with suggested answers.
- **Refine an existing draft** with follow-ups such as "change the schedule to hourly" or "add a filter for country = US".
- **Requirement examples gallery** with 12 patterns.
- **Generated sample data and test cases** from the stated rules.

A model key, when set, only fills gaps in the local reading.

**Fixes during the live check:** "skip anything where …" was not read as a filter, and "uppercase the customer name" dropped the word "name". Both are now handled, each with a test.

**Limits:**
- Held-out source and destination detection is about 81%, below the 95% target.
- A request describing several flows builds only the first flow.
- Joins and field names with spaces are left for Studio.

### Results after this round
| Suite | Result |
|---|---|
| Full backend | 1940 tests, all pass (27 skipped) |
| Frontend | 403 / 403, including the bundle budget |
| Control Plane | 8 / 8 |
| Administrator | pass |
| Linux scripts | 22 / 22 |
| TypeScript, ESLint (0 errors), docs, production build | pass |

The first full run failed 176 times across four job-isolation tests. All of them came from the change that a missing reference is now null instead of `''`; isolation itself held in every case. I updated those expectations and re-ran the full suite.

## Run, Debug, exported engine and Control Plane (20 December 2026)

### Run vs Debug vs exported Python engine
`test_execution_parity_matrix.py` runs each project through:
- Run;
- Debug in four ways: continue, step into every step (including Call Tasks), step over, and a breakpoint on every activity with pause-on-error;
- the exported engine under `python -E`.

It compares, for each path:
- status and output;
- activity outputs;
- which sub-tasks ran;
- failures and the escaped fault;
- files and database rows.

The corpus is every sample project, one flow per activity family and group type, timer listeners, Debug variable editing, and partial stepping.

**Mismatches fixed:**
- **Run context:** Debug context had no `runId`.
- **Debug task cache:** Debug's cached task index went stale after tasks were edited.
- **Empty fault messages:** faults whose library raised an empty message showed `""`. They now show the first message along the cause chain, or the class name.
- **Setup failures:** a setup failure in Run left no task error.
- **Export refusals:** the export refused 5 group types (`parallel_for_each`, `pick_first`, `first_successful`, `scatter_gather`, `async`) and gave an opaque error for unsupported activities. It now names the task and the activity.
- **Missing requirement:** HTTP engines lacked the `h11` requirement.
- **`run.py --check --input`** failed with an argument error.
- **Windows overrides:** `MINA_PROP_*` overrides did not match on Windows, which upper-cases environment variable names.
- **Archives:** deployment archives were not reproducible because of their timestamps.
- **Debug output shape:** a Debug job that ends with a non-object value now publishes it as `{"result": value}`, the same as Run. Three tests that expected the old Debug shape were updated (`test_flow_throughput`, `test_ai_build_assets`, `test_password_properties`).

**Verification:**

| Suite | Result |
|---|---|
| Full backend | 1,981 tests (27 skipped). The first run had 3 failures, all from the shape change above; the three modules were rerun after the update: 39 OK |
| Administrator | 198 OK |
| Administrator console | 39/39 |
| Scripts | 26 OK |
| Frontend | 403/403 |
| Control Plane desktop | 8/8 |

Type check, lint (0 errors) and the production build also pass.

**New:** graceful shutdown in the exported engine.
- SIGTERM, SIGINT or Ctrl+Break stops intake.
- Running jobs get `MINA_SHUTDOWN_GRACE_SECONDS` (default 30) to finish; anything still running after that is cancelled.
- HTTP requests during shutdown get 503 with `Retry-After`.

**Performance:**
- Debug time grows linearly with iterations.
- Retained Debug memory levels off at about 10 MB for a 12,000-iteration loop.
- Logs and trace stay within their limits.

**Fixed in the final review (20 December):** `run_deployment.py`, the Studio-format worker that the Control Plane runs, now drains running jobs on SIGTERM / Ctrl+Break like the exported engine, and the Control Plane and both agents ask workers to drain before force-killing them.

### Control Plane audit (39 fixes)
**Security:**
- **Route authorisation:** production routes were skipped by the route-authorisation test, because FastAPI wraps included routers. Every route is now swept: no route works without a credential, viewers cannot change anything, and no route leaks another team's ids.
- **Tenant leak:** maintenance windows showed every team other teams' deployment ids.
- **Login throttling:** 30 different wrong keys from one address within 5 minutes now block that address.
- **Health endpoint:** `/api/health` showed inventory counts to anonymous callers.
- **Webhook DNS rebinding** is blocked, as are IPv4-mapped and NAT64 addresses; the SMTP host is checked too.
- **Alert rules:** legacy alert rules grew without limit.
- **Backup restore:** two deployment-backup cases could not be restored.

**Lifecycle:**
- **Application identity:** packages without an `applicationId` could replace any other application.
- **Unsafe rollback:** rolling back an old rollout could overwrite later deployments, or run while another rollout was still active.
- **Drift reconcile** started deployments that had been stopped.

**Audit and backup:**
- **Ledger tampering:** truncating or deleting the audit ledger is now detected through a signed head marker.
- **Restore mixing state:** restore left newer state files in place, mixing old and new state.

**Observability math:**
- Activity statistics and SLO job counts were capped at 200k rows, which biased the results. They are now exact.
- The SLO error budget used the wrong window.

**Performance**, measured with 3,000 deployments:

| Endpoint | Before | After |
|---|---|---|
| Packages | 74 ms | 14 ms |
| Overview | 109 ms | 52 ms |
| Tracking search | 106 ms | 32 ms |
| Agent poll | 209 ms | 99 ms |

Alert evaluation now loads inventories once per pass instead of once per rule.

**Agents and console:**
- 9 agent fixes. One bad deployment no longer stops all workers. Crashed workers restart while the Control Plane is down. Plain HTTP to remote hosts is refused.
- 5 web-console fixes.

**Test isolation:** the tests were writing a duplicate alert rule into the real `administrator/data/alerts.json` on every run. That is fixed; the 89 rules already written have not been deleted.

**Still open** (three earlier items were closed in the final review, below):
- `GET /api/deployments` takes about 200 ms at 3,000 deployments.
- A FAILED state reported by an agent becomes the desired state (product decision).

### New Control Plane features: Production → Runtime operations
- **Failed jobs, replay and dead letters:**
  - failed jobs are captured with their fault and their input, encrypted at rest;
  - replay one job (optionally with an edited payload) or up to 100 at once;
  - resolve or discard jobs;
  - every action needs a reason and is audited; the same job is never replayed twice by accident.
- **Intake controls:** for each starter, pause intake, limit concurrent jobs, set a rate limit, and add a circuit breaker. Changes apply live without a restart, are versioned with rollback, and include pause-all. HTTP callers get 503 or 429 with `Retry-After`.
- **Schedule control:** pause, resume or run now; next-run preview; one-off and weekly blackout windows; optional pause during maintenance windows.
- **Runbooks:** operator steps plus safe automated actions (pause or resume intake, restart, replay recent failures). Runbooks can be linked to alerts and run automatically with a cooldown. Restart is skipped during a change freeze.
- **Capacity dashboard:** jobs, error rate and p50/p95/p99 job latency per machine and deployment, with trends, in-flight jobs, backlog and open breakers.

**How commands reach agents:** a command queue with the states QUEUED → DELIVERED → SUCCEEDED / FAILED / EXPIRED / UNKNOWN. Each command runs at most once. Commands for an offline agent expire rather than running late.

**Engine hook:** the hook in the exported engine is inactive unless the Control Plane sets its environment variables.

**Not yet supported:** Kubernetes deployments and the standalone Linux agent do not run commands or intake controls; the console labels them as unsupported.

## Samples, Developer Toolkit, DataCompose round 3 and autonomous AI Build (19 December 2026)

### Installer build fix
- **Python 3.11 error:** the installer compiles the backend with Python 3.11, and `ai_language.py` used a backslash inside an f-string expression. Python 3.12+ allows that; 3.11 doesn't, so the build stopped.
  - Fixed.
  - All backend, Administrator and scripts Python now compiles under the build's Python 3.11.9 (442 files).
  - No standard-library APIs newer than 3.11 are used.

### Sample projects for the new activities
Five samples cover all 23 recent activities. Each opens on an offline task:
- Secure Partner API
- Signed Document Exchange
- Email Order Intake
- Directory Sync with Cache
- High-Volume Integration Patterns

Tasks that need a mail, LDAP or GraphQL server are separate and use `*.example.com` placeholders. Demo secrets are not-for-production properties.

`test_new_activity_samples.py` (18 tests) runs every sample, including against local fake servers and through the exported engine.

### Developer Toolkit samples
All nine tools now have 2–4 samples each (29 in total), chosen from an Example list in the dialog. Each sample's result is checked by a test.

Bugs fixed along the way:
- namespaced XML would not convert back to XML;
- YAML keys containing a colon did not parse;
- SAP `yyyyMMddHHmmss` timestamps were read as the year 2612.

Added:
- a quoted-printable encoder;
- a JSON/XML/YAML format choice in the payload diff.

### DataCompose round 3
**Functions:**
- **Exact large numbers:** `clamp` and `average` now give exact results for large integers.
- **Extra operands:** `add` and `multiply` use every operand; `subtract` and `divide` reject extra operands.
- **inf and NaN:** these are now rejected.
- **XML-shaped values:**
  - numeric text compares numerically;
  - `count`, `first` and `last` work on an element that occurs once;
  - `first("Ada")` returns the whole text.
- **Text functions:** they treat null and booleans like `concat` does.
- **substring:** follows XPath positions.
- **Dates:** `parseDate` moves times inside a daylight-saving gap forward.
- **Deep JSON:** deeply nested `jsonParse` input fails cleanly.

**Input mappings:** function arguments that cross arrays now get the same sequence DataCompose uses, and missing fields are null.

**Performance:**
- Literals are parsed once instead of once per record.
- Lookup tables are built once per job.
- Speed-ups: −21% on 10k nested orders and −36% on 500-field mappings.
- The Studio editor validates 8,000-field schemas in 45 ms (was 3.8 s).

The behaviour changes are documented in `docs/TRANSFORMATION_CAPABILITIES.md`.

A seeded differential test compares Map & Test, the engine, Run and Input mappings over 40 random mappings, plus Debug and the exported engine on 3 of them.

**Note:** the 30 s default execution limit is too short for about 100k records.

### Autonomous AI Build
Completion with no human input, offline and with no OpenAI key:

| Requirement set | Before | After |
|---|---|---|
| Tuning set (22) | 45% | 100% |
| Held-out set (8) | 38% | 100% |

Every generated test passes.

New features:
- **Assumption ledger:** safe documented defaults instead of blocking questions, with "Rebuild with my answers".
- **Build recovery:** a repair pattern library with a regression guard.
- **Production hardening by default,** with each step switchable:
  - retries only on transient faults;
  - transaction logging without payloads;
  - secrets as password properties.
- **Generated edge-case tests.**
- **A quality score** with a "ready to deploy" gate.
- **A delivery package** (`GET /api/ai/develop/{job}/package`). It never deploys and never contains credential values.

### Run vs Debug vs export
- **`cause` text:** Run published a connector's raw exception object as the Catch `cause`. It now publishes the text, like Debug and the export. Test: `FaultCauseText`.
- **Comparison matrix and the new samples:**
  - values that change on every run by design (AES-GCM nonces, JWT clock claims, rate-limit tokens, `.xlsx` timestamps) are ignored for those samples only;
  - sample tasks that need a real server are not run there; `test_new_activity_samples` runs them against fakes.

### Verification
- **Full backend: 2,048 tests (27 skipped).** One failure: the DataCompose lookup-table speed-up added a `_lookupTables` key to the caller's process data.
  - It now caches on a shallow copy.
  - Reran `test_input_loop_tree` plus all `test_datacompose_*`, lookup, parity and isolation modules: 226 OK.
- Administrator: 198 tests pass.
- Administrator console: 39/39.
- Scripts: 26 pass.
- Frontend: 424/424.
- Control Plane desktop: 8/8.
- Type check and lint (0 errors) pass.
- The production build passes, including its docs check.
- The product naming check passes.
- Python 3.11 compiles everything.

## Final full-product review (20 December 2026)

Six parallel reviews of the whole product. Every fix has a test; most were seen failing before the fix.

### Runtime, connectors and activities
- Group settings that are not numbers (`count`, `retryCount`, For Each start/end, `maxIterations`, `maxConcurrency`, timeouts, retry intervals) raised a raw `ValueError`; they now raise `GROUP_VALIDATION` naming the setting. Parallel For Each collection and batch-size errors are wrapped the same way.
- GraphQL Invoke: a 4xx answer carrying a GraphQL `errors` body (Apollo and other spec-compliant servers) now raises `GRAPHQL_ERROR` with the server's messages and `details.statusCode`, instead of a bare `HTTP_CLIENT_ERROR`. 429, 5xx and non-GraphQL errors keep their `HTTP_*` faults.
- External Command now stops the whole process tree on timeout or Stop, so child programs cannot keep running and holding pipes.
- Data Mask: a cleared Redaction text or Token prefix uses the documented default instead of an empty string.
- Validate Document: `maxErrors` 0 or a fraction is refused with `VALIDATION_CONFIGURATION` (it was silently 100 or truncated).

### Studio API, security and desktop app
- Header and listener-message quoting, Connection Test errors returned as `ok:false`, corrupt project descriptors recovered, project backups pruned to 10 (`MINA_PROJECT_BACKUP_LIMIT`), over-long identifiers refused with 400.
- The packaged runtime now stops when the desktop app goes away (stdin lifeline), the app stops the runtime gracefully on quit, its log is bounded, and browser permission requests are denied.
- Starting Debug again now stops the project's earlier, abandoned paused session, so paused sessions no longer pile up holding job context, transactions and unacknowledged deliveries.

### Studio interface
- About 15 dialogs now close on Escape (only the topmost layer; dialogs with unsaved work still don't). The Saved projects search box, the task canvas at 1024×600 and the screen-font control at 150% font all stay in view.

### Run, Debug, exported engine and deployment
- The deployment worker drains running jobs on shutdown, answers new HTTP requests with 503 + Retry-After while draining, and flushes responses.
- Debug actions reject invalid paths strictly; exported-engine change detection also uses size and inode.

### AI Build and DataCompose
- **Delivery package leaked credentials:** secret-named string properties and literal secrets in settings and headers are now scrubbed before anything is zipped (nested `.mpkg` included).
- A secret could reuse a plain-text property; it is now converted to a password property.
- Everything sent to the AI model is redacted, including fenced samples, design context and Jira text.
- `count()` of a single text occurrence returned its length; it now returns 1, matching XSLT.
- The quality gate now checks enrichment clauses, so a build that drops a lookup is no longer "ready to deploy".

### Control Plane and agents
- Waiting commands keep their lease while the agent is polling; late agent results replace a lease-expired UNKNOWN; commands of undeployed deployments are cancelled; run-now honours its expiry; replay and run-now inputs are size-limited; a bulk replay that hits the queue limit stays consistent; delivery managers can't unlink runbook alert rules; three console display bugs.
- Capacity report 134–159 ms → 47 ms; agent runtime-ops sync 196 → 10 ms at 200 deployments.
- **Closed open items:** the Linux agent restarts crashed workers with back-off; the agent zip is cached (198 → 9 ms); `machines.json` is no longer rewritten on every heartbeat.
- **Graceful stop:** the Control Plane and both agents ask workers to drain (Ctrl+Break through a console helper on Windows, SIGTERM to the process group on POSIX), wait the worker's grace period plus 5 s, then kill the whole tree. Workers stop in parallel: 8 workers drain in 1.3 s.

### Test hygiene
- Backend tests no longer write project logs into the real `backend/data/logs` (they had added about 290 MB); a guard module redirects them to a temporary folder.

### Verification
- Full backend: 2,103 tests (26 skipped). One failure: an LDAP sample test assumed an entry order that LDAP does not guarantee. The test now compares by id and passes under six hash seeds. The run added no files to the real `backend/data/logs`.
- Administrator 229, console 42/42, scripts 35, frontend 437/437, Control Plane desktop 8/8.
- Type check and lint (0 errors), production build with its docs check, product naming check and the Python 3.11 compile (464 files) all pass.

### Still open after the final review
Five items here were fixed in round 11 (below): faults at group exit and transitions now reach Catch, both JDBC items, secret-named properties in `.mpkg` exports, the four AI language gaps, and `job_runner` tree kill. Still open:
- Cron with both day-of-month and day-of-week restricted uses AND, while standard cron uses OR (product decision).
- Kubernetes pods use a 30 s termination grace, equal to the worker's default drain time.

## Round 11: security, threads, performance, logging, UI, themes, activities and AI Build (20 December 2026)

Seven parallel reviews. Every fix has a test; most were seen failing before the fix.

### Security
- **Package exports kept secret values** (`.mpkg`, zip, tar.gz, cloud and Python-engine exports): text properties with credential names (`crmApiToken`, `oauth.clientSecret`) are now exported blank and listed as required deployment secrets, like password properties. Studio's one-click deploy sends their values through the Control Plane's encrypted secret store. Editing an environment profile in the Control Plane keeps them required.
- **Java Invoke** could write its inline source file anywhere through a crafted class name; the class name must now be a valid Java name.
- **Non-ASCII credentials** made HTTP listener login (Basic, Bearer, HMAC) and the Control Plane key check return HTTP 500 instead of 401; both now compare bytes.
- **DNS rebinding in browser mode** could run a saved project's listener flow on demand; on-demand runs now need a trusted Studio host name or an IP-literal Host.

### Threads, concurrency and memory
- Control Plane job timeouts now kill the whole process tree (a Java bridge grandchild used to survive, and on Windows the timeout didn't fire until it exited). Control Plane and agent shutdown stop running jobs instead of hanging on them.
- The HTTP rate limiter and HMAC replay store no longer sweep every entry under a global lock on each request (7.7 ms → under 0.5 ms per request at 60,000 entries).
- A race in the idle JMS sender reaper could fail a send with "JMS sender was stopped".
- A forced runtime exit after Studio closes now kills the runtime's child JVMs and XSLT workers.
- Measured and sound: repeated Run, Debug and listener start/stop cycles stay bounded in memory, threads and handles.

### Functional
- **Faults after an activity completes now reach Catch and group handlers** in Run, Debug and the exported engine: a failing transition condition, a failing While condition, `GROUP_ITERATION_LIMIT`, and a JDBC transaction commit that fails at group exit. A commit or rollback failure is `JDBCTransactionException`; the task error record carries `type` and `code`.
- `JDBCConnectionException` now reaches a Catch (it was re-wrapped).
- The JDBC activity Timeout now applies on MySQL and MariaDB (client-side read bound).

### Logging
- The deployment worker crashed on Windows when a log contained non-ANSI text; worker and exported-engine output is now UTF-8.
- Worker lifecycle and fatal records carry a time-zone-aware time, deployment and instance ids, and (fatal) the error type and stack trace.
- Localhost and Linux-agent worker logs are rotated at 50 MB (`MINA_ADMIN_WORKER_LOG_MAX_MB`, `MINA_AGENT_MAX_LOG_MB`), keeping one previous log.
- Unicode line separators in logged values could forge log records in tails and break the audit ledger's compaction; logs now split on `\n` only.
- A lower-case `MINA_LOG_LEVEL` (the documented `info`) stopped the exported engine; levels are now case-insensitive.
- Agent log times carry their UTC offset; two garbled characters in runtime messages are fixed; two Electron log writes can no longer crash the desktop app.

### Performance
| Endpoint or path | Before | After |
|---|---|---|
| Control Plane `GET /api/deployments` (3,000 deployments) | 314 ms | 69 ms |
| `GET /api/deployment-health` | 186 ms | 61 ms |
| Agent deployments poll (3,000 on one plane) | 423 ms | 105 ms |
| Studio `GET /api/projects/{id}` (2,323 activities) | 246 ms | 70 ms |
| Studio `PUT /api/projects/{id}` | 226 ms | 110 ms |
| Studio `GET /api/projects` | 322 ms | 101 ms |
| Task validation, 5,000 activities | 119 ms | 1.4 ms |

The activity-editor bundle chunk went from 447.8 kB to 418.7 kB (budget 450 kB) by moving six self-contained panels to their own chunk.

### UI/UX and themes
- The File menu covered its own menu bar when workspace tabs were shown; Saved projects rows were unstyled and duplicate names were indistinguishable (they now show a short id); disabled primary dialog buttons looked enabled; eight Administrator console close buttons had no accessible name; the Live Data Stream theme ignored reduced motion.
- **Six new themes:** Porcelain (light), Obsidian Amber (deep dark) and Legible Dusk (high legibility, 7:1 text) are static; Signal Traces, Zen Ripples and Desert Wind are animated with CSS transforms only, pause with the existing control and stop under reduced motion. Every theme passes WCAG AA contrast in an automated test.

### New activities (8)
Verify Webhook Signature and Sign Webhook (Standard Webhooks, GitHub, Stripe, Slack, Shopify, custom HMAC; replay window, secret rotation), Hash Payload (idempotency keys and checksums), Check Schedule Window (business hours and maintenance windows with time zones and holidays), Render Template (safe Mustache-style), JSON Patch (RFC 6902 / 7386 and diff), Query Records (filter, sort, de-duplicate, group and aggregate with exact decimals) and OData Query (v4/v2 over the HTTP transport). All work in Run, Debug, the exported engine and AI Build. The HTTP Listener gains **Keep raw request text** for signature checks, and AI Build turns it on when it adds a webhook check. New sample: **Webhook Order Gateway**.

### AI Build
- Now understands file destinations ("write them as a CSV file to /exports/sales.csv"), database tables as sources (Postgres and ten more databases), listing steps (S3, SFTP, FTP, folders) and HTTP enrichment calls, plus more systems, schedules and phrasing. New 16-requirement benchmark: 2/16 → 16/16; the existing autonomy benchmark is unchanged (22/22, 8/8 held out).
- **Project insights** (AI Build → Project insights), computed locally with no AI provider and no credentials: plain-English explanation, acceptance criteria traced to activities and tests, change impact for a field, volume and latency estimate, fix suggestions for a failed run, and a downloadable design document.

### Verification
- Full backend: 2,223 tests (26 skipped), all pass; the run added no files to the real `backend/data/logs`.
- Administrator 248, console 42/42, scripts 38, frontend 460/460, Control Plane desktop 8/8.
- Type check and lint (0 errors), production build with its docs check, product naming check and the Python 3.11 compile (494 files) all pass. Largest chunks: index 434.5 kB, activity-editor 418.7 kB (budget 450 kB).
- Live check in Studio: the new themes render correctly. Project insights opened on a saved project and showed two bugs, both fixed with tests: every contract-bound REST receiver was explained as "POST /" (it now reads the method and path from the OpenAPI contract), and the shared dialog grid split the insights body into two columns.
- One Administrator test failed once while the full backend suite loaded the machine: Windows released a killed worker's log handle late, so deleting the test's temp folder failed. It passed 10 of 10 isolated runs; the test's temp-folder cleanup now tolerates this.

### Still open after round 11
- For Each with *accumulate output* is quadratic above the default 10,000-iteration limit; a fix changes observable accumulator semantics (product decision).
- The audit ledger's compaction has a crash window that reports tampering; needs a two-phase design.
- In browser mode, saved listener flows can still run on demand for any website when nothing is running (product decision); the Control Plane profile editor lets a token be typed into a plain text property.
- The run history keeps up to 100 executions with full payloads per project in memory (bounded).
- Low-contrast primary buttons in some older dark themes need per-theme colours.
- AI Build: query results written to a file are not formatted as CSV with headers; NATS subjects and Redis stream names aren't captured; fix suggestions are rule-based only.

## Automated checks (original baseline, 18 December)

| Suite | Result |
|---|---|
| Frontend `tsc -b` | Pass, 0 errors |
| Frontend `node --test` (tests/, scripts/) | 357 / 357 pass |
| Frontend `eslint .` | 0 errors, 21 `react-hooks/exhaustive-deps` warnings |
| Administrator unittest | 61 / 61 pass |
| Backend unittest | 1345 run, 59 errors, all environmental: `psutil` missing (25) and tests run from the wrong directory (34). None were product failures. |

Tooling notes (fixed: [README Tests section](../README.md#tests) and `backend/requirements-test.txt`):
- Neither venv has pytest installed. The tests are unittest-based, but this was not documented.
- Backend and Administrator tests must be run from the repo root with both `backend` and the root on `PYTHONPATH`. The QA scripts the tests import need `psutil`, which was not in any requirements file.
- `frontend/package.json` pinned `react`, `react-dom`, `lucide-react`, `@types/*`, `typescript`, `@vitejs/plugin-react`, `cross-env` and `wait-on` to `latest`. A fresh install was therefore not reproducible without the lockfile. Fixed: they now use caret ranges at the installed versions, and the lockfile is unchanged.

## Critical / High: fix before an enterprise release

| # | Area | Finding | Where |
|---|---|---|---|
| 1 | Connectors | **Snowflake Update/Delete with no WHERE clause.** `parameterColumns` defaults to empty, so a Delete left at its defaults runs `DELETE FROM <table>` once per record, and Update overwrites every row. ✔ verified | [snowflake.py:316-341](../backend/app/snowflake.py#L316) |
| 2 | Admin | **Stored XSS leading to theft of the master key.** `status()` inserts agent-reported text into `class="state …"` without escaping. Any data-plane agent key can run script in an admin's browser and read the key from localStorage. In Kubernetes the agent key is copied into every app namespace. ✔ verified | [admin.js:35](../administrator/web/admin.js#L35), [main.py:903](../administrator/app/main.py#L903) |
| 3 | Studio API | **Cross-site requests into the local runtime.** `POST /api/projects/import` (multipart), `/api/libraries/install` and bodyless `/api/projects/{id}/stop` have no Origin/Sec-Fetch-Site check. Any web page can replace a closed project, plant a library or stop integrations. The browser-mode launch (README `uvicorn`, `run_desktop.py`) has no token and no Host allowlist, so DNS rebinding reaches every endpoint, including run. ✔ verified (import) | [main.py:2730](../backend/app/main.py#L2730), [main.py:221](../backend/app/main.py#L221) |
| 4 | Electron | **Renderer can write any file.** `mina:save-file` writes to `options.path` with no dialog and no sender check. `mina:save-project-folder` also copies any `artifactPath` into the project. No `setWindowOpenHandler`: `target="_blank"` and `window.open` windows inherit the preload bridge, so a docs/gateway page opened from Studio gets file-write access. ✔ verified | [save-export.cjs:6](../frontend/electron/save-export.cjs#L6), [main.cjs:322](../frontend/electron/main.cjs#L322) |
| 5 | Runtime | **End or HTTP Response inside a group exits without closing the group.** The run finishes as "completed" without unwinding `groupStack`: a JDBC transaction group is never committed or closed, and a critical-section lock is never released, so every later run hangs at `lock.acquire()`. Only the error and cancel paths unwind. ✔ verified | [runtime.py:999](../backend/app/runtime.py#L999), [runtime.py:1036](../backend/app/runtime.py#L1036), [runtime.py:480](../backend/app/runtime.py#L480) |
| 6 | Admin | **No tenant isolation on the localhost data plane.** Delivery-team workers run as the Control Plane OS user and can read `data/.secret.key` and `secrets.json` (all teams' secrets) or add an Owner token. | [main.py:2010](../administrator/app/main.py#L2010), [main.py:1337](../administrator/app/main.py#L1337) |
| 7 | Connectors | **At-most-once by default.** In "Auto" acknowledge mode, Kafka commits offsets and Pub/Sub acks right after receive, before the flow runs. A failed flow loses the message. | [runtime.py:2409](../backend/app/runtime.py#L2409), [runtime.py:2587](../backend/app/runtime.py#L2587) |
| 8 | Connectors | **SAP tRFC/qRFC duplicates IDocs.** A new TID is created inside every call and is never returned or persisted, so a retry after a timeout sends the IDoc again. | [MinaJavaBridge.java:153](../java-bridge/src/com/mina/bridge/MinaJavaBridge.java#L153) |
| 9 | Connectors | **Pub/Sub corrupts binary payloads.** Data is always decoded with `errors='replace'`, so Avro, protobuf and gzip payloads are destroyed. | [runtime.py:2566](../backend/app/runtime.py#L2566) |
| 10 | Electron | **Window can't be closed after a renderer crash or hang.** `rendererReady` is never reset, so close is always intercepted and only Task Manager ends the app. ✔ verified | [main.cjs:200](../frontend/electron/main.cjs#L200), [main.cjs:583](../frontend/electron/main.cjs#L583) |

## Medium

**Runtime and engine**
- Conditions with numeric text compare as false (`"1500" > 1000` → False, `"200" = 200` → False) instead of failing or coercing. Flows silently take the Otherwise path. [mapper.py:1629](../backend/app/mapper.py#L1629)
- xs:decimal values become `float`, so precision is lost on financial amounts. The same happens in script-transform arithmetic. [data_formats.py:226](../backend/app/data_formats.py#L226), [script_transform.py:175](../backend/app/script_transform.py#L175)
- A fault caught inside a parallel branch lets the main flow continue as if it succeeded. `handledCatchIds` is shared across branches through a shallow copy. Variable writes in branches are discarded at the join without any warning. [runtime.py:913](../backend/app/runtime.py#L913)
- A failed broker confirm leaves the message neither acked nor released. [runtime.py:288](../backend/app/runtime.py#L288)
- A failed lease renewal during protected delivery is swallowed, so another replica can send a duplicate. [delivery_recovery.py:121](../backend/app/delivery_recovery.py#L121)
- Unquoted mapping literals are coerced to numbers: `00012345` → `12345`. [mapping_literals.py:15](../backend/app/mapping_literals.py#L15)

**Connectors**
- Kafka publish defaults to `waitForDelivery=False`, so broker rejections are dropped and the activity still reports `published: True`. Each receive also creates a new consumer and makes it join the group, which forces a rebalance and often returns nothing within the 1 s poll. [runtime.py:2470](../backend/app/runtime.py#L2470)
- RabbitMQ send redeclares the queue with a `durable` flag that depends on the delivery mode, which causes 406 PRECONDITION_FAILED on existing queues. [amqp.py:343](../backend/app/amqp.py#L343)
- DB2 connection string values are not escaped (a `;` in a password breaks login or lets the value inject extra keywords), and there is no connect timeout. [jdbc.py:133](../backend/app/jdbc.py#L133)
- SAP worker JVMs start while the global state lock is held, so one slow SAP system stalls all SAP calls. Timed-out pooled workers are never evicted. [sap.py:855](../backend/app/sap.py#L855)
- The JWKS fetch (up to 60 s) runs inside a global lock and stalls every JWT listener request. [http_policy.py:384](../backend/app/http_policy.py#L384)
- Java bridge: vendor stdout logging breaks JSON-lines framing. A failed `begin` leaks the JVM and its DB connection. [java_bridge.py:110](../backend/app/java_bridge.py#L110), [java_bridge.py:503](../backend/app/java_bridge.py#L503)
- Snowflake bulk load leaves every staged file in place (`PURGE` false, no cleanup). `onError`, `fileFormat` and `namedStage` are interpolated into the SQL unescaped. [snowflake.py:362](../backend/app/snowflake.py#L362)

**Studio API and persistence**
- Import silently overwrites an existing project of the same id when it is not open in the current window, and deletes tasks missing from the import. There is no confirmation or backup. [main.py:2737](../backend/app/main.py#L2737)
- `PUT /api/projects/{id}` has no revision check, so a stale window deletes tasks that another window added. [store.py:151](../backend/app/store.py#L151)
- The production guard blocks only profiles named exactly `prod`/`production`, so `PRD` and `prod-eu` pass. [main.py:368](../backend/app/main.py#L368)

**Studio UI**
- Esc in the expanded input mapper throws away all unapplied mappings without asking. [ActivityEditor.tsx:3834](../frontend/src/ActivityEditor.tsx#L3834)
- Opening a project file sends its bytes over IPC as a JS number array, so a 100 MB package needs gigabytes of memory. [main.cjs:421](../frontend/electron/main.cjs#L421)
- The Studio page has no Content-Security-Policy.

**Administrator**
- Restore of an UNDEPLOYED deployment and environment revert do not re-check required secrets, so workers start without credentials. [main.py:2850](../administrator/app/main.py#L2850), [main.py:2228](../administrator/app/main.py#L2228)
- Lifecycle read-modify-write runs without `STATE_LOCK` (starter vs Stop race: a stopped app keeps running). [main.py:2482](../administrator/app/main.py#L2482)
- A rolling update holds the global lock for up to 15 s per worker and freezes the whole Control Plane. Remote planes go OFFLINE. [main.py:2407](../administrator/app/main.py#L2407)
- "Redeploy" doesn't reach remote planes, and `upload_package` overwrites an existing artifact version in place. [main.py:2398](../administrator/app/main.py#L2398), [main.py:990](../administrator/app/main.py#L990)
- The Kubernetes agent leaves FAILED or removed deployments' pods and Secrets running. [agent/main.py:285](../administrator/agent/main.py#L285)
- The Linux agent defaults to `http://` and can fall back to the Technology admin key. The package digest check is skipped when its header is missing. [remote-data-plane-agent.py:26](../scripts/linux/remote-data-plane-agent.py#L26)

## Low

- Admin: move skips capacity/environment checks. Keys stay in localStorage with no sign-out, and team tokens never expire. Unsalted SHA-256 of secret values is stored in a pod annotation. Unregistering a plane leaves dangling team scopes.
- API: a corrupt `project.json` or malformed id returns 500, and the broken project cannot be deleted. The API docs IP allowlist ignores trusted proxies. OS environment variables override same-named project properties in deployed workers. The SOAP preview error returns the full logs.
- Runtime: `${…}` interpolation uses Python repr (`True`, `None`, `{'a': 1}`). Quoted config values go through `ast.literal_eval`, which affects passwords. Aggregate stragglers after the deadline are dropped. Shape-less XML switches between object and array.
- Connectors: Java `Properties` escaping strips leading spaces from values. AMQP 1.0 ignores CA and client-cert settings. Kafka "byte array" falls back to UTF-8 on invalid base64. MySQL connects in plaintext unless a CA file is set.
- Studio: `.runtime-modal{overflow:hidden}` in themes.css overrides the scroll rule, so footer buttons of small dialogs can be clipped at large font sizes (AGENTS.md rule). Autosave ignores HTTP 4xx/5xx. The error message refers to port 8787 in packaged builds, which use a dynamic port.

## Verified as sound

- Zip import is in-memory with size, count and path caps.
- Store writes are atomic and locked.
- Passwords use Fernet.
- SFTP uses `RejectPolicy`.
- HTTP TLS verification is on by default, and non-idempotent retries are guarded.
- XML rejects DTDs and entities; XSLT runs with `DENY_ALL`.
- Electron renderer has `contextIsolation`, `sandbox` and no `nodeIntegration`.
- All dialogs use ModalLayer.
- Admin auth middleware covers every `/api/` route, uses constant-time key compare, rejects archive traversal, and runs commands as argv lists.

## Reported but rejected

- "librdkafka rejects `max.poll.records`, so every Kafka receive fails." False: the installed `confluent_kafka` builds a Consumer with that property set.

## Round 12: Control Plane features and Python engine export (19 December 2026)

### Control Plane: new features
- **Change control** (Production → Change control; `change_control.py`, `change_requests.py`, `release_insight.py`): change requests with four-eyes approval for protected environments, dry run, scheduled and emergency execution, a recurring/dated freeze calendar (HTTP 423), a change policy with optional enforcement (HTTP 428), release history with revision diffs and rollback that restores version and configuration, environment/package/deployment comparison, and listener port conflict detection.
- **Insight hub** (Observe & govern → Insight hub; `observability_hub.py`, `insight_logs.py`, `insight_topology.py`, `insight_reports.py`): execution explorer across deployments, redacted log search with live tail and download, throughput/error/latency dashboards, topology map read from deployed packages, TCP/TLS endpoint checks with address safety, usage/SLA reports with CSV export and schedules.
- **Security & access** (Observe & govern → Security & access; `governance.py`): scoped service accounts (hashed, per-environment scopes, CIDR limits, expiry), credential activity and lockout release, secret versions with rotation and rollback (values never returned), team quotas (HTTP 409), security posture checks, and settings export/import without secret values.

### Python engine export: fixes
- Authorization headers composed from an earlier activity (`concat("Bearer ", ${…})`) were blanked in every package format, so deployed apps sent no credentials.
- `transform` and `ai_transform` activities (created by AI Build) could not be exported.
- Configuration errors printed tracebacks; now one line with exit code 2 (task failure 1, Ctrl+C 130).
- A stop signal waited without limit for threads blocked in I/O (56.7 s observed); now bounded.
- `run.py --check` reported ready with missing deployment secrets or a missing Java bridge; both are now reported.
- New `MINA_LOG_FORMAT`, `MINA_LOG_FILE`, `MINA_LOG_MAX_BYTES`, `MINA_LOG_BACKUP_COUNT`; invalid values warn.
- The readable Python source generator failed on every sample; rewritten with an exact round-trip test (it is not used by any current export).
- Every engine archive now ships a `README.md` (tasks, environments, property and secret names, run commands, exit codes) and a pip `requirements.txt` merged from the same dependency checks `run.py --check` uses; the corpus test checks both for all 59 samples and that each version bound admits the tested package version.
- New guards: `test_r12_export_corpus.py` exports all 59 samples (compile on 3.11, import closure, no secrets, preflight, 16 run against Studio Run, listener and timer start/stop) and `test_r12_export_activity_coverage.py` fails if any activity type is not exportable (192 operations checked on 3.11).

### Verification
- Backend full suite 2,251 (26 skipped), Administrator 295, console 56/56, scripts, frontend 460/460, Control Plane desktop 8/8, type check, lint (0 errors), production build, docs check, naming check, Python 3.11 compile (509 files).
- Live check of the three new Control Plane views on a throw-away data folder: all render, no console errors.

### Still open after round 12
- Four-eyes approval needs individual credentials: everyone on the shared admin key counts as one person.
- Change-policy enforcement and automatic endpoint checks are off by default.
- The Java bridge classes are not bundled in engine archives (preflight reports them); projects with only Sub Tasks cannot be packaged.
- Business-key search and full remote log history need engine and agent changes.

## Round 13: parse activities and the mapping assistant (20 December 2026)

### Parse activities
- Checked every parse/render activity: XML, JSON, Parse/Render Data (delimited, multi-character, fixed width), file batch readers, Read File, Excel, EDI (X12/EDIFACT) and acknowledgements, AS2/MDN, SAP IDoc, email, CloudEvent/AsyncAPI, Avro, codecs/ZIP, split records, Kafka JSON, lookup CSV import.
- About 30 bugs fixed, each with a test, including: Parse Data accepted Python-only numbers (`1_000`); errors now name record, line and field; Render Data wrote `True`/Python repr and dropped columns that first appear after record 1; Read File rewrote CRLF to LF and kept the BOM; `read_batch_json` rounded decimals; raw UTF-8 email headers were garbled; IDoc XML expanded internal entities (now rejected); Avro "array of null" and deflate bombs (now bounded); EDI rejected a BOM and errors lacked segment positions.
- Performance: 1M-row CSV parse 43.2 s → 17.2 s (file input 49.4 s → 15.3 s); exact-decimal JSON output was quadratic (20k decimals 10 s → well under 1 s); XML render 100k elements 2.79 s → 1.94 s; EDIFACT parse/render about 40% faster.

### Mapping assistant
- A visible **+** on every target field opens an inline assistant: Map a field, Fixed value, Only if…, If / else (guided conditions with 13 plain-language operators), Repeat for each… / Group… (only repeating sources; child fields with matching names mapped automatically), Use a function… (searchable, drop fields into inputs). Shows the resulting expression, Test with sample data, and **Edit…** reopens existing if/choose rules in the builder. Undo/redo for mapping edits (Ctrl+Z / Ctrl+Y). The right-click menu remains.
- 30 builder cases are run through validation, Map & Test, Studio Run, Debug and the exported engine with identical output.

### Verification
- Backend full suite 2,332 (26 skipped), Administrator 295, console 56, scripts 38, frontend 470/470, Control Plane desktop 8/8, type check, lint (0 errors), production build (activity-editor 426,430 B, index 434,550 B, new lazy MappingAssist 30.6 kB), docs check, naming, Python 3.11 (521 files).
- Live: the assistant opens from the + on a DataCompose field and builds an If / else in the guided form.

### Behaviour changes to note
- Render Data writes `true`/`false` and JSON for objects; columns are the union of record keys.
- Read File keeps CRLF line endings and strips only a UTF-8 BOM.
- Parse Data typed numbers are strict ASCII.
- Avro rejects zstandard/snappy containers.

## Round 14: new sample projects (20 December 2026)
- Data Format Parsing Workbench, Mapping Assistant Patterns and EDI Partner Document Intake: offline, catalogued, documented in STUDIO_SAMPLE_PROJECTS.md, and run identically in Studio and the exported engine (`test_r14_samples.py`, export corpus parity list).

## Round 15: gap features in Studio and the Control Plane (20 December 2026)

### Studio
- **Search in Contents and safe rename** (Project Search, Ctrl+Shift+F): search inside mappings, conditions, settings and property values with jump-to; Find References for task variables; rename a property (all environments) or a task variable with a preview, collision checks and one Undo. Renames are proven behaviour-neutral on 7 samples by comparing Studio Run output.
- **MYPYUnit Record & generate**: record a live run as an offline test case (connector calls become mocks, volatile fields ignored), generate cases from the Start schema, `ignorePaths` for volatile output, and suite coverage of activities, error paths and transitions. Mocks never reach Run, Debug, packages or exports (tested).
- **Tracked fields (business keys)**: per-task fields such as orderNumber, evaluated at job end in Run, Debug and the exported engine (bounded; masked values keep a digest and last 4 characters; evaluation never fails a job), shown in Run results and Run history with a filter.

### Control Plane
- **Business-key search** in Insight hub → Executions (`/api/insight/executions?key=&value=`), team-scoped; failed jobs searchable without Activity timing.
- **API management** (GOVERN → API management): catalog of every API that running deployments expose with OpenAPI outlines; consumers, hashed API keys and plans (per-minute and daily limits) enforced by the deployed listener via `X-API-Key`; deprecation/sunset headers and retirement (410); usage analytics with CSV. With nothing configured, listeners behave exactly as before (tested).

### Verification
- Backend full suite 2,389 (26 skipped), Administrator 321, console 67, scripts 42, frontend 495/495, Control Plane desktop 8/8, type check, lint (0 errors), production build, docs check, naming, Python 3.11 (536 files). Live: Tracked fields dialog, Search in Contents, API management and the Insight hub business-key filters.

### Fixes during verification
- Parity matrix flake: the rate-limit fault message carries a clock-based wait ("retry after 4999 ms"); the comparison now ignores that number.

### Still open after round 15
- API plan quotas are enforced per worker instance (approximate cluster-wide); Kubernetes deployments enforce but do not report API usage.
- Masked tracked-field digests are unsalted SHA-256 (exact search works; short values could be guessed).
- Renaming a key inside the Property Editor table still uses the old behaviour; the safe path is Project Search → Rename.
- Coverage is shown as a table, not on the canvas.

## Round 16: Control Plane delivery, resource release, CI/CD, Studio sweep (20 December 2026)

### Control Plane (PRODUCTION → Delivery)
- CI release API `/api/releases` (+ `/plan`, long-poll `GET /api/releases/{id}?waitSeconds=`, cancel): picks promotion / rollout / first deployment / no-op, idempotency keys, freezes return 423, `ci.exitCode` for pipelines; service-account `deploy` scope.
- Runtime residue: workers still running after Stop or Undeploy are listed (after a 120 s grace) with force-stop / restart / clear actions and a `runtime-residue` alert metric.
- Delivery metrics (deployment frequency, lead time, change failure rate, time to restore) per environment.
- Package retention policy with dry run; versions in use, revert targets and open releases are never removed.
- Prometheus export `/api/metrics/prometheus`, team-scoped.

### Threads and resources after Stop / Undeploy (9 leaks fixed)
- Java bridge workers and listeners now terminate → kill → reap; the JMS idle-cleanup thread ends when unused; Studio Stop ends the app's JMS Java processes; SAP outbound pools retire when idle; the Data Plane worker and the exported engine release connectors on exit; the Linux agent stops orphaned workers from a crashed agent; the Python agent forgets undeployed deployments.
- Diagnostics: Studio `GET /api/diagnostics/threads`, engine status `threads`, consistent `mina-*` thread names.
- Known: SAP one-shot calls run until their own timeout; a forced engine exit can lose up to 15 s of API usage counts.

### CI/CD (`CICD/`, `.github/workflows/`)
- Headless export CLI (`CICD/scripts/mina_export.py` → `backend/app/cicd_export.py`), byte-identical to Studio's export and reproducible; per-environment values for DEV/QA/PRE/PROD; secret checks by name.
- Targets: on-prem Linux over SSH with systemd, versioned releases and automatic rollback; Kubernetes with Kustomize overlays and `rollout undo`; the Control Plane release API.
- Workflows: PR validation; push to main → DEV → QA; release tag → PRE → PROD with GitHub Environment approvals.
- Not run end to end here: GitHub Actions, kubectl/Docker, a real Linux host, a live Control Plane release.

### Studio sweep (9 fixes)
- Property Editor: in-table rename now updates references in every environment (closes the round 15 open item); typed values are checked on Apply instead of breaking autosave; JSON / Plain-text edits are kept when switching views; Escape, unsaved-change prompt, accessible names.
- JSON-type properties holding plain text no longer fail the next save.
- Removing a used task, connection or schema warns and lists its users; Refresh errors are reported; Escape closes the Package dialog.
- Open: `POST /api/projects` replaces an existing project without the revision check (the UI does not use it); renames typed in JSON or Plain-text view are add + delete.
- Verification: backend full suite 2,408 run, 2,407 passed (26 skipped). The one failure was a JMS soak-gate test still watching the old sender-close call; it was updated, and the 60 JMS / resource-release tests pass. The JMS cleanup thread is now woken when the last sender closes, so it ends at once after Stop. Administrator 350, console 74, scripts 61, frontend 507, Control Plane desktop 8, type check, lint (0 errors), docs, production build (index 432,430 B), naming, Python 3.11 (552 files).

### Console naming (21 December 2026)
- The Control Plane is installed per environment (DEV, QA, PRE, PROD), so the console section formerly labelled "PRODUCTION" is now **RUN & DELIVER**, and its "Production runtime" view is now **Rollouts & alerting**. Earlier sections of this report keep the old names. Internal view ids and API paths (`/api/production/*`) are unchanged.
