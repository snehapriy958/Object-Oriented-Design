# Concurrent Task Scheduler

A Python standard-library, in-memory task scheduler with separate delayed and ready heaps, a fixed worker pool, bounded pending capacity, task retries, cancellation, histories, metrics and deterministic fake-clock support. It demonstrates application-level task scheduling. It is not an operating-system CPU scheduler, durable broker or distributed execution platform.

## 1. Real-World Motivation

Applications often need to run work after a request returns: send a notification, retry a transient operation, process a report, reconcile transactions, ingest a document or run a model job. Starting one new thread per task is expensive and makes admission, prioritization, failure handling and shutdown difficult. A scheduler separates accepting work from executing it and gives each operation an explicit lifecycle.

## 2. Problem Statement, Requirements and Assumptions

`TaskScheduler` accepts Python callables with arguments, IDs, priorities, relative delays and bounded retries. It uses one min-heap for future deadlines, one priority heap for eligible work, a configurable set of reusable workers, idempotency keys, pending capacity, execution records and task/queue metrics.

Assumptions:

- Higher numeric `TaskPriority` values run first: `CRITICAL=20`, `HIGH=10`, `NORMAL=5`, `LOW=1`. Equal-priority ready work is FIFO by ready-queue insertion sequence.
- A delayed task is not eligible before its monotonic deadline. All currently due tasks are promoted before a worker chooses the highest-priority ready task.
- Pending capacity counts `SCHEDULED`, `READY` and `RETRY_WAITING`; it excludes `RUNNING`. Admission is nonblocking and rejects full queues with `QueueFullError`.
- `max_retries` counts retries after the first attempt. `max_attempts = 1 + max_retries`. Retry number 1 is the wait after attempt 1 fails.
- A running Python callable cannot be forcibly stopped. Cancellation is accepted only before it starts.
- Graceful shutdown drains READY and RUNNING tasks, but cancels tasks still waiting for a future delay or retry deadline. A delayed task already due is promoted before shutdown and drains as READY.
- Immediate shutdown cancels all pending work, including READY tasks. Both modes allow running callables to finish.
- Task records and history remain in memory for the scheduler lifetime. The process can lose them on crash.
- Argument tuple/keyword containers are shallow copied on submission. Caller-owned nested mutable objects must not be mutated while work may execute. Result inspection deep-copies values; results should support `copy.deepcopy`.

## 3. Naive and Alternative Scheduling Approaches

**Unsorted list.** Submission appends to a list. Workers scan N tasks to find eligible or highest-priority work, so each selection can cost `O(N)`. Cancellation may be an easy list removal, but concurrent scans and state changes still require locking.

**Sorted list.** Binary search can locate an insertion point in `O(log N)`, but shifting the list remains `O(N)`. Picking the first ready item can be fast, but delayed times and multiple ordering rules complicate maintaining one list.

**Heap approach.** A delayed min-heap orders `(deadline, sequence, task ID, generation)`. A ready min-heap stores `(-priority, ready sequence, task ID, generation)`. Heap minimum lookup is `O(1)`, push/pop are `O(log H)`. A single heap ordered by scheduled time would not rank all already-eligible tasks by priority, so due-time and ready-priority queues are separate.

**Derivation:** isolate commands from workers; maintain authoritative task state in a map; use deadline and priority heaps for distinct ordering; use generation numbers to make stale heap entries harmless; atomically transition pending tasks to RUNNING under a condition lock; run user code outside that lock; then commit result/retry/failure state.

## 4. UML Class Diagram

```mermaid
classDiagram
  class TaskScheduler {
    -tasks: dict
    -delayed: minHeap
    -ready: priorityHeap
    -condition: Condition
    -worker_pool: WorkerPool
    +submit(command, args, kwargs)
    +cancel(task_id)
    +get_task(task_id)
    +shutdown(wait, immediate)
    +metrics()
    +check_invariants()
  }
  class Task {
    <<internal mutable record>>
    +task_id
    +command
    +priority
    +status
    +attempt_count
    +generation
  }
  class TaskSnapshot {
    <<immutable snapshot>>
  }
  class TaskExecutionRecord {
    <<immutable attempt history>>
  }
  class WorkerPool {
    +start()
    +join(timeout)
  }
  class RetryPolicy {
    <<Protocol>>
    +delay_for(retry_number)
  }
  class FixedDelayRetryPolicy {
    +delay_for(retry_number)
  }
  class ExponentialBackoffRetryPolicy {
    +delay_for(retry_number)
  }
  class FakeClock {
    +advance(seconds)
    +add_waker(callback)
  }
  class SchedulerMetrics {
    <<immutable snapshot>>
  }
  TaskScheduler *-- Task
  TaskScheduler *-- WorkerPool
  TaskScheduler --> RetryPolicy
  TaskScheduler --> SchedulerMetrics
  TaskScheduler --> TaskExecutionRecord
  TaskScheduler ..> FakeClock : injected clock
  RetryPolicy <|.. FixedDelayRetryPolicy
  RetryPolicy <|.. ExponentialBackoffRetryPolicy
```

## 5. System Architecture and Producer–Consumer Flow

```mermaid
flowchart LR
  Producer[Caller / producer] --> Submit[TaskScheduler.submit]
  Submit --> Registry[(Task registry + idempotency map)]
  Submit --> Delayed[(Delayed min-heap)]
  Submit --> Ready[(Ready priority heap)]
  Clock[Monotonic clock] --> Promote[Promote due tasks]
  Delayed --> Promote --> Ready
  Ready --> Workers[Fixed worker pool]
  Workers --> Call[Callable runs outside state lock]
  Call --> Commit[Result / history / retry / failure]
  Commit --> Registry
```

Delayed queue order:

```text
earliest deadline → lower insertion sequence → task ID → generation
```

Ready queue order:

```text
highest priority (negative priority in min-heap)
→ earliest ready insertion sequence → task ID → generation
```

