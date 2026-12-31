import { useMemo, useState } from "react";
import { Terminal, X } from "lucide-react";
import ModalLayer from "./ModalLayer";
import { connectionFor, parseCurl, type CurlRequest } from "./curlCommand";
import "./curl-request.css";

type Connection = { id: string; type: string; name: string; config?: Record<string, any> };

const EXAMPLE = `curl -X POST 'https://api.example.com/orders?region=eu' \\
  -H 'Content-Type: application/json' \\
  -d '{"orderId": 4711}'`;

/** Turns a pasted cURL command into an HTTP request activity and its connection. */
export default function CurlRequestDialog({ taskName, resources, blocked, onAdd, onClose }: {
  taskName: string; resources: Connection[]; blocked: string;
  onAdd: (request: CurlRequest) => void; onClose: () => void;
}) {
  const [text, setText] = useState("");
  const read = useMemo((): { request?: CurlRequest; error?: string } => {
    if (!text.trim()) return {};
    try { return { request: parseCurl(text) }; }
    catch (problem) { return { error: problem instanceof Error ? problem.message : String(problem) }; }
  }, [text]);
  const { request, error } = read;
  const connection = request && connectionFor(request, resources);
  return <ModalLayer onEscape={onClose}><section className="curl-request" role="dialog" aria-modal="true" aria-labelledby="curl-request-title">
    <header><h2 id="curl-request-title"><Terminal aria-hidden="true"/>HTTP Request from cURL</h2>
      <button type="button" aria-label="Close HTTP request from cURL" onClick={onClose}><X aria-hidden="true"/></button></header>
    <main>
      <label>Paste a cURL command from an API guide or a browser
        <textarea value={text} rows={7} spellCheck={false} autoFocus placeholder={EXAMPLE} onChange={event => setText(event.target.value)}/></label>
      {error && <p role="alert">{error}</p>}
      {request && <>
        <dl aria-label="What will be added">
          <dt>Request</dt><dd><b>{request.method}</b> {request.path}{request.query && `?${request.query}`}</dd>
          <dt>Connection</dt><dd>{connection ? `${connection.name} (already in this project)` : `New: ${request.baseUrl}`}{request.authentication !== "None" && ` · ${request.authentication}${request.username ? ` as ${request.username}` : ""}`}</dd>
          {request.headers.length > 0 && <><dt>Headers</dt><dd>{request.headers.map(header => <div key={header.name}>{header.name}{header.value ? `: ${header.value}` : " (value not copied)"}</div>)}</dd></>}
          {request.body !== undefined && <><dt>Body</dt><dd><pre>{request.body}</pre></dd></>}
        </dl>
        {request.notes.length > 0 && <div className="curl-request-notes" role="status"><b>Still to do</b><ul>{request.notes.map(note => <li key={note}>{note}</li>)}</ul></div>}
      </>}
      {blocked && <p role="status">{blocked}</p>}
    </main>
    <footer>
      <button type="button" onClick={onClose}>Cancel</button>
      <button type="button" className="primary" disabled={!request || !!blocked} onClick={() => onAdd(request!)}>Add to {taskName || "task"}</button>
    </footer>
  </section></ModalLayer>;
}
