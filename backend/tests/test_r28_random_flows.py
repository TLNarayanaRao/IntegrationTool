"""Random flows with parallel branches, choices, loops, calls and errors: Run, Debug and the exported engine must agree."""
import asyncio
import random
import unittest

from app.debugger import DebugManager
from app.models import GroupDefinition, Project, TaskVariable
from app.runtime import WorkflowRuntime
from tests.test_execution_parity_paths import act, assign, debug_path, edge, export_path, run_path, starter, subtask

PAYLOADS = [{'n': 1, 'items': []}, {'n': 5, 'items': [3]}, {'n': 9, 'items': [1, 2, 3]}]


class Flow:
    """Builds one task out of nested blocks. A block is a list of entry steps and a list of (step, link type, condition) exits."""

    def __init__(self, rng, calls):
        self.rng, self.calls = rng, calls
        self.steps, self.links, self.groups, self.variables, self.parents = [], [], [], [], {}
        self.group, self.looping = None, False

    def step(self, kind='basic', **config):
        name = f's{len(self.steps)}'
        self.steps.append(act(name, kind, **(config or {'operation': 'empty'})))
        self.parents[name] = self.group
        return name

    def variable(self):
        name = f'v{len(self.variables)}'
        self.variables.append(TaskVariable(name=name, data_type='any', value=0))
        return name

    def join(self, exits, target):
        for source, kind, condition in exits:
            self.links.append(edge(source, target, kind, condition))

    def simple(self):
        pick = self.rng.randrange(6)
        if pick == 0:
            name = self.step(operation='sleep', duration=self.rng.choice([0, 1, 4, 12]), unit='milliseconds')
        elif pick == 1 and self.calls:
            name = self.step('call_task', taskId=self.rng.choice(self.calls), inputMappings={'n': '${input.n}', 'items': '${input.items}'},
                             errorPolicy=self.rng.choice([{}, {'action': 'continue'}]))
        elif pick == 2:
            name = self.step('log', inputMappings={'message': 'concat("n=", ${input.n})'})
        else:
            value = self.rng.choice(['${input.n}', '${input.n} + 1', 'concat("a", ${input.n})', 'count(${input.items})', '${input.items}'])
            name = self.step(operation='assign', variable=self.variable(), inputMappings={'value': value})
        return [name], [(name, 'success', '')]

    def fault(self):
        policy = self.rng.choice([{}, {'action': 'continue'}, {'action': 'retry', 'retryCount': 1, 'retryDelay': 0}])
        gate = self.step()
        boom = self.step('throw', message='failed ' + gate, errorType=self.rng.choice(['A', 'B']), code='C1', errorPolicy=policy)
        after = self.step()
        self.links += [edge(gate, boom, 'success_condition', '${input.n} > ' + str(self.rng.choice([0, 4, 8]))), edge(gate, after, 'success_no_match'),
                       edge(boom, after)]
        if self.rng.random() < .6:
            handler = self.step(operation='assign', variable=self.variable(), inputMappings={'value': '${context.error.type}'})
            self.links += [edge(boom, handler, 'error'), edge(handler, after)]
        return [gate], [(after, 'success', '')]

    def series(self, depth, length):
        first, exits = self.block(depth)
        for _ in range(length - 1):
            entries, following = self.block(depth)
            for entry in entries:
                self.join(exits, entry)
            exits = following
        return first, exits

    def parallel(self, depth):
        fork, exits = self.step(), []
        for _ in range(self.rng.choice([2, 2, 3])):
            entries, ends = self.series(depth + 1, self.rng.randint(1, 2))
            for entry in entries:
                self.links.append(edge(fork, entry))
            exits += ends
        join = self.step()
        self.join(exits, join)
        return [fork], [(join, 'success', '')]

    def choice(self, depth):
        gate, after = self.step(), None
        exits = []
        for kind, condition in (('success_condition', '${input.n} > ' + str(self.rng.choice([0, 4, 8]))), ('success_no_match', '')):
            entries, ends = self.series(depth + 1, 1)
            for entry in entries:
                self.links.append(edge(gate, entry, kind, condition))
            exits += ends
        after = self.step()
        self.join(exits, after)
        return [gate], [(after, 'success', '')]

    def grouped(self, depth):
        kind = self.rng.choice(['for_each', 'repeat', 'scope', 'none', 'critical_section', 'if', 'parallel_for_each', 'repeat_on_error', 'iterate'])
        outer, name, looping = self.group, f'g{len(self.groups)}', self.looping
        config = {'for_each': {'source': '${input.items}', 'accumulateOutput': True, 'accumulatorVariable': 'acc' + name},
                  'repeat': {'count': self.rng.choice([1, 3])}, 'scope': {'onError': self.rng.choice(['continue', 'rethrow'])},
                  'none': {}, 'critical_section': {'lockName': 'L' + name}, 'if': {'condition': '${input.n} > 4'},
                  'parallel_for_each': {'source': '${input.items}', 'maxConcurrency': self.rng.choice([1, 3])},
                  'repeat_on_error': {'stopCondition': '${input.n} > 4', 'resetOnRetry': True, 'retryCount': 1, 'retryIntervalSeconds': 0}, 'iterate': {'source': '${input.items}'}}[kind]
        group = GroupDefinition(id=name, type=kind, name=name, config=config, parent_group_id=outer)
        self.groups.append(group)
        # A loop may contain parallel branches only inside a group of their own.
        self.group, self.looping = name, True
        result = self.series(depth + 1, self.rng.randint(1, 2))
        self.group, self.looping = outer, looping
        group.member_activity_ids = [step for step, parent in self.parents.items() if parent == name]
        return result

    def block(self, depth):
        pick = self.rng.random()
        if depth > 2 or pick < .4:
            return self.simple()
        if pick < .55:
            return self.fault()
        kinds = [self.choice, self.grouped] if self.looping else [self.parallel, self.parallel, self.choice, self.grouped]
        return self.rng.choice(kinds)(depth)

    def task(self, name, make):
        self.steps.append(act('start', 'start'))
        self.parents['start'] = None
        entries, exits = self.series(0, self.rng.randint(2, 4))
        for entry in entries:
            self.links.append(edge('start', entry))
        self.steps.append(act('end', 'end', inputMappings={item.name: '${vars.' + item.name + '}' for item in self.variables}))
        self.join(exits, 'end')
        if self.rng.random() < .4:
            self.steps += [act('catch', 'catch', catchAll=True), act('caught', 'end', inputMappings={'type': '${context.error.type}'})]
            self.links.append(edge('catch', 'caught'))
        return make(name, self.steps, self.links, groups=self.groups, task_variables=self.variables)


