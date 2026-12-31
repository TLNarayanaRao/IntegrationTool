// Every address outside MINA that a project connects to, per environment: the
// list a firewall request or a go-live check needs. Pure functions over a
// project snapshot. Only scheme, host and port are reported: user names,
// passwords and paths in a URL are left out, and a password property is never
// read. An address that is only known while a task runs is reported as such.
import { csvText } from "./csvDownload";
import { studioEnvironmentEnabled } from "./studioObjectName";
import { propertyPath, propertyReference } from "./propertyNames";
import { projectReferences, type SearchLocation, type SearchProject } from "./projectSearch";

type Config = Record<string, unknown>;
type Property = { key: string; value: unknown; data_type?: string };
export type SystemProject = SearchProject & { properties: Record<string, Property[]> };
export type SystemAddress = { scheme: string; host: string; port: number | null };
/** ok: addresses found. missing: a property has no value. secret: comes from a
 * password property. runtime: calculated by the task. invalid: not an address. */
export type SystemCell = { state: "ok" | "missing" | "secret" | "runtime" | "invalid"; addresses: SystemAddress[]; detail: string };
export type SystemUse = { name: string; location: SearchLocation };
export type SystemRow = { key: string; name: string; kind: string; setting: string; location: SearchLocation; usedBy: SystemUse[];
  cells: Record<string, SystemCell>; warning: string };

const CONSTANT = "__mina_constant__:";
const URL_KEYS = new Set(["url", "baseUrl", "endpoint", "endpointUrl", "serverUrl", "brokerUrl", "wsdlUrl", "schemaRegistryUrl", "jndiProviderUrl",
  "oauthTokenUrl", "oauthIntrospectionUrl", "tokenUrl", "jwtJwksUrl", "jwksUrl", "ldapUrl", "policyRedisUrl", "proxyUrl", "partnerMdnUrl",
  "oktaTokenEndpoint", "oktaEndpointUrl"]);
const LIST_KEYS = new Set(["bootstrapServers", "hostPort"]);
const HOST_KEYS: Record<string, string> = { host: "port", proxyHost: "proxyPort", emulatorHost: "", applicationServerHost: "", messageServerHost: "",
  gatewayHost: "", serverHostname: "port" };
const LISTENERS = new Set(["http_listener", "rest", "soap", "start"]);
const SCHEME_PORTS: Record<string, number> = { http: 80, https: 443, ws: 80, wss: 443, ftp: 21, sftp: 22, ssh: 22, ldap: 389, ldaps: 636, amqp: 5672, amqps: 5671,
  mqtt: 1883, mqtts: 8883, redis: 6379, rediss: 6379, postgresql: 5432, postgres: 5432, mysql: 3306, mariadb: 3306, sqlserver: 1433, oracle: 1521,
  mongodb: 27017, kafka: 9092, snowflake: 443, databricks: 443, smtp: 25, imap: 993 };
const LOCAL = /^(localhost|127(?:\.\d+){3}|::1|0\.0\.0\.0|::)$/;
const isProduction = (environment: string) => !studioEnvironmentEnabled(environment);
const label = (key: string) => key.replace(/([a-z0-9])([A-Z])/g, "$1 $2").replace(/^./, letter => letter.toUpperCase());

function address(authority: string, scheme: string, fallback = ""): SystemAddress | null {
  const match = /^(?:\[([0-9a-fA-F:.]+)\]|([A-Za-z0-9_](?:[A-Za-z0-9._-]{0,252})))(?::(\d{1,5}))?$/.exec(authority.slice(authority.lastIndexOf("@") + 1).trim());
  if (!match) return null;
  const port = match[3] ? Number(match[3]) : SCHEME_PORTS[scheme] ?? SCHEME_PORTS[fallback] ?? null;
  return port !== null && (port < 1 || port > 65535) ? null : { scheme, host: (match[1] || match[2]).toLowerCase(), port };
}

