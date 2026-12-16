# Engine Python output verification

147 catalog activities, including all 40 previously checked only for completion. Each passed the listed assertions in all three modes.

- Each row identifies one scenario whose assertions cover this operation. Several activities can contribute to the same asserted output. Additional tests cover empty and nested groups, functions, conditions, retries and error routing.
- The Linux VM used Ubuntu 24.04.5 and Python 3.12.3. It ran the exported archives without a MINA source checkout. Standalone tests used the exported run_task entry point or launcher. Control Plane tests deployed packages and sent requests to the running workflows.
- Artemis provided AMQP and JMS. The JMS-compatible EMS tests covered request, response and correlation. This was not a native EMS provider test. SAP used the mock adapter. Kafka, Pub/Sub and some messaging cases used in-memory connections.
- PostgreSQL, SQLite, local HTTP/REST, SOAP, SSE, WebSocket, FTP, SFTP and HTTPS AS2 partner services were exercised locally. Moto provided S3 and SQS. The Snowflake client connected to fakesnow with a test-only proxy that normalizes Windows upload paths for Linux.
- Shared stages and hosted services were not used. This is an output regression, not a provider certification, load test or exhaustive check of every configuration.
- The first isolated extracted listener failed because the launcher could not import application. The corrected export was rebuilt and its HTTP, REST, SOAP and log assertions were repeated in all three modes. Other groups ran on builds taken during the pass.

## Previously checked for execution only (40)

