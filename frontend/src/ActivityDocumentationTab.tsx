/** Activity Documentation tab. Loaded on demand so the reference text stays out of the ActivityEditor chunk. */
import { useState, type ReactNode } from "react";
import { BookOpen } from "lucide-react";
import FunctionHelpDialog from "./FunctionHelpDialog";
import { mapperFunctionCatalog } from "./mapper-functions";
import { activityDocumentation } from "./activityDocumentation";

const topicPart = (value: unknown) => String(value || "default").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
/** Operation of the activities that are saved without one. */
const onlyOperation: Record<string, string> = { start: "start", end: "end", catch: "catch", timer: "schedule", call_task: "call", http_response: "response" };
/** The help page of an activity; the documentation build makes its ids the same way. */
export const activityTopic = (node: { type: string; config?: { operation?: string; variant?: string } }) =>
  `activity-${topicPart(node.config?.variant || node.type)}-${topicPart(node.config?.operation || onlyOperation[node.type])}`;

type DocumentedField = { key: string; label: string; required?: boolean; help?: string };
type DocumentedContract = { configuration: DocumentedField[]; output: unknown[]; errors: Array<{ type: string; description: string }> };

export default function ActivityDocumentation({ node, contract, inputFields, structure, guidance }: {
  node: any;
  contract: DocumentedContract;
  inputFields: unknown[];
  structure: (title: string, fields: any[]) => ReactNode;
  guidance: ReactNode;
}) {
  const [help,setHelp] = useState<(typeof mapperFunctionCatalog)[number]>();
  const configurationFields = contract.configuration;
  const doc = activityDocumentation[`${node.type}_${node.config?.operation}`] || activityDocumentation[node.type === "rest" ? (node.config?.operation === "invoke" ? "rest_invoke" : "rest_receiver") : ["http", "basic"].includes(node.type) && activityDocumentation[node.config?.operation] ? node.config.operation : node.type] || {
    summary: `Executes the ${node.name} activity on the current task path.`,
    behavior: "Choose resources, schemas and defaults in Configuration. Use Input to map runtime values.",
  };
  return <div className="activity-tab activity-documentation">
    <header><BookOpen/><span><h2>{node.name}</h2><small>{node.type} / {node.config?.operation || "default"}</small></span><a href={`/help/index.html#${activityTopic(node)}`} target="_blank" rel="noreferrer"><BookOpen/> Full activity reference and PDF</a></header>
    <section><h3>Purpose</h3><p>{doc.summary}</p><p>{doc.behavior}</p></section>
    {node.type === "jdbc" && <section className="jdbc-documentation"><h3>Prepared SQL examples</h3><p>Use named parameters in the SQL editor. Each <code>:name</code> is automatically created as a typed field under <b>Input → parameters</b>.</p><pre>{`SELECT id, customer_name, status\nFROM orders\nWHERE status = :status AND created_at >= :fromDate;\n\nUPDATE orders SET status = :status WHERE id = :orderId;`}</pre><p>Choose the JDBC datatype beside every derived parameter. Runtime mappings and constants are converted to that datatype before the prepared statement is executed.</p></section>}
    {configurationFields.length > 0 && <section><h3>Configuration reference</h3>
      <div className="documentation-fields">{configurationFields.map(field =>
        <article key={field.key}><b>{field.label}{field.required && " *"}</b><code>{field.key}</code>
          <p>{field.help || `Sets the ${field.label.toLowerCase()} used by this activity.`}</p></article>)}</div>
    </section>}
    {structure("Input contract", inputFields)}
    {structure("Output contract", contract.output)}
    <section><h3>Errors and runtime policy</h3><div className="documentation-errors">{contract.errors.map((error) => <article key={error.type}><code>{error.type}</code><span>{error.description}</span></article>)}</div><p>Use the Errors tab to choose propagate, continue, or transition handling. The Advanced tab controls automatic payload logging and retry behavior for outbound calls.</p></section>
    <section><h3>Mapping rules</h3><p>Every mappable field accepts a typed constant, an environment property such as <code>{'${properties.connections.http.host}'}</code>, a function expression, or a field selected from the hierarchical execution-path data tree. String constants require matching single or double quotes. Press Enter to validate; invalid mappings appear in dark red.</p></section>
    {guidance}
    <section><h3>Mapping function reference</h3><div className="documentation-fields">{mapperFunctionCatalog.map(definition =>
      <article key={definition.name} onDoubleClick={()=>setHelp(definition)}>
        <b>{definition.signature}</b><code>{definition.category}</code><p>{definition.description}</p>
        <button type="button" onClick={()=>setHelp(definition)} aria-label={`Examples for ${definition.name}`}>View example</button>
      </article>)}</div></section>
    {help && <FunctionHelpDialog {...help} onClose={()=>setHelp(undefined)}/>}
  </div>;
}
