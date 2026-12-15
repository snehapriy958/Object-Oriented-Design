# Rate Limiter System

An educational Python rate limiter with four interchangeable algorithms, per-client policies, deterministic clocks and safe in-process cleanup. It uses only the standard library. The example is a process-local admission controller, with no network server or distributed store.

## 1. Project Overview

Rate limiting controls how much work a client may submit over time. It protects shared resources, reduces accidental overload and gives callers a predictable way to retry. This project compares fixed windows, exact sliding logs, approximate sliding counters and token buckets through the same interface.

## 2. Problem Statement

For each client request, decide whether quota is available, consume it atomically when allowed, and return a remaining quota and retry delay. Support different policies per client, safe state eviction and concurrent calls. Explain the accuracy, memory and timing trade-offs of each algorithm.

## 3. Functional Requirements

- Four strategies implement fixed window, sliding log, sliding counter and token bucket admission.
- Clients have isolated state and may override the default policy at runtime.
- Results contain the decision, remaining quota, policy, rejection reason and retry delay.
- Token buckets accept positive integer costs, configurable burst capacity and fractional refill rates.
- Global and live-client metrics count accepted and rejected valid requests.
- Inject a monotonic clock or a manually controlled fake clock.
- Remove idle client state only when a fresh state cannot grant extra quota.

## 4. Non-Functional Requirements

The check and consumption for one client are atomic within a single process. Separate client locks permit independent strategy work, while a registry lock protects initialization, policy changes and eviction. The implementation uses exact rational arithmetic for fractional token and counter calculations. It provides no cross-process coordination, durable storage or denial-of-service protection.

## 5. Assumptions and Business Rules

Window policies count one request per call. A nonunit cost is invalid for those policies. Token costs are positive integers no larger than capacity; an impossible cost raises `ValueError` without consuming quota or incrementing metrics. Invalid policies and client IDs also raise `ValueError`.

Time is measured in integer nanoseconds from an arbitrary monotonic origin. Durations must be representable to nanosecond precision. A regressing clock is clamped to the largest timestamp observed by this limiter, so it cannot restore quota early. Fake clocks can move backward for tests. Window boundaries align with the clock origin.

`configure_client` resets that client's state and live metrics even if the new policy is identical. The override survives cleanup. Global metrics remain cumulative. This reset deliberately grants fresh quota, so administrative policy changes require authorization in a real service.

Window results report the number of whole requests that fit immediately. Bucket results report exact fractional tokens remaining. Retry delay is the earliest eligibility under the current state assuming no intervening requests, rounded upward to a nanosecond internally. The public duration is in seconds; `retry_after_header` rounds up to whole seconds. Successful results have no retry delay.

## 6. Approach and Design Thinking

A single counter and timestamp can implement a fixed window, but a boundary allows a burst from two adjacent windows. An exact rolling window stores each accepted timestamp. A weighted counter uses constant state by assuming previous-window requests were distributed uniformly. A token bucket represents accumulated capacity and supports varying request costs.

The strategy interface separates algorithm state and admission rules from client management. The limiter owns state, locking and metrics. Clock injection makes boundaries reproducible. A registry lock protects the mapping and is acquired before any client lock. Strategy execution occurs with the client lock held after the registry lock is released.

```mermaid
flowchart LR
    C[Client request] --> L[RateLimiter]
    L --> R[Client registry and policies]
    L --> S[Selected strategy]
    L --> K[Clock]
    L --> M[Metrics]
    S --> D[Per-client state]
    L --> A[Allow or reject result]
```

## 7. UML Class Diagram

```mermaid
classDiagram
    class Clock {
        <<abstract>>
        +now_ns() int
    }
    class RateLimitStrategy {
        <<abstract>>
        +create(policy, now) state
        +consume(state, policy, now, cost) decision
        +can_discard(state, policy, now) bool
    }
    class RateLimiter {
        +check(client_id, cost) RateLimitResult
        +configure_client(client_id, policy)
        +cleanup(idle_seconds) int
        +metrics() RateLimitMetrics
        +client_metrics(client_id) RateLimitMetrics
    }
    class RateLimitPolicy {
        +Algorithm algorithm
        +int limit
        +window_seconds
        +int burst_capacity
        +refill_per_second
    }
    class ClientState {
        +RateLimitPolicy policy
        +last_access
        +accepted
        +rejected
    }
    Clock <|-- SystemClock
    Clock <|-- FakeClock
    RateLimitStrategy <|-- FixedWindowCounter
    RateLimitStrategy <|-- SlidingWindowLog
    RateLimitStrategy <|-- SlidingWindowCounter
    RateLimitStrategy <|-- TokenBucket
    RateLimiter --> Clock
    RateLimiter --> RateLimitStrategy
    RateLimiter "1" *-- "*" ClientState
    ClientState --> RateLimitPolicy
    RateLimiter --> RateLimitResult
    RateLimiter --> RateLimitMetrics
```

