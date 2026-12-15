# MYPYUnit automated flow testing

Open **Runtime → MYPYUnit** on the Studio ribbon, or choose **Run → MYPYUnit** from the menu. Load a suite or paste its JSON. Select the environment and execution mode, then choose **Run suite**. Studio shows the duration, result and activity coverage for each execution. Use **Rerun failed cases** to rerun those cases in the selected modes, **Download results** to save the report, or **Save suite** to keep the JSON in source control.

Open **Samples → MYPYUnit** to browse test examples by topic. Select **Try in MYPYUnit** to create a fresh editable copy of the project and load the selected cases in MYPYUnit. Choose **Run suite** when ready. The cards cover exact output, field and invocation assertions, mock success and fault paths, retries, subtasks, loops, JSON and XML input contracts, expected failures, deadlines and isolation checks.

The rejected input, exhausted sequence, mismatched field, deadline and isolation examples deliberately produce validation messages or failed tests. Use **Failure reports and reruns** to see a passing case beside a failed case, then rerun the failed case and download the report. Use **Save suite** to take the cases loaded by a card into CI.

See the [MYPYUnit sample case index](../frontend/public/help/index.html#mypyunit-sample-catalog) for the cases and task names behind every card. Use **MYPYUnit Order Routing** as the passing CI example. That project and its separate suite JSON are listed in the CI command below. The workbench is a teaching suite and includes intentionally failing cases.

## Suite format

| Field | Purpose |
| --- | --- |
| `cases` | Array of 1–100 cases. |
| `name`, `timeoutSeconds` | Optional display name and per-execution deadline. Studio defaults to five seconds per execution, caps requested values at 30 seconds and returns finished results after its 60-second suite deadline. CI caps the case at its `--timeout` value. |
| `task`, `input` | The task ID and optional JSON input object. |
| `inputFormat`, `validateInput` | Set `inputFormat: "xml"` to use XML text against the selected Subtask Start XSD and root. Set `validateInput: true` to validate object input against the Subtask Start contract before execution. |
| `expected`, `expectedStatus` | Check exact JSON output with `expected`, check selected fields with `assertions`, or use `expectedStatus: "failed"` for a job that must finish in failure. |
| `mocks` | Use `{task, activity, output}` or `{task, activity, fault}` for a fixed response. Use `{task, activity, sequence}` to provide one outcome per attempt. A fault needs `message` and can include `type`, `code` and object `details`. A sequence fails if it runs out of outcomes. Set `repeatLast: true` to repeat the final outcome. |
| `verify` | Optional `{task, activity, times}` entries. `0` asserts that a branch or activity was skipped. Retries each count as a separate invocation. |
| `assertions` | Check a JSON Pointer using `equals` or `exists`. The default `on` is `result`. For `input`, `output`, or `fault`, provide `task` and `activity` IDs and optionally a one-based `attempt`. |

Each case gets a new runtime and application-variable state. Mock outcomes pass through activity retry and error policies. Studio runs control activities such as Start, End, synchronous Call Sub Task, Catch, Throw and Log, plus in-memory DataCompose with inline JSON contracts. Mock connector starters, file operations, stylesheet transforms and other activities outside that set. JDBC transaction groups require a live CI run because the group owns a connection outside individual activity calls. Debug suites run called subtasks to completion.

`input` assertions observe the payload entering an activity, before Input mappings are applied. `output` checks the value returned by that activity attempt. Use `fault` to check the `type`, `code`, `message` or `details` of a fault handled by retry or an error transition. The final `result` is the completed task output. An empty pointer selects the entire value. Escape `/` as `~1` and `~` as `~0` inside field names. With concurrent work, mock sequences and numbered assertions follow attempt entry order. Use separate activities or fixed mocks for branches without a guaranteed ordering.

Coverage lists the task and activity IDs reached and the number of attempted invocations. Mocked activities are marked. Coverage describes execution at the activity boundary. A test that mocks a connector verifies its use in the flow, while a separate live test exercises the connector implementation.

## Run in CI

From the repository root, using the Python environment with MINA’s backend dependencies installed:

```powershell
python scripts/ci/test-project.py frontend/public/samples/mypyunit-order-routing.json frontend/public/samples/mypyunit-order-routing-suite.json --mock-only --report mypyunit-results.json --junit mypyunit-results.xml
```

The command runs every case in Run, Debug, Direct Python and Engine Python and exits nonzero on failure. Use `--environment` to select a project profile and `--timeout` for the per-case time limit. Repeat `--mode run|debug|direct|engine` or `--case N` to run a selection. The EAR workflow accepts the suite through `test_suite` and uploads JSON and JUnit reports as `mypyunit-results`, including when a case fails. Use `--mock-only` for isolated ad hoc CI suites. Without it, point any live connectors or files at QA resources. Reports omit actual payloads and connector logs.
