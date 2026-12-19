"""Deterministic scheduler lifecycle, heap, retry and thread tests."""
from __future__ import annotations

import random
import threading
import unittest
from datetime import datetime, timezone

from task_scheduler import (
    DuplicateTaskIdError, ExponentialBackoffRetryPolicy, FakeClock,
    FixedDelayRetryPolicy, IdempotencyConflictError, InvalidTaskError,
    QueueFullError, SchedulerShutdownError, SchedulerStatus, TaskCancellationError,
    TaskPriority, TaskScheduler, TaskStatus, UnknownTaskError,
)


class TaskSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.schedulers: list[TaskScheduler] = []
        self.release_events: list[threading.Event] = []

    def tearDown(self):
        for event in self.release_events:
            event.set()
        for scheduler in self.schedulers:
            scheduler.shutdown(wait=True, timeout=3, immediate=True)
            self.assertFalse(any(thread.is_alive() for thread in scheduler.worker_threads),
                             "worker thread leaked after test")

    def make_scheduler(self, workers=1, capacity=None, clock=None, wall_clock=None):
        scheduler = TaskScheduler(worker_count=workers, max_pending_tasks=capacity,
                                  clock=clock or FakeClock(), wall_clock=wall_clock or
                                  (lambda: datetime(2026, 1, 1, tzinfo=timezone.utc)))
        self.schedulers.append(scheduler)
        return scheduler

    def gate(self):
        started, release = threading.Event(), threading.Event()
        self.release_events.append(release)

        def wait_task():
            started.set()
            if not release.wait(3):
                raise TimeoutError("test did not release task gate")

        return started, release, wait_task

    @staticmethod
    def wait_status(scheduler, task_id, status, timeout=2):
        with scheduler._condition:
            return scheduler._condition.wait_for(
                lambda: scheduler._tasks[task_id].status is status, timeout=timeout)

    def test_initialization_and_invalid_configuration(self):
        scheduler = self.make_scheduler(workers=3)
        self.assertEqual(scheduler.status, SchedulerStatus.RUNNING)
        self.assertEqual(scheduler.metrics().worker_count, 3)
        with self.assertRaises(ValueError):
            TaskScheduler(worker_count=0)
        with self.assertRaises(ValueError):
            TaskScheduler(worker_count=-1)
        with self.assertRaises(ValueError):
            TaskScheduler(max_pending_tasks=0)

    def test_invalid_priority_delay_retry_and_task_id(self):
        scheduler = self.make_scheduler()
        for kwargs in ({"priority": 99}, {"delay": -1}, {"delay": float("nan")},
                       {"delay": float("inf")}, {"max_retries": -1},
                       {"task_id": " "}, {"idempotency_key": ""}):
            with self.subTest(kwargs=kwargs):
                with self.assertRaises((InvalidTaskError, ValueError)):
                    scheduler.submit(lambda: None, **kwargs)

    def test_immediate_task_executes_and_returns_unique_id(self):
        scheduler = self.make_scheduler()
        finished = threading.Event()
        task_id = scheduler.submit(lambda x: (finished.set(), x * 2)[1], 21)
        self.assertTrue(finished.wait(2))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))
        self.assertEqual(scheduler.get_result(task_id), 42)
        self.assertTrue(scheduler.check_invariants())

    def test_delayed_task_does_not_run_before_fake_deadline(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        ran = threading.Event()
        task_id = scheduler.submit(ran.set, delay=5)
        self.assertEqual(scheduler.get_task(task_id).status, TaskStatus.SCHEDULED)
        self.assertFalse(ran.is_set())
        clock.advance(4.9)
        self.assertEqual(scheduler.get_task(task_id).status, TaskStatus.SCHEDULED)
        self.assertFalse(ran.is_set())
        clock.advance(.1)
        self.assertTrue(ran.wait(2))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))

    def test_earlier_delayed_submission_wakes_waiting_worker(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        later = threading.Event()
        earlier = threading.Event()
        scheduler.submit(later.set, delay=100)
        early_id = scheduler.submit(earlier.set, delay=2)
        self.assertEqual(scheduler.get_task(early_id).status, TaskStatus.SCHEDULED)
        clock.advance(2)
        self.assertTrue(earlier.wait(2))
        self.assertFalse(later.is_set())

    def test_priority_order_and_equal_priority_fifo(self):
        scheduler = self.make_scheduler()
        started, release, blocker = self.gate()
        scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        order: list[str] = []
        complete = threading.Event()

        def record(value):
            order.append(value)
            if len(order) == 4:
                complete.set()

        scheduler.submit(record, "normal-1", priority=TaskPriority.NORMAL)
        scheduler.submit(record, "high-1", priority=TaskPriority.HIGH)
        scheduler.submit(record, "high-2", priority=TaskPriority.HIGH)
        scheduler.submit(record, "low", priority=TaskPriority.LOW)
        release.set()
        self.assertTrue(complete.wait(2))
        self.assertEqual(order, ["high-1", "high-2", "normal-1", "low"])

    def test_due_tasks_promoted_together_then_priority_selected(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        started, release, blocker = self.gate()
        scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        order = []
        complete = threading.Event()

        def record(label):
            order.append(label)
            if len(order) == 3:
                complete.set()

        scheduler.submit(record, "high-a", delay=2, priority=TaskPriority.HIGH)
        scheduler.submit(record, "low", delay=1, priority=TaskPriority.LOW)
        scheduler.submit(record, "high-b", delay=1, priority=TaskPriority.HIGH)
        clock.advance(2)
        release.set()
        self.assertTrue(complete.wait(2))
        self.assertEqual(order, ["high-b", "high-a", "low"])

    def test_multiple_workers_execute_independent_commands_concurrently(self):
        scheduler = self.make_scheduler(workers=3)
        barrier = threading.Barrier(3)
        finished = threading.Event()
        lock = threading.Lock()
        entered = []

        def rendezvous(index):
            barrier.wait(timeout=2)
            with lock:
                entered.append(index)
                if len(entered) == 3:
                    finished.set()

        ids = [scheduler.submit(rendezvous, index) for index in range(3)]
        self.assertTrue(finished.wait(3))
        for task_id in ids:
            self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))
        self.assertCountEqual(entered, [0, 1, 2])

    def test_worker_reuse_and_exception_does_not_kill_pool(self):
        scheduler = self.make_scheduler()
        with self.assertRaises(ZeroDivisionError):
            1 / 0
        failed_id = scheduler.submit(lambda: 1 / 0)
        self.assertTrue(self.wait_status(scheduler, failed_id, TaskStatus.FAILED))
        done = threading.Event()
        good_id = scheduler.submit(lambda: done.set() or "ok")
        self.assertTrue(done.wait(2))
        self.assertTrue(self.wait_status(scheduler, good_id, TaskStatus.SUCCEEDED))
        self.assertEqual(scheduler.get_task(failed_id).last_error.split(":")[0], "ZeroDivisionError")
        history = scheduler.execution_history(failed_id)
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0].outcome, "failed")

    def test_task_result_snapshot_is_detached(self):
        scheduler = self.make_scheduler()
        value = {"items": [1, 2]}
        task_id = scheduler.submit(lambda: value)
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))
        result = scheduler.get_result(task_id)
        result["items"].append(3)
        self.assertEqual(scheduler.get_result(task_id), {"items": [1, 2]})
        snapshot = scheduler.get_task(task_id)
        snapshot.result["items"].append(4)
        self.assertEqual(scheduler.get_task(task_id).result, {"items": [1, 2]})

    def test_fixed_delay_retry_releases_worker_and_then_succeeds(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        attempts = []
        first_failed = threading.Event()
        other_done = threading.Event()

        def unstable():
            attempts.append(len(attempts) + 1)
            if len(attempts) == 1:
                first_failed.set()
                raise RuntimeError("temporary")
            return "recovered"

        retry_id = scheduler.submit(unstable, max_retries=1,
                                    retry_policy=FixedDelayRetryPolicy(5))
        self.assertTrue(first_failed.wait(2))
        self.assertTrue(self.wait_status(scheduler, retry_id, TaskStatus.RETRY_WAITING))
        other_id = scheduler.submit(other_done.set)
        self.assertTrue(other_done.wait(2), "retry backoff must not occupy the worker")
        self.assertTrue(self.wait_status(scheduler, other_id, TaskStatus.SUCCEEDED))
        clock.advance(4.9)
        self.assertEqual(scheduler.get_task(retry_id).status, TaskStatus.RETRY_WAITING)
        clock.advance(.1)
        self.assertTrue(self.wait_status(scheduler, retry_id, TaskStatus.SUCCEEDED))
        self.assertEqual(scheduler.get_result(retry_id), "recovered")
        self.assertEqual(len(scheduler.execution_history(retry_id)), 2)

    def test_exponential_backoff_formula_and_cap(self):
        policy = ExponentialBackoffRetryPolicy(initial_delay=2, multiplier=3, max_delay=10)
        self.assertEqual([policy.delay_for(i) for i in (1, 2, 3, 4)], [2, 6, 10, 10])
        with self.assertRaises(ValueError):
            policy.delay_for(0)
        with self.assertRaises(ValueError):
            ExponentialBackoffRetryPolicy(initial_delay=-1)
        with self.assertRaises(ValueError):
            ExponentialBackoffRetryPolicy(multiplier=.5)

    def test_retry_exhaustion_counts_attempts_and_retains_failure(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        calls = []

        def always_fails():
            calls.append(1)
            raise ValueError("permanent for this test")

        task_id = scheduler.submit(always_fails, max_retries=2,
                                   retry_policy=ExponentialBackoffRetryPolicy(2, 3, 5))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.RETRY_WAITING))
        clock.advance(2)
        with scheduler._condition:
            self.assertTrue(scheduler._condition.wait_for(
                lambda: scheduler._tasks[task_id].attempt_count >= 2, timeout=2))
            self.assertTrue(scheduler._condition.wait_for(
                lambda: scheduler._tasks[task_id].status is TaskStatus.RETRY_WAITING
                and scheduler._tasks[task_id].attempt_count == 2, timeout=2))
        clock.advance(5)
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.FAILED))
        task = scheduler.get_task(task_id)
        self.assertEqual(task.attempt_count, 3)
        self.assertEqual(task.max_attempts, 3)
        self.assertIn("ValueError", task.last_error)
        self.assertEqual(scheduler.metrics().retry_attempts, 2)
        self.assertEqual(len(calls), 3)

    def test_retry_policy_error_fails_task_without_killing_worker(self):
        class BrokenPolicy:
            def delay_for(self, retry_number):
                raise RuntimeError("policy error")

        scheduler = self.make_scheduler()
        failed_id = scheduler.submit(lambda: 1 / 0, max_retries=2,
                                     retry_policy=BrokenPolicy())
        self.assertTrue(self.wait_status(scheduler, failed_id, TaskStatus.FAILED))
        self.assertIn("retry policy error", scheduler.get_task(failed_id).last_error)
        good = threading.Event()
        good_id = scheduler.submit(good.set)
        self.assertTrue(good.wait(2))
        self.assertTrue(self.wait_status(scheduler, good_id, TaskStatus.SUCCEEDED))

    def test_scheduled_and_retry_waiting_cancellation(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        never = threading.Event()
        delayed_id = scheduler.submit(never.set, delay=50)
        self.assertTrue(scheduler.cancel(delayed_id))
        self.assertEqual(scheduler.get_task(delayed_id).status, TaskStatus.CANCELLED)
        self.assertFalse(scheduler.cancel(delayed_id))
        self.assertFalse(never.is_set())
        self.assertTrue(scheduler.check_invariants())

    def test_cancel_retry_waiting_task_never_retries(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        attempts = []
        first = threading.Event()

        def fail_once():
            attempts.append(1)
            first.set()
            raise RuntimeError("retry later")

        task_id = scheduler.submit(fail_once, max_retries=2,
                                   retry_policy=FixedDelayRetryPolicy(10))
        self.assertTrue(first.wait(2))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.RETRY_WAITING))
        self.assertTrue(scheduler.cancel(task_id))
        clock.advance(100)
        self.assertEqual(scheduler.get_task(task_id).status, TaskStatus.CANCELLED)
        self.assertEqual(len(attempts), 1)

    def test_ready_cancellation_and_running_cancellation_semantics(self):
        scheduler = self.make_scheduler()
        started, release, blocker = self.gate()
        scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        ran = threading.Event()
        ready_id = scheduler.submit(ran.set)
        self.assertEqual(scheduler.get_task(ready_id).status, TaskStatus.READY)
        self.assertTrue(scheduler.cancel(ready_id))
        release.set()
        self.assertTrue(self.wait_status(scheduler, ready_id, TaskStatus.CANCELLED))
        self.assertFalse(ran.is_set())

        start2, release2, blocker2 = self.gate()
        running_id = scheduler.submit(blocker2)
        self.assertTrue(start2.wait(2))
        with self.assertRaises(TaskCancellationError):
            scheduler.cancel(running_id)
        release2.set()
        self.assertTrue(self.wait_status(scheduler, running_id, TaskStatus.SUCCEEDED))

    def test_terminal_and_unknown_task_handling(self):
        scheduler = self.make_scheduler()
        done = threading.Event()
        task_id = scheduler.submit(done.set)
        self.assertTrue(done.wait(2))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))
        self.assertFalse(scheduler.cancel(task_id))
        with self.assertRaises(UnknownTaskError):
            scheduler.get_task("absent")
        with self.assertRaises(UnknownTaskError):
            scheduler.cancel("absent")

    def test_explicit_duplicate_task_ids(self):
        scheduler = self.make_scheduler()
        first = scheduler.submit(lambda: None, task_id="custom")
        self.assertEqual(first, "custom")
        with self.assertRaises(DuplicateTaskIdError):
            scheduler.submit(lambda: None, task_id="custom")

    def test_idempotent_registration_and_conflicting_key(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        command = lambda value: value
        first = scheduler.submit(command, 7, delay=20, idempotency_key="request")
        second = scheduler.submit(command, 7, delay=20, idempotency_key="request")
        self.assertEqual(first, second)
        self.assertEqual(scheduler.metrics().accepted_tasks, 1)
        with self.assertRaises(IdempotencyConflictError):
            scheduler.submit(command, 8, delay=20, idempotency_key="request")
        self.assertTrue(scheduler.check_invariants())

    def test_same_idempotency_key_different_explicit_id_conflicts(self):
        scheduler = self.make_scheduler(clock=FakeClock())
        command = lambda: None
        scheduler.submit(command, delay=2, task_id="first", idempotency_key="key")
        with self.assertRaises(IdempotencyConflictError):
            scheduler.submit(command, delay=2, task_id="second", idempotency_key="key")

    def test_capacity_excludes_running_but_bounds_all_pending_states(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(capacity=1, clock=clock)
        started, release, blocker = self.gate()
        running_id = scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        # Running tasks do not consume pending capacity.
        pending_id = scheduler.submit(lambda: None, delay=100)
        self.assertEqual(scheduler.get_task(pending_id).status, TaskStatus.SCHEDULED)
        with self.assertRaises(QueueFullError):
            scheduler.submit(lambda: None)
        self.assertTrue(scheduler.check_invariants())
        release.set()
        self.assertTrue(self.wait_status(scheduler, running_id, TaskStatus.SUCCEEDED))

    def test_capacity_released_when_worker_acquires_and_competing_producers(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(capacity=1, clock=clock)
        entered, release, blocker = self.gate()
        barrier = threading.Barrier(2)
        outcomes = []

        def submitter(name):
            barrier.wait(timeout=2)
            try:
                outcomes.append((name, scheduler.submit(blocker, task_id=name, delay=100)))
            except QueueFullError:
                outcomes.append((name, "full"))

        threads = [threading.Thread(target=submitter, args=(name,)) for name in ("a", "b")]
        for thread in threads: thread.start()
        for thread in threads: thread.join(2)
        self.assertEqual(sum(value == "full" for _, value in outcomes), 1)
        self.assertEqual(sum(value != "full" for _, value in outcomes), 1)
        accepted = next(value for _, value in outcomes if value != "full")
        # Advance so the pending command becomes READY and occupies the only worker.
        clock.advance(100)
        self.assertTrue(entered.wait(2))
        # It is now RUNNING, so capacity is available again.
        other = scheduler.submit(lambda: None, delay=100)
        self.assertEqual(scheduler.get_task(other).status, TaskStatus.SCHEDULED)
        release.set()
        self.assertTrue(self.wait_status(scheduler, accepted, TaskStatus.SUCCEEDED))
        self.assertTrue(scheduler.cancel(other))
        self.assertTrue(scheduler.check_invariants())

    def test_metrics_count_tasks_attempts_and_cancellations(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        done = threading.Event()
        succeeded = scheduler.submit(done.set)
        delayed = scheduler.submit(lambda: None, delay=20)
        self.assertTrue(scheduler.cancel(delayed))
        self.assertTrue(done.wait(2))
        self.assertTrue(self.wait_status(scheduler, succeeded, TaskStatus.SUCCEEDED))
        metrics = scheduler.metrics()
        self.assertEqual(metrics.accepted_tasks, 2)
        self.assertEqual(metrics.succeeded_tasks, 1)
        self.assertEqual(metrics.cancelled_tasks, 1)
        self.assertEqual(metrics.execution_attempts, 1)
        self.assertEqual(metrics.retry_attempts, 0)

    def test_heap_compaction_bounds_stale_cancelled_entries(self):
        scheduler = self.make_scheduler(clock=FakeClock())
        started, release, blocker = self.gate()
        scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        ids = [scheduler.submit(lambda: None, delay=100) for _ in range(150)]
        for task_id in ids:
            scheduler.cancel(task_id)
        self.assertLessEqual(len(scheduler._delayed), 64)
        self.assertTrue(scheduler.check_invariants())
        release.set()

    def test_fake_clock_rejects_invalid_advance_and_wakes_waiters(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock, workers=2)
        ran = threading.Event()
        task_id = scheduler.submit(ran.set, delay=3)
        for invalid in (-1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                clock.advance(invalid)
        clock.advance(3)
        self.assertTrue(ran.wait(2))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))

    def test_execution_history_keeps_each_failed_and_successful_attempt(self):
        scheduler = self.make_scheduler(clock=FakeClock())
        attempts = []

        def two_tries():
            attempts.append(1)
            if len(attempts) == 1:
                raise RuntimeError("first")
            return 5

        task_id = scheduler.submit(two_tries, max_retries=1,
                                   retry_policy=FixedDelayRetryPolicy(0))
        self.assertTrue(self.wait_status(scheduler, task_id, TaskStatus.SUCCEEDED))
        records = scheduler.execution_history(task_id)
        self.assertEqual([record.outcome for record in records], ["failed", "succeeded"])
        self.assertEqual([record.attempt for record in records], [1, 2])

    def test_graceful_shutdown_drains_ready_and_cancels_future_delays(self):
        clock = FakeClock()
        scheduler = self.make_scheduler(clock=clock)
        started, release, blocker = self.gate()
        active = scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        ready_done = threading.Event()
        ready_id = scheduler.submit(ready_done.set)
        delayed_id = scheduler.submit(lambda: None, delay=100)
        self.assertFalse(scheduler.shutdown(wait=False))
        self.assertEqual(scheduler.status, SchedulerStatus.SHUTTING_DOWN)
        self.assertEqual(scheduler.get_task(delayed_id).status, TaskStatus.CANCELLED)
        with self.assertRaises(SchedulerShutdownError):
            scheduler.submit(lambda: None)
        release.set()
        self.assertTrue(scheduler.shutdown(wait=True, timeout=2))
        self.assertTrue(ready_done.is_set())
        self.assertEqual(scheduler.get_task(ready_id).status, TaskStatus.SUCCEEDED)
        self.assertEqual(scheduler.get_task(active).status, TaskStatus.SUCCEEDED)
        self.assertEqual(scheduler.status, SchedulerStatus.TERMINATED)

    def test_immediate_shutdown_cancels_ready_but_does_not_kill_running(self):
        scheduler = self.make_scheduler()
        started, release, blocker = self.gate()
        running_id = scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        ran = threading.Event()
        pending_id = scheduler.submit(ran.set)
        self.assertFalse(scheduler.shutdown(wait=False, immediate=True))
        self.assertEqual(scheduler.get_task(pending_id).status, TaskStatus.CANCELLED)
        self.assertFalse(ran.is_set())
        release.set()
        self.assertTrue(scheduler.shutdown(wait=True, timeout=2))
        self.assertEqual(scheduler.get_task(running_id).status, TaskStatus.SUCCEEDED)

    def test_shutdown_wakes_idle_workers_and_is_repeatable(self):
        scheduler = self.make_scheduler(workers=4)
        self.assertTrue(scheduler.shutdown(wait=True, timeout=2))
        self.assertTrue(scheduler.shutdown(wait=True, timeout=2))
        self.assertTrue(all(not thread.is_alive() for thread in scheduler.worker_threads))
        with self.assertRaises(SchedulerShutdownError):
            scheduler.submit(lambda: None)

    def test_concurrent_producers_and_duplicate_idempotency_submission(self):
        scheduler = self.make_scheduler(workers=2, clock=FakeClock())
        barrier = threading.Barrier(12)
        results, errors = [], []
        command = lambda x: x

        def submitter(index):
            try:
                barrier.wait(timeout=2)
                key = "same" if index < 8 else f"unique-{index}"
                results.append((index, scheduler.submit(command, 8 if index < 8 else index,
                                                        delay=100, idempotency_key=key)))
            except Exception as error:
                errors.append(error)

        threads = [threading.Thread(target=submitter, args=(index,)) for index in range(12)]
        for thread in threads: thread.start()
        for thread in threads: thread.join(3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 12)
        shared_ids = {result for index, result in results if index < 8}
        self.assertEqual(len(shared_ids), 1)
        self.assertEqual(scheduler.metrics().accepted_tasks, 5)
        self.assertTrue(scheduler.check_invariants())

    def test_cancellation_races_with_worker_acquisition_atomically(self):
        scheduler = self.make_scheduler()
        started, release_blocker, blocker = self.gate()
        scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        target_started, release_target, target = self.gate()
        target_id = scheduler.submit(target)
        rendezvous = threading.Barrier(2)
        outcomes = []

        def cancel_thread():
            rendezvous.wait(timeout=2)
            try:
                outcomes.append(("cancel", scheduler.cancel(target_id)))
            except TaskCancellationError:
                outcomes.append(("cancel", "running"))

        cancellation = threading.Thread(target=cancel_thread)
        cancellation.start()
        rendezvous.wait(timeout=2)
        release_blocker.set()
        cancellation.join(2)
        self.assertFalse(cancellation.is_alive())
        if scheduler.get_task(target_id).status is TaskStatus.RUNNING:
            self.assertTrue(target_started.wait(2))
            release_target.set()
            self.assertTrue(self.wait_status(scheduler, target_id, TaskStatus.SUCCEEDED))
            self.assertIn(("cancel", "running"), outcomes)
        else:
            self.assertEqual(scheduler.get_task(target_id).status, TaskStatus.CANCELLED)
            self.assertFalse(target_started.is_set())
            self.assertIn(("cancel", True), outcomes)
        self.assertTrue(scheduler.check_invariants())

    def test_failed_task_retries_later_while_other_task_executes(self):
        scheduler = self.make_scheduler(workers=2, clock=FakeClock())
        fail_event = threading.Event()
        attempts = []

        def transient():
            attempts.append(1)
            fail_event.set()
            raise RuntimeError("later")

        retry_id = scheduler.submit(transient, max_retries=1,
                                    retry_policy=FixedDelayRetryPolicy(10))
        self.assertTrue(fail_event.wait(2))
        self.assertTrue(self.wait_status(scheduler, retry_id, TaskStatus.RETRY_WAITING))
        independent = threading.Event()
        independent_id = scheduler.submit(independent.set)
        self.assertTrue(independent.wait(2))
        self.assertTrue(self.wait_status(scheduler, independent_id, TaskStatus.SUCCEEDED))
        self.assertEqual(len(attempts), 1)

    def test_concurrent_status_snapshots_are_consistent(self):
        scheduler = self.make_scheduler(workers=2)
        started, release, blocker = self.gate()
        task_id = scheduler.submit(blocker)
        self.assertTrue(started.wait(2))
        barrier = threading.Barrier(5)
        observed = []

        def inspect():
            barrier.wait(timeout=2)
            for _ in range(50):
                snapshot = scheduler.get_task(task_id)
                observed.append((snapshot.task_id, snapshot.status, snapshot.attempt_count))

        threads = [threading.Thread(target=inspect) for _ in range(4)]
        for thread in threads: thread.start()
        barrier.wait(timeout=2)
        for thread in threads: thread.join(2)
        self.assertEqual(len(observed), 200)
        self.assertTrue(all(row == (task_id, TaskStatus.RUNNING, 1) for row in observed))
        release.set()

    def test_seeded_2000_operation_reference_model_for_heap_order_and_state(self):
        rng = random.Random(8675309)
        total_operations = 0
        for configuration, capacity in (("normal-priority-mix", 1500),
                                        ("wide-capacity", 1700)):
            clock = FakeClock()
            scheduler = self.make_scheduler(workers=1, capacity=capacity, clock=clock)
            gate_started, gate_release, blocker = self.gate()
            scheduler.submit(blocker)
            self.assertTrue(gate_started.wait(2))
            executed: list[str] = []
            executed_lock = threading.Lock()
            model: dict[str, tuple[int, int, bool]] = {}
            # task_id -> (priority numeric, submission order, cancelled)
            active_ids: list[str] = []
            for step in range(1000):
                total_operations += 1
                should_submit = not active_ids or rng.random() < .68
                if should_submit:
                    task_id = f"{configuration}-{step}"
                    priority = rng.choice(list(TaskPriority))

                    def record(identifier=task_id):
                        with executed_lock:
                            executed.append(identifier)

                    submitted = scheduler.submit(record, task_id=task_id, priority=priority)
                    self.assertEqual(submitted, task_id)
                    model[task_id] = (int(priority), step, False)
                    active_ids.append(task_id)
                else:
                    selected_index = rng.randrange(len(active_ids))
                    task_id = active_ids.pop(selected_index)
                    self.assertTrue(scheduler.cancel(task_id))
                    priority, order, _ = model[task_id]
                    model[task_id] = (priority, order, True)
                    self.assertEqual(scheduler.get_task(task_id).status, TaskStatus.CANCELLED)
            expected = [task_id for task_id, _ in sorted(
                ((task_id, values) for task_id, values in model.items() if not values[2]),
                key=lambda pair: (-pair[1][0], pair[1][1]))]
            gate_release.set()
            with scheduler._condition:
                self.assertTrue(scheduler._condition.wait_for(
                    lambda: all(task.status in (TaskStatus.SUCCEEDED, TaskStatus.CANCELLED)
                                for task in scheduler._tasks.values()), timeout=8))
            self.assertEqual(executed, expected, configuration)
            for task_id, (_, _, cancelled) in model.items():
                expected_status = TaskStatus.CANCELLED if cancelled else TaskStatus.SUCCEEDED
                self.assertEqual(scheduler.get_task(task_id).status, expected_status)
            self.assertTrue(scheduler.check_invariants())
            self.assertTrue(scheduler.shutdown(wait=True, timeout=3))
        self.assertEqual(total_operations, 2000)


if __name__ == "__main__":
    unittest.main()
