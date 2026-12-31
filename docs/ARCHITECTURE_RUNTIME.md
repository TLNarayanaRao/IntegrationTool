# Engine architecture

The engine executes tasks. The same Python files run in Studio, in an exported application and in a Control Plane worker.

![Layers of the engine](diagram:engine-layers)

| Module | Responsibility |
|---|---|
| `runtime.py` | Jobs, activities, loops, sub task calls, connectors |
| `flow_graph.py` | Transitions, parallel branches, joins |
| `mapper.py`, `mapper_binding.py`, `mapper_library.py`, `mapper_xml.py` | Mapping, functions, XPath, XSLT |
| `retry_policy.py`, `faults.py` | Retry, circuit breaker, fault documents |
| `message_state.py`, `integration_stores.py`, `watermark_state.py`, `delivery_recovery.py` | Durable state |
| `java_bridge.py` with `MinaJavaBridge.java` | SAP, JMS and vendor JDBC |
| `observability.py`, `project_logging.py`, `tracked_fields.py` | Logs, traces, business keys |
| `debugger.py` | Debug sessions around the engine |

## Life of a message

![From receipt to acknowledgement](diagram:message-lifecycle)

| Acknowledge mode | When the source is told | Use it for |
|---|---|---|
| Auto | JMS, EMS and MQTT: on receipt. Kafka and Pub/Sub starters: after the job succeeded. See the page of each activity | Data that may be lost or repeated |
| After job succeeds | After the whole task ended without a fault | Most integrations |
| Client | When the flow reaches **Confirm Message** | Early confirmation at a defined point |

When a job fails, an unconfirmed message is released and arrives again. The starter waits 1 to 30 seconds between failed jobs. Kafka reads the partition again from the failed record, so the records behind it wait. Handle data errors in the flow, for example with a Catch that writes to a dead-letter topic.

Work that crosses systems is not one distributed transaction. A **JDBC Transaction** covers one database connection. For the rest, use at-least-once delivery with **Deduplicate** or **Message Receipt**.

## Scheduling

![How the next activity is chosen](diagram:scheduler)

- All conditional transitions that are true run, and a plain **Success** runs too. It is not an either/or choice. **Success if no condition matched** runs only when no condition was true.
- Parallel branches meet at the nearest common activity. If one branch fails, the others finish first; then the fault is handled once.
- If two branches write the same variable, the writes are applied in the order of the activities and a warning is logged.
- A guard stops a job after 100,000 steps without a finished loop iteration.

| Loop type | Behaviour |
|---|---|
| If, While, Repeat, For Each, Iterate | Conditions and loops; at most 10,000 iterations unless changed |
| Parallel For Each, Scatter-Gather, First Successful | Routes at the same time; 4 by default, up to 64 |
| Repeat on Error | Runs the loop again after a fault |
| Scope | Local variables and fault handlers |
| JDBC Transaction | One database connection; commit at the end, rollback on a fault |
| Critical Section | One job at a time in this process. It is not a lock between servers |
| Pick First, Background Scope, None | First event wins; independent work; visual grouping |

## Data scopes

![Scopes of data](diagram:scopes)

- A **sub task** receives its input structure and, next to it, optional name/value properties. It shares the job variables, the transaction and the acknowledgement of its caller. **Spawn** starts it as independent work.
- Sub tasks can be nested up to 100 deep.
- Application variables live in memory of one process. Use a database, Redis or a store activity for data that must survive a restart or be shared by instances.

## Mapping

| Language | Implementation | Where it runs |
|---|---|---|
| MINA functions and expressions | own code | in the process |
| XPath 1.0 and 2.0 | lxml, elementpath | in the process |
| XSLT 1.0 | lxml | in the process |
| XSLT 2.0 and 3.0 | Saxon | separate process: 2 at a time, 30 seconds, no network |
| Large files | record streaming with spool files | constant memory |

A normal job keeps the outputs of its activities in memory until it ends. Use the streaming activities for very large files.

## Faults

![Where a fault goes](diagram:fault-route)

## Connectors

![Connector families](diagram:connectors)

| Family | Library | Connection handling |
|---|---|---|
| HTTP client | HTTPX, h2, aioquic | Worker threads with shared pools: 200 connections, 20 for each host, closed after 30 s idle. Repeats a request by itself only for GET, HEAD and OPTIONS |
| HTTP listener | Uvicorn, Hypercorn | 75 workers and a queue of 100 by default; 503 while stopping |
| Kafka | confluent-kafka | Long-lived consumers, cached producers, own reconnect |
| Google Pub/Sub | google-cloud-pubsub | Streaming pull, cached publisher |
| JMS, EMS, JBoss MQ | vendor client in the Java bridge | Reused sender, closed after 60 s idle; receivers reconnect |
| SAP | SAP JCo in the Java bridge | Pool of 8; the program ID is registered again after a loss |
| Databases | DB-API drivers; Java JDBC where needed | Optional pool with an idle check |
| FTP, FTPS, SFTP | standard library, Paramiko | One connection for each operation |
| AMQP, MQTT, Service Bus | pika, Qpid Proton, Azure SDK, own MQTT client | Keep-alive, reconnect in receivers |

## Java bridge

![An SAP IDoc through the bridge](diagram:java-bridge)

- The bridge is one Java program. A connection or listener has its own Java process, so vendor libraries never load into Python.
- Requests go in on standard input, answers and events come back as one JSON object for each line. Vendor log output uses the error stream and cannot disturb the protocol.
- SAP JCo, EMS and JDBC files belong to their vendors. They are placed in the driver folders and are never packed by MINA.

## State

![Durable state](diagram:state-stores)

## Debugger

![Debugger](diagram:debugger)

The debugger runs activities with the normal engine code. It only decides when the next one starts. In Debug, receivers acknowledge on receipt, so a paused session does not block a queue.

## Limits and defaults

| Area | Default | Setting |
|---|---|---|
| Worker threads for blocking calls: databases, brokers, files, HTTP calls | the larger of 32 and the CPU count plus 4 | `MINA_WORKER_THREADS` |
| Time limit for a job | none | `MINA_JOB_TIMEOUT_SECONDS` |
| Log entries for each job | 5,000 | fixed |
| Logged payload | 65,536 characters | **Payload size limit** of the activity |
| SAP listener jobs at the same time | 8, up to 64 | activity |
| Java heap | 64 MB to 512 MB | connection |
