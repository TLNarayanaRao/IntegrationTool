// One worked example per activity. The generator checks every field name against the activity contract.
// "# type operation", then lines: c field = value (Configuration), i field = mapping (Input),
// o expression = meaning (Output), n = note. Fields that a schema adds are marked with "~".
const examples = String.raw`
# start start
o ${"$"}{input.orderId} = a field of the task input
o ${"$"}{context.properties.region} = a property that the calling task sent
n The Input schema of this example has the fields orderId and amount.
# end end
i ~orderId = ${"$"}{Start.orderId}
i ~status = "ACCEPTED"
n These two fields come from the Output schema chosen on End. A calling task reads them as ${"$"}{Call-Check-Order.status}.
# timer schedule
c scheduleMode = cron
c cronExpression = 0 6 * * 1-5
c timezone = Europe/Berlin
o ${"$"}{Scheduler.actualTime} = time at which this run started
# call_task call
c taskId = Check-Order
i ~orderId = ${"$"}{Read-Order.orderId}
i ~$properties.0.name = region
i ~$properties.0.value = ${"$"}{Read-Order.country}
o ${"$"}{Call-Check-Order.status} = a field that the End of Check-Order returns
n In the Input tab, the last two lines are Property [1] with its Name and Value. Check-Order reads the value as ${"$"}{context.properties.region}.
# file read
i path = ${"$"}{List-Files.files.0.fullName}
c readAs = Text
c encoding = UTF-8
o ${"$"}{Read-File.textContent} = text of the file
o ${"$"}{Read-File.fileInfo.size} = size in bytes
# file read_batch_delimited
c delimiter = ,
c hasHeader = on
c batchSize = 1000
i path = /data/in/orders.csv
o ${"$"}{Read-Batch.records} = up to 1000 records
o ${"$"}{Read-Batch.endOfFile} = true when the file is finished
n Put it in a Repeat Until True loop with the condition ${"$"}{Read-Batch.endOfFile} == true.
# file read_batch_text
c batchSize = 5000
i path = /data/in/events.log
o ${"$"}{Read-Batch.records} = up to 5000 lines
n Put it in a Repeat Until True loop with the condition ${"$"}{Read-Batch.endOfFile} == true.
# file read_batch_xml
c recordElement = order
c batchSize = 200
i path = /data/in/orders.xml
o ${"$"}{Read-Batch.records} = up to 200 order elements
n Put it in a Repeat Until True loop with the condition ${"$"}{Read-Batch.endOfFile} == true.
# file read_batch_json
c jsonLayout = JSON Lines
c batchSize = 500
i path = /data/in/orders.jsonl
o ${"$"}{Read-Batch.records} = up to 500 records
n Put it in a Repeat Until True loop with the condition ${"$"}{Read-Batch.endOfFile} == true.
# file write
c overwrite = on
c createDirectories = on
i path = concat("/data/out/order-", ${"$"}{Start.orderId}, ".json")
i textContent = ${"$"}{Render-Order.jsonString}
o ${"$"}{Write-File.fileInfo.fullName} = full path of the written file
# file list
c pattern = orders-*.csv
c listType = Only Files
c sortBy = Last Modified
i path = /data/in
o ${"$"}{List-Files.files} = list to use in For Each
o ${"$"}{List-Files.count} = number of files
# file delete
c ignoreMissing = on
i path = ${"$"}{Read-File.fileInfo.fullName}
o ${"$"}{Delete-File.count} = number of deleted files
# file rename
c createDirectories = on
i path = /data/in/orders.csv
i destination = /data/archive/orders-2026-03-01.csv
o ${"$"}{Rename-File.fileInfo.fullName} = new path
# file copy
c overwrite = on
i path = /data/out/orders.csv
i destination = /backup/orders.csv
o ${"$"}{Copy-File.success} = true after the copy
# file checksum
c checksumAlgorithm = SHA-256
c failOnChecksumMismatch = on
i path = /data/in/orders.csv
i expectedChecksum = ${"$"}{Read-Checksum.textContent}
o ${"$"}{File-Checksum.checksum} = SHA-256 of the file
# file compare_content
i path = /data/in/orders.csv
i comparisonPath = /data/archive/orders.csv
o ${"$"}{Compare.identical} = true when both files hold the same bytes
# file mkdir
c allowExisting = on
i path = /data/out/2026/03
o ${"$"}{Create-Directory.created} = true when the folder is new
# file exists
i path = /data/in/orders.done
o ${"$"}{File-Exists.exists} = use it in a condition: ${"$"}{File-Exists.exists} == true
# file path_parts
i path = /data/in/orders.csv
o ${"$"}{Parts.stem} = orders
o ${"$"}{Parts.extension} = .csv
o ${"$"}{Parts.parent} = /data/in
# file wait
c waitFor = Exists
c timeoutSeconds = 300
c stableSeconds = 2
i path = /data/in/orders.done
o ${"$"}{Wait.completed} = true when the file arrived in time
# file poll
c path = /data/in
c pattern = orders-*.csv
c eventType = Created
c pollInterval = 5
c postAction = Move
c moveTo = /data/archive
o ${"$"}{File-Poller.files.0.fullName} = path of the new file
# ftp get
i remotePath = out/orders.csv
o ${"$"}{FTP-Get.contentBase64} = content of the file as Base64
n Map Local file for large files. The content then goes straight to disk and localPath returns the path.
# ftp put
i remotePath = in/orders.csv
i content = ${"$"}{Render-Orders.text}
o ${"$"}{FTP-Put.success} = true after the upload
# ftp delete
i remotePath = out/orders.csv
o ${"$"}{FTP-Delete.success} = true after the file was deleted
# ftp dir
i remotePath = out
o ${"$"}{FTP-Directory.entries} = list to use in For Each
# ftp change_dir
i remotePath = out/2026
o ${"$"}{Change-Directory.remotePath} = the folder that was opened
# sftp get
i remotePath = /out/orders.csv
o ${"$"}{SFTP-Get.contentBase64} = content of the file as Base64
n Map Local file for large files. The content then goes straight to disk and localPath returns the path.
# sftp put
i remotePath = /in/orders.csv
i content = ${"$"}{Render-Orders.text}
i atomicUpload = true
o ${"$"}{SFTP-Put.success} = true after the upload
# sftp delete
i remotePath = /out/orders.csv
o ${"$"}{SFTP-Delete.success} = true after the file was deleted
# sftp dir
i remotePath = /out
o ${"$"}{SFTP-Directory.entries} = list to use in For Each
# sftp change_dir
i remotePath = /out/2026
o ${"$"}{Change-Directory.remotePath} = the folder that was opened
# http_listener listen
c path = /orders/{orderId}
c methods = POST
o ${"$"}{HTTP-Listener.pathParameters.orderId} = value from the address
o ${"$"}{HTTP-Listener.body.customer.name} = a field of the JSON body
o ${"$"}{HTTP-Listener.headers.x-request-id} = a header; names are in lower case
# http request
c resourceId = Orders-API (an HTTP Client Connection)
i RestInputRequest.Config.requestURI = /orders/{orderId}
i RestInputRequest.Config.URIParameters = {"orderId": ${"$"}{Start.orderId}}
i RestInputRequest.Config.Method = "GET"
i RestInputRequest.CustomHeaders.name = "X-Request-ID"
i RestInputRequest.CustomHeaders.value = ${"$"}{context.correlationId}
o ${"$"}{HTTP-Request.RestOutputResponse.body.status} = a field of the JSON response
o ${"$"}{HTTP-Request.RestOutputResponse.statusLine.statusCode} = HTTP status, for example 200
# http sse_read
i RestInputRequest.Config.requestURI = https://events.example.org/stream
i RestInputRequest.Config.maxEvents = 10
o ${"$"}{Read-Events.events} = up to 10 events
# http websocket_exchange
i RestInputRequest.Config.requestURI = wss://prices.example.org/feed
i RestInputRequest.Config.RequestBody = {"subscribe": "EURUSD"}
i RestInputRequest.Config.maxEvents = 1
o ${"$"}{WebSocket.events.0} = first reply
# http write_precondition
c requireWritePrecondition = on
i RestInputRequest.Headers = ${"$"}{HTTP-Listener.headers}
i RestInputRequest.Config.currentETag = ${"$"}{Read-Order.rows.0.etag}
o ${"$"}{Preconditions.allowed} = use it in the condition before the update
o ${"$"}{Preconditions.statusCode} = 412 or 428 when the write is not allowed
# http_response response
c statusCode = 201
c contentType = application/json
i body = {"orderId": ${"$"}{Insert-Order.lastInsertId}}
# rest receiver
c path = /orders/{orderId}
c methods = GET
o ${"$"}{REST-Receiver.pathParameters.orderId} = value from the address
o ${"$"}{REST-Receiver.query.details} = a query parameter
# rest invoke
c resourceId = Orders-API (an HTTP Client Connection)
i RestInputRequest.Config.requestURI = /orders
i RestInputRequest.Config.Method = "POST"
i RestInputRequest.Config.RequestBody = ${"$"}{Build-Order.result}
o ${"$"}{REST-Invoke.RestOutputResponse.body.orderId} = a field of the JSON response
# soap service
c path = /services/orders
c operationName = CreateOrder
o ${"$"}{SOAP-Service.envelope} = SOAP message that the caller sent
o ${"$"}{SOAP-Service.operation} = name of the called operation
# soap request_reply
c operationName = GetOrder
i ~envelope = the fields of the request message, one by one, after a WSDL is loaded
o ${"$"}{SOAP-Request.body} = the reply
# jms get_queue_message
c queue = orders.in
c maxMessages = 1
o ${"$"}{Get-Message.received} = false when the queue was empty
o ${"$"}{Get-Message.body.orderId} = a field of a JSON message
# jms receive_message
c messagingStyle = Queue
c destination = orders.in
c acknowledgeMode = After job succeeds
o ${"$"}{Receive-Order.body.orderId} = a field of a JSON message
o ${"$"}{Receive-Order.properties.region} = a message property
# jms request_reply
c destination = price.request
c requestTimeout = 10000
i message = {"sku": ${"$"}{Start.sku}}
o ${"$"}{Ask-Price.received} = false when no reply came in time
o ${"$"}{Ask-Price.body.price} = a field of the reply
# jms send_message
c destination = orders.out
c deliveryMode = Persistent
i message = ${"$"}{Build-Order.result}
i dynamicProperties = {"region": "EU"}
o ${"$"}{Send-Order.messageId} = ID that the broker gave
# jms reply_message
i message = {"status": "ACCEPTED"}
o ${"$"}{Reply.messageId} = ID of the reply
n Leave Destination blank to answer to the reply address of the request.
# jms wait_request
c destination = price.request
c receiveTimeout = 30000
o ${"$"}{Wait-Request.received} = false when no request came in time
o ${"$"}{Wait-Request.replyTo} = address for the answer
# pubsub subscribe
c subscription = orders-sub
c valueDeserializer = JSON
c acknowledgeMode = Client
o ${"$"}{Subscriber.Data.orderId} = a field of the message
o ${"$"}{Subscriber.Attributes.region} = an attribute of the message
n With Client, call Confirm Message with ${"$"}{Subscriber.ackId} after the work is done.
# pubsub publish
c topic = orders
c waitForDelivery = on
i data = ${"$"}{Build-Order.result}
i attributes = {"region": "EU"}
o ${"$"}{Publisher.providerMessageId} = ID that Pub/Sub gave
# jdbc insert
i ~parameters.orderId = ${"$"}{Start.orderId}
i ~parameters.amount = ${"$"}{Start.amount}
o ${"$"}{Insert-Order.noOfUpdates} = number of inserted rows
n SQL: INSERT INTO orders (id, amount) VALUES (:orderId, :amount)
# jdbc update
i ~parameters.status = "SHIPPED"
i ~parameters.orderId = ${"$"}{Start.orderId}
o ${"$"}{Update-Order.noOfUpdates} = 0 when no row matched
n SQL: UPDATE orders SET status = :status WHERE id = :orderId
# jdbc query
c maxRows = 100
i ~parameters.status = "OPEN"
o ${"$"}{Read-Orders.rows} = list of rows
o ${"$"}{Read-Orders.rows.0.customer_name} = a column of the first row
n SQL: SELECT id, customer_name FROM orders WHERE status = :status ORDER BY id
# jdbc metadata
i schema = public
o ${"$"}{Metadata.tables.0.columns} = columns of the first table
# jdbc health_check
o ${"$"}{Health-Check.ok} = true when the database answers
# jdbc truncate
o ${"$"}{Truncate.rowCount} = number that the driver reports, often 0
n SQL: TRUNCATE TABLE orders_staging. It removes all rows of the table. This cannot be undone outside a transaction.
# jdbc delete
i ~parameters.before = ${"$"}{Start.cutoffDate}
o ${"$"}{Delete-Orders.noOfUpdates} = number of deleted rows
n SQL: DELETE FROM orders WHERE created_at < :before
# jdbc call
c procedure = add_order
i ~parameters.p_customer = ${"$"}{Start.customer}
o ${"$"}{Call-Procedure.outParameters.p_order_id} = an output parameter
# jdbc dynamic
c overrideSqlStatement = on
i SqlStatement = ${"$"}{Choose-Query.result}
i parameters = {"status": "OPEN"}
o ${"$"}{Dynamic-SQL.rows} = list of rows
n Take the SQL only from the project or its properties, never from a request.
# snowflake insert
c tableName = ORDERS
i records = ${"$"}{Map-Orders.result.rows}
o ${"$"}{Insert.rowsAffected} = number of inserted rows
# snowflake query
c statement = SELECT ID, TOTAL FROM ORDERS WHERE STATUS = ?
c maximumRows = 100
i parameters = ["OPEN"]
o ${"$"}{Query.rows.0.TOTAL} = a column of the first row
# snowflake update
c valueColumns = STATUS
c parameterColumns = ID
i records = [{"ID": 17, "STATUS": "SHIPPED"}]
o ${"$"}{Update.rowsAffected} = number of changed rows
# snowflake delete
c parameterColumns = ID
i records = [{"ID": 17}]
o ${"$"}{Delete.rowsAffected} = number of deleted rows
# snowflake bulk_load
c stageType = UserStage
c fileFormat = DelimitedFiles
i filePath = /data/out/orders.csv
o ${"$"}{Bulk-Load.loadResults.0.ROWS_LOADED} = number of loaded rows
# amqp receive
c entityType = Queue
c queueName = orders.in
c acknowledgeMode = After job succeeds
o ${"$"}{Receive.body} = content of the message
n The message is confirmed when the job succeeds, and returns to the queue when it fails. With Client, call Confirm Message with ${"$"}{Receive.ackId} after the work is done.
# amqp get
c queueName = orders.in
c receiveTimeoutSeconds = 5
o ${"$"}{Get-Message.received} = false when the queue was empty
# amqp send
c destinationType = Queue
c queueName = orders.out
i body = ${"$"}{Build-Order.result}
o ${"$"}{Send.MessageId} = ID of the message
# amqp dead_letter
i settlementToken = ${"$"}{Receive.settlementToken}
i deadLetterReason = "INVALID_ORDER"
i deadLetterErrorDescription = ${"$"}{context.error.message}
o ${"$"}{Dead-Letter.status} = result
# xml parse
i xmlString = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-XML.order.customer.name} = an element, when an XSD with the root order is selected
# xml render
i ~order.orderId = ${"$"}{Start.orderId}
o ${"$"}{Render-XML.xmlString} = <order><orderId>17</orderId></order>
# json parse
i jsonString = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-JSON.customer.name} = a field, when a schema is selected
# json render
i ~orderId = ${"$"}{Start.orderId}
c prettyPrint = on
o ${"$"}{Render-JSON.jsonString} = {"orderId": 17}
# avro parse
i avroBytes = ${"$"}{Read-File.binaryContent}
o ${"$"}{Parse-Avro.value} = list of records from an Avro file
# avro render
c avroCodec = deflate
i value = ${"$"}{Map-Orders.result.rows}
o ${"$"}{Render-Avro.avroBytes} = file content as Base64
# flat parse
c format = delimited
c delimiter = ;
c header = on
i text = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-Data.records.0.orderId} = a column of the first record
o ${"$"}{Parse-Data.recordCount} = number of records
# flat render
c format = delimited
c delimiter = ,
c header = on
i records = ${"$"}{Read-Orders.rows}
o ${"$"}{Render-Data.text} = CSV text for Write File
# excel read
c sheetName = Orders
c headerRow = 1
i filePath = /data/in/orders.xlsx
o ${"$"}{Read-Excel.workbook.sheets.0.rows} = rows of the first sheet that was read
# excel write
c sheetName = Orders
c outputMode = file
i filePath = /data/out/orders.xlsx
i records = ${"$"}{Read-Orders.rows}
o ${"$"}{Write-Excel.sizeBytes} = size of the file
# mapper map
i ~order.id = ${"$"}{Parse-Order.orderId}
i ~order.customer = upper(${"$"}{Parse-Order.customer.name})
i ~order.country = lookupTable(${"$"}{Parse-Order.countryCode}, "Countries", "Unknown")
o ${"$"}{DataCompose.order.id} = a field of the target schema
# script_transform transform
i payload = ${"$"}{HTTP-Listener.body}
o ${"$"}{Transform.orderId} = a field that the script returns; ${"$"}{Transform} is the whole result
n Script: %mina 2.0, then output application/json, then a line with ---, then {orderId: payload.id, total: payload.net + payload.tax}
# log write
c level = INFO
i message = concat("Order ", ${"$"}{Start.orderId}, " received")
i fields = {"orderId": ${"$"}{Start.orderId}}
# catch catch
c catchAll = off
c errorType = HTTP_TIMEOUT
o ${"$"}{Catch.message} = text of the fault
o ${"$"}{Catch.activityId} = ID of the activity that failed
# throw throw
i type = "INVALID_ORDER"
i code = "ORD-17"
i message = concat("Order ", ${"$"}{Start.orderId}, " has no lines")
n A Catch with the exception type INVALID_ORDER handles it. In a Sub Task without such a Catch, the calling task receives it.
# rethrow rethrow
n Catch → Log → Rethrow writes the fault to the log and still lets the task fail.
# confirm acknowledge
i ackId = ${"$"}{Receive-Order.ackId}
o ${"$"}{Confirm.confirmed} = true when the broker accepted it
# java invoke
c mode = JAR / class
c artifactPath = /opt/mina/lib/price-tool.jar
c className = com.example.PriceTool
c method = net
i parameters = [${"$"}{Start.gross}, 19]
o ${"$"}{Java.methodReturnValue} = value that the method returned
# python invoke
c mode = Inline source
c sourceCode = def net(gross, rate): return round(gross / (1 + rate / 100), 2)
c function = net
i parameters = {"gross": ${"$"}{Start.gross}, "rate": 19}
o ${"$"}{Python.result} = value that the function returned
# basic graphql_invoke
c query = query($id: ID!) { order(id: $id) { status } }
i variables = {"id": ${"$"}{Start.orderId}}
o ${"$"}{GraphQL.data.order.status} = a field of the answer
# basic grpc_invoke
c grpcTarget = orders.internal:443
c grpcMethod = acme.orders.v1.Orders/GetOrder
c descriptorSetFile = /opt/mina/proto/orders.desc
i grpcRequest = {"order_id": ${"$"}{Start.orderId}}
o ${"$"}{gRPC.response.status} = a field of the answer
# basic odata_query
c url = https://services.example.org/odata/v4
c entitySet = Orders
c filter = Status eq {status}
i filterParameters = {"status": "OPEN"}
o ${"$"}{OData.records} = list of entities
# basic mcp_server
i request = ${"$"}{HTTP-Listener.body}
o ${"$"}{MCP-Server.body} = answer; map it to HTTP Response together with statusCode and contentType
# basic yaml_parse
i yamlText = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-YAML.data.server.port} = a value of the document
# basic yaml_render
i yamlData = {"server": {"port": 8080}}
o ${"$"}{Render-YAML.text} = YAML text
# basic protobuf_parse
c descriptorSetFile = /opt/mina/proto/orders.desc
c messageType = acme.orders.v1.Order
i protobufData = ${"$"}{Receive.body}
o ${"$"}{Parse-Protobuf.message.order_id} = a field of the message
# basic protobuf_render
c descriptorSetFile = /opt/mina/proto/orders.desc
c messageType = acme.orders.v1.Order
i protobufMessage = {"order_id": "17"}
o ${"$"}{Render-Protobuf.payload} = message as Base64
# basic copybook_parse
c copybookEncoding = cp037
c copybookRecordFormat = fixed
i copybookData = ${"$"}{Read-File.binaryContent}
o ${"$"}{Parse-Copybook.records} = list of records with the COBOL field names
# basic copybook_render
c copybookEncoding = cp037
i copybookRecords = [{"ORDER-ID": 17, "AMOUNT": "12.50"}]
o ${"$"}{Render-Copybook.payload} = records as Base64 for Write File in binary mode
# basic copybook_layout
o ${"$"}{Copybook.recordLength} = length of a record in bytes
o ${"$"}{Copybook.fields} = position, length and type of each field
# basic compress_payload
c payloadCompression = GZIP
c payloadSourceFormat = Text
i payload = ${"$"}{Render-Order.jsonString}
o ${"$"}{Compress.binaryContent} = compressed data as Base64
# basic decompress_payload
c payloadCompression = GZIP
c payloadResultFormat = Text
i payload = ${"$"}{Read-File.binaryContent}
o ${"$"}{Decompress.text} = the original text
# basic pack_zip_payload
i entries.entryPath = "orders/order-17.json"
i entries.textContent = ${"$"}{Render-Order.jsonString}
o ${"$"}{Pack-ZIP.binaryContent} = ZIP file as Base64
# basic unpack_zip_payload
i payload = ${"$"}{Read-File.binaryContent}
o ${"$"}{Unpack-ZIP.entries.0.entryPath} = name of the first file
o ${"$"}{Unpack-ZIP.entries.0.binaryContent} = its content as Base64
# basic transcode_payload_text
c sourceEncoding = EBCDIC-CP037
c targetEncoding = UTF-8
i payload = ${"$"}{Read-File.binaryContent}
o ${"$"}{Transcode.text} = the text
# basic external_command
c command = /opt/tools/convert --format pdf
c timeoutSeconds = 60
i input = ${"$"}{Render-Order.xmlString}
o ${"$"}{Command.returnCode} = 0 normally means success
o ${"$"}{Command.output} = what the program printed
# basic assign
c variable = orderCount
i value = ${"$"}{vars.orderCount} + 1
o ${"$"}{vars.orderCount} = the new value, in every later activity
# basic get_process_variable
c variable = orderCount
i default = 0
o ${"$"}{Get-Count.value} = value of the variable
# basic checkpoint
c checkpointName = after-order-saved
o ${"$"}{Checkpoint.checkpointId} = ID of the checkpoint
# basic watermark_read
c watermarkNamespace = orders-feed
i watermarkKey = "main"
o ${"$"}{Read-Watermark.watermark} = last saved position, null the first time
# basic watermark_save
c watermarkNamespace = orders-feed
i watermarkKey = "main"
i watermark = ${"$"}{Read-Orders.rows.99.updated_at}
i expectedVersion = ${"$"}{Read-Watermark.version}
o ${"$"}{Save-Watermark.saved} = false when another run saved first
# basic deduplicate
c namespace = orders
c leaseSeconds = 300
i messageKey = ${"$"}{Receive-Order.body.orderId}
i payload = ${"$"}{Receive-Order.body}
o ${"$"}{Deduplicate.accepted} = condition for going on
o ${"$"}{Deduplicate.claimToken} = pass it to Message Receipt
# basic message_receipt
c namespace = orders
c action = complete
i messageKey = ${"$"}{Deduplicate.messageKey}
i claimToken = ${"$"}{Deduplicate.claimToken}
o ${"$"}{Receipt.status} = completed
# basic replay_messages
c namespace = orders
c action = list
c limit = 50
o ${"$"}{Replay.messages} = failed and expired messages
# basic aggregate_messages
c namespace = shipments
c expectedCount = 3
i correlationKey = ${"$"}{Receive.body.orderId}
i messageId = ${"$"}{Receive.body.partId}
i payload = ${"$"}{Receive.body}
o ${"$"}{Aggregate.ready} = condition for going on
o ${"$"}{Aggregate.records} = the three messages
# basic control_totals
c amountPath = pricing.net
c onMismatch = Report
i records = ${"$"}{Parse-Data.records}
i expectedCount = ${"$"}{Parse-Trailer.count}
i expectedTotal = ${"$"}{Parse-Trailer.total}
o ${"$"}{Control-Totals.valid} = condition for going on
o ${"$"}{Control-Totals.reason} = what does not match
# basic join_records
c recordKey = customerId
c referenceKey = id
c joinMode = Left
i records = ${"$"}{Read-Orders.rows}
i referenceRows = ${"$"}{Read-Customers.rows}
o ${"$"}{Join.joined.0.record} = first order
o ${"$"}{Join.joined.0.match} = its customer, or null
# basic compare_records
c recordKey = id
i previousRows = ${"$"}{Parse-Yesterday.records}
i currentRows = ${"$"}{Parse-Today.records}
o ${"$"}{Compare.updated.0.before} = old version of a changed record
o ${"$"}{Compare.updated.0.after} = new version
# basic split_records
c batchSize = 500
i payload = ${"$"}{Parse-Data.records}
o ${"$"}{Split.batches} = list to use in For Each
# basic sleep
c unit = seconds
i duration = 5
o ${"$"}{Sleep.sleptMilliseconds} = 5000
# basic get_shared_variable
o ${"$"}{Get-Token.value} = value of the shared variable
# basic set_shared_variable
i value = ${"$"}{Get-Access.RestOutputResponse.body.access_token}
o ${"$"}{Set-Token.value} = the new value
# basic cache_get
c cacheNamespace = customers
i cacheKey = ${"$"}{Start.customerId}
o ${"$"}{Cache-Get.hit} = condition: read the database only when it is false
o ${"$"}{Cache-Get.value} = the stored value
# basic cache_put
c cacheNamespace = customers
c ttlSeconds = 600
i cacheKey = ${"$"}{Start.customerId}
i value = ${"$"}{Read-Customer.rows.0}
o ${"$"}{Cache-Put.expiresAt} = time until which it is kept
# basic cache_delete
c cacheNamespace = customers
i cacheKey = ${"$"}{Start.customerId}
o ${"$"}{Cache-Delete.deleted} = true when there was an entry
# basic rate_limit
c rateLimitKey = partner-api
c ratePerSecond = 5
c burst = 5
c rateLimitMode = wait
o ${"$"}{Rate-Limit.waitedMilliseconds} = time that this job waited
# basic claim_check_store
c claimStore = directory
c ttlSeconds = 86400
i payload = ${"$"}{Read-File.textContent}
o ${"$"}{Store.ticket} = send this small ticket instead of the payload
# basic claim_check_retrieve
i ticket = ${"$"}{Receive.body.ticket}
o ${"$"}{Retrieve.payload} = the stored payload
# basic claim_check_delete
i ticket = ${"$"}{Receive.body.ticket}
o ${"$"}{Delete.deleted} = true when it was removed
# basic resequence
c namespace = orders
c action = submit
i correlationKey = ${"$"}{Receive.body.customerId}
i sequenceNumber = ${"$"}{Receive.body.sequence}
i payload = ${"$"}{Receive.body}
o ${"$"}{Resequence.records} = messages that are now in order; use it in For Each
# basic schedule_window
c timezone = Europe/Berlin
c windows = Mon-Fri 08:00-18:00
o ${"$"}{Window.open} = condition for going on
o ${"$"}{Window.secondsUntilOpen} = time to wait
# basic store_message
c storeName = orders-out
i payload = ${"$"}{HTTP-Listener.body}
i messageKey = ${"$"}{HTTP-Listener.body.orderId}
o ${"$"}{Store.messageId} = ID of the stored message
# basic take_message
c storeName = orders-out
c maxAttempts = 4
o ${"$"}{Take.found} = false when nothing waits
o ${"$"}{Take.payload} = the message
o ${"$"}{Take.claimToken} = pass it to Settle Message
# basic settle_message
c storeName = orders-out
c outcome = delivered
i messageId = ${"$"}{Take.messageId}
i claimToken = ${"$"}{Take.claimToken}
o ${"$"}{Settle.status} = result
# basic find_changes
c changeProfile = customers-to-crm
c recordKey = id
i records = ${"$"}{Read-Customers.rows}
o ${"$"}{Find-Changes.updated} = changed records
o ${"$"}{Find-Changes.changeToken} = pass it to Confirm Changes
# basic confirm_changes
c changeProfile = customers-to-crm
i changeToken = ${"$"}{Find-Changes.changeToken}
o ${"$"}{Confirm-Changes.confirmed} = true when it was saved
# basic golden_match
c goldenDomain = customer
i source = "CRM"
i sourceId = ${"$"}{Read-Customer.rows.0.id}
i record = ${"$"}{Read-Customer.rows.0}
o ${"$"}{Match.goldenId} = ID of the golden record
# basic golden_get
c goldenDomain = customer
i source = "CRM"
i sourceId = "4711"
o ${"$"}{Golden.record} = the golden record
o ${"$"}{Golden.sources} = IDs of the record in the other systems
# basic signal_wait
c timeoutSeconds = 60
i signalKey = ${"$"}{Start.orderId}
o ${"$"}{Wait.message} = value that Notify Signal sent
# basic signal_notify
i signalKey = ${"$"}{HTTP-Listener.body.orderId}
i message = ${"$"}{HTTP-Listener.body}
o ${"$"}{Notify.delivered} = number of waiting jobs that went on
# basic hl7_parse
i hl7Message = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-HL7.values.PID-5.1} = family name of the patient
o ${"$"}{Parse-HL7.triggerEvent} = A01
# basic hl7_render
i hl7Segments = ${"$"}{Parse-HL7.segments}
o ${"$"}{Render-HL7.message} = HL7 text
# basic hl7_ack
c ackCode = AA
i hl7Message = ${"$"}{Read-File.textContent}
o ${"$"}{HL7-ACK.message} = acknowledgement text
# basic mllp_receive
c port = 2575
c acknowledgeMode = After job succeeds
c messageTypes = ADT^A01, ADT^A08
o ${"$"}{MLLP-Receive.message} = the HL7 text
o ${"$"}{MLLP-Receive.controlId} = control ID of the message
# basic mllp_reply
c ackCode = AE
i ackText = ${"$"}{context.error.message}
o ${"$"}{MLLP-Reply.replied} = true when the sender got the answer
n Set Acknowledge mode of MLLP Receive to By the flow.
# basic mllp_send
c host = hl7.example.org
c port = 2575
i message = ${"$"}{Render-HL7.message}
o ${"$"}{MLLP-Send.ackCode} = AA when it was accepted
# basic mqtt_publish
c host = mqtt.example.org
c port = 8883
c tls = on
c topic = plant/line1/temperature
i message = {"value": 21.5}
o ${"$"}{MQTT-Publish.packetId} = confirmed by the broker at QoS 1
# basic mqtt_receive
c host = mqtt.example.org
c topicFilter = plant/+/temperature
c maxMessages = 10
c waitSeconds = 5
o ${"$"}{MQTT-Receive.messages.0.payload.value} = a field of the first message
# basic edi_split
i payload = ${"$"}{Read-File.textContent}
o ${"$"}{Split-EDI.interchanges} = list to use in For Each
# basic edi_parse
c allowedTransactionTypes = 850
i payload = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-EDI.controlNumber} = control number of the interchange
o ${"$"}{Parse-EDI.segments} = list of segments
# basic edi_render
c ediRecalculateEnvelopes = on
i payload = ${"$"}{Parse-EDI}
o ${"$"}{Render-EDI.text} = EDI text
# basic edi_ack_create
c ackType = 997
i payload = ${"$"}{Parse-EDI}
i ackInterchangeControl = "000000101"
i ackGroupControl = "101"
o ${"$"}{Create-ACK.text} = EDI text of the acknowledgement
# basic edi_ack_read
i payload = ${"$"}{Read-File.textContent}
o ${"$"}{Read-ACK.transactions} = result for each transaction
# basic as2_send
c resourceId = Partner-ACME (a Trading Partner)
i payload = ${"$"}{Render-EDI.text}
o ${"$"}{AS2-Send.accepted} = true when the signed receipt is positive
# basic as2_receive
c resourceId = Partner-ACME (a Trading Partner)
i request = ${"$"}{HTTP-Listener}
o ${"$"}{AS2-Receive.interchange} = the checked EDI document
o ${"$"}{AS2-Receive.claimToken} = pass it to AS2 Create Signed Receipt
# basic as2_receipt
c disposition = processed
i messageId = ${"$"}{AS2-Receive.messageId}
i claimToken = ${"$"}{AS2-Receive.claimToken}
o ${"$"}{AS2-Receipt.receipt} = map its headers and binaryContent to HTTP Response
# basic as2_mdn_receive
i request = ${"$"}{HTTP-Listener}
o ${"$"}{AS2-MDN.accepted} = true when the partner accepted the message
# basic as2_mdn_deliver
i messageId = ${"$"}{AS2-Receipt.messageId}
o ${"$"}{AS2-Deliver.callbackStatus} = state of the delivery
# basic as2_lookup
c direction = outbound
i messageId = ${"$"}{AS2-Send.messageId}
o ${"$"}{AS2-Lookup.status} = state of the exchange
# basic asyncapi_validate
c operationId = receiveOrder
i payload = ${"$"}{Receive.body}
n The payload goes on unchanged. A message that does not match raises VALIDATION.
# basic cloudevent_encode
i eventAttributes = {"source": "/shop/orders", "type": "order.created", "id": ${"$"}{Start.orderId}}
i payload = ${"$"}{Build-Order.result}
o ${"$"}{Create-Event.id} = ID of the event
# basic cloudevent_decode
i payload = ${"$"}{HTTP-Listener.body}
o ${"$"}{Parse-Event.type} = order.created
o ${"$"}{Parse-Event.data.orderId} = a field of the business data
# basic s3_list
c bucket = orders-archive
i prefix = 2026/03/
o ${"$"}{S3-List.objects} = list to use in For Each
o ${"$"}{S3-List.continuationToken} = map it to the next call to get the next page
# basic s3_get
c bucket = orders-archive
i objectKey = 2026/03/order-17.json
o ${"$"}{S3-Read.contentBase64} = content as Base64
# basic s3_put
c bucket = orders-archive
i objectKey = concat("2026/03/order-", ${"$"}{Start.orderId}, ".json")
i payload = ${"$"}{Render-Order.jsonString}
i contentType = "application/json"
o ${"$"}{S3-Write.etag} = tag of the stored object
# basic s3_event
c queueUrl = https://sqs.eu-west-1.amazonaws.com/123456789012/order-files
c waitSeconds = 20
o ${"$"}{S3-Event.records} = the new objects
n Call SQS Acknowledge Message with ${"$"}{S3-Event.receiptHandle} after the work is done.
# basic sqs_send
c queueUrl = https://sqs.eu-west-1.amazonaws.com/123456789012/orders
i payload = ${"$"}{Build-Order.result}
o ${"$"}{SQS-Send.messageId} = ID of the message
# basic sqs_receive
c queueUrl = https://sqs.eu-west-1.amazonaws.com/123456789012/orders
c visibilitySeconds = 300
o ${"$"}{SQS-Receive.body} = text of the message
n Call SQS Acknowledge Message with ${"$"}{SQS-Receive.receiptHandle} after the work is done.
# basic sqs_ack
c queueUrl = https://sqs.eu-west-1.amazonaws.com/123456789012/orders
i receiptHandle = ${"$"}{SQS-Receive.receiptHandle}
o ${"$"}{SQS-Acknowledge.acknowledged} = true when the message was removed
# basic cdc_receive
c channel = orders_changes
o ${"$"}{CDC.operation} = kind of the change
o ${"$"}{CDC.after.status} = a column after the change
n Call PostgreSQL Change Receipt after the work is done.
# basic cdc_ack
c channel = orders_changes
i changeId = ${"$"}{CDC.changeId}
i leaseToken = ${"$"}{CDC.leaseToken}
o ${"$"}{CDC-Receipt.acknowledged} = true when the change is done
# basic jwt_sign
c jwtAlgorithm = RS256
c privateKey = ${"$"}{properties.security.jwt.privateKey}
c expiresInSeconds = 300
i claims = {"orderId": ${"$"}{Start.orderId}}
o ${"$"}{Sign-JWT.token} = the token
# basic jwt_verify
c allowedAlgorithms = RS256
c keySource = jwks
c jwksUrl = https://login.example.org/.well-known/jwks.json
i token = ${"$"}{HTTP-Listener.headers.authorization}
o ${"$"}{Verify-JWT.claims.sub} = the user or client
# basic encrypt_payload
c encryptionMode = AES-256-GCM
c encryptionSecret = ${"$"}{properties.security.payload.key}
i payload = ${"$"}{Build-Order.result}
o ${"$"}{Encrypt.envelope} = encrypted payload
# basic decrypt_payload
c encryptionSecret = ${"$"}{properties.security.payload.key}
i envelope = ${"$"}{Receive.body}
o ${"$"}{Decrypt.payload} = the original data
# basic sign_payload
c signatureAlgorithm = HMAC-SHA256
c signingSecret = ${"$"}{properties.security.signing.secret}
i payload = ${"$"}{Render-Order.jsonString}
o ${"$"}{Sign.signature} = send it in a header beside the payload
# basic verify_signature
c signatureAlgorithm = HMAC-SHA256
c signingSecret = ${"$"}{properties.security.signing.secret}
i payload = ${"$"}{HTTP-Listener.rawBody}
i signature = ${"$"}{HTTP-Listener.headers.x-signature}
o ${"$"}{Verify.valid} = true when the signature is right
# basic data_mask
c maskMode = mask
c detectors = email, phone, card
i payload = ${"$"}{HTTP-Listener.body}
o ${"$"}{Mask.payload} = masked copy, for example for the log
# basic validate_document
c validationMode = report
i document = ${"$"}{HTTP-Listener.body}
o ${"$"}{Validate.valid} = condition for going on
o ${"$"}{Validate.errors} = list with path and message
# basic webhook_verify
c webhookProfile = github
c signingSecret = ${"$"}{properties.security.webhook.secret}
i request = ${"$"}{HTTP-Listener}
o ${"$"}{Verify-Webhook.payload} = the checked body as data
# basic webhook_sign
c webhookProfile = standard
c signingSecret = ${"$"}{properties.security.webhook.secret}
i body = ${"$"}{Render-Event.jsonString}
o ${"$"}{Sign-Webhook.headers} = headers for HTTP Request
o ${"$"}{Sign-Webhook.body} = body to send unchanged
# basic hash_payload
c hashAlgorithm = SHA-256
c keyFields = orderId, customer.id
i payload = ${"$"}{HTTP-Listener.body}
o ${"$"}{Hash.digest} = the same value for the same order and customer
# basic email_send
c resourceId = Mail-Server (an SMTP Connection)
i to = ["orders@example.org"]
i subject = concat("Order ", ${"$"}{Start.orderId})
i textBody = "The order was received."
o ${"$"}{Send-Email.rejected} = addresses that the server refused
# basic email_receive
c mailbox = INBOX
c unseenOnly = on
c postAction = mark_seen
o ${"$"}{Receive-Email.messages.0.subject} = subject of the first message
o ${"$"}{Receive-Email.messages.0.attachments} = its attachments
# basic email_parse
i payload = ${"$"}{Read-File.textContent}
o ${"$"}{Parse-Email.attachments.0.contentBase64} = first attachment as Base64
# basic ldap_search
c baseDn = ou=people,dc=example,dc=org
c filter = (mail={mail})
i filterParameters = {"mail": ${"$"}{Start.email}}
o ${"$"}{LDAP-Search.entries.0.dn} = distinguished name of the first match
# basic ldap_modify
c changeType = modify
i dn = ${"$"}{LDAP-Search.entries.0.dn}
i changes.attribute = "telephoneNumber"
i changes.action = "replace"
i changes.values = ["+49 30 1234"]
o ${"$"}{LDAP-Modify.success} = true after the change
# basic render_template
c escapeMode = html
i data = {"name": ${"$"}{Start.customer}}
o ${"$"}{Template.text} = the filled template
n Template: Dear {{name}}, your order is on its way.
# basic json_patch
c patchMode = apply
i document = ${"$"}{Read-Order.rows.0}
i patch = [{"op": "replace", "path": "/status", "value": "SHIPPED"}]
o ${"$"}{JSON-Patch.document} = the changed document
# basic query_records
c filter = amount > 100
c sortBy = amount desc
c limit = 10
i records = ${"$"}{Parse-Data.records}
o ${"$"}{Query.records} = the ten largest records above 100
`.trim();

