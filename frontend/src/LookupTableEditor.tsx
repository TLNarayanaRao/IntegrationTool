import {useEffect, useMemo, useState} from 'react';

type Table = Record<string, unknown>;
const hasKey = (table: Table, key: string) => Object.prototype.hasOwnProperty.call(table, key);

function typedValue(raw: string, type: string) {
  if (type === 'text') return raw;
  if (type === 'boolean' && /^(true|false)$/i.test(raw.trim())) return raw.trim().toLowerCase() === 'true';
  if (type === 'number' && /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(raw.trim())) {
    const n = Number(raw);
    if (Number.isFinite(n) && (!Number.isInteger(n) || Number.isSafeInteger(n))) return n;
  }
  throw new Error(type === 'boolean' ? 'Enter true or false.' : 'Enter a valid number. Keep large identifiers as text.');
}

/** The parts of a combined key, which is stored as a JSON list of text. */
export function keyParts(key: string): string[] {
  if (!key.startsWith('[')) return [];
  try {
    const parts = JSON.parse(key);
    return Array.isArray(parts) && parts.length > 0 && parts.every(part => typeof part === 'string') && JSON.stringify(parts) === key ? parts : [];
  } catch { return []; }
}

export function Entries({name, table, inherited, save, onPending}: {name: string; table: Table; inherited?: Table; save: (table: Table) => void;
  /** What was typed but not added yet; "" when there is nothing. */
  onPending?: (key: string) => void}) {
  const [filter, setFilter] = useState(''), [limit, setLimit] = useState(20);
  const [key, setKey] = useState(''), [value, setValue] = useState(''), [type, setType] = useState('text');
  const [parts,setParts] = useState<string[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [paste, setPaste] = useState(''), [error, setError] = useState('');
  const pending = key || value || paste ? key || 'the entry you typed' : '';
  useEffect(() => { onPending?.(pending); return () => onPending?.(''); }, [pending, onPending]);
  const rows = useMemo(() => Object.entries(table).filter(([k,v]) =>
    !filter || (k + ' ' + JSON.stringify(v)).toLowerCase().includes(filter.toLowerCase())), [table, filter]);
  function clear() {
    setParts([]); setEditing(null); setKey(''); setValue(''); setError('');
  }
  function commit(bulk: boolean) {
    try {
      const entries = bulk ? paste.replace(/\r\n?/g, '\n').split('\n').filter(line=>line !== '').map(line=>line.split('\t')) : [[key, value]];
      if (!entries.length || entries.length > 5000) throw new Error('Enter 1 to 5,000 rows.');
      const next = {...table};
      if (!bulk && editing !== null) delete next[editing];
      entries.forEach(([code, text, ...extra], i) => {
        const prefix = 'Row ' + (i + 1) + ' · ';
        if (!code.trim() || text === undefined || extra.length) throw new Error(prefix + 'Provide a key and one value.');
        if (hasKey(next, code)) throw new Error(prefix + 'This key already exists. Choose Edit to change it.');
        try {
          Object.defineProperty(next, code, {value: typedValue(text, type), enumerable: true, configurable: true, writable: true});
        } catch (e) { throw new Error(prefix + (e as Error).message); }
      });
      if (Object.keys(next).length > 5000) throw new Error('A table layer supports up to 5,000 entries.');
      save(next); clear(); setFilter(''); if (bulk) setPaste('');
    } catch (e) { setError((e as Error).message); }
  }
  return <>
    <div className="lookup-controls">
      <button type="button" onClick={()=>{setParts(parts.length ? [] : [key,'']);setKey('');}}>{parts.length?'Use a single key':'Use multiple keys'}</button>
      {parts.map((part,i)=><label key={i}>Part {i+1}<input value={part} onChange={e=>{
        const next=parts.map((p,index)=>i===index?e.target.value:p);
        setParts(next);setKey(JSON.stringify(next));
      }}/></label>)}
      {!!parts.length && <button type="button" onClick={()=>{setParts([...parts,'']);setKey('');}}>Add key part</button>}
    </div>
    <div className="lookup-controls">
      <label>Key<input readOnly={!!parts.length} value={key} onChange={e=>{setError('');setKey(e.target.value)}}/></label>
      <label>Value<input value={value} onChange={e=>{setError('');setValue(e.target.value)}}/></label>
      <label>Value type<select value={type} onChange={e=>setType(e.target.value)}>
        <option value="text">Text</option><option value="number">Number</option><option value="boolean">Boolean</option>
      </select></label>
      <button type="button" onClick={()=>commit(false)}>{editing === null ? 'Add entry' : 'Update entry'}</button>
      {editing !== null && <button type="button" onClick={clear}>Cancel edit</button>}
    </div>
    <details><summary>Paste two columns from Excel</summary>
      <p>Copy keys and values without headers. All rows use the value type selected above.</p>
      <textarea aria-label="Paste lookup rows" value={paste} onChange={e=>setPaste(e.target.value)} maxLength={1048576}/>
      <button type="button" disabled={editing !== null || !paste} onClick={()=>commit(true)}>Import rows</button>
    </details>
    {error && <p role="alert">{error}</p>}
    <label>Search or test a key<input value={filter} onChange={e=>{setFilter(e.target.value);setLimit(20);}}/></label>
    {filter && <p role="status">{hasKey(table,filter) ? 'Exact match → ' + JSON.stringify(table[filter]) : 'No exact match. Keys are case-sensitive.'}</p>}
    <p>{rows.length} matching entries · <code>{'requireLookup(${input.code}, ' + JSON.stringify(name) + ')'}</code></p>
    <div className="lookup-entries">{rows.slice(0,limit).map(([code,v])=><div key={code}>
      <code>{code}</code><span>{JSON.stringify(v)}{inherited && hasKey(inherited, code) && <small> · overrides {JSON.stringify(inherited[code])}</small>}</span>
      <button type="button" disabled={!['string','number','boolean'].includes(typeof v) || /[\r\n]/.test(code+v)}
        onClick={()=>{setParts(keyParts(code));setKey(code);setValue(String(v));setType(typeof v === 'string'?'text':typeof v);setEditing(code);setError('');}}>Edit</button>
      <button type="button" onClick={()=>{const next={...table};delete next[code];save(next);if (editing===code) clear();}}>Remove</button>
    </div>)}</div>
    {rows.length > limit && <button type="button" onClick={()=>setLimit(limit+20)}>Show 20 more</button>}
  </>;
}
