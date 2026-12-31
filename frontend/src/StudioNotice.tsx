// The result of a Studio action (saved, undone, refused, failed). Runtime log entries stay in the execution console.
import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { AlertTriangle, X } from "lucide-react";
import { latestNotice, type Notice } from "./studioNotices";
import { useFrontStyle } from "./workspaceFront";
import "./studio-notice.css";

export function StudioNotice({ logs }: { logs: readonly Notice[] }) {
  // Kept here because a running job replaces the log entries every second.
  const [shown, setShown] = useState<Notice | undefined>(() => latestNotice(logs));
  const [seen, setSeen] = useState(logs);
  const style = useFrontStyle();
  if (seen !== logs) {
    setSeen(logs);
    const next = latestNotice(logs);
    if (next && next !== latestNotice(seen)) setShown(next);
  }
  const problem = shown?.level === "WARN" || shown?.level === "ERROR";
  useEffect(() => {
    if (!shown) return;
    const timer = window.setTimeout(() => setShown(undefined), problem ? 15000 : 8000);
    return () => window.clearTimeout(timer);
  }, [shown, problem]);
  return <>
    <span className="status-notice" role="status" title={problem ? undefined : shown?.message}>{problem ? "" : shown?.message}</span>
    {problem && createPortal(<div className={`studio-notice ${shown.level === "ERROR" ? "error" : "warning"}`} style={style} role="alert">
      <AlertTriangle aria-hidden="true"/><p>{shown.message}</p>
      <button type="button" aria-label="Close message" title="Close" onClick={() => setShown(undefined)}><X aria-hidden="true"/></button>
    </div>, document.body)}
  </>;
}
