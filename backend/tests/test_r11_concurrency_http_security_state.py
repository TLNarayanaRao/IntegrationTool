"""R11 concurrency: in-memory rate-limit and HMAC replay state.

Both stores used to sweep every entry on every request while holding a global
lock (http_policy._LOCK, http_transport._SECURITY_LOCK). With many clients or a
busy HMAC endpoint each request scanned up to 100,000 entries, and every
listener thread queued behind that scan: 20,000 distinct clients took 22 s of
rate limiting. Expiry is now driven by a deadline heap, so a request does
O(log n) work and expired entries are still removed."""
import hashlib
import statistics
import time
import unittest
from unittest.mock import patch

from app import http_policy, http_transport

LIVE_ENTRIES = 60000


def _median_ms(call, repeat=200):
    samples = []
    for index in range(repeat):
        started = time.perf_counter()
        call(index)
        samples.append((time.perf_counter() - started) * 1000)
    return statistics.median(samples)


class RateLimitStateTest(unittest.TestCase):
    def setUp(self):
        http_policy._RATES.clear()
        self.addCleanup(http_policy._RATES.clear)

    def test_request_cost_does_not_grow_with_tracked_clients(self):
        cfg = {'rateLimitRequests': 1000000, 'rateLimitWindowSeconds': 3600, 'resourceId': 'r11'}
        for index in range(LIVE_ENTRIES):
            http_policy._RATES[(f'client-{index}', 0)] = (1, time.time() + 3600)
        cost = _median_ms(lambda index: http_policy.rate_limit(cfg, f'10.1.{index // 250}.{index % 250}'))
        self.assertLess(cost, 0.5, f'rate_limit took {cost:.2f} ms per request with {LIVE_ENTRIES} tracked clients')

    def test_expired_windows_are_still_removed_and_limits_still_apply(self):
        cfg = {'rateLimitRequests': 2, 'rateLimitWindowSeconds': 10, 'resourceId': 'r11-expiry'}
        clock = [1000.0]
        with patch.object(http_policy.time, 'time', side_effect=lambda: clock[0]):
            for index in range(50):
                http_policy.rate_limit(cfg, f'192.0.2.{index}')
            self.assertEqual(len(http_policy._RATES), 50)
            http_policy.rate_limit(cfg, 'client')
            http_policy.rate_limit(cfg, 'client')
            with self.assertRaises(http_transport.HTTPFault) as raised:
                http_policy.rate_limit(cfg, 'client')
            self.assertEqual(raised.exception.status, 429)
            clock[0] += 10.5
            http_policy.rate_limit(cfg, 'client')  # a new window
            self.assertEqual(len(http_policy._RATES), 1)


class HmacNonceStateTest(unittest.TestCase):
    cfg = {'authentication': 'HMAC', 'hmacSecret': 's' * 32, 'hmacKeyId': 'client'}

    def setUp(self):
        http_transport._NONCES.clear()
        self.addCleanup(http_transport._NONCES.clear)

    def headers(self, nonce, stamp=None):
        stamp = stamp or str(int(time.time()))
        return {'X-MINA-Timestamp': stamp, 'X-MINA-Nonce': nonce, 'X-MINA-Key-Id': 'client',
                'Authorization': 'HMAC ' + http_transport.hmac_signature(self.cfg, 'POST', '/api', b'{}', stamp, nonce)}

    def test_request_cost_does_not_grow_with_remembered_nonces(self):
        for index in range(LIVE_ENTRIES):
            http_transport._NONCES[hashlib.sha256(str(index).encode()).hexdigest()] = time.time() + 600
        prepared = [self.headers(f'nonce-r11-{index:08d}') for index in range(200)]
        signing = _median_ms(lambda index: http_transport.hmac_signature(self.cfg, 'POST', '/api', b'{}', '1', 'x' * 16))
        cost = _median_ms(lambda index: http_transport.authorize(self.cfg, 'POST', '/api', prepared[index], b'{}'))
        self.assertLess(cost - signing, 0.5, f'authorize took {cost:.2f} ms with {LIVE_ENTRIES} remembered nonces')

    def test_replay_rejected_and_expired_nonces_removed(self):
        stamp = str(int(time.time()))
        headers = self.headers('a' * 32, stamp)
        self.assertEqual(http_transport.authorize(self.cfg, 'POST', '/api', headers, b'{}')['keyId'], 'client')
        with self.assertRaises(http_transport.HTTPFault):
            http_transport.authorize(self.cfg, 'POST', '/api', headers, b'{}')
        self.assertEqual(len(http_transport._NONCES), 1)
        later = time.time() + 2 * 300 + 5
        fresh = self.headers('b' * 32, str(int(later)))
        with patch.object(http_transport.time, 'time', return_value=later):
            http_transport.authorize(self.cfg, 'POST', '/api', fresh, b'{}')
        self.assertEqual(len(http_transport._NONCES), 1)


if __name__ == '__main__':
    unittest.main()
