// Project and tool references use the same examples that ship with Studio.
export function sampleReference({ catalog, projects, tools, cards, workbench, workbenchSuite, routingProject, routingSuite, p, section, table, code }) {
 const byName = (left, right) => left.name.localeCompare(right.name, 'en', { numeric: true });
 const sampleSections = [];
 const groups = new Map();
 for (const sample of [...catalog].sort(byName)) {
  const category = sample.family === 'http-rest' ? 'HTTP and REST' : sample.category;
  if (!groups.has(category)) groups.set(category, []);
  groups.get(category).push(sample);
 }
 for (const [category, samples] of [...groups].sort(([a], [b]) => a.localeCompare(b, 'en'))) {
  sampleSections.push(section(category, [table(['Sample and setup', 'What it demonstrates', 'Tasks in Studio'], samples.map(sample => {
   const project = projects.get(sample.file);
   const defaultTask = project.tasks.find(task => task.id === project.active_task_id);
   const tasks = [...project.tasks].sort((a, b) => Number(b === defaultTask) - Number(a === defaultTask));
   return [
    `${sample.name}\n${sample.ready ? 'Ready to run' : 'Connection or fixture setup'}`,
    [sample.description, sample.activities.join(', ')].filter(Boolean).join('\n'),
    tasks.map(task => `${task.name} (${task.kind === 'starter' ? 'starter' : 'subtask'}${task === defaultTask ? ', opens first' : ''})`).join('\n'),
   ];
  }))]));
 }

 const cases = suite => new Map(suite.cases.map(item => [item.name, item]));
 const workbenchCases = cases(workbenchSuite);
 const taskLabel = (project, item) => {
  const task = project.tasks.find(task => task.id === item?.task);
  if (!task) throw new Error(`MYPYUnit example references a missing case or task in ${project.name}: ${item?.name ?? '(unknown case)'}`);
  return task.name;
 };
 const suiteTable = table(['Sample card', 'Cases and tasks', 'What to verify'], cards.map(card => [
  card.title,
  card.cases.map(name => `${name} (${taskLabel(workbench, workbenchCases.get(name))})`).join('\n'),
  card.description,
 ]));

 return [
  {
   id: 'project-sample-catalog', title: 'Installed project sample catalog', category: 'Samples',
   sections: [
    section('Use the catalog', [
     p('Open Samples → Projects and search by the sample name below. Studio creates an editable copy. Check the project environment and choose Run or Debug. Select the task that fits the scenario. A starter may need an event such as an HTTP request or a broker message. Supply Subtask Start input when prompted. “Opens first” identifies the task Studio displays on import.'),
     p('Ready to run is the gallery setup label. Check the sample instructions for required input, local ports or writable paths. For a live transport, configure a QA profile, set the project properties and check required drivers first. See [Studio samples and flow walkthroughs](STUDIO_SAMPLE_PROJECTS.md) and the [HTTP and REST setup guide](HTTP_REST_CAPABILITIES.md).'),
    ]),
    ...sampleSections,
   ],
  },
  {
   id: 'tool-sample-catalog', title: 'Studio tools and runnable examples', category: 'Samples',
   sections: [
    section('Open and run an example', [p('Open Samples → Tools, choose Try Example, and use the tool’s action button. Studio preloads the inputs and makes editable copies of the example files. The Tools menu next to Run opens the same commands for your own inputs. See [Data and file utilities](FILE_UTILITIES.md) for window sizes, saves and file comparisons.')]),
    ...[...tools].sort(byName).map(tool => section(tool.name, [
     p(tool.steps), code(tool.input),
     ...(tool.files?.length ? [p(`Example files: ${tool.files.map(file => file.name).join(', ')}.`)] : []),
     p(`Expected result. ${tool.expected}`),
    ])),
   ],
  },
  {
   id: 'mypyunit-sample-catalog', title: 'MYPYUnit sample cases and outcomes', category: 'Samples',
   sections: [
    section('Open and run a test', [
     p('Open Samples → MYPYUnit and click Try in MYPYUnit. Studio opens the selected cases in the visual editor. Expand Start input, Mocks, Assertions or Invocation counts and order to change the example. Pick Run, Debug or both, then click Run suite. Expand a result to inspect assertions and coverage. See [MYPYUnit automated flow testing](MYPYUNIT.md) for authoring, reports and CI.'),
     p('The depleted mock sequence, assertion mismatch and deadline examples deliberately exercise unsuccessful outcomes. Isolation examples show a blocked connector or transaction. An expected task failure or Start input rejection passes when the observed outcome matches the suite.'),
    ]),
    section('Workbench cards', [suiteTable]),
    section('Order Routing suite for CI', [
     p('Use mypyunit-order-routing.json with mypyunit-order-routing-suite.json for a compact passing suite across Run, Debug, Direct Python and Engine Python.'),
     table(['Case', 'Task'], routingSuite.cases.map(item => [item.name, taskLabel(routingProject, item)])),
    ]),
   ],
  },
 ];
}
