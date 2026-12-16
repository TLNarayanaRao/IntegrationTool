# Engine Python regression

147 activities passed in all three execution modes. The JSON report includes expected results, archive hashes, function examples and host test names.

| Coverage | Result |
|---|---|
| Studio activities | 147 / 147 |
| Native mapping examples | 124 plus 3 lazy evaluation checks |
| XPath catalog | 48 version 1.0 and 200 version 2.0 examples |
| Groups | 15 types plus 5 related scenarios |
| Routing | 14 condition examples, 20 compound predicate cases, 21 comparison cases |
| Three-level loops | 5 cases |
| Profile overrides | Packaged and extracted preflight and startup, plus 4 Control Plane HTTP cases |
| Distinct host tests | 296 passed |

- Ubuntu 24.04.5 with Python 3.12.3 in an isolated VM. Each row names a scenario with an expected output, side effect or expected fault. Multiple activities can share a flow assertion.
- Packaged and extracted runs use the same Engine Python export. Control Plane runs deploy the app to the Linux service. The matrix uses the final builds only.
- The connector tests used local services or test doubles. Artemis exercised the JMS bridge, including EMS-compatible request and reply. Native EMS, SAP, hosted Pub/Sub, cloud accounts and production Kafka were not tested live.
- The function checks use the Studio examples at DataCompose and End. Generated values such as timestamps and UUIDs use presence or type checks. The resolve-uri example without a base URI expects FONS0005 at each mapping site.
- The 14 routing examples cover the four transition types across the flow suite. Additional cases cover chained any-item predicates, comparison boundaries and three nested collection levels. These results cover the listed fixtures, not every possible flow.
- The host test count deduplicates overlapping suites. A PostgreSQL test skipped by the general run passed with the dedicated local database.

## Activity results

