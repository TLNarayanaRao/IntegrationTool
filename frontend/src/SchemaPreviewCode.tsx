import { ChevronDown, ChevronRight } from 'lucide-react';
import { Fragment, useMemo, useState } from 'react';
import { schemaPreviewParts, type PreviewPart } from './schemaDocumentPreview';

export default function SchemaPreviewCode({ text, xml, label, wrap }: {
  text: string; xml: boolean; label: string; wrap: boolean;
}) {
  const document = useMemo(() => schemaPreviewParts(text, xml), [text, xml]);
  const [openDepth, setOpenDepth] = useState(2);
  const [overrides, setOverrides] = useState<Map<number, boolean>>(() => new Map());

  const expandTo = (depth: number) => {
    setOpenDepth(depth);
    setOverrides(new Map());
  };
  const render = (parts: PreviewPart[], depth = 0) => parts.map((part, index) => {
    if (!('children' in part)) return <Fragment key={index}>
      {part.syntax ? <span className={`schema-token-${part.syntax}`}>{part.text}</span> : part.text}
    </Fragment>;
    const open = overrides.get(part.id) ?? depth < openDepth;
    const name = `${open ? 'Collapse' : 'Expand'} ${part.label}`;
    const Icon = open ? ChevronDown : ChevronRight;
    return <Fragment key={index}>
      {!!part.children.length && <button type="button" className="schema-code-fold" aria-label={name} title={name} aria-expanded={open}
        onClick={() => setOverrides(previous => new Map(previous).set(part.id, !open))}><Icon aria-hidden="true"/></button>}
      {render(part.start)}
      {open ? render(part.children, depth + 1) : !!part.children.length && <span className="schema-code-omitted">…</span>}
      {render(part.end)}
    </Fragment>;
  });

  return <div className="schema-preview-code">
    {document?.branchCount ? <div className="schema-preview-actions" aria-label="Code folding" role="group">
      <button type="button" onClick={() => expandTo(Infinity)}>Expand all</button>
      <button type="button" onClick={() => expandTo(0)}>Collapse all</button>
    </div> : !document && <p role="status">Showing plain text for this large or deeply nested document.</p>}
    <pre aria-label={label} tabIndex={0} className={wrap ? 'wrap-lines' : undefined} onKeyDown={event => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'a') {
        event.preventDefault();
        window.getSelection()?.selectAllChildren(event.currentTarget);
      }
    }}><code>{document ? render(document.parts) : text}</code></pre>
  </div>;
}