## 8. Class-by-Class Explanation

| Class | Role |
|---|---|
| `Clock`, `SystemClock`, `FakeClock` | Abstract elapsed time, use `monotonic_ns`, or control time in tests. |
| `Algorithm` | Identifies the four built-in policy choices. |
| `RateLimitPolicy` | Validated immutable limit, window, capacity and refill configuration. |
| `RateLimitResult` | Immutable decision and retry information. |
| `RateLimitMetrics` | Snapshot of accepted and rejected request counts. |
| `RateLimitStrategy` | Contract for creating, consuming and safely discarding state. |
| `FixedWindowCounter` | Counts accepted requests in an aligned window. |
| `SlidingWindowLog` | Stores accepted timestamps in a deque and expires old entries. |
| `SlidingWindowCounter` | Estimates rolling usage from two aligned counters. |
| `TokenBucket` | Refills tokens lazily and consumes the requested cost. |
| `ClientState` | Holds one policy, algorithm state, counters, last access and a mutex. |
| `RateLimiter` | Coordinates the registry, clock, policy updates, cleanup and metrics. |

## 9. System Workflow

```mermaid
flowchart TD
    A[Validate client and cost] --> B[Lock registry and find policy]
    B --> C[Find or create client state]
    C --> D[Acquire client lock]
    D --> E[Release registry lock]
    E --> F[Refresh state and check quota]
    F --> G{Enough quota?}
    G -- Yes --> H[Consume quota]
    G -- No --> I[Compute retry delay]
    H --> J[Update metrics and release client lock]
    I --> J
    J --> K[Return result]
```

```mermaid
sequenceDiagram
    participant A as Request A
    participant B as Request B
    participant L as Limiter
    A->>L: acquire registry and client lock
    A->>L: release registry, check and consume
    B->>L: acquire registry, wait for client lock
    A->>L: update metrics, release client lock
    B->>L: acquire client lock and release registry
    B->>L: check updated quota
    B->>L: release client lock
```

```mermaid
flowchart TD
    A[Lock registry] --> B[Inspect client under its lock]
    B --> C{Idle long enough?}
    C -- No --> F[Keep state]
    C -- Yes --> D{Fresh state equivalent?}
    D -- No --> F
    D -- Yes --> E[Remove state]
    E --> G[Release locks]
    F --> G
```

The cleanup workflow repeats the per-client check while holding the registry lock. It never removes a state while a request is consuming it.

## 10. Implementation Explanation and Algorithm Workflows

### Fixed window

Compute `window = floor(now / duration)`. Reset the count when the window changes. Accept if count is below the limit, then increment. Rejections leave the count unchanged. Retry is the next boundary minus now.

```text
Window 0 [0, 10)       Window 1 [10, 20)
                  AAAAA | AAAAA
                  9.9s  | 10.0s
```

This admits ten requests across the boundary for a limit of five. The per-window invariant still holds.

### Sliding window log

Remove accepted timestamps `<= now - duration`, then accept if the deque length is below the limit. The active interval is `(now - duration, now]`. The oldest retained timestamp determines retry time when full. Each accepted timestamp is appended once and removed once.

```text
At t=6, window (−4, 6]       deque [0, 2, 4]   reject
At t=10, window (0, 10]      deque [2, 4]      accept 10
After acceptance             deque [2, 4, 10]
```

### Sliding window counter

Let `W` be duration, `e` elapsed time within the current window, `P` previous count and `C` current count. The estimate is `P × (1 − e/W) + C`. Admit only when `estimate + 1 <= limit`. Rotate current into previous on one window advance; clear both when two or more windows pass.

```text
Previous [0,10) count 8  | Current [10,20), count 3
                         | t=14: estimate = 8 × 0.6 + 3 = 7.8
```

