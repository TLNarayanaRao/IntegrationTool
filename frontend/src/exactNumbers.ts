// Numbers a browser cannot keep: JSON.parse and Number() round them without a word.

const digits = (text: string) => text.replace(/^-|[eE].*$/g, "").replace(".", "").replace(/^0+|0+$/g, "");

/** The first number of this JSON or number text that is too large, or would lose digits of its whole part. */
export function lostNumber(text: string): string | undefined {
  return text.replace(/"(?:[^"\\]|\\.)*"/g, '""').match(/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/g)?.find(item => {
    const number = Number(item);
    return !Number.isFinite(number) || Math.abs(number) >= 2 ** 53 && digits(item) !== digits(String(number));
  });
}
