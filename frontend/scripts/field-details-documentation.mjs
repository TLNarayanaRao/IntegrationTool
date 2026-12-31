// One description per field where field-documentation.mjs has only one text for a family of fields.
// "scope:key" applies to one operation, activity type or connection type; "key" applies everywhere.
const text = `
start:payload|The input of the task: what the calling task mapped, or the run input. When a schema is selected, its fields appear here by name instead.
call:payload|Input for the called task. When its Start has a schema, the fields of that schema appear here by name instead.
call:output|Result of the called task, as mapped on its End. When its End has a schema, the fields of that schema appear here by name.
call:taskId|The Sub Task that is called. It also decides which input and output fields are shown.
call@Output:taskId|ID of the started Sub Task. Present only with Spawn without waiting.
call@Input:$properties.name|Name of one property, for example region. Add as many properties as you need; each name must be different.
call@Input:$properties.value|Value of the property. Map a field, a function or a constant. The called task reads it as \${context.properties.region}.
call:spawn|On starts the Sub Task as a separate job and goes on at once. The output then holds only taskId and spawned, not the result of the Sub Task.
call:spawned|True when the Sub Task was started as a separate job.
call:dynamicTaskId|Expression that gives the ID or name of the Sub Task to call, evaluated for each call. The selected Sub Task is used only when the result is blank. A name that does not exist raises TASK_NOT_FOUND.
end:result|The result of the task. When a schema is selected on End, its fields appear here by name.
schedule:scheduleMode|dateTime starts once at a date and time and can repeat from there. cron uses a five-field expression: minute, hour, day of month, month, day of week.
schedule:scheduledDateTime|First run, for example 2026-03-01T08:00. Used by the date and time mode.
schedule:cronExpression|Five fields: minute, hour, day of month, month, day of week. For example 0 6 * * 1-5 runs at 06:00 from Monday to Friday. Used by the cron mode. Preview it in Tools → Schedule Lab.
schedule:timezone|UTC is the same everywhere and has no daylight saving changes. A zone by name, such as Europe/Berlin, follows its daylight saving time: 09:00 stays 09:00 all year. local is the time zone of the computer that runs the task and applies to a date and time only; a cron schedule with local runs in UTC.
schedule:repeatEnabled|On repeats the task after the first run, at the chosen interval.
schedule:interval|Number of units between two runs. Used when repeating is on.
schedule:unit|Unit of the interval: seconds, minutes, hours or days.
schedule:runOnceOnLocalStart|On runs the task once at once when you use Run or Debug in Studio, so you do not wait for the schedule. It has no effect on a deployed application.
schedule:scheduledTime|Time at which this run was planned.
schedule:actualTime|Time at which this run really started.
schedule:sequence|Always 1, because each run is a job of its own.
read:readAs|Text returns textContent, decoded with the chosen encoding. Binary returns binaryContent as Base64.
read:excludeFileContent|On returns only the file information and leaves the content out.
write:writeAs|Text writes textContent with the chosen encoding. Binary writes binaryContent, which must be Base64.
write:append|On adds the content at the end of an existing file.
write:overwrite|On replaces an existing file. When it and Append are off, an existing file is an error.
fileInfo.type|file or directory.
files.type|file or directory.
type|Kind of the value, for example text or number.
fullName|Full path of the file.
fileName|Name of the file without its folder.
location|Folder that holds the file.
readProtected|True when the task may not read the file.
writeProtected|True when the task may not change the file.
size|Size in bytes.
lastModified|Time of the last change of the file.
path|Path of the file or folder on the computer that runs the task. Use an absolute path; a relative path starts at the working folder of the runtime.
pattern|File name pattern. * stands for any characters and ? for one, for example orders-*.csv.
destination|New path of the file.
compare_content:comparisonPath|Path of the second file.
remotePath|Path on the server. A relative path starts at the working directory.
workingDirectory|Folder on the server that relative remote paths start from.
external_command:workingDirectory|Folder in which the command runs. Blank uses the working folder of the runtime.
directory|Folder that was listed.
moveTo|Folder to which processed files are moved.
listType|Which entries to return: files, folders or both.
sortBy|Sort the list by name, size or time of the last change.
sortOrder|Ascending puts the smallest, oldest or alphabetically first entry on top.
query_records:sortBy|Fields to sort by, one per line, for example amount desc.
resourceId|The shared connection to use. Only connections of the matching type are offered. Its values come from the active environment.
java:timeout|Longest run time in seconds. After that the activity raises JAVA_TIMEOUT.
python:timeout|Longest run time in seconds, 60 when blank. After that the activity raises PYTHON_INVOCATION.
java:mode|JAR / class calls a class from a file. Inline source compiles and runs the code from Source code.
python:mode|Python file / package calls a function from a file or folder. Inline source runs the code from Source code.
java:artifactPath|Path of the JAR, .class or .java file on the computer that runs the task.
python:artifactPath|Path of the .py file or of the folder with the package, on the computer that runs the task.
className|Full class name, for example com.example.PriceTool.
java:method|Name of the public method to call.
instantiate|On creates an object of the class with its default constructor before the call. Off calls a static method.
java:sourceCode|Java source of the class named in Class name. It needs a JDK on the computer that runs the task.
python:sourceCode|Python source that defines the function named in Function.
moduleName|Module inside the package, for example pricing.rules. Blank uses the name of the file.
function|Name of the function to call.
module|Module that was used.
java:parameters|List of arguments, in the order of the method. When it is not mapped, the method gets the payload as its only argument.
python:parameters|A list gives the arguments by position. An object gives them by name. When it is not mapped, the function gets the payload as its only argument.
java:payload|Argument used when Parameters is not mapped. Blank uses the output of the previous activity.
python:payload|Argument used when Parameters is not mapped. Blank uses the output of the previous activity.
methodReturnValue|Value that the method returned.
python:result|Value that the function returned. It must be a value that JSON can hold.
catchAll|On handles every fault. Off handles only the fault type or code selected below.
catch:errorType|Fault type to handle, for example HTTP_TIMEOUT. The list offers the faults that this task can raise. Used when Catch all is off.
catch:errorCode|Fault code to handle, for example 404. Used when Catch all is off.
catch:type|Fault type, for example HTTP_TIMEOUT.
catch:code|Fault code, for example the HTTP status or the code set by Throw.
catch:message|Text of the fault.
catch:stackTrace|Technical call stack, for support.
catch:activityId|ID of the activity that failed.
catch:details|Further data of the fault, for example the response of the service.
catch:cause|The fault that led to this one, if there was one.
throw:errorType|Fault type that a Catch can select, for example INVALID_ORDER.
throw:type|Fault type that a Catch can select, for example INVALID_ORDER.
throw:code|Short code for the fault, for example ORD-17.
throw:message|Text that explains the fault to the person who reads the log.
throw:details|Further data for the handler, for example an object with the order number.
throw:stackTrace|Optional technical text to keep with the fault.
rethrow:error|The caught fault. Rethrow always uses the fault that the Catch handles; this field needs no mapping.
write:level|DEBUG, INFO, WARN or ERROR.
log:level|DEBUG, INFO, WARN or ERROR.
log:message|Text of the log entry. It can contain expressions, for example Order \${Read-Order.orderId} received.
log:includePayload|On adds the payload to the log entry. Payloads can contain personal data.
log:payload|Data to log. The Log activity passes the same value on as its output.
assign:variable|The Task Variable, or local variable of an enclosing loop, that gets the value.
assign:value|New value. It must fit the data type of the variable.
assign:name|Name of the variable that was changed.
get_process_variable:variable|The Task Variable, or local variable of an enclosing loop, to read.
get_process_variable:default|Value to return when the variable has no value.
get_process_variable:name|Name of the variable that was read.
get_process_variable:value|Current value of the variable.
get_shared_variable:name|Name of the shared variable that was read.
get_shared_variable:value|Current value of the shared variable.
set_shared_variable:value|New value of the shared variable. It must fit its data type.
set_shared_variable:name|Name of the shared variable that was changed.
sleep:duration|How long to wait, in the chosen unit. 0 does not wait.
sleep:unit|milliseconds, seconds or minutes.
sleptMilliseconds|Time waited, in milliseconds.
includeProcessState|On records the payload, the variables and the context with the checkpoint for inspection in Debug. This can include business data.
checkpointId|ID of this checkpoint. It also appears in the log.
checkpoint:timestamp|Time of the checkpoint.
stateFile|SQLite file that holds the state on the computer that runs the task. Activities that work together must use the same file. Blank uses the default file of the runtime.
maxStateSizeMb|Largest size of the state file in megabytes. When it is reached, new messages are refused with an error.
leaseSeconds|Time in which the claimed work must finish. After that the message can be claimed again.
messageKey|Key that identifies the message, for example the order number. The same business message must always give the same key.
deduplicate:duplicate|True when the key was already completed or is being processed.
deduplicate:accepted|True when this job may process the message.
duplicate|True when this message was already received.
messages.duplicate|True when the broker delivered this message again.
claimToken|Token of the claim. Pass it on unchanged; an old token cannot complete newer work.
deduplicate:status|State of the key: processing, completed or failed.
deduplicate:payload|The message, unchanged. Map the message here in Input.
message_receipt:status|New state of the key.
message_receipt:error|Reason to keep with a failed message, for example \${context.error.message}.
retentionSeconds|How long a completed key is remembered. During this time the same key counts as a duplicate.
aggregate_messages:expectedCount|Number of messages that complete the group.
maxGroupItems|Largest number of messages in one group.
aggregate_messages:correlationKey|Key that groups messages which belong together, for example the order number.
resequence:correlationKey|Key that names the sequence, for example the customer number. Each key has its own order.
aggregate_messages:messageId|Unique ID of this message in the group. The same ID is counted once.
ready|True when the group is complete and records holds all its messages.
timedOut|True when the group passed its time limit.
aggregate_messages:records|Messages of the completed group. Empty until ready is true.
aggregate_messages:timeoutSeconds|Time in seconds after which an incomplete group can be sent on with the action flush.
aggregate_messages:status|State of the group.
batches|List of batches. Each batch is a list of at most Batch size records.
split_records:payload|List of records to split.
split_records:batchSize|Largest number of records in one batch.
replay_messages:messages|Failed and expired messages with their key, payload and error.
replay_messages:limit|Largest number of messages to list.
storageFile|File in which the transaction IDs are kept.
confirm:technologies|Connectors whose messages were confirmed.
failIfMissing|On raises an error when there is no message to confirm. Off goes on.
confirmed|True when the message was confirmed.
success|True when the operation was carried out.
sent|True when the response was accepted for sending.
received|True when a message arrived before the time limit.
queued|True when the message was handed to the sender but delivery is not confirmed yet.
deliveryConfirmed|True when Pub/Sub confirmed the message. Turn on Wait for delivery to get it.
grpc_invoke:status|gRPC status of the call. A failed call raises GRPC_STATUS instead.
grpc_invoke:method|Method that was called.
grpc_invoke:count|Number of messages that were returned.
grpc_invoke:truncated|True when the call was stopped at Maximum stream messages.
http:method|HTTP method, for example GET or POST.
rest:method|HTTP method, for example GET or POST.
http_listener:method|HTTP method of the request.
Method|HTTP method, for example GET or POST. A mapping overrides the method chosen in Configuration.
status|State after the operation.
accepted|True when the other side accepted the message.
send:accepted|True when the other side accepted the message.
email_send:accepted|Addresses that the mail server accepted.
email_send:code|Reply code of the mail server.
host|Host name or IP address of the server.
kafka:messages.id|Topic, partition and offset of the record in one text.
kafka:messages.data|Value of the record, decoded with the value deserializer.
kafka:messages.key|Key of the record.
kafka:messages.timestamp|Time of the record in milliseconds since 1970.
tables.type|Kind of the entry, for example TABLE or VIEW.
amqp:type|Type property of the AMQP message, as the receiver expects it.
cloudevent_encode:type|Kind of the event, for example order.created.
cloudevent_decode:type|Kind of the event, for example order.created.
graphql_invoke:errors.path|Field of the query in which the error occurred.
sheets.headers|Column names of the sheet.
sheets.records|Records for this sheet.
rejected.message|Text of the refusal.
mllp_reply:message|Text of the answer that was sent.
mqtt_receive:messages.payload|Content of the message. JSON arrives as data when Parse JSON is on.
aggregate_messages:payload|Message to add to the group.
soap:operation|Name of the called operation.
cdc_receive:operation|Kind of the change: insert, update or delete.
pubsub:endpoint|Address of a regional or private Pub/Sub endpoint. Blank uses the Google default.
unpack_zip_payload:entries|Files of the archive.
ErrorRows.error|The error of this record.
http:url|Address of the call. With a connection, enter only the path, for example /orders/{orderId}.
rest:url|Address of the call. With a connection, enter only the path, for example /orders/{orderId}.
soap:url|Address of the service. Blank uses the address from the WSDL or the connection.
RestInputRequest.Config.requestURI|Address of the call. With a connection, enter only the path, for example /orders/{orderId}. Without one, enter the whole address.
baseUrl|First part of every address, for example https://api.example.org/v1. Activities add only their path.
basePath|Path that comes before the path of every activity, for example /api/v1.
jdbc:url|Complete JDBC address. Use it instead of host, port and database name.
ldap:url|Address of the directory, for example ldaps://ldap.example.org:636.
graphql_invoke:url|Address of the GraphQL service. With a connection, a path is enough.
odata_query:url|Root address of the OData service. With a connection, a path is enough.
port|Port number of the server.
scheme|http or https.
username|User name for signing in.
password|Password for signing in. Bind it to a protected environment property.
privateKeyPassphrase|Passphrase of the private key. Bind it to a protected environment property. Leave it blank when the key has none.
clientKeyPassword|Password of the client key. Bind it to a protected environment property.
trustStorePassword|Password of the trust store. Bind it to a protected environment property.
privateKeyPassword|Password of the private key. Bind it to a protected environment property.
sslKeyPassword|Password of the client key. Bind it to a protected environment property.
schemaRegistryPassword|Password or API secret for the Schema Registry. Bind it to a protected environment property.
schemaRegistryUsername|User name or API key for the Schema Registry.
schemaRegistryUrl|Address of the Schema Registry. On an activity, blank uses the address from the Kafka connection.
schemaRegistryVendor|Product that provides the Schema Registry.
jndiUsername|User name for the naming service, when it needs one.
jndiPassword|Password for the naming service. Bind it to a protected environment property.
clientId|OAuth client ID that the identity provider issued.
kafka:clientId|Name under which this client appears in the logs and metrics of the broker.
ems:clientId|Client ID of the connection. Durable subscriptions need a fixed one.
jms:clientId|Client ID of the connection. Durable subscriptions need a fixed one.
clientSecret|OAuth client secret. Bind it to a protected environment property.
scope|OAuth scopes to request, separated by spaces.
ldap_search:scope|subtree searches all levels below the base DN, one only its direct children, base only the entry itself.
authorizationCode|Code from the browser sign-in. It can be used once.
redirectUri|Redirect address that is registered for the client.
azureClientId|Application (client) ID of the Microsoft Entra application.
tenantId|Tenant ID of the Microsoft Entra directory.
oauthGrantType|How the token is requested. client_credentials is the usual choice for calls between systems.
oauthClientId|Client ID that the identity provider issued.
oauthClientSecret|Client secret. Bind it to a protected environment property.
oauthClientAuthentication|How the client identifies itself at the token address: in the header, in the body, or with a signed key.
oauthAuthorizationCode|Code from the browser sign-in. It can be used once.
oauthRedirectUri|Redirect address that is registered for the client.
oauthCodeVerifier|PKCE verifier that belongs to the authorization code.
oauthRefreshToken|Refresh token that gets new access tokens. Bind it to a protected environment property.
oauthIntrospectionUrl|Address at which the server checks incoming tokens.
oauthRequiredScopes|Scopes that an incoming token must have, separated by spaces.
oauthTokenUrl|Address at which the access token is requested.
oauthScope|Scopes to request, separated by spaces.
oauthAudience|Audience to request, when the identity provider needs it.
oauthResource|Resource identifier to request, when the identity provider needs it.
oauthUsername|User name for the OAuth password grant.
oauthPassword|Password for the OAuth password grant. Bind it to a protected environment property.
minimumPoolSize|Connections that are kept open.
maximumPoolSize|Most connections that are open at the same time. Further calls wait.
minimumConnections|Connections that are kept open.
maximumConnections|Most connections that are open at the same time. Further calls wait.
maximumTotalConnections|Most connections open at the same time, for all hosts together.
maximumConnectionsPerHost|Most connections open at the same time to one host.
minimumQtpThreads|Worker threads that are always ready to answer requests.
maximumQtpThreads|Most worker threads, and so the most requests answered at the same time.
outboundWorkerCount|Worker processes for calls to SAP.
poolCapacity|Idle SAP connections that are kept open.
peakLimit|Most SAP connections open at the same time.
maximumOutboundPools|Most connection pools kept for different SAP sign-ins.
maximumDynamicSessions|Most sessions opened by Dynamic Connection.
maxPendingEvents|Most IDocs or calls that wait for a job. Further ones wait in SAP.
FILE|Name of the loaded file.
STATUS|Result for this file: LOADED, LOAD_FAILED or PARTIALLY_LOADED.
ROWS_PARSED|Rows read from the file.
ROWS_LOADED|Rows written to the table.
ERRORS_SEEN|Number of rows with errors.
FIRST_ERROR|Text of the first error.
FIRST_ERROR_LINE|Line of the first error.
FIRST_ERROR_CHARACTER|Position of the first error in its line.
FIRST_ERROR_COLUMN_NAME|Column of the first error.
records|List of records. Use For Each to process them one by one.
files|List of files.
entries|List of entries.
messages|List of messages.
rows|List of rows. Each row is an object with one field per column.
resultSet|Result of the query. Record is the list of rows.
Record|One row, with one field per column. The fields appear after you fetch the columns in the SQL editor.
resultSets|List of the result sets that the procedure returned. Each one is a list of rows.
outParameters|Values of the output parameters of the procedure, by name.
read_table:rows|Rows of the SAP table.
subscription|Name of the Pub/Sub subscription.
pubsub:topic|Name of the Pub/Sub topic, without the project.
mqtt_publish:topic|Topic to publish to, for example plant/line1/temperature. Wildcards are not allowed.
messages.topic|Topic on which the message arrived.
TopicName|Topic to which the message was published.
queueName|Name of the queue.
entityName|Name of the queue or topic.
subscriptionName|Name of the subscription.
topicName|Name of the topic.
entitySubscriberName|Default subscription for a topic.
jdbc:schema|Database schema.
snowflake:schema|Snowflake schema that is used when an activity names none.
flat:schema|Structure of the parsed records.
tables.schema|Schema that holds the table.
catalog|Database catalog, for drivers that use one.
tableName|Name of the table.
database|Name of the database.
sid|Oracle system identifier. Use it instead of a service name when the database has one.
jdbc:serviceName|Oracle service name, for example ORCLPDB1.
account|Snowflake account identifier, for example myorg-myaccount.
warehouse|Snowflake warehouse that runs the statements.
role|Snowflake role to use. Blank uses the default role of the user.
sharedAccessKeyName|Name of the shared access policy in Azure Service Bus.
sharedAccessKey|Key of the shared access policy. Bind it to a protected environment property.
useTicketCache|On uses the Kerberos ticket of the account that runs the task instead of a keytab file.
keytabFile|Kerberos keytab file on the computer that runs the task.
principalName|Kerberos principal, for example mina@EXAMPLE.ORG.
serviceAccountJson|Content of the Google service account key file. Bind it to a protected environment property.
credentialsFile|Path of the Google service account key file on the computer that runs the task.
ldapUrl|Address of the directory, for example ldaps://ldap.example.org:636.
ldapStartTls|On upgrades a plain LDAP connection to TLS.
ldapUserDnTemplate|Pattern of the user DN with {username} as the placeholder. Use it instead of a search.
ldapBindDn|Account that searches for the user.
ldapBindPassword|Password of the search account. Bind it to a protected environment property.
ldapBaseDn|Entry below which the user is searched.
ldapSearchFilter|Filter that finds the user, with {username} as the placeholder.
ldapRequiredGroup|DN of the group that the user must belong to.
ldapCaFile|CA certificate file (PEM) that signs the certificate of the directory.
textContent|Text of the file or part.
binaryContent|Binary content as Base64.
contentBase64|Binary content as Base64.
ftp:content|Text or Base64 content to send. Use Local path instead for large files.
sftp:content|Text or Base64 content to send. Use Local path instead for large files.
render:content|The same document as Base64 bytes.
asciiContent|Response body as text.
xmlString|XML document as text.
xml|Parsed document as a tree of fields.
jsonString|JSON document as text.
render_template:text|The filled template.
render_template:value|The filled template as JSON data, when Output format is json.
yaml_render:text|YAML document as text.
flat:text|Delimited or fixed-width text.
flat:Text|Delimited or fixed-width text.
json:value|The JSON document as data.
xml:value|The document as data.
flat:value|The records as data.
avro:value|The records as data.
encrypt|On encrypts the connection to the database.
trustServerCertificate|On accepts any server certificate. Use it only for tests.
sslEnabled|On uses TLS for the connection.
tls|On uses TLS for the connection.
ftp:tls|On uses FTPS: control and data connections are encrypted and the server certificate is checked. Plain FTP sends the password unencrypted.
confidentiality|On requires an encrypted connection.
defaultConfidentiality|On requires an encrypted connection.
tlsEnabled|On uses HTTPS.
verifyTls|On checks the certificate and the host name of the server. Turn it off only for tests.
sslCaFile|CA certificate file (PEM) that signs the certificate of the server.
caFile|CA certificate file (PEM) that signs the certificate of the server. Blank uses the trusted certificates of the system.
sslCaLocation|CA certificate file (PEM) that signs the certificates of the brokers.
caCertificateFile|CA certificate file (PEM) for a private endpoint.
trustedCertificateFolder|Folder with the trusted CA certificates.
sslTrustedCertificates|File with the trusted CA certificates of the EMS server.
privateKeyFile|Private key file (PEM) on the computer that runs the task.
sftp:privateKeyFile|SSH private key file on the computer that runs the task. Use it instead of a password.
clientCertificateFile|Client certificate file (PEM) for mutual TLS.
clientKeyFile|Private key file (PEM) of the client certificate.
keyAlias|Name of the key inside the identity store.
certificateFile|Certificate file (PEM) of this server or client, with its chain.
sslCertificateLocation|Client certificate file (PEM) for mutual TLS.
sslKeyLocation|Private key file (PEM) of the client certificate.
jwtAlgorithm|Algorithm that signs the token. HS algorithms use a shared secret; RS, PS and ES use a key pair.
jwtSecret|Shared secret for HS algorithms. Bind it to a protected environment property.
jwtPrivateKeyFile|Private key file (PEM) that signs outgoing tokens.
jwtPublicKeyFile|Public key file (PEM) that checks incoming tokens.
jwtIssuer|Value of the iss claim. Incoming tokens must carry the same value.
jwtAudience|Value of the aud claim. Incoming tokens must carry the same value.
jwtLifetimeSeconds|Seconds until an outgoing token expires.
jwtClockSkewSeconds|Clock difference in seconds that is accepted when a token is checked.
hmacClockSkewSeconds|Clock difference in seconds that is accepted when a signature is checked.
hmacAlgorithm|Hash algorithm of the signature. Both sides must use the same one.
hmacSecret|Shared secret of the signature. Bind it to a protected environment property.
bearerToken|Fixed token that is sent as Authorization: Bearer. Bind it to a protected environment property.
jwtToken|Ready-made token to send. Leave it blank to let MINA sign one for each call.
accessToken|Access token for signing in. Bind it to a protected environment property.
oktaTokenEndpoint|Token address of the Okta application.
oktaEndpointUrl|Address of the Okta organization, for example https://example.okta.com.
provideCommandOutput|On returns what the command prints in output and error.
removeParameterQuotes|On removes the quotation marks around arguments before the command starts.
external_command:outputFile|File that receives the output of the command. Blank keeps the output in the result.
outputLineSplitting|None returns the output as one text. The other choices return a list, split at line ends or at Split token.
replaceEnvironment|On starts the command with only the variables listed in Environment. Off adds them to the variables of the runtime.
external_command:environment|Environment variables for the command, one NAME=value per line or an object.
external_command:command|Program and its arguments. It runs without a shell, so |, > and && have no special meaning.
external_command:input|Text that the command reads from its standard input.
external_command:output|What the command printed.
external_command:error|What the command printed as errors.
connectionMode|python uses the built-in driver. The Java mode uses a JDBC driver through the Java bridge.
connectionRecovery|On connects again after the connection was lost.
connectorMode|client shows the settings for outgoing calls, server those for incoming requests, both shows all.
disableConnectionPooling|On opens a new connection for each call.
usePersistentConnections|On keeps connections open for further calls.
enableCookies|On keeps cookies from responses and sends them with later calls.
connectionFactoryType|Direct connects with the server address. JNDI looks up the connection factory in a naming service.
connectionFactory|Name of the connection factory in the naming service.
queueConnectionFactory|Name of the connection factory for queues in the naming service.
topicConnectionFactory|Name of the connection factory for topics in the naming service.
jndiContextFactory|Java class of the naming service.
jndiProviderUrl|Address of the naming service.
driver|Database product. It decides which settings are shown.
metadata:driver|Database product of the connection.
driverDirectory|Folder with the driver JAR files on the computer that runs the task.
driverClass|Java class of the driver. Blank uses the usual class of the selected database.
odbcDriver|Name of the installed ODBC driver, for example ODBC Driver 18 for SQL Server.
connectionFactoryClass|Java class of the connection factory. Blank uses the class of the selected provider.
entityType|Queue or topic.
destinationType|Queue sends straight to a queue. Exchange sends to an exchange, which passes the message on by its routing key.
exchangeType|Kind of the exchange: direct, topic, fanout or headers. It must match the exchange on the broker.
exchangeName|Name of the exchange.
routingKey|Key by which the exchange chooses the queues.
receiverMode|PeekLock keeps the message until it is acknowledged. ReceiveAndDelete removes it at once.
receiveType|Which Azure Service Bus sessions to read: the first free one, a specific one or all.
snowflake:provider|Identity provider that issues the token.
jms:provider|JMS product. A preset fills in class names and naming settings.
brokerType|Broker product. It decides which settings are shown.
amqpVersion|Protocol version of the broker. RabbitMQ normally uses AMQP-0-9-1.
useRetry|On tries again when the operation fails.
dead_letter:maxAttempts|Most attempts.
retryAttempts|Further attempts to connect after a failure.
retryCount|Further attempts after the first failure, from 0 to 100.
reconnectAttempts|Further attempts to connect after the connection was lost.
tlsVersion|Lowest TLS version to accept.
maximumTlsVersion|Highest TLS version to accept.
cipherSuites|Allowed cipher suites, separated by commas. Blank uses the defaults.
clientAuthentication|none asks for no client certificate, optional accepts one, required refuses callers without one.
crlFile|File with revoked certificates.
trustStoreType|Format of the trust store file, for example PKCS12.
trustStoreFile|File with the trusted CA certificates.
identityStoreType|Format of the identity store file, for example PKCS12.
identityStoreFile|File with the own certificate and private key.
identityStorePassword|Password of the identity store. Bind it to a protected environment property.
maxQueueSize|Requests that may wait for a free worker thread. Further ones are refused.
acceptQueueSize|New connections that may wait to be accepted.
maxHeaderBytes|Largest size of the request headers in bytes.
maxRequestBodyBytes|Largest request body in bytes.
maxResponseBodyBytes|Largest response body in bytes.
outputStyle|Text returns the document in xmlString. Binary returns it as Base64 in content.
rootStyle|With root keeps the name of the root field. Anonymous writes only its content.
count|Number of items.
noOfUpdates|Number of rows that were changed.
rowCount|Number of rows.
rowsAffected|Number of rows that were changed.
validateRequest|On checks the request against its schema. A request that does not match is refused.
validateResponse|On checks the response against its schema. A response that does not match is an error.
validateOutput|On checks the result against its schema. A result that does not match is an error.
validateInput|On checks the input against its schema before rendering. Input that does not match is an error.
RequestBody|Body to send. Map text, or an object that is sent as JSON.
bodyFormat|How the body is encoded, for example json, xml, form or multipart.
requestEntityProcessing|Whether the body is sent with a known length or in chunks.
sendBodyMode|When a body is sent. Automatic sends one only for methods that use a body.
maxMessages|Most messages to read at once.
flowControlMaxMessages|Most messages held at the same time before the receiver pauses.
flowControlMaxBytes|Most bytes held at the same time before the receiver pauses.
AckID|Handle that confirms the message. Pass it to Confirm Message.
ackId|Handle that confirms the message. Pass it to Confirm Message.
ackIds|Handles of all received messages. Map the whole list to Confirm Message.
messages.ackId|Handle that confirms this message.
settlementToken|Handle that confirms or rejects the message. Pass it to Confirm Message or AMQP Dead Letter Message.
mllp_receive:ackId|Handle of the received message. MLLP Reply uses it by default.
mllp_reply:ackId|Handle of the message to answer. Blank answers the message that started this job.
SqlUpdateStatement|SQL to run instead of the configured statement. Turn on Override SQL statement to use it.
SqlStatement|SQL to run instead of the configured statement. Turn on Override SQL statement to use it.
InsertStatement|SQL that inserts the row when the update changed none.
statement|SQL to run. Use ? or named placeholders for values and never build SQL from received text.
validationMode|On checks the files without loading them.
onError|What to do with a row that cannot be loaded: go on, skip the file, or stop.
skipFileErrorCount|Number of errors after which a file is skipped.
skipFileErrorPercentage|Percentage of errors after which a file is skipped.
inputStyle|Text reads xmlString as text. Binary reads Base64. Dynamic accepts both.
inputSource|String parses the mapped text. File path reads a file on the computer that runs the task.
flat:format|delimited separates fields with a character. fixed gives each field a fixed width.
edi_parse:format|x12 or edifact.
edi_render:format|x12 or edifact.
edi_ack_create:format|x12 or edifact.
rate_limit:mode|The mode that was used: wait or reject.
snowflake:mode|external connects to Snowflake. mock works without a connection, for local tests.
sap:mode|external connects to SAP. mock works without a connection, for local tests.
sap_tid:mode|active keeps the transaction IDs. Other values turn the manager off.
connectionString|Complete connection text of the broker or Azure Service Bus namespace. Bind it to a protected environment property.
virtualHost|Virtual host of the broker, / by default.
ems:serverUrl|Address of the EMS server, for example tcp://ems.example.org:7222. Separate several servers of a fault-tolerant pair with a comma.
jms:serverUrl|Address of the JMS server, for example tcp://mq.example.org:61616.
bootstrapServers|Brokers for the first contact as host:port, separated by commas.
oktaUsername|Okta user name.
proxyUsername|User name for the proxy.
proxyPassword|Password for the proxy. Bind it to a protected environment property.
proxyUrl|Complete address of the proxy. Use it instead of host and port.
proxyHost|Host name of the proxy.
proxyPort|Port of the proxy.
nonPreemptiveAuthentication|On sends the credentials only after the server asks for them.
resequence:released.sequence|Sequence number of the released message.
addLineSeparator|On adds a line end after the content.
lineSeparator|Line end between records. Auto recognises it when parsing.
includeFinalLineSeparator|On also writes a line end after the last record.
waitFor|Exists waits until the file is there, Changed until it was changed, Deleted until it is gone.
completed|True when the condition was met before the time limit.
waitedSeconds|Time waited, in seconds.
verifyHostKey|On accepts only servers whose host key is known. Turn it off only for tests.
knownHostsFile|File with the known host keys. Blank uses the known_hosts file of the account that runs the task.
strictHostKeyChecking|On accepts only servers whose host key is known. Turn it off only for tests.
http_listener:body|Body of the request. JSON arrives as data, other text as text.
rest:body|Body of the request. JSON arrives as data, other text as text.
http_response:body|Body to send. An object is sent as JSON.
RestOutputResponse.body|Body of the response. JSON arrives as data, other text as text.
soap:body|Body of the SOAP response as data.
amqp:body|Content of the message.
jms:body|Content of the message. JSON text arrives as data.
webhook_verify:body|Raw body as text, exactly as received. A body that was parsed and written again no longer matches its signature.
webhook_sign:body|Body to sign. Send exactly the text that comes back in the output.
s3_event:body|Text of the SQS message.
sqs_receive:body|Text of the message.
Data|Content of the message.
errors.message|Text of the error.
error.message|Text of the error.
health_check:message|Result of the check in words.
protobuf_parse:message|Decoded message as an object.
hl7_render:message|HL7 message as text.
hl7_ack:message|HL7 acknowledgement as text.
mllp_receive:message|Received HL7 message as text.
mllp_send:message|HL7 message to send, as text.
signal_wait:message|Value that Notify Signal sent.
signal_notify:message|Value that the waiting job receives.
jms:message|Content of the message. Map the business data, not the whole output of an activity.
pubsub:data|Content of the message. Map the business data, not the whole output of an activity.
query|Query parameters of the request, by name.
http:query|Query parameters that are sent with every call.
QueryParameters|Query parameters as an object with one field per name. They are encoded for you.
QueryString|Complete query text, already encoded. Use it instead of Query parameters.
timestamp|Time of the message.
Date|Time at which the server sent the response.
PublishTime|Time at which Pub/Sub received the message.
batchMaxMessages|Messages that are collected before they are sent together.
batchMaxBytes|Bytes that are collected before they are sent together.
batchDelayThresholdMilliseconds|Longest wait in milliseconds before a smaller batch is sent.
jdbc:parameters|One field for each :name in the SQL. Choose its data type, then map the value.
snowflake:parameters|Values for the placeholders of the statement, in order or by name.
valueColumns|Columns to write, separated by commas. Blank uses the fields of the records.
insertIfRecordDoesNotExist|On runs the insert statement when the update changed no row.
merge|On updates rows that exist and inserts the others.
mergeOnColumns|Columns that identify a row, separated by commas.
maxRows|Most rows to return. Blank or 0 returns all.
maximumRows|Most rows to return. 0 returns all.
s3_list:limit|Most objects per page.
processInSubsets|On reads a large result in parts. Repeat the activity in a loop until lastSubset is true.
subsetSize|Rows per part.
lastSubset|True for the last part, or when parts are not used.
stageType|Where the files are placed before loading: the stage of the user, of the table, a named stage or Amazon S3.
namedStage|Name of the stage.
fileFormat|Format of the files.
loadOptions|Further options for the COPY statement, as an object.
otherProperties|Further driver settings as an object, with the exact names of the driver.
clientProperties|Further Kafka client settings as an object, with the exact names of the client library.
durableSubscription|On keeps messages while the application is stopped.
sharedSubscription|On lets several receivers share one subscription.
sessionEnabled|On reads from Azure Service Bus sessions.
sessionId|Session to read. Used for a specific session.
sessionID|Session that the message belongs to.
maxConcurrentSessions|Most sessions read at the same time.
serviceThreads|Worker threads of the connection.
sessionCount|Messages processed at the same time.
flat:header|On treats the first line as column names.
headerRow|Row number with the column names, counted from 1.
startRow|First data row, counted from 1.
workbook|Name of the file and list of its sheets.
sheetCount|Number of sheets.
sheets|List of sheets. Each has its name, headers and rows.
excel:name|Name of the sheet.
excel:rows|Rows of the sheet. Each row is an object with one field per column name.
excel:records|Records to write. Each field becomes a column. Use Sheets instead for several sheets.
transform:variables|Values that the script reads as vars, by name.
transform:attributes|Attributes that the script reads as attributes, by name.
transform:payload|Document that the script reads as payload.
transform:result|Result of the script.
map:result|The mapped document. The fields of the target schema appear below it.
map:source|Data for the mapping. Drag fields onto the target fields in Map & Test.
serverHostname|Host name of the Databricks server.
httpPath|HTTP path of the Databricks SQL warehouse or cluster.
hostPort|Host and port of the broker, for example mq.example.org:5671.
awsAccessKeyId|Access key ID that signs each request.
awsSecretAccessKey|Secret access key. Bind it to a protected environment property.
awsSessionToken|Session token of temporary credentials.
awsRegion|AWS region, for example eu-west-1.
awsService|Signing name of the AWS service, for example execute-api.
certFile|Client certificate file (PEM), when the server asks for one.
keyFile|Private key file (PEM) of the client certificate.
keyPassword|Password of the client key. Bind it to a protected environment property.
pollInterval|Seconds between two checks.
email_receive:postAction|What to do with a message after it was read: mark it as read, nothing, move it or delete it.
messages.postAction|What was done with the message.
compression|GZip compresses or decompresses the file. None leaves it as it is.
compressData|On compresses the files before they are uploaded.
encoding|Character encoding of the text, for example UTF-8.
forceEncoding|On uses the encoding set here, even if the XML declaration names another.
file:batchSize|Records per batch.
snowflake:batchSize|Rows per insert statement.
batchUpdate|On runs the statement for every entry of Records in one batch.
jdbc:records|Rows for the batch. Each entry holds one value per parameter.
overwrite|On replaces an existing file. Off raises an error when the file exists.
atomicUpload|On uploads under a temporary name and renames the file when it is complete, so that others never see half a file.
modifiedAfter|Only files changed after this time, for example 2026-03-01T00:00:00Z.
modifiedBefore|Only files changed before this time, for example 2026-03-01T00:00:00Z.
pathParameters|Values of the placeholders in the path, by name. For /orders/{orderId}, read pathParameters.orderId.
URIParameters|Values for the placeholders in the address, by name. For /orders/{orderId}, map URIParameters.orderId.
java:Method|Name of the method.
contentType|Media type of the content, for example application/json.
amqp:messageType|TextMessage sends text, BytesMessage binary data and Simple no body.
protobuf_parse:messageType|Full name of the message, for example acme.orders.v1.Order.
protobuf_render:messageType|Full name of the message, for example acme.orders.v1.Order.
hl7_parse:messageType|HL7 message type from MSH-9.1, for example ADT.
hl7_render:messageType|HL7 message type from MSH-9.1, for example ADT.
mllp_receive:messageType|HL7 message type from MSH-9.1, for example ADT.
raiseForStatus|On raises an error for a status outside the success codes. Off returns the response, so that the task can decide.
successStatusCodes|Codes that count as success, for example 200-299,404. Blank uses 200-299.
openApiDocument|OpenAPI 3 or Swagger 2 document that describes the API.
operationId|Operation of the API document.
asyncapi_validate:operationId|Operation of the AsyncAPI document.
requestSchema|Schema of the request body.
responseSchema|Schema of the response body.
schemaId|Schema of the records.
FilePath|File on the computer that runs the task whose content is sent as the body.
filePath|Path of the file on the computer that runs the task.
content-type|Media type of the content that is sent, for example application/json.
Content-Type|Media type of the content.
Accept-Encoding|Compression that the caller accepts, for example gzip.
Content-Encoding|Compression of the response body.
Cookie|Cookies to send.
Set-Cookie|Cookies that the server sets.
overrideDatabaseName|Database to use instead of the one of the connection.
overrideSchemaName|Schema to use instead of the one of the connection.
createTableFromXsd|On creates the table from the selected schema when it is missing.
createTableIfNoneExists|On creates the table from the metadata when it is missing.
getCorrelationID|On returns the correlation ID of the message.
getMessageID|On returns the ID of the sent message.
deadLetterReason|Short reason that is kept with the rejected message.
deadLetterErrorDescription|Longer description that is kept with the rejected message.
prettyPrint|On writes the document with line breaks and indentation.
indent|Spaces per level when Pretty print is on.
rootElement|Name of the root element.
recordElement|Name of the element that holds one record.
widths|Width of each field in characters, separated by commas.
fillCharacter|Character that fills up a field that is shorter than its width.
skipBlankLines|On ignores empty lines.
skipBlankRows|On ignores empty rows.
maxPayloadInputBytes|Largest input in bytes. The default is 16 MiB; the most is 64 MiB.
maxPayloadOutputBytes|Largest result in bytes. The default is 16 MiB; the most is 64 MiB.
inputBytes|Size of the input in bytes.
outputBytes|Size of the result in bytes.
cache_get:key|Key that was looked up.
cache_put:key|Key that was stored.
cache_delete:key|Key that was removed.
rate_limit:key|Limit that was used.
sendingApplication|Sending application (MSH-3).
sendingFacility|Sending facility (MSH-4).
receivingApplication|Receiving application (MSH-5).
receivingFacility|Receiving facility (MSH-6).
edi_parse:sender|Sender from the interchange envelope.
edi_parse:receiver|Receiver from the interchange envelope.
authentication|How to sign in. The settings below change with the choice.
authenticationType|How to sign in. The settings below change with the choice.
maximumConnectionWaitSeconds|Longest wait for a free connection, in seconds.
outboundPoolIdleSeconds|Seconds after which an unused connection pool is closed.
saslMechanism|SASL mechanism that the brokers expect.
securityProtocol|How the brokers are reached: with or without TLS, with or without signing in.
sap:destinationName|Name of the SAP destination.
sap:connectionType|How SAP is reached: one application server, a logon group, or the same with SNC.
jvmInitialHeapMb|Memory in megabytes that the Java bridge starts with.
jvmMaximumHeapMb|Most memory in megabytes for the Java bridge.
apiKeyLocation|Where the key is sent: in a header, in the query or in a cookie.
apiKeyName|Name of the header, query parameter or cookie.
name|Name of the entry.
path_parts:name|File name with its extension.
tables.name|Name of the table.
columns.name|Name of the column.
cc.name|Display name of the recipient.
to.name|Display name of the recipient.
from.name|Display name of the sender.
replyTo.name|Display name of the address for replies.
attachments.name|File name of the attachment.
CustomHeaders.name|Name of the header, for example X-Request-ID.
CustomHeaders.value|Value of the header.
DynamicHeaders.name|Name of the header.
DynamicHeaders.value|Value of the header.
binary|On transfers the bytes unchanged. Off uses the text mode of the server, which may change line ends.
ftp:localPath|File on the computer that runs the task. Get saves to it and Put sends it, without holding the content in memory.
sftp:localPath|File on the computer that runs the task. Get saves to it and Put sends it, without holding the content in memory.
headers|Headers by name.
http_response:headers|Headers to send, by name.
statusCode|HTTP status code.
graphql_invoke:data|Data that the query returned.
yaml_parse:data|The document as data. With several documents, a list.
render_template:data|Data that the template reads by name.
soap:serviceName|Name of the service in the WSDL.
soap:envelope|SOAP message.
edi_parse:envelope|Fields of the interchange envelope.
edi_render:envelope|Fields of the interchange envelope.
edi_ack_create:envelope|Fields of the interchange envelope.
claim_check_store:id|ID of the stored payload.
claim_check_retrieve:id|ID of the stored payload.
claim_check_delete:id|ID of the stored payload.
overrideTransactionBehavior|On uses its own transaction instead of the JDBC Transaction loop around the activity.
overrideJdbcConnection|On lets the input choose another connection for this call.
lastInsertId|ID that the database generated, if the driver reports it.
protobuf_render:payload|Encoded message as Base64.
copybook_render:payload|Records as Base64 bytes.
compress_payload:payload|Text or Base64 data to compress.
decompress_payload:payload|Compressed data as Base64.
unpack_zip_payload:payload|ZIP file as Base64.
transcode_payload_text:payload|Base64 bytes in the source encoding.
claim_check_store:payload|Payload to store.
claim_check_retrieve:payload|The stored payload.
resequence:payload|Message to put in order.
schedule_window:payload|Value that is passed on unchanged.
store_message:payload|Message to keep.
take_message:payload|The message.
edi_split:payload|EDI text with one or more interchanges.
edi_parse:payload|EDI text.
edi_render:payload|Parsed EDI document, as Parse and Validate EDI returns it.
edi_ack_create:payload|Parsed EDI document to acknowledge.
edi_ack_read:payload|Received acknowledgement as text.
as2_send:payload|EDI text or other text to send.
asyncapi_validate:payload|Message to check.
cloudevent_encode:payload|Business data of the event.
cloudevent_decode:payload|Received event, as an object or as JSON text.
s3_put:payload|Text or data to store. Use contentBase64 for binary content.
sqs_send:payload|Message to send. An object is sent as JSON.
encrypt_payload:payload|Data to encrypt.
decrypt_payload:payload|Decrypted data.
sign_payload:payload|Data to sign.
verify_signature:payload|Data whose signature is checked.
data_mask:payload|Data to mask. In the output it is the masked copy.
validate_document:document|Document to check, as data or as text.
validate_document:payload|The checked document, unchanged.
hash_payload:payload|Data to hash.
email_parse:payload|Raw e-mail (.eml) as text.
cloudevent_encode:source|Source of the event, normally an address.
cloudevent_decode:source|Source of the event.
query_records:count|Number of records returned.
query_records:limit|Most records to return. 0 returns all.
fields.path|Name of the field with the groups above it.
copybook_layout:fields|Fields of the record, with position, length and type.
copybook_layout:type|Kind of the field, such as text, zoned, packed or binary.
fields|Fields of the record.
log:fields|Business fields for the log entry, such as orderId. You can search for them in the log. Fields with sensitive names are masked.
`;
const details = new Map(text.trim().split('\n').map(line => [line.slice(0, line.indexOf('|')), line.slice(line.indexOf('|') + 1)]));

/** The exact description of a field, looking from the narrowest scope to the widest. */
export function fieldDetail(key, { type, operation, section } = {}) {
  const connection = /^connections\.([A-Za-z]+)\./.exec(key)?.[1];
  const scopes = connection ? [connection === 'sapTid' ? 'sap_tid' : connection] : [`${operation}@${section}`, operation, type].filter(Boolean);
  const parts = key.split('.'), names = [key, parts.slice(-2).join('.'), parts.at(-1)];
  for (const name of names) {
    const scope = scopes.find(item => details.has(`${item}:${name}`));
    if (scope) return { text: details.get(`${scope}:${name}`), scoped: true };
    if (details.has(name)) return { text: details.get(name), scoped: false };
  }
  return undefined;
}
