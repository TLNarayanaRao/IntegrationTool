// Pure helpers for the Developer Toolkit dialog. This module has no imports so
// node:test can load it directly. Everything runs locally: nothing here sends
// data anywhere. Web Crypto, TextEncoder and Intl are standard globals.

/* ------------------------------------------------------------------ JSON values */

/** A JSON number kept as its original text so large or precise numbers never round. */
export class JsonNumber {
  readonly text: string;
  constructor(text: string) { this.text = text; }
  toJSON() { return this.text; }
}

export type JsonValue = null | boolean | string | JsonNumber | JsonValue[] | { [key: string]: JsonValue };

const own = (value: object, key: string) => Object.prototype.hasOwnProperty.call(value, key);
/** Assign a key of a document. A plain assignment of "__proto__" would replace the prototype and lose the value. */
const put = (target: { [key: string]: JsonValue }, key: string, value: JsonValue) => {
  if (key === "__proto__") Object.defineProperty(target, key, { value, enumerable: true, configurable: true, writable: true });
  else target[key] = value;
};
const isObject = (value: unknown): value is { [key: string]: JsonValue } =>
  !!value && typeof value === "object" && !Array.isArray(value) && !(value instanceof JsonNumber);

export const MAX_TOOL_INPUT = 2 * 1024 * 1024;

function checkSize(text: string) {
  if (text.length > MAX_TOOL_INPUT) throw new Error("Use an input of up to 2 MiB.");
}

/** Parse JSON keeping every number as written. Duplicate keys are rejected. */
export function parseJson(text: string): JsonValue {
  checkSize(text);
  let index = 0;
  const fail = (message: string): never => {
    const before = text.slice(0, index);
    const line = before.split("\n").length, column = index - before.lastIndexOf("\n");
    throw new Error(`${message} at line ${line}, column ${column}.`);
  };
  const space = () => { while (index < text.length && " \t\r\n".includes(text[index])) index++; };
  const string = (): string => {
    let result = "";
    index++;
    for (;;) {
      if (index >= text.length) fail("Unterminated string");
      const char = text[index++];
      if (char === '"') return result;
      if (char === "\\") {
        const escape = text[index++];
        const simple: Record<string, string> = { '"': '"', "\\": "\\", "/": "/", b: "\b", f: "\f", n: "\n", r: "\r", t: "\t" };
        if (escape in simple) result += simple[escape];
        else if (escape === "u" && /^[0-9a-fA-F]{4}$/.test(text.slice(index, index + 4))) { result += String.fromCharCode(parseInt(text.slice(index, index + 4), 16)); index += 4; }
        else fail("Invalid escape");
      } else if (char < " ") fail("Control character in string");
      else result += char;
    }
  };
  const value = (depth: number): JsonValue => {
    if (depth > 512) fail("Nesting is too deep");
    space();
    const char = text[index];
    if (char === "{") {
      index++;
      const result: { [key: string]: JsonValue } = {};
      space();
      if (text[index] === "}") { index++; return result; }
      for (;;) {
        space();
        if (text[index] !== '"') fail("Expected a property name");
        const key = string();
        if (Object.prototype.hasOwnProperty.call(result, key)) fail(`Duplicate key "${key}"`);
        space();
        if (text[index++] !== ":") fail("Expected ':'");
        put(result, key, value(depth + 1));
        space();
        const next = text[index++];
        if (next === "}") return result;
        if (next !== ",") fail("Expected ',' or '}'");
      }
    }
    if (char === "[") {
      index++;
      const result: JsonValue[] = [];
      space();
      if (text[index] === "]") { index++; return result; }
      for (;;) {
        result.push(value(depth + 1));
        space();
        const next = text[index++];
        if (next === "]") return result;
        if (next !== ",") fail("Expected ',' or ']'");
      }
    }
    if (char === '"') return string();
    const literal = /^(?:true|false|null)/.exec(text.slice(index, index + 5));
    if (literal) { index += literal[0].length; return literal[0] === "null" ? null : literal[0] === "true"; }
    const number = /^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?/.exec(text.slice(index, index + 4096));
    if (number) { index += number[0].length; return new JsonNumber(number[0]); }
    return fail(index >= text.length ? "Unexpected end of input" : `Unexpected character '${char}'`);
  };
  const result = value(0);
  space();
  if (index < text.length) fail("Unexpected text after the JSON value");
  return result;
}

/** Serialize a value from parseJson, keeping numbers exactly as written. */
export function formatJson(value: JsonValue, indent = 2): string {
  const pad = (level: number) => indent ? "\n" + " ".repeat(indent * level) : "";
  const write = (item: JsonValue, level: number): string => {
    if (item instanceof JsonNumber) return item.text;
    if (item === null || typeof item === "boolean") return String(item);
    if (typeof item === "string") return JSON.stringify(item);
    if (Array.isArray(item)) return item.length ? `[${item.map(child => pad(level + 1) + write(child, level + 1)).join(",")}${pad(level)}]` : "[]";
    const keys = Object.keys(item);
    return keys.length ? `{${keys.map(key => `${pad(level + 1)}${JSON.stringify(key)}:${indent ? " " : ""}${write(item[key], level + 1)}`).join(",")}${pad(level)}}` : "{}";
  };
  return write(value, 0);
}

/** Canonical decimal text, so 1, 1.0 and 1e0 compare equal without rounding. */
export function canonicalNumber(text: string): string {
  const match = /^(-?)(\d+)(?:\.(\d+))?(?:[eE]([+-]?\d+))?$/.exec(text);
  if (!match) return text;
  const digits = (match[2] + (match[3] || "")).replace(/^0+/, "");
  if (!digits) return "0";
  const exponent = Number(match[4] || 0) - (match[3] || "").length;
  const trimmed = digits.replace(/0+$/, "");
  return `${match[1]}${trimmed}e${exponent + digits.length - trimmed.length}`;
}

/* ------------------------------------------------------------------ JWT */

