/**
 * Editor contracts for the integration toolkit activities: webhook signatures,
 * payload hashing, schedule windows, text templates, JSON Patch, record queries
 * and OData queries (backend/app/integration_toolkit.py, odata_connector.py).
 *
 * Kept outside ActivityEditor.tsx so the editor chunk stays inside the Studio
 * bundle budget. The function is pure: the help generator extracts it with the
 * editor's own field factories (frontend/scripts/build-documentation.mjs).
 */
type ToolkitField = { key: string; label: string; type?: any; help?: string; [extra: string]: any };
type ToolkitDataField = { key: string; label: string; type: string; required?: boolean; help?: string };
type ToolkitContract = {
  configuration: ToolkitField[];
  input: ToolkitDataField[];
  output: ToolkitDataField[];
  errors: { type: string; description: string }[];
};

export function integrationToolkitContracts(
  f: (key: string, label: string, type?: any, help?: string) => ToolkitField,
  d: (key: string, label: string, type?: string, required?: boolean, help?: string) => ToolkitDataField,
): Record<string, ToolkitContract> {
  const secret = (key: string, label: string, help: string): ToolkitField =>
    ({...f(key, label, "text", `${help} Bind a protected environment property; inline values and Input mappings are rejected.`), propertyBrowse: true, secret: true});
  const generic = (config: any) => config.webhookProfile === "hmac";
  const profile = {...f("webhookProfile", "Webhook convention", "select", "standard follows the Standard Webhooks specification (webhook-id, webhook-timestamp, webhook-signature; also accepts svix-* headers). github checks X-Hub-Signature-256. stripe checks Stripe-Signature t= and v1=. slack checks X-Slack-Signature over v0:timestamp:body. shopify checks X-Shopify-Hmac-Sha256. hmac lets you choose the header, hash, encoding and prefix."),
    options: ["standard", "github", "stripe", "slack", "shopify", "hmac"]};
  const genericFields = [
    {...f("signatureHeader", "Signature header", "text", "Header that carries the signature, for example X-Signature. Defaults to X-Signature."), when: generic},
    {...f("hashAlgorithm", "HMAC hash", "select", "Hash used for the HMAC. sha1 exists only for legacy senders."), options: ["sha256", "sha512", "sha1"], when: generic},
    {...f("signatureEncoding", "Signature encoding", "select", "How the signature bytes are written in the header."), options: ["hex", "base64"], when: generic},
    {...f("signaturePrefix", "Signature prefix", "text", "Text before the signature, such as sha256=. Leave blank when the header holds only the signature."), when: generic},
    {...f("timestampHeader", "Timestamp header", "text", "Optional header with the epoch-seconds send time. When set, the replay window is checked."), when: generic},
    {...f("signedContent", "Signed content", "select", "body signs the raw body; timestamp.body signs the timestamp, a dot and the body (needs Timestamp header)."), options: ["body", "timestamp.body"], when: generic},
  ];
  const webhookConfiguration = {type: "WEBHOOK_CONFIGURATION", description: "The secret is missing, shorter than 16 bytes, inline instead of property-bound, or a setting is invalid; or the body is a parsed object instead of the exact request text."};
  const httpErrors = ["HTTP_CONFIGURATION:The URL, connection or HTTP settings are invalid.", "HTTP_CONNECTIVITY:The endpoint could not be reached.", "HTTP_TIMEOUT:The endpoint did not respond in time.",
    "HTTP_CLIENT_ERROR:The endpoint returned a 4xx status without an OData error body, or 429.", "HTTP_SERVER_ERROR:The endpoint returned a 5xx status.", "HTTP_BAD_RESPONSE:The response body was invalid or too large.", "HTTP_CIRCUIT_OPEN:The endpoint circuit breaker is open after repeated failures."]
    .map(item => ({type: item.split(":")[0], description: item.slice(item.indexOf(":") + 1)}));
  const validation = (description: string) => ({type: "VALIDATION", description});
  return {
    webhook_verify: {
      configuration: [profile,
        secret("signingSecret", "Signing secret", "Shared webhook secret, at least 16 bytes. For standard, a whsec_ secret is Base64-decoded; other conventions use the text as given."),
        secret("previousSigningSecret", "Previous signing secret", "Optional old secret accepted during rotation. matchedSecret shows which secret verified the call."),
        f("toleranceSeconds", "Replay window (seconds)", "number", "Largest allowed difference between the signed timestamp and now, from 0 to 86400. Defaults to 300. 0 turns the check off, which allows replayed calls."),
        f("failOnInvalid", "Fault on invalid signature", "boolean", "Enabled by default. When cleared, an invalid or expired call returns valid=false and reason instead of a fault."),
        ...genericFields],
      input: [d("request", "HTTP Listener output", "object", false, "The listener output. Its headers and rawBody are used. Enable Keep raw request text on the listener so JSON bodies keep the exact bytes that were signed."),
        d("headers", "Request headers", "object", false, "Header names and values, or header pairs. Overrides request.headers. Names are matched case-insensitively."),
        d("body", "Raw body text", "string", false, "Exact request text that was signed. Overrides request. A parsed JSON object is refused because whitespace and key order are part of the signature."),
        d("bodyBase64", "Raw body bytes (Base64)", "string", false, "Exact request bytes, for non-UTF-8 bodies. Takes precedence over body."),
        d("verificationTime", "Verification time", "string", false, "Epoch seconds or ISO 8601 time used as now for the replay window. Leave unmapped in production; map it to replay a stored call in tests.")],
      output: [d("valid", "Signature valid", "boolean", false, "True when the signature matches and the timestamp is inside the replay window."),
        d("profile", "Webhook convention", "string", false, "Convention that was checked."),
        d("webhookId", "Webhook ID", "string", false, "webhook-id, X-GitHub-Delivery or X-Shopify-Webhook-Id. Use it with Deduplicate Message to drop redelivered calls."),
        d("timestamp", "Signed timestamp", "integer", false, "Epoch seconds from the signed timestamp, when the convention has one."),
        d("ageSeconds", "Age (seconds)", "integer", false, "Now minus the signed timestamp."),
        d("matchedSecret", "Matched secret", "string", false, "current or previous."),
        d("reason", "Failure reason", "string", false, "Empty when valid. Otherwise MISSING_SIGNATURE, MISSING_ID, MISSING_TIMESTAMP, MALFORMED_SIGNATURE, MISMATCH, EXPIRED or FUTURE."),
        d("body", "Verified body text", "string", false, "The exact text that was verified."),
        d("payload", "Verified payload", "any", false, "The body parsed as JSON with exact decimals, or the text when it is not JSON.")],
      errors: [{type: "WEBHOOK_SIGNATURE_INVALID", description: "The signature header is missing or malformed, or no signature matches the body and secret. The code is MISSING_SIGNATURE, MISSING_ID, MALFORMED_SIGNATURE or MISMATCH."},
        {type: "WEBHOOK_TIMESTAMP_INVALID", description: "The signed timestamp is missing, or outside the replay window (code EXPIRED or FUTURE). Reply 401 and do not process the call."},
        webhookConfiguration],
    },
    webhook_sign: {
      configuration: [profile,
        secret("signingSecret", "Signing secret", "Shared webhook secret, at least 16 bytes. For standard, a whsec_ secret is Base64-decoded."),
        ...genericFields],
      input: [d("body", "Body", "any", false, "Text is sent as-is. Objects and arrays are written as compact JSON in their key order. Send the returned body text unchanged. Defaults to the previous activity output."),
        d("timestamp", "Timestamp", "string", false, "Epoch seconds or ISO 8601 time to sign. Defaults to now."),
        d("webhookId", "Webhook ID", "string", false, "Message ID for standard (generated as msg_... when blank), or the delivery ID header for github and shopify.")],
      output: [d("headers", "Signature headers", "object", false, "Headers to add to the outgoing HTTP Request, for example webhook-id, webhook-timestamp and webhook-signature."),
        d("signature", "Signature", "string", false, "The HMAC in the convention's encoding."),
        d("body", "Body text", "string", false, "The exact text that was signed. Send it as the request body."),
        d("bodyBase64", "Body bytes (Base64)", "string", false, "Present only when the body is not UTF-8 text."),
        d("timestamp", "Timestamp", "integer", false, "Signed epoch seconds."), d("webhookId", "Webhook ID", "string", false, "Message or delivery ID."),
        d("profile", "Webhook convention", "string", false, "Convention used.")],
      errors: [webhookConfiguration],
    },
    hash_payload: {
      configuration: [{...f("hashAlgorithm", "Algorithm", "select", "SHA-256 is the default. MD5, SHA-1 and CRC32 are for checksum compatibility only, not for security."), options: ["SHA-256", "SHA-384", "SHA-512", "SHA3-256", "BLAKE2b-256", "SHA-1", "MD5", "CRC32"]},
        {...f("digestEncoding", "Digest encoding", "select", "hex is lowercase. base64url has no padding."), options: ["hex", "base64", "base64url"]},
        f("keyFields", "Key fields", "text", "Optional comma-separated paths, such as orderId, customer.id. The digest then covers only these values, in this order, which makes a stable idempotency key."),
        f("failOnMismatch", "Fault on mismatch", "boolean", "Enabled by default. When cleared, a different expected digest returns matches=false.")],
      input: [d("payload", "Content", "any", false, "Text is hashed as UTF-8; objects and arrays as canonical JSON with sorted keys and exact decimals. Defaults to the previous activity output."),
        d("contentBase64", "Binary content (Base64)", "string", false, "Raw bytes to hash instead of payload, for example a file read as Base64."),
        d("expectedDigest", "Expected digest", "string", false, "Optional digest to compare in constant time, in the selected encoding.")],
      output: [d("digest", "Digest", "string", false, "The digest in the selected encoding."), d("algorithm", "Algorithm", "string", false, "The hash algorithm that produced the digest."),
        d("encoding", "Digest encoding", "string", false, "The digest encoding: hex, base64 or base64url."), d("contentType", "Content type", "string", false, "text, json, binary or key (Key fields)."),
        d("byteCount", "Bytes hashed", "integer", false, "Number of bytes that were hashed."),
        d("matches", "Matches expected", "boolean", false, "True or false when an expected digest was supplied, otherwise null.")],
      errors: [{type: "CHECKSUM_MISMATCH", description: "The digest differs from the expected digest. details.actual holds the computed digest."},
        {type: "HASH_CONFIGURATION", description: "The algorithm, encoding, key field path or a setting is invalid."},
        validation("The Base64 content is invalid, a key field is missing, the payload is not an object for Key fields, or the content is over 64 MiB.")],
    },
    schedule_window: {
      configuration: [f("timezone", "Time zone", "text", "IANA time zone such as Europe/London or America/New_York. Windows and holidays use its wall-clock time, including daylight saving. Defaults to UTC."),
        {...f("windows", "Open windows", "textarea", "One window per line: days, then start-end in 24-hour time. Days are Mon..Sun, ranges such as Mon-Fri, lists such as Mon,Wed, Weekdays, Weekends or Daily. An end at or before the start runs past midnight, for example Fri 22:00-02:00. Use 24:00 for the end of a day. Text after # is a comment."), required: true},
        f("holidays", "Holidays", "textarea", "Dates when windows that start on that day stay closed, one per line or comma-separated, as YYYY-MM-DD with an optional name, for example 2026-12-25 Christmas."),
        {...f("outsideAction", "When closed", "select", "route returns open=false so a conditional transition can wait or defer. fault raises OUTSIDE_SCHEDULE_WINDOW."), options: ["route", "fault"]}],
      input: [d("at", "Time to check", "string", false, "ISO 8601 date-time or epoch seconds. A time without an offset is read in the selected time zone. Defaults to now."),
        d("payload", "Payload", "any", false, "Passed through unchanged. Defaults to the previous activity output.")],
      output: [d("open", "Window open", "boolean", false, "True when the time is inside an open window."), d("at", "Checked time", "dateTime", false, "Checked time in the selected time zone."),
        d("timezone", "Time zone", "string", false, "The IANA time zone the windows were checked in."), d("dayOfWeek", "Day of week", "string", false, "The local day name, for example Monday."),
        d("matchedWindow", "Matched window", "string", false, "The window line that is open, when open."), d("holiday", "Holiday", "string", false, "Holiday name when the local date is a holiday."),
        d("nextOpen", "Next opening", "dateTime", false, "Start of the next open window when closed, within 400 days."), d("nextClose", "Closes at", "dateTime", false, "End of the current open period when open."),
        d("secondsUntilOpen", "Seconds until open", "integer", false, "0 when open. Map it to Sleep to wait for the window."),
        d("secondsUntilClose", "Seconds until close", "integer", false, "Seconds until the current window closes; 0 when closed."), d("payload", "Payload", "any", false, "The payload, unchanged.")],
      errors: [{type: "OUTSIDE_SCHEDULE_WINDOW", description: "When closed is fault and the time is outside every window. details.nextOpen holds the next opening."},
        {type: "SCHEDULE_CONFIGURATION", description: "The time zone is unknown, or a window or holiday line is invalid."},
        validation("The time to check is not an ISO 8601 date-time or epoch seconds.")],
    },
    render_template: {
      configuration: [{...f("template", "Template", "textarea", "Text with {{path}} values, such as {{order.id}} or {{lines[0].sku}}. Filters: {{name | upper}}, lower, trim, json, xml, html, url, base64, truncate:20, number:2 and default:\"text\". Blocks: {{#each lines}}...{{/each}} (with {{this}}, {{@index}}, {{@number}}, {{@first}}, {{@last}}, {{@key}}), {{#if path}}...{{else}}...{{/if}}, {{#unless}}, {{#with}}. {{$root.path}} reads the top-level data inside a block. {{{path}}} skips escaping and {{! note }} is a comment. No code runs."), required: true},
        {...f("escapeMode", "Escape values", "select", "none inserts values as text. html and xml escape markup characters. json escapes values as JSON string content. Filters json, xml and html escape on their own."), options: ["none", "html", "xml", "json"]},
        {...f("outputFormat", "Output format", "select", "text returns the rendered text. json also parses it, so value is the JSON document; values are then escaped as JSON string content unless Escape values says otherwise. Use | json to insert a value as JSON."), options: ["text", "json"]},
        {...f("missingValues", "Missing values", "select", "fail raises TEMPLATE_RENDER naming the path. empty inserts nothing. A default filter always applies."), options: ["fail", "empty"]}],
      input: [d("data", "Template data", "any", false, "Object or JSON text that the paths read from. Defaults to the previous activity output.")],
      output: [d("text", "Rendered text", "string", false, "The rendered template."), d("value", "Rendered value", "any", false, "Parsed JSON in json output format; otherwise the text."),
        d("length", "Length", "integer", false, "Characters rendered."), d("outputFormat", "Output format", "string", false, "The output format that was used: text or json.")],
      errors: [{type: "TEMPLATE_SYNTAX", description: "The template is empty or over 512 KiB, a tag, path, filter or block is invalid, or blocks are not balanced. The message names the line."},
        {type: "TEMPLATE_RENDER", description: "A value is missing, #each is not given a list or object, the number filter got text, the output is not valid JSON, or the output exceeds 16 MiB or one million loop iterations."},
        validation("Template data is text that is not valid JSON.")],
    },
    json_patch: {
      configuration: [{...f("patchMode", "Mode", "select", "apply runs an RFC 6902 JSON Patch (add, remove, replace, move, copy, test) atomically. merge applies an RFC 7386 merge patch, where null removes a member. diff creates the RFC 6902 patch that turns document into target."), options: ["apply", "merge", "diff"]}],
      input: [d("document", "Document", "any", false, "JSON value or JSON text to patch or compare. It is never modified. Defaults to the previous activity output."),
        d("patch", "Patch", "any", false, "apply: an array of operations such as {\"op\": \"replace\", \"path\": \"/status\", \"value\": \"shipped\"}. merge: an object. Not used by diff."),
        d("target", "Target document", "any", false, "diff only: the document to compare with.")],
      output: [d("document", "Result document", "any", false, "The patched document (the target for diff). Exact decimals are kept."),
        d("patch", "Patch", "any", false, "The applied patch, or the generated patch for diff."),
        d("operationCount", "Operation count", "integer", false, "Operations applied or generated."),
        d("changed", "Changed", "boolean", false, "True when the result differs from the input document."), d("patchMode", "Mode", "string", false, "The patch mode that was used: apply, merge or diff.")],
      errors: [{type: "JSON_PATCH_INVALID", description: "The patch or a document is malformed, an operation or JSON Pointer is invalid, or a path does not exist. details.index names the operation; nothing is applied."},
        {type: "JSON_PATCH_TEST_FAILED", description: "A test operation found a different value. Use it for optimistic checks such as the expected version. Nothing is applied."}],
    },
    query_records: {
      configuration: [f("filter", "Filter", "textarea", "One condition per line: path, operator, value. Operators: = != > >= < <= in, not in (with [a, b]), contains, startsWith, endsWith, exists, missing, isEmpty, notEmpty. Unquoted numbers compare numerically, also with numeric text; quote a value to compare text, for example code = \"007\"."),
        {...f("matchMode", "Match", "select", "all keeps records that meet every condition; any keeps records that meet at least one."), options: ["all", "any"]},
        f("sortBy", "Sort by", "text", "Comma-separated paths with optional asc or desc, for example amount desc, id. Missing values sort last."),
        f("distinctBy", "Distinct by", "text", "Comma-separated paths. Keeps the first record for each combination of values."),
        f("groupBy", "Group by", "text", "Comma-separated paths. Adds groups with the aggregates of the matched records."),
        f("aggregates", "Aggregates", "text", "With Group by: count, sum(path), min(path), max(path), avg(path). Results are named count, sum_amount and so on. Defaults to count."),
        f("selectFields", "Fields", "text", "Optional projection, for example id, customer.name as customerName. Blank returns whole records."),
        f("offset", "Skip", "number", "Records (or groups) to skip after sorting."), f("limit", "Limit", "number", "Maximum records (or groups) returned. 0 or blank returns all.")],
      input: [d("records", "Records", "array", false, "Array of objects or JSON text. Defaults to the previous activity output. The input is never modified.")],
      output: [d("records", "Records", "array", false, "Matching records after sort, skip, limit and projection."), d("count", "Records returned", "integer", false, "Number of returned records."),
        d("totalMatched", "Total matched", "integer", false, "Matching records before skip and limit."),
        d("groups", "Groups", "array", false, "One object per group with the group values and aggregates."), d("groupCount", "Group count", "integer", false, "Groups before skip and limit.")],
      errors: [{type: "QUERY_CONFIGURATION", description: "A filter line, sort key, path, aggregate, field or limit is invalid. The message names the line."},
        validation("records is not an array or is over one million records.")],
    },
    odata_query: {
      configuration: [{...f("resourceId", "HTTP client connection", "resource", "Optional shared HTTP client connection for the base URL, authentication, TLS, proxy, retries and redirects."), resourceType: "http"},
        f("url", "Service URL", "text", "OData service root such as https://host/odata/v4, or a path relative to the connection's base URL."),
        f("entitySet", "Entity set", "text", "Resource path appended to the service URL, such as Products or Customers('ALFKI')/Orders."),
        f("select", "Select ($select)", "text", "Comma-separated properties, such as Id,Name,Price."),
        f("filter", "Filter ($filter)", "textarea", "OData filter such as Price gt {minPrice} and Category eq {category}. Each {name} is replaced by the Filter parameters value as an escaped OData literal, so values cannot change the filter."),
        f("orderBy", "Order by ($orderby)", "text", "For example Name asc,Price desc."), f("expand", "Expand ($expand)", "text", "Navigation properties to include, such as Category or Orders($select=Id)."),
        f("top", "Top ($top)", "number", "Records per request. Blank leaves it to the server."), f("skip", "Skip ($skip)", "number", "Records to skip on the first request."),
        f("search", "Search ($search)", "text", "OData v4 free-text search, when the service supports it."),
        f("includeCount", "Include count", "boolean", "Requests the total count ($count=true, or $inlinecount for v2)."),
        f("followNextLinks", "Follow next links", "boolean", "Enabled by default. Reads @odata.nextLink (or __next) pages on the same host until Maximum pages or Maximum records."),
        f("maxPages", "Maximum pages", "number", "From 1 to 1000. Defaults to 10."), f("maxRecords", "Maximum records", "number", "From 1 to 1000000. Defaults to 10000. truncated is true when more exist."),
        {...f("odataVersion", "OData version", "select", "4.0 reads value and @odata.nextLink. 2.0 reads d.results and __next, and requests $format=json."), options: ["4.0", "2.0"]}],
      input: [d("filterParameters", "Filter parameters", "object", false, "Values for {name} placeholders in the filter. Text is quoted with quotes doubled; numbers, booleans, null and lists are written as OData literals."),
        d("headers", "Request headers", "object", false, "Extra HTTP headers. Accept is set by the activity.")],
      output: [d("records", "Records", "array", false, "Entities from every page read."), d("recordCount", "Records returned", "integer", false, "Number of records returned."),
        d("count", "Total count", "integer", false, "Server total when Include count is on."), d("pages", "Pages read", "integer", false, "Number of page requests that were made."),
        d("truncated", "More records exist", "boolean", false, "True when Maximum pages or Maximum records stopped paging."),
        d("nextLink", "Next link", "string", false, "Link to the next page when paging stopped early or Follow next links is off."), d("statusCode", "HTTP status", "integer", false, "Status of the last response.")],
      errors: [validation("A filter placeholder has no value, a parameter or option is invalid, the entity set is not a resource path, or no service URL is set."),
        {type: "ODATA_ERROR", description: "The service returned an OData error body (the code is the OData error code), a non-OData response, or a paging link to another host."},
        ...httpErrors],
    },
  };
}
