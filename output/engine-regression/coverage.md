# Engine Python activity coverage

Ubuntu 24.04.5, Python 3.12.3. Each listed check was exercised from a .pympkg, from extracted source and through a local Linux Control Plane deployment. The activity catalog was also compiled and initialized one operation at a time.

Flow means the activity was part of a tested flow with output assertions. Dispatch means the operation completed in a smoke flow with a success marker. Negative means the only Linux check exercised an expected error. A fixture label identifies a simulated provider or local database. These results do not certify external systems.

| Activity | Operation | Linux check | Fixture or extra case | Expected error in separate probe |
|---|---|---|---|---|
| AMQP Dead Letter Message | amqp:dead_letter | negative | memory | Settlement token was not found or expired |
| AMQP Get Message | amqp:get | flow | memory |  |
| AMQP Receive Message | amqp:receive | flow | memory |  |
| AMQP Send Message | amqp:send | flow | memory |  |
| AS2 Create Signed Receipt | basic:as2_receipt | negative |  | Select a shared Trading Partner connection |
| AS2 Deliver Async MDN | basic:as2_mdn_deliver | negative |  | Select a shared Trading Partner connection |
| AS2 Exchange Lookup | basic:as2_lookup | negative |  | Select a shared Trading Partner connection |
| AS2 Receive | basic:as2_receive | negative |  | Select a shared Trading Partner connection |
| AS2 Receive Async MDN | basic:as2_mdn_receive | negative |  | Select a shared Trading Partner connection |
| AS2 Send | basic:as2_send | negative |  | Select a shared Trading Partner connection |
| Aggregate Messages | basic:aggregate_messages | dispatch |  |  |
| Assign | basic:assign | flow |  |  |
| Call Sub Task | call_task:call | flow |  |  |
| Catch Exception | catch:catch | flow |  |  |
| Checkpoint | basic:checkpoint | dispatch |  |  |
| Compare File Content | file:compare_content | flow |  |  |
| Compress Payload | basic:compress_payload | flow |  |  |
| Confirm Message | confirm:acknowledge | flow |  |  |
| Copy File | file:copy | flow |  |  |
| Create CloudEvent | basic:cloudevent_encode | flow |  |  |
| Create Directory | file:mkdir | flow |  |  |
| Create EDI Acknowledgement | basic:edi_ack_create | dispatch |  |  |
| DataCompose | mapper:map | flow |  |  |
| Decompress Payload | basic:decompress_payload | flow |  |  |
| Deduplicate Message | basic:deduplicate | dispatch |  |  |
| Delete File | file:delete | flow |  |  |
| Dynamic Connection | sap:dynamic_connection | dispatch | mock |  |
| Dynamic SQL | jdbc:dynamic | dispatch | SQLite |  |
| EMS Queue Receiver | ems:queue_receiver | flow | memory |  |
| EMS Queue Sender | ems:send | flow | memory |  |
| EMS Reply | ems:reply | dispatch | memory |  |
| EMS Request Reply | ems:request_reply | dispatch | memory |  |
| EMS Topic Publisher | ems:publish | flow | memory |  |
| EMS Topic Subscriber | ems:topic_subscriber | flow | memory |  |
| End | end:end | flow |  |  |
| External Command | basic:external_command | flow | Command | External Command requires a command to execute |
| FTP Change Directory | ftp:change_dir | flow | ftp | Remote path is required |
| FTP Delete | ftp:delete | flow | ftp | Remote path is required |
| FTP Directory | ftp:dir | flow | ftp | FTP host is required |
| FTP Get | ftp:get | flow | ftp | Remote path is required |
| FTP Put | ftp:put | flow | ftp | Remote path is required |
| File Checksum | file:checksum | flow |  |  |
| File Exists | file:exists | flow |  |  |
| File Path Parts | file:path_parts | flow |  |  |
| File Poller | file:poll | flow | Poll | File path is required |
| Get JMS Queue Message | jms:get_queue_message | flow | memory |  |
| Get Shared Variable | basic:get_shared_variable | dispatch |  |  |
| Get Task Variable | basic:get_process_variable | dispatch |  |  |
| HTTP Listener | http_listener:listen | dispatch |  |  |
| HTTP Request | http:request | flow | http | HTTP connection failed |
| HTTP Response | http_response:response | flow |  |  |
| HTTP Write Preconditions | http:write_precondition | dispatch |  |  |
| IDoc Acknowledgment | sap:idoc_acknowledgment | dispatch | mock |  |
| IDoc Confirmation | sap:idoc_confirmation | dispatch | mock |  |
| IDoc Converter | sap:idoc_converter | dispatch | mock |  |
| IDoc Listener | sap:idoc_listener | dispatch | mock |  |
| IDoc Parser | sap:idoc_parser | dispatch | mock |  |
| IDoc Reader | sap:idoc_reader | dispatch | mock |  |
| IDoc Renderer | sap:idoc_renderer | dispatch | mock |  |
| Invoke RFC BAPI in SAP | sap:invoke_rfc_bapi | flow | mock |  |
| JDBC Create | jdbc:insert | flow | SQLite |  |
| JDBC Delete | jdbc:delete | flow | SQLite |  |
| JDBC Health Check | jdbc:health_check | flow | SQLite |  |
| JDBC Metadata | jdbc:metadata | flow | SQLite |  |
| JDBC Query | jdbc:query | flow | SQLite |  |
| JDBC Truncate | jdbc:truncate | dispatch | SQLite |  |
| JDBC Update | jdbc:update | flow | SQLite |  |
| JMS Receive Message | jms:receive_message | flow | memory |  |
| JMS Request Reply | jms:request_reply | dispatch | memory |  |
| JMS Send Message | jms:send_message | flow | memory |  |
| Java Activity | java:invoke | flow | Java | Java Invoke requires a class name and method |
| Kafka Get Messages | kafka:get | flow | memory |  |
| Kafka Receive Message | kafka:receive | flow | memory |  |
| Kafka Send Message | kafka:send | flow | memory |  |
| List Files | file:list | flow |  |  |
| Log | log:write | flow |  |  |
| Message Receipt | basic:message_receipt | flow | Receipt | A message/correlation key of at most 512 characters is required |
| Pack ZIP Archive | basic:pack_zip_payload | dispatch |  |  |
| Parse Avro | avro:parse | flow | Avro | Map Avro bytes or base64 content up to 64 MiB |
| Parse CloudEvent | basic:cloudevent_decode | flow |  |  |
| Parse Data | flat:parse | flow |  |  |
| Parse JSON | json:parse | flow |  |  |
| Parse XML | xml:parse | flow |  |  |
| Parse and Validate EDI | basic:edi_parse | dispatch |  |  |
| Post IDoc to SAP | sap:post_idoc | dispatch | mock |  |
| PostgreSQL Change Receipt | basic:cdc_ack | negative |  | Set MINA_POSTGRES_CDC_DSN to use PostgreSQL change capture |
| PostgreSQL Change Receiver | basic:cdc_receive | negative |  | Set MINA_POSTGRES_CDC_DSN to use PostgreSQL change capture |
| Pub/Sub Publisher | pubsub:publish | flow | memory |  |
| Pub/Sub Subscriber | pubsub:subscribe | flow | memory |  |
| Python Invoke | python:invoke | flow | Python | Python Invoke requires a function name |
| REST API Invoke | rest:invoke | flow | rest | HTTP connection failed |
| REST API Receiver | rest:receiver | flow |  |  |
| RFC BAPI Listener | sap:rfc_bapi_listener | dispatch | mock |  |
| Read Delimited File Batches | file:read_batch_delimited | flow |  |  |
| Read EDI Acknowledgement | basic:edi_ack_read | dispatch |  |  |
| Read Excel Workbook | excel:read | flow | Excel | Excel workbook not found: . |
| Read File | file:read | flow |  |  |
| Read Flat File Batches | file:read_batch_text | flow |  |  |
| Read JSON File Batches | file:read_batch_json | flow |  |  |
| Read Server-Sent Events | http:sse_read | flow | SSE | HTTP connection failed |
| Read Table | sap:read_table | flow | mock |  |
| Read Watermark | basic:watermark_read | flow |  |  |
| Read XML File Batches | file:read_batch_xml | flow |  |  |
| Rename File | file:rename | flow |  |  |
| Render Avro | avro:render | flow | Avro | Rendering Avro requires a writer schema |
| Render Data | flat:render | dispatch |  |  |
| Render EDI | basic:edi_render | dispatch |  |  |
| Render JSON | json:render | flow |  |  |
| Render XML | xml:render | dispatch |  |  |
| Replay Messages | basic:replay_messages | dispatch |  |  |
| Reply from RFC BAPI in SAP | sap:reply_rfc_bapi | dispatch | mock |  |
| Reply to JMS Message | jms:reply_message | dispatch | memory |  |
| Rethrow Exception | rethrow:rethrow | negative |  | Rethrow requires an active caught exception |
| S3 Event Receiver | basic:s3_event | negative |  | queueUrl is required |
| S3 List Objects | basic:s3_list | negative |  | bucket is required |
| S3 Read Object | basic:s3_get | negative |  | bucket is required |
| S3 Write Object | basic:s3_put | negative |  | bucket is required |
| SFTP Change Directory | sftp:change_dir | flow | sftp | Remote path is required |
| SFTP Delete | sftp:delete | flow | sftp | Remote path is required |
| SFTP Directory | sftp:dir | flow | sftp | SFTP host is required |
| SFTP Get | sftp:get | flow | sftp | Remote path is required |
| SFTP Put | sftp:put | flow | sftp | Remote path is required |
| SOAP Request Reply | soap:request_reply | negative |  | HTTP connection failed |
| SOAP Service | soap:service | dispatch |  |  |
| SQS Acknowledge Message | basic:sqs_ack | negative |  | queueUrl is required |
| SQS Receive Message | basic:sqs_receive | negative |  | queueUrl is required |
| SQS Send Message | basic:sqs_send | negative |  | queueUrl is required |
| Save Watermark | basic:watermark_save | flow |  |  |
| Scheduler | timer:schedule | dispatch |  |  |
| Set Shared Variable | basic:set_shared_variable | dispatch |  |  |
| Sleep | basic:sleep | dispatch |  |  |
| Snowflake Bulk Load | snowflake:bulk_load | negative |  | Snowflake activity requires a valid Snowflake JDBC shared connection |
| Snowflake Delete | snowflake:delete | negative |  | Snowflake activity requires a valid Snowflake JDBC shared connection |
| Snowflake Insert | snowflake:insert | negative |  | Snowflake activity requires a valid Snowflake JDBC shared connection |
| Snowflake Query | snowflake:query | negative |  | Snowflake activity requires a valid Snowflake JDBC shared connection |
| Snowflake Update | snowflake:update | negative |  | Snowflake activity requires a valid Snowflake JDBC shared connection |
| Split Records | basic:split_records | flow |  |  |
| Start | start:start | flow |  |  |
| Stored Procedure | jdbc:call | negative | SQLite | A stored procedure or function is required |
| Throw Exception | throw:throw | flow |  |  |
| Transcode Text | basic:transcode_payload_text | dispatch |  |  |
| Transform | script_transform:transform | dispatch |  |  |
| Unpack ZIP Archive | basic:unpack_zip_payload | dispatch |  |  |
| Validate AsyncAPI Message | basic:asyncapi_validate | flow | AsyncAPI | AsyncAPI document must be an object |
| Wait for JMS Request | jms:wait_request | dispatch | memory |  |
| WebSocket Exchange | http:websocket_exchange | flow | WebSocket | WebSocket URL must use ws or wss |
| Write File | file:write | flow |  |  |