const utf8 = (bytes: Uint8Array) => new TextDecoder("utf-8", { fatal: true }).decode(bytes);

export function base64ToBytes(text: string, url = false): Uint8Array {
  let value = text.replace(/\s+/g, "");
  if (url) value = value.replace(/-/g, "+").replace(/_/g, "/");
  if (/[^A-Za-z0-9+/=]/.test(value) || /=[^=]/.test(value) || value.length % 4 === 1) throw new Error(`Enter valid ${url ? "Base64URL" : "Base64"} text.`);
  value = value.replace(/=+$/, "");
  value += "=".repeat((4 - value.length % 4) % 4);
  const binary = atob(value);
  return Uint8Array.from(binary, char => char.charCodeAt(0));
}

export function bytesToBase64(bytes: Uint8Array, url = false): string {
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 0x8000) binary += String.fromCharCode(...bytes.subarray(offset, offset + 0x8000));
  const encoded = btoa(binary);
  return url ? encoded.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "") : encoded;
}

export function describeDuration(seconds: number): string {
  const units: [string, number][] = [["day", 86400], ["hour", 3600], ["minute", 60], ["second", 1]];
  let remaining = Math.round(Math.abs(seconds));
  if (!remaining) return "0 seconds";
  const parts: string[] = [];
  for (const [name, size] of units) {
    const count = Math.floor(remaining / size);
    if (count) { parts.push(`${count} ${name}${count === 1 ? "" : "s"}`); remaining -= count * size; }
    if (parts.length === 2) break;
  }
  return parts.join(" ");
}

export type JwtTime = { claim: string; label: string; seconds: number; iso: string; relative: string };

/** Decode a JWS compact token. The signature is shown but never verified. */
export function decodeJwt(token: string, nowSeconds = Date.now() / 1000) {
  const parts = token.trim().replace(/^Bearer\s+/i, "").split(".");
  if (parts.length === 5) throw new Error("This is an encrypted JWE token. Its claims cannot be read without the key.");
  if (parts.length !== 3 || !parts[0] || !parts[1]) throw new Error("Enter a JWT with three dot-separated parts.");
  const section = (text: string, name: string) => {
    try { return parseJson(utf8(base64ToBytes(text, true))); }
    catch (reason) { throw new Error(`The ${name} is not Base64URL-encoded JSON: ${(reason as Error).message}`); }
  };
  const header = section(parts[0], "header"), claims = section(parts[1], "payload");
  if (!isObject(header) || !isObject(claims)) throw new Error("The JWT header and payload must be JSON objects.");
  const labels: Record<string, string> = { exp: "Expires", nbf: "Not before", iat: "Issued at", auth_time: "Authenticated at" };
  const times: JwtTime[] = [];
  const warnings: string[] = [];
  for (const claim of Object.keys(labels)) {
    const raw = claims[claim];
    if (raw === undefined) continue;
    const seconds = raw instanceof JsonNumber ? Number(raw.text) : NaN;
    if (!Number.isFinite(seconds)) { warnings.push(`${claim} is not a NumericDate.`); continue; }
    const delta = seconds - nowSeconds;
    const date = new Date(seconds * 1000);
    times.push({ claim, label: labels[claim], seconds, iso: Number.isNaN(date.getTime()) ? "Out of range" : date.toISOString(),
      relative: delta >= 0 ? `in ${describeDuration(delta)}` : `${describeDuration(delta)} ago` });
    if (claim === "exp" && delta <= 0) warnings.push(`The token expired ${describeDuration(delta)} ago.`);
    if (claim === "nbf" && delta > 0) warnings.push(`The token is not valid for another ${describeDuration(delta)}.`);
    if (claim === "iat" && delta > 60) warnings.push("The issued-at time is in the future.");
  }
  const algorithm = typeof header.alg === "string" ? header.alg : "";
  if (algorithm.toLowerCase() === "none") warnings.push("The token is unsigned (alg none). Never accept it.");
  if (!parts[2] && algorithm.toLowerCase() !== "none") warnings.push("The signature part is empty.");
  return { header, claims, algorithm, signature: parts[2], times, warnings,
    note: "Decoded locally. The signature was not verified." };
}

/* ------------------------------------------------------------------ Encodings */

export type Codec = "base64" | "base64url" | "hex" | "url" | "url-form" | "html" | "quoted-printable";

const htmlNamed: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'", nbsp: "\u00a0", copy: "©", reg: "®" };

/** RFC 2045 quoted-printable over UTF-8 bytes, with soft line breaks after 76 characters. */
function encodeQuotedPrintable(text: string): string {
  return text.split(/\r\n|\r|\n/).map(line => {
    const bytes = new TextEncoder().encode(line);
    let output = "", current = "";
    bytes.forEach((byte, position) => {
      const literal = (byte >= 33 && byte <= 126 && byte !== 61) || ((byte === 32 || byte === 9) && position < bytes.length - 1);
      const token = literal ? String.fromCharCode(byte) : "=" + byte.toString(16).toUpperCase().padStart(2, "0");
      if (current.length + token.length > 75) { output += current + "=\n"; current = ""; }
      current += token;
    });
    return output + current;
  }).join("\n");
}

function decodeQuotedPrintable(text: string): string {
  const clean = text.replace(/\r\n?/g, "\n").replace(/[ \t]+$/gm, "").replace(/=\n/g, "");
  const bytes: number[] = [];
  for (let index = 0; index < clean.length; index++) {
    const char = clean[index];
    if (char === "=") {
      const pair = clean.slice(index + 1, index + 3);
      if (!/^[0-9A-Fa-f]{2}$/.test(pair)) throw new Error("Enter valid quoted-printable text: '=' must start a soft line break or an =XX byte.");
      bytes.push(parseInt(pair, 16));
      index += 2;
    } else bytes.push(...new TextEncoder().encode(char));
  }
  return utf8(Uint8Array.from(bytes));
}

