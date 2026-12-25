/**
 * Editor contracts for message stores (store and forward), Find Changes,
 * golden records and the MCP server (backend/app/integration_stores.py,
 * mcp_server.py). Kept outside ActivityEditor.tsx like integrationToolkit.ts;
 * the help generator extracts this pure function.
 */
type StoreField = { key: string; label: string; type?: any; help?: string; [extra: string]: any };
type StoreDataField = { key: string; label: string; type: string; required?: boolean; help?: string };
type StoreContract = { configuration: StoreField[]; input: StoreDataField[]; output: StoreDataField[]; errors: { type: string; description: string }[] };

export function messageStoreContracts(
  f: (key: string, label: string, type?: any, help?: string) => StoreField,
  d: (key: string, label: string, type?: string, required?: boolean, help?: string) => StoreDataField,
): Record<string, StoreContract> {
  const storeName = {...f("storeName", "Message store", "text", "Name of the store, such as orders-out. It is created on first use and belongs to this application and environment on this runtime host."), required: true};
  const profile = {...f("changeProfile", "Change profile", "text", "Name under which the last confirmed records are kept, such as customers-from-crm. Use one name per source query."), required: true};
  const domain = {...f("goldenDomain", "Golden record type", "text", "Kind of entity that is matched, such as customer or product. Each type has its own records, rules and quarantine."), required: true};
  const unavailable = {type: "STORE_UNAVAILABLE", description: "The store file on the runtime host cannot be opened, read or written. Check the MINA_DATA_DIR folder and its free space."};
  const configuration = {type: "STORE_CONFIGURATION", description: "A setting is missing or out of range, or the content is not valid JSON or is over 4 MiB."};
  const changes = {type: "CHANGE_CONFIGURATION", description: "The change profile, a compared field or a setting is invalid, two records have the same key, or there are more than 200,000 records."};
  const golden = {type: "GOLDEN_CONFIGURATION", description: "The record type, source, record ID or match rules are missing or invalid, or the record is not an object of at most 256 KiB."};
  const active = d("active", "Store active", "boolean", false, "False while the store is paused after a failed last attempt or by an operator.");
  const waiting = d("waiting", "Messages waiting", "integer", false, "Messages in the store, including those being delivered now.");
  const name = d("storeName", "Message store", "string", false, "Store that holds the message.");
  return {
    store_message: {
      configuration: [storeName,
        f("uniqueKey", "Store each key once", "boolean", "When enabled, a message whose key is still waiting is not stored again; duplicate is then true."),
        f("maxMessages", "Maximum messages", "number", "The store refuses more messages than this with STORE_FULL. From 1 to 1000000; defaults to 10000.")],
      input: [d("payload", "Message", "any", false, "JSON value to deliver later, up to 4 MiB. Exact decimals are kept. Defaults to the previous activity output."),
        d("messageKey", "Message key", "string", false, "Business key such as the order number. Operators see it in the Control Plane."),
        d("headers", "Headers", "object", false, "Optional values to keep with the message, such as the target path or a correlation ID.")],
      output: [d("stored", "Stored", "boolean", false, "True when the message was added to the store."), d("duplicate", "Already waiting", "boolean", false, "True when the key was already waiting and Store each key once is enabled."),
        d("messageId", "Message ID", "string", false, "Identifier of the stored (or already waiting) message."), d("messageKey", "Message key", "string", false, "The business key that was stored."), name, waiting],
      errors: [{type: "STORE_FULL", description: "The store already holds Maximum messages. Nothing was stored."}, configuration, unavailable],
    },
    take_message: {
      configuration: [storeName,
        f("maxAttempts", "Delivery attempts", "number", "How often a message is tried before the last-attempt action applies. From 1 to 1000; defaults to 4."),
        {...f("failAction", "After the last attempt", "select", "deactivate pauses the store and keeps the message, so nothing overtakes it until an operator resumes the store. drop deletes the message. move puts it in the fail store."), options: ["deactivate", "drop", "move"]},
        {...f("failStore", "Fail store", "text", "Store that receives messages whose attempts are used up. Operators can redeliver them from the Control Plane."), required: true, when: (config: any) => config.failAction === "move"},
        f("leaseSeconds", "Delivery time limit (seconds)", "number", "Settle Message must follow within this time. Otherwise the attempt counts as failed and another job can take the message. Defaults to 300."),
        f("keepOrder", "Keep order", "boolean", "Enabled by default: the next message waits until the first one is delivered, moved or dropped. Clear it to deliver several messages at the same time.")],
      input: [],
      output: [d("found", "Message found", "boolean", false, "False when the store is empty or paused, or the next message waits for a retry. Branch on it."),
        d("payload", "Message", "any", false, "The stored message content."), d("headers", "Headers", "object", false, "Values that were stored with the message."),
        d("messageId", "Message ID", "string", false, "Map it to Settle Message."), d("claimToken", "Claim token", "string", false, "Proves that this job holds the message. Map it to Settle Message."),
        d("messageKey", "Message key", "string", false, "Business key that was stored with the message."),
        d("attempt", "Attempt", "integer", false, "Number of this delivery attempt, starting at 1."), d("maxAttempts", "Delivery attempts", "integer", false, "The configured number of attempts."),
        d("lastAttempt", "Last attempt", "boolean", false, "True when the last-attempt action applies if this delivery fails."), name, active, waiting],
      errors: [configuration, unavailable],
    },
    settle_message: {
      configuration: [storeName,
        {...f("outcome", "Delivery outcome", "select", "delivered removes the message. failed keeps it for the next attempt, or applies the last-attempt action of Take Message."), options: ["delivered", "failed"]},
        {...f("retrySeconds", "Wait before retry (seconds)", "number", "Time before the message can be taken again after a failed delivery, up to 7 days. Defaults to 30."), when: (config: any) => config.outcome === "failed"}],
      input: [d("messageId", "Message ID", "string", true, "The messageId that Take Message returned."), d("claimToken", "Claim token", "string", true, "The claimToken that Take Message returned."),
        d("error", "Error text", "string", false, "Why the delivery failed. Operators see it with the message.")],
      output: [d("status", "Result", "string", false, "delivered, retry, moved, dropped or deactivated."), d("messageId", "Message ID", "string", false, "The settled message."),
        d("attempts", "Attempts made", "integer", false, "Deliveries tried so far."), d("nextAttemptAt", "Next attempt", "dateTime", false, "Earliest time of the next attempt when the result is retry."), name, active, waiting],
      errors: [{type: "STORE_CLAIM_LOST", description: "The delivery time limit passed or the message was already settled, so another job may be delivering it."}, configuration, unavailable],
    },
    find_changes: {
      configuration: [profile,
        f("recordKey", "Record key", "text", "Field that identifies a record, such as id or customer.number. Values must be unique. Defaults to id."),
        f("compareFields", "Compared fields", "text", "Optional comma-separated fields such as status, address.city. Only these decide whether a record changed. Blank compares the whole record."),
        {...f("confirmMode", "Keep the new records", "select", "confirm waits for Confirm Changes at the end of the flow, so a failed run reports the same changes again. immediate keeps them at once."), options: ["confirm", "immediate"]},
        f("reportDeletes", "Report missing records as deleted", "boolean", "Enabled by default. Clear it when the input holds only part of the records, such as today's extract.")],
      input: [d("records", "Records", "array", true, "All current records as objects, up to 200,000.")],
      output: [d("added", "Added records", "array", false, "Records whose key was not in the last confirmed run."), d("updated", "Updated records", "array", false, "Changed records as before and after pairs."),
        d("deleted", "Deleted records", "array", false, "Earlier records whose key is missing now."), d("hasChanges", "Has changes", "boolean", false, "True when anything was added, updated or deleted."),
        d("addedCount", "Added count", "integer", false, "Number of added records."), d("updatedCount", "Updated count", "integer", false, "Number of updated records."),
        d("deletedCount", "Deleted count", "integer", false, "Number of deleted records."), d("unchangedCount", "Unchanged count", "integer", false, "Number of records without a change."),
        d("firstRun", "First run", "boolean", false, "True while no run was confirmed; every record is then reported as added."),
        d("changeToken", "Change token", "string", false, "Map it to Confirm Changes after the changes were delivered.")],
      errors: [{type: "InvalidInputException", description: "Records is not a list of objects, or a record has no key."}, changes, unavailable],
    },
    confirm_changes: {
      configuration: [profile],
      input: [d("changeToken", "Change token", "string", true, "The changeToken that Find Changes returned in this run.")],
      output: [d("confirmed", "Confirmed", "boolean", false, "True when the records are now the basis of the next comparison."), d("changeProfile", "Change profile", "string", false, "The profile that was updated."),
        d("recordsChanged", "Records changed", "integer", false, "Added, updated and deleted records that were kept."), d("confirmedAt", "Confirmed at", "dateTime", false, "Time of the confirmation in UTC.")],
      errors: [{type: "CHANGE_TOKEN_STALE", description: "The changes were already confirmed, or a later Find Changes with this profile replaced them."}, changes, unavailable],
    },
    golden_match: {
      configuration: [domain,
        {...f("matchRules", "Match rules", "textarea", "One rule per line, tried in order. A rule is one field, such as email, or several that must all match, such as lastName, birthDate. Capitals and extra spaces are ignored. The first rule that finds a golden record wins."), required: true},
        {...f("whenNew", "When nothing matches", "select", "create makes a new golden record. approve puts the record in quarantine until a person approves it in the Control Plane."), options: ["create", "approve"]},
        {...f("updateMode", "Update the golden record", "select", "latest takes every filled field of the incoming record. fill only completes fields that are still empty."), options: ["latest", "fill"]}],
      input: [d("source", "Source system", "string", true, "Name of the system the record comes from, such as CRM."), d("sourceId", "Source record ID", "string", true, "The record's ID in that system."),
        d("record", "Source record", "object", true, "Fields of the record, with the same names for every source system.")],
      output: [d("status", "Result", "string", false, "created, linked, updated, unchanged or quarantined."), d("goldenId", "Golden ID", "string", false, "Identifier shared by all source records of this entity; empty when quarantined."),
        d("record", "Golden record", "object", false, "The golden record after this update."), d("version", "Version", "integer", false, "Increases with every change of the golden record."),
        d("matchedRule", "Matched rule", "string", false, "Rule that found the golden record for a newly linked record."),
        d("reason", "Quarantine reason", "string", false, "AMBIGUOUS, NEEDS_APPROVAL or POTENTIAL_DUPLICATE when quarantined."),
        d("candidates", "Possible golden IDs", "array", false, "Golden records that a person has to choose from."), d("quarantineId", "Quarantine ID", "string", false, "Identifier of the waiting record in the Control Plane.")],
      errors: [golden, unavailable],
    },
    golden_get: {
      configuration: [domain],
      input: [d("goldenId", "Golden ID", "string", false, "Identifier of the golden record. Leave unmapped to look it up by source record."),
        d("source", "Source system", "string", false, "System name, together with Source record ID."), d("sourceId", "Source record ID", "string", false, "The record's ID in that system.")],
      output: [d("found", "Found", "boolean", false, "True when the golden record exists."), d("goldenId", "Golden ID", "string", false, "Identifier of the golden record."),
        d("record", "Golden record", "object", false, "Current fields of the golden record."), d("version", "Version", "integer", false, "Number of times the record was written."),
        d("sources", "Source records", "array", false, "Linked records, each with source and sourceId. Use it to translate an ID from one system to another.")],
      errors: [golden, unavailable],
    },
    mcp_server: {
      configuration: [{...f("mcpTools", "Tools", "textarea", "One Sub Task per line: Sub Task | tool name | description. Example: Orders/Find-Order | find_order | Finds an order by number. Tool name and description are optional, but AI agents choose tools by them. Only listed Sub Tasks can be called. The Sub Task's Start schema is the tool's input schema."), required: true},
        f("serverName", "Server name", "text", "Name shown to the AI agent. Defaults to the project name."),
        f("serverVersion", "Server version", "text", "Version shown to the AI agent. Defaults to 1.0.0."),
        f("instructions", "Instructions for the agent", "textarea", "Optional text that tells the AI agent when and how to use these tools."),
        f("allowedOrigins", "Allowed browser origins", "text", "Space or comma-separated origins such as https://agent.example.com. Requests from any other web page are refused; clients that send no Origin header are not affected."),
        f("includeErrorDetails", "Tell the agent why a tool failed", "boolean", "Off by default: the agent only learns that the tool failed. Turn it on when fault messages hold nothing confidential.")],
      input: [d("request", "HTTP Listener output", "object", false, "Output of the HTTP Listener that receives POST /mcp. Its method, headers and body are used. Defaults to the previous activity output.")],
      output: [d("statusCode", "HTTP status", "integer", false, "Map it to HTTP Response."), d("contentType", "Content type", "string", false, "Always application/json. Map it to HTTP Response."),
        d("body", "Response body", "any", false, "JSON-RPC answer. Map it to HTTP Response; empty for notifications."), d("method", "MCP method", "string", false, "For example initialize, tools/list or tools/call."),
        d("toolName", "Tool name", "string", false, "Tool that was called, for logging and tracked fields."), d("isError", "Failed", "boolean", false, "True when the request or the tool failed.")],
      errors: [{type: "MCP_CONFIGURATION", description: "No tool is listed, a listed Sub Task does not exist, or two tools have the same name."}],
    },
  };
}
