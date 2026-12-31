type Starter = {type: string; operation?: string; label: string};
type Config = Record<string, unknown>;
type Activity = {id: string; name: string; type: string; config: Config; position: {x: number; y: number}};
type Task = {id: string; kind: string; activities: Activity[]; transitions: {id: string; source: string; target: string; type?: string}[]; input_schema?: unknown};
type Sample = {tasks: Task[]; resources: {id: string; type: string; name: string; config: Config; package_path?: string}[];
  properties: Record<string, {key: string; value: unknown; data_type?: string}[]>; active_task_id?: string; process?: unknown; packaging?: Config};

const reference = (id: string, field = "") => `\${activities.${id}.output${field ? `.${field}` : ""}}`;
const brokerTypes = new Set(["ems", "jms", "kafka", "pubsub", "amqp"]);
const webTypes = new Set(["http_listener", "rest", "soap"]);
const templateId = "router-main-template";
export const routerTemplateFile = `/samples/${templateId}.json`;

export function isRouterSample(sample: {id: string; file: string}) {
  return sample.id === templateId || sample.file.split(/[?#]/, 1)[0] === routerTemplateFile;
}

export function configureRouterSample<T extends Sample>(sample: T, starter: Starter, connectionDefaults: (type: string) => Config): T {
  const project = structuredClone(sample);
  const router = project.tasks.find(task => task.id === "router");
  const start = router?.activities.find(activity => activity.type === "start");
  const parse = router?.activities.find(activity => activity.id === "Parse-Request");
  const call = router?.activities.find(activity => activity.id === "Call-Main");
  const confirm = router?.activities.find(activity => activity.type === "confirm");
  const end = router?.activities.find(activity => activity.type === "end");
  if (!router || !start || !parse || !call || !confirm || !end) throw new Error("The installed Router sample is missing its workflow steps.");

  const {type, operation, label} = starter;
  const web = webTypes.has(type);
  const broker = brokerTypes.has(type);
  const config: Config = {operation};
  const connectionType = web ? "http" : broker || type === "sap" ? type : undefined;
  if (connectionType) {
    const id = "router-source";
    const defaults = connectionDefaults(connectionType);
    project.resources.push({id, type: connectionType, name: `Router-${connectionType.toUpperCase()}-Connection`,
      package_path: "Template", config: {...defaults, ...(web ? {connectorMode: "server", host: "127.0.0.1", port: 8791} : {})}});
    config.resourceId = id;
  }

  if (web) Object.assign(config, {path: "/router", methods: "POST", ...(type === "soap" ? {} : {
    requestContentTypes: ["application/json"], responseContentTypes: ["application/json"],
  })});
  if (broker) Object.assign(config, {acknowledgeMode: "Client", confirmOnSuccess: true, maxMessages: 1});
  if (type === "kafka") Object.assign(config, {enableAutoCommit: false, maxPollRecords: 1, topic: "", groupId: "mina-router"});
  if (type === "pubsub") config.subscription = "";
  if (type === "amqp") Object.assign(config, {queueName: "", messageType: "TextMessage"});
  if (type === "ems" || type === "jms") config[operation === "topic_subscriber" ? "topic" : "queue"] = "";
  if (type === "timer") Object.assign(config, {scheduleMode: "dateTime", scheduledDateTime: "", runOnceOnLocalStart: true, repeatEnabled: false});
  if (type === "file") Object.assign(config, {path: "", pattern: "*", eventType: "Created", pollInterval: 5});
  if (type === "sap" && operation === "idoc_listener") Object.assign(config, {messagingSource: "NoMessaging", idocOutputMode: "XML"});
  if (operation === "mllp_receive") Object.assign(config, {host: "127.0.0.1", port: 2575, acknowledgeMode: "After job succeeds"});
  if (type === "sap" && operation === "rfc_bapi_listener") config.invocationProtocol = "Request/Reply";
  if (operation === "sqs_receive" || operation === "s3_event" || operation === "cdc_receive") {
    const [field, property] = operation === "cdc_receive" ? ["channel", "router.cdcChannel"] : ["queueUrl", "router.queueUrl"];
    config[field] = `\${properties.${property}}`;
    for (const profile of Object.values(project.properties)) {
      if (!profile.some(item => item.key === property)) profile.push({key: property, value: "", data_type: "string"});
    }
  }

  const starterId = label.trim().replace(/[^\w-]+/g, "-").replace(/-+$/, "");
  const entry = {...start, id: starterId, name: starterId, type, config};
  const field = type === "kafka" ? "messages.0.data" : type === "pubsub" ? "Data" : type === "sap" && operation === "idoc_listener" ? "SAPIDoc"
    : web || broker || operation === "sqs_receive" || operation === "s3_event" ? "body" : "";
  const xml = type === "soap", hl7 = operation === "mllp_receive";
  const parser = hl7 ? {...parse, type: "basic", config: {operation: "hl7_parse", hl7DecodeValues: true, inputMappings: {hl7Message: reference(entry.id, "message")}}}
    : {...parse, type: xml ? "xml" : "json", config: {operation: "parse", ...(xml ? {} : {
    schemaType: "Native JSON", unwrapDocumentEnvelope: false,
  }), inputMappings: {[xml ? "xmlString" : "jsonString"]: reference(entry.id, field)}}};
  const request = reference(parser.id);
  call.config = {...call.config, inputMappings: {"payload.request": request, "payload.payload": request,
    "payload.transactionId": `coalesce(${reference(entry.id, "transactionId")}, ${reference(parser.id, "transactionId")}, uuid())`,
    "payload.filterOut": `coalesce(${reference(parser.id, "filterOut")}, false)`,
    "payload.validationPassed": `coalesce(${reference(parser.id, "validationPassed")}, true)`,
  }};
  if (broker) confirm.config = {operation: "acknowledge", failIfMissing: true, inputMappings: {ackId: reference(entry.id, "ackId")}};

  const middle: Activity[] = broker ? [confirm] : [];
  if (operation === "sqs_receive" || operation === "s3_event" || operation === "cdc_receive") {
    const cdc = operation === "cdc_receive";
    const settings = cdc ? {channel: config.channel} : {queueUrl: config.queueUrl};
    middle.push({...confirm, id: "Acknowledge-Event", name: "Acknowledge-Event", type: "basic", config: {...settings,
      operation: cdc ? "cdc_ack" : "sqs_ack",
      inputMappings: cdc ? {changeId: reference(entry.id, "changeId"), leaseToken: reference(entry.id, "leaseToken")}
        : {receiptHandle: reference(entry.id, "receiptHandle")},
    }});
  }
  if (type === "sap" && operation === "rfc_bapi_listener") {
    middle.push({...confirm, id: "Reply-from-RFC-BAPI", name: "Reply-from-RFC-BAPI", type: "sap", config: {
      operation: "reply_rfc_bapi", resourceId: config.resourceId, inputMappings: {payload: reference(call.id)},
    }});
  }
  if (web) {
    const responseBody = xml ? `concat('<soap:Envelope xmlns:soap="http://schemas.xmlsoap.org/soap/envelope/"><soap:Body><RouterResponse><status>', ${reference(call.id, "status")}, '</status></RouterResponse></soap:Body></soap:Envelope>')` : reference(call.id);
    Object.assign(end, {id: "HTTP-Send-Response", name: "HTTP-Send-Response", type: "http_response", config: {
      operation: "response", statusCode: 200, contentType: xml ? "text/xml" : "application/json", inputMappings: {body: responseBody},
    }});
  }
  if (!middle.length) end.position = {...confirm.position};
  router.activities = [entry, parser, call, ...middle, end];
  router.transitions = router.activities.slice(1).map((target, index) => ({id: `${router.activities[index].id}-${target.id}`,
    source: router.activities[index].id, target: target.id, type: "success"}));
  router.kind = "starter";
  delete router.input_schema;
  project.active_task_id = router.id;
  project.packaging = {...project.packaging, starterTaskIds: [router.id]};
  project.process = router;
  return project;
}
