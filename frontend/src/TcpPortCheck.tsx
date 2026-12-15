import { useEffect, useRef, useState } from "react";
import { ToolDialog } from "./DailyTools";

const outcomes = {
  reachable: "TCP connection succeeded.",
  refused: "The TCP connection was refused.",
  timed_out: "The check timed out.",
  dns_error: "Studio could not resolve the hostname.",
  connection_failed: "Studio could not establish a TCP connection.",
};

type PortResult = {
  host: string;
  port: number;
  status: keyof typeof outcomes;
  address: string | null;
  elapsedMs: number;
};

export default function TcpPortCheck({ onClose, initial }: { initial?: { host: string; port: string }; onClose: () => void }) {
  const [host, setHost] = useState(initial?.host ?? "");
  const [port, setPort] = useState(initial?.port ?? "");
  const [timeout, setTimeoutSeconds] = useState("3");
  const [result, setResult] = useState<PortResult>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  function clear() { setResult(undefined); setMessage(""); }

  async function check() {
    clear();
    setBusy(true);
    const request = new AbortController();
    pending.current = request;
    try {
      const response = await fetch("/api/studio/port-check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ host: host.trim(), port: Number(port), timeout_seconds: Number(timeout) }),
        signal: request.signal,
      });
      const body = await response.json();
      if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Check the host, port, and timeout.");
      setResult(body);
    } catch (error) {
      if (!request.signal.aborted) setMessage((error as Error).message);
    } finally {
      if (!request.signal.aborted) setBusy(false);
    }
  }

  return <ToolDialog title="TCP Port Check" action={busy ? "Checking…" : "Check port"} run={() => void check()}
    onClose={onClose} disabled={busy || !host.trim() || !port || !timeout}>
    <fieldset disabled={busy}>
      <label>Host or IP address<input autoFocus required spellCheck={false} placeholder="broker.example.test"
        maxLength={255} value={host} onChange={event => { setHost(event.target.value); clear(); }}/></label>
      <label>TCP port<input type="number" required min={1} max={65535} step={1} placeholder="443"
        value={port} onChange={event => { setPort(event.target.value); clear(); }}/></label>
      <label>Timeout (seconds)<input type="number" required min={1} max={10} step={1}
        value={timeout} onChange={event => { setTimeoutSeconds(event.target.value); clear(); }}/></label>
      <small>The check connects from the Studio runtime and sends no application data.</small>
    </fieldset>
    {message && <p role="alert">{message}</p>}
    {result && <>
      <p role="status">{outcomes[result.status]}</p>
      <table aria-label="TCP check details"><tbody>
        <tr><th scope="row">Target</th><td>{result.host} · TCP {result.port}</td></tr>
        {result.address && <tr><th scope="row">Connected address</th><td>{result.address}</td></tr>}
        <tr><th scope="row">Check time</th><td>{result.elapsedMs} ms</td></tr>
      </tbody></table>
    </>}
  </ToolDialog>;
}
