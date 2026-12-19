"""Cache, Rate Limit, Claim Check and Resequence activities (backend/app/integration_patterns.py)."""
import asyncio
import base64
import importlib.util
import io
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from app import integration_patterns as ip
from app.integration_patterns import PatternFault
from app.models import Activity, ProcessDefinition, Project, Transition
from app.runtime import WorkflowRuntime


def run(operation, cfg, payload=None):
    return asyncio.run(ip.execute(operation, cfg, payload))


class Clock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now


class FakeRedis:
    """Redis double. eval() executes the rate-limit algorithm the Lua script implements."""

    def __init__(self, clock):
        self.clock, self.data, self.expiry, self.hashes = clock, {}, {}, {}
        self.lock = threading.Lock()
        self.evals = 0

    def _alive(self, key):
        expires = self.expiry.get(key)
        if expires is not None and self.clock() >= expires:
            for store in (self.data, self.expiry, self.hashes):
                store.pop(key, None)

    def set(self, key, value, px=None, nx=False):
        with self.lock:
            self._alive(key)
            if nx and key in self.data:
                return None
            self.data[key] = value
            self.expiry[key] = self.clock() + px / 1000 if px else None
            return True

    def get(self, key):
        with self.lock:
            self._alive(key)
            return self.data.get(key)

    def pttl(self, key):
        with self.lock:
            self._alive(key)
            if key not in self.data:
                return -2
            expires = self.expiry.get(key)
            return -1 if expires is None else int((expires - self.clock()) * 1000)

    def delete(self, key):
        with self.lock:
            self._alive(key)
            return int(self.data.pop(key, None) is not None)

    def pipeline(self):
        redis, calls = self, []

        class Pipeline:
            def get(self, key):
                calls.append(('get', key))

            def pttl(self, key):
                calls.append(('pttl', key))

            def execute(self):
                return [getattr(redis, name)(key) for name, key in calls]
        return Pipeline()

    def eval(self, script, numkeys, key, rate, burst, cost, max_wait, refund):
        assert script == ip.RATE_LIMIT_LUA and numkeys == 1
        with self.lock:
            self.evals += 1
            state = self.hashes.get(key, {})
            allowed, wait, tokens, last = ip.bucket_step(
                state.get('tokens'), state.get('ts'), self.clock(), float(rate), float(burst), float(cost),
                float(max_wait), refund == '1')
            self.hashes[key] = {'tokens': tokens, 'ts': last}
            # Redis returns Lua integers as int and Lua strings as bytes.
            return [1 if allowed else 0, repr(wait).encode(), repr(tokens).encode()]