| Activity | ID | Fixture | Scenario | Packaged | Extracted | Control Plane |
|---|---|---|---|---|---|---|
| Aggregate Messages | basic:aggregate_messages | Local execution | suite12 / aggregate | pass | pass | pass |
| AMQP Dead Letter Message | amqp:dead_letter | Artemis broker | suite9 / Reject | pass | pass | pass |
| AMQP Get Message | amqp:get | In-memory AMQP | suite13 / amqp-get | pass | pass | pass |
| AMQP Receive Message | amqp:receive | In-memory AMQP | suite13 / amqp-receive | pass | pass | pass |
| AMQP Send Message | amqp:send | In-memory AMQP | suite13 / amqp-get | pass | pass | pass |
| AS2 Create Signed Receipt | basic:as2_receipt | Local HTTPS partners | suite8 / Receive | pass | pass | pass |
| AS2 Deliver Async MDN | basic:as2_mdn_deliver | Local HTTPS partners | suite8 / Send | pass | pass | pass |
| AS2 Exchange Lookup | basic:as2_lookup | Local HTTPS partners | suite8 / Send | pass | pass | pass |
| AS2 Receive | basic:as2_receive | Local HTTPS partners | suite8 / Receive | pass | pass | pass |
| AS2 Receive Async MDN | basic:as2_mdn_receive | Local HTTPS partners | suite8 / Callback | pass | pass | pass |
| AS2 Send | basic:as2_send | Local HTTPS partners | suite8 / Send | pass | pass | pass |
| Assign | basic:assign | Local execution | suite12 / vars | pass | pass | pass |
| Call Sub Task | call_task:call | Local execution | groups-engine / Deep-Call | pass | pass | pass |
| Catch Exception | catch:catch | Local execution | suite13 / Recovery | pass | pass | pass |
| Checkpoint | basic:checkpoint | Local execution | suite12 / checkpoint | pass | pass | pass |
| Compare File Content | file:compare_content | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Compress Payload | basic:compress_payload | Local execution | suite13 / Codecs | pass | pass | pass |
| Confirm Message | confirm:acknowledge | Local execution | suite13 / kafka-get | pass | pass | pass |
| Copy File | file:copy | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Create CloudEvent | basic:cloudevent_encode | Local execution | suite13 / CloudEvents | pass | pass | pass |
| Create Directory | file:mkdir | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Create EDI Acknowledgement | basic:edi_ack_create | Local execution | suite12 / edi | pass | pass | pass |
| DataCompose | mapper:map | Local execution | engine / Catalog | pass | pass | pass |
| Decompress Payload | basic:decompress_payload | Local execution | suite13 / Codecs | pass | pass | pass |
| Deduplicate Message | basic:deduplicate | Local execution | suite12 / replay | pass | pass | pass |
| Delete File | file:delete | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Dynamic Connection | sap:dynamic_connection | SAP mock adapter | suite17 / verify-dynamic_connection | pass | pass | pass |
| Dynamic SQL | jdbc:dynamic | SQLite | suite12 / truncate | pass | pass | pass |
| EMS Queue Receiver | ems:queue_receiver | Artemis via JMS bridge | suite16 / ems-service | pass | pass | pass |
| EMS Queue Sender | ems:send | In-memory EMS | suite13 / ems-queue_receiver | pass | pass | pass |
| EMS Reply | ems:reply | Artemis via JMS bridge | suite16 / ems-service | pass | pass | pass |
| EMS Request Reply | ems:request_reply | Artemis via JMS bridge | suite16 / ems-client | pass | pass | pass |
| EMS Topic Publisher | ems:publish | In-memory EMS | suite13 / ems-topic_subscriber | pass | pass | pass |
| EMS Topic Subscriber | ems:topic_subscriber | In-memory EMS | suite13 / ems-topic_subscriber | pass | pass | pass |
| End | end:end | Local execution | suite12 / vars | pass | pass | pass |
| External Command | basic:external_command | Local execution | extras / Command | pass | pass | pass |
| File Checksum | file:checksum | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| File Exists | file:exists | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| File Path Parts | file:path_parts | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| File Poller | file:poll | Local execution | extras / Poll | pass | pass | pass |
| FTP Change Directory | ftp:change_dir | Local FTP server | suite15 / ftp | pass | pass | pass |
| FTP Delete | ftp:delete | Local FTP server | suite15 / ftp | pass | pass | pass |
| FTP Directory | ftp:dir | Local FTP server | suite15 / ftp | pass | pass | pass |
| FTP Get | ftp:get | Local FTP server | suite15 / ftp | pass | pass | pass |
| FTP Put | ftp:put | Local FTP server | suite15 / ftp | pass | pass | pass |
| Get JMS Queue Message | jms:get_queue_message | In-memory JMS | suite13 / jms-get_queue_message | pass | pass | pass |
| Get Shared Variable | basic:get_shared_variable | Local execution | suite12 / vars | pass | pass | pass |
| Get Task Variable | basic:get_process_variable | Local execution | suite12 / vars | pass | pass | pass |
| HTTP Listener | http_listener:listen | Loopback HTTP | suite18 / http_listener | pass | pass | pass |
| HTTP Request | http:request | Loopback HTTP or policy evaluation | witness / http | pass | pass | pass |
| HTTP Response | http_response:response | Local execution | suite18 / http_listener | pass | pass | pass |
| HTTP Write Preconditions | http:write_precondition | Loopback HTTP or policy evaluation | suite12 / precondition | pass | pass | pass |
| IDoc Acknowledgment | sap:idoc_acknowledgment | SAP mock adapter | suite17 / verify-idoc_acknowledgment | pass | pass | pass |
| IDoc Confirmation | sap:idoc_confirmation | SAP mock adapter | suite17 / verify-idoc_confirmation | pass | pass | pass |
| IDoc Converter | sap:idoc_converter | SAP mock adapter | suite12 / sap-idoc_converter | pass | pass | pass |
| IDoc Listener | sap:idoc_listener | SAP mock adapter | suite12 / sap-idoc_listener | pass | pass | pass |
| IDoc Parser | sap:idoc_parser | SAP mock adapter | suite12 / sap-idoc_parser | pass | pass | pass |
| IDoc Reader | sap:idoc_reader | SAP mock adapter | suite17 / verify-idoc_reader | pass | pass | pass |
| IDoc Renderer | sap:idoc_renderer | SAP mock adapter | suite17 / verify-idoc_renderer | pass | pass | pass |
| Invoke RFC BAPI in SAP | sap:invoke_rfc_bapi | SAP mock adapter | suite17 / verify-invoke_rfc_bapi | pass | pass | pass |
| Java Activity | java:invoke | Local execution | witness / Java | pass | pass | pass |
| JDBC Create | jdbc:insert | SQLite | suite13 / Database | pass | pass | pass |
| JDBC Delete | jdbc:delete | SQLite | suite13 / Database | pass | pass | pass |
| JDBC Health Check | jdbc:health_check | SQLite | suite13 / Database | pass | pass | pass |
| JDBC Metadata | jdbc:metadata | SQLite | suite13 / Database | pass | pass | pass |
| JDBC Query | jdbc:query | SQLite | suite12 / truncate | pass | pass | pass |
| JDBC Truncate | jdbc:truncate | SQLite | suite12 / truncate | pass | pass | pass |
| JDBC Update | jdbc:update | SQLite | suite12 / truncate | pass | pass | pass |
| JMS Receive Message | jms:receive_message | In-memory JMS | suite13 / jms-receive_message | pass | pass | pass |
| JMS Request Reply | jms:request_reply | Artemis via JMS bridge | suite16 / jms-client | pass | pass | pass |
| JMS Send Message | jms:send_message | In-memory JMS | suite13 / jms-get_queue_message | pass | pass | pass |
| Kafka Get Messages | kafka:get | In-memory Kafka | suite13 / kafka-get | pass | pass | pass |
| Kafka Receive Message | kafka:receive | In-memory Kafka | suite13 / kafka-receive | pass | pass | pass |
| Kafka Send Message | kafka:send | In-memory Kafka | suite13 / kafka-get | pass | pass | pass |
| List Files | file:list | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Log | log:write | Local execution | suite18 / http_listener | pass | pass | pass |
| Message Receipt | basic:message_receipt | Local execution | suite12 / replay | pass | pass | pass |
| Pack ZIP Archive | basic:pack_zip_payload | Local execution | suite12 / codec | pass | pass | pass |
| Parse and Validate EDI | basic:edi_parse | Local execution | suite12 / edi | pass | pass | pass |
| Parse Avro | avro:parse | Local execution | witness / Avro | pass | pass | pass |
| Parse CloudEvent | basic:cloudevent_decode | Local execution | suite13 / CloudEvents | pass | pass | pass |
| Parse Data | flat:parse | Local execution | groups-engine / Flat-File | pass | pass | pass |
| Parse JSON | json:parse | Local execution | groups-engine / Local-Formats | pass | pass | pass |
| Parse XML | xml:parse | Local execution | groups-engine / Scope | pass | pass | pass |
| Post IDoc to SAP | sap:post_idoc | SAP mock adapter | suite17 / verify-post_idoc | pass | pass | pass |
| PostgreSQL Change Receipt | basic:cdc_ack | PostgreSQL | suite9 / CDC | pass | pass | pass |
| PostgreSQL Change Receiver | basic:cdc_receive | PostgreSQL | suite9 / CDC | pass | pass | pass |
| Pub/Sub Publisher | pubsub:publish | In-memory Pub/Sub | suite13 / pubsub-subscribe | pass | pass | pass |
| Pub/Sub Subscriber | pubsub:subscribe | In-memory Pub/Sub | suite13 / pubsub-subscribe | pass | pass | pass |
| Python Invoke | python:invoke | Local execution | witness / Python | pass | pass | pass |
| Read Delimited File Batches | file:read_batch_delimited | Local execution | suite13 / Batch-delimited | pass | pass | pass |
| Read EDI Acknowledgement | basic:edi_ack_read | Local execution | suite12 / edi | pass | pass | pass |
| Read Excel Workbook | excel:read | Local execution | witness / Excel | pass | pass | pass |
| Read File | file:read | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Read Flat File Batches | file:read_batch_text | Local execution | suite13 / Batch-text | pass | pass | pass |
| Read JSON File Batches | file:read_batch_json | Local execution | suite13 / Batch-json | pass | pass | pass |
| Read Server-Sent Events | http:sse_read | Loopback HTTP or policy evaluation | witness / SSE | pass | pass | pass |
| Read Table | sap:read_table | SAP mock adapter | suite17 / verify-read_table | pass | pass | pass |
| Read Watermark | basic:watermark_read | Local execution | suite13 / Watermarks | pass | pass | pass |
| Read XML File Batches | file:read_batch_xml | Local execution | suite13 / Batch-xml | pass | pass | pass |
| Rename File | file:rename | Local execution | suite13 / FileRoundtrip | pass | pass | pass |
| Render Avro | avro:render | Local execution | witness / Avro | pass | pass | pass |
| Render Data | flat:render | Local execution | suite12 / flat | pass | pass | pass |
| Render EDI | basic:edi_render | Local execution | suite12 / edi | pass | pass | pass |
| Render JSON | json:render | Local execution | groups-engine / Local-Formats | pass | pass | pass |
| Render XML | xml:render | Local execution | suite12 / xml | pass | pass | pass |
| Replay Messages | basic:replay_messages | Local execution | suite12 / replay | pass | pass | pass |
| Reply from RFC BAPI in SAP | sap:reply_rfc_bapi | SAP mock adapter | suite12 / sap-reply_rfc_bapi | pass | pass | pass |
| Reply to JMS Message | jms:reply_message | Artemis via JMS bridge | suite16 / jms-service | pass | pass | pass |
| REST API Invoke | rest:invoke | Loopback REST | witness / rest | pass | pass | pass |
| REST API Receiver | rest:receiver | Loopback REST | suite18 / rest | pass | pass | pass |
| Rethrow Exception | rethrow:rethrow | Local execution | suite9 / Rethrow | pass | pass | pass |
| RFC BAPI Listener | sap:rfc_bapi_listener | SAP mock adapter | suite12 / sap-rfc_bapi_listener | pass | pass | pass |
| S3 Event Receiver | basic:s3_event | Moto with boto3 | suite9 / Notification | pass | pass | pass |
| S3 List Objects | basic:s3_list | Moto with boto3 | suite9 / Storage | pass | pass | pass |
| S3 Read Object | basic:s3_get | Moto with boto3 | suite9 / Storage | pass | pass | pass |
| S3 Write Object | basic:s3_put | Moto with boto3 | suite9 / Storage | pass | pass | pass |
| Save Watermark | basic:watermark_save | Local execution | suite13 / Watermarks | pass | pass | pass |
| Scheduler | timer:schedule | Local execution | suite12 / timer | pass | pass | pass |
| Set Shared Variable | basic:set_shared_variable | Local execution | suite12 / vars | pass | pass | pass |
| SFTP Change Directory | sftp:change_dir | Local SFTP server | suite15 / sftp | pass | pass | pass |
| SFTP Delete | sftp:delete | Local SFTP server | suite15 / sftp | pass | pass | pass |
| SFTP Directory | sftp:dir | Local SFTP server | suite15 / sftp | pass | pass | pass |
| SFTP Get | sftp:get | Local SFTP server | suite15 / sftp | pass | pass | pass |
| SFTP Put | sftp:put | Local SFTP server | suite15 / sftp | pass | pass | pass |
| Sleep | basic:sleep | Local execution | suite12 / checkpoint | pass | pass | pass |
| Snowflake Bulk Load | snowflake:bulk_load | Snowflake client + fakesnow | suite11 / Bulk | pass | pass | pass |
| Snowflake Delete | snowflake:delete | Snowflake client + fakesnow | suite11 / CRUD | pass | pass | pass |
| Snowflake Insert | snowflake:insert | Snowflake client + fakesnow | suite11 / CRUD | pass | pass | pass |
| Snowflake Query | snowflake:query | Snowflake client + fakesnow | suite11 / CRUD | pass | pass | pass |
| Snowflake Update | snowflake:update | Snowflake client + fakesnow | suite11 / CRUD | pass | pass | pass |
| SOAP Request Reply | soap:request_reply | Loopback SOAP | suite8 / SOAP | pass | pass | pass |
| SOAP Service | soap:service | Loopback SOAP | suite18 / soap | pass | pass | pass |
| Split Records | basic:split_records | Local execution | suite13 / Split | pass | pass | pass |
| SQS Acknowledge Message | basic:sqs_ack | Moto with boto3 | suite9 / Queue | pass | pass | pass |
| SQS Receive Message | basic:sqs_receive | Moto with boto3 | suite9 / Queue | pass | pass | pass |
| SQS Send Message | basic:sqs_send | Moto with boto3 | suite9 / Queue | pass | pass | pass |
| Start | start:start | Local execution | suite12 / vars | pass | pass | pass |
| Stored Procedure | jdbc:call | PostgreSQL | suite9 / Procedure | pass | pass | pass |
| Throw Exception | throw:throw | Local execution | suite13 / Recovery | pass | pass | pass |
| Transcode Text | basic:transcode_payload_text | Local execution | suite12 / transcode | pass | pass | pass |
| Transform | script_transform:transform | Local execution | suite12 / transform | pass | pass | pass |
| Unpack ZIP Archive | basic:unpack_zip_payload | Local execution | suite12 / codec | pass | pass | pass |
| Validate AsyncAPI Message | basic:asyncapi_validate | Local execution | witness / AsyncAPI | pass | pass | pass |
| Wait for JMS Request | jms:wait_request | Artemis via JMS bridge | suite16 / jms-service | pass | pass | pass |
| WebSocket Exchange | http:websocket_exchange | Loopback HTTP or policy evaluation | witness / WebSocket | pass | pass | pass |
| Write File | file:write | Local execution | suite13 / FileRoundtrip | pass | pass | pass |

