# Engine Python export

In **Package → Archive format**, select **Engine Python archive (.pympkg)**. Choose **Export** to save a file or **Deploy** to send it to Control Plane. Save the project to carry the selection to another workstation. MINA, ZIP, compressed TAR and EAR packaging are unchanged.

The archive runs the same engine files as Studio Run and Debug. There is no second implementation of an activity.

Studio uses one Python engine for new builds. Saved selections and API requests using `python` or `python-direct` resolve to `python-engine`. All return `pythonSource.mode = engine` with the standard `.pympkg` filename. Update CI file patterns that expect a `-direct` suffix.

Rebuild from the Studio project and run `python orders.pympkg --check` on the destination. Engine Python bundles the workflow engine and requires dependencies such as Pydantic, HTTPX and lxml. Kafka uses `confluent-kafka`. Install the packages reported by preflight, including any vendor drivers. Existing archives are unchanged.

The archive contains readable Python task modules, a Control Plane manifest and legal notices. It does not need a Studio checkout. The engine evaluates mappings, branches, loops and fault handlers at runtime. It does not generate independent per-task Python state machines.

### What becomes Python

| Part of the project | In the archive |
|---|---|
| Tasks, activities, transitions, loops, Sub Task properties and task variables | Python code in `application/tasks/` |
| Connections, schemas, functions and environment profiles | Python objects in `application/project.py`. Schema text and mapping expressions stay as text that the engine evaluates |
| The engine and the connectors the project uses | Python modules in `application/engine/` |
| Python Invoke with inline source, or one selected `.py` file | Included |
| Java Invoke with inline source, or one `.java` file with no other Java files beside it | Included as Java text. Needs a JDK on the server |
| Python packages (`.zip`, `.whl`, folders), JAR and `.class` files | Not included. `--check` reports a missing file |
| SAP, JMS/EMS/JBoss MQ and Oracle or SQL Server over JDBC | Use the MINA Java bridge and vendor drivers on the server |
| Secret values | Never included. Supply them at deployment |

A selected `.py` or `.java` file also stays outside the archive when its path
uses an environment property, it is over 1 MB, or its text contains `${` or
`__file__`. The export then lists its path as a required file.

The export lists third-party libraries that inline or included Python imports at
the top of the source or inside the selected function, and `--check` tests them.
Imports inside `try` are treated as optional. The export stops when inline Python
has a syntax error and names the activity and line.

The standard `.mpkg` and `.ear` exports remain available. Python archives require separately licensed vendor drivers where the underlying connection needs them (for example SAP JCo or JMS/EMS). A Python source package does not replace those vendor libraries.

## Migrating an existing deployment

Engine Python is the only Python export. The old generator and its separate connector runtime have been removed. Compatibility names are input aliases only. An existing archive keeps the code it shipped with. Rebuild from the saved Studio project to upgrade.

1. Select **Engine Python archive (.pympkg)**, confirm the entry tasks and environment profiles, and export to a new file. Keep your previous artifact until the deployment is verified.
2. Run `python orders.pympkg --check` using the same account and Python environment as the service. Install the reported dependencies. For Kafka use `confluent-kafka`. Rebuild the Java bridge for client-acknowledged JMS flows.
3. Run a representative task with `python orders.pympkg --task main --input '{}'`. Use `--raw-output` to preserve a scalar or list instead of the normal result envelope. From Python use `application.main.run_task` or `application.registry.TASKS`. Imports from old private runtime modules must be migrated.
4. Check successful replies and failure redelivery before switching traffic. For client acknowledgement, use Confirm Message after downstream processing succeeds or Reply for a pending JMS request.
5. Upload the new file to Control Plane, select the environment, start the deployment and verify the listener and execution logs. Older benchmark tables describe the builds measured at the time.

## Deployment overrides and shutdown

A setting can come from several places. The first one that has it wins.

1. `--set name=value` on the command line
2. `MINA_SECRET_VALUES`, then `MINA_SECRET_FILE`
3. The environment variable `MINA_PROP_<name>`
4. The packaged profile that `MINA_ENVIRONMENT` or `--environment` selects

