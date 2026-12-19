#!/usr/bin/env python3
"""Run each portfolio test suite in its own project working directory."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence


EXPECTED_SYSTEMS: tuple[str, ...] = (
    "parking-lot-system",
    "library-management-system",
    "lru-cache",
    "vending-machine",
    "tic-tac-toe",
    "snake-and-ladder",
    "logger-system",
    "notification-system",
    "elevator-system",
    "atm-system",
    "splitwise",
    "movie-ticket-booking",
    "food-delivery-system",
    "car-rental-system",
    "rate-limiter",
    "lfu-cache",
    "chess",
    "ride-booking-system",
    "in-memory-file-system",
    "task-scheduler",
)

SUMMARY_RE = re.compile(r"Ran (\d+) tests? in [\d.]+s")
COUNT_RE = re.compile(r"\b(failures|errors|skipped|unexpected successes)=(\d+)\b")


@dataclass(frozen=True)
class SuiteResult:
    """Summarize one isolated unittest subprocess."""

    name: str
    executed: int = 0
    failures: int = 0
    errors: int = 0
    skipped: int = 0
    duration_seconds: float = 0.0
    return_code: int = 0
    problem: str | None = None
    output: str = ""


def _parse_summary(output: str) -> tuple[int, int, int, int] | None:
    """Return executed/failure/error/skipped counts from unittest output."""
    match = SUMMARY_RE.search(output)
    if match is None:
        return None

    executed = int(match.group(1))
    summary = next(
        (line for line in output[match.end() :].splitlines() if line.startswith(("OK", "FAILED"))),
        "",
    )
    counts = {name: int(value) for name, value in COUNT_RE.findall(summary)}
    failures = counts.get("failures", 0) + counts.get("unexpected successes", 0)
    errors = counts.get("errors", 0)
    skipped = counts.get("skipped", 0)
    return executed, failures, errors, skipped


def run_suite(root: Path, name: str, timeout: float) -> SuiteResult:
    """Run one suite with an isolated cwd and bounded execution time."""
    project_dir = root / name
    test_dir = project_dir / "tests"
    if not project_dir.is_dir():
        return SuiteResult(name=name, problem="project directory is missing")
    if not test_dir.is_dir():
        return SuiteResult(name=name, problem="tests directory is missing")
    if not any(test_dir.glob("test*.py")):
        return SuiteResult(name=name, problem="no test*.py files found")

    command = [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    started = time.monotonic()
    try:
        completed = subprocess.run(
            command,
            cwd=project_dir,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired as exc:
        output = _decode_output(exc.stdout) + _decode_output(exc.stderr)
        return SuiteResult(
            name=name,
            duration_seconds=time.monotonic() - started,
            return_code=124,
            problem=f"timed out after {timeout:g} seconds",
            output=output,
        )
    except OSError as exc:
        return SuiteResult(
            name=name,
            duration_seconds=time.monotonic() - started,
            return_code=127,
            problem=f"could not start unittest subprocess: {exc}",
        )

    duration = time.monotonic() - started
    output = completed.stdout + completed.stderr
    parsed = _parse_summary(output)
    if parsed is None:
        return SuiteResult(
            name=name,
            duration_seconds=duration,
            return_code=completed.returncode,
            problem="unittest summary was not found",
            output=output,
        )

    executed, failures, errors, skipped = parsed
    problem = None
    if executed == 0:
        problem = "unittest discovered zero tests"
    elif completed.returncode != 0:
        problem = f"unittest exited with status {completed.returncode}"
    return SuiteResult(
        name=name,
        executed=executed,
        failures=failures,
        errors=errors,
        skipped=skipped,
        duration_seconds=duration,
        return_code=completed.returncode,
        problem=problem,
        output=output,
    )


def _decode_output(value: str | bytes | None) -> str:
    """Normalize partial subprocess output returned on timeout."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


def _arguments(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--timeout-seconds",
        type=float,
        default=600.0,
        help="maximum time allowed for each project suite (default: 600)",
    )
    args = parser.parse_args(argv)
    if args.timeout_seconds <= 0:
        parser.error("--timeout-seconds must be greater than zero")
    return args


def main(argv: Sequence[str] | None = None) -> int:
    """Run all required suites and print actual aggregate results."""
    args = _arguments(argv)
    root = Path(__file__).resolve().parent.parent
    results = [run_suite(root, name, args.timeout_seconds) for name in EXPECTED_SYSTEMS]

    for result in results:
        if result.problem is None:
            passed = result.executed - result.failures - result.errors - result.skipped
            state = "PASS" if result.return_code == 0 else "FAIL"
            print(
                f"{state} {result.name}: {result.executed} tests; "
                f"{passed} passed, {result.failures} failed, {result.errors} errors, "
                f"{result.skipped} skipped ({result.duration_seconds:.2f}s)"
            )
        else:
            print(f"ERROR {result.name}: {result.problem}")
            if result.output:
                print("\n".join(result.output.splitlines()[-30:]))

    executed = sum(result.executed for result in results)
    failures = sum(result.failures for result in results)
    errors = sum(result.errors for result in results)
    skipped = sum(result.skipped for result in results)
    passed = executed - failures - errors - skipped
    suite_errors = sum(result.problem is not None for result in results)
    print(
        f"\nAggregate: {len(results)} expected suites; {executed} tests executed; "
        f"{passed} passed, {failures} failed, {errors} errors, {skipped} skipped; "
        f"{suite_errors} suite execution issues."
    )
    return 1 if failures or errors or suite_errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
