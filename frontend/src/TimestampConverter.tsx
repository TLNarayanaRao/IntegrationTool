import { useId, useState } from "react";
import { Clock, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { convertTimestamp, type TimestampInput } from "./dataToolHelpers";
import "./developer-tools.css";

const formats = {
  iso: { label: "ISO timestamp with offset", example: "2026-12-09T09:15:00.250-07:00" },
  seconds: { label: "Unix seconds", example: "1796832900.250" },
  milliseconds: { label: "Unix milliseconds", example: "1796832900250" },
} as const;

export default function TimestampConverter({ onClose, initialInput }: { initialInput?: string; onClose: () => void }) {
  const title = useId();
  const [format, setFormat] = useState<TimestampInput>("iso");
  const [value, setValue] = useState(initialInput ?? "");
  const [zone, setZone] = useState("UTC");
  const [result, setResult] = useState<(ReturnType<typeof convertTimestamp> & { zoned: string })>();
  const [error, setError] = useState("");

  function reset() { setResult(undefined); setError(""); }
  function convert() {
    reset();
    try {
      const converted = convertTimestamp(value, format);
      let formatter: Intl.DateTimeFormat;
      try { formatter = new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "long", timeZone: zone.trim() }); }
      catch { throw new Error("Enter a time zone such as UTC or America/Phoenix."); }
      setResult({ ...converted, zoned: formatter.format(new Date(Number(converted.milliseconds))) });
    } catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to convert this timestamp."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Clock aria-hidden="true"/><h2 id={title}>Timestamp Converter</h2>
      <button type="button" aria-label="Close Timestamp Converter" onClick={onClose}><X aria-hidden="true"/></button></header>
    <form onSubmit={event => { event.preventDefault(); convert(); }}>
      <main>
        <fieldset>
          <label>Input format<select value={format} onChange={event => { setFormat(event.target.value as TimestampInput); reset(); }}>
            {Object.entries(formats).map(([key, item]) => <option key={key} value={key}>{item.label}</option>)}
          </select></label>
          <label>Timestamp<input autoFocus required value={value} placeholder={formats[format].example}
            onChange={event => { setValue(event.target.value); reset(); }}/></label>
          <label>Display time zone<input required value={zone} list={`${title}-zones`} onChange={event => { setZone(event.target.value); reset(); }}/></label>
          <datalist id={`${title}-zones`}>{["UTC", "America/Phoenix", "America/New_York", "Europe/London", "Asia/Kolkata"].map(item => <option key={item} value={item}/>)}</datalist>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {result && <fieldset>
          <label>UTC ISO timestamp<input readOnly value={result.iso}/></label>
          <label>Unix seconds<input readOnly value={result.seconds}/></label>
          <label>Unix milliseconds<input readOnly value={result.milliseconds}/></label>
          <label>{zone.trim()} time<input readOnly value={result.zoned}/></label>
        </fieldset>}
      </main>
      <footer><button type="button" onClick={onClose}>Close</button><button type="submit" className="primary">Convert</button></footer>
    </form>
  </section></ModalLayer>;
}