To change one field of a shared connection, use `resources.<connection ID>.config.<field>` as the name.

Use a UTF-8 JSON object in `MINA_SECRET_FILE` or `MINA_SECRET_VALUES`. Inline values take precedence over the file, followed by individual environment variables and packaged defaults. `MINA_SECRET_FILE` accepts a path that starts with `~`. An empty `MINA_ENVIRONMENT` selects the default environment. Run `python orders.pympkg --check` before activation. Preflight validates the override object even when the application has no file references. The generated `application.config.deployment_overrides(file, inline)` helper uses the same rules.

Engine Python releases unsettled deliveries before retrying a failed listener job. Consecutive failed message jobs wait 1, 2, 4, 8, 16 and then 30 seconds between attempts. Successful processing resets that delay. Activity retry settings still govern retries within each job. Native IDoc listeners support multiple workers. Broker-backed IDoc and RFC listeners use one receive loop per starter.

Successful finite command-line runs wait for spawned work to finish. Failure or cancellation of the application cancels and joins pending background jobs before the event loop exits.

A stopping engine waits for running jobs, including spawned Sub Tasks, for `MINA_SHUTDOWN_GRACE_SECONDS`
(30 by default). The generated Kubernetes, systemd and Docker files allow 15 seconds more before they end the
process.

- A cron timer started locally with **Run once immediately** runs once and then waits for the next cron time.
- A cron run that falls due while the starter is paused is skipped, not run late.
- An HTTP connection that sends no complete request head within the idle timeout is closed.
- A replayed failed job gets decimals, dates, times, UUIDs and bytes back with their original type.
- `--batch-file` with `--resume` continues a batch that was interrupted and skips the finished lines.

## JMS and EMS request and reply

Rebuild the Java bridge with the runtime and install the matching bridge and provider client libraries on each worker. Run the archive preflight on that worker. A successful preflight does not check broker permissions. Allow the requester to consume from its reply destination and the responder to send there.

1. In Request Reply, set the request destination and **Request timeout (ms)**. Select **Use temporary reply destination** for a private queue. Otherwise specify a shared reply queue or leave it blank for a private queue. Each concurrent request on a shared queue needs a unique correlation ID. MINA generates one if omitted.
2. Branch on `received`. A timeout returns false and an empty body. The broker may still deliver the original request, so make retries idempotent.
3. In the responder use Wait Request or a client-acknowledged receiver and then Reply in the same job. Reply uses the incoming destination and correlation ID. If handling multiple requests, map the receiver's `ackId` into `requestAckId`. Reply sends the response and acknowledges that request. Do not Confirm it again.
4. For client-acknowledged deliveries without a reply, Confirm after downstream work succeeds. Unconfirmed work is released for redelivery at job exit, subject to broker policy. Sending a reply and acknowledging are separate operations. Handle duplicates if the connection fails between them.
5. Client-mode Get waits for one message and drains immediately available records up to the requested maximum. Map the entire `ackIds` list to Confirm. The broker acknowledges the session only after every handle succeeds. Leaving one outstanding can redeliver the entire batch. Use a maximum of one for requests requiring replies.

## Local Kafka performance check

With a Kafka distribution and Java installed, run the following from the repository root using the development Python environment with the Kafka client and psutil installed.

```sh
python scripts/kafka-local-qa.py --kafka-home /path/to/kafka --records 100000 --workers 4 --output-dir output/kafka-local
```

This starts a local test broker and checks unique payloads after send and receive in Run, Debug and Engine Python. Use an empty output directory. Repeat on representative infrastructure before sizing a deployment.

## Reading an Engine Python flow

Extract the archive and open `application/project.py`. Each named task builder links to a module in `application/tasks/`. In that module, read `build_task()` first. It creates named steps, connects them in the original transition order and assigns steps to loops. For example, a task might define these routes.

```python
routes = [
    success(step_receive, step_validate, id='t1'),
    when(step_validate, step_publish, condition='${last.valid}', id='t2'),
    otherwise(step_validate, step_reject, id='t3'),
    on_error(step_publish, step_report_failure, id='t4'),
]
```

