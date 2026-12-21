"""Python Data Plane agent: undeployed deployments leave no supervision state (round 16).

The crash-restart bookkeeping (crashes, restart_at, started_at) is per
deployment. Entries of a deployment that was undeployed (no longer listed for
this agent) were never removed, so the agent kept one set per deployment it had
ever run. Workers of unlisted deployments were already stopped; this checks the
state goes with them and that listed deployments keep theirs."""
import asyncio
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock

from administrator.agent.main import PythonAgent, Settings

LISTED = {"id": "0123456789abcdef", "state": "STOPPED", "environment": "dev", "applicationId": "orders",
          "packageId": "orders:1", "desiredInstances": 1, "pythonSource": {"entrypoint": "application/main.py"}}
GONE = "fedcba9876543210"


class Listing:
    def __init__(self, value):
        self.value = value

    def json(self):
        return self.value


class AgentStateRelease(unittest.TestCase):
    def test_unlisted_deployments_lose_their_supervision_state(self):
        with tempfile.TemporaryDirectory() as folder:
            agent = PythonAgent(Settings("http://control-plane.test", "mina-agent_x", "plane", mode="local",
                                         state_dir=Path(folder)))
            try:
                agent._heartbeat = AsyncMock()
                agent._report = AsyncMock()
                agent.ops.sync = AsyncMock()
                agent._request = AsyncMock(return_value=Listing([dict(LISTED)]))
                for state in (agent.crashes, agent.restart_at, agent.started_at):
                    state[GONE] = 1.0
                    state[LISTED["id"]] = 2.0
                asyncio.run(agent.once())
                for state in (agent.crashes, agent.restart_at, agent.started_at):
                    self.assertNotIn(GONE, state)
                    self.assertIn(LISTED["id"], state, "a listed deployment keeps its crash budget")
                # Once it is no longer listed either, its state is dropped too.
                agent._request = AsyncMock(return_value=Listing([]))
                asyncio.run(agent.once())
                self.assertEqual((agent.crashes, agent.restart_at, agent.started_at), ({}, {}, {}))
            finally:
                asyncio.run(agent.client.aclose())


if __name__ == "__main__":
    unittest.main()
