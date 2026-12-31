import {useEffect, useId, useRef, type ReactNode} from 'react';
import ModalLayer from './ModalLayer';
import { deferredPart } from './deferredDialog';

// The live box and its samples are only loaded when somebody opens a help window.
const BuiltInExample = deferredPart(() => import('./FunctionTrial').then(module => module.BuiltInExample));
export const ProjectFunctionExample = deferredPart(() => import('./FunctionTrial').then(module => module.ProjectTrial));
export const XPathTrial = deferredPart(() => import('./FunctionTrial').then(module => module.XPathTrial));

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