export function encodeText(text: string, codec: Codec): string {
  checkSize(text);
  const bytes = new TextEncoder().encode(text);
  switch (codec) {
    case "base64": return bytesToBase64(bytes);
    case "base64url": return bytesToBase64(bytes, true);
    case "hex": return Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
    case "url": return encodeURIComponent(text).replace(/[!'()*]/g, char => "%" + char.charCodeAt(0).toString(16).toUpperCase());
    case "url-form": return encodeText(text, "url").replace(/%20/g, "+");
    case "html": return text.replace(/[&<>"']/g, char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[char] as string);
    case "quoted-printable": return encodeQuotedPrintable(text);
  }
}

export function decodeText(text: string, codec: Codec): string {
  checkSize(text);
  try {
    switch (codec) {
      case "base64": return utf8(base64ToBytes(text));
      case "base64url": return utf8(base64ToBytes(text, true));
      case "hex": {
        const clean = text.replace(/\s+/g, "");
        if (clean.length % 2 || /[^0-9a-f]/i.test(clean)) throw new Error("Enter hexadecimal digits in complete pairs.");
        return utf8(Uint8Array.from(clean.match(/../g) || [], pair => parseInt(pair, 16)));
      }
      case "url": return decodeURIComponent(text);
      case "url-form": return decodeURIComponent(text.replace(/\+/g, " "));
      case "html": return text.replace(/&(#x[0-9a-f]+|#\d+|[a-z]+);/gi, (entity, name: string) => {
        if (name[0] === "#") {
          const code = name[1].toLowerCase() === "x" ? parseInt(name.slice(2), 16) : parseInt(name.slice(1), 10);
          return code <= 0x10ffff && !(code >= 0xd800 && code <= 0xdfff) ? String.fromCodePoint(code) : entity;
        }
        return htmlNamed[name.toLowerCase()] ?? entity;
      });
      case "quoted-printable": return decodeQuotedPrintable(text);
    }
  } catch (reason) {
    if (reason instanceof URIError) throw new Error("The text contains an invalid percent escape.");
    if (reason instanceof TypeError && /decode|encoded data/i.test(reason.message)) throw new Error("The decoded bytes are not valid UTF-8 text.");
    throw reason;
  }
}

/* ------------------------------------------------------------------ Hash and HMAC */

export type HashAlgorithm = "SHA-1" | "SHA-256" | "SHA-384" | "SHA-512";
export type KeyEncoding = "text" | "hex" | "base64";

function keyBytes(key: string, encoding: KeyEncoding): Uint8Array {
  if (encoding === "text") return new TextEncoder().encode(key);
  if (encoding === "base64") return base64ToBytes(key);
  const clean = key.replace(/\s+/g, "");
  if (clean.length % 2 || /[^0-9a-f]/i.test(clean)) throw new Error("Enter the key as hexadecimal pairs.");
  return Uint8Array.from(clean.match(/../g) || [], pair => parseInt(pair, 16));
}

const toHex = (buffer: ArrayBuffer) => Array.from(new Uint8Array(buffer), byte => byte.toString(16).padStart(2, "0")).join("");

/** SHA digest or HMAC (when a key is supplied) using Web Crypto. */
export async function hashText(message: string, algorithm: HashAlgorithm, key?: { value: string; encoding: KeyEncoding }) {
  checkSize(message);
  const data = new TextEncoder().encode(message);
  let buffer: ArrayBuffer;
  if (key) {
    const material = keyBytes(key.value, key.encoding);
    const imported = await crypto.subtle.importKey("raw", material as BufferSource, { name: "HMAC", hash: algorithm }, false, ["sign"]);
    buffer = await crypto.subtle.sign("HMAC", imported, data as BufferSource);
  } else buffer = await crypto.subtle.digest(algorithm, data as BufferSource);
  return { hex: toHex(buffer), base64: bytesToBase64(new Uint8Array(buffer)), bytes: data.length };
}

/* ------------------------------------------------------------------ Timestamps */

export function parseInstant(input: string, unit: "auto" | "seconds" | "milliseconds" = "auto"): number {
  const value = input.trim();
  // ISO 8601 basic format (20261209T143000Z) and the compact yyyyMMddHHmmss
  // timestamps SAP and many EDI systems store in UTC. A bare 14-digit number is
  // read this way only when detecting the unit and only if it is a real date and
  // time: as epoch milliseconds it would be a date after the year 2286.
  const basic = /^(\d{4})(\d{2})(\d{2})(T?)(\d{2})(\d{2})(\d{2})(\.\d{1,9})?(Z|[+-]\d{2}:?\d{2})?$/i.exec(value);
  if (basic && (basic[4] || basic[8] || basic[9] || unit === "auto")) {
    const [, year, month, day, separator, hour, minute, second, fraction = "", zone = ""] = basic;
    const bare = !separator && !fraction && !zone;
    if (Number(hour) < 24 && Number(minute) < 60 && Number(second) < 60) {
      try { return parseInstant(`${year}-${month}-${day}T${hour}:${minute}:${second}${fraction}${zone}`); }
      catch (reason) { if (!bare) throw reason; }
    } else if (!bare) throw new Error("The timestamp is not a valid date.");
  }
  if (/^-?\d+(\.\d+)?$/.test(value)) {
    const number = Number(value);
    const integerDigits = value.replace(/^-/, "").split(".")[0].length;
    const seconds = unit === "seconds" || (unit === "auto" && integerDigits <= 11);
    const millis = seconds ? number * 1000 : number;
    if (!Number.isFinite(millis) || Math.abs(millis) > 8.64e15) throw new Error("The epoch value is outside the supported date range.");
    return millis;
  }
  if (!/^\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d{1,9})?)?)?(?:Z|[+-]\d{2}:?\d{2})?$/i.test(value)) {
    throw new Error("Enter epoch seconds, epoch milliseconds or an ISO 8601 timestamp.");
  }
  const [year, month, day] = value.slice(0, 10).split("-").map(Number);
  const calendar = new Date(Date.UTC(2000, month - 1, day));
  if (month < 1 || month > 12 || calendar.getUTCMonth() !== month - 1 || day !== calendar.getUTCDate() ||
      (month === 2 && day === 29 && !(year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0)))) {
    throw new Error("The timestamp is not a valid date.");
  }
  const hasZone = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(value);
  const normalized = value.replace(" ", "T").replace(/(\.\d{3})\d+/, "$1").replace(/([+-]\d{2})(\d{2})$/, "$1:$2");
  const millis = Date.parse(hasZone || !normalized.includes("T") ? normalized : normalized + "Z");
  if (Number.isNaN(millis)) throw new Error("The timestamp is not a valid date.");
  return millis;
}

