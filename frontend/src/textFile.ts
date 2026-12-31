/** Text of a file the user picked, in the encoding it was written in: a byte order mark, UTF-16 without one,
 * the encoding an XML declaration names, UTF-8, and otherwise Windows-1252, as older Windows programs write it. */
export function decodeText(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer), [a, b, c, d] = bytes;
  const read = (encoding: string) => new TextDecoder(encoding, { fatal: true }).decode(bytes);
  if (a === 0xff && b === 0xfe) return read("utf-16le");
  if (a === 0xfe && b === 0xff) return read("utf-16be");
  if (a && b === 0 && c && d === 0) return read("utf-16le");
  if (a === 0 && b && c === 0 && d) return read("utf-16be");
  const header = String.fromCharCode(...bytes.subarray(0, 300));
  const declared = /^(?:\xef\xbb\xbf)?<\?xml\s[^>]*?\bencoding\s*=\s*["']([\w.:-]+)["']/i.exec(header)?.[1];
  // These bytes are not UTF-16, whatever the declaration says.
  if (declared && !/^(?:utf-?16|ucs|utf-?8)/i.test(declared)) try { return read(declared); } catch { /* unknown name or wrong declaration */ }
  try { return read("utf-8"); } catch { return new TextDecoder("windows-1252").decode(bytes); }
}

export const readTextFile = async (file: Blob) => decodeText(await file.arrayBuffer());
