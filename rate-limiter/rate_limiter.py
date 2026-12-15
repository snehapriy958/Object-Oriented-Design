"""Thread-safe, process-local rate limiting with injectable clocks and strategies."""

from __future__ import annotations

import threading
import time
from abc import ABC, abstractmethod
from collections import deque
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from enum import Enum
from fractions import Fraction
from typing import Any, Mapping

NANOSECONDS = 1_000_000_000
Number = int | float | Decimal | Fraction


def _fraction(value: Number, label: str) -> Fraction:
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, Fraction)):
        raise ValueError(f"{label} must be a finite number.")
    try:
        return Fraction(str(value)) if isinstance(value, float) else Fraction(value)
    except (ValueError, OverflowError, ZeroDivisionError, InvalidOperation) as error:
        raise ValueError(f"{label} must be a finite number.") from error


def _nanoseconds(seconds: Number, label: str, allow_zero: bool = False) -> int:
    value = _fraction(seconds, label) * NANOSECONDS
    if value < 0 or (not allow_zero and value == 0) or value.denominator != 1:
        raise ValueError(f"{label} must be {'nonnegative' if allow_zero else 'positive'} with nanosecond precision.")
    return int(value)


def _positive_int(value: int, label: str) -> None:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise ValueError(f"{label} must be a positive integer.")