## Conditions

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

## Group types

Scope, None, Critical-Section, JDBC-Transaction, If, While-True, Repeat-Until-True, Repeat-on-Error, For-Each, Iterate, Parallel-For-Each, Pick-First, First-Successful, Scatter-Gather, Background-Scope

## Native mapping examples

abs, add, addDays, addHours, addMinutes, addMonths, addSeconds, aggregateRecords, average, base64Decode, base64Encode, boolean, capitalize, ceiling, chunks, clamp, coalesce, compare, concat, contains, count, currentDate, currentDateTime, currentTime, dateDifference, day, decimalMath, deduplicateRecords, deepEqual, default, distinctValues, divide, empty, endsWith, enrich, equal, exists, filterBy, first, flatten, floor, formatDate, formatDateTime, greaterOrEqual, greaterThan, group, hash, hexDecode, hexEncode, hour, ifThenElse, indexBy, indexOf, integer, join, joinBy, joinRecords, jsonDiff, jsonMergePatch, jsonParse, jsonPatch, jsonPointer, jsonRender, last, lessOrEqual, lessThan, lookup, lookupTable, lowerCase, maskText, matches, max, min, minute, mod, modulo, month, multiply, normalizeSpace, not, notEqual, number, padLeft, padRight, parseDate, partitionBy, partitionRequired, pivotRecords, pluck, power, reconcileRecords, redactKeys, render-xml, replace, requireLookup, reverse, round, roundHalfToEven, second, sort, sortBy, split, sqrt, startsWith, string, stringLength, subsequence, substring, substringAfter, substringBefore, subtract, sum, sumBy, timezoneFromDateTime, tokenize, top, translate, trim, unpivotRecords, upperCase, urlDecode, urlEncode, uuid, year