class CacheTests(unittest.TestCase):
    def setUp(self):
        ip.MEMORY_CACHE.clear()

    def test_ttl_expiry_uses_an_injectable_clock(self):
        clock = Clock()
        cfg = {'cacheKey': 'customer-7', 'ttlSeconds': 30}
        with patch.object(ip, '_monotonic', clock):
            self.assertTrue(run('cache_put', {**cfg, 'value': {'tier': 'gold'}})['stored'])
            clock.now += 29.9
            hit = run('cache_get', cfg)
            self.assertEqual((hit['hit'], hit['value']), (True, {'tier': 'gold'}))
            self.assertIsNotNone(hit['expiresAt'])
            clock.now += 0.1
            self.assertEqual(run('cache_get', cfg), {'hit': False, 'value': None, 'key': 'customer-7',
                                                     'namespace': 'default', 'expiresAt': None})
            run('cache_put', {**cfg, 'ttlSeconds': 0, 'value': 1})
            clock.now += 10 ** 9
            self.assertTrue(run('cache_get', cfg)['hit'], 'zero TTL never expires')

    def test_lru_entry_byte_and_value_limits(self):
        cache = ip.MemoryCache(max_entries=3, max_bytes=60, clock=Clock())
        for key in 'abc':
            cache.put(key, '"x"', 0)
        cache.get('a')  # a becomes most recently used
        cache.put('d', '"x"', 0)
        self.assertIsNone(cache.get('b'), 'least recently used entry is evicted')
        self.assertIsNotNone(cache.get('a'))
        self.assertEqual(cache.stats()['entries'], 3)
        cache.put('big', '"' + 'y' * 40 + '"', 0)  # 45 bytes: evicts older entries to fit 60 bytes
        self.assertLessEqual(cache.stats()['bytes'], 60)
        self.assertIsNotNone(cache.get('big'))
        with self.assertRaises(PatternFault) as raised:
            cache.put('huge', '"' + 'z' * 100 + '"', 0)
        self.assertEqual(raised.exception.fault_type, 'CACHE_VALUE_TOO_LARGE')
        with self.assertRaises(PatternFault) as raised:
            run('cache_put', {'cacheKey': 'k', 'maxValueBytes': 10, 'value': 'x' * 20})
        self.assertEqual(raised.exception.fault_type, 'CACHE_VALUE_TOO_LARGE')

    def test_values_keep_exact_decimals_and_are_copies(self):
        amount = Decimal('12345678901234567.89')
        value = {'amount': amount, 'lines': [1, 2]}
        run('cache_put', {'cacheKey': 'order', 'value': value})
        value['lines'].append(3)
        cached = run('cache_get', {'cacheKey': 'order'})['value']
        self.assertEqual(cached, {'amount': amount, 'lines': [1, 2]})
        self.assertIsInstance(cached['amount'], Decimal)

    def test_application_environment_and_namespace_scopes_are_isolated(self):
        prod = {'cacheKey': 'k', '_patternScope': ['orders', 'prod', None]}
        run('cache_put', {**prod, 'value': 'prod'})
        for other in ({**prod, '_patternScope': ['orders', 'qa', None]}, {**prod, '_patternScope': ['billing', 'prod', None]},
                      {**prod, '_patternScope': ['orders', 'prod', 'shared-lib']}, {**prod, 'cacheNamespace': 'other'}):
            self.assertFalse(run('cache_get', other)['hit'], other)
        self.assertEqual(run('cache_get', prod)['value'], 'prod')

    def test_only_if_absent_delete_and_invalid_input(self):
        cfg = {'cacheKey': 'lock'}
        self.assertTrue(run('cache_put', {**cfg, 'value': 1, 'onlyIfAbsent': True})['stored'])
        self.assertFalse(run('cache_put', {**cfg, 'value': 2, 'onlyIfAbsent': 'true'})['stored'])
        self.assertEqual(run('cache_get', cfg)['value'], 1)
        self.assertTrue(run('cache_delete', cfg)['deleted'])
        self.assertFalse(run('cache_delete', cfg)['deleted'])
        for bad in ({}, {'cacheKey': 'k', 'ttlSeconds': -1}, {'cacheKey': 'k', 'cacheStore': 'disk'},
                    {'cacheKey': 'k', 'value': float('nan')}, {'cacheKey': 'k', 'value': {1, 2}}, {'cacheKey': 'x' * 1025}):
            with self.subTest(bad=bad), self.assertRaises(PatternFault) as raised:
                run('cache_put', {'value': 1, **bad})
            self.assertEqual(raised.exception.fault_type, 'CACHE_CONFIGURATION')

    def test_concurrent_threads_keep_the_lru_consistent(self):
        cache = ip.MemoryCache(max_entries=50, max_bytes=4000)

        def work(index):
            for step in range(200):
                key = f'k{(index * 7 + step) % 80}'
                cache.put(key, json.dumps({'i': index, 's': step}), 0)
                cache.get(key)
                if step % 5 == 0:
                    cache.delete(f'k{step % 80}')
        with ThreadPoolExecutor(max_workers=16) as pool:
            list(pool.map(work, range(16)))
        stats = cache.stats()
        self.assertLessEqual(stats['entries'], 50)
        self.assertLessEqual(stats['bytes'], 4000)
        self.assertEqual(stats['bytes'], sum(item[1] for item in cache._items.values()))

    def test_redis_store_uses_ttl_nx_and_reports_unavailability(self):
        clock = Clock()
        redis = FakeRedis(clock)
        cfg = {'cacheKey': 'k', 'cacheStore': 'redis', 'redisUrl': 'redis://cache.invalid:6379/0', 'ttlSeconds': 2}
        with patch.object(ip, '_redis_client', return_value=redis):
            self.assertTrue(run('cache_put', {**cfg, 'value': {'amount': Decimal('12345678901234567.89')}})['stored'])
            self.assertFalse(run('cache_put', {**cfg, 'value': 2, 'onlyIfAbsent': True})['stored'])
            hit = run('cache_get', cfg)
            self.assertEqual(hit['value'], {'amount': Decimal('12345678901234567.89')})
            self.assertTrue(hit['expiresAt'])
            self.assertTrue(any(key.startswith('mina:cache:') and key.endswith(':default:k') for key in redis.data))
            clock.now += 2
            self.assertFalse(run('cache_get', cfg)['hit'])
        with self.assertRaises(PatternFault) as raised:
            run('cache_get', {**cfg, 'redisUrl': 'http://nope'})
        self.assertEqual(raised.exception.fault_type, 'CACHE_CONFIGURATION')
        with patch.object(ip, '_redis_client', side_effect=ConnectionError('redis://:secret@host')), \
                self.assertRaises(PatternFault) as raised:
            run('cache_get', cfg)
        self.assertEqual(raised.exception.fault_type, 'CACHE_UNAVAILABLE')
        self.assertNotIn('secret', str(raised.exception))


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        ip.MEMORY_LIMITER.clear()

    def test_reservations_are_accurate_and_fifo(self):
        clock = Clock()
        limiter = ip.MemoryRateLimiter(clock=clock)
        waits = [limiter.reserve('k', 100, 5, 1, 10)[1] for _ in range(50)]
        self.assertEqual(waits[:5], [0.0] * 5, 'burst is served immediately')
        for index, wait in enumerate(waits[5:], start=1):
            self.assertAlmostEqual(wait, index * 0.01, places=9)
        clock.now += 0.45  # every reservation is due; the bucket is empty again
        self.assertAlmostEqual(limiter.reserve('k', 100, 5, 1, 10)[1], 0.01, places=6)
        clock.now += 100
        self.assertEqual(limiter.reserve('k', 100, 5, 1, 10)[2], 4.0, 'refill is capped at the burst size')

    def test_fifty_threads_never_lose_a_reservation(self):
        clock = Clock()
        limiter = ip.MemoryRateLimiter(clock=clock)
        barrier = threading.Barrier(50)

        def take(_):
            barrier.wait()
            return limiter.reserve('shared', 10, 1, 1, 100)[1]
        with ThreadPoolExecutor(max_workers=50) as pool:
            waits = sorted(pool.map(take, range(50)))
        self.assertEqual([round(wait, 6) for wait in waits], [round(index * 0.1, 6) for index in range(50)])

    def test_fifty_concurrent_jobs_are_admitted_at_the_rate_in_arrival_order(self):
        cfg = {'rateLimitKey': 'api', 'ratePerSecond': 200, 'burst': 1, 'rateLimitMode': 'wait', 'maxWaitSeconds': 5}
        order = []

        async def job(index):
            await ip.execute('rate_limit', cfg)
            order.append((index, time.perf_counter()))

        async def main():
            started = time.perf_counter()
            await asyncio.gather(*(job(index) for index in range(50)))
            return started
        started = asyncio.run(main())
        self.assertEqual([index for index, _ in order], list(range(50)), 'waiters are released in arrival order')
        elapsed = order[-1][1] - started
        self.assertGreaterEqual(elapsed, 49 / 200 - 0.02)
        self.assertLess(elapsed, 49 / 200 + 0.6)
        for index, (_, finished) in enumerate(order):
            self.assertGreaterEqual(finished - started, index / 200 - 0.02, 'no job is admitted early')

    def test_reject_mode_reports_retry_after_and_wait_mode_enforces_max_wait(self):
        clock = Clock()
        cfg = {'rateLimitKey': 'partner', 'ratePerSecond': 2, 'burst': 1, 'rateLimitMode': 'reject'}
        with patch.object(ip, '_monotonic', clock):
            first = run('rate_limit', cfg)
            self.assertEqual((first['allowed'], first['waitedMilliseconds']), (True, 0))
            with self.assertRaises(PatternFault) as raised:
                run('rate_limit', cfg)
            self.assertEqual(raised.exception.fault_type, 'RATE_LIMITED')
            self.assertEqual(raised.exception.details['retryAfterMilliseconds'], 500)
            self.assertEqual(raised.exception.details['retryAfterSeconds'], 0.5)
            clock.now += 0.5
            self.assertTrue(run('rate_limit', cfg)['allowed'])
            with self.assertRaises(PatternFault) as raised:
                run('rate_limit', {**cfg, 'rateLimitMode': 'wait', 'maxWaitSeconds': 0.1})
            self.assertEqual(raised.exception.fault_type, 'RATE_LIMITED')
        for bad in ({'ratePerSecond': 0}, {'ratePerSecond': 'fast'}, {}, {'ratePerSecond': 1, 'rateLimitMode': 'drop'},
                    {'ratePerSecond': 1, 'burst': 2, 'cost': 3}, {'ratePerSecond': 1, 'maxWaitSeconds': 4000}):
            with self.subTest(bad=bad), self.assertRaises(PatternFault) as raised:
                run('rate_limit', bad)
            self.assertEqual(raised.exception.fault_type, 'RATE_LIMIT_CONFIGURATION')

    def test_cancelled_waiter_returns_its_permit(self):
        cfg = {'rateLimitKey': 'cancel', 'ratePerSecond': 1, 'burst': 1, 'rateLimitMode': 'wait', 'maxWaitSeconds': 10}

        async def main():
            await ip.execute('rate_limit', cfg)
            waiter = asyncio.create_task(ip.execute('rate_limit', cfg))
            await asyncio.sleep(0.05)
            waiter.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await waiter
            with self.assertRaises(PatternFault) as raised:
                await ip.execute('rate_limit', {**cfg, 'rateLimitMode': 'reject'})
            return raised.exception.details['retryAfterMilliseconds']
        retry = asyncio.run(main())
        # Without the refund the next permit would be about 1.95 s away.
        self.assertLess(retry, 1000)
        self.assertGreater(retry, 800)

    def test_buckets_are_shared_per_application_and_isolated_between_applications(self):
        clock = Clock()
        cfg = {'rateLimitKey': 'k', 'ratePerSecond': 1, 'burst': 1, 'rateLimitMode': 'reject'}
        with patch.object(ip, '_monotonic', clock):
            run('rate_limit', {**cfg, '_patternScope': ['a', 'prod', None]})
            run('rate_limit', {**cfg, '_patternScope': ['b', 'prod', None]})
            with self.assertRaises(PatternFault):
                run('rate_limit', {**cfg, '_patternScope': ['a', 'prod', None]})

    def test_redis_store_runs_the_token_bucket_script_and_refunds_on_cancel(self):
        clock = Clock()
        redis = FakeRedis(clock)
        cfg = {'rateLimitKey': 'shared', 'ratePerSecond': 5, 'burst': 2, 'rateLimitMode': 'reject',
               'rateLimitStore': 'redis', 'redisUrl': 'rediss://limits.invalid:6380/1'}
        with patch.object(ip, '_redis_client', return_value=redis):
            self.assertTrue(run('rate_limit', cfg)['allowed'])
            self.assertTrue(run('rate_limit', cfg)['allowed'])
            with self.assertRaises(PatternFault) as raised:
                run('rate_limit', cfg)
            self.assertEqual(raised.exception.details['retryAfterMilliseconds'], 200)
            clock.now += 0.2
            self.assertTrue(run('rate_limit', cfg)['allowed'])
            self.assertEqual(redis.evals, 4)
            self.assertEqual(list(redis.hashes), [f'mina:rate:{ip._scope(cfg)}:shared'])

            async def cancelled():
                waiter = asyncio.create_task(ip.execute('rate_limit', {**cfg, 'rateLimitMode': 'wait'}))
                await asyncio.sleep(0.02)
                waiter.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await waiter
            asyncio.run(cancelled())
            self.assertAlmostEqual(redis.hashes[f'mina:rate:{ip._scope(cfg)}:shared']['tokens'], 0.0)
        script = ip.RATE_LIMIT_LUA
        for fragment in ("redis.call('TIME')", "HMGET", "math.min(burst, tokens + math.max(0, now - last) * rate)",
                         "if wait > max_wait then allowed = 0 else tokens = tokens - cost end", "PEXPIRE"):
            self.assertIn(fragment, script)
        with patch.object(ip, '_redis_client', side_effect=OSError('down')), self.assertRaises(PatternFault) as raised:
            run('rate_limit', cfg)
        self.assertEqual(raised.exception.fault_type, 'RATE_LIMIT_UNAVAILABLE')


