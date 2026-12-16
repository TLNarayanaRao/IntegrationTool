import copy
import unittest
from app.runtime import WorkflowRuntime


class InputLoopTreeTests(unittest.TestCase):
    def test_repeat_resolution_yields_and_cancellation_cannot_publish_late_results(self):
        import asyncio
        import threading
        from app.models import Activity
        started, release, stopped = threading.Event(), threading.Event(), threading.Event()
        class BlockingRuntime(WorkflowRuntime):
            def map_input_values(self, mappings, ctx):
                started.set()
                try:
                    if not release.wait(5):
                        raise AssertionError('Mapping blocked the event loop')
                    return super().map_input_values(mappings, ctx)
                finally:
                    stopped.set()
        async def check():
            activity = Activity(id='End',name='End',type='end',config={'inputMappings':{
                'result':{'$rule':'for-each','source':'${input.orders}'},'result.id':'position()'}})
            task = asyncio.create_task(BlockingRuntime().execute(activity,self.ctx))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 3))
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                release.set()
            self.assertTrue(await asyncio.to_thread(stopped.wait, 3))
            self.assertNotIn('_resolvedActivityInputs', self.ctx)
        asyncio.run(check())

    def test_concurrent_repeating_inputs_for_every_activity_kind(self):
        import asyncio
        from typing import get_args
        from app.models import Activity, ActivityKind
        async def check(kind, job):
            activity = Activity(id='same', name='same', type=kind, config={'inputMappings':{
                'probe':{'$rule':'for-each','source':'${input.rows}'},
                'probe.lines':{'$rule':'for-each','source':'./lines'},
                'probe.lines.value':'${input.rows.lines.value}', 'probe.lines.row':'../id'}})
            rows = [{'id':i,'lines':[{'value':str(job)*512} for _ in range(8)]} for i in range(32)]
            ctx = dict(input={'rows':rows},last={},vars={},activities={},properties={})
            cfg = await self.runtime.resolve_execution_config(activity,ctx)
            expected = [{'lines':[{'value':str(job)*512,'row':i}]*8} for i in range(32)]
            self.assertEqual(cfg['probe'], expected, kind)
            self.assertEqual(ctx['_resolvedActivityInputs']['same']['probe'], expected, kind)
        async def run():
            for kind in get_args(ActivityKind):
                await asyncio.gather(*(check(kind, job) for job in range(3)))
        asyncio.run(run())

    def setUp(self):
        self.runtime = WorkflowRuntime()
        self.ctx = {'input': {'orders': [
            {'product': 'A', 'price': 10}, {'product': 'A', 'price': 20}, {'product': 'B', 'price': 30}
        ]}, 'last': {}, 'vars': {}, 'properties': {}, 'activities': {}}

    def test_nested_outputs_are_independent_of_other_branches_and_input(self):
        from app.mapper import execute
        rows = [{'items':[{'details':{'tags':['a']}}]}]
        self.ctx['input']['rows'] = rows
        mappings = {
            'out':{'$rule':'for-each','source':'${input.rows}'},
            'out.lines':{'$rule':'for-each','source':'${input.rows.items}'},
            'out.lines.details':'${input.rows.items.details}',
            'out.lines.also':'${input.rows.items.details}',
        }
        rules = [dict(target=k, operator=v['$rule'], source=v['source']) if isinstance(v, dict)
                 else dict(target=k, source=v) for k,v in mappings.items()]
        for result in (self.runtime.map_input_values(mappings,self.ctx), execute(self.ctx,rules)):
            line = result['out'][0]['lines'][0]
            line['details']['tags'].append('b')
            self.assertEqual(line['also']['tags'], ['a'])
            self.assertEqual(rows[0]['items'][0]['details']['tags'], ['a'])

    def test_child_defaults_survive_partial_mapping_only(self):
        from app.mapping_literals import merge_mapped_input
        original = {'nested':{'region':'west','id':0}}
        for path, expected in [('nested.id',{'region':'west','id':1}), ('nested',{'id':1})]:
            cfg = dict(original)
            merge_mapped_input(cfg, {'nested':{'id':1}}, {path:'expression'})
            self.assertEqual(cfg['nested'], expected)
            self.assertEqual(original['nested'], {'region':'west','id':0})

    def test_for_each_maps_children_per_record_without_changing_process_data(self):
        original = copy.deepcopy(self.ctx)
        mappings = {
            'Orders.Order': {'$rule': 'for-each', 'source': '${input.orders}'},
            'Orders.Order.Name': '${input.orders.product}',
            'Orders.Order.Price': '${input.orders.price}',
        }
        self.assertEqual(self.runtime.map_input_values(mappings, self.ctx), {'Orders': {'Order': [
            {'Name': 'A', 'Price': 10}, {'Name': 'A', 'Price': 20}, {'Name': 'B', 'Price': 30}
        ]}})
        self.assertEqual(self.ctx, original)

    def test_grouping_emits_one_target_per_group_and_exposes_current_group(self):
        mappings = {
            'Orders.Order': {'$rule': 'for-each-group', 'source': '${input.orders}', 'groupBy': 'product'},
            'Orders.Order.Name': '${input.orders.product}',
            'Orders.Order.Members': '${vars.currentGroup}',
        }
        result = self.runtime.map_input_values(mappings, self.ctx)['Orders']['Order']
        self.assertEqual([row['Name'] for row in result], ['A', 'B'])
        self.assertEqual([len(row['Members']) for row in result], [2, 1])

    def test_nested_loops_and_direct_activity_paths(self):
        self.ctx['activities']['Read'] = {'output': {'orders': [{'items': [{'id': 1}, {'id': 2}]}]}}
        mappings = {
            'Orders.Order': {'$rule': 'for-each', 'source': '${Read.orders}'},
            'Orders.Order.Items': {'$rule': 'for-each', 'source': '${Read.orders.items}'},
            'Orders.Order.Items.Id': '${Read.orders.items.id}',
        }
        self.assertEqual(self.runtime.map_input_values(mappings, self.ctx), {'Orders': {'Order': [{'Items': [{'Id': 1}, {'Id': 2}]}]}})

    def test_empty_source_keeps_target_empty_and_omits_children(self):
        self.ctx['input']['orders'] = []
        self.assertEqual(self.runtime.map_input_values({
            'records': {'$rule': 'for-each', 'source': '${input.orders}'},
            'records.id': '${input.orders.product}',
        }, self.ctx), {'records': []})


if __name__ == '__main__':
    unittest.main()