Follow `make_step_publish()` to inspect the activity type, input mappings and connector settings. Static calls identify the child module beside the step. A suffix such as `_2` distinguishes steps whose names produce the same Python identifier. Original activity IDs and display names are preserved.

These functions construct the live workflow. The engine evaluates conditions and executes loops, retries and handlers when the task runs. For a breakpoint on a mapping at execution time, use Studio Debug. A breakpoint inside a step factory fires during task construction. Re-export an existing project to get this layout.

Excel Read returns the same workbook and worksheet fields in Run, Debug, and Engine Python. Use `openpyxl` for `.xlsx` files and `xlrd` for `.xls` files. If the mapping selects the workbook path at runtime, install the reader for each format the flow can receive.

**Pack ZIP Archive** combines a repeating `entries` input into a Base64 ZIP. Map a relative `entryPath` and either `textContent` (UTF-8) or `binaryContent` (Base64) for each file. Use the resulting `binaryContent` with Write File, a transfer activity, or an HTTP binary body with `application/zip`. **Unpack ZIP Archive** accepts Base64 ZIP bytes and returns each file's path, size, and Base64 content. Use For Each for downstream processing. The activities work entirely on mapped payloads. They support single-volume ZIP with Store or Deflate, default to 256 entries and 16 MiB per input/output side, and cap those configurable limits at 4,096 entries and 64 MiB. Unpack validates archive structure and CRC and rejects unsafe entry names, duplicate paths, encrypted entries, and non-regular files.

Pub/Sub uses the same authentication, custom CA, and endpoint settings in Engine Python and Studio. Set the connection to Emulator mode for local testing. A configured hosted connection keeps its authenticated transport even if `PUBSUB_EMULATOR_HOST` is present in the runtime environment. For client acknowledgement, map the receive activity's `ackId` to Confirm Message, or map individual `messages[].ackId` values when processing a batch. When the execution exits, unconfirmed deliveries are released for redelivery.

Connect multiple unconditional Success transitions from the same loop exit activity to branch after the loop. Each path runs once when the loop finishes, including when the collection is empty. Run, Debug, and Engine Python support this layout. The loop body stays skipped for an empty collection, and downstream mappings can use the outputs from each branch after they rejoin.

Use **Success with Condition**, **Otherwise** and **Error** transitions in loops as in Studio. The engine applies loop scope, retries and fault handlers.

Nested JDBC transactions need distinct shared connections. A second local transaction on the same connection fails at runtime.

**Call Sub Task** exposes an array or scalar return in its `result` field in Engine Python, matching Studio Run. Object results keep their own fields.

For Docker or Kubernetes, follow the [Container deployment guide](CONTAINER_DEPLOYMENT.md). Start an extracted archive with `python -m application.main`.

## Run it as a service

The archive has what a production server needs, next to the Python code:

| File | Use |
|---|---|
| `requirements.txt` | Packages the application needs, with the versions it accepts |
| `constraints.txt` | The exact versions, including indirect packages, that Studio had installed when it built the archive |
| `service.sh` | Runs the application in the background on Linux with your own account. No sudo and no systemd |
| `Dockerfile` | Builds an image that runs as an ordinary user, with a health check |
| `run_tests.py` | Runs the test cases saved with DataCompose steps. Present when the project has a DataCompose step |

```bash
python3 -m zipfile -e orders.pympkg orders && cd orders
sh service.sh setup
sh service.sh check
sh service.sh start
sh service.sh status
sh service.sh stop
```

Put settings in `app.env` beside `service.sh`, one `NAME=value` per line, for
example `MINA_ENVIRONMENT=prod`. Indented lines and `export NAME=value` are accepted too.
Values are used as written and never run as shell commands. Keep secrets in a file that only your account can read and name it in
`MINA_SECRET_FILE`. `start` waits until the application is up and shows the log
if it stops. `stop` lets running jobs finish. To start it after a reboot, add
`@reboot sh /path/to/orders/service.sh start` to your own `crontab -e`.

`--check` fails when Python is older than 3.11 or a package is older than the
archive accepts, and lists newer, untested versions under `warnings`. It asks only for
secrets the application reads. If a property name is calculated while a task
runs, it asks for every secret property.

