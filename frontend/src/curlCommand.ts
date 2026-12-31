// Reads a cURL command, as copied from API documentation or a browser, into the settings of an HTTP request activity.

export type CurlRequest = {
  method: string;
  /** Scheme, host and port, without a path. */
  baseUrl: string;
  path: string;
  query: string;
  headers: { name: string; value: string }[];
  body?: string;
  username?: string;
  authentication: "None" | "Basic" | "Digest" | "NTLM" | "Bearer";
  verifyTls: boolean;
  followRedirects: boolean;
  timeoutSeconds?: number;
  /** What the user still has to do, in plain words. */
  notes: string[];
};

type Connection = { id: string; type: string; name: string; config?: Record<string, any>; library_origin?: unknown };

/** Splits the command as a shell would. Accepts the Bash, Windows Command Prompt and PowerShell line ends. */
export function shellWords(text: string): string[] {
  let source = text.replace(/\r\n?/g, "\n");
  // "Copy as cURL (cmd)" puts a caret before quotes and line ends.
  if (/\^(\n|")/.test(source)) source = source.replace(/\^\n/g, " ").replace(/\^([\s\S])/g, "$1");
  source = source.replace(/[\\`][ \t]*\n/g, " ");
  const words: string[] = [];
  let word = "", started = false;
  for (let at = 0; at < source.length; at++) {
    const char = source[at];
    if (char === "'" || (char === "$" && source[at + 1] === "'")) {
      const ansi = char === "$";
      let end = at + (ansi ? 2 : 1), value = "";
      while (end < source.length && source[end] !== "'") {
        if (ansi && source[end] === "\\") {
          const escape = /^\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2})|([\s\S]))/.exec(source.slice(end));
          if (!escape) break;
          value += escape[1] || escape[2] ? String.fromCharCode(parseInt(escape[1] || escape[2], 16))
            : ({ n: "\n", r: "\r", t: "\t", b: "\b", f: "\f" } as Record<string, string>)[escape[3]] ?? escape[3];
          end += escape[0].length;
        } else value += source[end++];
      }
      if (end >= source.length) throw new Error("The command ends inside a quoted text. Copy it again completely.");
      word += value; started = true; at = end;
    } else if (char === '"') {
      let end = at + 1;
      while (end < source.length && source[end] !== '"') {
        if (source[end] === "\\" && /["\\$`]/.test(source[end + 1] || "")) end++;
        word += source[end++];
      }
      if (end >= source.length) throw new Error("The command ends inside a quoted text. Copy it again completely.");
      started = true; at = end;
    } else if (/\s/.test(char)) {
      if (started) words.push(word);
      word = ""; started = false;
    } else if (char === "\\" && at + 1 < source.length) {
      word += source[++at]; started = true;
    } else { word += char; started = true; }
  }
  if (started) words.push(word);
  return words;
}

const LONG_VALUE = new Set(["request", "header", "data", "data-raw", "data-ascii", "data-binary", "data-urlencode", "json", "user", "url", "user-agent",
  "referer", "cookie", "max-time", "connect-timeout", "form", "form-string", "oauth2-bearer", "upload-file", "proxy", "cert", "key", "cacert", "output",
  "cookie-jar", "retry", "resolve", "write-out", "proxy-user", "retry-delay", "retry-max-time", "interface", "ciphers", "cert-type", "key-type", "pass", "limit-rate",
  "max-redirs", "tls-max", "tls13-ciphers", "aws-sigv4", "url-query", "connect-to", "noproxy", "preproxy", "config", "dump-header", "range", "continue-at", "capath",
  "crlfile", "pinnedpubkey", "socks4", "socks4a", "socks5", "socks5-hostname", "unix-socket", "abstract-unix-socket", "keepalive-time", "speed-limit", "speed-time",
  "max-filesize", "time-cond", "trace", "trace-ascii", "stderr", "rate", "dns-servers", "doh-url", "curves", "proto", "proto-default", "proto-redir", "output-dir",
  "expect100-timeout", "happy-eyeballs-timeout-ms", "local-port", "netrc-file", "request-target", "hsts", "alt-svc", "etag-save", "etag-compare", "variable"]);
