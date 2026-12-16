import {useMemo, useState} from 'react';

type Table = Record<string, unknown>;
type Tables = Record<string, Table>;
type Props = {tables: Tables; disabled: boolean; onSave: (tables: Tables) => void};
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

function Entries({name, table, save}: {name: string; table: Table; save: (table: Table) => void}) {
  const [filter, setFilter] = useState(''), [limit, setLimit] = useState(20);
  const [key, setKey] = useState(''), [value, setValue] = useState(''), [type, setType] = useState('text');
  const [editing, setEditing] = useState<string | null>(null);
  const [paste, setPaste] = useState(''), [error, setError] = useState('');
  const rows = useMemo(() => Object.entries(table).filter(([k,v]) =>
    !filter || (k + ' ' + JSON.stringify(v)).toLowerCase().includes(filter.toLowerCase())), [table, filter]);
  function clear() {
    setEditing(null); setKey(''); setValue(''); setError('');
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
      save(next); clear(); setFilter(''); if (bulk) setPaste('');
    } catch (e) { setError((e as Error).message); }
  }
  return <>
    <div className="lookup-controls">
      <label>Key<input value={key} onChange={e=>setKey(e.target.value)}/></label>
      <label>Value<input value={value} onChange={e=>setValue(e.target.value)}/></label>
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
      <code>{code}</code><span>{JSON.stringify(v)}</span>
      <button type="button" disabled={!['string','number','boolean'].includes(typeof v) || /[\r\n]/.test(code+v)}
        onClick={()=>{setKey(code);setValue(String(v));setType(typeof v === 'string'?'text':typeof v);setEditing(code);setError('');}}>Edit</button>
      <button type="button" onClick={()=>{const next={...table};delete next[code];save(next);if (editing===code) clear();}}>Remove</button>
    </div>)}</div>
    {rows.length > limit && <button type="button" onClick={()=>setLimit(limit+20)}>Show 20 more</button>}
  </>;
}

export default function LookupTableEditor({tables, disabled, onSave}: Props) {
  const names = Object.keys(tables);
  const [selected, setSelected] = useState(''), [draft, setDraft] = useState('');
  const active = names.includes(selected) ? selected : names[0];
  const name = draft.trim();
  const valid = /^[a-z_][\w.-]*$/i.test(name) && !hasKey(tables,name);
  return <fieldset className="lookup-editor" disabled={disabled}>
    <legend>Code translations</legend>
    {disabled && <p>Save or discard your JSON edits first.</p>}
    <div className="lookup-controls">
      {!!names.length && <label>Lookup table<select value={active} onChange={e=>setSelected(e.target.value)}>
        {names.map(n=><option key={n} value={n}>{n}</option>)}
      </select></label>}
      <label>New table name<input placeholder="Countries" value={draft} onChange={e=>setDraft(e.target.value)}/></label>
      <button type="button" disabled={!valid} onClick={()=>{onSave({...tables,[name]:{}});setSelected(name);setDraft('');}}>Create table</button>
    </div>
    {name && !valid && <p role="alert">{hasKey(tables,name) ? 'This table already exists.' : 'Start with a letter or underscore. Use letters, digits, underscores, dots or hyphens.'}</p>}
    {active && <Entries key={active} name={active} table={tables[active]} save={table=>onSave({...tables,[active]:table})}/>}
  </fieldset>;
}
