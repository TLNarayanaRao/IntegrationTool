import { activityIconUrl } from "./activityIconUrl";

type ActivityIconDefinition = { type: string; operation?: string; asset: string; variant?: string };
type CatalogActivity = { type: string; operation?: string; variant?: string; config?: { operation?: string; variant?: string } };
type ActivityLabelDefinition = ActivityIconDefinition & { label: string };
const operationAliases: Record<string, string> = { "kafka.publish": "send", "ems.queue_sender": "send", "ems.topic_publisher": "publish" };

function activityDefinitions<T extends ActivityIconDefinition>(activity: CatalogActivity, catalog: ReadonlyMap<string, readonly T[]>) {
  const type = ["transform", "ai_transform"].includes(activity.type) ? "mapper" : activity.type;
  const operation = activity.operation || activity.config?.operation;
  const alias = operationAliases[`${type}.${operation}`];
  // A variant (e.g. JBoss MQ on the JMS engine) has its own label and icon.
  const variant = activity.config?.variant ?? activity.variant ?? "";
  const definitions = (catalog.get(type) ?? []).filter(item => (item.variant ?? "") === variant);
  const matching = definitions.find(item => item.operation === operation) ||
    (alias ? definitions.find(item => item.operation === alias) : undefined);
  return { type, operation, matching, definitions };
}

export function activityIconAsset(activity: CatalogActivity, catalog: ReadonlyMap<string, readonly ActivityIconDefinition[]>): string {
  const { matching, definitions } = activityDefinitions(activity, catalog);
  return (matching || definitions[0])?.asset || "activity.svg";
}

export function builtInActivityLabel(activity: CatalogActivity, catalog: ReadonlyMap<string, readonly ActivityLabelDefinition[]>): string {
  const { type, operation, matching, definitions } = activityDefinitions(activity, catalog);
  const label = matching?.label || ((!operation || definitions.length === 1) ? definitions[0]?.label : undefined);
  const name = type === "basic" && operation ? operation : [type, operation].filter(Boolean).join(" ");
  return label || name.replace(/[_-]+/g, " ").replace(/\b[a-z]/g, letter => letter.toUpperCase()) || "Activity";
}

const connectionIcons: Record<string, string> = {
  http: "http.png", http_client: "http-request.svg", http_server: "http-listener.svg",
  ftp: "ftp.png", sftp: "sftp.png", ems: "ems-queue-receiver.svg",
  trading_partner: "trading-partner.svg",
  smtp: "email-send.svg", imap: "email-receive.svg", ldap: "ldap.svg",
  jms: "jms-connection.svg", jdbc: "JDBC-Query.png", snowflake: "snowflake.svg",
};
const vendorIcons: Record<string, string> = {
  kafka: "apache-kafka.svg", pubsub: "gcp-pubsub.png", amqp: "rabbitmq.svg",
  sap: "sap.svg", sap_tid: "sap.svg",
};

// Shared by the connection menu, editor and Project Explorer. Bundled SVGs
// use content-based URLs, so an older public copy cannot mask a new drawing.
export function connectionIconUrl(type: string, role?: string): string | undefined {
  const key = type === "http" && (role === "client" || role === "server") ? `http_${role}` : type;
  if (vendorIcons[key]) return `/vendor-logos/${vendorIcons[key]}`;
  return connectionIcons[key] ? activityIconUrl(connectionIcons[key]) : undefined;
}
