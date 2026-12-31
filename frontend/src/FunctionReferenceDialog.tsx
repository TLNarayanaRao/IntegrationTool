import { useDeferredValue, useEffect, useId, useMemo, useRef, useState } from "react";
import ModalLayer from "./ModalLayer";
import { BuiltInExample, XPathTrial, useFunctionHelp } from "./FunctionTrial";
import { mapperFunctionCatalog } from "./mapper-functions";
import { bundledXPathFunctions, functionRank } from "./xpathPalette";
import { type ReferenceEntry, searchFunctions } from "./functionTrialInputs";

type Entry = ReferenceEntry & { signature: string; version?: string; xpath?: ReturnType<typeof bundledXPathFunctions>[number] };

const kinds = [["mapping", "Mapping functions"], ["2.0", "XPath 2.0"], ["1.0", "XPath 1.0"]];
const byName = (entries: Entry[]) => entries.sort((one, two) => one.name.localeCompare(two.name));
const mappingEntries: Entry[] = byName(mapperFunctionCatalog.map(item => ({ key: item.name, name: item.name, category: item.category, description: item.description, signature: item.signature })));
const xpathEntries = (version: string): Entry[] => byName(bundledXPathFunctions(version).map(item => ({
  key: `${version} ${item.name}#${item.args.length}`, name: item.name, category: `XPath ${version} · ${item.category}`, description: item.description,
  signature: `${item.name}(${item.args.join(", ")})${item.signature ? "\n" + item.signature : ""}`, version, xpath: item,
})));
const entriesOf = (kind: string) => kind === "mapping" ? mappingEntries : xpathEntries(kind);

/** Help → Function Reference: find any function by its name or by what it does, and try it without a mapping. */
export default function FunctionReferenceDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null), searchBox = useRef<HTMLInputElement>(null), titleId = useId();
  const [kind, setKind] = useState("mapping"), [search, setSearch] = useState(""), [chosen, setChosen] = useState("");
  const { help } = useFunctionHelp();
  const query = useDeferredValue(search);
  const entries = useMemo(() => entriesOf(kind).map(entry => ({
    ...entry, returns: entry.version ? help?.xpath[entry.version]?.[entry.key.slice(entry.key.indexOf(" ") + 1)]?.returns : help?.builtin[entry.name]?.returns,
  })), [kind, help]);
  const found = useMemo(() => searchFunctions(entries, query, functionRank), [entries, query]);
  // compare() is an XPath function: say so when another kind of function is being searched.
  const elsewhere = useMemo(() => query.trim() ? kinds.filter(([other]) => other !== kind)
    .map(([other, label]) => ({ other, label, count: searchFunctions(entriesOf(other), query, functionRank).length })).filter(item => item.count) : [], [kind, query]);
  const selected = found.find(entry => entry.key === chosen) || found[0];
  const close = () => { dialog.current?.close(); onClose(); };
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    searchBox.current?.focus();
    return () => element?.close();
  }, []);
  return <ModalLayer className="xpath-help-layer">
    <dialog ref={dialog} className="xpath-help-dialog function-reference" aria-labelledby={titleId}
      onKeyDown={event => { if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); close(); } }}
      onCancel={event => { event.preventDefault(); event.stopPropagation(); close(); }}>
      <header className="xpath-help-header">
        <div><small>Find a function and try it with your own values</small><h2 id={titleId}>Function Reference</h2></div>
        <button type="button" onClick={close}>Close</button>
      </header>
      <div className="function-reference-body">
        <div className="function-reference-list">
          <input ref={searchBox} type="search" aria-label="Search functions" placeholder="Name or what it does, for example: round" value={search}
            onChange={event => { setSearch(event.target.value); setChosen(""); }}/>
          <select aria-label="Kind of function" value={kind} onChange={event => { setKind(event.target.value); setChosen(""); }}>
            {kinds.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
          <small role="status">{found.length} of {entries.length} functions</small>
          <div className="function-reference-elsewhere">{elsewhere.map(item => <button key={item.other} type="button"
            onClick={() => { setKind(item.other); setChosen(""); }}>{item.count} in {item.label}</button>)}</div>
          <ul>{found.map(entry => <li key={entry.key}>
            <button type="button" aria-current={entry.key === selected?.key ? "true" : undefined} onClick={() => setChosen(entry.key)}>
              <b>{entry.name}</b><small>{entry.xpath ? `(${entry.xpath.args.join(", ")})` : entry.category}</small>
            </button>
          </li>)}</ul>
        </div>
        <div className="xpath-help-content" tabIndex={0} role="region" aria-label="Function details">
          {selected ? <div key={selected.key}>
            <small>{selected.category}</small>
            <h3>{selected.name}()</h3>
            <p>{selected.description}</p>
            <pre>{selected.signature}</pre>
            {selected.xpath ? <XPathTrial entry={selected.xpath} version={selected.version!}/> : <BuiltInExample name={selected.name} signature={selected.signature}/>}
          </div> : <p>No function matches “{query}”. Try another word or another kind of function.</p>}
        </div>
      </div>
    </dialog>
  </ModalLayer>;
}