def random_flows(seed, count):
    rng, tasks, calls = random.Random(seed), [], []
    for number in range(count):
        make = subtask if number < count // 5 else starter
        tasks.append(Flow(rng, list(calls)).task(f'flow{number}', make))
        if make is subtask:
            calls.append(tasks[-1].id)
    return Project(id='random-flows', name='Random flows', tasks=tasks, properties={'local': []}, active_environment='local')


def comparable(item):
    """After a fault, the timing of parallel branches decides which other steps ran and which fault is named."""
    if item['status'] == 'failed':
        return {'status': 'failed'}
    return {key: value for key, value in item.items() if key != 'executed' or 'caught' not in value}


class RandomFlowParityTests(unittest.TestCase):
    maxDiff = 3000

    def test_run_debug_and_export_agree(self):
        statuses = []
        for seed in (28, 30):
            flows = random_flows(seed, 40)
            cases = [(task.id, payload) for task in flows.tasks for payload in PAYLOADS]
            exported = export_path(flows, cases)
            for (task_id, payload), run, debug, export in zip(cases, *asyncio.run(self.studio(flows, cases)), exported):
                with self.subTest(seed=seed, task=task_id, n=payload['n']):
                    self.assertEqual(comparable(debug), comparable(run))
                    self.assertEqual(comparable(export), comparable(run))
                statuses.append(run['status'])
        self.assertGreater(statuses.count('completed'), 100)
        self.assertGreater(statuses.count('failed'), 10)

    async def studio(self, flows, cases):
        runtime, manager = WorkflowRuntime(), DebugManager(WorkflowRuntime())
        return ([await asyncio.wait_for(run_path(flows, *case, runtime), 60) for case in cases],
                [await asyncio.wait_for(debug_path(flows, *case, manager), 60) for case in cases])


if __name__ == '__main__':
    unittest.main()
