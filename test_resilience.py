"""حد معدل، كاش قصير، قاطع دائرة، مهام خلفية بعدم تكرار."""
import threading
import time
import unittest

import resilience


class ResilienceTest(unittest.TestCase):
    def test_rate_limiter_window(self):
        now = [0.0]
        limiter = resilience.RateLimiter(2, 60, clock=lambda: now[0])
        self.assertTrue(limiter.allow('u'))
        self.assertTrue(limiter.allow('u'))
        self.assertFalse(limiter.allow('u'))
        self.assertTrue(limiter.allow('other'))
        now[0] = 61.0
        self.assertTrue(limiter.allow('u'))

    def test_ttl_cache_expires_and_bounds(self):
        now = [0.0]
        cache = resilience.TTLCache(15, max_entries=2,
                                    clock=lambda: now[0])
        cache.put('a', 1)
        self.assertEqual(cache.get('a'), 1)
        now[0] = 16.0
        self.assertIsNone(cache.get('a'))

    def test_circuit_breaker_opens_and_recovers(self):
        now = [0.0]
        breaker = resilience.CircuitBreaker(2, 60, clock=lambda: now[0])

        def fail():
            raise RuntimeError('odoo down')

        for _ in range(2):
            with self.assertRaises(RuntimeError):
                breaker.call(fail)
        self.assertEqual(breaker.state, 'open')
        with self.assertRaises(resilience.CircuitOpen):
            breaker.call(lambda: 'ok')
        now[0] = 61.0
        self.assertEqual(breaker.state, 'half_open')
        self.assertEqual(breaker.call(lambda: 'ok'), 'ok')
        self.assertEqual(breaker.state, 'closed')

    def test_job_queue_idempotent_key_runs_once(self):
        queue = resilience.JobQueue(max_workers=1, max_pending=4)
        calls = []
        done = threading.Event()

        def work():
            calls.append(1)
            done.set()
            return 42

        first = queue.submit('import-1', work)
        second = queue.submit('import-1', work)
        self.assertEqual(first, second)
        self.assertTrue(done.wait(5))
        for _ in range(50):
            if queue.status('import-1')['status'] == 'done':
                break
            time.sleep(0.02)
        self.assertEqual(calls, [1])
        self.assertEqual(queue.status('import-1')['result'], 42)


if __name__ == '__main__':
    unittest.main()