```mermaid
sequenceDiagram
  participant P as Producer
  participant S as Scheduler
  participant C as Condition
  participant H as Ready heap
  participant W as Worker
  P->>S: submit task
  S->>H: enqueue eligible task
  S->>C: notify waiters under lock
  W->>C: wait in predicate loop
  C-->>W: notification
  W->>H: pop valid highest-priority item
  W->>S: mark RUNNING, release lock
  W->>W: execute callable outside lock
  W->>S: record result/attempt and notify
```

## 6. Classes and Public Methods

- `TaskPriority`: stable priority values; larger is more urgent.
- `TaskStatus`: `SCHEDULED`, `READY`, `RUNNING`, `RETRY_WAITING`, `SUCCEEDED`, `FAILED`, `CANCELLED`. The final three are terminal.
- `SchedulerStatus`: `RUNNING`, `SHUTTING_DOWN`, `TERMINATED`.
- `Task`: private mutable record for command, copied argument containers, deadlines, state, attempt limits, generation, result and idempotency signature. It is never returned directly.
- `TaskSnapshot`: frozen inspection record; a successful result is deep-copied before it leaves the scheduler.
- `TaskExecutionRecord`: immutable record for one attempt, including outcome and duration.
- `SchedulerMetrics`: immutable totals and current queue/task counts.
- `RetryPolicy`: strategy protocol `delay_for(retry_number)`.
- `FixedDelayRetryPolicy`: constant retry interval.
- `ExponentialBackoffRetryPolicy`: capped exponential delay.
- `Clock` / `SystemClock`: monotonic deadline source. `FakeClock.advance` moves deterministically and wakes attached workers.
- `WorkerPool`: starts a fixed number of reusable non-daemon threads and joins them without self-joining.
- `TaskScheduler.__init__`: validates worker count/capacity, builds queues/condition and starts workers.
- `submit(command, *args, task_id, priority, delay, max_retries, retry_policy, idempotency_key, **kwargs)`: validates, performs idempotency and capacity checks, registers the task and queues it.
- `cancel(task_id)`: atomically marks a pending task cancelled, bumps generation and invalidates old heap entries. Returns false for terminal tasks; raises for unknown or running tasks.
- `get_task(task_id)`: returns a detached `TaskSnapshot`.
- `get_result(task_id)`: returns a deep copy after success, otherwise `None`.
- `execution_history(task_id=None)`: returns immutable all-task or per-task attempt records.
- `metrics()`: returns current state counts and cumulative timings. Queue counts are tasks, while execution/retry metrics count attempts/retry scheduling events.
- `wake()`: condition wake hook for fake clocks.
- `shutdown(wait=True, timeout=None, immediate=False)`: changes lifecycle, applies pending policy, wakes workers, and optionally joins.
- `check_invariants()`: debug audit for task map, status counters, heap ownership, generation validity, attempts, capacity and worker limits.
- `_promote_due_locked`, `_push_delayed_locked`, `_push_ready_locked`, `_pop_ready_locked`: private heap operations called under the condition lock.
- `_worker_loop`: predicate-waits, promotes all due tasks, marks one RUNNING atomically, executes without lock and commits outcome under lock.

## 7. Task Lifecycle and Scheduler Lifecycle

```mermaid
stateDiagram-v2
  [*] --> READY: immediate submission
  [*] --> SCHEDULED: delay > 0
  SCHEDULED --> READY: due deadline promoted
  READY --> RUNNING: worker acquires atomically
  RUNNING --> SUCCEEDED: callable returns
  RUNNING --> RETRY_WAITING: failure and retries remain
  RETRY_WAITING --> READY: retry deadline promoted
  RUNNING --> FAILED: permanent failure / retries exhausted
  SCHEDULED --> CANCELLED: cancel or shutdown policy
  READY --> CANCELLED: cancel or immediate shutdown
  RETRY_WAITING --> CANCELLED: cancel or shutdown policy
```

Terminal states cannot return to active states. Running cancellation is rejected. In graceful shutdown, a task whose delayed/retry deadline has already passed is promoted first; future `SCHEDULED` and `RETRY_WAITING` work is cancelled; READY tasks drain. A running task that fails after shutdown becomes FAILED rather than scheduling a new retry.

```mermaid
stateDiagram-v2
  [*] --> RUNNING
  RUNNING --> SHUTTING_DOWN: shutdown called
  SHUTTING_DOWN --> TERMINATED: all workers exit
  TERMINATED --> TERMINATED: repeated shutdown
```

## 8. Heap Algorithms, Ordering and Stale Entries

Python `heapq` implements a min-heap. Insertion bubbles a value up; pop swaps the root with the last item then sifts down; minimum lookup reads index 0. Tuple keys provide deterministic tie-breaking. Monotonic sequence numbers are unique and prevent arbitrary Task objects from being compared.

Delayed items use `(due_monotonic, sequence, task_id, generation)`. Ready items use `(-int(priority), sequence, task_id, generation)`. As a worker acquires a task, it promotes **all** currently due entries before selecting from READY, so an eligible high-priority task does not lose to a due-time ordering in a single combined heap.

Heap deletion by task ID would require a search. Instead cancellation increments task generation and changes authoritative state. Old heap tuples become stale and are skipped when popped. Stale entries are compacted when heap length exceeds `max(64, 3 * active_count + 32)`; rebuild filters valid entries and calls `heapify`. Active counters make the threshold check O(1); compaction itself is O(H). Generation checks prevent a stale tuple from executing a task twice after retries.

## 9. Workers, Condition Variables and Locking

The producer creates registered commands; workers consume ready tasks. Workers sleep using `Condition.wait(timeout)` and recheck a predicate loop after every wake. This handles spurious wakeups. Submission, fake-clock advancement, cancellation, task completion and shutdown notify waiters while holding the condition lock, preventing lost notification races. Deadline waits are computed from monotonic time; earlier new deadlines notify all workers so they recompute their wait.

One condition lock owns scheduler state, maps, heap state, counters and transitions. Queue acquisition/cancellation are atomic under that lock. There is no nested internal lock order. The fake clock copies listeners under its own lock and calls wake hooks after releasing it. The worker releases the condition lock before invoking the user callable and reacquires it only to commit the attempt. Retry policy calculations also occur outside the scheduler lock. Ordinary `Exception` from a task is recorded and does not terminate a worker.