## Functions

These expressions were tested in both DataCompose and End. The suite also checked lazy fallback and conditional evaluation.

abs, add, addDays, addHours, addMinutes, addMonths, addSeconds, aggregateRecords, average, base64Decode, base64Encode, boolean, capitalize, ceiling, chunks, clamp, coalesce, compare, concat, contains, count, currentDate, currentDateTime, currentTime, dateDifference, day, decimalMath, deduplicateRecords, deepEqual, default, distinctValues, divide, empty, endsWith, enrich, equal, exists, filterBy, first, flatten, floor, formatDate, formatDateTime, greaterOrEqual, greaterThan, group, hash, hexDecode, hexEncode, hour, ifThenElse, indexBy, indexOf, integer, join, joinBy, joinRecords, jsonDiff, jsonMergePatch, jsonParse, jsonPatch, jsonPointer, jsonRender, last, lessOrEqual, lessThan, lookup, lookupTable, lowerCase, maskText, matches, max, min, minute, mod, modulo, month, multiply, normalizeSpace, not, notEqual, number, padLeft, padRight, parseDate, partitionBy, partitionRequired, pivotRecords, pluck, power, reconcileRecords, redactKeys, render-xml, replace, requireLookup, reverse, round, roundHalfToEven, second, sort, sortBy, split, sqrt, startsWith, string, stringLength, subsequence, substring, substringAfter, substringBefore, subtract, sum, sumBy, timezoneFromDateTime, tokenize, top, translate, trim, unpivotRecords, upperCase, urlDecode, urlEncode, uuid, year

## Conditions

The cases include success, conditional success, otherwise and error transitions.

- `${input.text} = "A and B > C"`
- `contains(${input.text}, "and B >")`
- `false or true and false`
- `(false or true) and true`
- `not (${input.n} < 3 or ${input.n} >= 9)`
- `not(contains(${input.text}, "or"))`
- `greaterThan(add(${input.n}, 1), 5) and empty(${input.empty})`
- `"a or b" = "a or b"`
- `"can\"t" = 'can"t'`
- `"C:\\" = "C:\\"`
- `${input.missing} > 1`
- `${input.n} > "text"`
- `null = ${input.missing}`
- `${input.n} = 5e0`

## Groups and nested execution

Scope, None, Critical-Section, JDBC-Transaction, If, While-True, Repeat-Until-True, Repeat-on-Error, For-Each, Iterate, Parallel-For-Each, Pick-First, First-Successful, Scatter-Gather, Background-Scope, Routing, Deep-Call, Nested-Condition, Flat-File, Local-Formats

The nested condition tests use an empty outer collection and a populated collection with a mix of empty and populated inner lists, including negative, zero and positive values.
