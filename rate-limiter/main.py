"""Compare the four rate limiters on the same deterministic request times."""

from rate_limiter import Algorithm, FakeClock, RateLimiter, RateLimitPolicy


def main() -> None:
    timestamps = (0, 0, 0, 0, 0, 1, 2, 5, 9, 10, 10, 11)
    for algorithm in Algorithm:
        clock = FakeClock()
        policy = RateLimitPolicy(algorithm, limit=5, window_seconds=10,
                                 burst_capacity=5, refill_per_second=0.5)
        limiter = RateLimiter(policy, clock)
        decisions = []
        for timestamp in timestamps:
            clock.set(timestamp)
            decisions.append("A" if limiter.check("alice").allowed else "R")
        metrics = limiter.metrics()
        print(f"{algorithm.value}: {' '.join(decisions)} "
              f"(accepted={metrics.accepted}, rejected={metrics.rejected})")

    clock = FakeClock()
    bucket = RateLimiter(RateLimitPolicy(Algorithm.TOKEN_BUCKET, limit=5,
                                        refill_per_second=2), clock)
    for cost in (3, 2, 1):
        result = bucket.check("api-key", cost)
        print(f"cost={cost}, allowed={result.allowed}, tokens={result.remaining}, "
              f"retry={result.retry_after_seconds}")
    clock.advance(1.5)
    result = bucket.check("api-key", 3)
    print(f"after 1.5s: allowed={result.allowed}, tokens={result.remaining}")


if __name__ == "__main__":
    main()