The coarse lock favors correctness and simplicity. It can serialize brief state operations. Per-queue/per-task locks, reader-writer locks or optimistic versions might improve throughput but introduce lock ordering and multi-object atomicity requirements. They are not implemented.

## 10. Clock Semantics and Retry Policies

Scheduling uses an injected **monotonic** clock, which cannot move backwards due to wall-clock correction. Delays are relative seconds. Human-facing timestamps use a separate injected wall clock (`datetime`). A fake clock does not advance automatically; call `advance(seconds)`, which wakes schedulers. A task due at monotonic `t=10` remains ineligible while fake time is below 10.

Fixed delay is `d`. For exponential backoff with retry number `r` beginning at 1:

`delay(r) = min(max_delay, initial_delay * multiplier ** (r - 1))`

So with initial 2, multiplier 3 and max 10, retries wait 2, 6, 10, 10 seconds. A failed attempt at attempt number `a` schedules retry number `a`. Retry waiting occupies no worker thread and still counts against pending capacity. This implementation has no jitter; production full/equal/decorrelated jitter can reduce synchronized retry storms. Retry budgets and circuit breakers can stop repeated dependency failures.

## 11. Cancellation, Idempotency and Backpressure

Pending states can be cancelled. Cancellation and worker acquisition share the same lock, so exactly one transition wins: READY→CANCELLED means it never executes; READY→RUNNING means cancel raises `TaskCancellationError`. A Python thread cannot safely be killed, so running callables are not forcibly interrupted. Cooperative cancellation would require passing a cancellation token to the command and having it poll safely; this API does not provide one.

An idempotency key maps to one retained task ID. Equivalent submissions use the same callable object, same normalized built-in argument data, priority, delay, retry policy and optional task ID. A conflicting key raises `IdempotencyConflictError`. Arbitrary objects compare by identity; mutable nested arguments remain caller-owned. Registration idempotency prevents duplicate records, not duplicate external side effects. A retry can execute multiple times; external effects need their own idempotency key/transaction. This system does not claim at-most-once delivery or exactly-once processing.

Pending capacity includes delayed, ready and retry-waiting tasks; running tasks are excluded. Full capacity is rejected immediately (`QueueFullError`) rather than blocking producers. This admission-control/load-shedding policy bounds pending task memory but does not bound retained completed history or result objects. Blocking backpressure would need timeout, capacity wakeups and shutdown wakeups.

## 12. Graceful and Immediate Shutdown

Graceful shutdown atomically stops submissions, promotes tasks already due, cancels future scheduled/retry-waiting work, preserves READY tasks and wakes all workers. Workers drain ready work and let running commands finish. A task that fails after shutdown does not retry. This policy avoids waiting indefinitely for a task scheduled far in the future.

Immediate shutdown cancels all pending tasks, including ready tasks, but still cannot kill running commands. Repeated calls are safe; an immediate call after graceful shutdown cancels any ready work not yet acquired. `wait=False` returns while workers wind down. `wait=True, timeout=...` joins with a bound and returns whether termination completed. Calling shutdown from a worker skips joining itself. A user callable that never returns can keep its worker and final shutdown alive indefinitely if no timeout is supplied.

## 13. Metrics, Queueing and Scheduling Formulas

`submitted_calls` counts valid submission calls reaching the synchronized scheduler path, including equivalent idempotent repeats. `accepted_tasks` counts unique registered tasks. `rejected_submissions` counts shutdown, duplicate-ID, idempotency-conflict and capacity rejections; validation failures before lock entry are not counted. State counts count tasks, not attempts. `execution_attempts` counts worker acquisitions; `retry_attempts` counts scheduled retry transitions. Cumulative execution/queue durations are per execution attempt. End-to-end duration is counted once when a task reaches success or permanent failure, from initial submission through terminal completion.

For observation interval `Δt`:

- Task throughput = terminal completed tasks / `Δt`.
- Mean execution duration = cumulative attempt execution seconds / execution attempts.
- Mean queue waiting = cumulative ready-eligible-to-start waiting seconds / execution attempts.
- Mean end-to-end latency = terminal task latency sum / terminal tasks.
- Permanent failure rate = permanently FAILED tasks / terminal tasks (or separately report failures over all accepted tasks).
- Worker utilization over a measured interval = worker busy seconds / (`worker_count * interval`), if busy/idle time is instrumented.

Percentile latency (p95/p99) reveals tail delays hidden by an average, but this implementation does not retain a latency histogram and does not report percentiles or worker utilization. Demonstration values are functional output, not performance benchmark results.

## 14. Mandatory Dry Runs (1–8)

For all runs, `P` is the pending count and `R` the running count. Priority values are larger-first. Times below are monotonic seconds; queue tuple contents omit generation where it is zero.

**1. Initialization.** Initial state: no task records, clock 0. Input: scheduler with 2 workers and capacity 10. Intermediates: RUNNING lifecycle, empty delayed/ready heaps, P=0, R=0. Output: two idle workers block on the condition. Invariant: R≤2 and capacity respected.

**2. Immediate submission.** Initial empty, clock 0. Input: `submit(f, 4)`. Intermediates: create unique ID, state READY, ready tuple `(-5, seq, id, 0)`, P=1. Worker pops, state RUNNING, P=0/R=1, executes outside lock. Final: SUCCEEDED or FAILED from callable. Invariant: one authoritative state.

**3. Delayed submission.** Initial clock 10. Input delay 5. Intermediates: due=15; delayed tuple `(15, seq, id, 0)`; state SCHEDULED/P=1. At time 14.9 it remains delayed. At 15 worker promotes to READY. Final: it cannot run before 15. Invariant: monotonic deadline honored.

**4. Several tasks become due.** Initial a due 4 LOW, b due 5 HIGH, c due 5 HIGH; time advances to 8. Worker promotes all three in due/sequence order before popping. Ready heap ranks b/c before a, preserving FIFO between b/c. Final acquisition b, then c, then a. Invariant: eligibility and ready priority are separate.

