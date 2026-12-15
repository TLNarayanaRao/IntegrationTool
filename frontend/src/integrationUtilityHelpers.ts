export const queryRowLimit = 50;
export const checksumByteLimit = 16 * 1024 * 1024;
export const uuidBatchLimit = 100;
export const checksumAlgorithms = ["SHA-256", "SHA-384", "SHA-512"] as const;
export type ChecksumAlgorithm = typeof checksumAlgorithms[number];

const toHex = (bytes: Uint8Array) => Array.from(bytes, byte => byte.toString(16).padStart(2, "0")).join("");

export function buildQueryString(rows: readonly { name: string; value: string }[], percentSpaces: boolean) {
  if (rows.length > queryRowLimit) throw new Error(`Use up to ${queryRowLimit} parameters.`);
  const parameters = new URLSearchParams();
  for (const [index, { name, value }] of rows.entries()) {
    if (!name && !value) continue;
    if (!name.trim()) throw new Error(`Enter a name for parameter ${index + 1}.`);
    if (/\p{Surrogate}/u.test(name) || /\p{Surrogate}/u.test(value)) {
      throw new Error(`Parameter ${index + 1} contains an incomplete Unicode character.`);
    }
    parameters.append(name, value);
  }
  if (!parameters.size) throw new Error("Enter at least one parameter.");
  const query = parameters.toString();
  return `?${percentSpaces ? query.replaceAll("+", "%20") : query}`;
}

export function generateUuidBatch(count: number) {
  if (!Number.isInteger(count) || count < 1 || count > uuidBatchLimit) {
    throw new Error(`Enter a whole number from 1 to ${uuidBatchLimit}.`);
  }
  return Array.from({ length: count }, () => {
    if (globalThis.crypto.randomUUID) return globalThis.crypto.randomUUID();
    const bytes = globalThis.crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 0x0f) | 0x40;
    bytes[8] = (bytes[8] & 0x3f) | 0x80;
    const hex = toHex(bytes);
    return `${hex.slice(0, 8)}-${hex.slice(8, 12)}-${hex.slice(12, 16)}-${hex.slice(16, 20)}-${hex.slice(20)}`;
  });
}

export function expectedChecksum(value: string, algorithm: ChecksumAlgorithm) {
  const normalized = value.trim().toLowerCase();
  if (!normalized) return undefined;
  const length = Number(algorithm.split("-")[1]) / 4;
  if (normalized.length !== length || /[^0-9a-f]/.test(normalized)) {
    throw new Error(`Enter a ${algorithm} checksum with ${length} hexadecimal characters.`);
  }
  return normalized;
}

export async function calculateChecksum(source: string | Blob, algorithm: ChecksumAlgorithm) {
  if (!globalThis.crypto?.subtle) throw new Error("Checksum requires HTTPS or a localhost Studio address.");
  if ((typeof source === "string" ? source.length : source.size) > checksumByteLimit) {
    throw new Error("Choose a file or payload up to 16 MiB.");
  }
  const bytes = typeof source === "string" ? new TextEncoder().encode(source).buffer : await source.arrayBuffer();
  if (bytes.byteLength > checksumByteLimit) throw new Error("Choose a file or payload up to 16 MiB.");
  const hash = await globalThis.crypto.subtle.digest(algorithm, bytes);
  return { hex: toHex(new Uint8Array(hash)), byteCount: bytes.byteLength };
}
