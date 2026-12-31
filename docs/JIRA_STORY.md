# Build or review an integration from a Jira story

## Parse a request once and reuse it

In AI Build, describe the inbound format, for example “Receive XML from Kafka topic orders.in. Send to Kafka topic orders.out.” Attach a source XSD, XML sample or JSON sample under **Add design files** to expose nested fields in Studio. A source contract can be used without a target or workbook.

Router parses the incoming document once. Inspect **Call Main → Input → request** for the parser output. XML uses the structured document with its root preserved. Native JSON keeps the original object or array. Each generated stage receives the parsed request under `input.request`, alongside the original Router input and transaction ID. Generated lookup and parallel tasks inherit the request structure. Drag the document from Start or reference `${input.request.orders.orderitem}` directly. Do not add another parser for the same request.

Publication receives the transformed target in `input.value`. Its Start exposes the target fields directly. Main passes source context only when required for routing, headers, URI parameters or duplicate prevention. JSON publishers send the target document and XML publishers use the rendered XML. Without a contract, object contents depend on the actual message. Use an XSD to specify XML types and repeating fields even when only one item arrives. Regenerate older designs in a separate project to review the mappings before replacing customized tasks.

## Automatically schedule dependent reads and recover specific errors

In AI Build expand **Schedule dependent lookups and handle missing records** and click **Use automatic scheduling example**. Replace the example hosts, configure Kafka and choose the fallback that your business rules allow.

```text
Receive JSON from Kafka topic orders.in.
GetQuote: GET https://integration.example.org/quote/{enrichment.Inventory.qty}
GetTax: GET https://integration.example.org/tax/{enrichment.Customer.state}
Customer: GET https://integration.example.org/customers/{customerId}
Inventory: GET https://integration.example.org/inventory/{sku}
Automatically parallelize independent lookups with concurrency 2.
On Customer HTTP 404 return JSON {"state":"AZ"}
POST https://integration.example.org/orders
```

For input `{"customerId":18,"sku":"A"}`, Customer and Inventory run together. Once both finish, GetQuote uses Inventory.qty and GetTax uses Customer.state. The two dependent requests can run together. The generated flow waits for them before publishing. A Customer 404 logs a warning and supplies the declared object. A 403 still fails the flow. Arizona is only a sample business default.

Use **Planning decisions** to review reordered calls and parallel groups. Automatic scheduling applies to named GET, HEAD and SELECT steps with explicitly mapped dependencies. Use side-effect-free queries. The planner respects write boundaries and rejects cycles. For manual scheduling specify separate lines such as `Run Customer and Inventory in parallel.` and `Run GetQuote and GetTax in parallel.` instead of the automatic instruction.

Use one line per GET fallback, with HTTP 404, 410, 429, 500, 502, 503 or 504 and a literal JSON object. Keep credentials out of fallback values. The handler runs after configured retries. Use **MYPYUnit → AI Lookup recovery** to check recovered and unhandled faults, then test live responses for shape and permissions.

## Chain lookup results across subtasks

Select **AI Build → Run parallel lookups with custom login and recovery → Use parallel lookup example** with an empty prompt. In this example the quote depends on inventory, even though the quote appears first.

```text
Receive JSON from Kafka topic orders.in.
GetQuote: GET https://integration.example.org/quote/{quantity}/{request.customerId}
Use checkInventory.rows.0.qty as GetQuote.quantity.
FetchCustomer: GET https://integration.example.org/customers/{customerId}
CheckInventory: Find inventory.sku, total of inventory.qty as qty, rank by inventory.sku as ranking from inventory join sites on inventory.siteId equals sites.id where inventory.sku equals request.sku and sites.region equals request.region order by qty descending limit 5
Run FetchCustomer and CheckInventory in parallel.
Custom authentication: POST https://integration.example.org/login with JSON fields user and password, token from data.session, expiry from data.ttl, send in X-Session for FetchCustomer.
Automatically recover transient read errors.
ReserveStock: POST https://integration.example.org/reserve/{enrichment.CheckInventory.rows.0.qty}
Notify: POST https://integration.example.org/notify
If ${enrichment.CheckInventory.rows.0.qty} > 5 call ReserveStock otherwise call Notify.
POST https://integration.example.org/orders
Authentication script: fallback data.alternate | trim | remove-prefix Session
```