const SHORT: Record<string, string> = { X: "request", H: "header", d: "data", u: "user", A: "user-agent", e: "referer", b: "cookie", m: "max-time", F: "form",
  T: "upload-file", x: "proxy", E: "cert", o: "output", c: "cookie-jar", w: "write-out", U: "proxy-user", D: "dump-header", r: "range", C: "continue-at", K: "config", Y: "speed-limit", y: "speed-time", z: "time-cond", k: "insecure", L: "location", G: "get", I: "head" };
const SHORT_VALUE = "XHduAebmFTxEocwUDrCKYyz";

/** Whether a query parameter or body field usually holds a secret. A field that is only called "key" is an ordinary field in a body. */
const isSecretName = (name: string, inBody = false) => {
  const plain = name.replace(/([a-z])([A-Z])/g, "$1_$2").toLowerCase();
  return /(^|[-_.])((api|access|secret|private|auth|client|subscription)[-_]?key|(access|auth|refresh|id|bearer)?token|secret|password|passwd|pwd|sig|signature)$/.test(plain)
    || !inBody && plain === "key";
};
const fieldName = (text: string) => { try { return decodeURIComponent(text.replace(/\+/g, " ")); } catch { return text; } };
/** Empties the secret values of "a=1&b=2" text and adds their names to `found`. */
const withoutSecrets = (text: string, found: string[], inBody = false) => text.split("&").map(pair => {
  const at = pair.indexOf("="), name = fieldName(at < 0 ? pair : pair.slice(0, at));
  if (at < 0 || at === pair.length - 1 || !isSecretName(name, inBody)) return pair;
  found.push(name);
  return pair.slice(0, at + 1);
}).join("&");
/** The same for JSON text, which keeps its layout. */
const jsonWithoutSecrets = (text: string, found: string[]) => text.replace(/"((?:[^"\\]|\\.)*)"(\s*:\s*)"((?:[^"\\]|\\.)*)"/g, (whole, name: string, colon: string, value: string) => {
  if (!value || !isSecretName(name, true)) return whole;
  found.push(name);
  return `"${name}"${colon}""`;
});

const encodeForm = (value: string) => encodeURIComponent(value).replace(/%20/g, "+").replace(/[!'()*]/g, char => `%${char.charCodeAt(0).toString(16).toUpperCase()}`);

export function parseCurl(text: string): CurlRequest {
  const words = shellWords(text.trim().replace(/^[$>]\s+/, ""));
  if (!/^(?:.*[\\/])?curl(?:\.exe)?$/i.test(words[0] || "")) throw new Error("Paste a command that starts with curl.");
  const options: [string, string][] = [];
  let url = "";
  for (let at = 1; at < words.length; at++) {
    const word = words[at];
    const value = (name: string) => {
      if (at + 1 >= words.length) throw new Error(`The option ${name} needs a value. Copy the command again completely.`);
      return words[++at];
    };
    if (/^(\||\|\||&&?|;|>|>>)$/.test(word)) break; // The rest belongs to another command.
    if (word.startsWith("--")) {
      const [, name, inline] = /^--([^=]+)(?:=([\s\S]*))?$/.exec(word) || [];
      if (!name) continue;
      options.push([name, LONG_VALUE.has(name) ? inline ?? value(word) : ""]);
    } else if (word.startsWith("-") && word.length > 1) {
      for (let index = 1; index < word.length; index++) {
        const flag = word[index];
        if (SHORT_VALUE.includes(flag)) {
          const rest = word.slice(index + 1);
          options.push([SHORT[flag], rest || value(word)]);
          break;
        }
        options.push([SHORT[flag] || flag, ""]);
      }
    // A word with a scheme is the address, whatever an option unknown to Studio left before it.
    } else if (!url || !url.includes("://") && word.includes("://")) url = word;
  }
  const all = (name: string) => options.filter(item => item[0] === name).map(item => item[1]);
  const last = (name: string): string | undefined => { const values = all(name); return values[values.length - 1]; };
  const has = (name: string) => options.some(item => item[0] === name);
  url = last("url") || url;
  if (!url) throw new Error("The command has no address.");
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(url)) url = `http://${url}`;
  const parts = /^(https?):\/\/(?:([^/?#@]*)@)?([^/?#]+)([^?#]*)(?:\?([^#]*))?/i.exec(url);
  if (!parts) throw new Error("Only http and https addresses can become an HTTP request.");

  const notes: string[] = [];
  const headers: CurlRequest["headers"] = [];
  const setHeader = (name: string, value: string, replace = true) => {
    const found = headers.find(item => item.name.toLowerCase() === name.toLowerCase());
    if (!found) headers.push({ name, value });
    else if (replace) found.value = value;
  };
  let authentication: CurlRequest["authentication"] = "None", username: string | undefined;
  const signIn = (kind: CurlRequest["authentication"], user?: string) => { authentication = kind; username = user; };
  const plainUser = (value: string) => { try { return decodeURIComponent(value); } catch { return value; } };
  if (parts[2]) signIn("Basic", plainUser(parts[2].split(":")[0]));
  if (has("user")) signIn(has("digest") ? "Digest" : has("ntlm") ? "NTLM" : "Basic", last("user")!.split(":")[0]);
  if (has("oauth2-bearer")) signIn("Bearer");
  for (const line of all("header")) {
    const [, name, value] = /^([^:;]+)[:;]\s*([\s\S]*)$/.exec(line) || [];
    if (!name) continue;
    if (name.trim().toLowerCase() === "authorization") {
      if (/^bearer\s/i.test(value)) { signIn("Bearer"); continue; }
      if (/^basic\s/i.test(value)) {
        let user = "";
        try { user = atob(value.slice(6).trim()).split(":")[0]; } catch { /* Not Base64: the user name is entered in the connection. */ }
        signIn("Basic", user);
        continue;
      }
      notes.push("The Authorization header was not copied because it may hold a secret. Set the sign-in in the connection.");
      continue;
    }
    if (/^(content-length|host|connection|transfer-encoding|expect)$/i.test(name.trim())) continue; // The transport writes these.
    if (!value.trim() && !line.includes(";")) continue; // "Name:" takes a header away.
    if (/key|token|secret|signature|password/i.test(name)) {
      notes.push(`The value of the header ${name.trim()} was not copied because it may be a secret. Keep it in a password property and map it.`);
      setHeader(name.trim(), "");
      continue;
    }
    setHeader(name.trim(), value.trim());
  }
  if (has("user-agent")) setHeader("User-Agent", last("user-agent")!, false);
  if (has("referer")) setHeader("Referer", last("referer")!, false);
  if (has("cookie") || headers.some(item => item.name.toLowerCase() === "cookie")) {
    const at = headers.findIndex(item => item.name.toLowerCase() === "cookie");
    if (at >= 0) headers.splice(at, 1);
    notes.push("Cookies were not copied because they belong to one person's session.");
  }

  let body: string | undefined, query = parts[5] || "";
  const data = options.filter(([name]) => name === "json" || name.startsWith("data"));
  if (data.length) {
    const json = data.some(([name]) => name === "json");
    body = data.map(([name, value]) => {
      if (name !== "data-raw" && value.startsWith("@")) {
        notes.push(`The body is read from the file ${value.slice(1)}. Map the file's content to Request Body.`);
        return "";
      }
      if (name !== "data-urlencode") return name === "data" || name === "data-ascii" ? value.replace(/[\r\n]/g, "") : value;
      const at = value.indexOf("=");
      return at < 0 ? encodeForm(value) : at === 0 ? encodeForm(value.slice(1)) : `${value.slice(0, at)}=${encodeForm(value.slice(at + 1))}`;
    }).join(json ? "" : "&");
    if (has("get")) { query = [query, body].filter(Boolean).join("&"); body = undefined; }
    else {
      setHeader("Content-Type", json ? "application/json" : "application/x-www-form-urlencoded", false);
      if (json) setHeader("Accept", "application/json", false);
    }
  }
  for (const value of all("url-query")) {
    const at = value.indexOf("=");
    query = [query, value.startsWith("+") ? value.slice(1) : at < 0 ? encodeForm(value) : at === 0 ? encodeForm(value.slice(1)) : `${value.slice(0, at)}=${encodeForm(value.slice(at + 1))}`].filter(Boolean).join("&");
  }
  const secrets: string[] = [];
  query = withoutSecrets(query, secrets);
  if (body) body = /^\s*[[{]/.test(body) ? jsonWithoutSecrets(body, secrets) : withoutSecrets(body, secrets, true);
  for (const name of new Set(secrets)) notes.push(`The value of ${name} was not copied because it may be a secret. Keep it in a password property and map it.`);
  if (has("form") || has("form-string")) notes.push("The form fields and files were not copied. Map them under Mime Envelope Element in the Input tab.");
  if (has("upload-file")) notes.push(`The body is the file ${last("upload-file")}. Map the file's content to Request Body.`);
  if (has("proxy")) notes.push("The proxy was not copied. Set it in the connection if this server needs one.");
  if (has("cert") || has("key") || has("cacert")) notes.push("Certificates were not copied. Set them in the connection.");
  const kind = authentication as CurlRequest["authentication"];
  if (kind === "Bearer") notes.push("The access token was not copied. Enter it in the connection.");
  else if (kind !== "None") notes.push("The password was not copied. Enter it in the connection.");
  if (has("insecure")) notes.push("The command skips the certificate check (-k). The connection checks certificates; change that only for a test server.");

  const seconds = Number(last("max-time"));
  const method = (last("request") || (has("head") ? "HEAD" : has("upload-file") ? "PUT"
    : body !== undefined || has("form") || has("form-string") ? "POST" : "GET")).toUpperCase();
  return {
    method, baseUrl: `${parts[1].toLowerCase()}://${parts[3].toLowerCase()}`, path: parts[4] || "/", query, headers, body,
    username: username || undefined, authentication: kind, verifyTls: true, followRedirects: has("location"),
    ...(seconds > 0 ? { timeoutSeconds: seconds } : {}), notes: [...new Set(notes)],
  };
}

const origin = (value: unknown) => String(value || "").trim().replace(/\/+$/, "").toLowerCase();

/** A client connection of the project for the same server and sign-in. */
export function connectionFor<T extends Connection>(request: CurlRequest, resources: readonly T[]): T | undefined {
  return resources.find(item => item.type === "http" && item.config?.connectorMode !== "server" && origin(item.config?.baseUrl) === request.baseUrl
    && (item.config?.authentication || "None") === request.authentication && String(item.config?.username || "") === (request.username || ""));
}

/** The settings of a new client connection for the command's server. */
export function connectionConfig(request: CurlRequest) {
  return { connectorMode: "client", baseUrl: request.baseUrl, authentication: request.authentication, verifyTls: request.verifyTls,
    tlsEnabled: request.baseUrl.startsWith("https:"), ...(request.username ? { username: request.username } : {}) };
}

export const hostLabel = (request: CurlRequest) => request.baseUrl.replace(/^https?:\/\//, "").replace(/[^A-Za-z0-9]+/g, "-").replace(/^-+|-+$/g, "") || "Server";

const STANDARD: Record<string, string> = { accept: "accept", "content-type": "content-type", "accept-charset": "Accept-Charset", "accept-encoding": "Accept-Encoding", pragma: "pragma" };
/** A fixed text: "${" in it stays text. */
const constant = (value: string) => value.includes("${") ? `__mina_constant__:${JSON.stringify(value)}` : JSON.stringify(value);

/** The Input mappings of the HTTP request activity. */
export function requestMappings(request: CurlRequest): Record<string, string> {
  const at = (name: string) => `RestInputRequest.Config.${name}`;
  const mappings: Record<string, string> = { [at("requestURI")]: constant(request.path), [at("Method")]: constant(request.method) };
  if (request.query) mappings[at("QueryString")] = constant(request.query);
  if (request.body !== undefined) { mappings[at("RequestBody")] = constant(request.body); mappings[at("bodyFormat")] = constant("text"); }
  if (request.followRedirects) mappings[at("followRedirects")] = "true";
  if (request.timeoutSeconds) mappings[at("activityTimeoutSeconds")] = String(request.timeoutSeconds);
  let custom = 0;
  for (const header of request.headers) {
    const known = STANDARD[header.name.toLowerCase()];
    if (known) { mappings[`RestInputRequest.Headers.${known}`] = constant(header.value); continue; }
    const row = `RestInputRequest.CustomHeaders.${custom++}`;
    mappings[row] = "{}";
    mappings[`${row}.name`] = constant(header.name);
    // A header whose value was left out stays unmapped, so Studio shows that something is missing.
    if (header.value) mappings[`${row}.value`] = constant(header.value);
  }
  return mappings;
}