The estimate assumes uniform arrival times in the previous window. Real arrivals can cluster, so it can overestimate or underestimate exact rolling usage. Remaining is the floor of available estimated request capacity. Retry solves the linear decay within the current window or across its next boundary.

For example, put eight requests at t=9 with a limit of ten and width ten. At t=14 the estimate of the previous count is 4.8. Five more requests fit the estimate, although the exact rolling interval `(4,14]` contains thirteen requests. Conversely, a burst at the start of a window can be overcounted after it has already expired from the exact log.

For a rejection with previous count `P > 0` and current count `C <= limit - 1`, the current-window delay is the ceiling of `(estimate - (limit - 1)) × W / P` in nanoseconds when it fits before the boundary. Otherwise advance to the next boundary and let the current count decay as the new previous count. This calculation assumes no intervening requests.

### Token bucket

Refill lazily using `tokens = min(capacity, tokens + elapsed × rate)`. If tokens cover the request cost, subtract the cost. Otherwise retry after `(cost − tokens) / rate`, rounded up to a nanosecond. Capacity controls burst size and rate controls sustained token throughput.

```text
Capacity 5, refill 2/s
Start [● ● ● ● ●]  cost 3 -> [● ●]  cost 2 -> []
Wait 1.5s -> [● ● ●]  cost 3 -> []
```

### Leaky bucket comparison

A queue based leaky bucket buffers arrivals and drains at a configured rate. A finite queue rejects or sheds overflow. It smooths output, potentially adding latency. A token bucket permits bursts up to capacity and makes immediate admission decisions. Leaky bucket shaping is conceptual here and has no implementation in this project.

### Method behavior

- `now_ns` supplies elapsed time. `FakeClock.advance` and `set` change test time under a lock.
- `RateLimitPolicy.__post_init__` validates numbers and converts durations and rates to exact representations. `window_ns` and `capacity` expose derived values.
- Each strategy's `create` initializes fresh state, `consume` checks and updates it, and `can_discard` determines whether a fresh state is equivalent for future admissions.
- `check` validates input, acquires the client lock, calls the strategy, updates counters and releases the lock in `finally`.
- `configure_client` replaces the policy and removes old state under the registry and client locks.
- `cleanup` checks idle age and strategy-specific safety under the same lock order. A full bucket, expired log or expired window state can be removed.
- `metrics` returns cumulative counters. `client_metrics` returns a live-state snapshot or `None`. `client_count` reports live state count.
- `retry_after_header` rounds a rejected result's delay to an integer number of seconds.

## 11. Detailed Dry Runs

1. **Fixed window exhaustion.** Limit 5 per 10 seconds. At t=0, requests 1–5 move count from 0 to 5. Requests 6–7 fail with 10 seconds until reset. Count stays 5.
2. **Boundary burst.** At t=9.9 accept five requests in window 0. At t=10 accept five in window 1. Ten requests fit within 0.1 seconds across the boundary.
3. **Sliding log.** Limit 3 per 10 seconds. Accept at 0, 2 and 4, producing `[0,2,4]`. At 6 reject with retry 4 seconds. At 10 expire 0, accept and retain `[2,4,10]`.
4. **Weighted counter.** With previous 8, current 3, width 10 and elapsed 4, estimate is 7.8. For limit 10, the next request fits at 8.8. Two more fit, reaching 9.8, then another is rejected until t=15 if no requests arrive.
5. **Bucket burst.** Capacity 5, rate 2/s. Five immediate unit requests empty the bucket. Requests six and seven fail with 0.5 seconds retry each. Rejection consumes no tokens.
6. **Refill.** An empty bucket at t=0 advances 1.5 seconds. Three tokens refill. A cost of 3 succeeds and leaves zero.
7. **Weighted costs.** Start with capacity 5. A cost of 3 leaves 2; a cost of 2 leaves 0. Cost 1 is rejected until refill. Cost 6 is invalid.
8. **Isolation.** Alice has a limit of 2 and exhausts it. Bob's first request uses a separate state and succeeds with one remaining.
9. **Concurrent requests.** One hundred threads meet at a barrier and use the same fixed window with limit 10. With time frozen, the client mutex permits exactly ten successes and ninety rejections.
10. **Retry delay.** A log full at timestamps 0, 2, 4 and t=6 retries after 4 seconds. A fixed window at t=6 retries after 4 seconds. A bucket with zero tokens at 2/s needs 0.5 seconds for cost 1.
11. **Cleanup.** A fixed window exhausted at t=1 cannot be removed at t=2 even with idle threshold zero. At t=10 its count has expired and cleanup may remove it. Global metrics remain.
12. **Comparison.** The demonstration submits the same timestamps to all four policies. Its actual output is shown in section 20. Differences follow from each policy's window or refill model.
13. **Policy change.** Alice exhausts a limit of 2. Configure a new limit of 1 and reset state. Her next request succeeds, the following one fails, and Bob is unaffected.
14. **Invalid input.** Limit zero, negative refill, a nonpositive window or a cost above bucket capacity raises `ValueError` before quota consumption. No accepted or rejected metric is added.
15. **Long inactivity.** After several windows, the counter drops old counts, the log expires timestamps, and a bucket refills only to capacity. Safe cleanup can discard each equivalent state.

