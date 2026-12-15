export type EventMetadata = { id: string; source: string; type: string; subject?: string };
export type EventMode = "structured" | "binary";

const JSON_TYPE = "application/json";
const EVENT_TYPE = "application/cloudevents+json";
export const MAX_EVENT_DATA_BYTES = 1024 * 1024;

function validateText(label: string, value: string) {
  if (!value.trim()) throw new Error(`${label} is required.`);
  for (const character of value) {
    const point = character.codePointAt(0)!;
    if (point <= 0x1f || (point >= 0x7f && point <= 0x9f) || (point >= 0xd800 && point <= 0xdfff)
        || (point >= 0xfdd0 && point <= 0xfdef) || (point & 0xffff) >= 0xfffe) {
      throw new Error(`${label} contains a character CloudEvents metadata cannot carry.`);
    }
  }
}

function encodeHeader(value: string) {
  return value.replace(/[ "%]|[^\x21-\x7e]/gu, character => encodeURIComponent(character));
}

export function createCloudEventFixture(metadata: EventMetadata, data: string) {
  const { id, source, type, subject = "" } = metadata;
  validateText("Event ID", id);
  validateText("Source", source);
  validateText("Event type", type);
  if (subject) validateText("Subject", subject);
  if (!/^(?:[a-z][a-z\d+.-]*:|\/)/i.test(source) || /[^\w!$&'()*+,\-./:;=?@#%\[\]~]|%(?![0-9a-f]{2})/i.test(source)) {
    throw new Error("Use an absolute URI or a source path beginning with /, such as /orders.");
  }
  try { new URL(source, "https://example.invalid"); }
  catch { throw new Error("Enter a valid URI for the event source."); }

  if (data.length > MAX_EVENT_DATA_BYTES || new TextEncoder().encode(data).length > MAX_EVENT_DATA_BYTES) {
    throw new Error("Use up to 1 MiB of JSON event data.");
  }
  const body = data.trim();
  if (body) {
    try { JSON.parse(body); }
    catch { throw new Error("Enter valid JSON or leave event data blank."); }
  }

  const attributes = { specversion: "1.0", id, source, type, ...(subject ? { subject } : {}) };
  const serialized = JSON.stringify({ ...attributes, ...(body ? { datacontenttype: JSON_TYPE } : {}) }, null, 2);
  // Insert the validated JSON value verbatim so numeric IDs and precise decimals survive export.
  const envelope = body ? `${serialized.slice(0, -2)},\n  "data": ${body}\n}` : serialized;
  const structured = { headers: [["Content-Type", EVENT_TYPE]], body: envelope };
  const binary = {
    headers: [...(body ? [["Content-Type", JSON_TYPE]] : []),
      ...Object.entries(attributes).map(([name, value]) => [`ce-${name}`, encodeHeader(value)])],
    body,
  };
  return { structured, binary };
}

export function fixtureHttpRequest(fixture: { headers: string[][]; body: string }) {
  const headers = fixture.headers.map(([name, value]) => `${name}: ${value}`);
  return ["@endpoint = https://example.invalid/events", "", "POST {{endpoint}}", ...headers, "", fixture.body, ""].join("\n");
}
