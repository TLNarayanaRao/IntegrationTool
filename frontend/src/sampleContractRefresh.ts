import type { Project } from './main';
import type { SchemaDoc } from './SchemaStudio';
import { isXsdSchema, projectSchemaContract } from './schemaAssets';
import { inferredDocumentContract, selectXsdStructure, xsdSelection, xsdStructures } from './xsdSelection';

type Tasks = Project['tasks'];
type Config = Tasks[number]['activities'][number]['config'];

function updateSchemaBindings(tasks: Tasks, visit: (config: Config, patch: Config, id: string, text: string, mirror?: string) => void): Tasks {
  let changed = false;
  const nextTasks = tasks.map(task => {
    if (task.library_origin) return task;
    let taskChanged = false;
    const activities = task.activities.map(activity => {
      const { type, config } = activity;
      const patch: Config = {};
      if (type === 'xml' || type === 'json') visit(config, patch, 'schemaId', 'schemaText');
      if (type === 'mapper' || type === 'native_map' || type === 'transform' || type === 'ai_transform') {
        for (const side of ['source', 'target'] as const) {
          visit(config, patch, `${side}SchemaId`, `${side}SchemaText`, `${side}Schema`);
        }
      }
      if (!Object.keys(patch).length) return activity;
      taskChanged = changed = true;
      return { ...activity, config: { ...config, ...patch } };
    });
    return taskChanged ? { ...task, activities } : task;
  });
  return changed ? nextTasks : tasks;
}

function resolvesByName(schemas: SchemaDoc[], asset: SchemaDoc) {
  return schemas.find(item => item.id === asset.name || item.name === asset.name)?.id === asset.id;
}

export function relinkRenamedSchema(tasks: Tasks, previous: SchemaDoc, name: string, schemas: SchemaDoc[]) {
  if (previous.name === name || previous.name === previous.id || !resolvesByName(schemas, previous)) return tasks;
  return updateSchemaBindings(tasks, (config, patch, id) => {
    if (config[id] === previous.name) patch[id] = previous.id;
  });
}

export function prepareSampleContractRefresh(tasks: Tasks, previous: SchemaDoc, edited: SchemaDoc, signal?: AbortSignal, schemas = [previous]) {
  const relink = (current: Tasks) => relinkRenamedSchema(current, previous, edited.name, schemas);
  const renamedTasks = relink(tasks);
  if (previous.content === edited.content) {
    return renamedTasks === tasks ? undefined : Promise.resolve({ asset: edited, apply: relink });
  }
  const xmlSample = previous.content.trimStart().startsWith('<');
  const nameResolvesToAsset = resolvesByName(schemas, previous);
  const xmlProjection = (snapshot: string) => !xmlSample && isXsdSchema(snapshot);
  const modes = new Set<boolean>();
  const updateTasks = (current: Tasks, update: (snapshot: string) => string) => updateSchemaBindings(current, (config, patch, id, key, mirror) => {
    if (config[id] !== previous.id && !(nameResolvesToAsset && config[id] === previous.name)) return;
    const snapshot = config[key];
    if (!inferredDocumentContract(snapshot)) return;
    const text = update(snapshot);
    if (text === snapshot) return;
    patch[id] = previous.id;
    patch[key] = text;
    if (mirror) patch[mirror] = isXsdSchema(text) ? text : JSON.parse(text);
  });

  updateTasks(renamedTasks, snapshot => { modes.add(xmlProjection(snapshot)); return snapshot; });
  if (!modes.size) return renamedTasks === tasks ? undefined : Promise.resolve({ asset: edited, apply: relink });

  return (async () => {
    // Older assets have no sample flag. Native inferred JSON snapshots are unambiguous.
    // For a legacy JSON-to-XSD projection, classify the old document before using the edited text.
    const sample = previous.sample || (xmlSample ? !isXsdSchema(previous.content) : modes.has(false) ||
      inferredDocumentContract(await projectSchemaContract(previous, false, signal)));
    const asset = sample ? { ...edited, sample: true } : edited;
    const entries = await Promise.all([...modes].map(async xml => [xml, await projectSchemaContract(asset, xml, signal)] as const));
    const contracts = new Map(entries);
    const resolved = new Map<string, string>();
    const apply = (current: Tasks) => updateTasks(relink(current), snapshot => {
      const next = contracts.get(xmlProjection(snapshot));
      if (next == null) return snapshot;
      const choice = xsdSelection(snapshot);
      if (!choice || !xsdStructures(next).some(option => option.id === choice)) return next;
      const cached = resolved.get(choice);
      if (cached) return cached;
      const selected = selectXsdStructure(next, choice);
      resolved.set(choice, selected);
      return selected;
    });
    return { asset, apply };
  })();
}
