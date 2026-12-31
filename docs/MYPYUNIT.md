# MYPYUnit automated flow testing

Open **Runtime → MYPYUnit** on the Studio ribbon, or choose **Run → MYPYUnit** from the menu. In **Visual editor**, add or duplicate a case, choose its task and expected status, and fill in Start input. Use **Edit fields** or **Edit items** to build nested payloads with typed values, or **Edit as JSON** to paste a whole message. For XSD-based Start inputs, select XML and paste the XML document. Expand **Mocks** to select activities by name and return data, raise a fault or define an ordered sequence of outcomes. Expand **Assertions** to check exact output, field values, or whether a field is present. A field path such as `/orders/0/id` points to the first order's ID. **Invocation counts and order** verifies skipped branches, retries and paths into called tasks.

**Save in project** stores the suite under **Suite name**. Use Studio **Save** to write the project, then open it from the **Tests** folder of Project Explorer, or select it from **Project suite** in MYPYUnit. You can keep up to 32 named suites in a Studio project folder, exported project JSON or `.mpackage`. Open an existing suite to update it or enter a new name to save a copy. **Remove saved suite** removes the project entry. You can keep unfinished cases and check them with **Validate suite** before CI. Use synthetic fixture values because test inputs and mocks are stored in the source project. Production deployment and Python runtime archives exclude the suites.

**Suite JSON** opens the same suite as text for reviewing or pasting existing definitions. Use **Load a suite** to open a standalone file. Studio keeps an edited draft when you close and reopen MYPYUnit in the same project tab. Use **Save suite** to download a standalone JSON copy.

Use **Validate suite** to check case definitions, references and Start contracts without running the flow. Select the environment and execution mode, then choose **Run suite**. Expand **Cases to run** to select a subset. **View results** jumps to the duration, result and activity coverage for each execution. A failed case names the activity and the reason, or the fields that differ. **Actual output** shows what the task returned; **Use as expected output** accepts it. **Add the missing mocks** adds an empty mock for every activity that needs one, so you only fill in what each system returns. **Rerun failed cases** retries only the failed case and mode combinations and keeps the other results in the report. Use **Download results** to save the report.

## Record, generate and measure coverage

Choose **Record & generate** in the MYPYUnit editor to build cases without writing JSON:

1. **Record a case from a live run** — pick the task, enter its input (or choose **Use input from last Studio run** after a Studio Run or Debug), tick the live-run confirmation and choose **Run and record**. The task runs once, like Studio Run, in the selected environment. Every connector call (HTTP, JDBC, messaging, files and other activities that MYPYUnit cannot run in isolation), and every step whose result changes with the time, is recorded as a mock, including retries and faults as a sequence. The task result becomes `expected`, timestamps, UUIDs and run IDs go into `ignorePaths`, and `verify` pins how often each activity ran (`0` for branches that did not run). Review the case, then **Add case to suite**. The case then runs offline in Run, Debug and CI Engine Python. A failed run produces an `expectedStatus: "failed"` case. Recorded responses are stored in the project when you save the suite, so check them for sensitive data. Record works for tasks that begin with a Start activity.
2. **Generate cases from the Start schema** — pick a task with a Start JSON Schema or XSD and choose **Generate cases**. Valid inputs (required fields only, lower and upper boundaries, schema example, nulls where allowed) become cases that must complete; invalid inputs (missing required fields, wrong types, values out of range, empty or longer than `maxLength`, nulls where not allowed) become `input_rejected` cases for Subtasks. Select the cases to keep and **Add … to suite**.

In **Assertions → Check exact output**, **Ignore volatile fields** lists JSON Pointers to leave out of the exact comparison; `*` matches any key or array row, for example `/items/*/updatedAt`. **Suggest timestamps and IDs** fills it from the expected output.

After **Run suite**, **Coverage** shows for each task under test which activities ran (runs and case numbers), which Catch and error-path activities were reached and which transitions were exercised. Tick **Show only what the suite did not exercise** to find gaps. A transition counts when both of its activities ran in the same case; tick **Trace invocations (exact coverage)** on a case so success and error routes are told apart exactly.

Mocks, recordings and suites are Studio and CI test data only. Studio Run, deployment packages and the exported Python engine never read them. Studio Debug uses a suite's mocks only when you choose it under **Debug with mocks** in Execution Setup; see [Debugging](DEBUGGING.md#debug-with-mocks).

