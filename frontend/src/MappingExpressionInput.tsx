import { useContext, useEffect, useId, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { argumentSelection, functionSuggestions } from "./functionSuggestions";
import { completeMapping, completionExpected, loopFocusSuggestions, mappingPathSuggestions } from "./mappingCompletion";
import { focusNextMapping } from "./mappingFocus";
import { PropertyContext } from "./PropertyField";

export default function MappingExpressionInput({ value, onChange, onCommit, error = "", paths = [], label = "Mapping expression", multiline = false, placeholder = "Type a data path or function…" }: any) {
  const id = useId();
  const input = useRef<HTMLInputElement & HTMLTextAreaElement>(null);
  const listbox = useRef<HTMLDivElement>(null);
  const [rect, setRect] = useState<DOMRect | null>(null);
  const [open, setOpen] = useState(false), [index, setIndex] = useState(0);
  const [completionSelected, setCompletionSelected] = useState(false);
  const [typed, setTyped] = useState(false);
  useEffect(() => {
    if (!open) return;
    const reposition = (event: Event) => {
      const field = input.current;
      if (!field) return;
      const scroller = event.target instanceof Element ? event.target : null;
      if (scroller && (scroller === field || !scroller.contains(field))) return;
      const next = field.getBoundingClientRect();
      const visible = scroller?.getBoundingClientRect();
      const top = Math.max(0, visible?.top ?? 0);
      const bottom = Math.min(window.innerHeight, visible?.bottom ?? window.innerHeight);
      if (next.bottom <= top || next.top >= bottom) setOpen(false);
      else setRect(next);
    };
    window.addEventListener("scroll", reposition, true); window.addEventListener("resize", reposition);
    return () => { window.removeEventListener("scroll", reposition, true); window.removeEventListener("resize", reposition); };
  }, [open]);
  const text = value == null ? "" : String(value);
  const Input = multiline ? "textarea" : "input";
  useEffect(() => {
    if (!multiline || !input.current) return;
    input.current.style.height = "auto";
    input.current.style.height = `${input.current.scrollHeight}px`;
  }, [text, multiline]);
  useEffect(() => {
    if (!multiline || !input.current?.parentElement) return;
    let previousWidth = -1, frame = 0;
    const observer = new ResizeObserver(entries => {
      const width = entries[0]?.contentRect.width ?? 0;
      if (width === previousWidth) return;
      previousWidth = width;
      cancelAnimationFrame(frame);
      frame = requestAnimationFrame(() => {
        if (!input.current) return;
        input.current.style.height = "auto";
        input.current.style.height = `${input.current.scrollHeight}px`;
      });
    });
    observer.observe(input.current.parentElement);
    return () => { cancelAnimationFrame(frame); observer.disconnect(); };
  }, [multiline]);
  const [caret, setCaret] = useState<number | null>(null);
  const prefix = text.slice(0, caret ?? text.length);
  const token = prefix.match(/(?:\$\{?|)([\p{L}\p{M}\p{So}\u200d\p{N}_:.@#%~\[\]-]+)$/u)?.[1] || "";
  const project = useContext(PropertyContext);
  const properties = useMemo(() => project.properties.map(item => item.key), [project.properties]);
  const focusOptions = open ? loopFocusSuggestions(paths, prefix, completionSelected) : [];
  const functionOptions = open ? functionSuggestions(prefix, { functions: project.functions, properties })
    .filter(option => !focusOptions.some(focus => focus.label === option.insert)) : [];
  const pathOptions = open && token ? mappingPathSuggestions(paths, prefix)
    .filter(path => !focusOptions.some(option => option.label === path) && path !== "." && path !== "..")
    .map(path => ({ label: path, insert: path.endsWith("()") ? path : `\${${path}}` })) : [];
  const options = [...focusOptions, ...pathOptions, ...functionOptions].slice(0, 80);
  // A highlighted suggestion is the one Enter applies. Nothing is highlighted while Enter would keep the text as it is.
  const highlighted = completionSelected || (typed && completionExpected(prefix, paths));
  const activeOption = options.length && highlighted ? Math.min(index, options.length - 1) : -1;
  useEffect(() => {
    const list = listbox.current;
    const option = list?.children[activeOption];
    if (!list || !option) return;
    const viewport = list.getBoundingClientRect();
    const row = option.getBoundingClientRect();
    if (row.bottom > viewport.bottom) list.scrollTop += row.bottom - viewport.bottom;
    else if (row.top < viewport.top) list.scrollTop -= viewport.top - row.top;
  }, [activeOption, open, options.length, rect]);
  const choose = (option: { insert: string; needsArguments?: boolean }) => {
    const current = input.current?.value ?? text;
    const position = Math.min(input.current?.selectionStart ?? current.length, current.length);
    const completed = completeMapping(current.slice(0, position), current.slice(position), option.insert);
    onChange(completed);
    setCaret(null);
    setOpen(false); setIndex(0);
    if(option.needsArguments)requestAnimationFrame(()=>{
      // The call ends where the text after the caret starts.
      const selection=argumentSelection(option.insert);
      const start=completed.length-(current.length-position)-option.insert.length;
      if(selection&&start>=0){input.current?.focus();input.current?.setSelectionRange(start+selection[0],start+selection[1]);setCaret(start+selection[0]);}
    });
    return completed;
  };
  const commitAndAdvance = (raw: string) => {
    setOpen(false);
    if (onCommit?.(raw) === false) { input.current?.focus(); return; }
    const current = input.current;
    if (current) requestAnimationFrame(() => focusNextMapping(current));
  };
  const dropdown = rect && options.length ? (() => {
    const margin = 6;
    const below = window.innerHeight - rect.bottom - margin;
    const above = rect.top - margin;
    const flip = below < 200 && above > below;
    const width = Math.min(Math.max(rect.width, 340), window.innerWidth - 2 * margin);  // Names stay readable beside a narrow field.
    return {
      top: flip ? undefined : rect.bottom, bottom: flip ? window.innerHeight - rect.top : undefined,
      left: Math.max(margin, Math.min(rect.left, window.innerWidth - width - margin)), width,
      maxHeight: Math.max(0, Math.min(200, flip ? above : below)),
    };
  })() : null;
  return <div style={{ position: "relative", flex: 1, minWidth: 0 }}>
    <Input ref={input} data-mapping-input rows={multiline ? 1 : undefined} className={multiline ? "mapping-expression-multiline" : undefined} aria-label={label} spellCheck={false} role="combobox" aria-autocomplete="list" aria-expanded={open && !!options.length}
      aria-activedescendant={activeOption >= 0 ? `${id}-${activeOption}` : undefined}
      aria-controls={id} value={text} placeholder={placeholder} style={{ width: "100%", boxSizing: "border-box" }}
      aria-invalid={!!error} aria-describedby={error ? `${id}-error` : undefined} title={error || text || undefined}
      onFocus={event => { setCompletionSelected(false); setTyped(false); setCaret(event.currentTarget.selectionStart); setRect(input.current?.getBoundingClientRect() || null); setOpen(true); }} onBlur={() => setOpen(false)}
      onSelect={event => setCaret(event.currentTarget.selectionStart)}
      onChange={event => { setCompletionSelected(false); setTyped(true); setRect(input.current?.getBoundingClientRect() || null); setCaret(event.target.selectionStart); onChange(event.target.value); setIndex(0); setOpen(true); }}
      onKeyDown={event => {
        if (multiline && event.key === "Enter" && event.shiftKey) { event.stopPropagation(); return; }
        if (event.ctrlKey && event.code === "Space") { event.preventDefault(); event.stopPropagation(); setCompletionSelected(true); setRect(input.current?.getBoundingClientRect() || null); setCaret(event.currentTarget.selectionStart); setOpen(true); setIndex(0); return; }
        if (event.key === "Escape" && open && options.length) { setOpen(false); event.preventDefault(); event.stopPropagation(); }
        if (event.key === "Enter" && (!open || activeOption < 0)) { event.preventDefault(); event.stopPropagation(); commitAndAdvance(event.currentTarget.value); return; }
        if (!open || !options.length) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") { event.preventDefault(); event.stopPropagation(); setCompletionSelected(true); setIndex(event.key === "ArrowDown" ? (activeOption + 1) % options.length : (activeOption > 0 ? activeOption : options.length) - 1); return; }
        if (event.key === "Enter" || event.key === "Tab") { event.preventDefault(); event.stopPropagation(); const option = options[Math.max(0, activeOption)]; const completed = choose(option); if (event.key === "Enter" && !("needsArguments" in option && option.needsArguments)) commitAndAdvance(completed); }
      }}/>
    {error && <small id={`${id}-error`} className="mapping-validation-error" role="alert">{error}</small>}
    {dropdown && createPortal(<div ref={listbox} id={id} role="listbox" style={{ position: "fixed", ...dropdown, boxSizing: "border-box", zIndex: 100000, overflow: "auto", overflowWrap: "anywhere", background: "var(--panel, #102c3b)", color: "var(--text, #e0edf5)", border: "1px solid #528ba3" }}>
      {options.map((option, i) => <div id={`${id}-${i}`} role="option" aria-selected={i === activeOption} key={`${option.label}-${i}`}
        onMouseDown={event => event.preventDefault()} onClick={() => choose(option)}
        style={{ padding: "6px 8px", cursor: "pointer", background: i === activeOption ? "#246282" : undefined, color: i === activeOption ? "#ffffff" : undefined }}>{option.label}</div>)}
    </div>, document.body)}
  </div>;
}
