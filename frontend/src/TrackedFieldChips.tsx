import type { TrackedFieldValue } from "./trackedFields";
import "./tracked-fields.css";

/** Business keys recorded for a job (Run result, Debug state, execution history). */
export default function TrackedFieldChips({ fields, label = "Business keys" }: { fields?: TrackedFieldValue[] | null; label?: string }) {
  if (!fields?.length) return null;
  return <section className="tracked-field-values" aria-label={label}>
    <b>{label.toUpperCase()}</b>
    <ul>{fields.map((field, index) => <li key={`${field.taskId || ""}:${field.name}:${index}`}
      title={field.masked ? "Masked: only a digest and the last characters are kept" : field.truncated ? "Value shortened to 200 characters" : undefined}
      className={field.masked ? "masked" : undefined}>
      <span>{field.name}</span><code>{field.value}{field.truncated ? "…" : ""}</code>
    </li>)}</ul>
  </section>;
}
