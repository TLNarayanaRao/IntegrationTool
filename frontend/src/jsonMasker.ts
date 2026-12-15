export const MAX_MASK_PAYLOAD_BYTES = 2 * 1024 * 1024;

type JsonSpan = { start: number; end: number; children?: Map<string, JsonSpan> };

function jsonSpans(source: string): JsonSpan {
  try { JSON.parse(source); }
  catch { throw new Error("The payload is not valid JSON."); }

  // The native parser checks syntax. Token spans preserve untouched bytes and numeric precision.
  const tokens = source.matchAll(/"(?:\\[\s\S]|[^"\\])*"|[{}\[\]:,]|[^ \t\r\n{}\[\]:,"]+/g);
  let token = tokens.next().value!;
  let nodes = 0;
  const advance = () => { token = tokens.next().value!; };
  const read = (depth: number): JsonSpan => {
    if (depth > 128) throw new Error("The payload exceeds the 128-level nesting limit.");
    if (++nodes > 200_000) throw new Error("The payload contains more than 200,000 JSON values.");
    const start = token.index!;
    const container = token[0];
    if (container !== "{" && container !== "[") {
      const end = start + container.length;
      advance();
      return { start, end };
    }
    const children = new Map<string, JsonSpan>();
    const close = container === "{" ? "}" : "]";
    advance();
    while (token[0] !== close) {
      let key = String(children.size);
      if (container === "{") {
        key = JSON.parse(token[0]);
        if (children.has(key)) throw new Error(`Duplicate JSON key ${JSON.stringify(key)}. Make keys unique.`);
        advance(); // colon
        advance(); // value
      }
      children.set(key, read(depth + 1));
      if (token[0] === ",") advance();
    }
    const end = token.index! + 1;
    advance();
    return { start, end, children };
  };
  return read(0);
}

function checkPayloadSize(source: string) {
  if (source.length > MAX_MASK_PAYLOAD_BYTES || new TextEncoder().encode(source).length > MAX_MASK_PAYLOAD_BYTES) {
    throw new Error("Use a JSON payload of up to 2 MiB.");
  }
}

export function inspectJsonPointer(source: string, pointer: string) {
  checkPayloadSize(source);
  if (pointer.length > 4096 || pointer && (!pointer.startsWith("/") || /~(?![01])/.test(pointer))) {
    throw new Error("Enter a JSON Pointer of up to 4,096 characters. Use ~0 for tilde and ~1 for slash.");
  }
  const segments = pointer ? pointer.slice(1).split("/") : [];
  if (segments.length > 128) throw new Error("Use a JSON Pointer with up to 128 segments.");
  let value = jsonSpans(source);
  for (const segment of segments) {
    const key = segment.replace(/~1/g, "/").replace(/~0/g, "~");
    const next = value.children?.get(key);
    if (!next) throw new Error(`No JSON value matches this pointer. Check segment ${JSON.stringify(segment)}.`);
    value = next;
  }
  return source.slice(value.start, value.end);
}

export function maskJson(source: string, selectors: string, replacement: string) {
  checkPayloadSize(source);
  if (replacement.length > 1024) throw new Error("Keep the replacement within 1,024 characters.");
  replacement = replacement.trim();
  try { JSON.parse(replacement); }
  catch { throw new Error('Enter a valid replacement JSON value, such as "REDACTED" or null.'); }

  const patterns = selectors.split(/\r?\n/).filter(line => line.trim());
  if (!patterns.length || patterns.length > 50) throw new Error("Enter between 1 and 50 field paths.");
  const root = jsonSpans(source);
  const selected = new Set<JsonSpan>();
  let visits = 0;
  const paths = patterns.map(path => {
    if (!path.startsWith("/") || /~(?![012])/.test(path)) throw new Error(`Invalid field path ${JSON.stringify(path)}.`);
    const segments = path.slice(1).split("/");
    if (segments.length > 128) throw new Error("Field paths may have up to 128 segments.");
    let matches = [root];
    for (const segment of segments) {
      const key = segment.replace(/~[012]/g, escape => ({ "~0": "~", "~1": "/", "~2": "*" })[escape]!);
      const next: JsonSpan[] = [];
      for (const node of matches) {
        if (!node.children) continue;
        visits += segment === "*" ? node.children.size : 1;
        if (visits > 500_000) throw new Error("These paths match too many branches. Narrow the field paths and try again.");
        if (segment === "*") {
          for (const child of node.children.values()) next.push(child);
        } else {
          const child = node.children.get(key);
          if (child) next.push(child);
        }
      }
      matches = next;
    }
    for (const node of matches) selected.add(node);
    return { path, count: matches.length };
  });
  const chunks: string[] = [];
  let end = 0;
  let masks = 0;
  let length = source.length;
  for (const span of [...selected].sort((a, b) => a.start - b.start)) {
    if (span.start < end) continue; // A selected ancestor already covers this range.
    length += replacement.length - (span.end - span.start);
    if (length > MAX_MASK_PAYLOAD_BYTES * 2) throw new Error("The masked result is too large. Use a shorter replacement value.");
    chunks.push(source.slice(end, span.start), replacement);
    end = span.end;
    masks++;
  }
  chunks.push(source.slice(end));
  return { output: chunks.join(""), masks, paths };
}
