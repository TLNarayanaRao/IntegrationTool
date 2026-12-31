# Operations, reliability and performance

## Observability

![Signals and where they go](diagram:observability)

| Signal | Where to find it |
|---|---|
| Logs | Text or JSON (`MINA_LOG_FORMAT`), 10 MB for each file, 5 files; log search in the Control Plane |
| Health | `/live`, `/ready`; a heartbeat file every 5 seconds for the supervisor |
| Metrics | `/metrics` of the application and `/api/metrics/prometheus` of the Control Plane |
| Traces | OpenTelemetry over OTLP/HTTP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set. The trace context travels in HTTP and message headers |
| Business keys | Tracked fields, for example an order number, found across applications in the Control Plane |

Every log line of a job has its run id and correlation id.

## Reliability

| Situation | Behaviour |
|---|---|
| A target does not answer | Retry with growing pauses; the circuit breaker stops calls to a target that keeps failing |
| A broker or SAP connection is lost | The receiver connects again by itself. Unconfirmed messages arrive again |
| The process is stopped | Intake stops, running jobs finish, then connections close |
| The process crashes | The supervisor starts it again: pauses of 2, 4, 8 seconds and more, FAILED after 5 crashes in a row (agent) |
| A job fails for good | With **After job succeeds**, the message returns to its source, which can move it to a dead-letter queue. The Control Plane keeps the input of failed jobs on its host and on Python agents in `local` mode for replay |
| Load is higher than capacity | Bounded queues slow the source down; the HTTP listener answers 503 when its queue is full |
| The disk is full or a state file is damaged | The Control Plane uses the earlier copy of the file and keeps the damaged one for analysis |

## Scaling

1. Raise the parallel jobs of the starter: consumers, sessions, listener workers.
2. Add instances. Queue starters share the work; HTTP needs a load balancer.
3. Move shared state to PostgreSQL or Redis.
4. Use record streaming for large files, so that memory stays constant.
5. Split a flow that uses much CPU into its own application.

## Measured results

These numbers come from tests on one development computer with local brokers. They show what the engine can do in that setting. They are not promises for your systems.

| Test | Result | Source |
|---|---|---|
| Mapping only, 100,000 records | exported application 22.5 s, Studio Run 58.0 s | [Complete flow throughput](COMPLETE_FLOW_THROUGHPUT.md) |
| Kafka and mapping, 100,000 records, 4 workers | exported application 66.6 s, Studio Run 144.1 s | [Complete flow throughput](COMPLETE_FLOW_THROUGHPUT.md) |
| Mapping without a break for 600 s | 4,995,087 records, no memory growth | [Messaging throughput](MESSAGING_THROUGHPUT.md) |
| Pub/Sub emulator, 100,000 messages | exported application 333.1 s | [Pub/Sub throughput](PUBSUB_THROUGHPUT.md) |
| Files, FTP, SFTP and databases for 30 minutes | 211,389 operations, no error | [Connector soak results](CONNECTOR_SOAK_RESULTS.md) |

A hosted Pub/Sub service, a vendor EMS server and a productive SAP system were not part of these tests. Studio Run is slower because it records details for the designer.

## Quality assurance of the product

| Level | What is covered |
|---|---|
| Unit and component tests | Engine, connectors, Control Plane and designer, with Python `unittest` and the Node.js test runner |
| Parity tests | The same flow in Studio Run, in Debug and as an exported application |
| Protocol tests | Local servers for HTTP, SFTP, FTP, MLLP, MQTT, Kafka, databases and others |
| Pipeline tests | Export, installer and workflow scripts on Windows and Linux |
| Documentation tests | Every activity field must be described; diagrams are checked for overlaps; versions in the technology chapter are compared with the product |
