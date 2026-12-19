"""Thread-safe in-memory task scheduler using delayed and priority heaps."""
from __future__ import annotations

import copy
import heapq
import math
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum, IntEnum
from threading import Condition, Event, Lock, Thread
from typing import Any, Callable, Protocol
from uuid import uuid4


class SchedulerError(Exception):
    """Base error for scheduler operations."""


class InvalidTaskError(SchedulerError):
    """Raised when submitted task data is invalid."""


class DuplicateTaskIdError(SchedulerError):
    """Raised when an already registered explicit task ID is reused."""


class IdempotencyConflictError(SchedulerError):
    """Raised when an idempotency key is reused for different command data."""


class QueueFullError(SchedulerError):
    """Raised when bounded pending capacity is exhausted."""


class SchedulerShutdownError(SchedulerError):
    """Raised when new work is submitted after shutdown begins."""


class UnknownTaskError(SchedulerError):
    """Raised when a task identifier is not registered."""


class TaskCancellationError(SchedulerError):
    """Raised when a task cannot be cancelled under its current state."""


class TaskPriority(IntEnum):
    """Larger numeric values are selected before smaller values."""

    LOW = 1
    NORMAL = 5
    HIGH = 10
    CRITICAL = 20


class TaskStatus(str, Enum):
    SCHEDULED = "scheduled"
    READY = "ready"
    RUNNING = "running"
    RETRY_WAITING = "retry_waiting"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SchedulerStatus(str, Enum):
    RUNNING = "running"
    SHUTTING_DOWN = "shutting_down"
    TERMINATED = "terminated"


_TERMINAL = {TaskStatus.SUCCEEDED, TaskStatus.FAILED, TaskStatus.CANCELLED}
_PENDING = {TaskStatus.SCHEDULED, TaskStatus.READY, TaskStatus.RETRY_WAITING}


class Clock(Protocol):
    """Monotonic seconds provider used for deadlines and durations."""

    def __call__(self) -> float: ...


class SystemClock:
    """Production monotonic clock adapter."""

    def __call__(self) -> float:
        return time.monotonic()


class FakeClock:
    """Thread-safe manually advanced monotonic clock for deterministic tests."""

    def __init__(self, initial: float = 0.0) -> None:
        if not math.isfinite(initial):
            raise ValueError("initial clock value must be finite")
        self._value = initial
        self._lock = Lock()
        self._listeners: list[Callable[[], None]] = []

    def __call__(self) -> float:
        with self._lock:
            return self._value

    def add_waker(self, callback: Callable[[], None]) -> None:
        with self._lock:
            self._listeners.append(callback)

    def advance(self, seconds: float) -> float:
        """Advance by a finite nonnegative amount and wake attached schedulers."""
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("clock advance must be finite and nonnegative")
        with self._lock:
            self._value += seconds
            listeners = tuple(self._listeners)
            value = self._value
        for callback in listeners:
            callback()
        return value


class RetryPolicy(Protocol):
    """Returns delay for retry number 1, 2, ... after a failed attempt."""

    def delay_for(self, retry_number: int) -> float: ...


@dataclass(frozen=True, slots=True)
class FixedDelayRetryPolicy:
    delay: float

    def __post_init__(self) -> None:
        _validate_delay(self.delay)

    def delay_for(self, retry_number: int) -> float:
        if retry_number < 1:
            raise ValueError("retry number starts at 1")
        return self.delay


@dataclass(frozen=True, slots=True)
class ExponentialBackoffRetryPolicy:
    initial_delay: float = 1.0
    multiplier: float = 2.0
    max_delay: float = 60.0

    def __post_init__(self) -> None:
        _validate_delay(self.initial_delay)
        _validate_delay(self.max_delay)
        if not math.isfinite(self.multiplier) or self.multiplier < 1:
            raise ValueError("multiplier must be finite and at least 1")

    def delay_for(self, retry_number: int) -> float:
        if retry_number < 1:
            raise ValueError("retry number starts at 1")
        return min(self.max_delay,
                   self.initial_delay * self.multiplier ** (retry_number - 1))