**Planning decisions** shows the corrected name and order. The two parallel reads finish before GetQuote. With customerId 18 and quantity 7 the quote path becomes `/quote/7/18`. ReserveStock receives `/reserve/7`. The request body remains the original parsed order. Credentials are scoped to FetchCustomer. Configure real endpoints, Kafka, JDBC and login properties before live execution.

Use `Use Source.field as Target.parameter` for a declared URL placeholder or named SQL parameter. For example, add `FindPrice: Find price from prices where sku equals request.product` and `Use CheckInventory.rows.0.sku as FindPrice.product`. Only unconditional GET and SELECT results can supply values. For URI paths, `{request.customer.id}` reads nested input and `{enrichment.CheckInventory.rows.0.qty}` reads a lookup result directly.

AI Build orders reads around their dependencies. Cycles, dependencies inside one parallel block, duplicate parameter assignments and dependencies that require moving a write stop generation. Check **MYPYUnit → AI Lookup dependencies** for isolated failures that verify downstream calls are skipped. Mocked tests cannot establish the actual response shape. Use an integration environment to verify IDs, missing rows and permissions.

## Run independent lookups with custom authentication

### Discover a database and check generated SQL

Open an existing project, configure a JDBC connection and select its environment. In **AI Build → Add Tasks → Discover database schema**, select the connection. Generate reads metadata again on each preview. Studio sends the local planner table and column names only. It reuses the selected connection for all named database steps. Inspect **Discovered database · review SQL** and **Planning decisions** before applying. Use a schema with 1–2,000 visible tables or views and simple unquoted identifiers.

```text
Receive JSON from Kafka topic orders.in.
Summary: Find customerId, total of amount as spend from orders having spend greater than request.minimum order by spend descending
Details: Find distinct customerId, if amount greater than request.minimum then discount else amount as price, row number by amount descending per customerId as rowNum from orders order by rowNum
POST https://integration.example.org/orders
```

The planner resolves unique case and underscore variants such as customerId to customer_id, adds missing GROUP BY for plain dimensions in aggregate queries and expands aggregate aliases in HAVING. Unknown or ambiguous fields stop generation. Qualify duplicate columns with the table name. Explicit SELECT and WITH require discovery off. Discovery verifies identifiers only. Confirm column types, keys, dialect and write permissions separately. The preview never executes generated SQL.

### Script the login response

Add this line to a custom authentication request when the provider returns a different token field or scheme.

```text
Authentication script: fallback data.alternate | trim | remove-prefix Session
```

Instructions run left to right after HTTPS login and before token caching. Use fallback with a dotted response path for a missing token, trim, prefix or remove-prefix with a scheme, base64, decode-base64, json with a dotted path inside encoded JSON, or urlencode. Use a custom X- header for a prefixed token. Without a custom header the transport adds Bearer. Scripts allow up to 12 instructions and 1,024 characters. They cannot run external code or read files. A missing or invalid token stops the request. Recovery does not modify deployed SQL or retry writes.

### Example prompt

In AI Build, expand **Run parallel lookups with custom login and recovery** and use the example in an empty prompt. Replace example hosts and configure Kafka and JDBC before running.

```text
Receive JSON from Kafka topic orders.in.
FetchCustomer: GET https://integration.example.org/customers/{customerId}
CheckInventory: Find inventory.sku, total of inventory.qty as qty from inventory join sites on inventory.site_id equals sites.id where inventory.sku equals request.sku and sites.region equals request.region group by inventory.sku order by qty descending limit 5
Run FetchCustomer and CheckInventory in parallel.
Custom authentication: POST https://integration.example.org/login with JSON fields user and password, token from data.session, expiry from data.ttl, send in X-Session for FetchCustomer.
Automatically recover transient read errors.
ReserveStock: POST https://integration.example.org/reserve
Notify: POST https://integration.example.org/notify
If ${enrichment.CheckInventory.rows.0.qty} > 5 call ReserveStock otherwise call Notify.
POST https://integration.example.org/orders
```

Set `integration.auth.clientId` and the password property `integration.auth.clientSecret` in the selected environment. Keep credentials out of stories and prompts. The HTTPS login sends these values as JSON under the two field names. The response supplies a token and a lifetime in seconds. Only FetchCustomer receives the X-Session header. For standard OAuth, refresh token and authorization code grants require externally supplied credentials and grant values.