/** Addresses in a URL, a JDBC URL, a broker failover list or a host:port list. */
export function parseAddresses(value: string, fallback = ""): SystemAddress[] {
  let text = value.trim();
  const failover = /^failover:\(?(.*?)\)?(?:\?[^)]*)?$/i.exec(text);
  if (failover) text = failover[1];
  if (/^jdbc:/i.test(text)) {
    text = text.slice(5);
    const oracle = /^oracle:\w+:@(?!\/\/)([^:/]+)(?::(\d+))?/i.exec(text);
    if (oracle) return [address(`${oracle[1]}:${oracle[2] || 1521}`, "oracle")].filter(item => item !== null);
    text = text.replace(/^oracle:\w+:@\/\//i, "oracle://").split(";")[0];
  }
  const urls = text.split(/,(?=\s*[A-Za-z][\w+.-]*:\/\/)/);
  return urls.flatMap(item => {
    const url = /^\s*([A-Za-z][\w+.-]*):\/\/([^/?#]*)/.exec(item);
    const scheme = url ? url[1].toLowerCase() : fallback;
    return (url ? url[2] : item).split(",").filter(part => part.trim()).map(part => address(part, scheme, fallback));
  }).filter(item => item !== null);
}

type Resolved = { text: string; state: "ok" | "missing" | "secret" | "runtime"; detail: string };

function resolve(raw: unknown, values: Map<string, Property>): Resolved {
  let state: Resolved["state"] = "ok", detail = "";
  const mark = (next: Resolved["state"], text: string) => { if (state === "ok") { state = next; detail = text; } };
  let text = String(raw ?? "").trim();
  const keys = new Set(values.keys());
  // A property may refer to another property; the bound keeps a circular one from looping.
  for (let depth = 0; depth < 5 && state === "ok" && text.includes("${"); depth++) {
    text = text.replace(/\$\{([^{}]*)\}/g, (_token, body: string) => {
      const name = body.trim().replace(/^properties\./, "");
      const reference = propertyReference(body.trim(), keys), found = reference && values.get(reference.key);
      // ${properties.api.hosts[1]} reads inside a JSON property.
      const property = values.get(name) ?? (found && reference.suffix ? { ...found, value: propertyPath(found.value, reference.suffix) } : found);
      if (!property && !/^\s*(properties|connections)\./.test(body)) { mark("runtime", ""); return ""; }
      if (property?.data_type === "password") { mark("secret", name); return ""; }
      if (property === undefined || property.value === null || property.value === undefined || property.value === "") { mark("missing", name); return ""; }
      return String(property.value);
    });
  }
  if (state === "ok" && text.includes("${")) mark("missing", "a property that refers to itself");
  return { text, state, detail };
}

type Candidate = { setting: string; kind: "url" | "list" | "host"; value: unknown; port?: unknown; suffix?: string };

function candidates(config: Config, type: string, listens: boolean): Candidate[] {
  const found: Candidate[] = [];
  const set = (value: unknown) => (typeof value === "string" && value.trim() !== "") || typeof value === "number";
  for (const [key, value] of Object.entries(config)) {
    if (!set(value)) continue;
    if (URL_KEYS.has(key)) {
      // A path or a name (an HTTP request below a shared connection) is not an address of its own.
      if (/:\/\/|^\s*jdbc:|^\s*failover:|\$\{/i.test(String(value))) found.push({ setting: key, kind: "url", value });
    } else if (LIST_KEYS.has(key)) found.push({ setting: key, kind: "list", value });
    else if (Object.keys(HOST_KEYS).includes(key) && !(key === "host" && listens)) {
      if (key === "host" && set(config.hostPort)) continue;
      found.push({ setting: key, kind: "host", value, port: HOST_KEYS[key] ? config[HOST_KEYS[key]] : key === "messageServerHost" || !set(config.systemNumber) ? undefined
        : `33${String(config.systemNumber).padStart(2, "0")}` });
    }
  }
  if (type === "snowflake" && set(config.account)) found.push({ setting: "account", kind: "host", value: config.account, suffix: ".snowflakecomputing.com" });
  // A JDBC URL replaces the separate host and port of the same connection.
  return found.some(item => item.setting === "url" && type === "jdbc") ? found.filter(item => item.setting !== "host") : found;
}

function cell(candidate: Candidate, type: string, values: Map<string, Property>): SystemCell {
  const main = resolve(candidate.value, values);
  const port = candidate.port === undefined || candidate.port === "" ? null : resolve(candidate.port, values);
  const failed = main.state !== "ok" ? main : port && port.state !== "ok" ? port : null;
  if (failed) return { state: failed.state as "missing" | "secret" | "runtime", addresses: [], detail: failed.detail };
  let text = main.text;
  if (candidate.suffix && !text.toLowerCase().endsWith(candidate.suffix)) text += candidate.suffix;
  if (candidate.kind === "host" && port && !/:\/\//.test(text)) text = `${text.includes(":") && !text.startsWith("[") ? `[${text}]` : text}:${port.text}`;
  const addresses = parseAddresses(text, type);
  // An expression that resolves to a relative path belongs to a shared connection's address.
  if (!addresses.length && candidate.kind === "url" && text.startsWith("/")) return { state: "ok", addresses: [], detail: "" };
  return addresses.length ? { state: "ok", addresses, detail: "" } : { state: "invalid", addresses: [], detail: "" };
}

export const addressText = (item: SystemAddress) => `${item.host.includes(":") ? `[${item.host}]` : item.host}${item.port ? `:${item.port}` : ""}`;

/** A production address that a test environment also uses is worth a second look. */
function sharedWithProduction(cells: Record<string, SystemCell>): string {
  const text = (value: SystemCell) => value.addresses.filter(item => !LOCAL.test(item.host)).map(addressText).sort().join(",");
  const production = Object.keys(cells).find(name => isProduction(name) && cells[name].state === "ok" && text(cells[name]));
  if (!production) return "";
  const local = cells[production].addresses.some(item => LOCAL.test(item.host));
  if (local) return `${production} points to this computer`;
  const same = Object.keys(cells).filter(name => name !== production && cells[name].state === "ok" && text(cells[name]) === text(cells[production]));
  return same.length ? `${production} uses the same address as ${same.join(", ")}` : "";
}

export function externalSystems(project: SystemProject, environments: string[]): SystemRow[] {
  const profiles = new Map(environments.map(name => [name, new Map((project.properties[name] || []).map(item => [item.key, item]))]));
  const rows: SystemRow[] = [];
  const add = (owner: Omit<SystemRow, "key" | "setting" | "cells" | "warning"> & { id: string }, config: Config, type: string, listens: boolean) => {
    for (const candidate of candidates(config, type, listens)) {
      const cells = Object.fromEntries(environments.map(name => [name, cell(candidate, type, profiles.get(name)!)]));
      if (environments.length && Object.values(cells).every(value => value.state === "ok" && !value.addresses.length)) continue;
      const production = Object.keys(cells).find(name => isProduction(name) && cells[name].addresses.some(item => LOCAL.test(item.host)));
      const { id, ...rest } = owner;
      rows.push({ ...rest, key: JSON.stringify([id, candidate.setting]), setting: label(candidate.setting), cells,
        warning: production ? `${production} points to this computer` : sharedWithProduction(cells) });
    }
  };
  for (const resource of project.resources.filter(item => !item.library_origin)) {
    const uses = projectReferences(project, { kind: "resource", id: resource.id });
    const config = (resource.config || {}) as Config;
    add({ id: `r:${resource.id}`, name: resource.name, kind: String(resource.type || "connection"), location: { kind: "resource", id: resource.id },
      usedBy: uses.map(row => ({ name: row.name, location: row.location })) }, config, String(resource.type || ""),
      // The host and port of an HTTP connection are where its own listeners wait for calls.
      resource.type === "http" && (config.connectorMode === "server" || !!config.baseUrl || uses.length > 0 && uses.every(row => {
        const location = row.location;
        if (location.kind !== "task" || !location.activityId) return false;
        const activity = project.tasks.find(item => item.id === location.id)?.activities.find(item => item.id === location.activityId);
        return !!activity && LISTENERS.has(activity.type);
      })));
  }
  for (const task of project.tasks.filter(item => !item.library_origin)) for (const activity of task.activities) {
    if (LISTENERS.has(activity.type)) continue;
    const { inputMappings, ...config } = activity.config as Config & { inputMappings?: Config };
    const mapped = inputMappings?.url;
    if (typeof mapped === "string" && mapped.trim()) {
      const literal = mapped.trim().replace(CONSTANT, "");
      try { config.url = /^"/.test(literal) ? JSON.parse(literal) : literal.replace(/^'(.*)'$/, "$1"); } catch { config.url = "${input}"; }
      // An expression the task calculates still tells the reader that a system is called here.
      if (!/:\/\/|\$\{|^\//.test(String(config.url))) config.url = "${input}";
    }
    const location: SearchLocation = { kind: "task", id: task.id, activityId: activity.id };
    add({ id: `a:${task.id}:${activity.id}`, name: activity.name, kind: activity.type, location,
      // The host of MLLP Receive is the address it listens on, not a system it calls.
      usedBy: [{ name: task.name, location }] }, config, activity.type, config.operation === "mllp_receive");
  }
  return rows;
}

export function cellText(value: SystemCell): string {
  if (value.state === "ok") return value.addresses.map(addressText).join(", ");
  return { missing: value.detail ? `No value: ${value.detail}` : "No value", secret: "Set by a password property", runtime: "Known only while the task runs",
    invalid: "Not a host name or URL" }[value.state];
}

/** One line per address and environment, ready to attach to a firewall request. */
export function systemsCsv(rows: SystemRow[], environments: string[]): string {
  const lines = [["Environment", "Protocol", "Host", "Port", "Connection or activity", "Type", "Setting", "Used by", "Note"]];
  for (const environment of environments) for (const row of rows) {
    const value = row.cells[environment];
    if (!value) continue;
    const tail = [row.name, row.kind, row.setting, [...new Set(row.usedBy.map(use => use.name))].join("; ")];
    if (value.state !== "ok") lines.push([environment, "", "", "", ...tail, cellText(value)]);
    else for (const item of value.addresses) lines.push([environment, item.scheme, item.host, item.port ? String(item.port) : "", ...tail, row.warning]);
  }
  return csvText(lines);
}