**5. Priority selection.** A worker is executing blocker; NORMAL, HIGH and LOW tasks queue. After blocker returns, ready tuples rank `-10`, `-5`, `-1`. Execution order HIGH, NORMAL, LOW. Invariant: already-running blocker is not preempted.

**6. Equal-priority FIFO.** Two HIGH tasks enter READY with sequence 11 and 12. Heap ordering compares priority then sequence, so seq 11 runs first. Task ID only breaks otherwise identical tuple ties. Invariant: stable FIFO for equal priority.

**7. Multiple workers.** Two independent commands wait at a test Barrier with two workers. Both must acquire distinct tasks and reach the Barrier. They run concurrently; each decrements R after completion. Invariant: R never exceeds W and one task is not acquired twice.

**8. Success and result.** Command returns `{"ok": True}`. RUNNING→SUCCEEDED; attempt record appended; result retained. `get_result` returns a deep copy. Mutating the caller's copy leaves stored result unchanged. Invariant: history/result match committed attempt.

## 15. Mandatory Dry Runs (9–16)

**9. Exception handling.** Callable raises `ValueError`. Worker catches ordinary Exception, writes FAILED record/error, frees worker; worker loops for another task. Invariant: exception does not kill pool or corrupt counts.

**10. Fixed retry.** Attempt 1 fails at t=20; max_retries=1 and delay=4. State becomes RETRY_WAITING, due=24, P increments, worker is free. At t=24 it promotes and attempt 2 succeeds. Final attempts=2, retry count=1. Invariant: attempts≤2.

**11. Exponential retry.** Initial 2, multiplier 3, cap 10. Attempt 1 fails→retry1 at +2; attempt2 fails→retry2 at +6; attempt3 fails→retry3 at +10. Intermediate deadlines are 2, 8, 18 elapsed. Invariant: cap applied and workers never sleep through backoff.

**12. Retry exhaustion.** max_retries=2 means max_attempts=3. Three failures produce two retry transitions then FAILED. History has attempts 1/2/3; retry metric is 2. Invariant: no fourth attempt.

**13. Cancel retry-waiting.** Failed attempt is waiting until t=50. Cancel changes generation, state CANCELLED and P−1; delayed tuple is stale. Advancing to 50 skips it. Invariant: cancelled task never restarts.

**14. Cancel scheduled.** A task due t=100 is SCHEDULED. Cancel before t=100 marks terminal and makes old heap entry stale. Clock advances; no command executes. Repeated cancel returns false. Invariant: generation/state gate execution.

**15. Cancel ready.** Worker is occupied by a blocker; target is READY. Cancel and worker acquisition serialize under one condition lock. In this run cancel gets lock first: READY→CANCELLED; later worker pop skips stale tuple. Invariant: no cancelled command invocation.

**16. Running cancellation.** Worker has transitioned target to RUNNING and released lock. Cancel raises `TaskCancellationError`; task continues and returns. Final state SUCCEEDED. Invariant: the system never claims a Python thread was force-stopped.

## 16. Mandatory Dry Runs (17–25)

**17. Idempotent duplicate.** Submit command `f(2)` under key K. Same callable/data/priority/delay/policy under K returns same ID and adds no new task. P remains 1. Invariant: one registration and one eventual execution history.

**18. Conflicting idempotency key.** Submit `f(2)` under K, then `f(3)` under K. Frozen built-in argument signature differs; second request raises `IdempotencyConflictError`, no queue change. Invariant: a key has one payload.

**19. Capacity rejection.** Capacity 2 contains one SCHEDULED and one READY. New submission sees P=2 and raises `QueueFullError`; rejected metric increments; no task enters a heap. Running work is excluded by policy. Invariant P≤2.

**20. Stale heap cleanup.** Cancel many far-future tasks; their generation entries are ignored. Once heap length exceeds `max(64,3*active+32)`, compaction keeps valid entries and heapifies. Invariant: valid pending tasks still have one matching entry; stale growth is bounded relative to active queue.

**21. Concurrent producers.** Twelve threads cross a Barrier; eight equivalent submissions share one idempotency key and four use unique keys. The condition lock serializes registry/capacity checks. Output: five accepted task records and consistent shared ID for the equivalent submissions. Invariant: no duplicate registration.

**22. Cancel/acquire race.** One blocker holds the only worker while a target waits. A canceller and blocker release race at a Barrier. If cancel commits first, target is CANCELLED and not executed. If worker acquisition commits first, target is RUNNING and cancel is rejected. Invariant: never both cancelled and executed.

**23. Retry while other work runs.** Task A fails and schedules retry at t=30. It becomes RETRY_WAITING/P=1 and releases its worker. Task B then runs before t=30. Invariant: backoff does not occupy a worker.

**24. Graceful shutdown.** One task RUNNING, one READY, one delayed for t=100. Shutdown transitions RUNNING→SHUTTING_DOWN, cancels future delayed work, rejects submissions, lets READY/RUNNING finish, then workers exit. Invariant: accepted ready work drains; no future delay blocks termination.

**25. Immediate shutdown.** One task RUNNING and another READY. Immediate shutdown cancels READY, wakes workers, and waits for running callable to return. It does not kill that thread. Final statuses CANCELLED and SUCCEEDED (if callable returns). Invariant: no new submissions after shutdown.

## 17. Time and Space Complexity

Let `N` be pending tasks, `W` workers, `H` heap entries including stale entries, `R` retained task records, and `A` execution attempts.

| Operation | Complexity | Notes |
|---|---:|---|
| Task lookup/status lookup | average `O(1)`, worst `O(R)` | Python dictionary assumptions |
| Submission/idempotency lookup | average `O(1)` registry + `O(log H)` heap push | signature creation proportional to built-in args representation size |
| Delayed/ready heap minimum | `O(1)` | peek only |
| Heap insertion/removal | `O(log H)` | binary heap |
| Due promotion | `O(M log H)` for M due entries | all due tasks promoted before selection |
| Worker acquisition | `O(log H)` plus stale entries popped | amortized with compaction |
| Pending cancellation | `O(1)` logical mutation + threshold check; stale cleanup amortized | eager heap search is avoided |
| Retry scheduling | `O(log H)` | no worker sleeps for retry delay |
| Heap compaction | `O(H)` | occasional rebuild/heapify |
| Task snapshot | average `O(1)` + result deep-copy cost | result copy depends on result size |
| Metrics | `O(R)` | current state counts scan retained records |
| History retrieval | `O(A)` overall; filtered retrieval `O(A)` | returns a tuple |
| Worker initialization | `O(W)` time/space | fixed threads |
| Shutdown | `O(R+H)` policy scan plus `O(W)` joins | user callable duration can dominate |

