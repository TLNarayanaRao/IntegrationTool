import assert from 'node:assert/strict';
import {readFile, readdir} from 'node:fs/promises';
import test from 'node:test';
import vm from 'node:vm';
import ts from 'typescript';

const src = new URL('../src/', import.meta.url);
const source = await readFile(new URL('ModalLayer.tsx', src), 'utf8');
const ast = ts.createSourceFile('modal.tsx', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
const declaration = ast.statements.find(statement => statement.name?.text === 'ModalLayer');
const script = ts.transpileModule(declaration.getText(ast).replace('export default ', ''), {compilerOptions: {jsx: ts.JsxEmit.React}}).outputText;

function render(props, top = true) {
  const ref = {current: {}};
  const context = vm.createContext({document: {body: {}}, HTMLElement: class {}, useRef: () => ref, useLayoutEffect: () => {},
    topLayer: () => top ? ref.current : {}, React: {createElement: (type, attrs) => ({type, props: attrs})},
    createPortal: content => content});
  vm.runInContext(script, context);
  return context.ModalLayer(props).props;
}
const key = (name, extra = {}) => {
  const event = {key: name, defaultPrevented: false, stopped: false, nativeEvent: {isComposing: false},
    isPropagationStopped() { return this.stopped; }, stopPropagation() { this.stopped = true; }, ...extra};
  return event;
};

test('Escape on the topmost layer calls onEscape and stops the event', () => {
  let closed = 0;
  const layer = render({onEscape: () => closed++});
  const event = key('Escape');
  layer.onKeyDown(event);
  assert.equal(closed, 1);
  assert.equal(event.stopped, true);
  layer.onKeyDown(key('Enter'));
  assert.equal(closed, 1);
});

test('Escape handled inside the dialog, or aimed at a nested dialog, does not close the layer', () => {
  let closed = 0;
  const inner = render({onEscape: () => closed++, onKeyDown: event => event.preventDefault?.()});
  inner.onKeyDown(key('Escape', {preventDefault() { this.defaultPrevented = true; }}));
  render({onEscape: () => closed++}, false).onKeyDown(key('Escape'));
  render({onEscape: () => closed++}).onKeyDown(key('Escape', {nativeEvent: {isComposing: true}}));
  assert.equal(closed, 0);
});

test('a ModalLayer without onEscape keeps its own key handler untouched', () => {
  const handler = () => {};
  assert.equal(render({onKeyDown: handler}).onKeyDown, handler);
});

// Editors that hold unsaved drafts deliberately ignore Escape so an accidental
// key press cannot discard work; every other dialog must close on Escape.
const draftEditors = new Set([
  'main.tsx:property-editor-modal', 'main.tsx:connection-dialog', 'main.tsx:ai-builder', 'main.tsx:execution-dock',
  'SchemaStudio.tsx:schema-studio', 'PackageDialog.tsx:package-modal', 'LookupResources.tsx:lookup-resources',
  'ExecutionDock.tsx:execution-dock', 'main.tsx:group-editor-dialog', 'main.tsx:sap-idoc-picker',
]);
// These dialogs close on Escape through a key handler declared away from the layer.
const handledElsewhere = [
  ['ActivityEditor.tsx', 'input-mapper-dialog'], // window keydown listener (closeOnEscape)
  ['JiraStoryDialog.tsx', '{content}'], // content element handles Escape
  ['StudioCommands.tsx', 'onKeyDown={onKeyDown}'], // command palette key handler
  ['ConfigDock.tsx', 'config-dock-full'], // window keydown listener (leavesFullScreen)
  ['main.tsx', '{content}'], // AI Build editor: draft editor, closed with its buttons
];
const owned = new Set(['MapperStudio.tsx', 'TransformMapTestEditor.tsx', 'AIDeveloperPanel.tsx', 'AIDeveloperAutonomy.tsx', 'AIUnderstandingPanel.tsx']);

test('every Studio dialog closes on Escape unless it is a draft editor', async () => {
  const missing = [];
  for (const name of (await readdir(src)).filter(file => file.endsWith('.tsx') && !owned.has(file) && file !== 'ModalLayer.tsx')) {
    const text = await readFile(new URL(name, src), 'utf8');
    const file = ts.createSourceFile(name, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
    const visit = node => {
      const opening = ts.isJsxElement(node) ? node.openingElement : ts.isJsxSelfClosingElement(node) ? node : null;
      if (opening && opening.tagName.getText(file) === 'ModalLayer') {
        const element = ts.isJsxElement(node) ? node : null;
        const body = element ? element.getText(file) : '';
        const firstChild = element?.children.find(child => ts.isJsxElement(child) || ts.isJsxSelfClosingElement(child));
        const childOpening = firstChild && (ts.isJsxElement(firstChild) ? firstChild.openingElement : firstChild);
        const attrs = [...opening.attributes.properties, ...(childOpening?.attributes.properties ?? [])];
        const handles = attrs.some(attr => ts.isJsxAttribute(attr) && (attr.name.getText(file) === 'onEscape' ||
          (attr.name.getText(file) === 'onKeyDown' && /Escape/.test(attr.getText(file)))));
        const label = `${name}:${(body.match(/className=[{"`]+([\w-]+(?:[ ][\w-]+)*)/g) ?? []).map(match => match.replace(/className=[{"`]+/, '')).join(' ')}`;
        const exempt = handledElsewhere.some(([fileName, snippet]) => fileName === name && body.includes(snippet)) || [...draftEditors].some(entry => { const [fileName, cls] = entry.split(':'); return fileName === name && label.includes(cls); });
        if (!handles && !exempt) missing.push(`${label.slice(0, 90)} (line ${file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1})`);
      }
      ts.forEachChild(node, visit);
    };
    visit(file);
  }
  assert.deepEqual(missing, []);
});
