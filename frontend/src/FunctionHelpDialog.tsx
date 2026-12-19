import {useEffect, useId, useRef, useState, type ReactNode} from 'react';
import ModalLayer from './ModalLayer';
import samples from './mapper-function-examples.json';
import { functionBindingSupport } from './mapper-functions';
import { builtInTrialRequest, trialResult } from './mapperEditorTools';

type Sample = {args:unknown[]; result:unknown; variable?:boolean; lookupTables?:unknown};

function TryBuiltIn({name, example}: {name:string; example:Sample}) {
  const [input, setInput] = useState(() => JSON.stringify(example.args)), [output, setOutput] = useState(''), [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const run = async () => {
    setError(''); setOutput('');
    const prepared = builtInTrialRequest(name, input, example.lookupTables);
    if ('error' in prepared) { setError(prepared.error); return; }
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      const response = await fetch('/api/mapper/test', {method: 'POST', signal: controller.signal,
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify(prepared.body)});
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Function evaluation failed.');
      if (!controller.signal.aborted) setOutput(trialResult(result));
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Function evaluation failed.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };
  return <>
    <h3>Try it</h3>
    <p>Edit the argument values (a JSON array in signature order) and evaluate them with the mapping engine.</p>
    <label className="function-help-input">JSON argument array
      <textarea rows={3} value={input} disabled={busy} spellCheck={false} onChange={event => {
        setInput(event.target.value); setOutput(''); setError('');
      }}/>
    </label>
    <button type="button" disabled={busy} onClick={() => void run()}>{busy ? 'Evaluating…' : 'Evaluate'}</button>
    {error && <p role="alert">{error}</p>}
    {output && <div role="status"><h3>Result</h3><pre>{output}</pre></div>}
  </>;
}

function BuiltInExample({name, signature}: {name:string; signature:string}) {
  const example = (samples as Record<string, Sample>)[name];
  if (!example) return null;
  const labels = signature.slice(signature.indexOf('(')+1,signature.lastIndexOf(')')).split(',').map(label=>label.trim().replace(/\?$/,''));
  const type = (value:unknown) => value === null ? 'null' : Array.isArray(value) ? 'array' : typeof value;
  return <>
    <h3>Sample inputs</h3>
    {example.args.length ? <dl>{example.args.map((value,index)=><div key={index}>
      <dt>{labels[index] || 'Argument '+(index+1)} ({type(value)})</dt>
      <dd><pre>{JSON.stringify(value,null,2)}</pre></dd>
    </div>)}</dl> : <p>This function takes no arguments.</p>}
    {signature.includes('?') && <p>A question mark marks an optional argument.</p>}
    {example.lookupTables !== undefined && <><h3>Sample lookup tables</h3><pre>{JSON.stringify(example.lookupTables,null,2)}</pre></>}
    <h3>Example expression</h3>
    <pre>{name+'('+example.args.map(arg=>JSON.stringify(arg)).join(', ')+')'}</pre>
    <h3>{example.variable ? 'Example result' : 'Expected result'} ({type(example.result)})</h3>
    <pre>{JSON.stringify(example.result,null,2)}</pre>
    {example.variable && <p>The result varies each time the function runs.</p>}
    <h3>XSLT bindings</h3>
    <p>{functionBindingSupport(name)}</p>
    <TryBuiltIn name={name} example={example}/>
  </>;
}

export default function FunctionHelpDialog({name, category, description, signature, onClose, children}: {
  name: string;
  category: string;
  description: string;
  signature: string;
  onClose: () => void;
  children?: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const titleId = useId();
  const close = () => {
    dialog.current?.close();
    onClose();
  };
  useEffect(() => {
    const element = dialog.current;
    element?.showModal();
    return () => element?.close();
  }, []);

  return <ModalLayer className="xpath-help-layer">
    <dialog ref={dialog} className="xpath-help-dialog" aria-labelledby={titleId}
      onClick={event=>event.stopPropagation()} onDoubleClick={event=>event.stopPropagation()}
      onKeyDown={event => {
        if (event.key !== 'Escape') return;
        event.preventDefault();
        event.stopPropagation();
        close();
      }}
      onCancel={event => {event.preventDefault(); event.stopPropagation(); close();}}>
      <header className="xpath-help-header">
        <div><small>{category}</small><h2 id={titleId}>{name}()</h2></div>
        <button type="button" onClick={close}>Close</button>
      </header>
      <div className="xpath-help-content" tabIndex={0} role="region" aria-label="Function reference">
        <p>{description}</p>
        <h3>Signature</h3>
        <pre>{signature}</pre>
        {children ?? <BuiltInExample name={name} signature={signature}/>}
      </div>
    </dialog>
  </ModalLayer>;
}

type ProjectFunction = {name: string; parameters: string[]; expression: string};

export function ProjectFunctionExample({definition, functions}: {definition: ProjectFunction; functions: ProjectFunction[]}) {
  const {name, parameters, expression} = definition;
  const [input, setInput] = useState(() => JSON.stringify(parameters.map(() => null))), [output, setOutput] = useState(''), [error, setError] = useState('');
  const request = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => () => request.current?.abort(), []);
  const run = async () => {
    setError('');
    setOutput('');
    let args;
    try { args = JSON.parse(input); }
    catch { setError('Enter a valid JSON array of argument values.'); return; }
    if (!Array.isArray(args) || args.length !== parameters.length) {
      setError(`Enter exactly ${parameters.length} argument value(s) in signature order.`);
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    try {
      const source = `custom:${name}(${parameters.map((_, i) => '${input[' + (i + 1) + ']}').join(', ')})`;
      const response = await fetch('/api/mapper/test', {
        method: 'POST',
        signal: controller.signal,
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({inputJson: input, mappings: [{target: 'result', source}], options: {customFunctions: functions, nullPolicy: 'keep'}}),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail || 'Function evaluation failed.');
      if (!controller.signal.aborted) setOutput(result.outputText);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Function evaluation failed.');
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };
  return <>
    <h3>Function body</h3>
    <pre>{expression}</pre>
    <h3>Try sample inputs</h3>
    <p>Enter argument values in signature order and evaluate the function.</p>
    <label className="function-help-input">JSON argument array
      <textarea rows={3} value={input} disabled={busy} onChange={event => {
        setInput(event.target.value); setOutput(''); setError('');
      }}/>
    </label>
    <button type="button" disabled={busy} onClick={() => void run()}>{busy ? 'Evaluating…' : 'Evaluate example'}</button>
    {error && <p role="alert">{error}</p>}
    {output && <div role="status"><h3>Result</h3><pre>{output}</pre></div>}
  </>;
}
