"""Experiments for understanding Future exception handling."""

import time
import threading

from concurrent.futures import ThreadPoolExecutor


def worker(task_id: int) -> str:
    """Execute a task that may fail."""

    print(
        f"Task {task_id} started | "
        f"Thread: {threading.current_thread().name}"
    )

    time.sleep(1)

    if task_id == 3:
        raise RuntimeError("Simulated worker failure")

    return f"Task {task_id} completed"


def main() -> None:
    """Demonstrate controlled worker exception handling."""

    successful = 0
    failed = 0

    with ThreadPoolExecutor(max_workers=2) as executor:

        futures = {
            executor.submit(worker, task_id): task_id
            for task_id in range(1, 5)
        }

        for future, task_id in futures.items():

            try:
                result = future.result()

                print(result)

                successful += 1

            except RuntimeError as error:

                print(f"Task {task_id} failed: {error}")

                failed += 1

    print()
    print("EXECUTION SUMMARY")
    print("=" * 50)

    print(f"Total tasks:      {len(futures)}")
    print(f"Successful tasks: {successful}")
    print(f"Failed tasks:     {failed}")


if __name__ == "__main__":
    main()