## 12. OOP Principles

Abstraction defines clock and strategy contracts. Encapsulation keeps client state and locks inside the limiter. Strategy subclasses provide polymorphic admission behavior. Composition connects a limiter to its clock and strategies. Immutable policies and results prevent accidental changes to stored configuration.

## 13. SOLID Principles

Single responsibility separates time, policy, algorithm and coordination. Open/closed supports replacing a strategy through the injected mapping. Adding a named built-in algorithm also requires extending the enum and default registry. Liskov substitution requires strategies to obey the state and cleanup contract. Interface segregation keeps clock and strategy interfaces narrow. Dependency inversion lets the coordinator depend on those abstractions.

## 14. Design Patterns and Comparisons

Strategy selects the algorithm at runtime through a policy. Each strategy owns its state representation, while the limiter owns synchronization. Dependency injection supplies the clock and optional strategy mapping.

| Algorithm | Accuracy | Per-client state | Burst behavior |
|---|---|---|---|
| Fixed window | Exact per aligned window | O(1) | Up to two windows near a boundary |
| Sliding log | Exact rolling request count | O(limit) | Limits any rolling interval |
| Sliding counter | Approximate rolling count | O(1) | Depends on distribution within prior window |
| Token bucket | Exact token accounting | O(1) | Capacity allows immediate bursts |

Leaky bucket is useful for shaping output at a steady rate. It requires queue and overflow policies when buffering traffic. It is a conceptual comparison only.

## 15. Time and Space Complexity

Let `C` be live clients, `L` the window limit, and `S` the number of timestamps expired in one call. Dictionary lookup is average O(1), with pathological hash collisions potentially O(C). Fixed, counter and bucket strategy operations use O(1) arithmetic operations and O(1) state per client. Rational arithmetic cost also depends on integer bit length.

The log uses O(L) state per client. One call can expire O(L) timestamps and costs O(S + 1). Across requests each timestamp is appended and removed once, giving amortized O(1) work per request. Cleanup scans O(C) states and uses O(C) temporary references for its snapshot. Lock waiting and scheduling can dominate elapsed time.

## 16. Edge Cases and Error Handling

Exact boundary timestamps expire from the log. Zero elapsed time does not refill tokens. Long inactivity rotates counters and caps token refill. Clock regression is clamped. Invalid IDs, costs and policies fail before consumption. A cleanup threshold alone never permits deletion of state with live quota effects.

## 17. Repository Structure

```text
rate-limiter/
├── README.md
├── rate_limiter.py
├── main.py
└── tests/
    └── test_rate_limiter.py
```

`rate_limiter.py` contains the domain and strategies. `main.py` compares policies with a fake clock. The unittest suite covers boundaries, randomized references, metrics, cleanup and actual threads.

## 18. How to Run

From `rate-limiter`, run `python main.py`. Python 3.10 or later is required.

## 19. Testing

Run `python -m unittest discover -s tests -v` and `python -m compileall -q .`. The tests use seeded random inputs for independent fixed, log, counter and bucket models. Barriers and events coordinate real threads without sleep-based timing. The counter is checked against its weighted rule.

## 20. Example Input and Output

The demo sends requests at seconds 0, 0, 0, 0, 0, 1, 2, 5, 9, 10, 10 and 11. All windows have limit 5 and width 10 seconds. The bucket has capacity 5 and refill 0.5 tokens per second.