## XPath 1.0 examples

- `boolean('ready')`
- `false()`
- `not(false())`
- `true()`
- `/orders/price[last()]/text()`
- `/orders/price[position() = 2]/text()`
- `ext:base64-to-hex('TUlOQQ==')`
- `ext:concat-sequence(/orders/price)`
- `ext:hex-to-base64('4D494E41')`
- `ext:left('ORD-123', 3)`
- `ext:lower-case('MINA')`
- `ext:right('ORD-123', 3)`
- `ext:substring-after-last('a/b/c', '/')`
- `ext:substring-before-last('a/b/c', '/')`
- `ext:timestamp()`
- `ext:trim('  MINA  ')`
- `ext:upper-case('mina')`
- `ext:xor(true(), false())`
- `project:getModuleProperty('region')`
- `id('a1')`
- `lang('en')`
- `local-name()`
- `local-name(/orders/p:item)`
- `name()`
- `name(/orders/p:item)`
- `namespace-uri()`
- `namespace-uri(/orders/p:item)`
- `ceiling(3.2)`
- `floor(3.8)`
- `number()`
- `number('12.5')`
- `round(3.6)`
- `sum(/orders/price)`
- `count(/orders/price)`
- `concat('ORD-', '123')`
- `contains('orders.csv', '.csv')`
- `normalize-space()`
- `normalize-space('  pending   review  ')`
- `starts-with('ORD-123', 'ORD-')`
- `string()`
- `string(42)`
- `string-length()`
- `string-length('MINA')`
- `substring('MINA', 2)`
- `substring('MINA', 2, 2)`
- `substring-after('ORD-123', '-')`
- `substring-before('ORD-123', '-')`
- `translate('A-B-C', '-', '_')`