@dataclass(frozen=True, slots=True)
class TaskExecutionRecord:
    """One immutable execution attempt record."""

    task_id: str
    attempt: int
    started_at: datetime
    finished_at: datetime
    duration_seconds: float
    outcome: str
    error: str | None


@dataclass(frozen=True, slots=True)
class TaskSnapshot:
    """Read-only task inspection result, detached from scheduler internals."""

    task_id: str
    status: TaskStatus
    priority: TaskPriority
    submitted_at: datetime
    scheduled_at: datetime
    attempt_count: int
    max_attempts: int
    result: Any
    last_error: str | None
    started_at: datetime | None
    completed_at: datetime | None
    idempotency_key: str | None


@dataclass(frozen=True, slots=True)
class SchedulerMetrics:
    """Metrics snapshot; durations are cumulative seconds."""

    submitted_calls: int
    accepted_tasks: int
    rejected_submissions: int
    scheduled_tasks: int
    ready_tasks: int
    running_tasks: int
    retry_waiting_tasks: int
    succeeded_tasks: int
    failed_tasks: int
    cancelled_tasks: int
    execution_attempts: int
    retry_attempts: int
    total_queue_wait_seconds: float
    total_execution_seconds: float
    total_end_to_end_seconds: float
    worker_count: int


@dataclass(slots=True)
class Task:
    """Internal mutable task record; never returned directly to callers."""

    task_id: str
    command: Callable[..., Any]
    args: tuple[Any, ...]
    kwargs: dict[str, Any]
    priority: TaskPriority
    submitted_at: datetime
    submitted_monotonic: float
    scheduled_at: datetime
    due_monotonic: float
    status: TaskStatus
    attempt_count: int
    max_attempts: int
    retry_policy: RetryPolicy
    idempotency_key: str | None
    signature: tuple[Any, ...]
    generation: int = 0
    result: Any = None
    last_error: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    first_started_monotonic: float | None = None


class WorkerPool:
    """Reusable fixed set of threads consuming scheduler-ready work."""

    def __init__(self, scheduler: "TaskScheduler", worker_count: int) -> None:
        self._scheduler = scheduler
        self._threads = [Thread(target=scheduler._worker_loop,
                                 name=f"task-worker-{index + 1}", daemon=False)
                         for index in range(worker_count)]

    @property
    def threads(self) -> tuple[Thread, ...]:
        return tuple(self._threads)

    def start(self) -> None:
        for thread in self._threads:
            thread.start()

    def join(self, timeout: float | None = None) -> None:
        deadline = None if timeout is None else time.monotonic() + timeout
        current = threading.current_thread()
        for thread in self._threads:
            if thread is current:
                continue
            remaining = None if deadline is None else max(0.0, deadline - time.monotonic())
            thread.join(remaining)

    def alive_count(self) -> int:
        return sum(thread.is_alive() for thread in self._threads)


