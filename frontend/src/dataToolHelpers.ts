export type TimestampInput = "iso" | "seconds" | "milliseconds";
const MAX_EPOCH_MS = 8_640_000_000_000_000n;

export function convertTimestamp(value: string, format: TimestampInput) {
  const text = value.trim();
  let milliseconds: bigint;
  if (format === "iso") {
    const parts = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d{1,3})?(Z|[+-]\d{2}:\d{2})$/i.exec(text);
    if (!parts) throw new Error("Enter an ISO timestamp with Z or an explicit UTC offset and up to three fractional digits.");
    const [year, month, day, hour, minute, second] = parts.slice(1, 7).map(Number);
    const leap = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
    const days = [31, leap ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
    const parsed = Date.parse(text.toUpperCase());
    if (day < 1 || day > (days[month - 1] ?? 0) || hour > 23 || minute > 59 || second > 59 || !Number.isFinite(parsed)) {
      throw new Error("Enter a valid calendar date, time, and UTC offset.");
    }
    milliseconds = BigInt(parsed);
  } else {
    const parts = /^([+-]?)(\d{1,18})(?:\.(\d{1,3}))?$/.exec(text);
    if (!parts || (format === "milliseconds" && parts[3])) throw new Error(format === "milliseconds"
      ? "Enter whole Unix milliseconds." : "Enter Unix seconds with up to three fractional digits.");
    const amount = BigInt(parts[2]);
    const magnitude = format === "seconds" ? amount * 1000n + BigInt((parts[3] || "").padEnd(3, "0")) : amount;
    milliseconds = parts[1] === "-" ? -magnitude : magnitude;
  }
  if (milliseconds < -MAX_EPOCH_MS || milliseconds > MAX_EPOCH_MS) throw new Error("The timestamp is outside the supported date range.");
  const magnitude = milliseconds < 0n ? -milliseconds : milliseconds;
  const fractional = (magnitude % 1000n).toString().padStart(3, "0");
  return { iso: new Date(Number(milliseconds)).toISOString(), milliseconds: milliseconds.toString(),
    seconds: `${milliseconds < 0n ? "-" : ""}${magnitude / 1000n}${fractional === "000" ? "" : `.${fractional.replace(/0+$/, "")}`}` };
}

export const JSON_LINES_MAX_BYTES = 2 * 1024 * 1024;
const DISPLAY_ERRORS = 100;

export function validateJsonLines(source: string, options: { ignoreBlank: boolean; objectsOnly: boolean }) {
  if (source.length > JSON_LINES_MAX_BYTES || new TextEncoder().encode(source).length > JSON_LINES_MAX_BYTES) {
    throw new Error("Use a JSON Lines input of up to 2 MiB.");
  }
  const valid: string[] = [];
  const issues: { line: number; message: string }[] = [];
  let invalid = 0;
  let blanks = 0;
  let lineNumber = 0;
  // Match complete lines while treating a final newline as a delimiter, not an extra record.
  for (const match of source.matchAll(/[^\n]*\n|[^\n]+$/g)) {
    lineNumber++;
    const raw = match[0];
    const line = raw.endsWith("\n") ? raw.slice(0, -1).replace(/\r$/, "") : raw;
    let message = "";
    if (/^[\t\r ]*$/.test(line)) {
      if (options.ignoreBlank) { blanks++; continue; }
      message = "Blank line";
    } else {
      try {
        const value = JSON.parse(line);
        if (options.objectsOnly && (!value || typeof value !== "object" || Array.isArray(value))) message = "Expected a JSON object";
      } catch {
        message = line.startsWith("\uFEFF") ? "Unexpected byte order mark" : "Invalid JSON";
      }
    }
    if (!message) valid.push(line);
    else {
      invalid++;
      if (issues.length < DISPLAY_ERRORS) issues.push({ line: lineNumber, message });
    }
  }
  return { valid: valid.length, invalid, blanks, issues, output: valid.length ? `${valid.join("\n")}\n` : "" };
}