Active queue storage is `O(N+H_stale)`, kept within an active-count-based compaction threshold. Task map, idempotency keys, results and execution history retain `O(R+A)` memory and are not bounded by pending capacity. Worker threads use `O(W)` system resources. Callable execution cost is external to queue complexity.

## 18. OOP, SOLID and Design Patterns

The command is represented by a callable plus owned argument containers; no inheritance is required. Task submission is separate from execution. `TaskSnapshot` and immutable records prevent callers from mutating scheduler state through inspection. Retry policy is injected through a small protocol. `TaskScheduler` coordinates state while `WorkerPool` owns threads and retry strategy owns delay calculation.

- **Command (implemented as callable command):** encapsulates work/arguments and separates submission from invocation. Class-based command objects can implement richer cancellation, serialization or compensation interfaces if needed.
- **Strategy (implemented):** fixed and exponential retry policies are interchangeable.
- **Producer–Consumer / Thread Pool (implemented):** bounded worker count consumes queued work and reuses threads.
- **State machine (implemented via enums and guarded transitions):** one authoritative status; concrete per-state classes would add ceremony for this finite lifecycle.
- **Dependency Injection (implemented):** monotonic and wall clocks plus retry policy can be supplied.
- **Observer (not implemented):** metrics are pulled as snapshots; an event publisher could notify external observers after transitions.
- **Repository (in-memory map only):** task records have no persistence adapter or database.
- **Circuit Breaker / Bulkhead (conceptual):** production dependency protection and resource isolation, not present here.

SOLID: SRP is reflected in WorkerPool, retry policies, clocks and queue methods; OCP permits new policies implementing the protocol; LSP requires a retry policy to return valid nonnegative finite delays; ISP keeps policy APIs small; DIP is partial because TaskScheduler accepts Clock/RetryPolicy abstractions but owns concrete heap/worker implementations. The design does not pretend to be a distributed architecture.

## 19. Testing Methodology and Invariants

Tests use FakeClock for due times and retry deadlines, Events/Barriers/Condition predicates for thread coordination, and bounded timeouts to detect deadlocks. They do not use arbitrary sleep synchronization. A seeded sequential reference model uses a list sorted by priority/submission sequence and independent status bookkeeping; it runs 2,000 operations across two scheduler configurations. This validates deterministic sequential behavior, not thread safety. Separate real-thread tests cover concurrent producer submission, duplicate idempotency, worker acquisition, cancellation race, capacity competition, running shutdown, status inspection and exception survival.

`check_invariants()` validates task IDs/map keys, terminal completion timestamps, attempt limits, status counters, pending limit, running≤workers, idempotency registry, and exact valid heap-entry ownership by task ID/generation. Other tested properties include terminal-state protection, no duplicate worker acquisition, cancellation preventing execution, and shutdown termination. It is a debug audit and not run on each normal operation.

## 20. Operating Systems, Scheduling and Concurrency Concepts

An OS schedules processes/threads on CPUs; this class schedules application-level commands onto worker threads. The scheduler's priorities do not preempt a running task, reserve CPU cores or influence kernel CPU scheduling.

Foundational distinctions: a process has an address space/resources; a thread shares process memory; concurrency is overlapping progress, parallelism is simultaneous execution. Context switching has cost. CPU/process scheduling includes FCFS, SJF, shortest remaining time, priority, Round Robin, multilevel queues and feedback queues. Starvation can affect low priority work; aging gradually increases priority, not implemented here. Priority inversion happens when a low-priority holder delays a higher-priority task; priority inheritance is a mitigation.

Metrics: turnaround is submit-to-finish; waiting is time eligible but not running; response is time to first start; throughput is completions/time; CPU utilization is busy/available time. Worker-pool size and queue latency are not the same as kernel scheduling metrics.

Concurrency vocabulary: producer-consumer and bounded-buffer; critical section, race and data race; mutex, binary/counting semaphores; condition variables, Events, Barriers and monitors; deadlock and Coffman conditions (mutual exclusion, hold-and-wait, no preemption, circular wait); prevention/avoidance/detection and Banker's algorithm; livelock, lock contention, lock ordering, atomics and memory visibility. This design uses one monitor-like condition + lock and a predicate loop. It does not implement a semaphore-based resource allocator or Banker's algorithm.

Threads are useful for I/O-bound work; the GIL usually prevents CPU-bound Python bytecode from scaling across cores in standard CPython. A process pool can execute CPU-bound tasks but needs serialization and process-safe state. Asyncio uses an event loop/coroutines for cooperative I/O and is not a thread pool. Futures/promises represent eventual results. Work stealing can balance per-worker deques but is not used here. Cooperative cancellation requires tasks to yield/check a token.

## 21. Distributed Task Systems and Production Architecture

A production shape may include API gateway → authenticated task submission service → persistent registry (PostgreSQL) → scheduler/priority service → broker (Redis queue, RabbitMQ or Kafka) → distributed worker pools → retry/dead-letter services. Celery, Airflow, Prefect or Temporal add workflow/task execution abstractions; Kubernetes Jobs/CronJobs can run container workloads; AWS SQS/Step Functions are managed queue/workflow options. None is a dependency here.

Workers need acknowledgements, heartbeat, visibility timeout or leases. If a worker disappears, a lease expires and work may redeliver. Fencing tokens prevent an old lease holder from committing after a replacement. Dead-letter queues retain exhausted tasks; retry queues delay reprocessing. At-least-once delivery is common, so idempotent consumers and external idempotency keys matter. A transactional outbox atomically commits business state with an event record. Distributed locks and leader election have failure/partition tradeoffs; lease expiry and fencing are safer than assuming a lock owner is alive.