```text
fixed_window: A A A A A R R R R A A A (accepted=8, rejected=4)
sliding_log: A A A A A R R R R A A A (accepted=8, rejected=4)
sliding_counter: A A A A A R R R R R R R (accepted=5, rejected=7)
token_bucket: A A A A A R A A A A A R (accepted=10, rejected=2)
cost=3, allowed=True, tokens=2, retry=None
cost=2, allowed=True, tokens=0, retry=None
cost=1, allowed=False, tokens=0, retry=0.5
after 1.5s: allowed=True, tokens=0
```

`A` means accepted and `R` means rejected. The weighted counter includes the incoming request in its admission estimate, which explains its conservative behavior at the boundary in this trace.

## 21. Design Trade-offs and Limitations

The registry lock can contend under high client churn, and cleanup briefly holds it while checking each state. Per-client locks protect compound check-and-update operations. The Python GIL does not make a sequence of operations atomic. Lock ordering is registry then client; no operation reacquires the registry while holding a client lock. Metrics use a separate lock acquired after the client lock, with no reverse acquisition.

Fixed windows can burst at boundaries. Logs trade memory for exact rolling limits. Weighted counters approximate uniform traffic and cannot enforce an exact rolling limit. Token buckets control burst and average rate rather than a strict request count in every rolling window. Client policy reset grants fresh quota. Live-client metrics disappear with state; cumulative metrics persist until the limiter is discarded.

For `n` accepted log entries over interval `T`, acceptance rate is accepted / total and rejection rate is rejected / total. Throughput is accepted / T. With 80 accepted and 20 rejected in 10 seconds, rates are 80% and 20%, and throughput is 8 requests/s. An idle full bucket with capacity 5 and refill 2/s can admit at most 5 + 2T tokens over T seconds, subject to discrete costs.

## 22. Future Improvements and Production Considerations

An API gateway, NGINX or Envoy can apply coarse limits before traffic reaches a service. FastAPI middleware or Spring Boot filters can enforce endpoint and tenant policies. Return HTTP 429 for quota exhaustion and a Retry-After header when meaningful. Trust only authenticated client identity and trusted proxy metadata.

Multiple application servers have separate Python locks and state. A distributed limiter needs a shared authority. Redis `INCR` can count a fixed window, but expiry and admission must be coordinated. A Lua script can read state, validate quota, update the count and set TTL atomically on the Redis server. A sliding log can use sorted sets with timestamp scores and unique request members, removing expired scores before counting. A bucket script can update tokens and last-refill time in one operation. In Redis Cluster, keys accessed by one script must share a hash slot.

Redis replication and failover can lose recent writes. Network partitions and multi-region coordination force choices between availability and strict global limits. Server time or a consistent time source reduces clock skew; local monotonic timestamps cannot be compared across machines. Choose fail-open or fail-closed behavior per endpoint and document the risk. Local limits plus a shared budget can reduce hot keys, with bounded or estimated overshoot.

```mermaid
flowchart LR
    C[Authenticated client] --> G[API gateway or proxy]
    G --> R[Redis atomic script]
    R --> D{Allowed?}
    D -- Yes --> S[Application service]
    D -- No --> H[HTTP 429 and Retry-After]
    G --> M[Metrics and tracing]
```

An illustrative fixed window script can keep the window ID and count in one hash. The gateway supplies a trusted positive limit and width in milliseconds. The script obtains Redis server time, checks and updates the count, and sets expiry as one server operation. This is a production design sketch and is not executed by the Python demo.

```lua
local limit = tonumber(ARGV[1])
local width = tonumber(ARGV[2])
if not limit or not width or limit < 1 or width < 1 then
    return redis.error_reply('invalid policy')
end
local t = redis.call('TIME')
local now = t[1] * 1000 + math.floor(t[2] / 1000)
local window = math.floor(now / width)
local reset = (window + 1) * width
local old = redis.call('HMGET', KEYS[1], 'window', 'count')
local count = 0
if tonumber(old[1]) == window then count = tonumber(old[2]) or 0 end
if count >= limit then return {0, 0, reset - now} end
count = count + 1
redis.call('HSET', KEYS[1], 'window', window, 'count', count)
redis.call('PEXPIRE', KEYS[1], reset - now)
return {1, limit - count, 0}
```

Concurrent scripts on the same Redis server cannot interleave their check and update. A real deployment must validate integer arguments and key ownership, define policy versioning, handle Redis errors and bound script work. Atomic script execution cannot recover writes lost during failover. A hierarchy of tenant and user keys needs coordinated checks before any consumption, and cluster keys must share a slot for a single script.