class ClaimCheckTests(unittest.TestCase):
    def setUp(self):
        ip.MEMORY_CACHE.clear()
        self.folder = TemporaryDirectory()
        self.cfg = {'claimStore': 'directory', 'claimDirectory': self.folder.name}

    def tearDown(self):
        self.folder.cleanup()

    def store(self, payload=None, **extra):
        return run('claim_check_store', {**self.cfg, **extra}, payload)['ticket']

    def retrieve(self, ticket, **extra):
        return run('claim_check_retrieve', {**self.cfg, 'ticket': ticket, **extra})

    def test_json_text_and_binary_round_trip_with_ticket_metadata(self):
        document = {'amount': Decimal('98765432109876543.21'), 'items': list(range(1000))}
        ticket = self.store(document, ttlSeconds=60)
        self.assertEqual(set(ticket), {'id', 'store', 'size', 'sha256', 'expires', 'contentKind', 'contentType'})
        self.assertEqual((ticket['store'], ticket['contentKind']), ('directory', 'json'))
        self.assertEqual(self.retrieve(ticket)['payload'], document)
        text = self.retrieve(self.store('café ✓'))
        self.assertEqual((text['payload'], text['contentKind']), ('café ✓', 'text'))
        raw = bytes(range(256)) * 10
        binary = self.retrieve(json.dumps(self.store(contentBase64=base64.b64encode(raw).decode(), contentType='application/pdf')))
        self.assertEqual(base64.b64decode(binary['contentBase64']), raw)
        self.assertEqual((binary['payload'], binary['contentType'], binary['size']), (None, 'application/pdf', 2560))
        self.assertEqual(sorted(path.suffix for path in Path(self.folder.name).iterdir()).count('.tmp'), 0)
        # The complete Claim Check Store output is accepted as a ticket too.
        whole = run('claim_check_store', self.cfg, [1, 2])
        self.assertEqual(self.retrieve(whole)['payload'], [1, 2])

    def test_tampered_payload_or_ticket_fails_integrity(self):
        ticket = self.store({'secret': 'value'})
        data = Path(self.folder.name) / f"{ticket['id']}.claim"
        data.write_bytes(data.read_bytes().replace(b'value', b'VALUE'))
        with self.assertRaises(PatternFault) as raised:
            self.retrieve(ticket)
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INTEGRITY')
        self.assertEqual(raised.exception.details['expectedSha256'], ticket['sha256'])
        other = self.store('original')
        forged = {**other, 'sha256': 'f' * 64}
        with self.assertRaises(PatternFault) as raised:
            self.retrieve(forged)
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INTEGRITY')
        truncated = self.store('abcdef')
        (Path(self.folder.name) / f"{truncated['id']}.claim").write_bytes(b'abc')
        with self.assertRaises(PatternFault) as raised:
            self.retrieve(truncated)
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INTEGRITY')

    def test_expiry_delete_on_retrieve_and_delete(self):
        clock = Clock(5000.0)
        with patch.object(ip, '_wall', clock):
            ticket = self.store('short-lived', ttlSeconds=10)
            self.assertEqual(ticket['expires'], '1970-01-01T01:23:30.000Z')
            clock.now += 9.999
            self.assertEqual(self.retrieve(ticket)['payload'], 'short-lived')
            # Extending the expiry in the ticket does not extend the stored claim.
            clock.now += 0.001
            with self.assertRaises(PatternFault) as raised:
                self.retrieve({**ticket, 'expires': None})
            self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_NOT_FOUND')
            self.assertEqual(list(Path(self.folder.name).iterdir()), [], 'expired claims are removed')
        once = self.store('once')
        result = self.retrieve(once, deleteOnRetrieve=True)
        self.assertTrue(result['deleted'])
        with self.assertRaises(PatternFault) as raised:
            self.retrieve(once)
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_NOT_FOUND')
        kept = self.store('kept')
        self.assertTrue(run('claim_check_delete', {**self.cfg, 'ticket': kept})['deleted'])
        self.assertFalse(run('claim_check_delete', {**self.cfg, 'ticket': kept})['deleted'])

    def test_path_traversal_and_malformed_tickets_are_rejected(self):
        good = self.store('x')
        outside = Path(self.folder.name).parent / 'outside.claim.json'
        for ticket in ({**good, 'id': '../outside'}, {**good, 'id': '..\\..\\windows'}, {**good, 'id': good['id'].upper()},
                       {**good, 'id': good['id'] + '/'}, {**good, 'store': 'ftp'}, {**good, 'sha256': 'abc'},
                       {**good, 'size': -1}, {**good, 'size': True}, 'not json', 42, None):
            with self.subTest(ticket=ticket), self.assertRaises(PatternFault) as raised:
                self.retrieve(ticket)
            self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INVALID_TICKET')
        self.assertFalse(outside.exists())
        with self.assertRaises(PatternFault) as raised:
            self.retrieve(good, claimStore='s3')
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INVALID_TICKET')
        with self.assertRaises(PatternFault) as raised:
            self.store('x' * 100, maxBytes=10)
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_CONFIGURATION')
        with self.assertRaises(PatternFault) as raised:
            self.store(contentBase64='***')
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_CONFIGURATION')

    def test_cache_and_s3_stores(self):
        cache = {'claimStore': 'cache'}
        ticket = run('claim_check_store', cache, {'large': 'x' * 5000})['ticket']
        self.assertEqual(run('claim_check_retrieve', {'ticket': ticket})['payload'], {'large': 'x' * 5000})
        ip.MEMORY_CACHE.clear()
        with self.assertRaises(PatternFault) as raised:
            run('claim_check_retrieve', {'ticket': ticket})
        self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_NOT_FOUND')

        objects = {}

        class Missing(Exception):
            response = {'Error': {'Code': 'NoSuchKey'}}

        class S3:
            def put_object(self, Bucket, Key, Body, ContentType, Metadata):
                objects[(Bucket, Key)] = (Body, ContentType, Metadata)

            def get_object(self, Bucket, Key):
                if (Bucket, Key) not in objects:
                    raise Missing()
                body, content_type, metadata = objects[(Bucket, Key)]
                return {'Body': io.BytesIO(body), 'ContentType': content_type, 'Metadata': metadata}

            def delete_object(self, Bucket, Key):
                objects.pop((Bucket, Key), None)
        s3 = {'claimStore': 's3', 'bucket': 'claims', 'objectPrefix': 'orders/'}
        with patch.object(ip, '_s3_client', return_value=S3()):
            ticket = run('claim_check_store', s3, b'\x00\x01binary')['ticket']
            self.assertEqual(list(objects), [('claims', f"orders/{ticket['id']}")])
            result = run('claim_check_retrieve', {**s3, 'ticket': ticket, 'deleteOnRetrieve': True})
            self.assertEqual(base64.b64decode(result['contentBase64']), b'\x00\x01binary')
            self.assertEqual(objects, {})
            with self.assertRaises(PatternFault) as raised:
                run('claim_check_retrieve', {**s3, 'ticket': ticket})
            self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_NOT_FOUND')
            ticket = run('claim_check_store', s3, 'abc')['ticket']
            body, content_type, metadata = objects[('claims', f"orders/{ticket['id']}")]
            objects[('claims', f"orders/{ticket['id']}")] = (b'abd', content_type, metadata)
            with self.assertRaises(PatternFault) as raised:
                run('claim_check_retrieve', {**s3, 'ticket': ticket})
            self.assertEqual(raised.exception.fault_type, 'CLAIM_CHECK_INTEGRITY')