| Activity | Operation | Test | Environment | Archive | Source | Control Plane |
|---|---|---|---|---|---|---|
| Aggregate Messages | basic:aggregate_messages | suite12 / aggregate | Local execution | Pass | Pass | Pass |
| Checkpoint | basic:checkpoint | suite12 / checkpoint | Local execution | Pass | Pass | Pass |
| Create EDI Acknowledgement | basic:edi_ack_create | suite12 / edi | Local execution | Pass | Pass | Pass |
| Deduplicate Message | basic:deduplicate | suite12 / replay | Local execution | Pass | Pass | Pass |
| Dynamic Connection | sap:dynamic_connection | suite17 / verify-dynamic_connection | SAP mock adapter | Pass | Pass | Pass |
| Dynamic SQL | jdbc:dynamic | suite12 / truncate | SQLite | Pass | Pass | Pass |
| EMS Reply | ems:reply | suite16 / ems-service | Artemis via JMS bridge | Pass | Pass | Pass |
| EMS Request Reply | ems:request_reply | suite16 / ems-client | Artemis via JMS bridge | Pass | Pass | Pass |
| Get Shared Variable | basic:get_shared_variable | suite12 / vars | Local execution | Pass | Pass | Pass |
| Get Task Variable | basic:get_process_variable | suite12 / vars | Local execution | Pass | Pass | Pass |
| HTTP Listener | http_listener:listen | suite18 / http_listener | Loopback HTTP | Pass | Pass | Pass |
| HTTP Write Preconditions | http:write_precondition | suite12 / precondition | Loopback HTTP or policy evaluation | Pass | Pass | Pass |
| IDoc Acknowledgment | sap:idoc_acknowledgment | suite17 / verify-idoc_acknowledgment | SAP mock adapter | Pass | Pass | Pass |
| IDoc Confirmation | sap:idoc_confirmation | suite17 / verify-idoc_confirmation | SAP mock adapter | Pass | Pass | Pass |
| IDoc Converter | sap:idoc_converter | suite12 / sap-idoc_converter | SAP mock adapter | Pass | Pass | Pass |
| IDoc Listener | sap:idoc_listener | suite12 / sap-idoc_listener | SAP mock adapter | Pass | Pass | Pass |
| IDoc Parser | sap:idoc_parser | suite12 / sap-idoc_parser | SAP mock adapter | Pass | Pass | Pass |
| IDoc Reader | sap:idoc_reader | suite17 / verify-idoc_reader | SAP mock adapter | Pass | Pass | Pass |
| IDoc Renderer | sap:idoc_renderer | suite17 / verify-idoc_renderer | SAP mock adapter | Pass | Pass | Pass |
| JDBC Truncate | jdbc:truncate | suite12 / truncate | SQLite | Pass | Pass | Pass |
| JMS Request Reply | jms:request_reply | suite16 / jms-client | Artemis via JMS bridge | Pass | Pass | Pass |
| Pack ZIP Archive | basic:pack_zip_payload | suite12 / codec | Local execution | Pass | Pass | Pass |
| Parse and Validate EDI | basic:edi_parse | suite12 / edi | Local execution | Pass | Pass | Pass |
| Post IDoc to SAP | sap:post_idoc | suite17 / verify-post_idoc | SAP mock adapter | Pass | Pass | Pass |
| RFC BAPI Listener | sap:rfc_bapi_listener | suite12 / sap-rfc_bapi_listener | SAP mock adapter | Pass | Pass | Pass |
| Read EDI Acknowledgement | basic:edi_ack_read | suite12 / edi | Local execution | Pass | Pass | Pass |
| Render Data | flat:render | suite12 / flat | Local execution | Pass | Pass | Pass |
| Render EDI | basic:edi_render | suite12 / edi | Local execution | Pass | Pass | Pass |
| Render XML | xml:render | suite12 / xml | Local execution | Pass | Pass | Pass |
| Replay Messages | basic:replay_messages | suite12 / replay | Local execution | Pass | Pass | Pass |
| Reply from RFC BAPI in SAP | sap:reply_rfc_bapi | suite12 / sap-reply_rfc_bapi | SAP mock adapter | Pass | Pass | Pass |
| Reply to JMS Message | jms:reply_message | suite16 / jms-service | Artemis via JMS bridge | Pass | Pass | Pass |
| SOAP Service | soap:service | suite18 / soap | Loopback SOAP | Pass | Pass | Pass |
| Scheduler | timer:schedule | suite12 / timer | Local execution | Pass | Pass | Pass |
| Set Shared Variable | basic:set_shared_variable | suite12 / vars | Local execution | Pass | Pass | Pass |
| Sleep | basic:sleep | suite12 / checkpoint | Local execution | Pass | Pass | Pass |
| Transcode Text | basic:transcode_payload_text | suite12 / transcode | Local execution | Pass | Pass | Pass |
| Transform | script_transform:transform | suite12 / transform | Local execution | Pass | Pass | Pass |
| Unpack ZIP Archive | basic:unpack_zip_payload | suite12 / codec | Local execution | Pass | Pass | Pass |
| Wait for JMS Request | jms:wait_request | suite16 / jms-service | Artemis via JMS bridge | Pass | Pass | Pass |

## Previously checked for errors (24)