Multi-tenant systems can combine tenant, user and endpoint limits. Authentication endpoints need abuse controls and careful identity selection. Financial APIs may fail closed for sensitive operations. Search and vector search can charge higher token costs for expensive requests. LLM inference can budget prompt and output tokens, reserving an estimate and reconciling actual usage. Agent execution can charge tool calls, time or cost against a session budget. These are conceptual integrations. This implementation does not perform distributed coordination or cost reconciliation.

Use Prometheus metrics, Grafana dashboards and distributed tracing for decisions, latency, cardinality, cleanup and failures. Kubernetes and load balancing scale service instances, while a shared store coordinates global quotas. Backpressure, load shedding, circuit breakers, exponential backoff and jitter complement rate limiting. A limiter alone cannot absorb a distributed denial-of-service attack.

## 23. Interview Questions and Answers

### Beginner

1. **What is rate limiting?** Restricting admission according to a policy over time to protect a resource or enforce a quota. Decide before expensive work begins to protect downstream capacity.
2. **What is a client?** A stable identity such as an authenticated user, tenant or API key whose requests share state. Use authenticated identity because arbitrary headers can be changed by callers.
3. **What is a quota?** The allowed amount of work, measured here in requests or tokens. A budget may count requests, bytes or estimated computational cost.
4. **What is burst traffic?** A short period with a higher arrival rate than the sustained rate. A burst allowance supports interactive traffic while bounding immediate work.
5. **What is throughput?** The amount of accepted work per unit of time. Rejected attempts are tracked separately from accepted throughput.
6. **What does HTTP 429 mean?** The caller exceeded a rate limit and may retry according to the policy. The response can include a delay until current state permits another attempt.
7. **What is Retry-After?** An HTTP response field that can specify a delay in seconds or an HTTP date. Round fractional delays upward when returning whole seconds.
8. **What does a fixed window count?** Accepted requests in one aligned time interval. Divide the timestamp by window duration and take the floor.
9. **Why use a deque for a log?** Appending and removing timestamps at opposite ends are efficient. Deque end operations avoid shifting other timestamps.
10. **What is a token bucket?** A bounded token balance that refills at a configured rate and pays for accepted requests. Lazy refill caps the balance before checking the next cost.
11. **What is a leaky bucket?** A traffic shaping model that drains a queue at a controlled rate with an overflow policy. A finite queue needs an overflow policy when arrivals exceed its drain rate.
12. **Why inject a clock?** Tests can exercise exact boundaries without sleeping. A fake clock can advance one full window without waiting.
13. **What is a monotonic clock?** A clock intended for measuring elapsed time without wall clock adjustments. Wall clock adjustments can distort elapsed-time accounting.
14. **What is client isolation?** One client's quota consumption does not alter another client's state. The registry creates a separate state and mutex for each active client.
15. **What does remaining mean?** Whole immediately available requests for windows, or available tokens for a bucket. A bucket with half a token cannot pay a unit cost request.

### Intermediate

16. **Why can a fixed window burst?** A client can spend one full quota just before reset and another just after it. A client can spend a full quota immediately before and after a boundary.
17. **How does the log expire entries?** Remove timestamps at or before now minus the window duration. A timestamp exactly one window old is removed before admission.
18. **Why is log removal amortized?** Each accepted timestamp enters once and leaves once, even if one request removes many. An expensive expiration pass removes entries that cannot be removed again.
19. **How much log memory is needed?** Up to the configured limit per live client for unit requests. Rejected requests are never appended, so they do not grow the log.
20. **How does the weighted counter work?** Multiply the previous count by the remaining fraction of the window and add the current count. At 40 percent elapsed, eight previous requests contribute 4.8 to the estimate.
21. **Why include the incoming request?** It must fit after admission, so the check compares estimate plus one to the limit. The implemented comparison includes the incoming request before admission.
22. **When is the counter inaccurate?** Clustered arrivals violate its implicit uniform distribution assumption. An early burst can be overcounted later and a late burst undercounted.
23. **How does counter rotation work?** A single step moves current to previous; a gap of at least two windows clears both. A window ID gap of two or more clears both counters in constant work.
24. **What controls bucket burst size?** Capacity bounds how many tokens can be spent immediately. Capacity five and refill two per second permit five immediate tokens of work.
25. **What controls sustained bucket rate?** The refill rate bounds long-run token consumption. Over long intervals initial capacity becomes a diminishing share of throughput.
26. **Why refill lazily?** Computing elapsed time on demand avoids a background timer for every client. The next check calculates elapsed time without a background timer.
27. **How are fractional tokens represented?** Exact rational values preserve fractions during refill and consumption. Fractions preserve decimal rates and elapsed nanoseconds without binary drift.
28. **What if cost exceeds capacity?** No amount of waiting can make it fit, so validation rejects the request. A cost larger than capacity can never become eligible under the same policy.
29. **How is token retry calculated?** Divide missing tokens by refill rate and round the delay upward to clock precision. A deficit of one token at two tokens per second needs half a second.
30. **Why round Retry-After up?** Rounding down could tell the caller to retry before quota is available. Returning zero too early can cause repeated retries at the gateway.