Distributed deployment adds network partitions, failure detection, duplicate delivery, task ownership, broker partitions, tenant quotas and fairness. Horizontal scaling improves throughput but adds ordering/consistency and operational complexity. Queue partitioning can preserve per-key order while causing hotspots. Tracing should correlate submission, queue wait, attempts and downstream calls. Metrics, structured logs, distributed traces and alerting support diagnosis. PostgreSQL durability, Redis latency, Kafka throughput and RabbitMQ routing differ; choice depends on retention, ordering, replay and operational needs.

Crash recovery requires durable task state, leases and attempt transitions committed atomically. This scheduler is process-local, in-memory, single-instance; it has no persistence, broker acknowledgement, distributed worker execution, replicated history or crash recovery. Its threads are local OS threads, not distributed workers. Trade-offs span consistency, availability, latency, throughput and operational burden.

## 22. AI/ML, Workflow Applications and Production Limitations

Scheduling fits data ingestion, ETL, batch inference, training, hyperparameter searches, embeddings, vector indexing, RAG document pipelines, model evaluation, feature computation, monitoring, GPU jobs, dynamic batching and checkpointing. LLM serving can queue requests by tenant/model, batch compatible prompts and enforce tokens/latency budgets. Agent orchestration can schedule tools with deadlines, concurrency limits and execution budgets; a simple queue does not solve dependency graphs or sandboxing.

Clinical trial matching can submit document extraction, eligibility checks and clinician review tasks with auditability and human oversight. Financial reconciliation can partition accounts/time windows, retry idempotently, retain durable audit records and send unresolved work to a dead-letter queue. These systems need privacy, authorization, deterministic provenance and strict durability beyond this demo.

