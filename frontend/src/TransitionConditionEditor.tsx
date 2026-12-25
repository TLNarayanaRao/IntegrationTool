import { useEffect, useId, useMemo, useRef, useState } from "react";
import { CirclePlay, X } from "lucide-react";
import { activityGroupVariables, DataSourcePane, mappingCompletionPaths, upstreamActivitySources } from "./ActivityEditor";
import MappingExpressionInput from "./MappingExpressionInput";
import ModalLayer from "./ModalLayer";
import "./dialog-data-pane.css";
import type { Edge, Project, Task } from "./main";

export function insertConditionOperand(value: string, operand: string, start: number, end: number) {
  const text = operand.startsWith("__mina_constant__:") ? operand.slice("__mina_constant__:".length) : operand;
  return { value: value.slice(0, start) + text + value.slice(end), caret: start + text.length };
}

export function renameTransitionReference(condition: string | undefined, id: string, from: string, to: string) {
  const replace = (path: string, previous: string, next: string) =>
    path === previous || path.startsWith(previous + ".") || path.startsWith(previous + "[")
      ? next + path.slice(previous.length) : path;
  return condition?.replace(/"(?:[^"\\]|\\[\s\S])*"|'(?:[^'\\]|\\[\s\S])*'|\$\{([^{}]+)\}/g,
    (token, path?: string) => path ? "${" + replace(replace(path, `activities.${id}.output`, `activities.${to}.output`), from, to) + "}" : token);
}

const sampleContext = JSON.stringify({ last: {}, input: {}, properties: {}, activities: {}, vars: {}, context: {} }, null, 2);
const operators = [" = ", " != ", " > ", " >= ", " < ", " <= ", " and ", " or ", "not()"];

