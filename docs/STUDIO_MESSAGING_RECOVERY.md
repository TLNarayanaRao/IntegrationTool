# Acknowledgement, retries and recovery

This guide explains when a message counts as processed, and what happens when a connection or a job fails.

## When a message is acknowledged

| Starter | Default | A failed job |
| --- | --- | --- |
| Kafka Receive | Commits the offset when the job succeeds | Reads the record again |
| Pub/Sub Subscriber | Acknowledges when the job succeeds | Gets the message again |
| EMS and JMS receivers | **Auto** acknowledges on receipt | Loses the message |
| EMS and JMS receivers set to **After job succeeds** | Acknowledges when the job succeeds | Gets the message again |
| MQTT Receive | **Auto** acknowledges on receipt | Loses the message |
| MQTT Receive set to **After job succeeds** | Acknowledges when the job succeeds | Gets the message again |

**Requests.** An EMS or JMS request that waits for a reply is held until **Reply** answers it. A job without a **Reply** activity acknowledges the request when it succeeds.

**EMS and JMS batches.** With **Maximum messages** above 1, a receiver in **Auto** acknowledges the messages when the batch is complete. Messages of an unfinished batch go back to the queue when the application stops. A topic subscriber collects batches the same way; only a durable subscription gets the messages of an unfinished batch again.

MQTT Receive also offers **Client**, which waits for **Confirm Message**. Both later modes need **Quality of service** 1, a **Client ID** and **Clean session** off, because the broker otherwise forgets the message when the connection closes. **MINA Review** reports a receiver without them.

Kafka **Enable auto commit** and Pub/Sub **Acknowledge on receipt** switch back to acknowledging before the job ends. New Kafka receivers have auto commit off. A project saved earlier keeps its own setting, so turn it off there if no record may be lost. A Debug session acknowledges on receipt.

A Kafka record or Pub/Sub message that cannot be read, for example because it is not valid JSON, no longer holds up the messages before it. Pub/Sub gets it back at once and the log names it. A Kafka receiver that commits after the job stops at the record and reports it until you correct the deserializer or move the offset.

**Long jobs and Pub/Sub.** MINA extends the acknowledgement deadline from the third second, so a job may run longer than the deadline of the subscription. In Debug this applies to **Client** mode.

A message that always fails is delivered again and again. Set a delivery limit or a dead-letter destination on the broker, or handle the error in the task.

**Running jobs at the same time.** Set **Consumer count** (Kafka), **Session count** (EMS and JMS) or **Jobs at the same time** (Pub/Sub). The limit is 32. With 1, messages are processed in order. On TIBCO EMS, also lower the queue's **prefetch** on the server when jobs are slow, because EMS gives each session several messages in advance.

**Shared subscriptions with several sessions.** A broker accepts a **Client ID** once at a time, so MINA leaves it out when a shared subscription uses more than one session. The subscription name then identifies the subscription. If you raise **Session count** above 1 on an existing durable shared subscription that has a Client ID, the broker creates a new subscription: empty and remove the old one first.

**Receives inside a job.** An EMS or JMS receive in the middle of a task holds a message only while it waits. Up to four connections stay open for parallel jobs. The receive timeout starts when the connection is ready.

**Kafka and Avro.** Choose **Avro Schema** as the serializer or deserializer and set the Schema Registry URL on the connection. MINA reads and writes the Confluent format. It uses registered schemas and does not register new ones.

**EMS and JMS message types.** Text carries text, JSON or XML. Bytes carries binary data, Map carries an object of simple values, and Stream carries a list. Received Map and Stream messages become an object or a list. MINA does not open Java Object messages, because that would run code from the message. Number and boolean properties keep their type in selectors.

**Durable topic subscribers.** Turn on **Durable subscriber**, enter a subscription name, and set a **Client ID** on the connection. Messages published while the application is stopped are then delivered when it starts.

**Values longer than their SAP field.** Post IDoc, IDoc Renderer and IDoc Reader have the option **Value longer than its SAP field**. **Cut and warn**, the default, sends the shortened value and names the segment, the field and both lengths in the job log. **Fail** stops before the IDoc is sent. RFC and BAPI parameters are not checked.

**SAP tables inside structures.** Map a list where the function expects a table, at any level. MINA fills table parameters declared under Tables, Import or Changing.

## Confirm batches

For Kafka manual acknowledgement or Pub/Sub client acknowledgement, map the receiver's **Batch acknowledgement handles** (`ackIds`) to **Confirm Message → Multiple acknowledgement handles** after successful processing. For a single message use `ackId`. Confirm each handle once. A blank, repeated or unknown handle fails validation before the first confirmation in that list. A provider failure can still occur after other confirmations have succeeded.

Kafka advances each partition only through consecutive confirmed deliveries in that batch. If the third delivery is confirmed first, it waits for the earlier deliveries. An unconfirmed gap can cause later records to be delivered again. Make downstream writes idempotent. On job cleanup, unconfirmed Pub/Sub deliveries are released for redelivery and manual Kafka consumers close without committing past gaps.

**Split Records** accepts a whole batch size from 1 through 10,000. A blank size defaults to 100. **Sleep** accepts a finite nonnegative duration in milliseconds, seconds or minutes. Message and correlation keys can include the number zero.