class ResequenceTests(unittest.TestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.cfg = {'stateFile': str(Path(self.folder.name) / 'state.sqlite3'), 'correlationKey': 'order-1'}

    def tearDown(self):
        self.folder.cleanup()

    def submit(self, sequence, payload=None, **extra):
        return run('resequence', {**self.cfg, 'sequenceNumber': sequence, **extra},
                   {'n': sequence} if payload is None else payload)

    def test_out_of_order_messages_are_released_as_contiguous_runs(self):
        self.assertEqual(self.submit(3)['count'], 0)
        self.assertEqual(self.submit(2)['buffered'], 2)
        first = self.submit(1)
        self.assertEqual([item['sequence'] for item in first['released']], [1, 2, 3])
        self.assertEqual(first['records'], [{'n': 1}, {'n': 2}, {'n': 3}])
        self.assertEqual((first['nextSequence'], first['buffered']), (4, 0))
        self.assertTrue(self.submit(2)['late'])
        self.submit(6)
        self.assertTrue(self.submit(6)['duplicate'])
        self.assertEqual(self.submit(4)['records'], [{'n': 4}])
        self.assertEqual(self.submit(5)['records'], [{'n': 5}, {'n': 6}])
        other = run('resequence', {**self.cfg, 'correlationKey': 'order-2', 'sequenceNumber': 1}, 'x')
        self.assertEqual(other['records'], ['x'], 'correlation keys are independent')
        exact = run('resequence', {**self.cfg, 'correlationKey': 'd', 'sequenceNumber': '1'}, {'v': Decimal('1.000000000000000001')})
        self.assertEqual(exact['records'][0]['v'], Decimal('1.000000000000000001'))

    def test_gap_timeout_skips_missing_numbers(self):
        clock = Clock(100.0)
        with patch.object(ip, '_wall', clock):
            self.submit(2, gapTimeoutSeconds=10)
            self.submit(3, gapTimeoutSeconds=10)
            clock.now += 9
            self.assertEqual(run('resequence', {**self.cfg, 'action': 'release_expired', 'gapTimeoutSeconds': 10})['count'], 0)
            self.submit(6, gapTimeoutSeconds=10)
            clock.now += 1
            expired = run('resequence', {**self.cfg, 'action': 'release_expired', 'gapTimeoutSeconds': 10})
            self.assertTrue(expired['gapTimedOut'])
            self.assertEqual(expired['skipped'], [{'from': 1, 'to': 1}])
            self.assertEqual([item['sequence'] for item in expired['released']], [2, 3])
            self.assertEqual((expired['nextSequence'], expired['buffered']), (4, 1))
            # The new gap (4-5) starts its own timeout.
            clock.now += 9
            self.assertEqual(self.submit(9, gapTimeoutSeconds=10)['count'], 0)
            clock.now += 1
            self.assertEqual(self.submit(5, gapTimeoutSeconds=10)['skipped'], [{'from': 4, 'to': 4}])
            self.assertTrue(self.submit(1, gapTimeoutSeconds=10)['late'], 'a skipped number is late')
        flushed = run('resequence', {**self.cfg, 'action': 'flush'})
        self.assertEqual([item['sequence'] for item in flushed['released']], [9])
        self.assertEqual(flushed['skipped'], [{'from': 7, 'to': 8}])
        self.assertEqual((flushed['buffered'], flushed['nextSequence']), (0, 10))

    def test_buffer_limits_and_invalid_input(self):
        for sequence in (2, 3):
            self.submit(sequence, maxBuffered=2)
        with self.assertRaises(PatternFault) as raised:
            self.submit(4, maxBuffered=2)
        self.assertEqual(raised.exception.fault_type, 'RESEQUENCE_BUFFER_FULL')
        self.assertEqual(raised.exception.details['nextSequence'], 1)
        self.assertEqual(self.submit(1, maxBuffered=2)['count'], 3, 'the missing number still releases the buffer')
        with self.assertRaises(PatternFault) as raised:
            self.submit(10, 'x' * 2000, maxBufferedBytes=1024)
        self.assertEqual(raised.exception.fault_type, 'RESEQUENCE_BUFFER_FULL')
        for bad in ({'sequenceNumber': -1}, {'sequenceNumber': 1.5}, {'sequenceNumber': True}, {'sequenceNumber': 'one'},
                    {'sequenceNumber': 2 ** 53}, {'sequenceNumber': None}, {'correlationKey': ''}, {'action': 'drop'}):
            with self.subTest(bad=bad), self.assertRaises(PatternFault) as raised:
                run('resequence', {**self.cfg, 'sequenceNumber': 1, **bad}, 'x')
            self.assertEqual(raised.exception.fault_type, 'RESEQUENCE_CONFIGURATION')

    def test_concurrent_submissions_release_every_message_once_in_order(self):
        order = list(range(1, 41))
        order.reverse()

        def submit(sequence):
            return self.submit(sequence)['released']
        with ThreadPoolExecutor(max_workers=8) as pool:
            batches = list(pool.map(submit, order))
        released = [item['sequence'] for batch in batches for item in batch]
        self.assertEqual(sorted(released), list(range(1, 41)))
        for batch in batches:
            sequences = [item['sequence'] for item in batch]
            self.assertEqual(sequences, sorted(sequences))


def _caught(config, error_type, payload=None):
    process = ProcessDefinition(activities=[
        Activity(id='start', type='start', name='Start'),
        Activity(id='op', type='basic', name='Operation', config=config),
        Activity(id='catch', type='catch', name='Typed Catch', config={'catchAll': False, 'errorType': error_type}),
        Activity(id='end', type='end', name='End'),
    ], transitions=[Transition(id='one', source='start', target='op'), Transition(id='handled', source='catch', target='end')])
    return asyncio.run(WorkflowRuntime().run(process, payload if payload is not None else {}))


class RuntimeIntegrationTests(unittest.TestCase):
    def setUp(self):
        ip.MEMORY_LIMITER.clear()

    def test_typed_catch_receives_pattern_faults_with_details(self):
        cfg = {'operation': 'rate_limit', 'rateLimitKey': 'catch-test', 'ratePerSecond': 0.001, 'burst': 1, 'rateLimitMode': 'reject'}
        first = _caught(cfg, 'RATE_LIMITED')
        self.assertEqual(first.status, 'completed', first.logs)
        caught = _caught(cfg, 'RATE_LIMITED')
        self.assertEqual(caught.status, 'completed', caught.logs)
        self.assertEqual(caught.output['type'], 'RATE_LIMITED')
        self.assertGreater(caught.output['details']['retryAfterMilliseconds'], 900000)
        with TemporaryDirectory() as folder:
            missing = {'id': '0' * 32, 'store': 'directory', 'size': 1, 'sha256': '0' * 64}
            result = _caught({'operation': 'claim_check_retrieve', 'claimDirectory': folder, 'ticket': missing}, 'CLAIM_CHECK_NOT_FOUND')
            self.assertEqual(result.output['type'], 'CLAIM_CHECK_NOT_FOUND')
        uncaught = _caught({'operation': 'cache_get'}, 'RATE_LIMITED')
        self.assertEqual(uncaught.status, 'failed')

    def test_flows_in_run_debug_and_exported_engine(self):
        root = Path(__file__).parents[2]
        spec = importlib.util.spec_from_file_location('pattern_flow_harness', root / 'scripts' / 'flow-throughput.py')
        harness = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(harness)

        def task(name, activities, extra_links=()):
            nodes = [dict(id='Start', name='Start', type='start'), *activities, dict(id='End', name='End', type='end')]
            linear = [node for node in nodes if node['type'] != 'catch']
            links = [dict(id=str(index), source=left['id'], target=right['id']) for index, (left, right) in enumerate(zip(linear, linear[1:]))]
            links += [dict(id=f'x{index}', source=source, target=target) for index, (source, target) in enumerate(extra_links)]
            return dict(id=name, name=name, kind='subtask', activities=nodes, transitions=links)

        def step(name, operation, config=None, mappings=None):
            return dict(id=name, name=name, type='basic', config={'operation': operation, **(config or {}), 'inputMappings': mappings or {}})

        project = Project.model_validate({'id': 'patterns-qa', 'name': 'Patterns QA', 'tasks': [
            task('Cache', [step('Cache-Put', 'cache_put', {'ttlSeconds': 60}, {'cacheKey': '${input.key}', 'value': '${input.value}'}),
                           step('Cache-Get', 'cache_get', {}, {'cacheKey': '${input.key}'})]),
            task('Claim', [step('Claim-Store', 'claim_check_store', {'claimStore': 'directory'},
                                {'claimDirectory': '${input.dir}', 'payload': '${input.document}'}),
                           step('Claim-Retrieve', 'claim_check_retrieve', {'deleteOnRetrieve': True},
                                {'claimDirectory': '${input.dir}', 'ticket': '${Claim-Store.ticket}'})]),
            task('Reseq', [step('Resequence', 'resequence', {}, {'stateFile': '${input.store}', 'correlationKey': '${input.key}',
                                                                  'sequenceNumber': '${input.seq}', 'payload': '${input.body}'})]),
            task('Throttle', [step('Rate-Limit', 'rate_limit', {'rateLimitKey': 'engine', 'ratePerSecond': 0.001, 'burst': 1,
                                                                 'rateLimitMode': 'reject'}),
                              dict(id='Catch', name='Catch', type='catch', config={'catchAll': False, 'errorType': 'RATE_LIMITED'})],
                 [('Catch', 'End')]),
        ]})

        async def verify(folder):
            for mode in ('run', 'debug', 'python-engine'):
                with self.subTest(mode=mode):
                    ip.MEMORY_LIMITER.clear()
                    executor = harness.Executor(mode, project, str(folder / f'{mode}.log'))
                    try:
                        await executor.start()
                        cached = await executor.execute('Cache', {'key': 'k1', 'value': {'tier': 'gold', 'n': 3}})
                        self.assertEqual((cached['hit'], cached['value']), (True, {'tier': 'gold', 'n': 3}))
                        claim_dir = folder / f'{mode}-claims'
                        claimed = await executor.execute('Claim', {'dir': str(claim_dir), 'document': {'rows': list(range(50))}})
                        self.assertEqual((claimed['payload'], claimed['deleted']), ({'rows': list(range(50))}, True))
                        self.assertEqual(list(claim_dir.iterdir()), [])
                        data = {'store': str(folder / f'{mode}.sqlite3'), 'key': 'order'}
                        self.assertEqual((await executor.execute('Reseq', {**data, 'seq': 2, 'body': 'b'}))['count'], 0)
                        released = await executor.execute('Reseq', {**data, 'seq': 1, 'body': 'a'})
                        self.assertEqual(released['records'], ['a', 'b'])
                        allowed = await executor.execute('Throttle', {})
                        self.assertTrue(allowed['allowed'])
                        if mode == 'debug':
                            continue  # Debug pauses at a caught fault; the typed Catch is checked in Run and the engine.
                        limited = await executor.execute('Throttle', {})
                        self.assertEqual(limited['type'], 'RATE_LIMITED')
                        self.assertIn('retryAfterMilliseconds', limited['details'])
                    finally:
                        await executor.close()

        with TemporaryDirectory() as directory:
            asyncio.run(verify(Path(directory)))

    def test_engine_links_the_pattern_module_only_when_used(self):
        from app.raw_python import SUPPORTED, engine_python_files, raw_python_requirements
        for operation in ip.OPERATIONS:
            self.assertIn(('basic', operation), SUPPORTED)

        def project(operation, **config):
            return {'id': 'p', 'name': 'P', 'resources': [], 'tasks': [{'id': 't', 'name': 't', 'kind': 'subtask', 'transitions': [],
                    'activities': [{'id': 'a', 'name': 'a', 'type': 'basic', 'config': {'operation': operation, **config}}]}]}
        self.assertIn('application/engine/integration_patterns.py', engine_python_files(project('cache_get'), {'local': []}))
        self.assertNotIn('application/engine/integration_patterns.py', engine_python_files(project('empty'), {'local': []}))
        names = lambda item: {check['name'] for check in raw_python_requirements(item)[0]}
        self.assertIn('Distributed integration patterns', names(project('rate_limit', rateLimitStore='redis')))
        self.assertIn('AWS S3 and SQS', names(project('claim_check_store', claimStore='s3')))
        self.assertNotIn('Distributed integration patterns', names(project('cache_put')))


if __name__ == '__main__':
    unittest.main()
