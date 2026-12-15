export function inspectHttpUrl(input: string) {
  const value = input.trim();
  if (value.length > 32_768 || !/^https?:\/\/[^/]/i.test(value) || /[\x00-\x20\x7f\\]|%(?![\da-f]{2})/i.test(value)) {
    throw new Error("Enter an absolute HTTP or HTTPS URL with valid percent escapes.");
  }
  let url: URL;
  try { url = new URL(value); }
  catch { throw new Error("Enter a valid HTTP or HTTPS URL."); }
  if (url.username || url.password) throw new Error("Remove the username and password from the URL before inspecting it.");
  return { parts: [["Origin", url.origin], ["Path", url.pathname], ["Raw query", url.search.slice(1)], ["Fragment", url.hash.slice(1)]],
    parameters: [...url.searchParams.entries()] };
}

export const CSV_PREVIEW_LIMIT = 2 * 1024 * 1024;

export const LINE_ENDING_FILE_LIMIT = 2 * 1024 * 1024;

export function convertLineEndings(source: string, ending: "LF" | "CRLF") {
  if (source.length > LINE_ENDING_FILE_LIMIT || new TextEncoder().encode(source).length > LINE_ENDING_FILE_LIMIT) {
    throw new Error("Use a UTF-8 payload of up to 2 MiB.");
  }
  if (source.includes("\0")) throw new Error("This input contains NUL bytes. Choose a UTF-8 text file.");
  const counts = { CRLF: 0, LF: 0, CR: 0 };
  const output = source.replace(/\r\n|\r|\n/g, newline => {
    counts[newline === "\r\n" ? "CRLF" : newline === "\n" ? "LF" : "CR"]++;
    return ending === "LF" ? "\n" : "\r\n";
  });
  return { counts, output };
}

export function previewDelimited(source: string, delimiter: "," | ";" | "\t") {
  if (source.length > CSV_PREVIEW_LIMIT || new TextEncoder().encode(source).length > CSV_PREVIEW_LIMIT) throw new Error("Preview up to 2 MiB of delimited text.");
  const text = source.replace(/^\uFEFF/, "");
  const rows: { line: number; fields: string[] }[] = [];
  let fields: string[] = [], field = "", quoted = false, closed = false, line = 1, recordLine = 1;
  const finishField = () => {
    if (fields.length === 100) throw new Error(`Line ${recordLine} exceeds 100 columns.`);
    fields.push(field); field = ""; closed = false;
  };
  const finishRow = () => { finishField(); rows.push({ line: recordLine, fields }); fields = []; };
  for (let i = 0; i < text.length; i++) {
    const ch = text[i], newline = ch === "\r" || ch === "\n";
    if (quoted) {
      if (ch === '"') {
        if (text[i + 1] === '"') { field += '"'; i++; }
        else { quoted = false; closed = true; }
      } else {
        field += ch;
        if (ch === "\n" || ch === "\r" && text[i + 1] !== "\n") line++;
      }
    } else if (ch === delimiter) finishField();
    else if (newline) {
      finishRow();
      if (ch === "\r" && text[i + 1] === "\n") i++;
      if (rows.length === 100) return { rows, truncated: i + 1 < text.length };
      recordLine = ++line;
    } else if (closed || ch === '"' && field) throw new Error(`Unexpected character near a quote on line ${line}.`);
    else if (ch === '"') quoted = true;
    else field += ch;
  }
  if (quoted) throw new Error(`Unclosed quote in the record starting on line ${recordLine}.`);
  if (fields.length || field || closed) finishRow();
  return { rows, truncated: false };
}
