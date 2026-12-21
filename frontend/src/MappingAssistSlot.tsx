import { Suspense, lazy, type MouseEvent } from "react";
import { Plus } from "lucide-react";
import type { AssistChange, AssistSource, MappingAssistProps } from "./MappingAssist";
import "./mapping-assist.css";

// The assistant is loaded on first use so the activity-editor chunk stays small.
const MappingAssist = lazy(() => import("./MappingAssist"));

export type { AssistChange, AssistSource };

type SourceField = { key: string; type?: string; repeating?: boolean; label?: string };
type SourceEntry = { activity: { name?: string; id?: string }; reference?: string; fields?: SourceField[] };
const repeatingType = (type = "") => /\[\]|array/i.test(type);

/** Every source field and structure, with repeating and group flags, as `${…}` references. */
export function mappingAssistSources(sources: SourceEntry[] = [], reference: (name: string) => string,
  extra: Array<{ prefix: string; fields: SourceField[] }> = []): AssistSource[] {
  const output: AssistSource[] = [];
  const seen = new Set<string>();
  const add = (prefix: string, fields: SourceField[] = []) => {
    const keys = new Map(fields.map(field => [field.key, field]));
    const parents = new Set<string>();
    for (const field of fields) {
      const parts = field.key.split(".").filter(Boolean);
      for (let index = 1; index < parts.length; index += 1) parents.add(parts.slice(0, index).join("."));
    }
    for (const path of [...new Set([...parents, ...keys.keys()])].sort()) {
      const field = keys.get(path);
      const expression = "${" + prefix + "." + path + "}";
      if (!path || seen.has(expression)) continue;
      seen.add(expression);
      output.push({ expression, label: `${prefix}.${path}`, type: field?.type || "object",
        repeating: !!field?.repeating || repeatingType(field?.type), group: parents.has(path) });
    }
  };
  for (const entry of extra) add(entry.prefix, entry.fields);
  for (const source of sources) add(source.reference || reference(source.activity.name || source.activity.id || "Activity"), source.fields || []);
  return output;
}

export function MappingAssistTrigger({ label, open, onToggle }: { label: string; open: boolean; onToggle: () => void }) {
  return <button type="button" className={`mapping-assist-trigger ${open ? "open" : ""}`} aria-expanded={open}
    aria-label={`Mapping actions for ${label}`} title="Map, add a condition, loop or function (right-click for more)"
    onClick={(event: MouseEvent) => { event.stopPropagation(); onToggle(); }}
    onContextMenu={event => event.stopPropagation()}><Plus aria-hidden="true"/></button>;
}

export function MappingAssistPanel(props: MappingAssistProps) {
  return <Suspense fallback={<div className="mapping-assist-loading" role="status">Loading mapping assistant…</div>}>
    <MappingAssist {...props}/>
  </Suspense>;
}
