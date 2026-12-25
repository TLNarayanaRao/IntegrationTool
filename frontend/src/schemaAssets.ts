export function isAvroSchemaAsset(asset: { name?: string; source_path?: string }) {
  return /\.avsc$/i.test(asset.source_path || asset.name || "") || /\.avsc$/i.test(asset.name || "");
}

export function isXsdSchema(value: unknown) {
  return typeof value === "string" && value.trimStart().startsWith('<') &&
    /<(?:[\w.-]+:)?schema\b/.test(value) && value.includes("http://www.w3.org/2001/XMLSchema");
}

export function hasXsdDependencies(text: unknown) {
  return typeof text === "string" && isXsdSchema(text) && /<(?:[\w.-]+:)?(?:import|include|redefine|override)\b/.test(text);
}

export function projectSchemaContract(asset: {name: string; content: string; source_path?: string; sample?: boolean}, xml = false, signal?: AbortSignal): string | Promise<string> {
  const {content} = asset;
  const name = asset.source_path || asset.name;
  if (!asset.sample && (isXsdSchema(content) || /\.xsd$/i.test(name))) return content;
  if (!asset.sample && !xml && /\.schema(?:\.json)?$/i.test(name)) return content;
  return fetch('/api/schemas/document-contract', {method: 'POST', headers: {'Content-Type': 'application/json'}, signal,
    body: JSON.stringify({name, content, xml, ...(asset.sample ? {sample:true} : {})})}).then(async response => {
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Could not load this schema file.');
    return result.content as string;
  });
}

export function avroMappingSchema(text: string): object {
  const source = JSON.parse(text);
  const definitions = new Map<string, any>();
  const namedTypes = ["record", "error", "enum", "fixed"];
  const fullName = (name: string, namespace: string) => name.includes(".") || !namespace ? name : `${namespace}.${name}`;
  const parentName = (name: string) => name.includes(".") ? name.slice(0, name.lastIndexOf(".")) : "";

  function collect(node: any, namespace: string) {
    if (Array.isArray(node)) { node.forEach(branch => collect(branch, namespace)); return; }
    if (!node || typeof node !== "object") return;
    const name = namedTypes.includes(node.type) && typeof node.name === "string" ? fullName(node.name, node.namespace ?? namespace) : "";
    if (name) definitions.set(name, node);
    if (Array.isArray(node.fields)) node.fields.forEach((field: any) => collect(field.type, parentName(name)));
    if (node.type === "array") collect(node.items, namespace);
    if (node.type === "map") collect(node.values, namespace);
  }
  collect(source, "");

  function project(node: any, namespace: string, seen = new Set<string>()): object {
    if (Array.isArray(node)) return { anyOf: node.map(branch => project(branch, namespace, seen)) };
    if (typeof node === "string") {
      const key = fullName(node, namespace);
      if (definitions.has(key)) return project(definitions.get(key), parentName(key), seen);
      const type = ["int", "long"].includes(node) ? "integer" : ["float", "double"].includes(node) ? "number" : node === "bytes" ? "string" : node;
      return ["integer", "number", "boolean", "null", "string"].includes(type) ? { type } : {};
    }
    if (!node || typeof node !== "object") return {};
    if (node.logicalType) return { type: "string" };
    if (node.type === "record" || node.type === "error") {
      const name = fullName(node.name, node.namespace ?? namespace);
      if (seen.has(name)) return { type: "object" };
      const path = new Set([...seen, name]);
      return { type: "object", properties: Object.fromEntries(node.fields.map((field: any) =>
        [field.name, project(field.type, parentName(name), path)])), required: node.fields.filter((field: any) => !("default" in field)).map((field: any) => field.name) };
    }
    if (node.type === "array") return { type: "array", items: project(node.items, namespace, seen) };
    if (node.type === "map") return { type: "object", additionalProperties: project(node.values, namespace, seen) };
    if (node.type === "enum") return { type: "string", enum: node.symbols };
    if (node.type === "fixed") return { type: "string" };
    return project(node.type, namespace, seen);
  }
  return project(source, "");
}

/** XSD and JSON Schema files, by name or by content. Samples and Avro are documents. */
export function opensInDesigner(asset: { name: string; content: string; source_path?: string; sample?: boolean }) {
  if (asset.sample || isAvroSchemaAsset(asset)) return false;
  if (isXsdSchema(asset.content) || /\.xsd$/i.test(asset.name)) return true;
  if (asset.content.trimStart().startsWith("<")) return false;
  if ([asset.source_path, asset.name].some(name => /\.schema(?:\.json)?$/i.test(name || ""))) return true;
  let value: any;
  try { value = JSON.parse(asset.content); } catch { return false; }
  if (!value || typeof value !== "object" || Array.isArray(value) || value.type === "record") return false;
  if (["$schema", "$ref", "$defs", "anyOf", "oneOf", "allOf", "patternProperties", "prefixItems"].some(key => key in value)) return true;
  const fields = value.properties;
  return !!fields && typeof fields === "object" && !Array.isArray(fields) && Object.values(fields).every(item => typeof item === "boolean" || !!item && typeof item === "object" && !Array.isArray(item))
    || value.type === "array" && !!value.items && typeof value.items === "object";
}