class TaskScheduler:
    """Concurrent in-memory scheduler with delayed and priority ready heaps.

    Pending capacity includes SCHEDULED, READY and RETRY_WAITING tasks but not
    RUNNING tasks. Submission uses immediate rejection rather than blocking.
    User callables are always invoked outside the scheduler condition lock.
    """

    def __init__(self, worker_count: int = 2, max_pending_tasks: int | None = None,
                 clock: Clock | None = None,
                 wall_clock: Callable[[], datetime] | None = None) -> None:
        if not isinstance(worker_count, int) or isinstance(worker_count, bool) or worker_count < 1:
            raise ValueError("worker_count must be a positive integer")
        if max_pending_tasks is not None and (
                not isinstance(max_pending_tasks, int) or isinstance(max_pending_tasks, bool)
                or max_pending_tasks < 1):
            raise ValueError("max_pending_tasks must be a positive integer or None")
        self._clock = clock or SystemClock()
        self._wall_clock = wall_clock or (lambda: datetime.now(timezone.utc))
        self._condition = Condition(Lock())
        self._max_pending = max_pending_tasks
        self._status = SchedulerStatus.RUNNING
        self._tasks: dict[str, Task] = {}
        self._idempotency: dict[str, str] = {}
        self._delayed: list[tuple[float, int, str, int]] = []
        self._ready: list[tuple[int, int, str, int]] = []
        self._sequence = 0
        self._pending_count = 0
        self._delayed_count = 0
        self._ready_count = 0
        self._running_count = 0
        self._workers_exited = 0
        self._history: list[TaskExecutionRecord] = []
        self._counts = {
            "submitted_calls": 0, "accepted_tasks": 0,
            "rejected_submissions": 0, "execution_attempts": 0,
            "retry_attempts": 0,
        }
        self._total_queue_wait = 0.0
        self._total_execution = 0.0
        self._total_end_to_end = 0.0
        self._worker_pool = WorkerPool(self, worker_count)
        if isinstance(self._clock, FakeClock):
            self._clock.add_waker(self.wake)
        self._worker_pool.start()

    @property
    def status(self) -> SchedulerStatus:
        with self._condition:
            return self._status

    @property
    def worker_threads(self) -> tuple[Thread, ...]:
        """Return thread objects for lifecycle inspection, not task state."""
        return self._worker_pool.threads

    def submit(self, command: Callable[..., Any], *args: Any,
               task_id: str | None = None,
               priority: TaskPriority = TaskPriority.NORMAL,
               delay: float = 0.0,
               max_retries: int = 0,
               retry_policy: RetryPolicy | None = None,
               idempotency_key: str | None = None,
               **kwargs: Any) -> str:
        """Register work and return its ID; duplicate equivalent keys are reused.

        Capacity exhaustion raises QueueFullError. The scheduler shallow-copies
        args/kwargs containers; callers retain ownership of nested mutable
        objects and must not mutate them while the task may execute.
        """
        if not callable(command):
            raise InvalidTaskError("command must be callable")
        if not isinstance(priority, TaskPriority):
            raise InvalidTaskError("priority must be a TaskPriority")
        _validate_delay(delay)
        if not isinstance(max_retries, int) or isinstance(max_retries, bool) or max_retries < 0:
            raise InvalidTaskError("max_retries must be a nonnegative integer")
        if task_id is not None and (not isinstance(task_id, str) or not task_id.strip()):
            raise InvalidTaskError("task_id must be a nonempty string")
        if idempotency_key is not None and (not isinstance(idempotency_key, str)
                                            or not idempotency_key):
            raise InvalidTaskError("idempotency_key must be a nonempty string")
        policy = retry_policy or ExponentialBackoffRetryPolicy()
        copied_args, copied_kwargs = tuple(args), dict(kwargs)
        signature = _submission_signature(command, copied_args, copied_kwargs,
                                          priority, float(delay), max_retries, policy, task_id)
        with self._condition:
            self._counts["submitted_calls"] += 1
            if self._status is not SchedulerStatus.RUNNING:
                self._counts["rejected_submissions"] += 1
                raise SchedulerShutdownError("scheduler is shutting down")
            if idempotency_key is not None and idempotency_key in self._idempotency:
                existing_id = self._idempotency[idempotency_key]
                existing = self._tasks[existing_id]
                if not _same_signature(existing.signature, signature):
                    self._counts["rejected_submissions"] += 1
                    raise IdempotencyConflictError("idempotency key reused with different submission")
                return existing_id
            if task_id is not None and task_id in self._tasks:
                self._counts["rejected_submissions"] += 1
                raise DuplicateTaskIdError(f"task ID already exists: {task_id}")
            if self._max_pending is not None and self._pending_count >= self._max_pending:
                self._counts["rejected_submissions"] += 1
                raise QueueFullError("pending task capacity is full")
            actual_id = task_id or str(uuid4())
            now_mono = self._clock()
            now_wall = self._wall_clock()
            status = TaskStatus.SCHEDULED if delay > 0 else TaskStatus.READY
            task = Task(actual_id, command, copied_args, copied_kwargs, priority,
                        now_wall, now_mono, now_wall + timedelta(seconds=delay), now_mono + delay,
                        status, 0, max_retries + 1, policy, idempotency_key, signature)
            self._tasks[actual_id] = task
            if idempotency_key is not None:
                self._idempotency[idempotency_key] = actual_id
            self._pending_count += 1
            self._counts["accepted_tasks"] += 1
            if status is TaskStatus.SCHEDULED:
                self._delayed_count += 1
                self._push_delayed_locked(task)
            else:
                self._ready_count += 1
                self._push_ready_locked(task)
            self._condition.notify_all()
            return actual_id

    def cancel(self, task_id: str) -> bool:
        """Cancel a pending task. Running tasks cannot be forcibly terminated."""
        with self._condition:
            task = self._get_task_locked(task_id)
            if task.status in _TERMINAL:
                return False
            if task.status is TaskStatus.RUNNING:
                raise TaskCancellationError("running Python callables cannot be force-cancelled")
            if task.status not in _PENDING:
                raise TaskCancellationError(f"cannot cancel task in state {task.status.value}")
            self._cancel_pending_locked(task)
            self._compact_heaps_locked()
            self._condition.notify_all()
            return True

    def get_task(self, task_id: str) -> TaskSnapshot:
        """Return a detached immutable status snapshot."""
        with self._condition:
            task = self._get_task_locked(task_id)
            fields = (task.task_id, task.status, task.priority, task.submitted_at,
                      task.scheduled_at, task.attempt_count, task.max_attempts,
                      task.result, task.last_error, task.started_at, task.completed_at,
                      task.idempotency_key)
        return self._snapshot(fields)

    def get_result(self, task_id: str) -> Any:
        """Return a deep copy of a successful result, or None before success."""
        with self._condition:
            task = self._get_task_locked(task_id)
            if task.status is not TaskStatus.SUCCEEDED:
                return None
            result = task.result
        return copy.deepcopy(result)

    def execution_history(self, task_id: str | None = None) -> tuple[TaskExecutionRecord, ...]:
        """Return immutable execution records, optionally filtered by task ID."""
        with self._condition:
            if task_id is not None:
                self._get_task_locked(task_id)
                return tuple(record for record in self._history if record.task_id == task_id)
            return tuple(self._history)

    def metrics(self) -> SchedulerMetrics:
        """Return a consistent metrics snapshot. Queue counts are task counts."""
        with self._condition:
            counts = {status: 0 for status in TaskStatus}
            for task in self._tasks.values():
                counts[task.status] += 1
            return SchedulerMetrics(
                self._counts["submitted_calls"], self._counts["accepted_tasks"],
                self._counts["rejected_submissions"], counts[TaskStatus.SCHEDULED],
                counts[TaskStatus.READY], counts[TaskStatus.RUNNING],
                counts[TaskStatus.RETRY_WAITING], counts[TaskStatus.SUCCEEDED],
                counts[TaskStatus.FAILED], counts[TaskStatus.CANCELLED],
                self._counts["execution_attempts"], self._counts["retry_attempts"],
                self._total_queue_wait, self._total_execution, self._total_end_to_end,
                len(self._worker_pool.threads))

    def wake(self) -> None:
        """Wake all condition waiters after an injected clock advances."""
        with self._condition:
            self._condition.notify_all()

    def shutdown(self, wait: bool = True, timeout: float | None = None,
                 immediate: bool = False) -> bool:
        """Stop admission and workers.

        Graceful mode first promotes due tasks, cancels future delayed/retry
        tasks, and drains READY tasks while allowing RUNNING calls to finish.
        Immediate mode also cancels READY work. Neither mode kills running
        Python callables. `timeout` bounds the caller's join wait; False means
        some workers have not yet terminated.
        """
        if timeout is not None and (not math.isfinite(timeout) or timeout < 0):
            raise ValueError("timeout must be finite and nonnegative")
        with self._condition:
            if self._status is SchedulerStatus.TERMINATED:
                return True
            if self._status is SchedulerStatus.RUNNING:
                self._promote_due_locked()
                self._status = SchedulerStatus.SHUTTING_DOWN
                for task in self._tasks.values():
                    if task.status in (TaskStatus.SCHEDULED, TaskStatus.RETRY_WAITING):
                        self._cancel_pending_locked(task)
                    elif immediate and task.status is TaskStatus.READY:
                        self._cancel_pending_locked(task)
                self._compact_heaps_locked()
            elif immediate:
                for task in self._tasks.values():
                    if task.status in _PENDING:
                        self._cancel_pending_locked(task)
                self._compact_heaps_locked()
            self._condition.notify_all()
        if wait:
            self._worker_pool.join(timeout)
        with self._condition:
            return self._status is SchedulerStatus.TERMINATED

    def check_invariants(self) -> bool:
        """Audit task states, counters, capacities and heap ownership."""
        with self._condition:
            pending = sum(task.status in _PENDING for task in self._tasks.values())
            running = sum(task.status is TaskStatus.RUNNING for task in self._tasks.values())
            if pending != self._pending_count:
                raise AssertionError(f"pending count {self._pending_count} != task states {pending}")
            if running != self._running_count:
                raise AssertionError(f"running count {self._running_count} != task states {running}")
            delayed = sum(task.status in (TaskStatus.SCHEDULED, TaskStatus.RETRY_WAITING)
                          for task in self._tasks.values())
            ready = sum(task.status is TaskStatus.READY for task in self._tasks.values())
            if delayed != self._delayed_count or ready != self._ready_count:
                raise AssertionError("active queue counters disagree with task states")
            if running > len(self._worker_pool.threads):
                raise AssertionError("running tasks exceed worker count")
            if self._max_pending is not None and pending > self._max_pending:
                raise AssertionError("pending capacity exceeded")
            for task_id, task in self._tasks.items():
                if task.task_id != task_id:
                    raise AssertionError("task map key mismatch")
                if task.attempt_count > task.max_attempts:
                    raise AssertionError("maximum attempts exceeded")
                if task.status in _TERMINAL and task.completed_at is None:
                    raise AssertionError("terminal task has no completion timestamp")
            for key, task_id in self._idempotency.items():
                if task_id not in self._tasks or self._tasks[task_id].idempotency_key != key:
                    raise AssertionError("idempotency registry mismatch")
            active_delayed = {(task.task_id, task.generation)
                              for task in self._tasks.values()
                              if task.status in (TaskStatus.SCHEDULED, TaskStatus.RETRY_WAITING)}
            active_ready = {(task.task_id, task.generation)
                            for task in self._tasks.values() if task.status is TaskStatus.READY}
            delayed_seen = {(entry[2], entry[3]) for entry in self._delayed
                            if self._is_delayed_entry_valid_locked(entry)}
            ready_seen = {(entry[2], entry[3]) for entry in self._ready
                          if self._is_ready_entry_valid_locked(entry)}
            if active_delayed != delayed_seen:
                raise AssertionError("delayed heap and task states disagree")
            if active_ready != ready_seen:
                raise AssertionError("ready heap and task states disagree")
            return True

    def _worker_loop(self) -> None:
        try:
            self._worker_body()
        finally:
            with self._condition:
                self._workers_exited += 1
                if self._workers_exited == len(self._worker_pool.threads):
                    self._status = SchedulerStatus.TERMINATED
                self._condition.notify_all()

    def _worker_body(self) -> None:
        while True:
            with self._condition:
                task: Task | None = None
                while task is None:
                    self._promote_due_locked()
                    task = self._pop_ready_locked()
                    if task is not None:
                        task.status = TaskStatus.RUNNING
                        task.attempt_count += 1
                        task.started_at = self._wall_clock()
                        now = self._clock()
                        if task.first_started_monotonic is None:
                            task.first_started_monotonic = now
                        self._running_count += 1
                        self._pending_count -= 1
                        self._counts["execution_attempts"] += 1
                        self._total_queue_wait += max(0.0, now - task.due_monotonic)
                        self._condition.notify_all()
                        break
                    if self._status is not SchedulerStatus.RUNNING:
                        return
                    timeout = self._next_wait_locked()
                    self._condition.wait(timeout)
            assert task is not None
            attempt_started = self._clock()
            wall_started = task.started_at or self._wall_clock()
            try:
                value = task.command(*task.args, **task.kwargs)
                error_text = None
                outcome = "succeeded"
            except Exception as error:  # ordinary task exceptions do not kill workers
                value = None
                error_text = f"{type(error).__name__}: {error}"
                outcome = "failed"
            retry_delay: float | None = None
            retry_policy_error: str | None = None
            if outcome == "failed" and task.attempt_count < task.max_attempts:
                try:
                    retry_delay = task.retry_policy.delay_for(task.attempt_count)
                    _validate_delay(retry_delay)
                except Exception as error:
                    retry_policy_error = f"retry policy error: {type(error).__name__}: {error}"
            finished_mono = self._clock()
            wall_finished = self._wall_clock()
            duration = max(0.0, finished_mono - attempt_started)
            record = TaskExecutionRecord(task.task_id, task.attempt_count, wall_started,
                                         wall_finished, duration, outcome, error_text)
            with self._condition:
                self._history.append(record)
                self._running_count -= 1
                self._total_execution += duration
                task.last_error = error_text
                if outcome == "succeeded":
                    task.result = value
                    task.status = TaskStatus.SUCCEEDED
                    task.completed_at = wall_finished
                    self._total_end_to_end += max(0.0, finished_mono - task.submitted_monotonic)
                elif (retry_delay is not None
                      and self._status is SchedulerStatus.RUNNING):
                    task.status = TaskStatus.RETRY_WAITING
                    task.generation += 1
                    task.due_monotonic = finished_mono + retry_delay
                    task.scheduled_at = wall_finished + timedelta(seconds=retry_delay)
                    self._pending_count += 1
                    self._delayed_count += 1
                    self._counts["retry_attempts"] += 1
                    self._push_delayed_locked(task)
                else:
                    if retry_policy_error is not None:
                        task.last_error = f"{task.last_error}; {retry_policy_error}"
                    task.status = TaskStatus.FAILED
                    task.completed_at = wall_finished
                    self._total_end_to_end += max(0.0, finished_mono - task.submitted_monotonic)
                self._compact_heaps_locked()
                self._condition.notify_all()

    def _promote_due_locked(self) -> None:
        now = self._clock()
        promoted = False
        while self._delayed and self._delayed[0][0] <= now:
            entry = heapq.heappop(self._delayed)
            if not self._is_delayed_entry_valid_locked(entry):
                continue
            _, _, task_id, generation = entry
            task = self._tasks[task_id]
            self._delayed_count -= 1
            task.status = TaskStatus.READY
            self._ready_count += 1
            self._push_ready_locked(task)
            promoted = True
        if self._delayed and not self._is_delayed_entry_valid_locked(self._delayed[0]):
            self._compact_heaps_locked()
        if promoted:
            self._condition.notify_all()

    def _push_delayed_locked(self, task: Task) -> None:
        self._sequence += 1
        heapq.heappush(self._delayed,
                       (task.due_monotonic, self._sequence, task.task_id, task.generation))

    def _push_ready_locked(self, task: Task) -> None:
        self._sequence += 1
        heapq.heappush(self._ready,
                       (-int(task.priority), self._sequence, task.task_id, task.generation))

    def _pop_ready_locked(self) -> Task | None:
        while self._ready:
            entry = heapq.heappop(self._ready)
            if self._is_ready_entry_valid_locked(entry):
                self._ready_count -= 1
                return self._tasks[entry[2]]
        return None

    def _is_delayed_entry_valid_locked(self, entry: tuple[float, int, str, int]) -> bool:
        task = self._tasks.get(entry[2])
        return bool(task and task.generation == entry[3]
                    and task.status in (TaskStatus.SCHEDULED, TaskStatus.RETRY_WAITING))

    def _is_ready_entry_valid_locked(self, entry: tuple[int, int, str, int]) -> bool:
        task = self._tasks.get(entry[2])
        return bool(task and task.generation == entry[3] and task.status is TaskStatus.READY)

    def _next_wait_locked(self) -> float | None:
        self._discard_stale_heads_locked()
        if not self._delayed:
            return None
        return max(0.0, self._delayed[0][0] - self._clock())

    def _discard_stale_heads_locked(self) -> None:
        while self._delayed and not self._is_delayed_entry_valid_locked(self._delayed[0]):
            heapq.heappop(self._delayed)
        while self._ready and not self._is_ready_entry_valid_locked(self._ready[0]):
            heapq.heappop(self._ready)

    def _compact_heaps_locked(self) -> None:
        if len(self._delayed) > max(64, self._delayed_count * 3 + 32):
            self._delayed = [entry for entry in self._delayed
                             if self._is_delayed_entry_valid_locked(entry)]
            heapq.heapify(self._delayed)
        if len(self._ready) > max(64, self._ready_count * 3 + 32):
            self._ready = [entry for entry in self._ready
                           if self._is_ready_entry_valid_locked(entry)]
            heapq.heapify(self._ready)

    def _cancel_pending_locked(self, task: Task) -> None:
        if task.status in (TaskStatus.SCHEDULED, TaskStatus.RETRY_WAITING):
            self._delayed_count -= 1
        elif task.status is TaskStatus.READY:
            self._ready_count -= 1
        task.status = TaskStatus.CANCELLED
        task.completed_at = self._wall_clock()
        task.generation += 1
        self._pending_count -= 1

    def _get_task_locked(self, task_id: str) -> Task:
        try:
            return self._tasks[task_id]
        except KeyError as exc:
            raise UnknownTaskError(f"unknown task ID: {task_id}") from exc

    def _snapshot(self, fields: tuple[Any, ...]) -> TaskSnapshot:
        (task_id, status, priority, submitted_at, scheduled_at, attempt_count,
         max_attempts, raw_result, last_error, started_at, completed_at,
         idempotency_key) = fields
        result = copy.deepcopy(raw_result) if status is TaskStatus.SUCCEEDED else None
        return TaskSnapshot(task_id, status, priority, submitted_at,
                            scheduled_at, attempt_count, max_attempts,
                            result, last_error, started_at, completed_at,
                            idempotency_key)


