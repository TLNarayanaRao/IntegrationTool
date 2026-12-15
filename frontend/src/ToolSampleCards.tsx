import { toolSamples, type ToolSample } from "./toolSamples";

export default function ToolSampleCards({ search, onTry }: { search: string; onTry: (sample: ToolSample) => void }) {
  const query = search.trim().toLowerCase();
  const matches = toolSamples.filter(sample => (sample.name + " " + sample.steps + " " + sample.input).toLowerCase().includes(query));

  if (!matches.length) return <div className="sample-gallery-empty">No tool examples match your search.</div>;
  return <>{matches.map(sample => <article key={sample.tool} className="tool-sample">
    <details>
      <summary>{sample.name}</summary>
      <p>{sample.steps}</p>
      <pre aria-label="Example input">{sample.input}</pre>
      <p><b>Expected result</b> {sample.expected}</p>
      {sample.files?.map(file => <a className="sample-kit-download" key={file.name} download={file.name}
        href={"data:text/plain;charset=utf-8," + encodeURIComponent(file.text)}>Download {file.name}</a>)}
    </details>
    <button type="button" className="try-tool-example" aria-label={"Try Example for " + sample.name}
      onClick={() => onTry(sample)}>Try Example</button>
  </article>)}</>;
}