### Advanced algorithms

31. **Is a sliding log always O(1)?** A single call can remove O(L) expired entries, although total removal work is amortized. A single expiration loop may remove every timestamp retained for that client.
32. **Can weighted counters enforce exact rolling limits?** No. They discard individual timestamps and estimate previous usage. The estimate can admit more or reject more than a true rolling log.
33. **How is counter retry computed?** Solve the linear decay needed for estimate plus one to fit, considering the next window if necessary. If current usage is too high, calculate decay after the next boundary.
34. **What happens after a long gap?** Old window counts lose influence, logs expire and buckets refill to their cap. Several elapsed windows can be handled without visiting each one.
35. **Why use nanoseconds?** Integer elapsed timestamps make boundaries explicit and avoid floating point drift in state. Integer timestamps permit precise boundary tests and explicit retry rounding.
36. **Why use fractions for rates?** A rate such as 0.3 tokens/s can be accumulated exactly without repeated binary rounding. Float inputs are converted through decimal spelling before rational arithmetic.
37. **Can the bucket go negative?** Admission subtracts only after confirming sufficient tokens. A rejected check refreshes the balance without subtracting the requested cost.
38. **How does bucket throughput differ from a rolling limit?** The bucket bounds token supply over time and permits an initial burst. A bucket with capacity five can admit five unit requests at once.
39. **What is a leaky bucket queue capacity?** The maximum buffered work before overflow is rejected or shed. Queued work can increase latency while the leaky bucket drains.
40. **When choose a log?** When exact rolling request counts justify per-request timestamp memory. An endpoint with variable cost can charge several tokens for one request.

### Design trade-offs

41. **What does Strategy separate?** The admission algorithm from client registry, policy management and metrics. The coordinator can switch policies without knowing their internal state.
42. **How can a strategy be replaced?** Inject a mapping satisfying the strategy contract for each supported algorithm. A replacement must implement creation, consumption and safe discard.
43. **Why retain an enum?** It makes built-in policy selection explicit; adding a named algorithm requires updating the registry and enum. The enum catches unknown algorithm names during validation.
44. **Why not share one counter across clients?** A busy client would consume another client's quota. A busy client would otherwise exhaust quota for unrelated callers.
45. **Why reset on policy change?** It gives clear semantics across incompatible state representations, while granting fresh quota. Resetting grants fresh quota, so policy updates need authorization.
46. **What is an alternative to reset?** Migrate compatible state conservatively using a defined conversion and policy version. Migration can preserve spent quota when old and new policies are compatible.
47. **Why keep overrides after cleanup?** Deleting usage state should not silently change the client's policy. Deleting an override during cleanup would switch the client to the default.
48. **Why can a bucket not always be evicted?** Recreating a partially refilled bucket would grant tokens early. Recreating a partially refilled bucket grants tokens before they are earned.
49. **Why can a log be discarded after its last timestamp expires?** No stored acceptance can affect any later rolling window. When all timestamps expire, a fresh log makes the same future decisions.
50. **What if metrics must survive eviction?** Export durable counters externally; this implementation retains only global totals after eviction. Global totals persist across cleanup while live client counters do not.

### Concurrency and failure handling