| Activity | Operation | Test | Environment | Archive | Source | Control Plane |
|---|---|---|---|---|---|---|
| AMQP Dead Letter Message | amqp:dead_letter | suite9 / Reject | Artemis broker | Pass | Pass | Pass |
| AS2 Create Signed Receipt | basic:as2_receipt | suite8 / Receive | Local HTTPS partners | Pass | Pass | Pass |
| AS2 Deliver Async MDN | basic:as2_mdn_deliver | suite8 / Send | Local HTTPS partners | Pass | Pass | Pass |
| AS2 Exchange Lookup | basic:as2_lookup | suite8 / Send | Local HTTPS partners | Pass | Pass | Pass |
| AS2 Receive | basic:as2_receive | suite8 / Receive | Local HTTPS partners | Pass | Pass | Pass |
| AS2 Receive Async MDN | basic:as2_mdn_receive | suite8 / Callback | Local HTTPS partners | Pass | Pass | Pass |
| AS2 Send | basic:as2_send | suite8 / Send | Local HTTPS partners | Pass | Pass | Pass |
| PostgreSQL Change Receipt | basic:cdc_ack | suite9 / CDC | PostgreSQL | Pass | Pass | Pass |
| PostgreSQL Change Receiver | basic:cdc_receive | suite9 / CDC | PostgreSQL | Pass | Pass | Pass |
| Rethrow Exception | rethrow:rethrow | suite9 / Rethrow | Local execution | Pass | Pass | Pass |
| S3 Event Receiver | basic:s3_event | suite9 / Notification | Moto with boto3 | Pass | Pass | Pass |
| S3 List Objects | basic:s3_list | suite9 / Storage | Moto with boto3 | Pass | Pass | Pass |
| S3 Read Object | basic:s3_get | suite9 / Storage | Moto with boto3 | Pass | Pass | Pass |
| S3 Write Object | basic:s3_put | suite9 / Storage | Moto with boto3 | Pass | Pass | Pass |
| SOAP Request Reply | soap:request_reply | suite8 / SOAP | Loopback SOAP | Pass | Pass | Pass |
| SQS Acknowledge Message | basic:sqs_ack | suite9 / Queue | Moto with boto3 | Pass | Pass | Pass |
| SQS Receive Message | basic:sqs_receive | suite9 / Queue | Moto with boto3 | Pass | Pass | Pass |
| SQS Send Message | basic:sqs_send | suite9 / Queue | Moto with boto3 | Pass | Pass | Pass |
| Snowflake Bulk Load | snowflake:bulk_load | suite11 / Bulk | Snowflake client + fakesnow | Pass | Pass | Pass |
| Snowflake Delete | snowflake:delete | suite11 / CRUD | Snowflake client + fakesnow | Pass | Pass | Pass |
| Snowflake Insert | snowflake:insert | suite11 / CRUD | Snowflake client + fakesnow | Pass | Pass | Pass |
| Snowflake Query | snowflake:query | suite11 / CRUD | Snowflake client + fakesnow | Pass | Pass | Pass |
| Snowflake Update | snowflake:update | suite11 / CRUD | Snowflake client + fakesnow | Pass | Pass | Pass |
| Stored Procedure | jdbc:call | suite9 / Procedure | PostgreSQL | Pass | Pass | Pass |

## Other activity checks (83)

