"""Data-plane agent log timestamps carry the UTC offset (final review round 11).

The agent logged ``%(asctime)s`` (local time, no zone), so its records could not
be ordered against the Control Plane audit ledger and worker logs, which use
zone-aware ISO 8601 times."""
import logging
import unittest
from datetime import datetime
from unittest.mock import patch

from administrator.agent import main as agent


class AgentLogTime(unittest.TestCase):
    def test_agent_records_carry_a_zone_aware_iso_time(self):
        captured = []
        with patch.object(logging, 'basicConfig', side_effect=lambda **options: captured.append(options)), \
                patch.object(agent.asyncio, 'run', side_effect=lambda coroutine: coroutine.close()):
            agent.main()
        handler = captured[0]['handlers'][0]
        record = logging.LogRecord('mina.agent', logging.INFO, __file__, 1, 'worker started', (), None)
        stamp, level, message = handler.format(record).split(' ', 2)
        self.assertIsNotNone(datetime.fromisoformat(stamp).tzinfo, stamp)
        self.assertEqual((level, message), ('INFO', 'worker started'))

    def test_lower_case_and_unknown_log_levels_do_not_stop_the_agent(self):
        for configured, expected in (('debug', logging.DEBUG), ('warning', logging.WARNING), ('verbose', logging.INFO)):
            captured = []
            with self.subTest(level=configured), patch.dict('os.environ', {'MINA_AGENT_LOG_LEVEL': configured}), \
                    patch.object(logging, 'basicConfig', side_effect=lambda **options: captured.append(options)), \
                    patch.object(agent.asyncio, 'run', side_effect=lambda coroutine: coroutine.close()):
                agent.main()
                self.assertEqual(captured[0]['level'], expected)


if __name__ == '__main__':
    unittest.main()
