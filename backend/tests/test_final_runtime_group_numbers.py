"""Group settings that do not resolve to a number must fail as GROUP_VALIDATION, not ValueError."""
import asyncio
import unittest

from app.models import Activity, GroupDefinition, ProcessDefinition, Transition
from app.runtime import WorkflowRuntime


def activity(identifier, kind="basic", operation="empty", **config):
    return Activity(id=identifier, type=kind, name=identifier.title(), config={"operation": operation, **config})


def single_member_process(group_type, config):
    return ProcessDefinition(
        id="numbers", name="Numbers",
        activities=[activity("start", "start"), activity("work"), activity("end", "end")],
        transitions=[Transition(id="a", source="start", target="work"), Transition(id="b", source="work", target="end")],
        groups=[GroupDefinition(id="g", type=group_type, name="Loop", member_activity_ids=["work"], config=config)],
    )


def routed_process(config):
    return ProcessDefinition(
        id="routes", name="Routes",
        activities=[activity("start", "start"), activity("one"), activity("two"), activity("end", "end")],
        transitions=[Transition(id="a", source="start", target="one"), Transition(id="b", source="start", target="two"),
                     Transition(id="c", source="one", target="end"), Transition(id="d", source="two", target="end")],
        groups=[GroupDefinition(id="g", type="scatter_gather", name="Fan", member_activity_ids=["one", "two"], config=config)],
    )


class GroupNumberSettingsTests(unittest.TestCase):
    def assert_group_validation(self, process, initial=None):
        # A Catch for GROUP_VALIDATION must receive the fault.
        catch = Activity(id="catch", type="catch", name="Catch", config={"catchAll": False, "errorType": "GROUP_VALIDATION"})
        process = process.model_copy(update={"activities": [*process.activities, catch]})
        result = asyncio.run(WorkflowRuntime().run(process, initial or {}))
        self.assertEqual(result.status, "completed", result.logs[-3:])
        error = result.task_outputs[process.id]["activities"]["catch"]["output"]
        self.assertEqual(error["type"], "GROUP_VALIDATION", error)
        return error

    def test_repeat_count_text(self):
        error = self.assert_group_validation(single_member_process("repeat", {"count": "many"}))
        self.assertIn("count", error["message"].lower())

    def test_for_each_range_text(self):
        self.assert_group_validation(single_member_process("for_each", {"start": "one", "end": 3}))

    def test_repeat_on_error_retry_count_text(self):
        self.assert_group_validation(single_member_process("repeat_on_error", {"stopCondition": "false", "retryCount": "lots"}))

    def test_loop_max_iterations_text(self):
        # Checked when the loop repeats, after the first iteration.
        process = single_member_process("iterate", {"source": "${input.items}", "maxIterations": "huge"})
        result = asyncio.run(WorkflowRuntime().run(process, {"items": [1, 2, 3]}))
        self.assertEqual(result.status, "failed")
        self.assertIn("maximum iterations must be a whole number", result.task_outputs[process.id]["error"]["message"])

    def test_route_concurrency_and_timeout_text(self):
        self.assert_group_validation(routed_process({"maxConcurrency": "four"}))
        self.assert_group_validation(routed_process({"routeTimeoutSeconds": "soon"}))

    def test_parallel_for_each_bad_collection_and_batch_size(self):
        def process(config):
            return ProcessDefinition(
                id="pfe", name="Parallel",
                activities=[activity("start", "start"), activity("work"), activity("end", "end")],
                transitions=[Transition(id="a", source="start", target="work"), Transition(id="b", source="work", target="end")],
                groups=[GroupDefinition(id="g", type="parallel_for_each", name="Each", member_activity_ids=["work"], config=config)],
            )
        self.assert_group_validation(process({"collection": "${input.text}"}), {"text": "not a list"})
        self.assert_group_validation(process({"collection": "${input.items}", "batchSize": "big"}), {"items": [1, 2]})

    def test_retry_interval_text(self):
        class Failing(WorkflowRuntime):
            async def execute(self, current, ctx):
                if current.id == "work":
                    raise RuntimeError("down")
                return await super().execute(current, ctx)
        process = single_member_process("repeat_on_error", {"stopCondition": "false", "retryCount": 1, "retryIntervalSeconds": "later"})
        result = asyncio.run(Failing().run(process, {}))
        self.assertEqual(result.status, "failed")
        self.assertIn("retry interval", result.task_outputs[process.id]["error"]["message"].lower())

    def test_valid_numeric_text_still_works(self):
        class Counting(WorkflowRuntime):
            def __init__(self):
                super().__init__(); self.calls = 0
            async def execute(self, current, ctx):
                if current.id == "work":
                    self.calls += 1
                    return {}
                return await super().execute(current, ctx)
        runtime = Counting()
        result = asyncio.run(runtime.run(single_member_process("repeat", {"count": "3"}), {}))
        self.assertEqual(result.status, "completed")
        self.assertEqual(runtime.calls, 3)


if __name__ == "__main__":
    unittest.main()