export function zoneOffset(millis: number, zone: string): string {
  const parts = new Intl.DateTimeFormat("en-US", { timeZone: zone, hourCycle: "h23", year: "numeric", month: "2-digit", day: "2-digit",
    hour: "2-digit", minute: "2-digit", second: "2-digit" }).formatToParts(new Date(millis));
  const get = (type: string) => Number(parts.find(part => part.type === type)?.value);
  const local = Date.UTC(get("year"), get("month") - 1, get("day"), get("hour") % 24, get("minute"), get("second"));
  const minutes = Math.round((local - Math.floor(millis / 1000) * 1000) / 60000);
  const sign = minutes < 0 ? "-" : "+", absolute = Math.abs(minutes);
  return `${sign}${String(Math.floor(absolute / 60)).padStart(2, "0")}:${String(absolute % 60).padStart(2, "0")}`;
}

export function convertInstant(input: string, zones: string[], unit: "auto" | "seconds" | "milliseconds" = "auto") {
  const millis = parseInstant(input, unit);
  const date = new Date(millis);
  if (Number.isNaN(date.getTime())) throw new Error("The epoch value is outside the supported date range.");
  const rows = zones.map(zone => zone.trim()).filter(Boolean).slice(0, 12).map(zone => {
    try {
      const local = new Intl.DateTimeFormat("sv-SE", { timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit",
        hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23" }).format(date);
      const offset = zoneOffset(millis, zone);
      const fraction = String(((millis % 1000) + 1000) % 1000).padStart(3, "0");
      return { zone, local: `${local.replace(" ", "T")}.${fraction}${offset === "+00:00" ? "Z" : offset}`, offset, error: "" };
    } catch { return { zone, local: "", offset: "", error: "Unknown time zone" }; }
  });
  return { epochMilliseconds: millis, epochSeconds: millis / 1000, iso: date.toISOString(), zones: rows };
}

/* ------------------------------------------------------------------ Cron (MINA runtime dialect) */

const cronFields = [
  { name: "Minute", low: 0, high: 59 }, { name: "Hour", low: 0, high: 23 }, { name: "Day of month", low: 1, high: 31 },
  { name: "Month", low: 1, high: 12 }, { name: "Day of week", low: 0, high: 6 },
] as const;
const monthNames = ["", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const dayNames = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** Explain a five-field UTC cron expression using the same rules as the MINA scheduler (flow_intake.compile_cron). */
export function explainCron(expression: string) {
  const parts = expression.trim().split(/\s+/).filter(Boolean);
  if (parts.length !== 5) throw new Error("Enter five cron fields: minute, hour, day of month, month, and day of week.");
  const fields = parts.map((field, position) => {
    const { name, low, high } = cronFields[position];
    const label = (value: number) => position === 3 ? monthNames[value] : position === 4 ? dayNames[value] : String(value);
    const items = field.split(",").map(item => {
      if (!/^(?:\*|\d+(?:-\d+)?)(?:\/\d+)?$/.test(item)) throw new Error(`${name}: use numbers, ranges, lists, wildcards, or steps.`);
      const [base, rawStep] = item.split("/");
      const step = Number(rawStep || 1);
      if (step < 1) throw new Error(`${name}: Cron step must be greater than zero.`);
      let start: number = low, end: number = high;
      if (base !== "*") { const [first, last] = base.split("-"); start = Number(first); end = Number(last ?? first); }
      if (!(low <= start && start <= end && end <= high)) throw new Error(`${name}: Cron value '${item}' is outside ${low}-${high}.`);
      if (base === "*" && step === 1) return `every ${name.toLowerCase()}`;
      if (base === "*") return `every ${step} ${name.toLowerCase()}s from ${label(low)}`;
      if (start === end) return label(start);
      return `${label(start)} through ${label(end)}${step > 1 ? ` every ${step}` : ""}`;
    });
    return { name, value: field, meaning: items.join(", ") };
  });
  const [minute, hour, day, month, weekday] = fields;
  const at = /^\d+$/.test(parts[0]) && /^\d+$/.test(parts[1])
    ? `at ${parts[1].padStart(2, "0")}:${parts[0].padStart(2, "0")} UTC`
    : `${minute.meaning === "every minute" ? "every minute" : `minute ${minute.meaning}`} of ${hour.meaning === "every hour" ? "every hour" : `hour ${hour.meaning}`} (UTC)`;
  const filters = [day.value !== "*" && `on day-of-month ${day.meaning}`, month.value !== "*" && `in ${month.meaning}`,
    weekday.value !== "*" && `on ${weekday.meaning}`].filter(Boolean);
  const both = day.value !== "*" && weekday.value !== "*"
    ? " The MINA scheduler requires both the day of month and the day of week to match." : "";
  return { fields, summary: `Runs ${at}${filters.length ? " " + filters.join(", ") : ""}.${both}` };
}

/* ------------------------------------------------------------------ XML */

type XmlNode = { name: string; attributes: [string, string][]; children: (XmlNode | string)[] };

const xmlEntities: Record<string, string> = { amp: "&", lt: "<", gt: ">", quot: '"', apos: "'" };
const decodeXml = (text: string) => text.replace(/&(#x[0-9a-f]+|#\d+|amp|lt|gt|quot|apos);/gi, (entity, name: string) =>
  name[0] === "#" ? String.fromCodePoint(name[1].toLowerCase() === "x" ? parseInt(name.slice(2), 16) : parseInt(name.slice(1), 10)) : xmlEntities[name] ?? entity);
const escapeXml = (text: string, attribute = false) => text.replace(attribute ? /[&<>"]/g : /[&<>]/g,
  char => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[char] as string);

/** Parse well-formed XML (elements, attributes, text, CDATA). DTDs are refused. */
export function parseXml(text: string): XmlNode {
  checkSize(text);
  let index = 0;
  const fail = (message: string): never => { throw new Error(`${message} at character ${index + 1}.`); };
  const skipMisc = () => {
    for (;;) {
      while (/\s/.test(text[index] || "")) index++;
      if (text.startsWith("<?", index)) { const end = text.indexOf("?>", index); if (end < 0) fail("Unterminated processing instruction"); index = end + 2; }
      else if (text.startsWith("<!--", index)) { const end = text.indexOf("-->", index); if (end < 0) fail("Unterminated comment"); index = end + 3; }
      else if (text.startsWith("<!DOCTYPE", index)) fail("Document type declarations are not supported");
      else return;
    }
  };
  const nameAt = () => {
    const match = /^[A-Za-z_:][\w.:-]*/.exec(text.slice(index, index + 256));
    if (!match) fail("Expected a name");
    index += (match as RegExpExecArray)[0].length;
    return (match as RegExpExecArray)[0];
  };
  const element = (depth: number): XmlNode => {
    if (depth > 256) fail("Nesting is too deep");
    if (text[index] !== "<") fail("Expected an element");
    index++;
    const node: XmlNode = { name: nameAt(), attributes: [], children: [] };
    for (;;) {
      while (/\s/.test(text[index] || "")) index++;
      if (text.startsWith("/>", index)) { index += 2; return node; }
      if (text[index] === ">") { index++; break; }
      const name = nameAt();
      while (/\s/.test(text[index] || "")) index++;
      if (text[index++] !== "=") fail("Expected '='");
      while (/\s/.test(text[index] || "")) index++;
      const quote = text[index++];
      if (quote !== '"' && quote !== "'") fail("Expected a quoted attribute value");
      const end = text.indexOf(quote, index);
      if (end < 0) fail("Unterminated attribute value");
      if (node.attributes.some(([existing]) => existing === name)) fail(`Duplicate attribute ${name}`);
      node.attributes.push([name, decodeXml(text.slice(index, end))]);
      index = end + 1;
    }
    for (;;) {
      if (index >= text.length) fail(`Missing </${node.name}>`);
      if (text.startsWith("</", index)) {
        index += 2;
        const name = nameAt();
        if (name !== node.name) fail(`Expected </${node.name}> but found </${name}>`);
        while (/\s/.test(text[index] || "")) index++;
        if (text[index++] !== ">") fail("Expected '>'");
        return node;
      }
      if (text.startsWith("<![CDATA[", index)) {
        const end = text.indexOf("]]>", index);
        if (end < 0) fail("Unterminated CDATA section");
        node.children.push(text.slice(index + 9, end));
        index = end + 3;
      } else if (text.startsWith("<!--", index)) {
        const end = text.indexOf("-->", index);
        if (end < 0) fail("Unterminated comment");
        index = end + 3;
      } else if (text.startsWith("<?", index)) {
        const end = text.indexOf("?>", index);
        if (end < 0) fail("Unterminated processing instruction");
        index = end + 2;
      } else if (text[index] === "<") node.children.push(element(depth + 1));
      else {
        const end = text.indexOf("<", index);
        node.children.push(decodeXml(text.slice(index, end < 0 ? text.length : end)));
        index = end < 0 ? text.length : end;
      }
    }
  };
  skipMisc();
  const root = element(0);
  skipMisc();
  if (index < text.length) fail("Unexpected content after the root element");
  return root;
}

/**
 * XML to JSON convention: attributes become "@name", text with attributes or
 * mixed content becomes "#text", and repeated child names become arrays.
 * Text stays text: XML has no number type.
 */
export function xmlToJson(text: string): JsonValue {
  const convert = (node: XmlNode): JsonValue => {
    const result: { [key: string]: JsonValue } = {};
    for (const [name, value] of node.attributes) result["@" + name] = value;
    const texts = node.children.filter((child): child is string => typeof child === "string");
    const elements = node.children.filter((child): child is XmlNode => typeof child !== "string");
    for (const child of elements) {
      const value = convert(child);
      const existing = own(result, child.name) ? result[child.name] : undefined;
      if (existing === undefined) put(result, child.name, value);
      else if (Array.isArray(existing) && Object.prototype.hasOwnProperty.call(result, child.name) && (existing as JsonValue[] & { repeated?: boolean }).repeated) existing.push(value);
      else { const list = [existing, value] as JsonValue[] & { repeated?: boolean }; list.repeated = true; put(result, child.name, list); }
    }
    const content = texts.join("");
    if (!elements.length && !node.attributes.length) return content;
    if (content.trim()) result["#text"] = elements.length ? content.trim() : content;
    return result;
  };
  const root = parseXml(text);
  return { [root.name]: convert(root) };
}

// Names starting with "xml" are reserved, except the namespace declarations and
// xml:* attributes that XML itself defines, so namespaced documents round-trip.
const xmlName = (name: string, attribute = false) => /^[A-Za-z_][\w.-]*(?::[A-Za-z_][\w.-]*)?$/.test(name) &&
  (!/^xml/i.test(name) || (attribute && /^(?:xmlns(?::[A-Za-z_][\w.-]*)?|xml:(?:lang|space|base|id))$/.test(name))) ? name : "";

export function jsonToXml(value: JsonValue, rootName = "root"): string {
  const scalar = (item: JsonValue) => item instanceof JsonNumber ? item.text : item === null ? "" : String(item);
  const write = (name: string, item: JsonValue, level: number): string => {
    const tag = xmlName(name);
    if (!tag) throw new Error(`"${name}" is not a valid XML element name.`);
    const pad = "  ".repeat(level);
    if (Array.isArray(item)) return item.map(child => write(name, child, level)).join("");
    if (!isObject(item)) return item === null ? `${pad}<${tag}/>\n` : `${pad}<${tag}>${escapeXml(scalar(item))}</${tag}>\n`;
    const attributes = Object.keys(item).filter(key => key.startsWith("@")).map(key => {
      const attribute = xmlName(key.slice(1), true);
      if (!attribute) throw new Error(`"${key}" is not a valid XML attribute name.`);
      return ` ${attribute}="${escapeXml(scalar(item[key]), true)}"`;
    }).join("");
    const children = Object.keys(item).filter(key => !key.startsWith("@") && key !== "#text");
    const text = item["#text"] !== undefined ? escapeXml(scalar(item["#text"])) : "";
    if (!children.length) return text ? `${pad}<${tag}${attributes}>${text}</${tag}>\n` : `${pad}<${tag}${attributes}/>\n`;
    return `${pad}<${tag}${attributes}>\n${text ? `${pad}  ${text}\n` : ""}${children.map(key => write(key, item[key], level + 1)).join("")}${pad}</${tag}>\n`;
  };
  const keys = isObject(value) ? Object.keys(value) : [];
  const body = keys.length === 1 && !keys[0].startsWith("@") && !Array.isArray((value as { [key: string]: JsonValue })[keys[0]])
    ? write(keys[0], (value as { [key: string]: JsonValue })[keys[0]], 0) : write(rootName, value, 0);
  return `<?xml version="1.0" encoding="UTF-8"?>\n${body}`.trimEnd();
}

/* ------------------------------------------------------------------ YAML (block subset) */

const yamlPlainUnsafe = /^(?:$|[\s\-?:,[\]{}#&*!|>'"%@`]|.*(?::\s|\s#|:$)|\s|.*\s$|(?:true|false|null|yes|no|on|off|~)$|[-+]?(?:\d|\.\d)|\.(?:inf|nan)$)/i;

export function toYaml(value: JsonValue): string {
  const scalar = (item: JsonValue): string => {
    if (item instanceof JsonNumber) return item.text;
    if (item === null) return "null";
    if (typeof item === "boolean") return String(item);
    const text = item as string;
    return yamlPlainUnsafe.test(text) || /[\n\r\t\u0000-\u001f]/.test(text) ? JSON.stringify(text) : text;
  };
  const write = (item: JsonValue, level: number): string => {
    const pad = "  ".repeat(level);
    if (Array.isArray(item)) {
      if (!item.length) return "[]";
      return item.map(child => {
        if ((isObject(child) && Object.keys(child).length) || (Array.isArray(child) && child.length)) {
          const nested = write(child, level + 1);
          return `${pad}- ${nested.slice(pad.length + 2)}`;
        }
        return `${pad}- ${write(child, level + 1)}`;
      }).join("\n");
    }
    if (isObject(item)) {
      const keys = Object.keys(item);
      if (!keys.length) return "{}";
      return keys.map(key => {
        const child = item[key];
        const name = scalar(key);
        if ((isObject(child) && Object.keys(child).length) || (Array.isArray(child) && child.length)) return `${pad}${name}:\n${write(child, level + 1)}`;
        return `${pad}${name}: ${write(child, level + 1)}`;
      }).join("\n");
    }
    return scalar(item);
  };
  return write(value, 0);
}

/**
 * Parse the YAML block subset produced by toYaml and common hand-written
 * configuration: mappings, sequences, plain/quoted scalars, comments, block
 * literals (| and >) and JSON-style flow collections. Anchors, tags and
 * multi-document streams are refused.
 */
export function parseYaml(text: string): JsonValue {
  checkSize(text);
  type Line = { indent: number; text: string; number: number };
  const lines: Line[] = [];
  text.replace(/\r\n?/g, "\n").split("\n").forEach((raw, position) => {
    if (/^\t/.test(raw)) throw new Error(`Line ${position + 1}: use spaces, not tabs, for YAML indentation.`);
    const stripped = stripComment(raw);
    if (!stripped.trim() || /^---\s*$/.test(stripped) && position === 0) return;
    if (/^(?:---|\.\.\.)\s*$/.test(stripped)) throw new Error(`Line ${position + 1}: multiple YAML documents are not supported.`);
    lines.push({ indent: raw.length - raw.trimStart().length, text: stripped.trim(), number: position + 1 });
  });
  const rawLines = text.replace(/\r\n?/g, "\n").split("\n");
  let index = 0;
  const fail = (line: Line, message: string): never => { throw new Error(`Line ${line.number}: ${message}`); };
  const scalar = (raw: string, line: Line): JsonValue => {
    const value = raw.trim();
    if (/^[&*!]/.test(value)) fail(line, "anchors, aliases and tags are not supported.");
    if (value.startsWith('"')) { try { return JSON.parse(value); } catch { return fail(line, "invalid double-quoted string."); } }
    if (value.startsWith("'")) {
      if (!/^'(?:[^']|'')*'$/.test(value)) fail(line, "invalid single-quoted string.");
      return value.slice(1, -1).replace(/''/g, "'");
    }
    if (value.startsWith("[") || value.startsWith("{")) {
      // Quote plain keys, never text inside a quoted value such as "hi, name: Bob".
      try { return parseJson(value.replace(/"(?:[^"\\]|\\.)*"|([{,]\s*)([A-Za-z_][\w-]*)\s*:/g, (whole, lead, key) => key ? `${lead}"${key}":` : whole)); }
      catch { return fail(line, "flow collections must be JSON compatible."); }
    }
    if (/^(?:null|~)?$/i.test(value)) return null;
    if (/^(?:true|false)$/i.test(value)) return value.toLowerCase() === "true";
    if (/^-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(value)) return new JsonNumber(value);
    return value;
  };
  const block = (style: string, parentIndent: number, line: Line): string => {
    const collected: string[] = [];
    let indent = -1;
    let cursor = line.number; // raw line index after the header
    while (cursor < rawLines.length) {
      const raw = rawLines[cursor];
      const current = raw.length - raw.trimStart().length;
      if (raw.trim() && current <= parentIndent) break;
      if (raw.trim() && indent < 0) indent = current;
      collected.push(raw.trim() ? raw.slice(indent) : "");
      cursor++;
    }
    while (index < lines.length && lines[index].number <= cursor) index++;
    while (collected.length && !collected[collected.length - 1]) collected.pop();
    const keep = style.includes("+"), strip = style.includes("-");
    const body = style[0] === ">" ? collected.join("\n").replace(/([^\n])\n(?=[^\n])/g, "$1 ") : collected.join("\n");
    return strip ? body : body + (keep ? "\n" : "\n");
  };
  const valueAfter = (rest: string, indent: number, line: Line): JsonValue => {
    if (/^[|>][+-]?$/.test(rest)) return block(rest, indent, line);
    if (rest) return scalar(rest, line);
    if (index < lines.length && lines[index].indent > indent) return node(lines[index].indent);
    if (index < lines.length && lines[index].indent === indent && lines[index].text.startsWith("- ")) return node(indent);
    return null;
  };
  const node = (indent: number): JsonValue => {
    const first = lines[index];
    if (first.text === "-" || first.text.startsWith("- ")) {
      const list: JsonValue[] = [];
      while (index < lines.length && lines[index].indent === indent && (lines[index].text === "-" || lines[index].text.startsWith("- "))) {
        const line = lines[index];
        const rest = line.text.slice(1).trim();
        index++;
        if (rest && /^(?:-(?:\s|$)|(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^"'{[\s](?:[^:]|:(?!\s|$))*?):(?:\s|$))/.test(rest)) {
          // "- key: value" starts a mapping, and "- - value" a list, indented under the dash.
          const offset = indent + line.text.length - line.text.slice(1).trimStart().length;
          lines.splice(index, 0, { indent: offset, text: rest, number: line.number });
          list.push(node(offset));
        } else list.push(valueAfter(rest, indent, line));
      }
      if (index < lines.length && lines[index].indent > indent) fail(lines[index], "unexpected indentation.");
      return list;
    }
    const map: { [key: string]: JsonValue } = {};
    while (index < lines.length && lines[index].indent === indent) {
      const line = lines[index];
      // Plain keys may contain a colon that is not followed by a space, such as ns:order.
      const match = /^("(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^"'#](?:[^:]|:(?!\s|$))*?)\s*:(?:\s+(.*)|$)/.exec(line.text);
      if (!match) return fail(line, "expected 'key: value'.");
      const key = match[1].startsWith('"') ? JSON.parse(match[1]) as string : match[1].startsWith("'") ? match[1].slice(1, -1).replace(/''/g, "'") : match[1];
      if (Object.prototype.hasOwnProperty.call(map, key)) fail(line, `duplicate key "${key}".`);
      index++;
      put(map, key, valueAfter((match[2] || "").trim(), indent, line));
    }
    if (index < lines.length && lines[index].indent > indent) fail(lines[index], "unexpected indentation.");
    return map;
  };
  if (!lines.length) return null;
  if (lines.length === 1 && (/^(?:"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[[{].*)$/.test(lines[0].text) || !/^-(\s|$)|:(\s|$)/.test(lines[0].text))) return scalar(lines[0].text, lines[0]);
  const result = node(lines[0].indent);
  if (index < lines.length) fail(lines[index], "unexpected content.");
  return result;
}

function stripComment(line: string): string {
  let quote = "";
  for (let position = 0; position < line.length; position++) {
    const char = line[position];
    if (quote) { if (char === "\\" && quote === '"') position++; else if (char === quote) quote = ""; }
    else if (char === '"' || char === "'") { if (position === 0 || /[\s:[{,-]/.test(line[position - 1])) quote = char; }
    else if (char === "#" && (position === 0 || /\s/.test(line[position - 1]))) return line.slice(0, position).trimEnd();
  }
  return line;
}

export type DocumentFormat = "json" | "xml" | "yaml";

export function parseDocument(text: string, format: DocumentFormat): JsonValue {
  if (format === "json") return parseJson(text);
  if (format === "xml") return xmlToJson(text);
  return parseYaml(text);
}

export function convertDocument(text: string, from: DocumentFormat, to: DocumentFormat, options: { indent?: number; rootName?: string } = {}): string {
  const value = parseDocument(text, from);
  if (to === "json") return formatJson(value, options.indent ?? 2);
  if (to === "xml") return jsonToXml(value, options.rootName || "root");
  return toYaml(value);
}

/* ------------------------------------------------------------------ JSON Schema inference */

type Schema = { [key: string]: unknown };

const formatOf = (text: string) =>
  /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/i.test(text) ? "date-time"
    : /^\d{4}-\d{2}-\d{2}$/.test(text) ? "date"
      : /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(text) ? "uuid"
        : /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(text) ? "email"
          : /^https?:\/\/\S+$/i.test(text) ? "uri" : "";

function typeOf(value: JsonValue): string {
  if (value === null) return "null";
  if (value instanceof JsonNumber) return /^-?\d+$/.test(value.text) || /^-?\d+(?:\.0+)?$/.test(value.text) ? "integer" : "number";
  if (Array.isArray(value)) return "array";
  return typeof value === "object" ? "object" : typeof value;
}

function mergeSchemas(schemas: Schema[]): Schema {
  if (schemas.length === 1) return schemas[0];
  const types = new Set<string>();
  for (const schema of schemas) for (const type of ([] as string[]).concat(schema.type as string | string[])) types.add(type);
  if (types.has("integer") && types.has("number")) types.delete("integer");
  const objects = schemas.filter(schema => ([] as string[]).concat(schema.type as string).includes("object"));
  const arrays = schemas.filter(schema => ([] as string[]).concat(schema.type as string).includes("array"));
  const result: Schema = { type: types.size === 1 ? [...types][0] : [...types].sort() };
  if (objects.length) {
    const names: string[] = [];
    for (const schema of objects) for (const name of Object.keys(schema.properties as Schema)) if (!names.includes(name)) names.push(name);
    result.properties = Object.fromEntries(names.map(name => [name, mergeSchemas(objects.filter(schema => own(schema.properties as Schema, name)).map(schema => (schema.properties as Schema)[name] as Schema))]));
    const required = names.filter(name => objects.every(schema => (schema.required as string[]).includes(name)));
    result.required = required;
    result.additionalProperties = true;
  }
  if (arrays.length) {
    const items = arrays.map(schema => schema.items as Schema).filter(Boolean);
    if (items.length) result.items = mergeSchemas(items);
  }
  const formats = new Set(schemas.map(schema => schema.format));
  if (formats.size === 1 && [...formats][0]) result.format = [...formats][0];
  return result;
}

/** Infer a JSON Schema (draft 2020-12) from a sample payload. Arrays merge their item shapes. */
export function inferJsonSchema(sample: JsonValue, title = "Generated schema"): Schema {
  const infer = (value: JsonValue, depth: number): Schema => {
    if (depth > 64) return {};
    const type = typeOf(value);
    if (type === "object") {
      const object = value as { [key: string]: JsonValue };
      const keys = Object.keys(object);
      return { type, properties: Object.fromEntries(keys.map(key => [key, infer(object[key], depth + 1)])), required: keys, additionalProperties: true };
    }
    if (type === "array") {
      const items = (value as JsonValue[]).slice(0, 1000).map(item => infer(item, depth + 1));
      return items.length ? { type, items: mergeSchemas(items) } : { type, items: {} };
    }
    if (type === "string") { const format = formatOf(value as string); return format ? { type, format } : { type }; }
    return { type };
  };
  return { $schema: "https://json-schema.org/draft/2020-12/schema", title, ...infer(sample, 0) };
}

/* ------------------------------------------------------------------ Regex tester */

export type RegexMatch = { index: number; end: number; text: string; groups: { name: string; value: string | null }[] };

export function testRegex(pattern: string, flags: string, input: string, limit = 500) {
  if (pattern.length > 4096) throw new Error("Use a pattern of up to 4,096 characters.");
  if (input.length > 256 * 1024) throw new Error("Use test text of up to 256 KiB.");
  if (/[^dgimsuyv]/.test(flags) || new Set(flags).size !== flags.length) throw new Error("Flags may contain d, g, i, m, s, u, v and y once each.");
  let expression: RegExp;
  try { expression = new RegExp(pattern, flags.includes("g") ? flags : flags + "g"); }
  catch (reason) { throw new Error(`Invalid pattern: ${(reason as Error).message}`); }
  const names = [...pattern.matchAll(/\(\?<([A-Za-z_$][\w$]*)>/g)].map(match => match[1]);
  const matches: RegexMatch[] = [];
  let found: RegExpExecArray | null;
  const all = flags.includes("g");
  while ((found = expression.exec(input)) && matches.length < limit) {
    const groups: RegexMatch["groups"] = found.slice(1).map((value, position) => ({ name: String(position + 1), value: value ?? null }));
    for (const name of names) groups.push({ name, value: found.groups?.[name] ?? null });
    matches.push({ index: found.index, end: found.index + found[0].length, text: found[0], groups });
    if (!found[0].length) expression.lastIndex = found.index + 1 + (flags.includes("u") || flags.includes("v") ? Number((input.codePointAt(found.index) ?? 0) > 0xffff) : 0);
    if (!all) break;
  }
  return { matches, truncated: !!found && matches.length >= limit, groupNames: names };
}

/* ------------------------------------------------------------------ Payload diff */

export type JsonDifference = { path: string; kind: "added" | "removed" | "changed" | "type"; before?: string; after?: string };

const pointer = (parts: string[]) => parts.length ? "/" + parts.map(part => part.replace(/~/g, "~0").replace(/\//g, "~1")).join("/") : "";
const preview = (value: JsonValue) => { const text = formatJson(value, 0); return text.length > 200 ? text.slice(0, 197) + "…" : text; };

/** Structural differences as JSON Pointers. Arrays compare by position; numbers compare by exact value. */
export function diffJson(left: JsonValue, right: JsonValue, limit = 1000) {
  const differences: JsonDifference[] = [];
  const visit = (before: JsonValue, after: JsonValue, path: string[]) => {
    if (differences.length >= limit) return;
    const leftType = typeOf(before), rightType = typeOf(after);
    const numeric = (type: string) => type === "integer" || type === "number";
    if (leftType !== rightType && !(numeric(leftType) && numeric(rightType))) {
      differences.push({ path: pointer(path), kind: "type", before: preview(before), after: preview(after) });
      return;
    }
    if (Array.isArray(before) && Array.isArray(after)) {
      for (let position = 0; position < Math.max(before.length, after.length); position++) {
        const next = [...path, String(position)];
        if (position >= after.length) differences.push({ path: pointer(next), kind: "removed", before: preview(before[position]) });
        else if (position >= before.length) differences.push({ path: pointer(next), kind: "added", after: preview(after[position]) });
        else visit(before[position], after[position], next);
      }
      return;
    }
    if (isObject(before) && isObject(after)) {
      for (const key of Object.keys(before)) {
        if (!Object.prototype.hasOwnProperty.call(after, key)) differences.push({ path: pointer([...path, key]), kind: "removed", before: preview(before[key]) });
        else visit(before[key], after[key], [...path, key]);
      }
      for (const key of Object.keys(after)) {
        if (!Object.prototype.hasOwnProperty.call(before, key)) differences.push({ path: pointer([...path, key]), kind: "added", after: preview(after[key]) });
      }
      return;
    }
    const same = before instanceof JsonNumber && after instanceof JsonNumber
      ? canonicalNumber(before.text) === canonicalNumber(after.text) : before === after;
    if (!same) differences.push({ path: pointer(path), kind: "changed", before: preview(before), after: preview(after) });
  };
  visit(left, right, []);
  return { differences, truncated: differences.length >= limit };
}
