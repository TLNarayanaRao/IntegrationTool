"""Preview listener routes must not run saved flows for a DNS-rebinding page.

``/api/listeners/…`` is exempt from the Studio request guard so outside
callers can reach a running listener. With no run active, the route loaded the
saved project and executed its HTTP listener flow on demand, so in browser mode
a page on ``attacker.example`` rebound to 127.0.0.1 could run any project's
listener flow and read the answer. On-demand execution now needs a trusted
Studio host name or an IP literal (rebinding cannot produce one); a running
listener still answers every caller.
"""
import unittest
from unittest.mock import MagicMock, patch

import httpx

from app import main


class PreviewListenerHostTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.loader = MagicMock(return_value=None)  # never read the real project store
        self.enterContext(patch.object(main, 'get_project', self.loader))

    async def call(self, host, **headers):
        transport = httpx.ASGITransport(app=main.app, client=('127.0.0.1', 52000))
        async with httpx.AsyncClient(transport=transport, base_url='http://127.0.0.1:8787') as client:
            return await client.post('/api/listeners/r11-no-such-project/orders', headers={'host': host, **headers},
                                     json={'id': 1})

    async def test_rebinding_host_cannot_run_a_saved_flow(self):
        response = await self.call('attacker.example:8787')
        self.assertEqual(response.status_code, 404, response.text)
        self.assertIn('No active listener', response.json()['detail'])
        self.loader.assert_not_called()

    async def test_local_and_ip_callers_still_reach_the_saved_project(self):
        for host in ('127.0.0.1:8787', 'localhost:8787', '10.1.2.3:8787', '[::1]:8787'):
            with self.subTest(host=host):
                self.loader.reset_mock()
                response = await self.call(host, origin='https://partner.example', **{'sec-fetch-site': 'cross-site'})
                self.assertEqual(response.json()['detail'], 'Project not found')
                self.loader.assert_called_once()


if __name__ == '__main__':
    unittest.main()
