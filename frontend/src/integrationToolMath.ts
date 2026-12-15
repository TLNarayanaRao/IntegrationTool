export type ByteFormat = "text" | "base64" | "base64url" | "hex";
export const byteFormats: Record<ByteFormat, string> = {
  text: "UTF-8 text", base64: "Base64", base64url: "Base64URL", hex: "Hex",
};

export function convertBytes(input: string, from: ByteFormat, to: ByteFormat) {
  if (input.length > 256_000) throw new Error("Limit the input to 256,000 characters.");
  let bytes: Uint8Array;
  if (from === "text") {
    if (/\p{Surrogate}/u.test(input)) throw new Error("The text contains an incomplete Unicode character.");
    bytes = new TextEncoder().encode(input);
  }
  else if (from === "hex") {
    const hex = input.replace(/\s/g, "");
    if (hex.length % 2 || /[^a-f0-9]/i.test(hex)) throw new Error("Enter hex as complete pairs of digits.");
    bytes = Uint8Array.from(hex.match(/../g) ?? [], pair => Number.parseInt(pair, 16));
  } else {
    const value = input.replace(/\s/g, "");
    const alphabet = from === "base64url" ? /^[a-z0-9_-]*={0,2}$/i : /^[a-z0-9+/]*={0,2}$/i;
    if (!alphabet.test(value) || (value.includes("=") && value.length % 4)) throw new Error(`Enter valid ${byteFormats[from]} data.`);
    try {
      const binary = atob(value.replaceAll("-", "+").replaceAll("_", "/"));
      const canonical = btoa(binary).replace(/=+$/, "");
      if (canonical !== value.replaceAll("-", "+").replaceAll("_", "/").replace(/=+$/, "")) throw new Error();
      bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
    } catch { throw new Error(`Enter valid ${byteFormats[from]} data.`); }
  }

  let output: string;
  if (to === "text") {
    try { output = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(bytes); }
    catch { throw new Error("These bytes are not valid UTF-8. Select Hex or Base64 to keep the raw bytes."); }
  } else if (to === "hex") {
    output = Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");
  } else {
    const chunks: string[] = [];
    for (let index = 0; index < bytes.length; index += 8192) chunks.push(String.fromCharCode(...bytes.subarray(index, index + 8192)));
    output = btoa(chunks.join(""));
    if (to === "base64url") output = output.replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
  }
  return { output, byteCount: bytes.length };
}

export type RetryInputs = {
  retries: number; timeoutMs: number; delayMs: number; maxDelayMs: number;
  backoff: "fixed" | "exponential"; deadlineMs?: number;
};

export function planRetries({ retries, timeoutMs, delayMs, maxDelayMs, backoff, deadlineMs }: RetryInputs) {
  const values = [retries, timeoutMs, delayMs, maxDelayMs, ...(deadlineMs === undefined ? [] : [deadlineMs])];
  if (values.some(value => !Number.isSafeInteger(value) || value < 0 || value > 86400000) || retries > 30 || timeoutMs === 0) {
    throw new Error("Use 0–30 retries, a positive timeout, and whole-millisecond values up to 86,400,000.");
  }
  let elapsedMs = 0;
  const attempts = Array.from({ length: retries + 1 }, (_, index) => {
    const waitMs = index === 0 ? 0 : Math.min(maxDelayMs, delayMs * (backoff === "exponential" ? 2 ** (index - 1) : 1));
    const startMs = elapsedMs + waitMs;
    elapsedMs = startMs + timeoutMs;
    return { attempt: index + 1, waitMs, startMs, endMs: elapsedMs };
  });
  const remainingMs = deadlineMs === undefined ? undefined : deadlineMs - elapsedMs;
  return { attempts, elapsedMs, remainingMs };
}