One parallel block groups consecutive independent GET, HEAD or SELECT lookups. The group waits for their named results before routing. With the recovery instruction, a request can renew a rejected session once on 401, and GET and HEAD retry temporary errors up to twice with backoff. A write is sent again only after a 401, because the server did not process it. Permanent errors still require handling.

Use named request bindings such as `:sku` for explicit SELECT or WITH queries. The structured query syntax supports joins, aggregates, WHERE, GROUP BY, HAVING, ORDER BY and LIMIT. Review SQL against the actual database dialect and use a read-only account for lookups. The parser cannot verify database permissions or side effects of SQL functions.

For separate writes use steps such as `SaveOrder: Insert into orders fields id, amount`, `SetAmount: Update orders set amount equals request.amount where id equals request.id` or `RemoveOrder: Delete from orders where id equals request.id`. Check target keys and permissions before executing.

## Generate scoped variables, lookups and authenticated requests

Open **AI Build** or start a new project from a Jira story. Expand **Plan variables, lookups and authenticated HTTPS calls** to load an example into an empty requirement. Give each step its own line. For example, use this order processing design.

```text
Receive JSON from Kafka topic orders.in.
Set task variable orderId from request.orderId.
Set job shared variable trackingId from correlationId.
Get job variable trackingId in Publication.
FetchCustomer: GET https://customers.example.org/customers/{customerId}
CheckInventory: SELECT qty FROM inventory WHERE sku = :sku
ReserveStock: POST https://inventory.example.org/reserve
Notify: POST https://notifications.example.org/out-of-stock
If qty > 0 call ReserveStock otherwise call Notify.
Obtain an OAuth2 client credentials token from https://auth.example.org/token.
POST https://orders.example.org/orders
```

The condition in this example checks the **request** quantity. To check a lookup result instead, use a reference such as `${enrichment.CheckInventory.rows.0.qty} > 0` in the decision. Review the empty-result path for your database. The Publication request runs after either successful branch. Add filter or validation rules when a business outcome should prevent publication.

- **Variables.** AI Build initializes declared variables in Main. For example, `Set variable amount as number from request.amount.` creates a task variable. Use `across tasks` for job scope, or `across jobs` for application scope. Explicit scopes take precedence. Application assignments can overwrite a concurrent job's value. Never use application variables to hold access tokens or per-order state. Use a source schema or an explicit data type when the field type matters.
- **Named tasks.** Each named lookup becomes an editable subtask called from Enrichment. Path fields and SQL parameters come from the request. SQL uses named bindings. A name without implementation details produces a partial task that stops with an error until configured. Keep SQL to a single parameterized SELECT and provide the JDBC connection in Studio. Review results under the enrichment data passed to Transformation and Publication.
- **Authentication.** Configure `integration.auth.clientId` and the password property `integration.auth.clientSecret` in the correct environment. The HTTP client obtains and caches the bearer token, renews expired tokens and invalidates a rejected token on HTTP 401. The request is then sent once more with a fresh token, also a write, because the server did not process it. After a second 401 it fails. Credentials apply to the publication endpoint by default. Use `Obtain an OAuth2 client credentials token from https://auth.example.org/token for FetchCustomer.` to target a named HTTP lookup instead.
- **Other authentication options.** Use one of `Use Basic authentication.`, `Use a bearer token.`, `Use JWT.` for a supplied signed token, or `Use an API key in header X-API-Key.` Add `Use mutual TLS.` for client certificate and key file properties. Keep secrets out of prompts, URLs, spreadsheets and Jira. Supply the indicated values through environment settings and configure trusted certificate authorities for private endpoints.
- **Verification.** Preview checks the graph and runs up to 40 generated isolated MYPYUnit cases within a six-second budget. Synthetic mocks replace external systems, parsing, mappings and other operations requiring isolation. Review any partial results, missing properties, connection settings and failed or untested cases. Use Map & Test for actual transformations and verify against your QA services before deployment. An isolated pass cannot establish live connectivity or complete coverage of a free-form requirement.

## Deliver one transformed message to several destinations

In AI Build or a new Jira project, expand **Send to multiple queues or topics**. Pick the destination type, enter the name and click **Add to requirement** for each destination. Keep the send lines together. Reorder them in the requirement before generating the preview. With an empty requirement, **Use example in empty prompt** loads this flow.