def _validate_delay(delay: float) -> None:
    if not isinstance(delay, (int, float)) or isinstance(delay, bool) \
            or not math.isfinite(delay) or delay < 0:
        raise ValueError("delay must be finite and nonnegative")


def _same_signature(left: tuple[Any, ...], right: tuple[Any, ...]) -> bool:
    """Compare idempotent requests without invoking callable equality."""
    if len(left) != len(right) or left[0] != right[0]:
        return False
    return left[1:] == right[1:]


def _submission_signature(command: Callable[..., Any], args: tuple[Any, ...],
                          kwargs: dict[str, Any], priority: TaskPriority,
                          delay: float, max_retries: int,
                          policy: RetryPolicy, task_id: str | None) -> tuple[Any, ...]:
    """Build an equality-safe signature without calling user-defined equality."""
    if isinstance(policy, FixedDelayRetryPolicy):
        policy_signature: tuple[Any, ...] = ("fixed", policy.delay)
    elif isinstance(policy, ExponentialBackoffRetryPolicy):
        policy_signature = ("exponential", policy.initial_delay,
                            policy.multiplier, policy.max_delay)
    else:
        policy_signature = ("custom", id(policy))
    frozen_kwargs = tuple(sorted((key, _freeze_argument(value))
                                 for key, value in kwargs.items()))
    return (id(command), _freeze_argument(args), frozen_kwargs, int(priority),
            delay, max_retries, policy_signature, task_id)


def _freeze_argument(value: Any) -> tuple[Any, ...]:
    """Freeze built-in containers; arbitrary objects compare by identity."""
    if value is None or type(value) in (bool, int, float, str, bytes):
        return (type(value).__name__, value)
    if type(value) is tuple:
        return ("tuple", tuple(_freeze_argument(item) for item in value))
    if type(value) is list:
        return ("list", tuple(_freeze_argument(item) for item in value))
    if type(value) is dict:
        return ("dict", tuple(sorted((_freeze_argument(key), _freeze_argument(item))
                                     for key, item in value.items())))
    if isinstance(value, Enum):
        return (type(value).__qualname__, value.name)
    return ("object", type(value).__qualname__, id(value))