| Activity | Operation | Test | Environment | Archive | Source | Control Plane |
|---|---|---|---|---|---|---|
| AMQP Get Message | amqp:get | suite13 / amqp-get | In-memory AMQP | Pass | Pass | Pass |
| AMQP Receive Message | amqp:receive | suite13 / amqp-receive | In-memory AMQP | Pass | Pass | Pass |
| AMQP Send Message | amqp:send | suite13 / amqp-get | In-memory AMQP | Pass | Pass | Pass |
| Assign | basic:assign | suite12 / vars | Local execution | Pass | Pass | Pass |
| Call Sub Task | call_task:call | groups-engine / Deep-Call | Local execution | Pass | Pass | Pass |
| Catch Exception | catch:catch | suite13 / Recovery | Local execution | Pass | Pass | Pass |
| Compare File Content | file:compare_content | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| Compress Payload | basic:compress_payload | suite13 / Codecs | Local execution | Pass | Pass | Pass |
| Confirm Message | confirm:acknowledge | suite13 / kafka-get | Local execution | Pass | Pass | Pass |
| Copy File | file:copy | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| Create CloudEvent | basic:cloudevent_encode | suite13 / CloudEvents | Local execution | Pass | Pass | Pass |
| Create Directory | file:mkdir | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| DataCompose | mapper:map | engine / Catalog | Local execution | Pass | Pass | Pass |
| Decompress Payload | basic:decompress_payload | suite13 / Codecs | Local execution | Pass | Pass | Pass |
| Delete File | file:delete | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| EMS Queue Receiver | ems:queue_receiver | suite16 / ems-service | Artemis via JMS bridge | Pass | Pass | Pass |
| EMS Queue Sender | ems:send | suite13 / ems-queue_receiver | In-memory EMS | Pass | Pass | Pass |
| EMS Topic Publisher | ems:publish | suite13 / ems-topic_subscriber | In-memory EMS | Pass | Pass | Pass |
| EMS Topic Subscriber | ems:topic_subscriber | suite13 / ems-topic_subscriber | In-memory EMS | Pass | Pass | Pass |
| End | end:end | suite12 / vars | Local execution | Pass | Pass | Pass |
| External Command | basic:external_command | extras / Command | Local execution | Pass | Pass | Pass |
| FTP Change Directory | ftp:change_dir | suite15 / ftp | Local FTP server | Pass | Pass | Pass |
| FTP Delete | ftp:delete | suite15 / ftp | Local FTP server | Pass | Pass | Pass |
| FTP Directory | ftp:dir | suite15 / ftp | Local FTP server | Pass | Pass | Pass |
| FTP Get | ftp:get | suite15 / ftp | Local FTP server | Pass | Pass | Pass |
| FTP Put | ftp:put | suite15 / ftp | Local FTP server | Pass | Pass | Pass |
| File Checksum | file:checksum | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| File Exists | file:exists | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| File Path Parts | file:path_parts | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| File Poller | file:poll | extras / Poll | Local execution | Pass | Pass | Pass |
| Get JMS Queue Message | jms:get_queue_message | suite13 / jms-get_queue_message | In-memory JMS | Pass | Pass | Pass |
| HTTP Request | http:request | witness / http | Loopback HTTP or policy evaluation | Pass | Pass | Pass |
| HTTP Response | http_response:response | suite18 / http_listener | Local execution | Pass | Pass | Pass |
| Invoke RFC BAPI in SAP | sap:invoke_rfc_bapi | suite17 / verify-invoke_rfc_bapi | SAP mock adapter | Pass | Pass | Pass |
| JDBC Create | jdbc:insert | suite13 / Database | SQLite | Pass | Pass | Pass |
| JDBC Delete | jdbc:delete | suite13 / Database | SQLite | Pass | Pass | Pass |
| JDBC Health Check | jdbc:health_check | suite13 / Database | SQLite | Pass | Pass | Pass |
| JDBC Metadata | jdbc:metadata | suite13 / Database | SQLite | Pass | Pass | Pass |
| JDBC Query | jdbc:query | suite12 / truncate | SQLite | Pass | Pass | Pass |
| JDBC Update | jdbc:update | suite12 / truncate | SQLite | Pass | Pass | Pass |
| JMS Receive Message | jms:receive_message | suite13 / jms-receive_message | In-memory JMS | Pass | Pass | Pass |
| JMS Send Message | jms:send_message | suite13 / jms-get_queue_message | In-memory JMS | Pass | Pass | Pass |
| Java Activity | java:invoke | witness / Java | Local execution | Pass | Pass | Pass |
| Kafka Get Messages | kafka:get | suite13 / kafka-get | In-memory Kafka | Pass | Pass | Pass |
| Kafka Receive Message | kafka:receive | suite13 / kafka-receive | In-memory Kafka | Pass | Pass | Pass |
| Kafka Send Message | kafka:send | suite13 / kafka-get | In-memory Kafka | Pass | Pass | Pass |
| List Files | file:list | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| Log | log:write | suite18 / http_listener | Local execution | Pass | Pass | Pass |
| Message Receipt | basic:message_receipt | suite12 / replay | Local execution | Pass | Pass | Pass |
| Parse Avro | avro:parse | witness / Avro | Local execution | Pass | Pass | Pass |
| Parse CloudEvent | basic:cloudevent_decode | suite13 / CloudEvents | Local execution | Pass | Pass | Pass |
| Parse Data | flat:parse | groups-engine / Flat-File | Local execution | Pass | Pass | Pass |
| Parse JSON | json:parse | groups-engine / Local-Formats | Local execution | Pass | Pass | Pass |
| Parse XML | xml:parse | groups-engine / Scope | Local execution | Pass | Pass | Pass |
| Pub/Sub Publisher | pubsub:publish | suite13 / pubsub-subscribe | In-memory Pub/Sub | Pass | Pass | Pass |
| Pub/Sub Subscriber | pubsub:subscribe | suite13 / pubsub-subscribe | In-memory Pub/Sub | Pass | Pass | Pass |
| Python Invoke | python:invoke | witness / Python | Local execution | Pass | Pass | Pass |
| REST API Invoke | rest:invoke | witness / rest | Loopback REST | Pass | Pass | Pass |
| REST API Receiver | rest:receiver | suite18 / rest | Loopback REST | Pass | Pass | Pass |
| Read Delimited File Batches | file:read_batch_delimited | suite13 / Batch-delimited | Local execution | Pass | Pass | Pass |
| Read Excel Workbook | excel:read | witness / Excel | Local execution | Pass | Pass | Pass |
| Read File | file:read | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| Read Flat File Batches | file:read_batch_text | suite13 / Batch-text | Local execution | Pass | Pass | Pass |
| Read JSON File Batches | file:read_batch_json | suite13 / Batch-json | Local execution | Pass | Pass | Pass |
| Read Server-Sent Events | http:sse_read | witness / SSE | Loopback HTTP or policy evaluation | Pass | Pass | Pass |
| Read Table | sap:read_table | suite17 / verify-read_table | SAP mock adapter | Pass | Pass | Pass |
| Read Watermark | basic:watermark_read | suite13 / Watermarks | Local execution | Pass | Pass | Pass |
| Read XML File Batches | file:read_batch_xml | suite13 / Batch-xml | Local execution | Pass | Pass | Pass |
| Rename File | file:rename | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |
| Render Avro | avro:render | witness / Avro | Local execution | Pass | Pass | Pass |
| Render JSON | json:render | groups-engine / Local-Formats | Local execution | Pass | Pass | Pass |
| SFTP Change Directory | sftp:change_dir | suite15 / sftp | Local SFTP server | Pass | Pass | Pass |
| SFTP Delete | sftp:delete | suite15 / sftp | Local SFTP server | Pass | Pass | Pass |
| SFTP Directory | sftp:dir | suite15 / sftp | Local SFTP server | Pass | Pass | Pass |
| SFTP Get | sftp:get | suite15 / sftp | Local SFTP server | Pass | Pass | Pass |
| SFTP Put | sftp:put | suite15 / sftp | Local SFTP server | Pass | Pass | Pass |
| Save Watermark | basic:watermark_save | suite13 / Watermarks | Local execution | Pass | Pass | Pass |
| Split Records | basic:split_records | suite13 / Split | Local execution | Pass | Pass | Pass |
| Start | start:start | suite12 / vars | Local execution | Pass | Pass | Pass |
| Throw Exception | throw:throw | suite13 / Recovery | Local execution | Pass | Pass | Pass |
| Validate AsyncAPI Message | basic:asyncapi_validate | witness / AsyncAPI | Local execution | Pass | Pass | Pass |
| WebSocket Exchange | http:websocket_exchange | witness / WebSocket | Loopback HTTP or policy evaluation | Pass | Pass | Pass |
| Write File | file:write | suite13 / FileRoundtrip | Local execution | Pass | Pass | Pass |

## Key output assertions

- Request-reply returned ack-42 for order-42 with the expected correlation ID on both sides.
- Database Truncate changed a seeded table from two rows totaling seven to zero rows.
- The HTTP guard accepted a matching strong entity tag and returned 412 for a stale tag.
- A failed message could be requeued with its original payload after its receipt token was mapped by activity ID.
- Both transfer protocols listed the newly uploaded file and returned the exact three binary bytes before deletion.
- HTTP, REST and SOAP responses matched the submitted values and all three log markers were present.
- AS2 returned a pending signed receipt followed by a verified asynchronous callback.