Conceptual integrations: FastAPI accepts request and records task; Celery dispatches to Redis/RabbitMQ; PostgreSQL stores durable task state; Kubernetes scales workers; GPU-aware scheduling routes model jobs; distributed tracing links API and worker spans. Workflow DAGs use dependency graphs and topological sorting (Kahn's algorithm), cycle detection and critical path scheduling. These are extensions, not implemented dependencies.

Known limits: no persistence or crash recovery; one process and one scheduler lock; no priority aging/fairness; no preemption; no task dependency DAGs, recurring tasks, leases, distributed queues, process/GPU worker, jitter, circuit breaker, tenant quotas or percentiles; retained history/results grow without bound; nested mutable arguments remain caller-owned; a nonreturning callable can block a worker and shutdown; exactly-once external effects are not guaranteed.

## 23. Interview Questions and Answers (1–150)

### Core Task-Scheduler Design

1. **What is a task scheduler?** An application component that accepts work, determines eligibility/order and dispatches it to executors.
2. **How is it different from an OS scheduler?** It chooses application commands; the OS chooses runnable threads/processes for CPU time.
3. **Why separate submission from execution?** Producers can return quickly while worker concurrency, retry, ordering and failure handling remain centralized.
4. **What is a Command?** A request for work packaged with the data needed to execute it later.
5. **Why allow callables instead of requiring a base class?** Python's callable protocol supplies polymorphic invocation without boilerplate inheritance.
6. **When use class-based commands?** When commands need serialization, validation, compensation, versioning or their own lifecycle methods.
7. **What belongs in a Task record?** Identity, command/arguments, priority, timing, state, attempt limit, result/error and idempotency information.
8. **Why expose snapshots?** Callers can inspect immutable state without mutating the scheduler's authoritative task record.
9. **Why deep-copy results?** A mutable return value should not let an inspector mutate stored task result through a shared reference.
10. **What if a result cannot be deep-copied?** Inspection can fail; production APIs should serialize to a supported schema or return an immutable reference contract.
11. **How are IDs made unique?** Default UUIDs plus a synchronized registry; caller-supplied duplicate IDs are rejected.
12. **What states are terminal?** SUCCEEDED, FAILED and CANCELLED; no transition returns them to an active state.
13. **Why separate SCHEDULED and READY?** Deadline eligibility and priority selection are different ordering dimensions.
14. **Why not one heap?** One primary order cannot simultaneously select earliest deadline and highest priority among all eligible tasks.
15. **What does higher numeric priority mean here?** Larger enum values are selected earlier; heap stores their negation.
16. **How break equal-priority ties?** A monotonic ready sequence preserves FIFO order, then task ID/generation complete tuple ordering.
17. **What is nonpreemptive priority scheduling?** Priority selects the next task but does not interrupt already-running work; this scheduler is nonpreemptive.
18. **What is priority starvation?** Low-priority work may wait indefinitely if higher-priority work continually arrives.
19. **How can aging help?** Increase effective priority as wait time grows; not implemented because it changes heap keys and needs periodic reordering.
20. **What is priority inversion?** Low-priority work holds a resource needed by a higher-priority task, indirectly delaying it.
21. **What is FIFO for equal priority?** Tasks at the same priority are selected according to ready insertion sequence.
22. **Why use a sequence counter?** It gives deterministic ties and avoids comparing arbitrary Task objects in heap tuples.
23. **What is a heap?** A complete binary tree stored compactly in an array with the minimum at the root.
24. **What is a min-heap?** Parent keys are no greater than children; root is the smallest tuple.
25. **How simulate a max-heap with `heapq`?** Negate numeric keys so largest values become smallest.

### Queues, Complexity and Time

26. **What is heap push complexity?** `O(log H)` because an item can move along heap height.
27. **What is heap pop complexity?** `O(log H)` for root removal and sift-down.
28. **What is heap-min lookup complexity?** `O(1)` from index zero.
29. **What does heapify cost?** Linear `O(H)` for bottom-up heap construction.
30. **Why not delete a cancelled item from the middle?** A heap has no direct index by task ID; searching costs O(H) unless an indexed heap is maintained.
31. **What is lazy deletion?** Mark authoritative state invalid and skip stale heap tuples when encountered.
32. **What is a generation number?** A version on each task queue placement that makes older tuples invalid after cancel/retry transitions.
33. **Why compact heaps?** Repeated cancellations could otherwise leave large numbers of stale entries in long-lived queues.
34. **How often is compaction done?** When size exceeds `max(64, 3*active+32)`, then filter valid tuples and heapify.
35. **Is cancellation always O(1)?** Logical marking is O(1); occasional compaction is O(H), amortized across many stale entries.
36. **What is a sorted list's cost?** Binary search finds insertion position O(log N), but shifting elements costs O(N).
37. **What is a naive scan's cost?** O(N) per selection to inspect all tasks.
38. **Why use two queues?** Delayed time ordering and ready priority ordering are independent policies.
39. **What happens when multiple tasks are due?** Promote every due valid task before popping one highest-priority ready task.
40. **What is a monotonic clock?** A clock measuring elapsed time that does not go backward due to wall-clock adjustment.
41. **Why not schedule using wall time?** NTP/timezone/manual changes can move wall clock and distort relative deadlines.
42. **What is a deadline?** The time after which a task is eligible; it does not guarantee exact start time.
43. **What is fake time?** A controllable clock for deterministic deadline/retry tests without waiting real durations.
44. **How does fake-clock advance wake workers?** It invokes registered scheduler wake hooks after updating its protected value.
45. **What if time advances before a worker begins waiting?** The worker rechecks the deadline predicate before waiting and sees it is due.

### Workers and Synchronization

46. **What is a worker pool?** A fixed set of reusable threads that execute tasks from a shared queue.
47. **Why reuse threads?** Reduce repeated thread creation and teardown overhead.
48. **What is producer-consumer?** Producers enqueue work while consumers wait and process available items.
49. **What is a condition variable?** A wait/notify primitive paired with a lock for waiting until shared-state predicates change.
50. **Why use a predicate loop?** Wakeups may be spurious or another worker may consume the work first; always recheck the condition.
51. **What is a lost wakeup?** A notification occurs between checking a predicate and beginning to wait; holding the same lock around both prevents it.
52. **Why execute callables outside the lock?** Slow or blocking user code must not prevent submissions, status reads, cancellation or other worker acquisition.
53. **What does the lock protect?** Task maps, queue heaps, status, counters, idempotency and scheduler lifecycle transitions.
54. **How is acquisition atomic?** A worker validates heap tuple, changes READY→RUNNING, updates counters and releases the lock as one critical section.
55. **What is a race condition?** Concurrent operations interleave so correctness depends on timing without synchronization.
56. **What is a data race?** Unsynchronized concurrent access to shared memory where at least one access mutates it.
57. **Why is cancellation race-safe?** Cancellation and worker acquisition serialize on the same condition lock; only one state transition wins.
58. **What is a mutex?** A mutual-exclusion lock allowing one thread into a protected critical section.
59. **What is a semaphore?** A counter-based permit primitive; unlike a mutex, it can allow multiple simultaneous holders.
60. **Binary vs counting semaphore?** Binary has one permit; counting semaphore tracks multiple resource slots.
61. **What is an Event?** A one-bit signal set by one thread and waited on by others.
62. **What is a Barrier?** A rendezvous requiring a configured number of threads before they proceed.
63. **What is a monitor?** A synchronization abstraction combining shared state, mutual exclusion and condition waits.
64. **What is lock ordering?** A global ordering for acquiring multiple locks to prevent circular wait.
65. **How does this avoid internal deadlock?** It uses one principal scheduler lock and calls command/retry policy code outside it.
66. **What is lock contention?** Threads waiting to acquire a lock held by another thread.
67. **What could finer-grained locks improve?** Parallelism across independent queue/task state, at the cost of more complex invariants and ordering.
68. **What is a reader-writer lock?** Many concurrent readers or one writer; fairness and lock-upgrade semantics require care.
69. **What is optimistic concurrency?** Read a version and commit only if it remains unchanged, retrying conflicts.
70. **What is thread confinement?** Keep mutable state owned by one thread to avoid synchronization; this scheduler instead shares protected state.

### Python Execution and Cancellation

71. **What is the GIL?** CPython's global interpreter lock generally allows one thread at a time to execute Python bytecode.
72. **Do threads speed up CPU-bound Python?** Usually not across cores in standard CPython; process pools/native code may be more suitable.
73. **When are threads useful?** I/O-bound tasks that release the GIL while waiting can overlap effectively.
74. **Thread pool versus process pool?** Threads share memory with lower communication cost; processes offer CPU parallelism but need serialization and IPC.
75. **What is context switching?** Saving one execution context and restoring another; it adds scheduling overhead.
76. **Why can't a Python thread safely be killed?** Arbitrary interruption can leave locks, files or shared state inconsistent.
77. **What is cooperative cancellation?** The task periodically checks a cancellation token and exits at safe points; not supplied by this API.
78. **What happens cancelling RUNNING?** `TaskCancellationError`; execution continues until callable returns.
79. **What does worker reuse mean after failure?** The worker records an ordinary Exception and returns to the loop for more work.
80. **What exceptions are caught?** `Exception`, not all `BaseException`; process-control exceptions are not silently swallowed.
81. **What is asyncio?** An event-loop model where coroutines cooperatively yield, often for nonblocking I/O.
82. **Does async mean parallel?** No; it overlaps waiting and schedules coroutines but does not automatically execute CPU tasks in parallel.
83. **What is a Future?** An object representing a value/result that may become available later.
84. **What is work stealing?** Idle workers take tasks from other workers' local deques; this implementation uses shared heaps.
85. **What is preemption?** Interrupting a running task so another can execute; queue priority here does not preempt.

### Retry, Reliability and Metrics

86. **What is a transient failure?** A temporary error likely to succeed on retry, such as a short network interruption.
87. **Why bounded retries?** Avoid infinite retry loops and uncontrolled resource consumption.
88. **What is max_retries?** Number of attempts after the first; max attempts equals one plus that value.
89. **What is exponential backoff?** Increase retry delay geometrically to reduce pressure on failing services.
90. **Why cap backoff?** Prevent retry delays from growing without bound.
91. **What is retry number one here?** The delay following failed attempt one, equal to initial delay for exponential policy.
92. **What is full jitter?** Random delay uniformly selected between zero and the computed backoff cap.
93. **What is equal jitter?** A randomized delay in a middle interval around the backoff, reducing synchronization while avoiding near-zero waits.
94. **What is decorrelated jitter?** Choose next delay relative to prior delay within a bounded range to decorrelate retry timing.
95. **What is a retry storm?** Many clients retry together and intensify an outage.
96. **What is a retry budget?** A global or per-dependency cap on retry volume relative to successful/initial requests.
97. **What is a circuit breaker?** Temporarily stop calls to an unhealthy dependency and later probe recovery.
98. **Do retries block worker threads here?** No; retry waits return task to delayed heap and release the worker.
99. **What if scheduler shuts down during retry wait?** Shutdown cancels waiting retry work; if due it was promoted first, it drains as ready.
100. **What if a running task fails after shutdown?** It becomes FAILED and does not schedule a new retry.
101. **What is at-most-once execution?** Work is attempted no more than once, potentially losing work after failure; this system allows retries.
102. **What is at-least-once execution?** Work may run more than once until acknowledged/success; retries approximate this locally.
103. **What is exactly-once processing?** A strong end-to-end claim requiring coordinated state/effects; a local task registry cannot guarantee it for external side effects.
104. **Why need external idempotency?** A retry after uncertain network response may repeat a side effect unless the receiver deduplicates it.
105. **What does idempotency protect here?** Duplicate task registration under a key, not duplicate executions or external operation effects.
106. **How are conflicting keys handled?** The same key with a different captured submission signature raises an explicit conflict.
107. **Can arbitrary callable arguments be compared safely?** Not generally; arbitrary equality may be side-effecting or incomplete, so objects compare by identity here.
108. **Why shallow-copy args containers?** It protects tuple/dict structure while avoiding unsafe/deep copying of arbitrary objects; nested values remain caller-owned.
109. **What is task history?** One immutable record per attempt; a retried task can have several records.
110. **What is queue waiting time here?** Time from a task's current scheduled eligibility deadline to its worker start, accumulated per attempt.

### Capacity, Shutdown and Metrics

111. **What is backpressure?** Limiting producers when consumers cannot keep up.
112. **What does this scheduler do when full?** Reject immediately with QueueFullError; it does not block producers.
113. **Why bound pending tasks?** Limit queue growth and reduce memory-exhaustion risk.
114. **Does capacity include running tasks?** No; it counts scheduled, ready and retry-waiting tasks only.
115. **How do retries affect capacity?** A failed running task entering retry wait reclaims a pending slot atomically.
116. **Can pending capacity bound completed history?** No; task/result/history records are retained separately and can grow.
117. **What is graceful shutdown?** Stop admission, apply pending policy, drain ready/running work and join workers.
118. **How are far-future tasks handled on graceful shutdown?** Future delayed and retry-waiting tasks are cancelled to avoid indefinite wait.
119. **What is immediate shutdown?** Cancel all pending tasks, including ready, but allow already-running Python callables to finish.
120. **What does shutdown timeout mean?** Limit how long the calling thread waits for workers; it does not interrupt them.
121. **What if a callable never returns?** Its worker cannot terminate normally; bounded shutdown returns false, unbounded join can wait indefinitely.
122. **Why skip self-join?** A worker cannot join itself without deadlocking.
123. **What is throughput?** Completed task count divided by observation time.
124. **What is turnaround time?** Time from original submission to terminal completion.
125. **What is response time?** Time from submission to first start.
126. **What is waiting time?** Time a task is eligible but not executing; delayed time before eligibility is a separate scheduled delay.
127. **Why p95/p99 latency?** They reveal tail behavior that averages can hide.
128. **Does this implementation calculate percentiles?** No histogram/sketch is retained; only cumulative duration totals and current counts.
129. **How define failure rate?** Permanent FAILED tasks divided by a stated population, often terminal tasks or accepted tasks.
130. **What is worker utilization?** Busy worker seconds divided by total worker seconds; it is not reported without accurate idle-time measurement.

### Distributed Systems and AI/ML Extensions

131. **Why is this not durable?** State and queues exist only in process memory and disappear after crash.
132. **What does a message broker add?** Durable or replicated queues, acknowledgements, routing and independent producer/worker scaling.
133. **What is a visibility timeout?** A broker temporarily hides delivered work until ack; expiration allows redelivery.
134. **What is a task lease?** Time-bounded ownership that expires if worker stops renewing.
135. **What is a fencing token?** Increasing ownership version that lets storage reject stale lease holders.
136. **What is a heartbeat?** Periodic worker liveness signal used to detect stalled or disconnected workers.
137. **What is a dead-letter queue?** Storage for work that exhausted retries or failed policy checks.
138. **What does Redis offer?** Low-latency data structures/queues and shared coordination primitives, with durability choices to configure.
139. **What does RabbitMQ emphasize?** Broker queues, routing, acknowledgements and delivery semantics.
140. **What does Kafka emphasize?** Partitioned append-only event logs, replay and high-throughput streams.
141. **What does Celery provide?** Distributed task queues and workers with broker/result-backend integrations.
142. **What does Airflow provide?** Scheduled data workflows/DAG execution and operational visibility.
143. **What does Temporal provide?** Durable workflow execution with replayable orchestration semantics.
144. **What are Kubernetes Jobs?** Run-to-completion batch workloads; CronJobs schedule recurring Job creation.
145. **What is a transactional outbox?** Commit business state and an event row atomically, then publish it asynchronously.
146. **How could ETL use this?** Schedule extraction, transform and load stages with dependencies, retries and idempotent outputs.
147. **How could clinical-trial matching use tasks?** Queue document parsing and eligibility candidates with audit trail and human review, under strict privacy controls.
148. **How could reconciliation use tasks?** Partition ledger windows, retry idempotently, and route mismatches to reviewed exceptions.
149. **How schedule GPU jobs?** Track resource requirements and place jobs only on workers with available GPU type/memory; not modeled here.
150. **How might agent tools use a scheduler?** Bound concurrency, deadlines and budgets for tool calls, while enforcing sandboxing and per-agent quotas outside this queue.
