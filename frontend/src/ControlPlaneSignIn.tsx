import { useEffect, useRef, useState } from "react";
import "./control-plane-sign-in.css";

type Realm = { id: string; name: string };
type Session = { token: string; expiresAt?: string; name: string };

/** Control Plane credential: an access key, or a directory (LDAP) account.
 * The password is sent once; only the short-lived session token is kept, in
 * memory, and handed to the dialog through `onChange` like an access key. */
export default function ControlPlaneSignIn({ url, caCertificatePath = "", verifyTls = true, value, disabled = false, required = false, onChange }: {
  url: string; caCertificatePath?: string; verifyTls?: boolean; value: string; disabled?: boolean; required?: boolean; onChange: (credential: string) => void;
}) {
  const [mode, setMode] = useState<"key" | "account">("key");
  const [realms, setRealms] = useState<Realm[]>();
  const [realm, setRealm] = useState("");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [session, setSession] = useState<Session>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef<AbortController | null>(null);
  const connection = JSON.stringify({ controlPlaneUrl: url.trim(), caCertificatePath, verifyTls });
  const signedIn = session && session.token === value ? session : undefined;

  // Realms and a half-finished sign-in belong to one Control Plane address.
  useEffect(() => {
    setRealms(undefined); setRealm(""); setPassword(""); setError(""); setBusy(false);
    return () => pending.current?.abort();
  }, [connection]);

  async function post(path: string, body: object, signal: AbortSignal) {
    const response = await fetch(`/api/control-plane/${path}`, { method: "POST", signal,
      headers: { "content-type": "application/json" }, body: JSON.stringify({ ...JSON.parse(connection), ...body }) });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "The Control Plane sign-in failed.");
    return result;
  }
  async function perform(action: (signal: AbortSignal) => Promise<void>) {
    pending.current?.abort();
    const controller = pending.current = new AbortController();
    setBusy(true); setError("");
    try { await action(controller.signal); }
    catch (failure) { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "The Control Plane sign-in failed."); }
    finally { if (!controller.signal.aborted) setBusy(false); }
  }
  const loadRealms = () => perform(async signal => {
    const found: Realm[] = (await post("realms", {}, signal)).realms;
    if (signal.aborted) return;
    setRealms(found); setRealm(found[0]?.id || "");
  });
  const signIn = () => perform(async signal => {
    const result = await post("sign-in", { realm, username: username.trim(), password }, signal);
    if (signal.aborted) return;
    setPassword("");
    setSession({ token: result.token, expiresAt: result.expiresAt, name: result.name || username.trim() });
    onChange(result.token);
  });
  const choose = (next: "key" | "account") => {
    pending.current?.abort();
    setMode(next); setBusy(false); setError(""); setPassword(""); setSession(undefined);
    onChange("");
  };
  const ready = !!realm && !!username.trim() && !!password;

  return <>
    <label>Sign in with<select value={mode} disabled={disabled || busy} onChange={event => choose(event.target.value as "key" | "account")}>
      <option value="key">Access key</option><option value="account">Directory account</option></select></label>
    {mode === "key"
      ? <label>Access key<input type="password" autoComplete="off" required={required} value={value} disabled={disabled} placeholder="Not saved in the project"
          onChange={event => onChange(event.target.value)}/></label>
      : signedIn
        ? <p className="control-plane-session" role="status">Signed in as <b>{signedIn.name}</b>
            {signedIn.expiresAt && ` until ${new Date(signedIn.expiresAt).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}`}{" "}
            <button type="button" disabled={disabled} onClick={() => { setSession(undefined); onChange(""); }}>Use another account</button></p>
        : !realms
          ? <p className="control-plane-session"><button type="button" disabled={disabled || busy || !url.trim()} onClick={() => void loadRealms()}>
              {busy ? "Connecting…" : "Load directories"}</button> <small>Uses the Control Plane URL above.</small></p>
          : !realms.length
            ? <p className="control-plane-session" role="status">This Control Plane has no directory yet. Use an access key, or ask its Admin to add one.</p>
            : <>
                <label>Directory<select value={realm} disabled={disabled || busy} onChange={event => setRealm(event.target.value)}>
                  {realms.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
                <label>Username<input value={username} disabled={disabled || busy} autoComplete="username" spellCheck={false}
                  onChange={event => setUsername(event.target.value)}/></label>
                <label>Password<input type="password" value={password} disabled={disabled || busy} autoComplete="current-password"
                  onChange={event => setPassword(event.target.value)}
                  onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); if (ready) void signIn(); } }}/></label>
                <p className="control-plane-session"><button type="button" disabled={disabled || busy || !ready} onClick={() => void signIn()}>
                  {busy ? "Signing in…" : "Sign in"}</button> <small>Your password is sent once and never saved.</small></p>
              </>}
    {error && <p className="control-plane-session" role="alert">{error}</p>}
  </>;
}
