"""Run a deterministic priority and delayed-task scheduler demonstration."""
from __future__ import annotations

import threading

from task_scheduler import FakeClock, TaskPriority, TaskScheduler


def main() -> None:
    clock = FakeClock()
    scheduler = TaskScheduler(worker_count=1, max_pending_tasks=10, clock=clock)
    blocker_started = threading.Event()
    release_blocker = threading.Event()
    all_finished = threading.Event()
    execution_order: list[str] = []
    order_lock = threading.Lock()

    def record(label: str) -> str:
        with order_lock:
            execution_order.append(label)
            if len(execution_order) == 4:
                all_finished.set()
        return label

    def block_first_worker() -> str:
        blocker_started.set()
        if not release_blocker.wait(3):
            raise TimeoutError("demo did not release its worker gate")
        return record("worker-ready")

    try:
        first_id = scheduler.submit(block_first_worker, task_id="worker-gate")
        if not blocker_started.wait(2):
            raise RuntimeError("worker did not start")
        normal_id = scheduler.submit(record, "normal", priority=TaskPriority.NORMAL)
        high_id = scheduler.submit(record, "high", priority=TaskPriority.HIGH)
        delayed_id = scheduler.submit(record, "delayed-critical",
                                      priority=TaskPriority.CRITICAL, delay=5)
        print("Before deadline:", scheduler.get_task(delayed_id).status.value)
        clock.advance(5)
        release_blocker.set()
        if not all_finished.wait(3):
            raise RuntimeError("scheduled tasks did not finish")
        if not scheduler.shutdown(wait=True, timeout=3):
            raise RuntimeError("worker did not terminate")
        print("Execution order:", " -> ".join(execution_order))
        print("Statuses:", ", ".join(
            scheduler.get_task(task_id).status.value
            for task_id in (first_id, delayed_id, high_id, normal_id)))
        metrics = scheduler.metrics()
        print(f"Accepted tasks: {metrics.accepted_tasks}; attempts: {metrics.execution_attempts}")
        print("Invariants valid:", scheduler.check_invariants())
    finally:
        release_blocker.set()
        scheduler.shutdown(wait=True, timeout=3, immediate=True)


if __name__ == "__main__":
    main()