## XPath 2.0 examples

- `boolean('ready')`
- `false()`
- `not(false())`
- `true()`
- `default-collation()`
- `/orders/price[last()]/text()`
- `/orders/price[position() = 2]/text()`
- `static-base-uri()`
- `adjust-date-to-timezone(xs:date('2026-03-14Z'))`
- `adjust-date-to-timezone(xs:date('2026-03-14Z'), xs:dayTimeDuration('-PT5H'))`
- `adjust-dateTime-to-timezone(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `adjust-dateTime-to-timezone(xs:dateTime('2026-03-14T15:09:26.5Z'), xs:dayTimeDuration('-PT5H'))`
- `adjust-time-to-timezone(xs:time('15:09:26.5Z'))`
- `adjust-time-to-timezone(xs:time('15:09:26.5Z'), xs:dayTimeDuration('-PT5H'))`
- `current-date()`
- `current-dateTime()`
- `current-time()`
- `day-from-date(xs:date('2026-03-14Z'))`
- `day-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `days-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `hours-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `hours-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `hours-from-time(xs:time('15:09:26.5Z'))`
- `implicit-timezone()`
- `minutes-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `minutes-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `minutes-from-time(xs:time('15:09:26.5Z'))`
- `month-from-date(xs:date('2026-03-14Z'))`
- `month-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `months-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `seconds-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `seconds-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `seconds-from-time(xs:time('15:09:26.5Z'))`
- `timezone-from-date(xs:date('2026-03-14Z'))`
- `timezone-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `timezone-from-time(xs:time('15:09:26.5Z'))`
- `year-from-date(xs:date('2026-03-14Z'))`
- `year-from-dateTime(xs:dateTime('2026-03-14T15:09:26.5Z'))`
- `years-from-duration(xs:duration('P2Y3M4DT5H6M7.5S'))`
- `ext:base64-to-hex('TUlOQQ==')`
- `ext:concat-sequence(/orders/price)`
- `ext:hex-to-base64('4D494E41')`
- `ext:left('ORD-123', 3)`
- `ext:lower-case('MINA')`
- `ext:right('ORD-123', 3)`
- `ext:substring-after-last('a/b/c', '/')`
- `ext:substring-before-last('a/b/c', '/')`
- `ext:timestamp()`
- `ext:trim('  MINA  ')`
- `ext:upper-case('mina')`
- `ext:xor(true(), false())`
- `project:getModuleProperty('region')`
- `base-uri()`
- `base-uri(/orders/p:item)`
- `data(/orders/price)`
- `document-uri(/)`
- `id('a1')`
- `id('a1', /orders)`
- `idref('a1')`
- `idref('a1', /orders)`
- `in-scope-prefixes(/orders/p:item)`
- `lang('en')`
- `lang('en', /orders/p:item)`
- `local-name()`
- `local-name(/orders/p:item)`
- `local-name-from-QName(QName('urn:mina:example', 'p:item'))`
- `name()`
- `name(/orders/p:item)`
- `namespace-uri()`
- `namespace-uri(/orders/p:item)`
- `namespace-uri-for-prefix('p', /orders/p:item)`
- `namespace-uri-from-QName(QName('urn:mina:example', 'p:item'))`
- `nilled(/orders/missing)`
- `node-name(/orders/p:item)`
- `prefix-from-QName(QName('urn:mina:example', 'p:item'))`
- `resolve-QName('p:item', /orders/p:item)`
- `root()`
- `root(/orders/p:item)`
- `abs(-12)`
- `avg((10, 20, 30))`
- `ceiling(3.2)`
- `floor(3.8)`
- `max((10, 20, 30))`
- `max((10, 20, 30), 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `min((10, 20, 30))`
- `min((10, 20, 30), 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `number()`
- `number('12.5')`
- `round(3.6)`
- `round-half-to-even(12.25)`
- `round-half-to-even(12.25, 1)`
- `sum(/orders/price)`
- `sum((), 0)`
- `matches('ORD-123', '^ORD-[0-9]+$')`
- `matches('ORD-123', '^ORD-[0-9]+$', 'i')`
- `replace('inv-23', '^inv-', 'ORDER-')`
- `replace('inv-23', '^INV-', 'ORDER-', 'i')`
- `tokenize('A   B C', '\s+')`
- `tokenize('A   B C', '\s+', 'i')`
- `count(/orders/price)`
- `deep-equal((1, 2), (1, 2))`
- `deep-equal((1, 2), (1, 2), 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `distinct-values(('US', 'CA', 'US'))`
- `distinct-values(('US', 'CA', 'US'), 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `empty(/orders/discount)`
- `exactly-one(('ORD-123'))`
- `exists(/orders/price)`
- `index-of(('A', 'B', 'A'), 'A')`
- `index-of(('A', 'B', 'A'), 'A', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `insert-before(('A', 'C'), 2, 'B')`
- `one-or-more((10, 20))`
- `remove(('A', 'B', 'C'), 2)`
- `reverse((1, 2, 3))`
- `subsequence((10, 20, 30, 40), 2)`
- `subsequence((10, 20, 30, 40), 2, 2)`
- `unordered((1, 2, 3))`
- `zero-or-one(())`
- `element-with-id('a1')`
- `element-with-id('a1', /orders)`
- `codepoint-equal('SKU-1', 'SKU-2')`
- `codepoints-to-string((65, 66, 67))`
- `compare('A', 'B')`
- `compare('A', 'B', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `concat('ORD-', '123')`
- `contains('orders.csv', '.csv')`
- `contains('orders.csv', '.csv', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `ends-with('orders.csv', '.csv')`
- `ends-with('orders.csv', '.csv', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `lower-case('MINA')`
- `normalize-space()`
- `normalize-space('  pending   review  ')`
- `normalize-unicode('café')`
- `normalize-unicode('café', 'NFC')`
- `starts-with('ORD-123', 'ORD-')`
- `starts-with('ORD-123', 'ORD-', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `string()`
- `string(42)`
- `string-join(('US', 'CA'), ' / ')`
- `string-length()`
- `string-length('MINA')`
- `string-to-codepoints('ABC')`
- `substring('MINA', 2)`
- `substring('MINA', 2, 2)`
- `substring-after('ORD-123', '-')`
- `substring-after('ORD-123', '-', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `substring-before('ORD-123', '-')`
- `substring-before('ORD-123', '-', 'http://www.w3.org/2005/xpath-functions/collation/codepoint')`
- `translate('A-B-C', '-', '_')`
- `upper-case('mina')`
- `encode-for-uri('part #1')`
- `escape-html-uri('https://example.org/café')`
- `iri-to-uri('https://example.org/café')`
- `resolve-uri('https://example.org/orders/123')`
- `resolve-uri('123', 'https://example.org/orders/')`
- `xs:ENTITIES('first second')`
- `xs:ENTITY('order')`
- `xs:ID('a1')`
- `xs:IDREF('a1')`
- `xs:IDREFS('a1 a2')`
- `xs:NCName('item')`
- `xs:NMTOKEN('ORD-123')`
- `xs:NMTOKENS('ORD-1 ORD-2')`
- `xs:Name('p:item')`
- `xs:QName('p:item')`
- `xs:anyURI('https://example.org/orders')`
- `xs:base64Binary('TUlOQQ==')`
- `xs:boolean('true')`
- `xs:byte('12')`
- `xs:date('2026-03-14Z')`
- `xs:dateTime('2026-03-14T15:09:26Z')`
- `xs:dayTimeDuration('P2DT3H')`
- `xs:decimal('12.50')`
- `xs:double('1.25E2')`
- `xs:duration('P1Y2M3DT4H')`
- `xs:float('1.25E2')`
- `xs:gDay('---14')`
- `xs:gMonth('--03')`
- `xs:gMonthDay('--03-14')`
- `xs:gYear('2026')`
- `xs:gYearMonth('2026-03')`
- `xs:hexBinary('4D494E41')`
- `xs:int('42')`
- `xs:integer('42')`
- `xs:language('en-US')`
- `xs:long('3000000000')`
- `xs:negativeInteger('-5')`
- `xs:nonNegativeInteger('0')`
- `xs:nonPositiveInteger('0')`
- `xs:normalizedString('pending   review')`
- `xs:positiveInteger('5')`
- `xs:short('120')`
- `xs:string('ORD-123')`
- `xs:time('15:09:26Z')`
- `xs:token('  pending   review  ')`
- `xs:unsignedByte('250')`
- `xs:unsignedInt('4000000000')`
- `xs:unsignedLong('9000000000000000000')`
- `xs:unsignedShort('65000')`
- `xs:untypedAtomic('ORD-123')`
- `xs:yearMonthDuration('P2Y3M')`