51. **What is the critical section?** The check and consumption of a client's quota under its mutex. The strategy and live metrics are updated while the client lock is held.
52. **Why is the GIL insufficient?** Compound reads, decisions and writes can interleave across threads. A thread switch between reading and writing a count can admit excess requests.
53. **How is initialization protected?** The registry lock serializes lookup and creation of client state. Registry synchronization prevents two first requests from creating separate quotas.
54. **How does cleanup avoid races?** It holds the registry lock and acquires the client lock before removing state. Cleanup acquires the client lock before removing its state.
55. **What lock order prevents deadlock?** Registry precedes client; operations never reacquire the registry while holding a client lock. No operation reacquires the registry while holding a client lock.
56. **Why have per-client locks?** Algorithm work for different clients can proceed independently after registry access. Independent clients can execute strategy work concurrently after registry access.
57. **What causes contention?** A hot client, frequent registry operations or cleanup scanning many states can delay other requests. A busy client can queue callers at the registry while another waits for its lock.
58. **What if the clock goes backward?** The limiter clamps it to the greatest observed timestamp, preventing early replenishment. Progress resumes when the clock catches up with its previously observed maximum.
59. **What if a request is invalid?** Validation raises before quota consumption and metrics updates. Invalid costs do not consume quota or contribute to request metrics.
60. **How do tests coordinate concurrent requests?** Barriers start competing threads together and events control a cleanup race. The cleanup test uses events to coordinate an active request and cleanup.
61. **What happens if a process restarts?** In-memory quota and metrics are lost, so clients start with fresh state. A restart loses usage state and may grant fresh quota early.
62. **Why avoid sleeping in tests?** A fake clock and synchronization primitives make boundaries and races reproducible. Controlled time makes boundary assertions independent of machine speed.

### Production scalability

63. **Why is a Python lock insufficient across servers?** Each process has its own memory and lock, so each can independently admit the same client. Load balancing can send the same client to servers with independent quotas.
64. **How does Redis Lua help?** A script can atomically check and update shared state during execution on one Redis server. Keep scripts bounded because they occupy the Redis server while running.
65. **Why combine INCR and expiry?** A counter without expiry leaks state; coordinating them prevents a partial initialization. Atomic initialization and expiry prevent abandoned counters from persisting.
66. **How can sorted sets implement a log?** Store unique request members scored by time, remove expired scores, count and conditionally insert in a script. Members must be unique even when requests share a timestamp.
67. **What is a Redis hot key?** A heavily accessed key can concentrate traffic on one shard and limit throughput. Hash tags can colocate related keys but may concentrate traffic.
68. **How does Redis Cluster affect scripts?** Keys used together must be in the same hash slot, often using a shared hash tag. Keys used together by one cluster script must share a hash slot.
69. **Can failover preserve every decision?** Asynchronous replication can lose recent writes, allowing temporary over-admission. An acknowledged write that has not replicated may disappear on failover.
70. **What is fail-open?** Allowing requests when the limiter is unavailable, accepting overload or abuse risk. A caller can continue during a store outage, so safeguards still matter.
71. **What is fail-closed?** Rejecting when the limiter cannot decide, accepting availability impact. Failing closed can suit sensitive budgets where spending without authority is unacceptable.
72. **How do multi-region limits work?** Coordinate globally for strict limits or allocate regional budgets with explicit overshoot trade-offs. Regional budgets reduce coordination latency but can leave capacity unused elsewhere.
73. **How would a gateway use this design?** Authenticate the caller, derive a policy key, check quota and return 429 with retry information on rejection. A gateway should derive the key from trusted authentication context.
74. **How do tenant and user limits interact?** Check both budgets; atomic multi-budget admission requires a shared transaction or compensation design. An atomic script can check both budgets before debiting when keys share a slot.
75. **How would LLM quotas differ?** Charge estimated input and output tokens, then reconcile actual usage with a durable budget ledger. Actual output tokens may differ from the estimate and require reconciliation.
76. **How can an agent budget tool calls?** Assign costs to tools and enforce a per-run budget before execution, including retry costs. Reserve before executing a tool and account for retries according to budget policy.
77. **Why charge vector searches differently?** Expensive searches consume more shared resources, so weighted token costs can reflect their estimated load. Estimated cost can reflect index size, query complexity or expected work.
78. **What should be monitored?** Decisions, rejection rate, latency, live keys, cleanup, store errors and policy changes. Unbounded client labels in metrics create high cardinality and resource pressure.
79. **Why add retry jitter?** Randomized delays reduce synchronized retry waves after a common reset. Jitter spreads callers that would otherwise retry at the same boundary.
80. **Does rate limiting stop DDoS?** It helps admission control, but upstream capacity, filtering and network protection are also needed. Network filtering and upstream capacity remain necessary for volumetric attacks.