A failed connection names the server, for example
`Could not connect to mq.example.com:5672: Connection refused`. User names,
passwords and URL paths are not part of the message.

## Verify an export on Linux

Transfer the complete archive to a clean directory. Use a virtual environment
with the dependencies reported by the package. Check the selected profile
before starting any listeners. Replace the example filename, profile, task ID
and small synthetic input with your own values.

```bash
python3 -m venv .venv
source .venv/bin/activate
python orders.pympkg --environment local --check
python -m zipfile -e orders.pympkg extracted
cd extracted
python -m compileall -q application run.py
python run.py --environment local --check
python run.py --environment local --task main --input '{"orders":[]}'
```

Install missing packages listed by preflight and repeat the check. A successful
check verifies dependencies. To verify routing, run accepted, unmatched and
error inputs and compare the actual outputs. Test external connectors only
against an authorized test environment. File paths, driver paths and service
endpoints must be valid on the Linux host.

Keep the generated package together. Individual task modules import other
Python modules from the export. Use
`await application.main.run_task(task_id, payload, environment_name)` after
importing `application.main`. Arrays and scalars use the Studio `result` envelope by default.
Pass `raw_output=True` or use `--task TASK_ID --raw-output` for the original array or scalar.
An object containing a field named `result` stays intact. Call Sub Task retains Studio semantics.

For Engine Python, an imported `application.tasks.task_…` module's
`await run(payload)` returns a RunResult with status, output and logs.
It uses the packaged project, connections and properties unless overridden.
Set `MINA_ENVIRONMENT` to select the packaged profile. Empty arrays, empty
strings, zero and false remain distinct. Omitted input defaults to an empty
object. Use the application entry point for normal deployments.

## File and AMQP starters

Engine Python keeps File Poller and AMQP Receive Message starter tasks
active until stopped. A File Poller takes an initial snapshot of matching paths.
Enable **Include existing files** to send those matches into the flow on the
first scan. Later scans emit the configured Created, Modified, Deleted, or All
events. An unchanged scan does not start a workflow. Each restart takes a fresh
snapshot, so enabling **Include existing files** can reprocess files left in
the directory. To map the name of the first matching file from a preceding
poll, use `${last.files.0.fileName}`. Numeric segments in these paths use
zero-based indexes.

Studio Run, Debug and Engine Python share the trigger rules for root
activities. Pub/Sub **Pull** and JMS **Wait Request** are explicit one-shot
operations. Use **Subscribe** or **Receive Message** for a continuously listening
starter. Put the event directly at the root in new tasks. The engine retains
support for existing Starter Tasks that use a Start wrapper in front of a true
listener.

The listener honors explicit `received` and `count` values and can process an
event identified only by a message ID. A scheduler with `repeatEnabled` bound to
the text `false` is a one-shot schedule in Engine Python. A cron schedule
continues to calculate its next trigger. In a managed deployment, the application
can remain idle after its one-shot starter completes.

A failed one-shot Starter Task does not stop the Starter Tasks beside it. Its
error is logged, a Data Plane lists it under Failed Jobs, and listeners stay
open. When every Starter Task has finished and one of them failed, the
application exits with code 1.

## Parallel branches and joins

Multiple eligible success transitions start parallel branches. When all branches
converge on a shared activity, Run, Debug, and Python exports wait for the branches
and execute that shared activity once. Nested forks join at their own convergence
before reaching an enclosing join. Partial joins also wait for their participating
branches: if two of three branches merge first, that intermediate activity runs
once before its result joins the third branch. An unhandled branch failure prevents the shared
continuation; Run and Python exports let sibling branches settle before reporting
the failure. Debug steps branches individually and applies the same join barrier.

Each branch retains the task input and receives its own flow value and variables.
Activity outputs remain available for explicit downstream mappings. The default
value at a join comes from the last branch in transition order, independent of
completion timing; business objects are not implicitly merged.

For example, connect Kafka and Pub/Sub branches to the same EMS activity to send
to EMS after both complete. If EMS is instead a third outgoing branch, it runs in
parallel and the common continuation waits for all three. Completion follows each
connector's settings: Kafka `waitForDelivery=true` waits for broker acknowledgement;
`false` completes after local enqueue. Regenerate deployed Python archives after
upgrading Studio's execution behavior.

