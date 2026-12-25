import { useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import type { SchemaFormat, SchemaModel } from "./model";
import { suggestions, tokens, type Suggestion } from "./sourceAssist";

const LINE = 20, COLORED = 300_000;

/** A code field with line numbers, colors and, for a schema, suggestions at the cursor. */
export default function CodeBox({ value, onChange, format, label, marks = [], jump, model, placeholder, readOnly }: {
  value: string; onChange?: (value: string) => void; format: SchemaFormat; label: string; marks?: number[]; jump?: { line: number; at: number }; model?: SchemaModel; placeholder?: string; readOnly?: boolean;
}) {
  const input = useRef<HTMLTextAreaElement>(null), back = useRef<HTMLPreElement>(null), rail = useRef<HTMLDivElement>(null), list = useRef<HTMLDivElement>(null);
  const [offer, setOffer] = useState<{ items: Suggestion[]; index: number; left: number; top: number } | null>(null);
  const caret = useRef<number | null>(null);
  const lines = useMemo(() => value.split("\n").length, [value]);
  const colored = useMemo(() => value.length > COLORED ? undefined : tokens(value, format), [value, format]);
  const sync = () => {
    const field = input.current;
    if (!field) return;
    if (back.current) back.current.style.transform = `translate(${-field.scrollLeft}px, ${-field.scrollTop}px)`;
    if (rail.current) rail.current.style.transform = `translateY(${-field.scrollTop}px)`;
  };
  useLayoutEffect(() => {
    if (caret.current !== null) { input.current?.setSelectionRange(caret.current, caret.current); caret.current = null; }
    sync();
  }, [value]);
  useEffect(() => {
    const field = input.current;
    if (!jump || !field) return;
    const rows = field.value.split("\n"), start = rows.slice(0, jump.line - 1).join("\n").length + (jump.line > 1 ? 1 : 0);
    field.focus();
    field.setSelectionRange(start, start + (rows[jump.line - 1] || "").length);
    field.scrollTop = Math.max(0, (jump.line - 6) * LINE);
    field.scrollLeft = 0;
    sync();
  }, [jump]);
  useEffect(() => { list.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" }); }, [offer]);

  const suggest = (asked: boolean) => {
    const field = input.current;
    if (!field || !model || field.selectionStart !== field.selectionEnd) { setOffer(null); return; }
    const position = field.selectionStart, items = suggestions(format, field.value, position, model, asked);
    if (!items.length) { setOffer(null); return; }
    const before = field.value.slice(0, position), row = before.split("\n").length, column = before.slice(before.lastIndexOf("\n") + 1).replace(/\t/g, "  ").length;
    const width = parseFloat(getComputedStyle(field).fontSize) * .6;
    const below = row * LINE - field.scrollTop + 12, room = field.clientHeight;
    setOffer({ items, index: 0, left: Math.max(0, Math.min(column * width - field.scrollLeft + 12, field.clientWidth - 320)), top: below + 200 > room ? Math.max(0, below - LINE - Math.min(200, items.length * 28 + 8)) : below });
  };
  const accept = (item: Suggestion) => {
    const field = input.current!;
    caret.current = item.caret;
    setOffer(null);
    onChange?.(field.value.slice(0, item.from) + item.insert + field.value.slice(item.to));
    field.focus();
  };
  const keyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (offer) {
      if (event.key === "ArrowDown" || event.key === "ArrowUp") {
        event.preventDefault();
        setOffer({ ...offer, index: (offer.index + (event.key === "ArrowDown" ? 1 : -1) + offer.items.length) % offer.items.length });
        return;
      }
      if (event.key === "Enter" || event.key === "Tab") { event.preventDefault(); event.stopPropagation(); accept(offer.items[offer.index]); return; }
      if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); setOffer(null); return; }
    }
    if (event.key === " " && event.ctrlKey) { event.preventDefault(); suggest(true); return; }
    if (event.key === "Enter" && !readOnly && !event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey) {
      // Keep the indentation of the current line.
      const field = event.currentTarget, before = field.value.slice(0, field.selectionStart), indent = before.slice(before.lastIndexOf("\n") + 1).match(/^[ \t]*/)![0];
      const deeper = /[{[]\s*$/.test(before) || format === "xsd" && /<[^/!?][^<>]*[^/]>$/.test(before) ? "  " : "";
      if (!indent && !deeper) return;
      event.preventDefault();
      caret.current = before.length + 1 + indent.length + deeper.length;
      onChange?.(before + "\n" + indent + deeper + field.value.slice(field.selectionEnd));
    }
  };
  return <div className="xs-code" style={{ "--rail": `${Math.max(3, String(lines).length + 1)}ch` } as React.CSSProperties}>
    <div className="xs-code-rail" aria-hidden="true"><div ref={rail}>
      {marks.map((line, index) => <i key={index} style={{ top: (line - 1) * LINE + 12 }}/>)}
      <pre>{Array.from({ length: lines }, (_, index) => index + 1).join("\n")}</pre>
    </div></div>
    <div className="xs-code-body">
      {colored && <pre ref={back} aria-hidden="true">{colored.map((token, index) => token.kind ? <span key={index} className={`xs-${token.kind}`}>{token.text}</span> : token.text)}{"\n"}</pre>}
      <textarea ref={input} className={colored ? "xs-clear" : ""} aria-label={label} value={value} readOnly={readOnly} placeholder={placeholder} spellCheck={false} autoCapitalize="off" autoComplete="off" wrap="off"
        onScroll={() => { sync(); if (offer) setOffer(null); }} onKeyDown={keyDown} onBlur={() => setOffer(null)} onClick={() => setOffer(null)}
        onChange={event => { onChange?.(event.target.value); const typed = (event.nativeEvent as InputEvent).data; if (typed && /[\w<"/: .$-]/.test(typed)) requestAnimationFrame(() => suggest(false)); else setOffer(null); }}/>
      {offer && <div className="xs-offer" ref={list} role="listbox" aria-label="Suggestions" style={{ left: offer.left, top: offer.top }}>
        {offer.items.map((item, index) => <div role="option" aria-selected={index === offer.index} key={item.label + index} onMouseDown={event => { event.preventDefault(); accept(item); }}><b>{item.label}</b><span>{item.hint}</span></div>)}
      </div>}
    </div>
  </div>;
}
