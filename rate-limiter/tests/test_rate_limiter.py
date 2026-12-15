"""Deterministic algorithm, lifecycle and concurrency tests."""

import random
import threading
import unittest
from decimal import Decimal
from fractions import Fraction

from rate_limiter import (
    Algorithm, Clock, FakeClock, FixedWindowCounter, RateLimiter, RateLimitPolicy,
    SlidingWindowCounter, SlidingWindowLog, TokenBucket,
)


class RateLimiterTests(unittest.TestCase):
    def make(self, algorithm, limit=3, **kwargs):
        self.clock = FakeClock()
        return RateLimiter(RateLimitPolicy(algorithm, limit, window_seconds=10, **kwargs), self.clock)

    def test_fixed_window_reset_and_boundary_burst(self):
        limiter = self.make(Algorithm.FIXED_WINDOW, 5)
        self.clock.set(9.9)
        self.assertEqual(sum(limiter.check("a").allowed for _ in range(7)), 5)
        self.assertEqual(limiter.check("a").retry_after_seconds, 0.1)
        self.clock.set(10)
        self.assertEqual(sum(limiter.check("a").allowed for _ in range(5)), 5)
        self.assertEqual(limiter.metrics().accepted, 10)

    def test_sliding_log_expiration_and_exact_boundary(self):
        limiter = self.make(Algorithm.SLIDING_LOG)
        for timestamp in (0, 2, 4):
            self.clock.set(timestamp)
            self.assertTrue(limiter.check("a").allowed)
        self.clock.set(6)
        rejected = limiter.check("a")
        self.assertFalse(rejected.allowed)
        self.assertEqual(rejected.retry_after_seconds, 4)
        self.clock.set(10)
        self.assertTrue(limiter.check("a").allowed)
        self.assertEqual(limiter.check("a").retry_after_seconds, 2)
        self.clock.set(100)
        self.assertEqual(limiter.check("a").remaining, 2)

    def test_sliding_counter_weight_and_rotation(self):
        limiter = self.make(Algorithm.SLIDING_COUNTER, 10)
        for _ in range(8):
            self.assertTrue(limiter.check("a").allowed)
        self.clock.set(10)
        for _ in range(2):
            self.assertTrue(limiter.check("a").allowed)
        self.clock.set(14)
        # Previous 8 * 0.6 + current 2 = 6.8; three more fit.
        self.assertTrue(limiter.check("a").allowed)
        self.assertTrue(limiter.check("a").allowed)
        self.assertTrue(limiter.check("a").allowed)
        denied = limiter.check("a")
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.retry_after_seconds, 1)
        self.clock.set(40)
        self.assertEqual(limiter.check("a").remaining, 9)

    def test_sliding_counter_retry_crosses_window(self):
        limiter = self.make(Algorithm.SLIDING_COUNTER, 2)
        self.assertTrue(limiter.check("a").allowed)
        self.assertTrue(limiter.check("a").allowed)
        self.clock.set(5)
        denied = limiter.check("a")
        self.assertEqual(denied.retry_after_seconds, 10)

    def test_token_refill_weighted_cost_and_capacity(self):
        limiter = self.make(Algorithm.TOKEN_BUCKET, 5, refill_per_second=2)
        self.assertEqual(limiter.check("a", 3).remaining, 2)
        self.assertEqual(limiter.check("a", 2).remaining, 0)
        denied = limiter.check("a", 1)
        self.assertFalse(denied.allowed)
        self.assertEqual(denied.retry_after_seconds, 0.5)
        self.assertEqual(denied.retry_after_header, 1)
        self.clock.advance(1.5)
        self.assertEqual(limiter.check("a", 3).remaining, 0)
        self.clock.advance(100)
        self.assertEqual(limiter.check("a", 1).remaining, 4)

    def test_fractional_refill_uses_exact_arithmetic(self):
        limiter = self.make(Algorithm.TOKEN_BUCKET, 2, refill_per_second=Decimal("0.3"))
        limiter.check("a", 2)
        self.clock.advance(1)
        result = limiter.check("a")
        self.assertEqual(result.remaining, Fraction(3, 10))
        self.assertEqual(result.retry_after_seconds, 2.333333334)
        self.clock.advance(Decimal("2.333333334"))
        self.assertTrue(limiter.check("a").allowed)

    def test_invalid_policy_and_requests_do_not_consume(self):
        for kwargs in ({"limit": 0}, {"limit": -1}, {"limit": True},
                       {"window_seconds": 0}, {"window_seconds": float("inf")},
                       {"burst_capacity": 0}, {"refill_per_second": -1}):
            values = {"algorithm": Algorithm.TOKEN_BUCKET, "limit": 3, **kwargs}
            with self.assertRaises(ValueError):
                RateLimitPolicy(**values)
        limiter = self.make(Algorithm.TOKEN_BUCKET, 3)
        for client, cost in (("", 1), (" a", 1), ("a", 0), ("a", 4), ("a", True)):
            with self.assertRaises(ValueError):
                limiter.check(client, cost)
        self.assertEqual(limiter.client_count(), 0)
        self.assertEqual(limiter.metrics().total, 0)
        self.assertEqual(limiter.check("a", 3).remaining, 0)
        windows = self.make(Algorithm.FIXED_WINDOW)
        with self.assertRaises(ValueError):
            windows.check("a", 2)

    def test_client_isolation_policy_reset_and_metrics(self):
        limiter = self.make(Algorithm.SLIDING_LOG, 2)
        limiter.check("alice")
        limiter.check("alice")
        self.assertFalse(limiter.check("alice").allowed)
        self.assertTrue(limiter.check("bob").allowed)
        self.assertEqual(limiter.client_metrics("alice").rejected, 1)
        limiter.configure_client("alice", RateLimitPolicy(Algorithm.FIXED_WINDOW, 1, 10))
        self.assertTrue(limiter.check("alice").allowed)
        self.assertFalse(limiter.check("alice").allowed)
        self.assertEqual(limiter.client_metrics("alice").total, 2)
        self.assertEqual(limiter.metrics().total, 6)

    def test_clock_regression_is_clamped(self):
        for algorithm in Algorithm:
            limiter = self.make(algorithm, 1)
            self.clock.set(5)
            self.assertTrue(limiter.check("a").allowed)
            self.clock.set(1)
            self.assertFalse(limiter.check("a").allowed)
            self.clock.set(100)
            self.assertTrue(limiter.check("a").allowed)

    def test_clock_origin_can_be_negative(self):
        class NegativeOrigin(Clock):
            timestamp = -10_000_000_000

            def now_ns(self):
                return self.timestamp

        clock = NegativeOrigin()
        limiter = RateLimiter(RateLimitPolicy(Algorithm.FIXED_WINDOW, 1, 10), clock)
        self.assertTrue(limiter.check("a").allowed)
        self.assertFalse(limiter.check("a").allowed)
        clock.timestamp = 0
        self.assertTrue(limiter.check("a").allowed)

    def test_bucket_capacity_can_differ_from_window_limit(self):
        limiter = self.make(Algorithm.TOKEN_BUCKET, 2, burst_capacity=5, refill_per_second=3)
        self.assertEqual(limiter.check("a", 5).remaining, 0)
        self.assertEqual(limiter.check("a", 2).retry_after_seconds, 0.666666667)

    def test_cleanup_preserves_live_limits_and_refills(self):
        for algorithm in Algorithm:
            limiter = self.make(algorithm, 2, refill_per_second=1)
            limiter.check("a")
            limiter.check("a")
            self.assertEqual(limiter.cleanup(0), 0)
            self.assertFalse(limiter.check("a").allowed)
            self.clock.set(30)
            self.assertEqual(limiter.cleanup(5), 1)
            self.assertIsNone(limiter.client_metrics("a"))
            self.assertTrue(limiter.check("a").allowed)
            self.assertEqual(limiter.metrics().total, 4)

    def test_cleanup_does_not_reset_partial_bucket_or_previous_counter(self):
        bucket = self.make(Algorithm.TOKEN_BUCKET, 5, refill_per_second=1)
        bucket.check("a", 5)
        self.clock.set(2)
        self.assertEqual(bucket.cleanup(1), 0)
        self.assertFalse(bucket.check("a", 3).allowed)
        counter = self.make(Algorithm.SLIDING_COUNTER, 2)
        counter.check("a")
        self.clock.set(10)
        self.assertEqual(counter.cleanup(1), 0)
        self.clock.set(20)
        self.assertEqual(counter.cleanup(1), 1)

    def test_seeded_fixed_and_log_reference_models(self):
        for algorithm in (Algorithm.FIXED_WINDOW, Algorithm.SLIDING_LOG):
            limiter = self.make(algorithm, 4)
            rng = random.Random(101)
            times = {"a": [], "b": []}
            now = 0
            for _ in range(700):
                now += rng.randrange(0, 5)
                self.clock.set(now)
                client = rng.choice(("a", "b"))
                if algorithm is Algorithm.FIXED_WINDOW:
                    active = [t for t in times[client] if t // 10 == now // 10]
                else:
                    active = [t for t in times[client] if t > now - 10]
                expected = len(active) < 4
                if expected:
                    times[client].append(now)
                self.assertEqual(limiter.check(client).allowed, expected)

    def test_seeded_token_reference_model(self):
        limiter = self.make(Algorithm.TOKEN_BUCKET, 7, refill_per_second=Fraction(3, 2))
        rng = random.Random(33)
        tokens, now, last = Fraction(7), 0, 0
        for _ in range(500):
            now += rng.randrange(0, 5)
            self.clock.set(Fraction(now, 2))
            cost = rng.randint(1, 7)
            tokens = min(Fraction(7), tokens + Fraction(now - last, 2) * Fraction(3, 2))
            expected = tokens >= cost
            if expected:
                tokens -= cost
            result = limiter.check("a", cost)
            self.assertEqual((result.allowed, result.remaining), (expected, tokens))
            last = now

    def test_seeded_sliding_counter_estimation_model(self):
        limiter = self.make(Algorithm.SLIDING_COUNTER, 5)
        rng = random.Random(21)
        counts = {}
        now = 0
        for _ in range(500):
            now += rng.randrange(0, 4)
            self.clock.set(now)
            window, elapsed = divmod(now, 10)
            estimate = Fraction(counts.get(window - 1, 0) * (10 - elapsed), 10) + counts.get(window, 0)
            expected = estimate + 1 <= 5
            if expected:
                counts[window] = counts.get(window, 0) + 1
            self.assertEqual(limiter.check("a").allowed, expected)

    def test_concurrent_exact_requests_and_initialization(self):
        for algorithm in (Algorithm.FIXED_WINDOW, Algorithm.SLIDING_LOG):
            limiter = self.make(algorithm, 10)
            barrier = threading.Barrier(101)
            results = []
            lock = threading.Lock()
            def request():
                barrier.wait()
                result = limiter.check("shared").allowed
                with lock:
                    results.append(result)
            threads = [threading.Thread(target=request) for _ in range(100)]
            for thread in threads:
                thread.start()
            barrier.wait()
            for thread in threads:
                thread.join(5)
            self.assertTrue(all(not thread.is_alive() for thread in threads))
            self.assertEqual((results.count(True), results.count(False)), (10, 90))
            self.assertEqual(limiter.client_count(), 1)
            self.assertEqual(limiter.metrics().total, 100)

    def test_concurrent_weighted_token_consumption(self):
        limiter = self.make(Algorithm.TOKEN_BUCKET, 10, refill_per_second=1)
        barrier = threading.Barrier(21)
        results = []
        def request():
            barrier.wait()
            results.append(limiter.check("a", 2).allowed)
        threads = [threading.Thread(target=request) for _ in range(20)]
        for thread in threads:
            thread.start()
        barrier.wait()
        for thread in threads:
            thread.join(5)
        self.assertEqual(results.count(True), 5)
        self.assertEqual(results.count(False), 15)

    def test_cleanup_cannot_remove_state_during_request(self):
        entered, release, cleanup_started = threading.Event(), threading.Event(), threading.Event()
        class BlockingFixed(FixedWindowCounter):
            def consume(self, state, policy, now, cost):
                entered.set()
                if not release.wait(5):
                    raise RuntimeError("Test coordination timed out")
                return super().consume(state, policy, now, cost)
        strategies = {Algorithm.FIXED_WINDOW: BlockingFixed(), Algorithm.SLIDING_LOG: SlidingWindowLog(),
                      Algorithm.SLIDING_COUNTER: SlidingWindowCounter(), Algorithm.TOKEN_BUCKET: TokenBucket()}
        clock = FakeClock()
        limiter = RateLimiter(RateLimitPolicy(Algorithm.FIXED_WINDOW, 1, 10), clock, strategies)
        results = []
        request = threading.Thread(target=lambda: results.append(limiter.check("a")))
        def cleanup():
            cleanup_started.set()
            results.append(limiter.cleanup(0))
        cleaner = threading.Thread(target=cleanup)
        request.start()
        self.assertTrue(entered.wait(5))
        cleaner.start()
        self.assertTrue(cleanup_started.wait(5))
        release.set()
        request.join(5)
        cleaner.join(5)
        self.assertFalse(request.is_alive() or cleaner.is_alive())
        self.assertIn(0, results)
        self.assertFalse(limiter.check("a").allowed)


if __name__ == "__main__":
    unittest.main()
