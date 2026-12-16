# Engine Python on Linux

Ubuntu 24.04.5 LTS x86-64, Python 3.12.3, Control Plane 1.0.5, 16 December 2026.
The saved QA guest ran in a disposable QEMU disk snapshot. No repository was mounted or copied into the guest. Standalone retests used a fresh isolated environment populated offline from installed third-party distributions. The Control Plane used its installed runtime. This checks clean imports and execution, not installation from a public package index.

## Results

| Fixture | Archive | Extracted | Control Plane |
|---|---:|---:|---:|
| engine | 27 | 27 | 27 |
| groups-engine | 24 | 24 | 24 |
| offline | 22 | 22 | 22 |

Each Control Plane deployment used the repository deployment script, a live loopback REST request for each case, a Call Sub Task and a response comparison. Each was stopped after verification. The older script installed in the saved VM returned HTTP 409. Calls through the API and the current repository script succeeded.

The checks include all 15 group types, 14 condition cases, empty collections, nested loops and nested choices, retries, caught faults, fan-out, file operations and batch reads, SQLite, CloudEvents, watermark state and payload compression. The messaging tests use in-memory Kafka, Pub/Sub, EMS, JMS and AMQP connections with confirmations. SAP calls use mock mode. Live external providers, native drivers, credentials, throughput and every possible combination are outside these results.

## Runtime cases

### engine

Catalog (1), branch0 (1), branch1 (1), branch2 (1), branch3 (1), branch4 (1), branch5 (1), branch6 (1), branch7 (1), branch8 (1), branch9 (1), branch10 (1), branch11 (1), branch12 (1), branch13 (1), Iterate (3), Error (1), LinuxFile (1), Nested (3), Notebook (4)

### groups-engine

Scope (1), None (1), Critical-Section (1), JDBC-Transaction (1), If (1), While-True (1), Repeat-Until-True (1), Repeat-on-Error (1), For-Each (1), Iterate (1), Parallel-For-Each (1), Pick-First (1), First-Successful (1), Scatter-Gather (1), Background-Scope (1), Routing (4), Deep-Call (1), Nested-Condition (2), Flat-File (1), Local-Formats (1)

### offline

kafka-get (1), kafka-receive (1), ems-queue_receiver (1), ems-topic_subscriber (1), jms-get_queue_message (1), jms-receive_message (1), pubsub-subscribe (1), amqp-get (1), amqp-receive (1), sap-invoke_rfc_bapi (1), sap-read_table (1), FileRoundtrip (1), Batch-text (1), Batch-delimited (1), Batch-json (1), Batch-xml (1), Codecs (1), CloudEvents (1), Watermarks (1), Split (1), Database (1), Recovery (1)

## Function checks

The Catalog task compared every documented function with expected output in DataCompose and End. It also verified lazy evaluation of ifThenElse, default and coalesce.

abs, add, addDays, addHours, addMinutes, addMonths, addSeconds, aggregateRecords, average, base64Decode, base64Encode, boolean, capitalize, ceiling, chunks, clamp, coalesce, compare, concat, contains, count, currentDate, currentDateTime, currentTime, dateDifference, day, decimalMath, deduplicateRecords, deepEqual, default, distinctValues, divide, empty, endsWith, enrich, equal, exists, filterBy, first, flatten, floor, formatDate, formatDateTime, greaterOrEqual, greaterThan, group, hash, hexDecode, hexEncode, hour, ifThenElse, indexBy, indexOf, integer, join, joinBy, joinRecords, jsonDiff, jsonMergePatch, jsonParse, jsonPatch, jsonPointer, jsonRender, last, lessOrEqual, lessThan, lookup, lookupTable, lowerCase, maskText, matches, max, min, minute, mod, modulo, month, multiply, normalizeSpace, not, notEqual, number, padLeft, padRight, parseDate, partitionBy, partitionRequired, pivotRecords, pluck, power, reconcileRecords, redactKeys, render-xml, replace, requireLookup, reverse, round, roundHalfToEven, second, sort, sortBy, split, sqrt, startsWith, string, stringLength, subsequence, substring, substringAfter, substringBefore, subtract, sum, sumBy, timezoneFromDateTime, tokenize, top, translate, trim, unpivotRecords, upperCase, urlDecode, urlEncode, uuid, year

## Activity catalog

All 147 single-activity fixture exports compiled, imported and built their task models on Linux. This check covers linkage, not successful live operations. The Catch fixture additionally raised and recovered from an intentional fault.

