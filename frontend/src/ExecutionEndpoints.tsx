import { ClipboardCopy } from "lucide-react";
import { endpointRequestFile } from "./endpointRequests";

/** Every endpoint and receiver that the running tasks host, whichever task is selected. */
export default function ExecutionEndpoints({ endpoints, selectedTaskId, onSelectTask, onDownload }: {
  endpoints: any[]; selectedTaskId?: string; onSelectTask?: (taskId: string) => void; onDownload: (blob: Blob, name: string) => void;
}) {
  if (!endpoints.length) return null;
  const receivers = endpoints.filter(endpoint => endpoint.kind === "subscription").length;
  const title = !receivers ? "LIVE ENDPOINTS" : receivers === endpoints.length ? "LIVE EVENT RECEIVERS" : "LIVE ENDPOINTS AND RECEIVERS";
  return <section className={`runtime-endpoints${endpoints.length > 1 ? " several" : ""}`} aria-label="Live endpoints">
    <strong>{title} · {endpoints.length}</strong>
    {endpoints.map(endpoint => {
      const receiver = endpoint.kind === "subscription";
      const requestFile = receiver ? null : endpointRequestFile(endpoint.url, endpoint.methods);
      const extras = <>
        {requestFile && <button type="button" onClick={() => onDownload(new Blob([requestFile], { type: "text/plain" }), "MINA-request.http")}>Download HTTP requests</button>}
        {endpoint.docsUrl && <><a href={endpoint.docsUrl} target="_blank" rel="noopener noreferrer">Open Swagger · {endpoint.docsUrl}</a><button type="button" onClick={async () => {
          try {
            const response = await fetch(endpoint.collectionDownloadUrl);
            if (!response.ok) throw new Error(await response.text());
            onDownload(await response.blob(), "MINA-API.postman_collection.json");
          } catch (error) { alert(`Unable to download Postman collection: ${String(error)}`); }
        }}>Download Postman collection</button></>}
        {endpoint.configuredUrl && endpoint.configuredUrl !== endpoint.url && <small>Configured public URL: {endpoint.configuredUrl}</small>}
      </>;
      return <article key={`${endpoint.taskId}:${endpoint.activityId}`} className={endpoint.taskId === selectedTaskId ? "selected" : undefined}>
        <span>{receiver ? String(endpoint.status || "ready").toUpperCase() : endpoint.methods?.join(", ")} · {endpoint.name}</span>
        {!receiver && <button type="button" title="Copy endpoint URL" onClick={() => navigator.clipboard.writeText(endpoint.url)}><ClipboardCopy/> Copy</button>}
        <code>{endpoint.url}</code>
        {endpoint.taskName && <small className="endpoint-task">Task: {endpoint.taskName} · {endpoint.taskStatus}
          {onSelectTask && endpoint.taskId !== selectedTaskId && <button type="button" onClick={() => onSelectTask(endpoint.taskId)}>Show this task</button>}</small>}
        {receiver && <small>Waiting continuously for events on {endpoint.destination}</small>}
        {!receiver && (endpoints.length > 1 ? <details><summary title="Swagger, Postman collection and HTTP request file">Swagger</summary><div>{extras}</div></details> : extras)}
      </article>;
    })}
  </section>;
}