```text
Receive JSON from Kafka topic orders.in. Parse JSON.
Send to Kafka topic orders.out.
Send to GCP Pub/Sub topic audit.
Send to Kafka topic archive.
Retry publication twice.
```

One sentence also works. Try “Send to Kafka topic orders.out, GCP Pub/Sub topic audit and Kafka topic archive.” Choose up to 32 distinct destinations from Kafka and Pub/Sub topics, EMS queues or topics, JMS queues and RabbitMQ queues. Use a broker name for each destination. Use letters, numbers, hyphens and underscores with dots between segments. Use a separate design for conditional routing.

### Prevent duplicates and resume unfinished deliveries

Expand **Prevent duplicates and resume delivery** in AI Build, enter a stable request field such as `event.id`, set the retention and storage options, and click **Add recovery to requirement**. You can also add a sentence to AI Build or a Jira story.

```text
Receive JSON from Kafka topic orders.in. Parse JSON.
Send to Kafka topic orders.out and GCP Pub/Sub topic audit.
Retry publication twice.
Prevent duplicates by event.id for 7 days using SQLite.
```

Use a unique string or number for each event, outside repeating records. The key comes from the parsed source, even if the transformation omits it. Recovery is opt-in and applies to ordered broker sends, including the Delivery Plan worksheet. Conditional destinations are excluded. Existing flows keep their original behavior.

MINA records progress after each successful send. If the audit publish fails after Kafka succeeds, a retry or source redelivery resumes at the audit publish. For batches, completed batches and completed destinations in the current batch are skipped. The normal Router confirmation follows success. A complete replay skips every recorded send. A missing key, changed transformed value or conflicting plan stops publication. Concurrent work on an active send fails for retry rather than acknowledging unfinished delivery.

Progress is scoped to project, environment, Publication task and key. Use separate test environments for Debug. SQLite uses the message state file under MINA_DATA_DIR or MINA_MESSAGE_STATE_FILE. Keep that file on persistent local storage. For replicas use `Prevent duplicates by event.id for 7 days using PostgreSQL.` Install psycopg and set MINA_MESSAGE_STATE_POSTGRES_DSN to the same protected database connection on every worker. The account needs permission to initialize the mina_message_state schema and tables.

The default retention is seven days, selectable from 1 to 365 days. After expiration the same key can publish again. An interrupted worker's lease expires after five minutes without renewal. Recovery needs source redelivery or explicit replay. It does not undo earlier sends or protect enrichment side effects. If a broker accepted a send but its acknowledgment or the progress write was lost, the message may be sent again. Use idempotent consumers for this case. Isolated MYPYUnit mocks bypass broker delivery and durable state.

### Build an ordered batch integration from Excel

Upload the source and target samples and the mapping workbook. Select the mapping worksheet. AI Build reads the following additional sheets automatically in the selected workbook.

1. In **Destinations**, add a **Transport** and a **Destination** column. Fill one row per send in delivery order. For example, use `Kafka topic` with `orders.out`, then `GCP Pub/Sub topic` with `audit`. Keep this list in one workbook. An explicit list in your requirement must match the sheet.
2. In **Delivery Plan**, set **Collection** to `shipment.items` and **Batch Size** to `2` on one data row. This example uses a structured target array. A size of 1 sends individual records. Omit the sheet to send the whole document unless the prompt specifies batching.
3. Enter “Receive JSON from Kafka topic orders.in. Parse JSON. Transform the source document using the mapping workbook.” Alternatively, specify delivery in the prompt with “Publish each item in shipment.items in batches of 2 to Kafka topic orders.out and GCP Pub/Sub topic audit.”

Enter each transformation as text in the **Transformation Rule** column without a leading equals sign. Use the repeated source and target field paths in **Source** and **Target**.

| Source | Target | Transformation Rule |
| --- | --- | --- |
| lines.qty | shipment.items.net | ROUND(${lines.qty} * ${lines.price}, 2) |
| lines.qty | shipment.items.tier | IFS(${lines.qty} >= 4, "large", ${lines.qty} = 3, "medium", TRUE, "small") |
| lines.code | shipment.items.region | SWITCH(${lines.code}, "A", "West", "B", "East", "Other") |

IFS takes the first matching condition and requires a final TRUE fallback. SWITCH compares a source field with each case in order and requires a default result. Keep all results compatible with the target type. AI Build compiles the rules into editable DataCompose expressions.