| Activity | Type | Operation | Linux import |
|---|---|---|---|
| Start | start | start | Passed |
| Scheduler | timer | schedule | Passed |
| Call Sub Task | call_task | call | Passed |
| End | end | end | Passed |
| Read File | file | read | Passed |
| Read Delimited File Batches | file | read_batch_delimited | Passed |
| Read Flat File Batches | file | read_batch_text | Passed |
| Read XML File Batches | file | read_batch_xml | Passed |
| Read JSON File Batches | file | read_batch_json | Passed |
| Write File | file | write | Passed |
| List Files | file | list | Passed |
| Delete File | file | delete | Passed |
| Rename File | file | rename | Passed |
| Copy File | file | copy | Passed |
| File Checksum | file | checksum | Passed |
| Compare File Content | file | compare_content | Passed |
| Create Directory | file | mkdir | Passed |
| File Exists | file | exists | Passed |
| File Path Parts | file | path_parts | Passed |
| File Poller | file | poll | Passed |
| FTP Get | ftp | get | Passed |
| FTP Put | ftp | put | Passed |
| FTP Delete | ftp | delete | Passed |
| FTP Directory | ftp | dir | Passed |
| FTP Change Directory | ftp | change_dir | Passed |
| SFTP Get | sftp | get | Passed |
| SFTP Put | sftp | put | Passed |
| SFTP Delete | sftp | delete | Passed |
| SFTP Directory | sftp | dir | Passed |
| SFTP Change Directory | sftp | change_dir | Passed |
| HTTP Listener | http_listener | listen | Passed |
| HTTP Request | http | request | Passed |
| Read Server-Sent Events | http | sse_read | Passed |
| WebSocket Exchange | http | websocket_exchange | Passed |
| HTTP Write Preconditions | http | write_precondition | Passed |
| HTTP Response | http_response | response | Passed |
| REST API Receiver | rest | receiver | Passed |
| REST API Invoke | rest | invoke | Passed |
| SOAP Service | soap | service | Passed |
| SOAP Request Reply | soap | request_reply | Passed |
| EMS Queue Receiver | ems | queue_receiver | Passed |
| EMS Topic Subscriber | ems | topic_subscriber | Passed |
| EMS Queue Sender | ems | send | Passed |
| EMS Topic Publisher | ems | publish | Passed |
| EMS Request Reply | ems | request_reply | Passed |
| EMS Reply | ems | reply | Passed |
| Get JMS Queue Message | jms | get_queue_message | Passed |
| JMS Receive Message | jms | receive_message | Passed |
| JMS Request Reply | jms | request_reply | Passed |
| JMS Send Message | jms | send_message | Passed |
| Reply to JMS Message | jms | reply_message | Passed |
| Wait for JMS Request | jms | wait_request | Passed |
| Kafka Receive Message | kafka | receive | Passed |
| Kafka Send Message | kafka | send | Passed |
| Kafka Get Messages | kafka | get | Passed |
| Pub/Sub Subscriber | pubsub | subscribe | Passed |
| Pub/Sub Publisher | pubsub | publish | Passed |
| Dynamic Connection | sap | dynamic_connection | Passed |
| IDoc Acknowledgment | sap | idoc_acknowledgment | Passed |
| IDoc Confirmation | sap | idoc_confirmation | Passed |
| IDoc Converter | sap | idoc_converter | Passed |
| IDoc Listener | sap | idoc_listener | Passed |
| IDoc Parser | sap | idoc_parser | Passed |
| IDoc Reader | sap | idoc_reader | Passed |
| Post IDoc to SAP | sap | post_idoc | Passed |
| IDoc Renderer | sap | idoc_renderer | Passed |
| RFC BAPI Listener | sap | rfc_bapi_listener | Passed |
| Invoke RFC BAPI in SAP | sap | invoke_rfc_bapi | Passed |
| Reply from RFC BAPI in SAP | sap | reply_rfc_bapi | Passed |
| Read Table | sap | read_table | Passed |
| JDBC Create | jdbc | insert | Passed |
| JDBC Update | jdbc | update | Passed |
| JDBC Query | jdbc | query | Passed |
| JDBC Metadata | jdbc | metadata | Passed |
| JDBC Health Check | jdbc | health_check | Passed |
| JDBC Truncate | jdbc | truncate | Passed |
| JDBC Delete | jdbc | delete | Passed |
| Stored Procedure | jdbc | call | Passed |
| Dynamic SQL | jdbc | dynamic | Passed |
| Snowflake Insert | snowflake | insert | Passed |
| Snowflake Query | snowflake | query | Passed |
| Snowflake Update | snowflake | update | Passed |
| Snowflake Delete | snowflake | delete | Passed |
| Snowflake Bulk Load | snowflake | bulk_load | Passed |
| AMQP Receive Message | amqp | receive | Passed |
| AMQP Get Message | amqp | get | Passed |
| AMQP Send Message | amqp | send | Passed |
| AMQP Dead Letter Message | amqp | dead_letter | Passed |
| Parse XML | xml | parse | Passed |
| Render XML | xml | render | Passed |
| Parse JSON | json | parse | Passed |
| Render JSON | json | render | Passed |
| Parse Avro | avro | parse | Passed |
| Render Avro | avro | render | Passed |
| Parse Data | flat | parse | Passed |
| Render Data | flat | render | Passed |
| Read Excel Workbook | excel | read | Passed |
| Compress Payload | basic | compress_payload | Passed |
| Decompress Payload | basic | decompress_payload | Passed |
| Pack ZIP Archive | basic | pack_zip_payload | Passed |
| Unpack ZIP Archive | basic | unpack_zip_payload | Passed |
| Transcode Text | basic | transcode_payload_text | Passed |
| DataCompose | mapper | map | Passed |
| Transform | script_transform | transform | Passed |
| Log | log | write | Passed |
| Catch Exception | catch | catch | Passed |
| Throw Exception | throw | throw | Passed |
| Rethrow Exception | rethrow | rethrow | Passed |
| Confirm Message | confirm | acknowledge | Passed |
| Java Activity | java | invoke | Passed |
| Python Invoke | python | invoke | Passed |
| External Command | basic | external_command | Passed |
| Assign | basic | assign | Passed |
| Get Task Variable | basic | get_process_variable | Passed |
| Checkpoint | basic | checkpoint | Passed |
| Read Watermark | basic | watermark_read | Passed |
| Save Watermark | basic | watermark_save | Passed |
| Deduplicate Message | basic | deduplicate | Passed |
| Message Receipt | basic | message_receipt | Passed |
| Replay Messages | basic | replay_messages | Passed |
| Aggregate Messages | basic | aggregate_messages | Passed |
| Split Records | basic | split_records | Passed |
| Sleep | basic | sleep | Passed |
| Get Shared Variable | basic | get_shared_variable | Passed |
| Set Shared Variable | basic | set_shared_variable | Passed |
| Parse and Validate EDI | basic | edi_parse | Passed |
| Render EDI | basic | edi_render | Passed |
| Create EDI Acknowledgement | basic | edi_ack_create | Passed |
| Read EDI Acknowledgement | basic | edi_ack_read | Passed |
| AS2 Send | basic | as2_send | Passed |
| AS2 Receive | basic | as2_receive | Passed |
| AS2 Create Signed Receipt | basic | as2_receipt | Passed |
| AS2 Receive Async MDN | basic | as2_mdn_receive | Passed |
| AS2 Deliver Async MDN | basic | as2_mdn_deliver | Passed |
| AS2 Exchange Lookup | basic | as2_lookup | Passed |
| Validate AsyncAPI Message | basic | asyncapi_validate | Passed |
| Create CloudEvent | basic | cloudevent_encode | Passed |
| Parse CloudEvent | basic | cloudevent_decode | Passed |
| S3 List Objects | basic | s3_list | Passed |
| S3 Read Object | basic | s3_get | Passed |
| S3 Write Object | basic | s3_put | Passed |
| S3 Event Receiver | basic | s3_event | Passed |
| SQS Send Message | basic | sqs_send | Passed |
| SQS Receive Message | basic | sqs_receive | Passed |
| SQS Acknowledge Message | basic | sqs_ack | Passed |
| PostgreSQL Change Receiver | basic | cdc_receive | Passed |
| PostgreSQL Change Receipt | basic | cdc_ack | Passed |

## SHA-256 for tested archives

- engine.pympkg  9e938187fb7dd03a162c555a22d604f26e03911a9439f514c4807283793b62f7
- groups-engine.pympkg  e65156b4b9da7f515351c9f7d0f54a5070303acddc6ddf185616b407d3903b07
- offline.pympkg  70d1979819901671476ea583edea3dce30fd34b53a8979d0d406170481fd6749