const key = (type, operation) => `${type} ${operation || 'default'}`;
const parsed = new Map(examples.split('\n# ').map(part => {
  const [head, ...lines] = part.replace(/^# /, '').split('\n'), example = { c: [], i: [], o: [], n: [] };
  for (const line of lines) {
    if (line.startsWith('n ')) { example.n.push(line.slice(2)); continue; }
    const at = line.indexOf(' = ');
    example[line[0]].push([line.slice(2, at), line.slice(at + 3)]);
  }
  return [head.trim(), example];
}));

/** Fields that an example names but the activity does not have. The documentation build stops when there are any. */
export const exampleProblems = [];

/** The worked example of an activity, with field labels. */
export function activityExample(type, operation, { configuration, input, output }) {
  const example = parsed.get(key(type, operation));
  if (!example) return undefined;
  const labelled = (rows, fields, where) => rows.map(([name, value]) => {
    if (name.startsWith('~')) return `${name.slice(1)} = ${value}`;
    const field = fields.find(item => item.key === name);
    if (!field) exampleProblems.push(`${key(type, operation)}: unknown ${where} field ${name}`);
    return `${field?.label || name} = ${value}`;
  });
  const own = new Set(output.map(field => field.key.split('.')[0]));
  for (const [expression] of example.o) {
    const first = /^\$\{[A-Za-z][\w-]*\.([A-Za-z_]\w*)/.exec(expression)?.[1];
    if (own.size && first && !own.has(first) && !/^\$\{(?:vars|input|context)\./.test(expression) && !['call_task', 'xml', 'json', 'mapper'].includes(type)) {
      exampleProblems.push(`${key(type, operation)}: unknown output ${expression}`);
    }
  }
  return {
    configuration: labelled(example.c, configuration, 'configuration'),
    input: labelled(example.i, input, 'input'),
    output: example.o.map(([expression, meaning]) => [expression, meaning]),
    notes: example.n,
  };
}
export const exampleKeys = [...parsed.keys()];