## Large messages and certificates of EMS and JMS

A message of about 30 MB or more can exceed the memory of the Java connector. The activity then reports that the connector ran out of memory. Increase **Java maximum heap (MB)** on the connection; blank uses 512.

A `.p12` trust store needs its **Trust store password** on the connection. PEM files and `.jks` stores work without one.

## Partitions, offsets and memory mode

Messaging activities evaluate the input mapping once. Expression-like text inside the resulting message stays literal. In-memory AMQP queues are isolated by connection. Unconfirmed client deliveries return to that queue when the workflow ends. RabbitMQ, AMQP 1.0 and Azure Service Bus deliveries do the same.

Kafka Receive with custom partitions continues after its last committed record. **Auto offset reset** decides where it starts when nothing is committed yet. Kafka Get with custom partitions starts at **Seek position**.

Kafka headers, Pub/Sub attributes, JMS properties and advanced client properties must be JSON objects. Text that is not valid JSON stops the activity. Entries without a value are left out, and true, false, lists and objects are sent as JSON text.

Kafka Send accepts a mapped partition ID, including zero. Kafka Get accepts a partition and an absolute offset. Mapped values override configured ranges and seek positions. An offset alone uses the configured partitions or partition zero. Current uses the consumer group's stored position. Custom ranges allow up to 10,000 assignments across topics. The first record supplies the batch metadata. Use messages for individual records. Memory mode consumes queued records and cannot replay previously removed records.

In memory mode, a send captures the message at that point in the flow. Changing a delivered object does not change its contents on redelivery. When one job releases multiple unconfirmed messages together, they return to the front of each queue in delivery order. Confirmed messages stay removed. Separate jobs may finish in different orders. Live brokers apply their own delivery policies.

## Connections recover by themselves

Connections come back however long the other system was away or how old the connection is, so an application does not
need a restart. This applies in Run, in exported applications and in applications that the Control Plane deployed.

- **Listeners** (Kafka, Pub/Sub, EMS and other JMS brokers, SAP, RabbitMQ and AMQP, MQTT, files) check a quiet
  connection regularly, so a connection that a firewall dropped is noticed without any traffic. They try again without
  a limit on the number of attempts. **Intake controls** in the Control Plane shows *waiting: reconnecting* meanwhile.
- **Senders, database sessions, Redis and HTTP** check a kept connection before they use it again and open a new one if
  it is gone.
- Renewed certificates, tokens and changed server addresses are picked up while the application runs.
- If a password is refused, MINA tries more slowly so that the account is not locked, and continues once it is
  corrected.
- A write whose result is unknown, for example because the link broke while a database was committing, is reported as
  failed and is not repeated automatically. Messages that were not acknowledged are delivered again, so a job should
  tolerate a repeated message.
- For RabbitMQ and AMQP 1.0, **Host** accepts several hosts separated by commas. Each one is tried.

The log has one error when a connection is lost, a warning every five minutes while it is away, and one line with the
length of the outage when it is back. The defaults suit most systems. These environment variables change them:

| Variable | Meaning | Default |
| --- | --- | --- |
| `MINA_RECONNECT_INITIAL_SECONDS` | Wait before the second attempt; it doubles from there | 1 |
| `MINA_RECONNECT_MAX_SECONDS` | Longest wait between attempts | 30 |
| `MINA_RECONNECT_SIGNIN_SECONDS` | First wait after a refused sign-in; it grows to ten times this | 30 |
| `MINA_RECONNECT_LOG_SECONDS` | Time between warnings during an outage | 300 |
| `MINA_JMS_PROBE_SECONDS` | Time between checks of a quiet JMS or EMS connection; 0 turns them off | 60 |

## HTTP retries

With OAuth2, a server can refuse a token before it expires, for example after a restart of the sign-in server. MINA then
requests a new token and sends the request once more, also a POST with its body or files, because an answer of 401 means
that the server did not process it. After a second 401 the activity fails.

For HTTP Request, REST API Invoke and SOAP requests, enabling respect for Retry-After prevents an early connection retry. If the server asks for a longer delay than the configured maximum, the activity handles the original response according to the configured status policy. Renewing a refused OAuth session does not use up a connection retry.

The connection circuit breaker allows one recovery request after cooldown. That probe does not retry or replay after authentication failure. Older requests still in flight cannot clear a newer failure. Healthy idle routes release their circuit entries. Activity-level retry settings remain separate from connection retries.

### Names of received files

HTTP Request and REST API Invoke expose the attachment name through RestOutputResponse.mimeEnvelopeElement.mimePart.fileName when supplied by the sender. Directory prefixes are removed. Treat this as untrusted metadata and choose the local output path separately.

## Data between jobs

Each root execution gets fresh task and activity output maps. Synchronous subtasks and branches can still use their current job's data. Job variables reset between deliveries. Application shared variables, durable watermarks and explicitly saved history retain their configured lifetimes.

When Debug returns to listening, the last completed result remains available for inspection. Idle expressions cannot read it as a live activity or task. Stop clears the live frames and result maps. An intake failure releases unconfirmed workflow-managed deliveries.

A cancelled JDBC connection attempt can take until the driver finishes opening before cleanup completes. A commit failure triggers a rollback attempt and the connection is closed. Idle critical-section locks are released when no caller holds or waits for them.
