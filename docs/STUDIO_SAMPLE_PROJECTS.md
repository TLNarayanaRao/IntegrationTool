# Studio samples and flow walkthroughs

Open **Samples** from Home or the ribbon. In **Projects**, search by the project’s name, activity or protocol. Choose **Open editable sample** to create a new workspace copy. If you have the sample JSON, **Import existing project** also opens it. See the [installed project catalog](../frontend/public/help/index.html#project-sample-catalog) for every project, its setup label and task names.

Use **Close** or **Esc** to cancel a sample download before Studio starts importing it. A cancelled download creates no project. After import starts, Studio closes the gallery once the new project opens.

Open [Tools](../frontend/public/help/index.html#tool-sample-catalog) and choose **Try Example** to load an example directly into its tool. Open [MYPYUnit](../frontend/public/help/index.html#mypyunit-sample-catalog) and choose **Try in MYPYUnit** to load the example project and tests. Use [MYPYUnit automated flow testing](MYPYUNIT.md) to take the same test format into CI.

## Run and inspect a sample

1. Open the project and select its environment. Use the **local** profile where the flow has a self-contained demo. Check the individual sample’s notes for a broker, database, certificates, available listener port, or writable files.
2. Click **Run** or **Debug** and select the tasks to execute. For a Subtask, supply the input requested by its Start contract. For a listener, send an event after it starts. To study a branch, add a breakpoint before running in Debug.
3. Inspect **End → Output** for Subtask results, or inspect the response and connector outputs for a listener flow. Use **Execution task** to switch between running tasks, and **Execution analytics** for invocation counts and timings. Use **Stop** when you finish experimenting with a listener.

## Choose a walkthrough

| Scenario | Where to start |
| --- | --- |
| Build a new integration around Router and Main | See **Router–Main Integration Template** below. Use [AI Build](STUDIO_AI_BUILD.md) or the [Jira story guide](JIRA_STORY.md) to generate a flow from requirements. |
| Try transformation variants and error handling | Run **DataCompose Map & Test**, then explore [transformation contracts and streaming](TRANSFORM_RUNTIME_FEATURES.md), [Parse and Render](PARSE_RENDER_ACTIVITIES.md) and [nested Data records](DATA_NESTED_STREAMING.md). |
| Explore loops, retries and joins | Use **Loop Operations** and the [Loop Operations walkthrough](STUDIO_DATA_PATTERNS.md). The [loops reference](GROUPS.md) explains each loop type. |
| Read a large CSV, flat, XML or JSON file | Run **File Batch Readers**. The [batch reader setup and EOF behavior](FILE_TRANSFER_DATABASE_READINESS.md) explains how to use your own file and size the batch. |
| Process files across restarts | Run **Incremental Import with Watermarks** and follow the [restart and conflict walkthrough](STUDIO_DATA_PATTERNS.md). The saved offset advances after the sample writes its page. |
| Stream and replay a transformation | Run **Transform-Orders** in **Streaming Order Transformation**. The first DataCompose writes JSON Lines from two XML records, and the second reads that spool and returns a count. See [streaming transformations](TRANSFORM_RUNTIME_FEATURES.md). |
| Run a local API or configure secure HTTP | Open the **HTTP & REST / Hosting** or client samples under **Projects**. For certificates and the local server, use **API setup guide** and **Download API helper kit** at the bottom of Samples. See [HTTP and REST capabilities](HTTP_REST_CAPABILITIES.md). |
| Run database and messaging examples | Use the [database and transfer guide](FILE_TRANSFER_DATABASE_READINESS.md), [SAP guide](SAP_INTEGRATION.md), [Kafka publishing guide](KAFKA_PUBLISHING.md) or the RabbitMQ-to-EMS walkthrough below. |
| Test deployment recovery | Export the **Deployment Recovery** sample and follow the [rolling deployment and worker recovery guide](DEPLOYMENT_RECOVERY.md) in a QA Control Plane. |
| Secure partner traffic, sign and encrypt documents | Run **Secure Partner API** and **Signed Document Exchange**. See [Security, email, directory and pattern samples](#security-email-directory-and-pattern-samples) below. |
| Process email, sync a directory or use integration patterns | Run **Email Order Intake**, **Directory Sync with Cache** and **High-Volume Integration Patterns**. See the section below for the server-backed tasks. |
| Learn the parse rules, the mapping assistant or EDI acknowledgements | Run **Data Format Parsing Workbench**, **Mapping Assistant Patterns** and **EDI Partner Document Intake**. See [Parsing, mapping assistant and EDI samples](#parsing-mapping-assistant-and-edi-samples). |

## Router–Main Integration Template

In **Samples → Projects**, open **Router–Main Integration Template**. Choose a starter from the list to wire Router to a transport, or select **Import as is** to keep its callable Subtask Start. The default template parses the request once and passes the resulting object to Main. Main calls **Filters**, **Validation**, **Enrichment**, **Transformation** and **Publication**. Filters and Validation can short-circuit before Publication. Publication receives the transformed payload. A configured transport that requires explicit confirmation can confirm after the successful call.

Configure the chosen transport before you run. The JSON transports expect a JSON body. The File Poller routes only the description of the file event, so add **Read File** when you need its content. For SQS and S3 notification queues, set the property `router.queueUrl`. For PostgreSQL CDC, set `router.cdcChannel` and the CDC connection setting of the runtime.

For a local trial, import as is and run **Router**. Open Router’s **Start** to inspect its input before running. Replace the pass-through Enrichment and Transformation and configure the Publication connector when adapting the template to a real interface.

```json
{"payload":"{\"orderId\":\"ORD-101\",\"quantity\":2}"}
```

Add `"filterOut": true` to exercise the filtered branch, or `"validationPassed": false` to exercise the rejected branch. Check that Publication is skipped in both cases.

## Orders API to Kafka

1. Open **Orders API to Kafka** and select the **local** environment to use the in-process Kafka transport. Run or Debug **POST-orders**, then send the example below to port 9076 on the runtime host. Adjust the listener port in the project if it is already in use.
2. API Blueprint hosts the HTTP operation and checks the request against OpenAPI. The flow builds the event, checks the AsyncAPI contract through **Validate Event**, then publishes to Kafka. Expect HTTP 202 with the order ID, accepted status and topic. A missing quantity gives HTTP 400. A lowercase SKU passes the request contract but fails event validation with HTTP 422.
3. For a real broker, select the **kafka** environment, configure the Kafka connection and topic, then check for an **OrderCreated** record on the topic. The **local** broker is isolated in the flow runtime. Use **Publish → Output** or execution analytics to inspect that path in Studio.

```powershell
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:9076/orders -ContentType 'application/json' -Body '{"orderId":"ORD-101","sku":"WIDGET-7","quantity":2}'
```

The [OpenAPI contract](../frontend/public/samples/orders-openapi.json) describes the request and response. The [AsyncAPI contract](../frontend/public/samples/orders-asyncapi.json) describes the event and its channel. See [Event Contracts](PLATFORM_INTEGRATION.md) for their roles.

## Shared and Task Variables

In Project Explorer, open **Resources → Task Variables** to see each
declaration and its owning task.

Open [Shared and Task Variables](../frontend/public/samples/variable-scopes.json)
from **Samples**. In **local**, click **Run** or **Debug**, select both
**Run-North-Job** and **Run-South-Job**, then click **Run 2 tasks** or
**Debug 2 tasks**. Both timers fire once. The sample supplies all inputs and
mappings, and it runs without external connections.

Use the **Execution task** selector to switch between the jobs and open the
selected job's **End → Output**. Each result contains `left` and `right` from
two parallel calls to **Inspect-Batches**. Open **Resources → Shared Variables**
to see the declared Job codes and Application statuses used by both tasks.

| What to inspect | Expected result |
| --- | --- |
| Task Variables | North changes `North-initial` to `North-task`, and South changes `South-initial` to `South-task`. Each call initializes its own `child-initial` and changes it to `Left` or `Right`. |
| Job Shared Variables | Both calls in a job read and return that job's `North-job` or `South-job`. The caller sees those same values in `leftJobCode` and `rightJobCode`. |
| Application Shared Variables | North reads `South-ready`, and South reads `North-ready`. If a job runs alone or its peer is paused before publishing, the value can be `peer-not-published` on a fresh runtime. |
| Nested iterations | `batchPosition` is 1 and 2. In North batch `N-101`, `N-RED` and `N-BLUE` have line positions 1 and 2. In `N-102`, `N-GREEN` starts again at 1. Every line carries its parent batch ID and the `Left` or `Right` call code. |

To inspect the mappings, open **Inspect-Batches** and select **Build-Line-Result → Input**.
Set a breakpoint there if you want to step through a call. In Debug, choose
**Variables** to inspect the active call's Task Variables and its Job and
Application Shared Variables.

## Reading Properties

Open [Reading Properties](../frontend/public/samples/property-reading.json) to compare every way to read an environment property. It runs offline, and each environment has its own values.

| Way to read it | Example |
| --- | --- |
| By name | `${properties.shop.name}` |
| Short form, when the name starts with `connections.` | `${connections.shop.host}` |
| Inside text, in a Log message or a setting | `Shop ${properties.shop.name}` |
| In a function | `upperCase(${properties.shop.name})` |
| Inside a JSON property; the first list item is `[1]` | `${properties.shop.limits.maxLines}`, `${properties.shop.limits.currencies[1]}` |
| Through a property whose value is another property | `${properties.shop.displayName}` |
| In XPath | `project:getMinaProperty('shop.region')` |

Run **Read-in-Mappings** and look at the output of **End**: `byName` is `Local Shop`, `pathInsideJson` is `200`. Choose **qa** and run it again: `Test Shop` and `300`. Numbers and booleans keep their type. **Use-in-Task-Flow** uses properties to choose a branch, set how often a loop repeats, and name the Subtask to call. **Insights → MINA Review** shows what happens when you delete one of the properties.

## DataCompose Iterations and Groups

Import [DataCompose Iterations and Groups](../frontend/public/samples/datacompose-iterations.json) and run **Run-Sample**. Open **Group-Order-Lines → DataCompose → Input** to inspect the mapping.

The sample sorts the regions as East and West. `current-grouping-key()` yields the region, and `current()/sku` reads the first SKU in that group. The inner **For Each** iterates `current-group()`. It uses `current-element()/sku` for the current SKU, `./qty` for quantity, and `.` to copy the complete current line. `position()` starts at 1 for the groups and starts again at 1 within each group. The example returns East with E1, then West with W1 and W2.

## RabbitMQ Receiver to EMS Topic

Import [RabbitMQ Receiver to EMS Topic](../frontend/public/samples/rabbitmq-ems-topic.json) and run **Run-Local-Demo**. It seeds an in-memory RabbitMQ queue, receives the text message, publishes it to an in-memory EMS topic, confirms the RabbitMQ delivery, and reads back the published message. The final output includes `confirmed: true` and the original message text.

To run **Receive-Live-RabbitMQ** against real brokers:

1. Ask the broker administrators for a dedicated RabbitMQ queue, an EMS topic, and accounts with permission to consume and publish respectively. Start an EMS subscriber before sending the test message.
2. In the project's **local.properties**, set `rabbitmq.hostPort`, `rabbitmq.virtualHost`, `rabbitmq.username`, `rabbitmq.password`, and `rabbitmq.queue`. For a TLS listener, also set `rabbitmq.sslEnabled` and `rabbitmq.caFile` if your broker uses a private CA.
3. Set `ems.serverUrl`, `ems.username`, `ems.password`, and `ems.topic`. Install the [EMS client and JMS API drivers](VENDOR_DRIVERS.md#ems--jms). In **Live-EMS**, configure the provider connection factory if required for your installation.
4. Click **Run**, select only **Receive-Live-RabbitMQ**, and click **Start listener**. Publish `{"orderId":"SO-1001","status":"received"}` as a text message to the configured RabbitMQ queue.
5. Verify the EMS subscriber received the same text and the execution reached **Confirm-RabbitMQ-Delivery**. The success transition reaches confirmation only after the topic publisher succeeds.

## DataCompose Map & Test

Import [DataCompose Map & Test](../frontend/public/samples/datacompose-map-and-test.json) and run **Run-Sample**. The supplied order produces `{"reference":"SO-1001","customer":"ADA","amount":25}`.

Open **Build-Invoice → DataCompose → Input → Map & Test** and click **Run mapping test** to preview the same mapping with the prefilled JSON. Expand **Saved transformation tests** and click **Run saved suite** to check the standard order, a zero-quantity order, and a missing order ID. The third case passes when validation reports the required `reference` field.

## Security, email, directory and pattern samples

These five samples use the email, GraphQL, LDAP, Excel write, security, data-quality and integration-pattern activities. The task that opens first runs in **local** without any server. Tasks that need a server are separate and say so in their description. They end at a fault End with the fault type when the server is unavailable.

The **local** profile contains demo secrets marked `not-for-production`. Replace them with your own protected properties in every other environment. Key, secret and salt fields accept only `${properties.name}` bindings. Hosts use `example.com` placeholders.

| Sample | Task that runs offline | Expected result |
| --- | --- | --- |
| [Secure Partner API](../frontend/public/samples/secure-partner-api.json) | **Run-Offline-Demo** | `status: accepted`. The card shows as `**** **** **** 1111`, and the email and phone are masked. `partnerView` is the decrypted copy of `maskedOrder`. Supply `{"order": {...}}` with an invalid order to reach **End-Invalid-Order** with each error path. |
| [Signed Document Exchange](../frontend/public/samples/signed-document-exchange.json) | **Exchange-Invoice**, **Detect-Tampering** | Exchange returns `signatureValid` and `schemaValid` true. The schema is the project asset *partner-invoice.schema.json*. Detect-Tampering returns `tamperedSignatureValid: false` and `DECRYPTION_FAILED`. |
| [Email Order Intake](../frontend/public/samples/email-order-intake.json) | **Process-Sample-Email** | Parses the embedded email and writes `PO-2001.json` and `PO-2001.xlsx` with three order lines to `intake.outputDirectory`. The default is `~/.mina-samples/email-order-intake`. |
| [Directory Sync with Cache](../frontend/public/samples/directory-sync.json) | **Sync-Directory**, **Lookup-Cached-Contacts**, **Invalidate-Cache** | Sync caches three Sales contacts for 15 minutes. Lookup then reports `cacheHit: true`, and Invalidate deletes the entry. The cache is shared by the tasks of the project in one runtime. |
| [High-Volume Integration Patterns](../frontend/public/samples/high-volume-patterns.json) | All three tasks | Claim Check stores a 120-shipment batch in `patterns.claimDirectory`, passes only the ticket, then retrieves and deletes it. Rate-Limit-Burst raises `RATE_LIMITED` on the third call with a 5000 ms retry delay. Resequence releases events 1–3 in order, buffers 5 and flushes it, and reports 4 as skipped. |

To run the server-backed tasks:

1. **Call-Partner-GraphQL**: set `partner.graphqlUrl` to the partner endpoint. The flow sends the masked order as the `SubmitOrder` mutation with the signed JWT as a Bearer token. Replace `partner.jwtSecret` with the secret agreed with the partner.
2. **Receive-And-Confirm**: set the `mail.imap*` and `mail.smtp*` properties, including the passwords, and `mail.fromAddress`. Send a message whose subject contains *Purchase order*, with a JSON order like the embedded sample attached. The task reads one unseen message and marks it seen. It replies to the sender with the order lines as an Excel attachment. With no new message it ends at **End-No-Mail**.
3. **Sync-Directory** against LDAP: set `directory.useSampleEntries` to false and set `ldap.url` (`ldaps://`), `ldap.bindDn`, `ldap.bindPassword` and `ldap.peopleDn`. Pass `{"department": "Finance"}` to read another department. Filter values are escaped. **Update-Contact-Title** needs a bind account with write access. It replaces the title of `{"uid": "...", "title": "..."}` and invalidates the cached Sales contacts.

Use the **redis** cache or rate-limit store when several runtimes must share state. Use a shared folder or S3 for claim checks that another application retrieves.

## Webhook and data toolkit sample

[Webhook Order Gateway](../frontend/public/samples/webhook-order-gateway.json) uses Sign Webhook, Verify Webhook Signature, Hash Payload, Check Schedule Window, Query Records, JSON Patch and Render Template. All three tasks run offline in **local**. The `webhook.signingSecret` property is a demo `whsec_` secret marked `not-for-production`; bind your partner's secret in every other environment.

| Task | Expected result |
| --- | --- |
| **Receive-Signed-Webhook** | `status: accepted`, `signatureValid: true`, a SHA-256 `idempotencyKey`, three ranked order lines (the zero-quantity line is filtered out), the order patched to `status: accepted` and `version: 4`, and a rendered confirmation. Pass `{"receivedAt": "2026-12-19T13:00:00"}` (Saturday afternoon in Europe/London) to reach **End-Deferred** with `nextOpen` on Monday at 08:00. |
| **Detect-Forged-Webhook** | `tamperedValid: false` with `tamperedReason: MISMATCH` for the changed total, and `replayFault: WEBHOOK_TIMESTAMP_INVALID` for the call replayed an hour later. |
| **Summarize-Shipped-Orders** | Shipped orders grouped by country with `count` and exact `sum_total`, a base64url SHA-256 `reportDigest`, and the JSON Patch `changes` against the previous report. |

To receive real webhooks, put an HTTP Listener in front of **Verify Webhook Signature**, enable its **Keep raw request text** option and map the listener output to `request`. Choose the sender's convention (Standard Webhooks, GitHub, Stripe, Slack, Shopify or custom HMAC) and pass `webhookId` to **Deduplicate Message** to drop redeliveries.

## Parsing, mapping assistant and EDI samples

These three samples run offline in **local**, and every task is a Starter Task, so each project also packages unchanged as an **Engine Python archive** (**Package → Engine Python archive**). The archive contains `README.md` and `requirements.txt`; run a task with `python run.py --task <task name>`.

[Data Format Parsing Workbench](../frontend/public/samples/data-format-parsing-workbench.json) shows the [Parse and Render](PARSE_RENDER_ACTIVITIES.md) rules, one lesson per task:

| Task | Expected result |
| --- | --- |
| **Parse-Typed-Orders** | Three typed orders (`quantity` integer, `unitPrice` number, `express` true/false). With **Continue on record errors**, `rejected` lists record 2 (line 3, `invalid integer 'x'`) and record 4 (line 5, `invalid boolean 'maybe'`). `acceptedText` is the pipe-separated render of the good orders. |
| **Parse-Fixed-Width-Payments** | Three payments read with `start:end` offsets; `000125.50` becomes `125.5` and names are trimmed. |
| **Render-Mixed-Records** | `stockCsv` has the columns `sku,quantity,backordered,dimensions,tags,note` (every key of every record), `true`/`false`, and nested values as JSON. `shipmentXml` has an `id` attribute and two `line` elements. |
| **Keep-Exact-Decimals** | `settlementAmount` stays `12345678901234567.89` in the parsed value and in `renderedJson`. |
| **Read-Csv-File-With-Bom** | Writes `stock.csv` (a UTF-8 byte order mark and CRLF line endings) to `workbench.folder` (default `~/.mina-samples/data-format-parsing-workbench`). Read File returns `startsWithBom: false` and `keepsCrlf: true`, and the parsed first column is `sku`. |
| **Catch-Parse-Error** | `status: rejected`, `faultType: ParseDataException` and `Record 2 (line 4): field 'quantity': invalid integer 'three'`. The blank line is not a record, so the numbers differ. |

[Mapping Assistant Patterns](../frontend/public/samples/mapping-assistant-patterns.json) holds one DataCompose activity whose rules were all made with the [mapping assistant](STUDIO_MAPPING.md). Run **Run-Sample**. It calls **Compose-Order-Summary** with the four orders in the `orderFeed` task variable. Then open **Compose-Order-Summary → Build-Summary → Input** and click **Edit…** next to a field to see its rule in the guided builder:

| Field | Assistant rule | Result |
| --- | --- | --- |
| `summaries` | **Repeat for each** `orders`, sorted by `total` descending. `orderId` and `total` are mapped automatically. | SO-1004, SO-1001, SO-1002, SO-1003 |
| `tier` | **If / else**: total *is at least* 2000 → Platinum, *is at least* 1000 → Gold, otherwise Standard | Platinum, Gold, Standard, Standard |
| `shippingZone` | **If / else**: country *is one of* DE, FR, IT → EU, *equals* US → North America, otherwise International | International, EU, North America, EU |
| `giftMessage` | **Only if** the message *has a value* | Left out for SO-1002 (empty) and SO-1003 (missing) |
| `customerName`, `email`, `orderDate`, `totalText`, `label` | **Use a function…**: `titleCase`, `lowerCase`, `formatDate(…, "dd MMM yyyy")`, `formatNumber(…, "#,##0.00", "en-US")`, `concat` | `Ada Lovelace`, `ada.lovelace@example.com`, `18 Dec 2026`, `1,850.00`, `SO-1001 / DE` |
| `summaries.lines` | Nested **Repeat for each**, sorted by `qty` descending, with `size` = **If / else** (*is at least* 10 → bulk) | `GADGET-3` (bulk) first for SO-1001 |
| `regions` | **Group…** orders by `region`, sorted by region, with `count(current-group())` and `sum(current-group()/total)` | AMER 1 / 420, APAC 1 / 2600, EMEA 2 / 1925.5 |

**Map & Test** holds the same feed as sample data and a saved test case. Change a rule and run the saved suite to see what changed.

[EDI Partner Document Intake](../frontend/public/samples/edi-partner-document-intake.json) needs no trading partner connection:

| Task | Expected result |
| --- | --- |
| **Acknowledge-Purchase-Orders** | Parses an X12 interchange with two 850 purchase orders. The interchange starts with a byte order mark and uses CRLF line breaks. The task creates a 997 from EXAMPLESUPPLY to EXAMPLEBUYER that accepts both orders (`AK9*A*2*2*2`). Reading the 997 back gives group 417 status `A`. |
| **Reject-One-Order** | The `rejectedOrders` decision rejects transaction 0002: `AK5*R` for 0002 and the group is partially accepted (`AK9*P*2*2*1`). |
| **Catch-Broken-Interchange** | `faultType: TradingPartnerException` with `SE count does not match its envelope: declared '8', found 7 (segment 9 SE)`. |

The 997 uses fixed control numbers (`000000901`, group `901`) and a fixed timestamp, so each run gives the same file. In a real flow, map new control numbers from a sequence and leave the timestamp empty to use the current time.
