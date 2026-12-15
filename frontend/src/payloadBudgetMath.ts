export const utf8PayloadBytes = (value: string): number => new TextEncoder().encode(value).length;

export function calculatePayloadBudget(payload: number, overhead: number, limit?: number) {
  if (![payload, overhead, ...(limit === undefined ? [] : [limit])].every(value => Number.isSafeInteger(value) && value >= 0)) {
    throw new Error("Enter non-negative whole byte counts within the supported range.");
  }
  const available = limit === undefined || overhead > limit ? undefined : limit - overhead;
  const base64 = 4 * Math.ceil(payload / 3);
  const encodings = [
    { label: "Raw", bytes: payload, maxPayload: available },
    { label: "Base64", bytes: base64, maxPayload: available === undefined ? undefined : 3 * Math.floor(available / 4) },
  ];
  return encodings.map(({ label, bytes, maxPayload }) => {
    const total = bytes + overhead;
    if (!Number.isSafeInteger(total)) throw new Error("The estimated message exceeds the supported byte range.");
    return { label, bytes, total, remaining: limit === undefined ? undefined : limit - total, maxPayload };
  });
}