export default function TransitionConditionEditor({ edge, project, task, onClose, onApply }: {
  edge: Edge;
  project: Project;
  task: Task;
  onClose: () => void;
  onApply: (condition: string) => void;
}) {
  const title = useId();
  const [condition, setCondition] = useState(edge.condition || "");
  const [sample, setSample] = useState(sampleContext);
  const [result, setResult] = useState<boolean | string | null>(null);
  const [testing, setTesting] = useState(false);
  const expressionArea = useRef<HTMLDivElement>(null);
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);

  const source = task.activities.find(item => item.id === edge.source);
  const target = task.activities.find(item => item.id === edge.target);
  const properties = useMemo(() => project.properties[project.active_environment] || [],
    [project.properties, project.active_environment]);
  const { sources, variables, paths } = useMemo(() => {
    const schemas = project.schemas.filter(item => !item.library_origin || item.library_origin.public);
    const resources = project.resources.filter(item => !item.library_origin || item.library_origin.public);
    const tasks = project.tasks.filter(item => !item.library_origin || item.library_origin.public);
    const incoming = upstreamActivitySources(source, task, tasks, schemas, resources, true,
      task.library_origin ? [] : project.shared_variables);
    const runtimeVariables = source ? activityGroupVariables(source, task, tasks, schemas, resources) : [];
    return { sources: incoming, variables: runtimeVariables, paths: mappingCompletionPaths(incoming, [
      ...properties.map(item => `properties.${item.key}`),
      ...runtimeVariables.map(item => `vars.${item.name}`),
      "context.taskId", "context.environment", "context.activityId", "context.applicationName", "context.applicationVersion", "context.hostName",
    ]) };
  }, [source, task, project.tasks, project.schemas, project.resources, project.shared_variables, properties]);

  const close = () => { if (condition === (edge.condition || "") || window.confirm("Discard your changes to this condition?")) onClose(); };
  const clearResult = () => {
    pending.current?.abort();
    setResult(null);
    setTesting(false);
  };
  const change = (value: string) => {
    setCondition(value);
    clearResult();
  };
  const insert = (operand: string) => {
    const field = expressionArea.current?.querySelector("textarea");
    if (!field || !operand) return;
    const next = insertConditionOperand(condition, operand, field.selectionStart, field.selectionEnd);
    change(next.value);
    requestAnimationFrame(() => {
      field.focus();
      const cursor = operand === "not()" ? next.caret - 1 : next.caret;
      field.setSelectionRange(cursor, cursor);
    });
  };
  const evaluate = async () => {
    pending.current?.abort();
    const controller = new AbortController();
    pending.current = controller;
    setTesting(true);
    setResult(null);
    try {
      let context: unknown;
      try { context = JSON.parse(sample); }
      catch (error) { throw new Error(`The sample context is not valid JSON. ${(error as Error).message}`); }
      if (!context || typeof context !== "object" || Array.isArray(context)) throw new Error("Enter a JSON object for the sample context.");
      const response = await fetch("/api/conditions/evaluate", {
        method: "POST", signal: controller.signal, headers: { "content-type": "application/json" },
        body: JSON.stringify({ expression: condition, context, custom_functions: project.custom_functions,
          bw_xpath: condition === (edge.condition || "") ? edge.bw_xpath : undefined }),
      });
      const output = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof output.detail === "string" ? output.detail : "Evaluation failed");
      if (!controller.signal.aborted) setResult(output.result);
    } catch (error) {
      if (!controller.signal.aborted) setResult(error instanceof Error ? error.message : "Evaluation failed");
    } finally {
      if (!controller.signal.aborted) setTesting(false);
    }
  };

  return <ModalLayer className="modal-backdrop">
    <div className="runtime-modal transition-condition-dialog" role="dialog" aria-modal="true" aria-labelledby={title}
      onKeyDown={event => {
        if (event.key === "Escape" && !event.defaultPrevented) {
          event.stopPropagation();
          close();
        }
      }}>
      <header><span><b id={title}>Transition condition</b><small>{source?.name} → {target?.name}</small></span>
        <button type="button" aria-label="Close condition editor" onClick={close}><X/></button>
      </header>
      <main className="dialog-data-pane">
        <DataSourcePane properties={properties} sources={sources} customFunctions={project.custom_functions}
          runtimeVariables={variables} onInsert={insert}/>
        <div className="condition-workbench">
          <section>
            <h4>Condition expression</h4>
            <div ref={expressionArea}
              onDragOver={event => {
                if (!event.dataTransfer.types.includes("expression")) return;
                event.preventDefault();
                event.dataTransfer.dropEffect = "copy";
              }}
              onDrop={event => {
                const operand = event.dataTransfer.getData("expression");
                if (!operand) return;
                event.preventDefault();
                insert(operand);
              }}>
              <MappingExpressionInput multiline label="Transition condition expression" value={condition} paths={paths} onChange={change}/>
            </div>
            <div className="condition-functions" aria-label="Condition operators">
              {operators.map(operator => <button key={operator} type="button" onClick={() => insert(operator)}>{operator.trim()}</button>)}
            </div>
            {edge.bw_xpath && <p>Editing this imported condition uses Studio expression syntax.</p>}
          </section>
          <section>
            <h4>Test with sample context</h4>
            <p>Use <code>last</code> for the source activity output and <code>activities</code> for earlier outputs keyed by activity ID.</p>
            <textarea aria-label="Condition sample context" value={sample} onChange={event => { setSample(event.target.value); clearResult(); }} spellCheck={false}/>
            <button type="button" className="evaluate-condition" onClick={() => void evaluate()} disabled={!condition.trim() || testing}><CirclePlay/> {testing ? "Evaluating…" : "Evaluate condition"}</button>
            {result !== null && <output aria-live="polite" className={result === true ? "true" : result === false ? "false" : "error"}>{typeof result === "boolean" ? `Result: ${result}` : result}</output>}
          </section>
        </div>
      </main>
      <footer><button type="button" onClick={close}>Cancel</button>
        <button type="button" className="primary" disabled={!condition.trim()} onClick={() => onApply(condition)}>Apply condition</button>
      </footer>
    </div>
  </ModalLayer>;
}
