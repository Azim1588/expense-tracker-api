"""Validation experiments for the concurrent benchmark engine."""

import threading
import time

from pprint import pprint

from benchmarks.benchmark_password_security import (
    benchmark_concurrent_operation,
)


def experiment_warmup_accounting() -> None:
    """Validate warm-up and measured operation counts."""

    execution_count = 0
    lock = threading.Lock()

    def operation() -> None:
        nonlocal execution_count

        with lock:
            execution_count += 1

        time.sleep(0.05)

    results = benchmark_concurrent_operation(
        operation=operation,
        workers=4,
        warmup_iterations=4,
        iterations=8,
    )

    pprint(results)

    print()
    print("Total executions:", execution_count)
    print("Measured operations:", results["operations"])

    assert execution_count == 12
    assert results["operations"] == 8

    print("Warm-up accounting validation passed.")

def experiment_concurrency_limit() -> None:
    """Validate the maximum number of active operations."""

    workers = 4

    active_operations = 0
    peak_active_operations = 0
    execution_count = 0

    lock = threading.Lock()

    def operation() -> None:
        nonlocal active_operations
        nonlocal peak_active_operations
        nonlocal execution_count

        with lock:
            active_operations += 1
            execution_count += 1

            peak_active_operations = max(
                peak_active_operations,
                active_operations,
            )

        try:
            time.sleep(0.1)

        finally:
            with lock:
                active_operations -= 1

    results = benchmark_concurrent_operation(
        operation=operation,
        workers=workers,
        warmup_iterations=0,
        iterations=12,
    )

    pprint(results)

    print()
    print("Configured workers:", workers)
    print("Peak active operations:", peak_active_operations)
    print("Total executions:", execution_count)
    print("Remaining active operations:", active_operations)

    assert 1 < peak_active_operations <= workers
    assert execution_count == 12
    assert active_operations == 0
    assert results["operations"] == 12

    print("Concurrency limit validation passed.")


if __name__ == "__main__":
    experiment_warmup_accounting()

    print()
    print("=" * 65)
    print("CONCURRENCY LIMIT EXPERIMENT")
    print("=" * 65)

    experiment_concurrency_limit()