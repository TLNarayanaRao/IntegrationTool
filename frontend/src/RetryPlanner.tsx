import { useId, useState } from "react";
import { Clock, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { planRetries } from "./integrationToolMath";
import "./developer-tools.css";

const fields = [
  { name: "retries", label: "Retries after the first attempt", value: "3", min: 0, max: 30 },
  { name: "timeoutMs", label: "Timeout per attempt (ms)", value: "1000", min: 1 },
  { name: "delayMs", label: "Initial delay (ms)", value: "250", min: 0 },
  { name: "maxDelayMs", label: "Maximum delay (ms)", value: "2000", min: 0 },
  { name: "deadlineMs", label: "Overall deadline (ms)", value: "", min: 0, optional: true },
] as const;
const time = (value: number) => `${value.toLocaleString()} ms`;

export default function RetryPlanner({ onClose, initial }: { initial?: Record<typeof fields[number]["name"], string>; onClose: () => void }) {
  const title = useId();
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries(fields.map(field => [field.name, initial?.[field.name] ?? field.value])));
  const [backoff, setBackoff] = useState<"fixed" | "exponential">("exponential");
  const [plan, setPlan] = useState<ReturnType<typeof planRetries>>();
  const [error, setError] = useState("");

  function reset() { setPlan(undefined); setError(""); }
  function calculate() {
    reset();
    try { setPlan(planRetries({ retries: Number(values.retries), timeoutMs: Number(values.timeoutMs),
      delayMs: Number(values.delayMs), maxDelayMs: Number(values.maxDelayMs), backoff,
      deadlineMs: values.deadlineMs ? Number(values.deadlineMs) : undefined })); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to calculate this plan."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Clock aria-hidden="true"/><h2 id={title}>Retry Planner</h2>
      <button type="button" aria-label="Close Retry Planner" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => { event.preventDefault(); calculate(); }}>
      <main>
        <fieldset>
          <label>Backoff<select value={backoff} onChange={event => { setBackoff(event.target.value === "fixed" ? "fixed" : "exponential"); reset(); }}>
            <option value="exponential">Exponential (2× per retry)</option><option value="fixed">Fixed delay</option>
          </select></label>
          {fields.map(field => <label key={field.name}>{field.label}<input type="number" min={field.min}
            max={"max" in field ? field.max : 86400000} step="1" value={values[field.name]}
            required={!("optional" in field)} placeholder={"optional" in field ? "Optional" : undefined}
            onChange={event => { setValues(previous => ({ ...previous, [field.name]: event.target.value })); reset(); }}/></label>)}
        </fieldset>
        <small>Estimates assume each attempt uses its full timeout. Delays are capped at the maximum entered.</small>
        {error && <p role="alert">{error}</p>}
        {plan && <>
          <p role="status">Total time {time(plan.elapsedMs)}{plan.remainingMs === undefined ? "" : plan.remainingMs < 0
            ? ` · ${time(-plan.remainingMs)} over the deadline` : ` · ${time(plan.remainingMs)} left before the deadline`}</p>
          <table aria-label="Retry timeline">
            <thead><tr><th scope="col">Attempt</th><th scope="col">Wait before</th><th scope="col">Starts at</th><th scope="col">Ends at</th></tr></thead>
            <tbody>{plan.attempts.map(attempt => <tr key={attempt.attempt}><th scope="row">{attempt.attempt}</th>
              <td>{time(attempt.waitMs)}</td><td>{time(attempt.startMs)}</td><td>{time(attempt.endMs)}</td></tr>)}</tbody>
          </table>
        </>}
      </main>
      <footer><button type="button" onClick={onClose}>Close</button><button type="submit" className="primary">Calculate</button></footer>
    </form>
  </section></ModalLayer>;
}