Open **Samples → MYPYUnit** to browse test examples by topic. Select **Try in MYPYUnit** to create a fresh editable copy of the project and load the selected cases in MYPYUnit. Choose **Run suite** when ready. The cards cover exact output, field and invocation assertions, mock success and fault paths, retries, subtasks, loops, JSON and XML input contracts, expected failures, deadlines and isolation checks.

Open **Structured mock response** to edit a nested mock and assert an item inside its array. **Retry recovery and order checks** shows how to configure fault details and successive outcomes. **Array items and missing fields** demonstrates checking an indexed path and asserting that a later item is absent.

The **Rejected input** examples pass when Start rejects invalid JSON or XML before any activity runs. The exhausted sequence, mismatched field, deadline and isolation examples deliberately produce failed tests. Use **Failure reports and reruns** to see a passing case beside a failed case, then rerun the failed execution and download the combined report. Use **Save suite** to take the cases loaded by a card into CI.

See the [MYPYUnit sample case index](../frontend/public/help/index.html#mypyunit-sample-catalog) for the cases and task names behind every card. Use **MYPYUnit Order Routing** as the passing CI example. That project and its separate suite JSON are listed in the CI command below. The workbench is a teaching suite and includes intentionally failing cases.

## Resilience Lab

Select a successful case with a fixed output mock called once. The lab skips mocks explicitly checked as unused or called repeatedly. Select one fault or **Test all 7 fault profiles** for connection loss, timeout, 429, 502, 503, 504 and 403. These are injected faults with a type and code. They do not contact the service.

The preview uses the activity retry policy and selected environment. For dynamic budgets, enter the expected retries for the selected fault. **Test every failure count** adds recovery tests up to the smaller of the selected count (1–5) and the applicable budget. Excluded faults and disabled retries produce a single failed attempt without a recovery case. Recovery keeps the baseline checks and verifies the successful response after the faults. Choose **Must not run during outage** to check that a success activity is skipped.

**Required outage activity** checks that the selected activity runs once after the last fault. **Expected outage behavior** checks the final outcome of the entry task independently. For a publish failure in a subtask, select the Router catch activity, choose **Task fails** if the handler rethrows, and select the Router confirmation under **Must not run during outage**. For a graceful fallback, choose **Task completes** and optionally enter the entire expected JSON result, such as `{"accepted":false}`. Leave the result blank to skip output comparison.

Use a baseline without injected faults. If the retry count depends on a deadline or circuit breaker, enter the number of expected retries for eligible faults. The lab still respects known exclusions. If the fault filter itself cannot be resolved, test each profile separately.

**Simulate waits for mocked retries** sets `simulateRetryDelays` on each case. The runtime calculates backoff and applies elapsed limits, then records the scheduled seconds on each traced retry without sleeping. Execution duration shows actual elapsed time. Clear this option to exercise wall-clock waits with an appropriate timeout. Real connector errors always use normal delays.

## AI-generated suites

AI Build automatically saves **AI Resilience Lab** for supported Router designs. Expand the suite in the AI Build preview to review the cases. After applying the design, open **Runtime → MYPYUnit → Project suite → AI Resilience Lab** and choose **Run suite**. For CI use `--project-suite "AI Resilience Lab" --mock-only`.

The healthy case checks the call sequence into Main and its subtasks. Failure cases enter a real child task and inject a fault at Start or a mocked dependency. Checks cover skipped downstream work, Catch and Rethrow in order where generated, and zero source confirmations on processing failure. Successful delivery and retry recovery must confirm once when the source uses confirmation. A separate case fails the confirmation itself after delivery. Filtered and rejected business messages with generated fixtures check confirmation without publication.

Restricted retry policies exercise exhaustion, recovery on the final allowed attempt and an excluded fault. Unrestricted retries use a representative connection error. Tests simulate retry waits and mock connector operations. They cannot prove broker settlement or prevent duplicate delivery.

### Custom handlers and retry properties

Try this AI Build requirement in a new project.

> Receive orders from Kafka topic orders.in. Parse JSON. Send to GCP Pub/Sub topic orders.out. Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff. Use retry properties. Limit retry time to 50 seconds. On error log and return a fallback.

**Use retry properties** adds typed `publication.retry*` defaults to each environment. The tests capture the generated defaults, so changing a value later can surface a regression. With this deadline, 15 and 30 seconds fit, but the next 60 seconds exceed the limit. The fallback completes with `{"accepted":false}` and bypasses the success confirmation. For HTTP the fallback uses a 503 response. Use **On error log and rethrow** instead to expect task failure.

The lab follows explicit error transitions before ordered Catch activities. It checks linear log, fallback, throw and rethrow paths. A child failure reaches the calling task as a task execution error. The generator resolves direct property references and known fixture paths without evaluating arbitrary expressions. Review planning notes for conditional handler branches, missing properties, circuit or jitter timing uncertainties and suite limits. Use the manual lab for additional expectations.

AI Build saves **AI Router checks** in the generated project. Select the suite after applying or run it in CI with `--project-suite "AI Router checks" --mock-only`. Appending another design allocates a unique suite name and rebinds its task references. These are isolated routing tests. Review their synthetic responses and add business assertions before using them as release gates.

For generated per-record delivery, run **AI Delivery checks** to exercise empty, single, exact and partial batches, missing paths and object inputs. With retries disabled, a second-send failure also checks that processing stops before the third send. **AI Failure checks** injects faults into eligible parsers, mappings and senders on accepted routes. It checks that the Router catches and rethrows the fault and skips success confirmation. For eligible single-send routes, **AI Retry checks** tests recovery on the last allowed attempt for each requested fault and immediate failure for a fault outside a restricted list. Generated retry tests simulate waits. Select each suite separately in Studio or pass its name to the same CI command. These tests use synthetic inputs and mocked connectors. Compare real transformation values using a representative mapping preview and test broker delivery independently.

## Resilience Lab walkthrough

Open **Samples → MYPYUnit → Resilience Lab → Try in MYPYUnit**. Choose **Resilience Lab** in the editor, keep one failure and the **Unavailable** fallback, then select **Create three test cases** and **Run suite**. The execution paths show the first lookup succeeding, a failed lookup recovering on attempt two, and repeated failure taking the fallback. Reopen the lab, select all seven profiles and choose Accepted as the activity to skip during outages. Generate 15 cases and run both modes for 30 executions.

For your own flow, choose a completed case with a fixed output mock that runs once per request. Save edits before generating a new suite. The lab keeps the other mocks and uses the flow’s existing retry settings. Recovery checks the successful mock response and any original task result checks. A sustained outage must reach the selected activity and complete, or fail the task if you choose **Task fails**. Add assertions for your business-specific fallback result. Save the scenarios in the project to run them in CI.

Generated cases set `traceInvocations` to true. Studio and CI report the first 100 activity attempts in entry order with their outcomes. Concurrent activities may overlap. The trace contains identifiers and outcomes only. Counts cover the entire execution.

## Suite format

| Field | Purpose |
| --- | --- |
| `cases` | Array of 1–100 cases. |
| `name`, `timeoutSeconds` | Optional display name and per-execution deadline. Studio defaults to five seconds per execution, caps requested values at 30 seconds and returns finished results after its 60-second suite deadline. CI caps the case at its `--timeout` value. |
| `task`, `input` | The task ID and optional JSON input object. |
| `inputFormat`, `validateInput` | Set `inputFormat: "xml"` to use XML text against the selected Subtask Start XSD and root. Set `validateInput: true` to validate object input against the Subtask Start contract before execution. |
| `expected`, `expectedStatus` | Check exact JSON output with `expected`, check selected fields with `assertions`, or use `expectedStatus: "failed"` for a job that must finish in failure. Use `expectedStatus: "input_rejected"` to require the Subtask Start contract to reject the fixture. |
| `ignorePaths` | Optional list of up to 100 JSON Pointers removed from both the actual and the `expected` output before comparing them. A `*` segment matches every key or array row. Requires `expected`. |
| `traceInvocations` | Set `true` to report each activity attempt and its outcome (first 100). Coverage then separates success and error routes exactly. |
| `mocks` | Use `{task, activity, output}` or `{task, activity, fault}` for a fixed response. Use `{task, activity, sequence}` to provide one outcome per attempt. A fault needs `message` and can include `type`, `code` and object `details`. A sequence fails if it runs out of outcomes. Set `repeatLast: true` to repeat the final outcome. |
| `verify` | Optional `{task, activity, times}` entries. `0` asserts that a branch or activity was skipped. Retries each count as a separate invocation. |
| `verifyOrder` | Supply at least two `{task, activity, attempt}` entries in the required invocation order. Omit `attempt` to check the first invocation. Use it for ordering across tasks or retries. |
| `assertions` | Check a JSON Pointer with exactly one of `equals`, `exists`, `contains`, `matches`, `range` or `type`. The default `on` is `result`. For `input`, `output`, or `fault`, provide `task` and `activity` IDs and optionally a one-based `attempt`. Use `on: "log"` to check the job log. |

| Check | Passes when |
| --- | --- |
| `equals` | The value equals the given JSON value. |
| `exists` | `true`: the path is present. `false`: the path is missing. |
| `contains` | Text contains the given text, an array contains an equal item, or an object has the given key. |
| `matches` | Text matches the regular expression (up to 512 characters, searched anywhere in the text; use `^…$` for the whole value). |
| `range` | A number is within `{min, max}`. Either bound may be omitted; both are inclusive. |
| `type` | The value has the type `string`, `number`, `integer`, `boolean`, `object`, `array` or `null`. An integer also passes `number`. |

A log assertion such as `{"on": "log", "level": "WARN", "contains": "retry"}` passes when the job logged an entry at that level whose message contains the text. Use `matches` for a regular expression, omit `level` to accept any level, and set `exists: false` to require that no such entry was written. `WARNING` is treated as `WARN`.

Invocation counts and order can serve as the entire assertion for a case. `verifyOrder` checks the entry order of the listed attempts. Unlisted activities may run between them. Use ordered checks where the flow guarantees that order. Concurrent branches can start in a different order on another run.

An `input_rejected` case checks the Start contract even if you omit `validateInput`. Studio and CI record the pre-execution result alongside the other cases. If Start accepts the fixture, the case fails and the flow stays unexecuted. The check uses the project's selected JSON Schema or XSD and needs no mocks or output assertions. You can use `verify` with `times: 0` to explicitly assert that an activity was skipped.

Each case gets a new runtime and application-variable state. Mock outcomes pass through activity retry and error policies. Activities that only work in memory run for real: Start, End, synchronous Call Sub Task, Catch, Throw, Log, Assign, DataCompose, Script Transform, and parsing, rendering, checking, signing or splitting a message (JSON, XML, data, YAML, EDI, HL7, copybook). Everything that reaches a file, network, broker, database or store needs a mock, and so do starters, stylesheet transforms, streaming, and Python or Java code. For a flow that starts with a message, mock its starter with the message it receives. JDBC transaction loops require a live CI run because the loop owns a connection outside individual activity calls. Debug suites run called subtasks to completion.

`input` assertions observe the payload entering an activity, before Input mappings are applied. `output` checks the value returned by that activity attempt. Use `fault` to check the `type`, `code`, `message` or `details` of a fault handled by retry or an error transition. The final `result` is the completed task output. An empty pointer selects the entire value. Escape `/` as `~1` and `~` as `~0` inside field names. With concurrent work, mock sequences and numbered assertions follow attempt entry order. Use separate activities or fixed mocks for branches without a guaranteed ordering.

Coverage lists the task and activity IDs reached and the number of attempted invocations. Mocked activities are marked. Coverage describes execution at the activity boundary. A test that mocks a connector verifies its use in the flow, while a separate live test exercises the connector implementation.

## Run in CI

From the repository root, using the Python environment with MINA’s backend dependencies installed:

```powershell
python scripts/ci/test-project.py path/to/studio-project --project-suite "Order routing" --mock-only --report mypyunit-results.json --junit mypyunit-results.xml
```

The project path can point to its folder, exported JSON or `.mpackage`. In a folder, the suites are read from its `tests` files. Give the suite name as displayed in Studio. Standalone suite files still work as a second positional argument:

```powershell
python scripts/ci/test-project.py frontend/public/samples/mypyunit-order-routing.json frontend/public/samples/mypyunit-order-routing-suite.json --mock-only --report mypyunit-results.json --junit mypyunit-results.xml
```

The command runs every case in Run, Debug and Engine Python and exits nonzero on failure. Use `--validate-only` to check the suite without packaging or running a flow. Use `--environment` to select a project profile and `--timeout` for the per-case time limit. Repeat `--mode run|debug|engine` or `--case N` to run a selection. The EAR workflow takes a saved suite name in `project_test_suite` or a standalone file path in `test_suite`. It uploads JSON and JUnit reports as `mypyunit-results`, including when a case fails. Use `--mock-only` for isolated ad hoc CI suites. Without it, point any live connectors or files at QA resources. Reports, also those downloaded in Studio, omit actual payloads and connector logs.
