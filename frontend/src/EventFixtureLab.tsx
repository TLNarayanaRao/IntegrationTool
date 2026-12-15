import { useId, useState } from "react";
import { Download, Radio, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { createCloudEventFixture, fixtureHttpRequest, type EventMetadata, type EventMode } from "./cloudEventFixture";
import { newStudioId } from "./studioObjectName";
import "./developer-tools.css";

export default function EventFixtureLab({ onClose, onDownload, initialInput }: {
  initialInput?: string;
  onClose: () => void;
  onDownload: (blob: Blob, filename: string) => void;
}) {
  const title = useId();
  const [metadata, setMetadata] = useState<EventMetadata>(() => ({ id: newStudioId(), source: "/orders", type: "com.example.order.created" }));
  const [data, setData] = useState(initialInput ?? '{\n  "orderId": "order-1001"\n}');
  const [mode, setMode] = useState<EventMode>("structured");
  const [fixture, setFixture] = useState<ReturnType<typeof createCloudEventFixture>>();
  const [error, setError] = useState("");
  const selected = fixture?.[mode];
  const request = selected && fixtureHttpRequest(selected);

  function resetPreview() {
    setFixture(undefined);
    setError("");
  }

  function updateMetadata(field: keyof EventMetadata, value: string) {
    setMetadata(previous => ({ ...previous, [field]: value }));
    resetPreview();
  }

  function generate() {
    resetPreview();
    try { setFixture(createCloudEventFixture(metadata, data)); }
    catch (reason) { setError(reason instanceof Error ? reason.message : "Unable to generate this fixture."); }
  }

  return <ModalLayer><section className="developer-tool-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
    <header><Radio aria-hidden="true"/><h2 id={title}>Event Fixture Lab</h2>
      <button type="button" aria-label="Close Event Fixture Lab" onClick={onClose}><X aria-hidden="true"/></button>
    </header>
    <form onSubmit={event => { event.preventDefault(); generate(); }}>
      <main>
        <fieldset>
          <label>Event type<input autoFocus required value={metadata.type} maxLength={256} onChange={event => updateMetadata("type", event.target.value)}/></label>
          <label>Source<input required value={metadata.source} maxLength={256} onChange={event => updateMetadata("source", event.target.value)}/></label>
          <label>Event ID<input required value={metadata.id} maxLength={256} onChange={event => updateMetadata("id", event.target.value)}/></label>
          <label>Subject<input value={metadata.subject || ""} maxLength={256} onChange={event => updateMetadata("subject", event.target.value)} placeholder="Optional"/></label>
          <label className="developer-tool-wide">Event data (JSON)<textarea rows={5} value={data} onChange={event => { setData(event.target.value); resetPreview(); }}/>
            <small>Leave blank for a metadata-only event.</small></label>
        </fieldset>
        <button type="button" onClick={() => updateMetadata("id", newStudioId())}>Generate new ID</button>
        {error && <p role="alert">{error}</p>}
        {request !== undefined && <>
          <label>HTTP content mode<select value={mode} onChange={event => setMode(event.target.value === "binary" ? "binary" : "structured")}>
            <option value="structured">Structured (event envelope)</option><option value="binary">Binary (metadata in HTTP headers)</option>
          </select></label>
          <label>Request fixture<textarea readOnly rows={9} value={request} spellCheck={false}/></label>
          <small>Replace the endpoint with your test listener in the exported request file.</small>
        </>}
      </main>
      <footer>
        <button type="button" onClick={onClose}>Close</button>
        {fixture && <button type="button" onClick={() => onDownload(new Blob([fixture.structured.body], { type: "application/json" }), "cloudevent.json")}>
          <Download aria-hidden="true"/> Event JSON</button>}
        {request !== undefined && <button type="button" onClick={() => onDownload(new Blob([request], { type: "text/plain" }), `cloudevent-${mode}.http`)}>
          <Download aria-hidden="true"/> HTTP request file</button>}
        <button type="submit" className="primary">Preview event</button>
      </footer>
    </form>
  </section></ModalLayer>;
}
