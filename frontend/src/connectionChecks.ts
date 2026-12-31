// Test every shared connection with the values of one environment.
import type { ProjectFile } from "./resourceFiles";
import { fillProperties, propertyReferences } from "./propertyNames";

export type CheckedConnection = { id: string; name: string; type: string; package_path?: string; library_origin?: unknown; config: Record<string, any> };
export type ConnectionCheck = { state: "waiting" | "testing" | "ok" | "failed" | "incomplete" | "stopped"; message: string };


/** The connection with its properties filled in, and the properties the environment lacks. */
export function resolveConnection(resource: CheckedConnection, properties: { key: string; value: unknown }[]) {
  const values = new Map(properties.map(item => [item.key, item.value])), missing: string[] = [], keys = new Set(values.keys());
  const config = Object.fromEntries(Object.entries(resource.config).map(([key, value]) => {
    const unset = propertyReferences(value, keys).filter(name => !values.has(name));
    const short = typeof value === "string" && /^\$\{(connections\.[^{}]+)\}$/.exec(value.trim())?.[1];
    missing.push(...unset.filter(name => !missing.includes(name)));
    return [key, short && unset.length ? undefined : fillProperties(value, values)];
  }));
  // The same upgrades the connection dialog makes to a connection saved by an older Studio.
  if ("ems jms kafka pubsub amqp".split(" ").includes(resource.type)) delete config.mode;
  if (resource.type === "pubsub" && !config.authenticationType) config.authenticationType = "Service Account JSON";
  return { resource: { ...resource, config }, missing };
}

export function connectionTimeout(config: Record<string, any>) {
  const configured = Number(config.connectionTimeoutMilliseconds || config.connectionTimeoutMsec || Number(config.connectionTimeoutSeconds || config.timeoutSeconds || 30) * 1000);
  return Math.min(65000, Math.max(5000, (Number.isFinite(configured) ? configured : 30000) + 3000));
}

/** What Studio answered, in words. A validation error arrives as a list. */
export function connectionMessage(output: any, fallback: string): string {
  const detail = Array.isArray(output?.detail) ? output.detail.map((item: any) => item?.msg).filter(Boolean).join(". ") : output?.detail;
  return String(output?.message || (typeof detail === "string" ? detail : "") || fallback);
}

/** The files that the settings name (project:/…); the test runs without the project. */
const filesNamedIn = (config: Record<string, unknown>, files: ProjectFile[] = []) => {
  const named = new Set(Object.values(config).filter(value => typeof value === "string" && value.startsWith("project:/")).map(value => String(value).toLowerCase()));
  return named.size ? files.filter(file => named.has(`project:/${file.folder}/${file.name}`.toLowerCase())) : [];
};

export async function testConnection(resource: CheckedConnection, signal: AbortSignal, files?: ProjectFile[]): Promise<ConnectionCheck> {
  const controller = new AbortController(), stop = () => controller.abort();
  signal.addEventListener("abort", stop);
  const timeout = setTimeout(stop, connectionTimeout(resource.config));
  try {
    const response = await fetch("/api/connections/test", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ ...resource, project_files: filesNamedIn(resource.config, files) }), signal: controller.signal });
    const output = await response.json();
    return { state: response.ok && output.ok !== false ? "ok" : "failed",
      message: connectionMessage(output, response.ok ? "Connected" : `Studio returned ${response.status}`) };
  } catch (error: any) {
    if (signal.aborted) return { state: "stopped", message: "Stopped" };
    return { state: "failed", message: error?.name === "AbortError" ? "Timed out. Check the address, port and firewall." : error?.message || "The test failed" };
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", stop);
  }
}

/** A few at a time, so one slow server does not hold up the others. */
export async function checkConnections(resources: CheckedConnection[], properties: { key: string; value: unknown }[],
  missingFields: (resource: any) => string[], report: (id: string, check: ConnectionCheck) => void, signal: AbortSignal, limit = 4, files?: ProjectFile[]) {
  const pending = [...resources];
  const worker = async () => {
    for (let resource = pending.shift(); resource; resource = pending.shift()) {
      if (signal.aborted) { report(resource.id, { state: "stopped", message: "Stopped" }); continue; }
      const resolved = resolveConnection(resource, properties);
      const fields = resolved.missing.length ? [] : missingFields(resolved.resource);
      if (resolved.missing.length || fields.length) {
        report(resource.id, { state: "incomplete", message: resolved.missing.length ? `Property not defined: ${[...new Set(resolved.missing)].join(", ")}` : `Required values are missing: ${fields.join(", ")}` });
        continue;
      }
      report(resource.id, { state: "testing", message: "Testing…" });
      report(resource.id, await testConnection(resolved.resource, signal, files));
    }
  };
  await Promise.all(Array.from({ length: Math.min(limit, resources.length) }, worker));
}
