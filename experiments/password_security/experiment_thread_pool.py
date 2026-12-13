"""Experiments for understanding Python thread pools."""

import os
import threading
import time

from concurrent.futures import ThreadPoolExecutor


TASK_COUNT = 4
MAX_WORKERS = 8


def worker(task_id: int) -> str:
    """Execute a simulated workload."""

    print(
        f"Task {task_id} started | "
        f"PID: {os.getpid()} | "
        f"Thread: {threading.current_thread().name}"
    )

    time.sleep(1)

    return f"Task {task_id} completed"


def run_sequential() -> float:
    """Execute tasks sequentially."""

    print("SEQUENTIAL EXECUTION")
    print("-" * 50)

    start = time.perf_counter()

    for task_id in range(1, TASK_COUNT + 1):
        print(worker(task_id))

    duration = time.perf_counter() - start

    print(f"Sequential duration: {duration:.3f} seconds")

    return duration


def run_concurrent() -> float:
    """Execute tasks using a thread pool."""

    print()
    print("CONCURRENT EXECUTION")
    print("-" * 50)

    print(f"Maximum workers: {MAX_WORKERS}")

    start = time.perf_counter()

    with ThreadPoolExecutor(
        max_workers=MAX_WORKERS
    ) as executor:

        futures = [
            executor.submit(worker, task_id)
            for task_id in range(1, TASK_COUNT + 1)
        ]

        for future in futures:
            print(future.result())

    duration = time.perf_counter() - start

    print(f"Concurrent duration: {duration:.3f} seconds")

    return duration


def main() -> None:
    """Compare sequential and concurrent execution."""

    sequential_duration = run_sequential()

    concurrent_duration = run_concurrent()

    speedup = sequential_duration / concurrent_duration

    efficiency = speedup / MAX_WORKERS * 100

    print()
    print("PERFORMANCE SUMMARY")
    print("=" * 50)

    print(f"Tasks:                 {TASK_COUNT}")
    print(f"Maximum workers:       {MAX_WORKERS}")
    print(f"Sequential duration:   {sequential_duration:.3f} s")
    print(f"Concurrent duration:   {concurrent_duration:.3f} s")
    print(f"Sequential throughput: {TASK_COUNT / sequential_duration:.2f} ops/s")
    print(f"Concurrent throughput: {TASK_COUNT / concurrent_duration:.2f} ops/s")
    print(f"Speedup:               {speedup:.2f}x")
    print(f"Scaling efficiency:    {efficiency:.2f}%")


if __name__ == "__main__":
    main()