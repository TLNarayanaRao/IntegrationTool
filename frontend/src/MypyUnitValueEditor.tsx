import {useId, useState} from 'react';

export type JsonObject = Record<string, unknown>;
export const isObject = (value: unknown): value is JsonObject =>
  value !== null && typeof value === 'object' && !Array.isArray(value);

const valueTypes = ['text', 'number', 'boolean', 'null', 'object', 'array'] as const;
type ValueType = typeof valueTypes[number];
const defaults: Record<ValueType, unknown> = {text: '', number: 0, boolean: false, null: null, object: {}, array: []};

function valueType(value: unknown): ValueType {
  if (value === null) return 'null';
  if (Array.isArray(value)) return 'array';
  if (isObject(value)) return 'object';
  if (typeof value === 'number' || typeof value === 'boolean') return typeof value as 'number' | 'boolean';
  return 'text';
}

function FieldName({name, siblings, change}: {name: string; siblings: string[]; change: (name: string) => void}) {
  return <input aria-label="Field name" defaultValue={name} onChange={event => event.target.setCustomValidity('')}
    onBlur={event => {
      const next = event.currentTarget.value;
      if (next === name) return;
      if (siblings.includes(next)) {
        event.currentTarget.value = name;
        event.currentTarget.setCustomValidity('This object already has a field with that name.');
        event.currentTarget.reportValidity();
        return;
      }
      change(next);
    }} onKeyDown={event => {if (event.key === 'Enter') event.currentTarget.blur();}}/>;
}

/** JSON whose numbers survive: one with more digits than the browser keeps is refused instead of being changed silently. */
export function parseTestJson(text: string): unknown {
  return (JSON.parse as any)(text, (_key: string, value: unknown, context?: {source?: string}) => {
    if (typeof value === 'number' && (!Number.isFinite(value) || Number.isInteger(value) && !Number.isSafeInteger(value)))
      throw new Error(`the number ${context?.source ?? value} is too long to keep every digit. Put it in quotes to use it as text.`);
    return value;
  });
}

/** A whole value as text, so a message copied from a log or an API does not have to be entered field by field. */
function JsonText({label, value, objectOnly, change}: {label: string; value: unknown; objectOnly: boolean; change: (value: unknown) => void}) {
  const [text, setText] = useState(() => JSON.stringify(value ?? null, null, 2));
  const [error, setError] = useState('');
  // The value this text stands for. Another value (an item above was removed, another type was chosen) replaces the text.
  const current = JSON.stringify(value ?? null);
  const [applied, setApplied] = useState(current);
  if (applied !== current) { setApplied(current); setText(JSON.stringify(value ?? null, null, 2)); setError(''); }
  return <>
    <textarea className="mypyunit-json" rows={Math.min(14, Math.max(4, text.split('\n').length))} spellCheck={false} aria-label={`${label} JSON`} aria-invalid={!!error}
      value={text} onChange={event => {
        const next = event.target.value;
        setText(next);
        let parsed: unknown;
        try { parsed = parseTestJson(next); } catch (failure) { setError(`Not applied yet: ${(failure as Error).message}`); return; }
        if (objectOnly && !isObject(parsed)) { setError('Not applied yet: enter a JSON object, for example {"id": 1}.'); return; }
        setError('');
        setApplied(JSON.stringify(parsed));
        change(parsed);
      }}/>
    {error && <small role="alert">{error}</small>}
  </>;
}

export default function MypyUnitValueEditor({label, value, change, objectOnly = false}: {
  label: string; value: unknown; change: (value: unknown) => void; objectOnly?: boolean;
}) {
  const id = useId();
  const kind = valueType(value);
  const [expanded, setExpanded] = useState(false);
  const [asText, setAsText] = useState(false);
  const object = isObject(value) ? value : {};
  const items: unknown[] = Array.isArray(value) ? value : [];
  const fields = Object.keys(object);
  const composite = kind === 'object' || kind === 'array';
  return <div className="mypyunit-value">
    <div className="mypyunit-fields">
      <label htmlFor={id}>{label}</label>
      {!objectOnly && <select id={id} aria-label={label + ' type'} value={kind} onChange={event => {
        change(defaults[event.target.value as ValueType]);
      }}>{valueTypes.map(type => <option key={type} value={type}>{type}</option>)}</select>}
      {kind === 'text' && <textarea rows={2} aria-label={label + ' text'} value={String(value ?? '')} onChange={event => change(event.target.value)}/>}
      {kind === 'number' && <input type="number" step="any" aria-label={label + ' number'} key={String(value)} defaultValue={Number(value)}
        onBlur={event => {
          const input = event.currentTarget;
          if (Number.isFinite(input.valueAsNumber)) change(input.valueAsNumber);
          else input.value = String(value);
        }} onKeyDown={event => {if (event.key === 'Enter') event.currentTarget.blur();}}/>}
      {kind === 'boolean' && <select aria-label={label + ' boolean'} value={String(value)} onChange={event => change(event.target.value === 'true')}>
        <option value="false">false</option><option value="true">true</option>
      </select>}
      {composite && <button id={objectOnly ? id : undefined} type="button" aria-expanded={expanded && !asText} onClick={() => {setAsText(false); setExpanded(asText || !expanded);}}>
        {expanded && !asText ? 'Collapse' : 'Edit'} {kind === 'object' ? `fields (${fields.length})` : `items (${items.length})`}
      </button>}
      {(composite || asText) && <button type="button" aria-pressed={asText} onClick={() => setAsText(!asText)}>{asText ? 'Close JSON' : 'Edit as JSON'}</button>}
    </div>
    {asText && <JsonText label={label} value={value} objectOnly={objectOnly} change={change}/>}
    {expanded && !asText && kind === 'object' && <div className="mypyunit-value-children">
      {fields.map(name => <div className="mypyunit-value-row" key={name}>
        <FieldName name={name} siblings={fields} change={next => change(Object.fromEntries(Object.entries(object).map(([key, item]) => [key === name ? next : key, item])))}/>
        <MypyUnitValueEditor label={name || '(empty field name)'} value={object[name]} change={next => change({...object, [name]: next})}/>
        <button type="button" aria-label={`Remove field ${name}`} onClick={() => change(Object.fromEntries(Object.entries(object).filter(([key]) => key !== name)))}>Remove</button>
      </div>)}
      <button type="button" onClick={() => {
        let number = 1;
        while (fields.includes(`field${number}`)) number++;
        change({...object, [`field${number}`]: ''});
      }}>Add field</button>
    </div>}
    {expanded && !asText && kind === 'array' && <div className="mypyunit-value-children">
      {items.map((item, index) => <div className="mypyunit-value-row" key={index}>
        <MypyUnitValueEditor label={`Item ${index + 1}`} value={item} change={next => change(items.map((entry, i) => i === index ? next : entry))}/>
        <button type="button" aria-label={`Remove item ${index + 1}`} onClick={() => change(items.filter((_, i) => i !== index))}>Remove</button>
      </div>)}
      <button type="button" onClick={() => change([...items, ''])}>Add item</button>
    </div>}
  </div>;
}
