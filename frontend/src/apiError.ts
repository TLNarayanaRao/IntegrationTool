/** The reason in an error answer. FastAPI sends a text, an object with a message, or a list of
 * problems with one field each; a list or object put into a message would read "[object Object]". */
export function errorText(answer: any, fallback: string): string {
  const reason = (value: any): string => {
    if (typeof value === "string") return value.trim();
    if (Array.isArray(value)) return value.map(reason).filter(Boolean).slice(0, 5).join("; ");
    if (!value || typeof value !== "object") return "";
    const text = reason(value.message) || reason(value.msg) || reason(value.detail) || reason(value.error);
    const field = Array.isArray(value.loc) ? value.loc.filter((part: unknown) => part !== "body").join(".") : "";
    return field && text ? `${field}: ${text}` : text;
  };
  return reason(answer?.detail) || reason(answer?.message) || fallback;
}