Kafka receives from a broker expose message fields
including `messages[].data`, key, partition, offset and headers.
Set the key or value deserializer to JSON to map the decoded object, or Byte
Array to map its Base64 representation. A client-acknowledged receive exposes
the delivery handles for Confirm Message.

Engine-backed Python archives select connector modules from the packaged activities and loops instead of copying every engine file. All included Sub Tasks participate in selection, and JDBC transaction loops include the JDBC adapter. The exporter follows adapter imports transitively (including Java bridge dependencies and the JDBC adapter's Snowflake support). Shared scheduling, model, mapping/expression, and timestamp modules remain in every engine-backed archive. Optional connectors load only when executed; unused shared connection definitions do not cause their connector modules to be bundled. Standard JSON-based EAR archives do not contain this Python engine.

Inspect `application/capabilities.py` for the activity and loop inventory, `application/config.py` for profile and resource access, and `application/registry.py` for task IDs and starters. In a notebook, `await TASKS[task_id](payload)` returns the raw task output. Use this entry point instead of importing internal helpers from a previous package.

For an Engine Python archive, run `python exported.pympkg --task TASK_ID --input '{"key":"value"}'` on a standard Python host. No extraction or source edit is needed. Alternatively, extract the archive and use `python run.py` as a Python-script job entry point (including a Databricks Python script task); pass `--environment PROFILE` when multiple profiles are packaged, and `--task TASK_ID` for a single task. Without `--task`, the generated application runs the selected starters; receiver starters keep polling until stopped. If no environment is specified, the first packaged profile is used.

Run `python run.py --check` (or `python exported.pympkg --check`) in the target data plane before deployment. The generated preflight checks only the dependencies used by that application, returns machine-readable JSON, and exits with code `2` when a required package, Java runtime, or external project artifact is missing. The Control Plane manifest also exposes the preflight command and dependency inventory.

Use `--environment` with preflight to check the selected profile's SFTP known-hosts and client key paths. Provision those files on the target runtime before starting the deployment. HTTP/2 dependencies are included in the inventory when a packaged environment selects HTTP/2 through a property.

If an FTP or FTPS download stops at its configured byte limit, the client explicitly aborts the transfer so the server can release the remote file.

If an individually launched Engine Python task fails, its command-line exception includes the activity fault message.

AMQP preflight lists the client for every linked broker and selected profile. RabbitMQ AMQP 0.9.1 uses `pika`, Azure Service Bus uses `azure-servicebus` and `azure-identity`, and other AMQP 1.0 connections use `python-qpid-proton`.

RabbitMQ Send reports success after the broker confirms the publish. An unroutable message fails the activity. A blank or zero expiration leaves the per-message TTL unset. RabbitMQ Get and Receive with Client acknowledgement keep the delivery in the execution until Confirm Message or Dead Letter. Exiting the execution with an unsettled delivery releases it for redelivery. A mapped settlement-token reference is carried in the archive so the workflow can use it at runtime.

For HTTP, REST and SOAP starters, an unhandled failure returns HTTP 500 by default. Set `MINA_FORWARD_HTTP_STATUS=1` to propagate an uncaught upstream HTTP client or server status without exposing its body. Explicit error transitions and response activities take precedence.

`python run.py --list-tasks` prints the ID, name and kind of every task, and what each Starter Task starts on.

### Check connections and settings before going live

`python run.py --check-connections --environment PROFILE` opens a connection to every server that the packaged tasks use and prints the result as JSON. It does not sign in, send a request or read data. A connection that starts with TLS (HTTPS, LDAPS, Kafka with SSL and so on) also completes the handshake, so an untrusted certificate is reported, and the days left on a valid one. Kafka bootstrap servers and EMS server pairs stand in for each other: if only some answer, the connection is `degraded`. SQLite files, in-memory connections, connections no task uses and addresses the application itself listens on are `skipped` with the reason. Exit code 2 means that a server could not be reached. `--timeout-seconds` (default 5) is the longest wait per server. A URL typed directly into an activity instead of a shared connection is not checked, and TLS of EMS and JMS brokers is not, because Java does it with its own trust store.

`python run.py --show-config --environment PROFILE` prints the value that every property and connection setting ends up with, and whether it is `packaged`, from an `environment` variable or a `secret`. Passwords, tokens and everything supplied as a secret are masked. `unusedOverrides` names the `MINA_PROP_` variables and secret names that match nothing in the application, which usually means a spelling mistake.

To override a property for one run, use `python run.py --set api.port=9090`; repeat `--set` for more. It wins over `MINA_SECRET_*` and `MINA_PROP_*` and refuses an unknown name or a value of the wrong type. Do not put secrets on the command line, because other users of the machine can see it.

Limit each job with `--job-timeout SECONDS` or `MINA_JOB_TIMEOUT_SECONDS` (default: no limit). A job over the limit is stopped and fails with `JOB_TIMEOUT`, which names the running step; an HTTP caller gets status 504. Background Sub Tasks are not limited. Use `--correlation-id` to trace one `--task` run, and `--version` to see what is deployed.

`run.py` refuses an option it does not know, in every mode including `--check`, with exit code 2. A misspelled `--environment` therefore never checks the wrong profile. In a CI/CD environment file, `replicas` must be a whole number from 0 to 999.

### Run one task with input from a file or a pipe

`--input-file order.json` reads the task input from a file and `--input-file -` reads it from standard input, which avoids quoting JSON on the command line:

```powershell
Get-Content order.json | python run.py --task TASK_ID --input-file -
```

### Run one task over a file

`python run.py --task TASK_ID --batch-file orders.jsonl --output-file results.jsonl --concurrency 8` runs the task once for every line of a JSON Lines file. Each result line has the input `line` number, a `status` (`completed` or `failed`) and the `output` or the `error`, in the order of the input. Blank lines are skipped. A failed line, or a result that JSON cannot hold, does not stop the others; the exit code is 1 if any line failed, also when it failed before a `--resume`. A slow line does not hold up the others: up to 16 finished results for each parallel line wait for it. Without `--output-file` the results go to the console. The output file is replaced if it exists. The task performs its real external writes, so running a file again repeats them.

Results are written in the order of the input. A result that is ready before an earlier line is kept in `results.jsonl.waiting` until its turn, and the file is removed at the end. Add `--resume` to continue a run that was stopped: lines that already have a result in one of the two files are not run again. A line that was still running when the application stopped runs again, so use tasks that can safely repeat.

### Health checks

Set `MINA_HEALTH_PORT` to let a container platform or load balancer check the application. `GET /live` returns 200 while the application responds. `GET /ready` returns 200 once every starter runs and its HTTP listeners are open, and 503 before that and during shutdown. A starter that keeps retrying its broker does not make the application unready; the answer counts it in `startersRetrying`. The port listens on `127.0.0.1`; set `MINA_HEALTH_HOST=0.0.0.0` for probes from outside the container. The answers have no authentication and contain only counts and Starter Task IDs. Keep the port on `127.0.0.1` or a private network. Use a port that no listener uses.

`GET /metrics` on the same port returns Prometheus text: jobs completed and failed per Starter Task, refused requests, open circuit breakers, jobs in flight and readiness.

### Exit codes

| Code | Meaning |
|---|---|
| 0 | Finished, or stopped normally |
| 1 | A task or a line of a batch failed |
| 2 | Wrong option, missing setting or package, or a server that cannot be reached |
| 3 | A qualification gate failed |
| 4 | A replayed job failed again |

### Find out why a job is slow

- `python run.py --task TASK_ID --timings` prints a table of the slowest steps to stderr, with the number of runs, the failures, and the average and longest time.
- `MINA_SLOW_STEP_SECONDS=30` writes a warning while a step is still running after 30 seconds, so a call that hangs is visible before it ends. The warning is repeated each time the running time has doubled.
- `GET /jobs` on the health port lists the jobs in work with their current step and age. It holds names, never message data, and answers only clients on the same machine.
- Up to 32 blocking calls (database, HTTP, SAP, files, custom Python) run at the same time, or CPUs + 4 if that is more. Raise it with `MINA_WORKER_THREADS` when many jobs wait for slow servers.

`print()` in a custom Python step goes to stderr when the application prints a result as JSON, so the result stays readable for other programs. `sys.exit()` in a custom Python step fails that step and does not stop the application.

When a custom Python step exceeds its **Timeout**, or its job is stopped, MINA ends the code. A loop ends at once. A blocking call, for example a socket read without a timeout, ends when that call returns; until then it uses one of the worker threads. Set timeouts in your own network calls.

The log shows the address of an HTTP request without the values of its query parameters, because they can hold API keys.

For qualification, run `python run.py --qualify-task TASK_ID --iterations 1000 --concurrency 10`. This invokes the actual task, including its external writes. Use dedicated QA connections. The run continues until both the iteration count and optional `--duration-seconds` minimum are reached. Optional gates are `--max-error-rate` (fraction from 0 through 1), `--max-p95-ms` and `--max-memory-growth-mb`. The JSON report includes throughput, errors, latency percentiles and traced Python memory. A failed gate exits with code 3.

Real connectors require runtime provisioning, not source edits. Set `MINA_JAVA_BRIDGE_HOME` to the installed Java bridge directory containing `classes`, and `MINA_DRIVER_HOME` to a directory containing `sap/` and/or `jms/` licensed vendor JARs. Rebuild the bridge from this source before deploying client-acknowledge JMS flows. Place the SAP JCo native library in the SAP driver directory or on the platform native library path. A Java runtime must be available via `MINA_JAVA` or `PATH`. Depending on the generated preflight inventory, install `confluent-kafka`, `google-cloud-pubsub` and `google-auth`, `openpyxl`, `paramiko`, `snowflake-connector-python`, `pika`, or `azure-servicebus`. Provide connection URLs, credentials, and target-network access through the selected environment profile or environment variables. Missing packages and artifacts are reported before application startup.

Engine Python Pub/Sub Pull exposes each message's ID, publish time, data,
attributes, and acknowledgement ID. The first message also populates the
activity's named output fields.

Test with representative payloads, concurrent jobs and the intended connectors before deployment.

### Messages in progress when the application stops

MQTT Receive with **Auto** acknowledges a message when it arrives. A message whose job did not finish before
the stop is lost. Use **After job succeeds** when that matters. See
[Retries, error handling and circuit breakers](ACTIVITY_RESILIENCE.md).

## State and custom code

- **Durable state:** receipts, watermarks, message stores and SAP transaction IDs are files in `MINA_DATA_DIR`, or in `~/.mina` when it is not set. Keep this folder when you install a new version. Several instances of one application need shared storage. See [State stores](ENVIRONMENT_VARIABLES.md#state-stores).
- **Application variables and the in-memory cache** belong to one process and are empty after a restart.
- **Python Invoke** runs inside the application with the rights of its account. **Java Invoke** and **External Command** run as separate processes with the same rights. None of them is a sandbox. Review custom code before you deploy it, and run the application with an account that has only the rights it needs.

## Native and Java database prerequisites

Generated archive checks identify the selected JDBC adapter and connection mode.
SQLite uses Python's built-in driver. PostgreSQL requires `psycopg`, MySQL/MariaDB
requires `pymysql`, native Oracle requires `oracledb`, native SQL Server requires
`pyodbc`, DB2 requires `ibm_db_dbi`, Databricks requires `databricks.sql`, and
Snowflake requires `snowflake.connector`. The checks provide corresponding pip
installation commands; native libraries and licensed vendor drivers may require
separate provisioning.

Oracle and SQL Server in Java/JDBC mode declare Java/driver prerequisites rather
than requiring their native Python adapter. Native-only flows do not acquire a
Java prerequisite. Declared environment-property driver choices are considered
when generating checks.

Archives containing JDBC retain the Snowflake adapter helper so a native
Snowflake JDBC selection has its implementation even without a separate Snowflake
activity. This does not bundle the vendor connector or credentials. See the
HTTP/database resource verification guide for the archive regression checks.
