# Engine Python positive execution report

Ubuntu 24.04.5 • Python 3.12.3 • 24 activities • 11 scenarios per mode

| Activity | Case | Service | Archive | Extracted | Control Plane |
|---|---|---|---|---|---|
| AMQP Dead Letter Message | Reject | Apache ActiveMQ Artemis | Pass | Pass | Pass |
| AS2 Create Signed Receipt | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| AS2 Deliver Async MDN | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| AS2 Exchange Lookup | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| AS2 Receive | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| AS2 Receive Async MDN | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| AS2 Send | Send | AS2 over loopback HTTPS | Pass | Pass | Pass |
| PostgreSQL Change Receipt | CDC | PostgreSQL | Pass | Pass | Pass |
| PostgreSQL Change Receiver | CDC | PostgreSQL | Pass | Pass | Pass |
| Rethrow Exception | Rethrow | Engine Python | Pass | Pass | Pass |
| S3 Event Receiver | Notification | Local Moto service with boto3 | Pass | Pass | Pass |
| S3 List Objects | Storage | Local Moto service with boto3 | Pass | Pass | Pass |
| S3 Read Object | Storage | Local Moto service with boto3 | Pass | Pass | Pass |
| S3 Write Object | Storage | Local Moto service with boto3 | Pass | Pass | Pass |
| SOAP Request Reply | SOAP | SOAP over loopback HTTP | Pass | Pass | Pass |
| SQS Acknowledge Message | Queue | Local Moto service with boto3 | Pass | Pass | Pass |
| SQS Receive Message | Queue | Local Moto service with boto3 | Pass | Pass | Pass |
| SQS Send Message | Queue | Local Moto service with boto3 | Pass | Pass | Pass |
| Snowflake Bulk Load | Bulk | Local fakesnow server with Snowflake connector | Pass | Pass | Pass |
| Snowflake Delete | CRUD | Local fakesnow server with Snowflake connector | Pass | Pass | Pass |
| Snowflake Insert | CRUD | Local fakesnow server with Snowflake connector | Pass | Pass | Pass |
| Snowflake Query | CRUD | Local fakesnow server with Snowflake connector | Pass | Pass | Pass |
| Snowflake Update | CRUD | Local fakesnow server with Snowflake connector | Pass | Pass | Pass |
| Stored Procedure | Procedure | PostgreSQL | Pass | Pass | Pass |

## Assertions

- **Send** — Partner accepted the X12 document, created a signed receipt, delivered an asynchronous MDN and verified its MIC. Lookup returned processed.
- **SOAP** — Service checked the SOAP action and request element. Response envelope matched the expected XML.
- **Procedure** — The procedure returned decimal 32.000000. The HTTP response retained all six fractional digits.
- **CDC** — Read the captured row with ID 42 and acknowledged its active lease.
- **Reject** — AMQP 1.0 client received a delivery and rejected it. The broker routed the message to DLQ.
- **Rethrow** — The error handler caught the rethrown fault with its original message.
- **Queue** — Sent and received the expected body and acknowledged the delivery.
- **Storage** — Uploaded abc, listed its key including a space and verified the downloaded bytes.
- **Notification** — Received the object-created notification from the configured queue, decoded its key and acknowledged it.
- **CRUD** — Created a table, inserted quantity 3, read it back, updated it to 10 and verified deletion with an empty query result.
- **Bulk** — Uploaded a generated CSV to a qualified table stage, copied it and verified quantity 9 in the resulting table.

## Scope and limitations

- All services were local and isolated. No hosted provider account was accessed.
- Moto provided stateful S3/SQS APIs and notification routing. The Snowflake connector used fakesnow, backed by DuckDB. A test-only adapter normalized Windows path separators in upload metadata for the Linux client. No query, upload or copy results were stubbed by this adapter.
- The local Snowflake-compatible server does not implement the default user stage. Bulk Load was verified with a fully qualified table stage. Cloud authentication, roles, limits and performance remain outside this test.
- The AS2 sender, receiving partner and callback used Engine Python tasks with temporary certificates and a local HTTPS relay. The SOAP endpoint checked the request action and XML.
- The isolated PostgreSQL fixture started with 20 rows. Six reads and acknowledgements across initial and final runs left 14 available. Artemis logged six deliveries forwarded to its dead-letter address.
- After all checks passed and the deployments stopped, Ubuntu waited on unattended upgrades during shutdown. The harness terminated the disposable VM after its 60-second shutdown timeout.