Run **AI Delivery checks** in MYPYUnit. For three records and a batch size of two, each destination receives the first two records before any destination receives the last record. An empty array skips all sends. A missing array or object in its place fails the flow. The generated checks exercise second-batch failures per destination when retries are disabled.

Inspect **Publication** in the preview. The steps run in order and reuse the transformed message, including any workbook mappings. Repeated brokers reuse a connection. Review each connection and watch for a warning if a sender points back to the source. A failed send stops subsequent delivery and bypasses the normal source confirmation. A retry of the whole source message can repeat earlier successful sends. Use a stable message ID and deduplicate at each receiver when required.

Open **MYPYUnit** and run **AI Router checks** and **AI Failure checks** before connecting to real brokers. With retries enabled, inspect **AI Retry checks** and **AI Resilience Lab** as well. These tests simulate dependencies and do not establish live broker connectivity.

## Read and review a story

Open **Jira Story** in the Studio ribbon under **AI**, alongside **AI Build** and **Build Catch**. To create a project from the welcome screen, select **AI Build or Jira Story**, open the **Jira** tab, and enter a project name before generating the preview.

1. Select **Paste story** and paste the description and acceptance criteria. To load a Jira Cloud issue, select **Read Jira Cloud issue**, enter its `https://<site>.atlassian.net/browse/<issue-key>` link, and click **Read issue**. To read a private issue, provide your Jira email and a site API token with issue access. Leave both credential fields blank for a public issue. For Jira Data Center or custom domains, paste the story.
2. Review the editable story text. Include the trigger, input and output contracts, operation and destination, field mappings, and expected behavior on failure. If acceptance criteria live in a separate Jira text field, enter its ID, such as `customfield_10042`, before reading the issue. You can also include issue type, status, and available parent and subtask summaries in the same read. You can remove any of this context before requesting a preview.
3. Choose one of the following targets.

| Target | Workflow |
| --- | --- |
| New project | Enter a project name and click **Generate preview**. Inspect the tasks, activity configuration, and proposed connections. Click **Create project** to open a separate project, then validate and save it. |
| Review existing flow | Select a task and click **Review flow**. Compare the story with the existing activities and transitions, then check the reported gaps. |
| Extend existing flow | Select a task and an unconditional success transition outside loops. Click **Generate preview** and inspect the proposed sequence. For each proposed connection, create the draft connection or reuse an existing connection of the same type when available. Click **Insert activities** to add the steps between the selected endpoints. Review mappings that use `${last}` because the preceding output on that path has changed. |

The existing-flow extension adds a linear sequence and any draft assets. Use Studio to make changes to existing activities, conditions, loop membership, and error handling. Check generated connection settings, schemas and input mappings, then run **Validate Task** or **Validate Project** before using Run or Debug.

For a new project, attach source and target contracts and Excel workbooks in **Design schemas and workbooks**. Router parses the request and calls Main. Main calls Filters, Validation, Enrichment, Transformation, and Publication in that order. The **Generated integration stages** section of the MINA documentation describes the workbook columns and request logging settings.

Mapping workbooks use the same **Source**, **Target**, and **Transformation Rule** columns as AI Build. Source and target types, sample values, and rule notes are optional reference columns.

Write conditions such as “Skip orders when status is CANCELLED” or “Amount must be positive” in a new-project story. For explicit rules, put `Filter when:` or `Reject when:` on its own line and add `=>` followed by an optional reason. Inline rules run before workbook rules in the same stage.

Select **Download review** to save the findings, proposed activity names, and selected connection names as JSON for a development handoff. The review file omits the Jira API token and connection configurations.

Without a configured AI provider, the local blueprint recognizes Studio palette names and common phrases such as `parse JSON`, `publish to Kafka`, and `HTTP request`. Its flow review compares activity operations. Add Java Activity, Python Invoke, and External Command in Studio with your own implementation. With a configured OpenAI provider, preview requests send the reviewed story text and selected task activity and transition metadata to that provider. The Jira token is used for the issue read and cleared from the dialog afterward. Use the story field for requirements and the Studio connection editor for secrets.

See the [Jira Cloud Get issue API](https://developer.atlassian.com/cloud/jira/platform/rest/v3/api-group-issues/#api-rest-api-3-issue-issueidorkey-get) for Jira issue access requirements.