def _ceil(value: Fraction) -> int:
    return -(-value.numerator // value.denominator)


class Clock(ABC):
    """Provide elapsed time in integer nanoseconds from an arbitrary origin."""

    @abstractmethod
    def now_ns(self) -> int:
        """Return a monotonic timestamp in nanoseconds."""


class SystemClock(Clock):
    def now_ns(self) -> int:
        return time.monotonic_ns()


class FakeClock(Clock):
    """Thread-safe manual clock. set() also permits regression tests."""

    def __init__(self, seconds: Number = 0) -> None:
        self._time = _nanoseconds(seconds, "Time", allow_zero=True)
        self._lock = threading.Lock()

    def now_ns(self) -> int:
        with self._lock:
            return self._time

    def advance(self, seconds: Number) -> None:
        delta = _nanoseconds(seconds, "Advance", allow_zero=True)
        with self._lock:
            self._time += delta

    def set(self, seconds: Number) -> None:
        timestamp = _nanoseconds(seconds, "Time", allow_zero=True)
        with self._lock:
            self._time = timestamp


class Algorithm(Enum):
    FIXED_WINDOW = "fixed_window"
    SLIDING_LOG = "sliding_log"
    SLIDING_COUNTER = "sliding_counter"
    TOKEN_BUCKET = "token_bucket"


@dataclass(frozen=True)
class RateLimitPolicy:
    """Window limits count requests. Bucket limits count tokens.

    For a bucket, capacity defaults to limit and refill is tokens per second.
    Window strategies accept only unit-cost requests.
    """

    algorithm: Algorithm
    limit: int
    window_seconds: Number = 60
    burst_capacity: int | None = None
    refill_per_second: Number = 1

    def __post_init__(self) -> None:
        if not isinstance(self.algorithm, Algorithm):
            raise ValueError("Unknown rate limiting algorithm.")
        _positive_int(self.limit, "Limit")
        _nanoseconds(self.window_seconds, "Window duration")
        if self.burst_capacity is not None:
            _positive_int(self.burst_capacity, "Burst capacity")
        rate = _fraction(self.refill_per_second, "Refill rate")
        if rate <= 0:
            raise ValueError("Refill rate must be positive.")
        object.__setattr__(self, "window_seconds", Fraction(_nanoseconds(self.window_seconds, "Window duration"), NANOSECONDS))
        object.__setattr__(self, "refill_per_second", rate)

    @property
    def window_ns(self) -> int:
        return _nanoseconds(self.window_seconds, "Window duration")

    @property
    def capacity(self) -> int:
        return self.burst_capacity if self.burst_capacity is not None else self.limit


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    remaining: int | Fraction
    retry_after_seconds: float | None
    policy: RateLimitPolicy
    reason: str | None = None

    @property
    def retry_after_header(self) -> int | None:
        """Whole seconds rounded up for an HTTP Retry-After header."""
        if self.retry_after_seconds is None:
            return None
        return max(1, _ceil(Fraction(str(self.retry_after_seconds))))


@dataclass(frozen=True)
class RateLimitMetrics:
    accepted: int
    rejected: int

    @property
    def total(self) -> int:
        return self.accepted + self.rejected


class RateLimitStrategy(ABC):
    """Operate on state owned and locked by the caller."""

    @abstractmethod
    def create(self, policy: RateLimitPolicy, now: int) -> Any:
        """Create fresh state at now."""

    @abstractmethod
    def consume(self, state: Any, policy: RateLimitPolicy, now: int,
                cost: int) -> tuple[bool, int | Fraction, int | None]:
        """Return allowed, remaining and retry delay in nanoseconds."""

    @abstractmethod
    def can_discard(self, state: Any, policy: RateLimitPolicy, now: int) -> bool:
        """Whether replacing state with fresh state preserves the limit."""


@dataclass
class _FixedState:
    window: int
    count: int = 0


class FixedWindowCounter(RateLimitStrategy):
    def create(self, policy: RateLimitPolicy, now: int) -> _FixedState:
        return _FixedState(now // policy.window_ns)

    def consume(self, state: _FixedState, policy: RateLimitPolicy, now: int,
                cost: int) -> tuple[bool, int, int | None]:
        window = now // policy.window_ns
        if window != state.window:
            state.window, state.count = window, 0
        if state.count < policy.limit:
            state.count += 1
            return True, policy.limit - state.count, None
        return False, 0, (window + 1) * policy.window_ns - now

    def can_discard(self, state: _FixedState, policy: RateLimitPolicy, now: int) -> bool:
        return state.count == 0 or now // policy.window_ns > state.window


class SlidingWindowLog(RateLimitStrategy):
    """Exact rolling limit over (now - window, now]."""

    def create(self, policy: RateLimitPolicy, now: int) -> deque[int]:
        return deque()

    def consume(self, state: deque[int], policy: RateLimitPolicy, now: int,
                cost: int) -> tuple[bool, int, int | None]:
        boundary = now - policy.window_ns
        while state and state[0] <= boundary:
            state.popleft()
        if len(state) < policy.limit:
            state.append(now)
            return True, policy.limit - len(state), None
        return False, 0, state[0] + policy.window_ns - now

    def can_discard(self, state: deque[int], policy: RateLimitPolicy, now: int) -> bool:
        return not state or state[-1] <= now - policy.window_ns


@dataclass
class _CounterState:
    window: int
    previous: int = 0
    current: int = 0


class SlidingWindowCounter(RateLimitStrategy):
    """Approximate rolling count using a linearly weighted previous window."""

    def create(self, policy: RateLimitPolicy, now: int) -> _CounterState:
        return _CounterState(now // policy.window_ns)

    @staticmethod
    def _rotate(state: _CounterState, window: int) -> None:
        if window > state.window:
            state.previous = state.current if window == state.window + 1 else 0
            state.current = 0
            state.window = window

    def consume(self, state: _CounterState, policy: RateLimitPolicy, now: int,
                cost: int) -> tuple[bool, int, int | None]:
        width = policy.window_ns
        window, elapsed = divmod(now, width)
        self._rotate(state, window)
        estimate = Fraction(state.previous * (width - elapsed), width) + state.current
        if estimate + 1 <= policy.limit:
            state.current += 1
            return True, max(0, int(policy.limit - estimate - 1)), None
        target = policy.limit - 1
        if state.previous and state.current <= target:
            delay = _ceil((estimate - target) * width / state.previous)
            if delay <= width - elapsed:
                return False, 0, delay
        # At the next boundary current becomes previous, then decays linearly.
        decay = _ceil(Fraction(max(0, state.current - target) * width, state.current)) if state.current else 0
        return False, 0, width - elapsed + decay

    def can_discard(self, state: _CounterState, policy: RateLimitPolicy, now: int) -> bool:
        self._rotate(state, now // policy.window_ns)
        return state.previous == 0 and state.current == 0


@dataclass
class _BucketState:
    tokens: Fraction
    last: int


class TokenBucket(RateLimitStrategy):
    """Lazy exact rational refill, with integer request costs."""

    def create(self, policy: RateLimitPolicy, now: int) -> _BucketState:
        return _BucketState(Fraction(policy.capacity), now)

    @staticmethod
    def _refill(state: _BucketState, policy: RateLimitPolicy, now: int) -> None:
        elapsed = now - state.last
        state.tokens = min(Fraction(policy.capacity), state.tokens +
                           elapsed * policy.refill_per_second / NANOSECONDS)
        state.last = now

    def consume(self, state: _BucketState, policy: RateLimitPolicy, now: int,
                cost: int) -> tuple[bool, Fraction, int | None]:
        self._refill(state, policy, now)
        if state.tokens >= cost:
            state.tokens -= cost
            return True, state.tokens, None
        delay = _ceil((cost - state.tokens) * NANOSECONDS / policy.refill_per_second)
        return False, state.tokens, delay

    def can_discard(self, state: _BucketState, policy: RateLimitPolicy, now: int) -> bool:
        self._refill(state, policy, now)
        return state.tokens == policy.capacity


@dataclass
class ClientState:
    policy: RateLimitPolicy
    data: Any
    last_access: int
    accepted: int = 0
    rejected: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)


class RateLimiter:
    """Manage isolated client states and atomically apply a selected strategy.

    Registry locks precede client locks. No operation reacquires the registry
    while holding a client lock. Policy changes explicitly reset client state.
    """

    def __init__(self, default_policy: RateLimitPolicy, clock: Clock | None = None,
                 strategies: Mapping[Algorithm, RateLimitStrategy] | None = None) -> None:
        if not isinstance(default_policy, RateLimitPolicy):
            raise ValueError("A default policy is required.")
        self._default = default_policy
        self._clock = clock or SystemClock()
        self._strategies = dict(strategies) if strategies is not None else {
            Algorithm.FIXED_WINDOW: FixedWindowCounter(),
            Algorithm.SLIDING_LOG: SlidingWindowLog(),
            Algorithm.SLIDING_COUNTER: SlidingWindowCounter(),
            Algorithm.TOKEN_BUCKET: TokenBucket(),
        }
        if any(not isinstance(self._strategies.get(algorithm), RateLimitStrategy) for algorithm in Algorithm):
            raise ValueError("A strategy is required for every algorithm.")
        self._registry_lock = threading.Lock()
        self._metrics_lock = threading.Lock()
        self._clients: dict[str, ClientState] = {}
        self._policies: dict[str, RateLimitPolicy] = {}
        self._last_now: int | None = None
        self._accepted = 0
        self._rejected = 0

    @staticmethod
    def _client_id(client_id: str) -> None:
        if not isinstance(client_id, str) or not client_id.strip() or client_id != client_id.strip():
            raise ValueError("Client ID must be a nonempty string without outer spaces.")

    def _now_locked(self) -> int:
        now = self._clock.now_ns()
        if isinstance(now, bool) or not isinstance(now, int):
            raise ValueError("Clock must return integer nanoseconds.")
        self._last_now = now if self._last_now is None else max(self._last_now, now)
        return self._last_now

    def configure_client(self, client_id: str, policy: RateLimitPolicy) -> None:
        """Replace a client's policy and reset its quota immediately."""
        self._client_id(client_id)
        if not isinstance(policy, RateLimitPolicy):
            raise ValueError("A valid policy is required.")
        with self._registry_lock:
            state = self._clients.get(client_id)
            if state is not None:
                with state.lock:
                    del self._clients[client_id]
            self._policies[client_id] = policy

    def check(self, client_id: str, cost: int = 1) -> RateLimitResult:
        """Check and consume quota atomically. Invalid inputs do not count as requests."""
        self._client_id(client_id)
        _positive_int(cost, "Request cost")
        with self._registry_lock:
            policy = self._policies.get(client_id, self._default)
            if policy.algorithm is Algorithm.TOKEN_BUCKET:
                if cost > policy.capacity:
                    raise ValueError("Request cost exceeds bucket capacity.")
            elif cost != 1:
                raise ValueError("Window strategies require a unit request cost.")
            state = self._clients.get(client_id)
            now = self._now_locked()
            if state is None:
                strategy = self._strategies[policy.algorithm]
                state = ClientState(policy, strategy.create(policy, now), now)
                self._clients[client_id] = state
            state.lock.acquire()
        try:
            # Clock samples are ordered by the registry and client lock acquisition.
            state.last_access = now
            strategy = self._strategies[policy.algorithm]
            allowed, remaining, delay = strategy.consume(state.data, policy, now, cost)
            if allowed:
                state.accepted += 1
            else:
                state.rejected += 1
            with self._metrics_lock:
                if allowed:
                    self._accepted += 1
                else:
                    self._rejected += 1
            return RateLimitResult(allowed, remaining, delay / NANOSECONDS if delay is not None else None,
                                   policy, None if allowed else "quota_exhausted")
        finally:
            state.lock.release()

    def cleanup(self, idle_seconds: Number) -> int:
        """Remove idle states only when a fresh state grants no extra quota."""
        idle = _nanoseconds(idle_seconds, "Idle duration", allow_zero=True)
        removed = 0
        with self._registry_lock:
            now = self._now_locked()
            for client_id, state in list(self._clients.items()):
                with state.lock:
                    strategy = self._strategies[state.policy.algorithm]
                    if now - state.last_access >= idle and strategy.can_discard(state.data, state.policy, now):
                        del self._clients[client_id]
                        removed += 1
        return removed

    def metrics(self) -> RateLimitMetrics:
        with self._metrics_lock:
            return RateLimitMetrics(self._accepted, self._rejected)

    def client_metrics(self, client_id: str) -> RateLimitMetrics | None:
        """Return counters for a live state, or None if absent or cleaned up."""
        self._client_id(client_id)
        with self._registry_lock:
            state = self._clients.get(client_id)
            if state is None:
                return None
            with state.lock:
                return RateLimitMetrics(state.accepted, state.rejected)

    def client_count(self) -> int:
        with self._registry_lock:
            return len(self._clients)
