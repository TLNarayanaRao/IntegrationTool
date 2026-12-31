# Shared recovery, event contracts, and cloud activities

## Shared message recovery

Select **PostgreSQL** as the **State backend** on Deduplicate Message,
Message Receipt, Replay Messages, and Aggregate Messages. Set
`MINA_MESSAGE_STATE_POSTGRES_DSN` on every replica that shares state. Put the
DSN in runtime secret injection. Use a dedicated database and allow the runtime
role to create and own the `mina_message_state` schema on first use.
Activities that cooperate must use the same **Message namespace**. Existing
activities continue using their SQLite files unless you change their backend.

Claims use the database clock and a transaction lock across replicas. Complete
the claim after downstream work succeeds, then acknowledge the broker.
Use stable idempotency keys for downstream writes that may be retried.

Run `python scripts/message-recovery.py list --backend postgresql --namespace orders`
to inspect failed and expired claims. Run the command with `requeue --key ORDER-123`
to make a specific key available again. The command returns metadata by default.
Use `--include-payload` when an authorized operator needs the stored payload.
Resubmit through the normal flow to obtain a fresh claim token.

## OpenTelemetry

Set `OTEL_SERVICE_NAME` and `OTEL_EXPORTER_OTLP_ENDPOINT` on the runtime to
send task and activity traces and duration metrics to an OTLP HTTP collector.
Use the signal-specific `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT` and
`OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` to override the paths.
`OTEL_TRACES_EXPORTER=console` writes local traces to stderr.

Runtime logs emitted within a span include its trace and span IDs. Kafka,
Pub/Sub, JMS/EMS, and AMQP adapters that expose message properties can pass
W3C trace headers. Explicit application headers take precedence. A batch
starts its own trace because its messages can have different parents.
Install the OpenTelemetry SDK and OTLP HTTP exporter in standalone Python
deployments where you enable telemetry.

## Event contracts

Open **Project → Event Contracts** in the ribbon. Load or paste an AsyncAPI
3.0 or 3.1 JSON/YAML document, select **Validate contract**, and review
send/receive operations, channel addresses, and message names.
**Export AsyncAPI** saves the reviewed document as JSON. Review covers MINA’s
supported operation and message model with local channel and message references.

Add **Validate AsyncAPI Message** before sending or after receiving a message.
Select the activity, then choose **Apply to selected activity** from the
reviewed contract, or set the contract and operation ID in Configuration. Specify the message name
if the operation declares several. The activity validates mapped payloads
against the selected JSON Schema and passes valid data through.
**Create CloudEvent** and **Parse CloudEvent** support structured CloudEvents
1.0 JSON. Map `source`, `type`, and optional metadata into the context
attributes, then map regular event data or binary data as Base64.
Parse CloudEvent accepts JSON text or bytes (a UTF-8 byte order mark is
ignored) and keeps decimal numbers exact. A failed AsyncAPI validation
raises `VALIDATION` listing up to ten schema errors.

## AWS S3 and SQS

The **Cloud and Events** palette includes S3 list, read, and write operations.
They use the AWS SDK credential chain. To override the region, set **AWS region**.
Read and write default to 1 MiB and allow up to 16 MiB per object. Map the
continuation token to fetch the next list page. Use the Base64 fields for binary
objects and the conditional write option to create a key only if it is absent.

**SQS Receive Message** can start a task. **S3 Event Receiver** starts a task
from direct S3 bucket notifications delivered to SQS. Configure the bucket
notification and queue permissions in AWS. Attach **SQS Acknowledge Message**
on the successful path, with the same queue URL and the received receipt handle.
Set a visibility timeout longer than the expected job and use the queue’s
dead-letter policy for repeated failures.

## HL7 over MLLP

**MLLP Receive** starts a task for each HL7 v2 message a hospital system sends.
Follow it with **Parse HL7**. Each starter needs its own port, usually 2575. A
sender keeps its connection open and waits for the answer, so its messages stay
in order. **Messages at the same time** lets different senders run in parallel.

| Acknowledge | Answer to the sender |
| --- | --- |
| After job succeeds | `AA` when the job completed, `AE` when it failed. The default |
| On receive | `AA` at once. A message is lost when its job fails later |
| By the flow | **MLLP Reply** answers, with a code or a complete reply such as a query response |

A message of a type you do not accept, or that is not HL7, gets `AR` and starts
no job. MSH-15 and MSH-16 of a sender in enhanced mode are followed. When the
runtime stops during a job, the connection closes without an answer and the
sender delivers the message again. The same message can therefore arrive twice:
put **Deduplicate Message** with `controlId` as the key before steps that must
not repeat.

MLLP has no login. Outside a trusted network, turn on **Use TLS** with a **Client
CA file**, or enter **Allowed senders**. Rejected connections and messages are
in the runtime log.

Fields of the parsed message are mapped by position: `${Parse-HL7.values.PID-5.1}`
is the family name. Repeating fields and segments are under `segments`.

## PostgreSQL change capture

Run [the database setup script](../scripts/postgres-cdc.sql) as the source
database owner and attach the trigger to authorized tables. It writes inserts,
updates, and deletes to a durable queue in the same transaction as the source
change. A rolled-back source transaction leaves no delivered change. The
trigger captures whole before/after rows. Use a distinct channel for each
consumer group.

Set `MINA_POSTGRES_CDC_DSN`. Start a task with **PostgreSQL Change Receiver**
for the channel. After downstream success, map its change ID and lease token
into **PostgreSQL Change Receipt**. Expired leases become available to other
workers. For strict ordering, use one consumer and handle retries on the
original change. This capture mode starts after trigger installation.
Initial snapshots and WAL-based capture are separate workflows.

## Saved flow tests and CI

Save a MYPYUnit JSON suite alongside the Studio project in Git. A case can
verify task output, supply mock outputs or faults, and assert invocation counts.
[MYPYUnit suite format, Studio walkthrough and reports](MYPYUNIT.md)

```text
python scripts/ci/test-project.py scripts/ci/fixtures/platform-flow.json scripts/ci/fixtures/platform-flow.mina-tests.json --environment qa
```

The runner executes each case in Run, Debug and both generated
Python formats. Mismatches and failed executions return a nonzero exit code.
Set the EAR workflow’s `project_test_suite` (a suite name saved in Studio) or `test_suite` (a standalone suite file), along with `test_environment`, to gate
packaging. Use synthetic data and isolated dependencies for tests that
perform writes or send messages.
