// The settings a new activity starts with, from the palette, quick add or the Starter Task dialog.
import { preferredJmsConnection } from "./jbossMq";
import { securityActivityDefaults } from "./securityActivities";

type Definition = { type: string; operation?: string; variant?: string };
type Connection = { id: string; type: string; config?: any };

export function defaultActivityConfig(d: Definition, { resources, callTarget, advanced }: {
  resources: any[] & Connection[]; callTarget: string; advanced: object;
}) {
    const config: any = { operation: d.operation, advanced };
    if (d.type === "timer")
      Object.assign(config, {
        scheduleMode: "dateTime",
        scheduledDateTime: "",
        cronExpression: "0 * * * *",
        timezone: "local",
        repeatEnabled: false,
        interval: 1,
        unit: "minutes",
        runOnceOnLocalStart: true,
      });
    if (d.type === "call_task")
      Object.assign(config, {
        taskId: callTarget,
        spawn: false,
        inputMappings: {},
      });
    if (["ems", "jms", "kafka", "pubsub"].includes(d.type))
      Object.assign(config, {
        resourceId: resources.find((r) => r.type === d.type)?.id || "",
        topic: "",
        queue: "",
        subscription: "",
        message: "${last}",
        attributes: {},
        groupId: "mina",
        maxMessages: 1,
      });
    if (d.type === "ems") Object.assign(config, { messagingStyle: d.operation?.includes("topic") ? "Topic" : "Queue", messageType: "Text", acknowledgeMode: ["queue_receiver", "topic_subscriber"].includes(d.operation || "") ? "Auto" : undefined, deliveryMode: "Persistent", priority: 4, expiration: 0, queue: d.operation === "queue_receiver" ? "${properties.connections.ems.destination}" : undefined, topic: d.operation === "topic_subscriber" ? "${properties.connections.ems.destination}" : undefined, maxSessions: "${properties.connections.ems.sessionCount}", receiveTimeout: "${properties.connections.ems.receiveTimeoutMs}", dynamicProperties: "{}" });
    if (d.type === "jms") config.resourceId = preferredJmsConnection(resources, d.variant === "jboss")?.id || "";
    if (d.variant) config.variant = d.variant;
    if (d.type === "jms") Object.assign(config, { messagingStyle: "Queue", messageType: "Text", acknowledgeMode: ["get_queue_message", "receive_message", "wait_request"].includes(d.operation || "") ? "Auto" : undefined, deliveryMode: "Persistent", priority: 4, expiration: 0, maxSessions: 1, receiveTimeout: 30000, requestTimeout: 30000, dynamicProperties: "{}" });
    if (d.type === "kafka") Object.assign(config, { acknowledgeMode: d.operation === "receive" || d.operation === "get" ? "Auto" : undefined, keySerializer: "String", valueSerializer: "String", keyDeserializer: "String", valueDeserializer: "String", waitForDelivery: false, acks: "all", compressionType: "none", retries: 3, bufferMemory: 33554432, batchSize: 16384, lingerMs: 0, maxRequestSize: 1048576, enableIdempotence: false, enableAutoCommit: d.operation !== "receive", autoOffsetReset: "earliest", fetchMinBytes: 1, maxPollRecords: 1, sessionTimeoutMs: 45000, heartbeatIntervalMs: 3000, additionalProperties: "{}" });
    if (d.type === "pubsub") Object.assign(config, { acknowledgeMode: d.operation === "subscribe" ? "Auto" : undefined, receiveTimeout: 10, publishTimeout: 60, waitForDelivery: false, batchMaxMessages: 100, batchMaxBytes: 1048576, attributes: {}, data: "${last}" });
    if (d.type === "sap")
      Object.assign(config, {
        resourceId: resources.find((r) => r.type === "sap")?.id || "",
        invocationProtocol: "Request/Reply",
        idocInputMode: d.operation === "idoc_reader" ? "qRFC" : "tRFC",
        inputFormat: "XML",
        payload: "${last}",
        idocOutputMode: "XML",
        ...(["post_idoc", "idoc_renderer", "idoc_reader"].includes(d.operation || "") ? { longValuePolicy: "Cut and warn" } : {}),
        messagingSource: "NoMessaging",
        idocType: resources.find((r) => r.type === "sap")?.config?.selectedIdoc?.idocType || "",
        // The parser takes its structure from an XSD or the task's IDoc Listener, not from a connection.
        ...(d.operation === "idoc_parser" ? { resourceId: undefined, idocType: "" } : {}),
      });
    if (d.type === "jdbc")
      Object.assign(config, {
        resourceId: resources.find((r) => r.type === "jdbc")?.id || "",
        sql: "",
        parameters: {},
      });
    if (d.type === "snowflake")
      Object.assign(config, {
        resourceId: resources.find((r) => r.type === "snowflake")?.id || "",
        entity: "", tableName: "", timeout: d.operation === "query" || d.operation === "delete" ? 100 : 0,
        maximumRows: 100, batchSize: 100, createTableFromXsd: false,
        valueColumns: "", parameterColumns: "", allowAllRows: false, preparedParameters: "",
        overrideDatabaseName: "", overrideSchemaName: "", interpretEmptyStringAsNull: false,
        merge: false, mergeOnColumns: "", faultOnBatchFailure: false, createTableIfNoneExists: false,
        stageType: "UserStage", namedStage: "", fileFormat: "DelimitedFiles", validationMode: false,
        purgeStageFiles: false, keepStageFiles: false, compressData: true, onError: "ABORT_STATEMENT",
        skipFileErrorCount: 1, skipFileErrorPercentage: 1,
      });
    if (d.type === "amqp")
      Object.assign(config, {
        resourceId: resources.find((r) => r.type === "amqp")?.id || "",
        queueName: "", entityType: "Queue", entityName: "", subscriptionName: "",
        destinationType: "Queue", exchangeType: "direct", exchangeName: "", routingKey: "",
        ...(d.operation === "send" ? { declareQueue: true, queueDurable: "" } : {}),
        messageType: "TextMessage", acknowledgeMode: d.operation === "receive" ? "Auto" : "Auto",
        deliveryMode: "Persistent", expiration: 0, priority: 4, getMessageID: true,
        maxMessages: 1, receiverMode: "PeekLock", durableSubscription: false, sharedSubscription: false,
        useRetry: false, totalTimeoutSeconds: 12, maxAttempts: 10, backoffTimeMsec: 1000,
      });
    if (d.type === "excel" && d.operation === "write") Object.assign(config, { outputMode: "base64", filePath: "", overwrite: false, sheetName: "Sheet1", columns: "", includeHeader: true, flattenNested: true, typedDates: true });
    else if (d.type === "excel") Object.assign(config, { filePath: "", sheetName: "", headerRow: 1, startRow: 2, maximumRows: 0, dataOnly: true, nestedHeaders: true, skipBlankRows: true });
    // Email, GraphQL and LDAP defaults; the shared connection is preselected when one exists.
    const connectivityResource = ({ email_send: "smtp", email_receive: "imap", ldap_search: "ldap", ldap_modify: "ldap" } as Record<string, string>)[d.type === "basic" ? d.operation || "" : ""];
    if (connectivityResource) config.resourceId = resources.find((r) => r.type === connectivityResource)?.id || "";
    if (d.type === "basic") Object.assign(config, ({
      email_receive: { mailbox: "INBOX", unseenOnly: true, maxMessages: 10, postAction: "mark_seen", includeAttachmentContent: true },
      email_parse: { includeAttachmentContent: true },
      graphql_invoke: { query: "", allowPartialData: false },
      ldap_search: { filter: "(objectClass=*)", scope: "subtree", attributes: "", sizeLimit: 1000, pageSize: 0 },
      ldap_modify: { changeType: "modify" },
    } as Record<string, object>)[d.operation || ""] || {});
    if (d.type === "basic" && d.operation === "external_command") Object.assign(config, { command: "", provideCommandOutput: true, removeParameterQuotes: false, outputFile: "", outputLineSplitting: "None", splitToken: "", workingDirectory: "", environment: "", timeoutSeconds: 300, encoding: "utf-8" });
    if (d.type === "basic") Object.assign(config, ({
      cache_get: { cacheNamespace: "default", cacheStore: "memory" },
      cache_put: { cacheNamespace: "default", cacheStore: "memory", ttlSeconds: 300, onlyIfAbsent: false },
      cache_delete: { cacheNamespace: "default", cacheStore: "memory" },
      rate_limit: { rateLimitKey: "default", ratePerSecond: 10, burst: 10, cost: 1, rateLimitMode: "wait", maxWaitSeconds: 30, rateLimitStore: "memory" },
      claim_check_store: { claimStore: "directory", ttlSeconds: 86400 },
      claim_check_retrieve: { claimStore: "", deleteOnRetrieve: false },
      claim_check_delete: { claimStore: "" },
      resequence: { namespace: "default", action: "submit", firstSequence: 1, maxBuffered: 1000, gapTimeoutSeconds: 300 },
      schedule_window: { timezone: "UTC", windows: "Mon-Fri 08:00-18:00", holidays: "", outsideAction: "route" },
      signal_wait: { timeoutSeconds: 60 },
      store_message: { storeName: "", uniqueKey: false, maxMessages: 10000 },
      take_message: { storeName: "", maxAttempts: 4, failAction: "deactivate", leaseSeconds: 300, keepOrder: true },
      settle_message: { storeName: "", outcome: "delivered", retrySeconds: 30 },
      find_changes: { changeProfile: "", recordKey: "id", confirmMode: "confirm", reportDeletes: true },
      confirm_changes: { changeProfile: "" },
      golden_match: { goldenDomain: "", matchRules: "", whenNew: "create", updateMode: "latest" },
      golden_get: { goldenDomain: "" },
      mcp_server: { mcpTools: "", serverVersion: "1.0.0", includeErrorDetails: false },
      signal_notify: { retainSeconds: 300, broadcast: false },
      hl7_parse: { hl7DecodeValues: true },
      hl7_render: { hl7Terminator: "CR", hl7EscapeValues: true },
      hl7_ack: { ackCode: "AA" },
      mllp_receive: { host: "", port: 2575, acknowledgeMode: "After job succeeds", messageTypes: "", tls: false, maxConcurrentMessages: 1, maxConnections: 100, timeoutSeconds: 30 },
    mllp_reply: { ackCode: "AA" },
    mllp_send: { host: "", port: 2575, tls: false, tlsVerify: true, timeoutSeconds: 30, waitForAck: true },
      mqtt_publish: { host: "", port: 1883, tls: false, tlsVerify: true, topic: "", qos: 1, retain: false, timeoutSeconds: 30 },
      mqtt_receive: { host: "", port: 1883, tls: false, tlsVerify: true, topicFilter: "", qos: 1, maxMessages: 1, waitSeconds: 10, parseJson: true, encoding: "utf-8", cleanSession: true, acknowledgeMode: "Auto" },
      yaml_parse: { yamlMultiDocument: false },
      protobuf_parse: { descriptorSetFile: "", messageType: "", protobufProtoFieldNames: true, protobufIncludeDefaults: false, protobufEnumsAsNumbers: false },
      protobuf_render: { descriptorSetFile: "", messageType: "", protobufIgnoreUnknownFields: false },
      grpc_invoke: { descriptorSetFile: "", grpcTarget: "", grpcMethod: "", grpcUseTls: true, timeoutSeconds: 30, grpcMaxMessages: 1000, protobufProtoFieldNames: true },
      copybook_parse: { copybook: "", copybookEncoding: "cp037", copybookRecordFormat: "fixed", copybookTrimText: true, copybookDecimals: "text", copybookStrictNumbers: true, copybookIncludeRedefines: true },
      copybook_render: { copybook: "", copybookEncoding: "cp037", copybookRecordFormat: "fixed" },
      copybook_layout: { copybook: "" },
      yaml_render: { yamlIndent: 2, yamlSortKeys: false, yamlExplicitStart: false, yamlMultiDocument: false },
      render_template: { template: "", escapeMode: "none", outputFormat: "text", missingValues: "fail" },
      json_patch: { patchMode: "apply" },
      query_records: { filter: "", matchMode: "all", sortBy: "", limit: 0 },
      odata_query: { url: "", entitySet: "", odataVersion: "4.0", followNextLinks: true, maxPages: 10, maxRecords: 10000, includeCount: false },
    } as Record<string, object>)[d.operation || ""] || {});
    if (["mapper", "transform", "ai_transform"].includes(d.type))
      Object.assign(config, {
        language: "JSONPath / functions",
        sourceSchema: {},
        targetSchema: {},
        mappings: [],
        threshold: 70,
      });
    if (d.type === "script_transform")
      Object.assign(config, {
        script: "%mina 2.0\noutput application/json\n---\npayload",
        inputMimeType: "application/json",
        outputMimeType: "application/json",
        outputTarget: "payload",
        outputVariable: "transformResult",
        variables: {},
        sampleInput: "{}",
      });
    if (d.type === "log") Object.assign(config, { level: "INFO", message: "", includePayload: true, inputMappings: { payload: "${last}" } });
    if (d.type === "confirm") Object.assign(config, { ackId: "${last.ackId}", failIfMissing: true });
    // Match the runtime defaults so the checkboxes show what will actually run.
    if (d.type === "catch") Object.assign(config, { catchAll: true });
    if (d.type === "basic" && d.operation === "checkpoint") Object.assign(config, { includeProcessState: true });
    if (d.type === "basic" && d.operation) Object.assign(config, securityActivityDefaults(d.operation));
    if (d.type === "file") Object.assign(config, {
      path: "", pattern: "*", encoding: "UTF-8", readAs: "Text", writeAs: "Text",
      includeTimestamp: true, excludeFileContent: false, append: false, overwrite: false,
      createDirectories: true, addLineSeparator: false, compression: "None", recursive: false,
      ignoreMissing: false, preserveAttributes: true, listType: "Files and Directories",
      sortBy: "Name", sortOrder: "Ascending", eventType: "Created", pollInterval: 5,
      includeExisting: false, postAction: "None", moveTo: "", lineEndings: "Platform",
      // New pollers leave a file alone while another program is still writing it.
      ...(d.operation === "poll" ? { stableSeconds: 2, redeliverFailedFiles: true } : {}),
      ...(d.operation === "wait" ? { waitFor: "Exists", timeoutSeconds: 60, pollInterval: 1, stableSeconds: 2, failOnTimeout: true } : {}),
    });
    if (d.type === "flat" && d.operation === "parse") config.inputSource = "String";
    if (d.type === "xml" && d.operation === "render") config.prettyPrint = true;
    if (d.type === "json") Object.assign(config, { schemaType: "XSD", jsonStyle: "None" });
    if (d.type === "http" || (d.type === "rest" && d.operation === "invoke"))
      Object.assign(config, {
        requestModel: "tree", responseMode: "envelope",
        inputMappings: { "RestInputRequest.Config.Method": '"GET"' },
      });
    return config;
}
