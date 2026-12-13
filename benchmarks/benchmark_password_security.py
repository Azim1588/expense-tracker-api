"""Performance benchmarks for password security utilities."""
import argparse
import math
import os
import platform
import statistics
import sys
import time

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import version

from security import (
    hash_password,
    verify_password,
    needs_rehash,
)


# =====================================================
# 1. Benchmark Configuration
# =====================================================

# Sequential benchmark configuration
WARMUP_ITERATIONS = 5
BENCHMARK_ITERATIONS = 100

# Concurrent benchmark configuration
CONCURRENT_WORKERS = (1, 2, 4, 8)
CONCURRENT_WARMUP_ITERATIONS = 8
CONCURRENT_ITERATIONS = 100

# Benchmark test data
BENCHMARK_PASSWORD = "Backend101-Benchmark!"
INCORRECT_PASSWORD = "Incorrect-Benchmark!"

# =====================================================
# 2. Environment Information
# =====================================================

def print_environment(
    configuration: dict[str, str | int | tuple[int, ...]],
) -> None:
    """Display the execution environment and resolved settings."""

    print("=" * 65)
    print("PASSWORD SECURITY PERFORMANCE BENCHMARK")
    print("=" * 65)

    print(f"Python version:       {platform.python_version()}")
    print(f"Operating system:     {platform.platform()}")
    print(f"Architecture:         {platform.machine()}")
    print(f"Logical CPUs:         {os.cpu_count()}")
    print(f"Usable CPUs:          {os.process_cpu_count()}")
    print(f"Argon2-cffi version:  {version('argon2-cffi')}")
    print(f"Execution mode:       {configuration['mode']}")

    if configuration["mode"] in ("sequential", "both"):

        print()
        print("Sequential benchmark configuration")
        print("-" * 65)

        print(
            "Warm-up iterations:   "
            f"{configuration['sequential_warmup']}"
        )

        print(
            "Measured iterations:  "
            f"{configuration['sequential_iterations']}"
        )

        print("Concurrency:          1")
        print("Timing unit:          Milliseconds")

    if configuration["mode"] in ("concurrent", "both"):

        print()
        print("Concurrent benchmark configuration")
        print("-" * 65)

        print(
            "Worker configurations: "
            f"{configuration['workers']}"
        )

        print(
            "Warm-up iterations:    "
            f"{configuration['concurrent_warmup']}"
        )

        print(
            "Measured iterations:   "
            f"{configuration['concurrent_iterations']}"
        )

        print("Execution engine:   ThreadPoolExecutor")
        print("Timing unit:        Milliseconds")
# =====================================================
# 3. Statistical Analysis
# =====================================================
def calculate_percentile(
    values: list[float],
    percentile: float,
) -> float:
    """Calculate a percentile using the nearest-rank method."""

    if not values:
        raise ValueError(
            "Cannot calculate percentile of empty data."
        )

    if not 0 < percentile <= 100:
        raise ValueError(
            "Percentile must be between 0 and 100, excluding 0."
        )

    sorted_values = sorted(values)

    rank = math.ceil(
        (percentile / 100) * len(sorted_values)
    )

    return sorted_values[rank - 1]


def calculate_statistics(
    latencies: list[float],
    total_duration_seconds: float,
) -> dict[str, int | float]:
    """Calculate summary statistics for benchmark measurements."""

    if not latencies:
        raise ValueError(
            "Cannot calculate statistics of empty data."
        )

    if (
        not math.isfinite(total_duration_seconds)
        or total_duration_seconds <= 0
    ):
        raise ValueError(
            "Total duration must be finite and greater than zero."
        )

    if any(
        not math.isfinite(latency) or latency < 0
        for latency in latencies
    ):
        raise ValueError(
            "Latencies must be finite and non-negative."
        )

    return {
        "operations": len(latencies),
        "min_ms": min(latencies),
        "max_ms": max(latencies),
        "mean_ms": statistics.mean(latencies),
        "median_ms": statistics.median(latencies),
        "p95_ms": calculate_percentile(latencies, 95),
        "std_dev_ms": statistics.pstdev(latencies),
        "throughput_ops_sec": (
            len(latencies) / total_duration_seconds
        ),
    }

def calculate_scaling_metrics(
    baseline_metrics: dict[str, int | float],
    current_metrics: dict[str, int | float],
    workers: int,
) -> dict[str, float]:
    """Calculate performance scaling relative to a baseline."""

    # Validate worker configuration.
    if type(workers) is not int:
        raise TypeError(
            "Worker count must be an integer."
        )

    if workers <= 0:
        raise ValueError(
            "Worker count must be greater than zero."
        )

    # Extract baseline measurements.
    baseline_throughput = baseline_metrics[
        "throughput_ops_sec"
    ]

    baseline_latency = baseline_metrics["mean_ms"]

    # Extract current measurements.
    current_throughput = current_metrics[
        "throughput_ops_sec"
    ]

    current_latency = current_metrics["mean_ms"]

    # Validate measurements.
    measurements = (
        baseline_throughput,
        baseline_latency,
        current_throughput,
        current_latency,
    )

    for measurement in measurements:
        if (
            not math.isfinite(measurement)
            or measurement <= 0
        ):
            raise ValueError(
                "Performance measurements must be finite "
                "and greater than zero."
            )

    # Calculate scaling metrics.
    speedup = (
        current_throughput / baseline_throughput
    )

    efficiency_percent = (
        speedup / workers
    ) * 100

    latency_inflation = (
        current_latency / baseline_latency
    )

    throughput_improvement_percent = (
        speedup - 1
    ) * 100

    return {
        "speedup": speedup,
        "efficiency_percent": efficiency_percent,
        "latency_inflation": latency_inflation,
        "throughput_improvement_percent": (
            throughput_improvement_percent
        ),
    }
# =====================================================
# 4. Operation Timing Engine
# =====================================================

def time_operation(
    operation: Callable[[], object],
) -> float:
    """Execute an operation and return its duration in milliseconds."""

    if not callable(operation):
        raise TypeError("Operation must be callable.")

    operation_start = time.perf_counter()

    operation()

    operation_end = time.perf_counter()

    return (operation_end - operation_start) * 1000

def benchmark_concurrent_operation(
    operation: Callable[[], object],
    workers: int,
    warmup_iterations: int = CONCURRENT_WARMUP_ITERATIONS,
    iterations: int = CONCURRENT_ITERATIONS,
) -> dict[str, int | float]:
    """Benchmark concurrent operations using a thread pool."""

    # Validate the operation.
    if not callable(operation):
        raise TypeError("Operation must be callable.")

    # Validate configuration types.
    if type(workers) is not int:
        raise TypeError("Worker count must be an integer.")

    if type(warmup_iterations) is not int:
        raise TypeError("Warm-up iterations must be an integer.")

    if type(iterations) is not int:
        raise TypeError("Measured iterations must be an integer.")

    # Validate configuration values.
    if workers <= 0:
        raise ValueError(
            "Worker count must be greater than zero."
        )

    if warmup_iterations < 0:
        raise ValueError(
            "Warm-up iterations cannot be negative."
        )

    if iterations <= 0:
        raise ValueError(
            "Measured iterations must be greater than zero."
        )

    # Create the thread pool.
    with ThreadPoolExecutor(max_workers=workers) as executor:

        # Execute warm-up operations.
        warmup_futures = [
            executor.submit(operation)
            for _ in range(warmup_iterations)
        ]

        # Wait for all warm-up operations to finish.
        for future in warmup_futures:
            future.result()

        # Start measuring the complete workload.
        workload_start = time.perf_counter()

        # Submit measured operations.
        futures = [
            executor.submit(time_operation, operation)
            for _ in range(iterations)
        ]

        # Collect individual operation latencies.
        latencies = [
            future.result()
            for future in futures
        ]

        # Stop measuring the complete workload.
        workload_end = time.perf_counter()

    total_duration_seconds = (
        workload_end - workload_start
    )

    # Reuse the existing statistical analysis engine.
    results = calculate_statistics(
        latencies,
        total_duration_seconds,
    )

    # Add concurrent execution metadata.
    results["workers"] = workers
    results["duration_seconds"] = total_duration_seconds

    return results

def benchmark_operation(
    operation: Callable[[], object],
    warmup_iterations: int = WARMUP_ITERATIONS,
    iterations: int = BENCHMARK_ITERATIONS,
) -> dict[str, int | float]:
    """Benchmark a callable operation and return performance statistics."""

    if not callable(operation):
        raise TypeError("Operation must be callable.")

    if warmup_iterations < 0:
        raise ValueError(
            "Warm-up iterations cannot be negative."
        )

    if iterations <= 0:
        raise ValueError(
            "Measured iterations must be greater than zero."
        )

    # Execute warm-up operations without recording measurements.
    for _ in range(warmup_iterations):
        operation()

    latencies: list[float] = []

    workload_start = time.perf_counter()

    # Execute and measure individual operations.
    for _ in range(iterations):
        operation_start = time.perf_counter()

        operation()

        operation_end = time.perf_counter()

        latency_ms = (
            operation_end - operation_start
        ) * 1000

        latencies.append(latency_ms)

    workload_end = time.perf_counter()

    total_duration_seconds = (
        workload_end - workload_start
    )

    return calculate_statistics(
        latencies,
        total_duration_seconds,
    )

# =====================================================
# 5. Sequential Benchmark Workloads
# =====================================================

def run_sequential_benchmarks(
    warmup_iterations: int = WARMUP_ITERATIONS,
    iterations: int = BENCHMARK_ITERATIONS,
) -> dict[str, dict[str, int | float]]:
    """Execute sequential password security benchmarks."""

    # Prepare benchmark data outside measured operations.
    stored_hash = hash_password(BENCHMARK_PASSWORD)

    # Validate benchmark preconditions.
    if not isinstance(stored_hash, str) or not stored_hash:
        raise RuntimeError(
            "Benchmark password hash generation failed."
        )

    if not verify_password(
        BENCHMARK_PASSWORD,
        stored_hash,
    ):
        raise RuntimeError(
            "Correct password verification failed."
        )

    if verify_password(
        INCORRECT_PASSWORD,
        stored_hash,
    ):
        raise RuntimeError(
            "Incorrect password was unexpectedly accepted."
        )

    if needs_rehash(stored_hash):
        raise RuntimeError(
            "Current password hash unexpectedly requires rehashing."
        )

    # Define benchmark workloads.
    operations: dict[str, Callable[[], object]] = {
        "BENCH-01: Password hashing": (
            lambda: hash_password(BENCHMARK_PASSWORD)
        ),

        "BENCH-02: Successful verification": (
            lambda: verify_password(
                BENCHMARK_PASSWORD,
                stored_hash,
            )
        ),

        "BENCH-03: Failed verification": (
            lambda: verify_password(
                INCORRECT_PASSWORD,
                stored_hash,
            )
        ),

        "BENCH-04: Rehash detection": (
            lambda: needs_rehash(stored_hash)
        ),
    }

    results: dict[str, dict[str, int | float]] = {}

    # Execute each benchmark sequentially.
    for name, operation in operations.items():
        print(f"Running {name}...")

        results[name] = benchmark_operation(
            operation,
            warmup_iterations=warmup_iterations,
            iterations=iterations,
        )

    return results

# =====================================================
# 6. Concurrent Benchmark Workloads
# =====================================================

def create_concurrent_workloads() -> dict[
    str, Callable[[], object]
]:
    """Create validated password security benchmark workloads."""

    # Generate a stored password hash for verification.
    stored_hash = hash_password(BENCHMARK_PASSWORD)

    # Validate the initial benchmark environment.
    if not isinstance(stored_hash, str) or not stored_hash:
        raise RuntimeError(
            "Benchmark password hash generation failed."
        )

    if verify_password(
        BENCHMARK_PASSWORD,
        stored_hash,
    ) is not True:
        raise RuntimeError(
            "Correct password verification failed."
        )

    if verify_password(
        INCORRECT_PASSWORD,
        stored_hash,
    ) is not False:
        raise RuntimeError(
            "Incorrect password was unexpectedly accepted."
        )

    if needs_rehash(stored_hash):
        raise RuntimeError(
            "Current password hash unexpectedly requires rehashing."
        )

    # Define the hashing workload.
    def hashing_workload() -> None:
        result = hash_password(BENCHMARK_PASSWORD)

        if not isinstance(result, str) or not result:
            raise RuntimeError(
                "Password hashing returned an invalid result."
            )

    # Define the successful verification workload.
    def successful_verification_workload() -> None:
        result = verify_password(
            BENCHMARK_PASSWORD,
            stored_hash,
        )

        if result is not True:
            raise RuntimeError(
                "Correct password verification failed."
            )

    # Define the failed verification workload.
    def failed_verification_workload() -> None:
        result = verify_password(
            INCORRECT_PASSWORD,
            stored_hash,
        )

        if result is not False:
            raise RuntimeError(
                "Incorrect password verification returned an unexpected result."
            )

    return {
        "BENCH-01: Password hashing": hashing_workload,
        "BENCH-02: Successful verification": (
            successful_verification_workload
        ),
        "BENCH-03: Failed verification": (
            failed_verification_workload
        ),
    }


def run_concurrent_benchmarks(
    worker_configurations: tuple[int, ...] = CONCURRENT_WORKERS,
    warmup_iterations: int = CONCURRENT_WARMUP_ITERATIONS,
    iterations: int = CONCURRENT_ITERATIONS,
) -> dict[str, dict[int, dict[str, int | float]]]:
    """Execute concurrent password security benchmark scenarios."""

    # Validate worker configurations.
    if not isinstance(worker_configurations, tuple):
        raise TypeError(
            "Worker configurations must be a tuple."
        )

    if not worker_configurations:
        raise ValueError(
            "Worker configurations cannot be empty."
        )

    for workers in worker_configurations:
        if type(workers) is not int:
            raise TypeError(
                "Worker counts must be integers."
            )

        if workers <= 0:
            raise ValueError(
                "Worker counts must be greater than zero."
            )

    if len(set(worker_configurations)) != len(worker_configurations):
        raise ValueError(
            "Worker configurations cannot contain duplicates."
        )

    # Validate iteration configuration.
    if type(warmup_iterations) is not int:
        raise TypeError(
            "Warm-up iterations must be an integer."
        )

    if type(iterations) is not int:
        raise TypeError(
            "Measured iterations must be an integer."
        )

    if warmup_iterations < 0:
        raise ValueError(
            "Warm-up iterations cannot be negative."
        )

    if iterations <= 0:
        raise ValueError(
            "Measured iterations must be greater than zero."
        )

    # Create validated benchmark workloads.
    workloads = create_concurrent_workloads()

    results: dict[
        str, dict[int, dict[str, int | float]]
    ] = {}

    # Execute each workload independently.
    for name, operation in workloads.items():

        results[name] = {}

        # Evaluate each worker configuration.
        for workers in worker_configurations:

            print(
                f"Running {name} | Workers: {workers}..."
            )

            metrics = benchmark_concurrent_operation(
                operation=operation,
                workers=workers,
                warmup_iterations=warmup_iterations,
                iterations=iterations,
            )

            # Store scenario results.
            results[name][workers] = metrics

    return results

def enrich_concurrent_results(
    results: dict[str, dict[int, dict[str, int | float]]],
) -> dict[str, dict[int, dict[str, int | float]]]:
    """Enrich concurrent benchmark results with scaling metrics."""

    # Validate benchmark results.
    if not results:
        raise ValueError(
            "Concurrent benchmark results cannot be empty."
        )

    enriched_results: dict[
        str, dict[int, dict[str, int | float]]
    ] = {}

    # Process each workload independently.
    for name, configurations in results.items():

        # Ensure the workload has a one-worker baseline.
        if 1 not in configurations:
            raise ValueError(
                f"Workload '{name}' is missing "
                "the one-worker baseline."
            )

        baseline_metrics = configurations[1]

        enriched_results[name] = {}

        # Calculate scaling metrics for each configuration.
        for workers, metrics in configurations.items():

            scaling_metrics = calculate_scaling_metrics(
                baseline_metrics=baseline_metrics,
                current_metrics=metrics,
                workers=workers,
            )

            # Combine raw and derived measurements.
            enriched_results[name][workers] = {
                **metrics,
                **scaling_metrics,
            }

    return enriched_results

# =====================================================
# 8. Command-Line Interface and Application Entry Point
# =====================================================

def print_results(
    results: dict[str, dict[str, int | float]],
) -> None:
    """Display formatted password security benchmark results."""

    print()
    print("=" * 65)
    print("SEQUENTIAL BENCHMARK RESULTS")
    print("=" * 65)

    for name, metrics in results.items():
        print()
        print(name)
        print("-" * 65)

        print(
            f"Measured operations:   "
            f"{metrics['operations']}"
        )

        print(
            f"Minimum latency:       "
            f"{metrics['min_ms']:.6f} ms"
        )

        print(
            f"Maximum latency:       "
            f"{metrics['max_ms']:.6f} ms"
        )

        print(
            f"Mean latency:          "
            f"{metrics['mean_ms']:.6f} ms"
        )

        print(
            f"Median latency (P50):  "
            f"{metrics['median_ms']:.6f} ms"
        )

        print(
            f"P95 latency:           "
            f"{metrics['p95_ms']:.6f} ms"
        )

        print(
            f"Standard deviation:    "
            f"{metrics['std_dev_ms']:.6f} ms"
        )

        print(
            f"Throughput:            "
            f"{metrics['throughput_ops_sec']:.2f} ops/s"
        )

    print()
    print("=" * 65)

def print_concurrent_results(
    results: dict[str, dict[int, dict[str, int | float]]],
) -> None:
    """Display concurrent performance and scaling results."""

    if not results:
        raise ValueError(
            "Concurrent benchmark results cannot be empty."
        )

    print()
    print("=" * 100)
    print("CONCURRENT BENCHMARK RESULTS")
    print("=" * 100)

    total_scenarios = 0
    total_operations = 0

    # Process each benchmark workload.
    for name, configurations in results.items():

        print()
        print(name)
        print("=" * 100)

        # Display performance measurements.
        print()
        print("Performance measurements")
        print("-" * 100)

        print(
            f"{'Workers':>8}"
            f"{'Ops':>8}"
            f"{'Mean(ms)':>12}"
            f"{'Median(ms)':>12}"
            f"{'P95(ms)':>12}"
            f"{'StdDev(ms)':>12}"
            f"{'Duration(s)':>14}"
            f"{'Ops/s':>12}"
        )

        print("-" * 100)

        for workers, metrics in sorted(
            configurations.items()
        ):

            print(
                f"{workers:>8}"
                f"{metrics['operations']:>8}"
                f"{metrics['mean_ms']:>12.2f}"
                f"{metrics['median_ms']:>12.2f}"
                f"{metrics['p95_ms']:>12.2f}"
                f"{metrics['std_dev_ms']:>12.2f}"
                f"{metrics['duration_seconds']:>14.3f}"
                f"{metrics['throughput_ops_sec']:>12.2f}"
            )

            total_scenarios += 1
            total_operations += metrics["operations"]

        # Display scaling measurements.
        print()
        print("Scaling measurements")
        print("-" * 100)

        print(
            f"{'Workers':>8}"
            f"{'Speedup':>14}"
            f"{'Efficiency':>16}"
            f"{'Latency Ratio':>18}"
            f"{'Improvement':>18}"
        )

        print("-" * 100)

        for workers, metrics in sorted(
            configurations.items()
        ):

            print(
                f"{workers:>8}"
                f"{metrics['speedup']:>13.2f}x"
                f"{metrics['efficiency_percent']:>15.2f}%"
                f"{metrics['latency_inflation']:>17.2f}x"
                f"{metrics['throughput_improvement_percent']:>17.2f}%"
            )

    # Display benchmark summary.
    print()
    print("=" * 100)
    print("CONCURRENT BENCHMARK SUMMARY")
    print("=" * 100)

    print(f"Workloads:            {len(results)}")
    print(f"Scenarios:            {total_scenarios}")
    print(f"Measured operations:  {total_operations}")

    print("=" * 100)


# =====================================================
# 8. Command-Line Interface and Application Entry Point
# =====================================================

def parse_arguments(
    argv: list[str] | None = None,
) -> argparse.Namespace:
    """Parse benchmark command-line arguments."""

    parser = argparse.ArgumentParser(
        description=(
            "Benchmark password security performance "
            "under sequential and concurrent workloads."
        ),
        allow_abbrev=False,
    )

    parser.add_argument(
        "--mode",
        choices=("sequential", "concurrent", "both"),
        default="sequential",
        help="Benchmark execution mode. Default: sequential.",
    )

    parser.add_argument(
        "--iterations",
        type=int,
        default=None,
        help=(
            "Override measured iterations per scenario. "
            "Default: mode-specific configuration."
        ),
    )

    parser.add_argument(
        "--warmup",
        type=int,
        default=None,
        help=(
            "Override warm-up iterations. "
            "Default: mode-specific configuration."
        ),
    )

    parser.add_argument(
        "--workers",
        type=int,
        nargs="+",
        default=None,
        help=(
            "Concurrent worker configurations. "
            f"Default: {CONCURRENT_WORKERS}."
        ),
    )

    return parser.parse_args(argv)


def validate_arguments(
    args: argparse.Namespace,
) -> None:
    """Validate benchmark configuration rules."""

    if args.iterations is not None:
        if args.iterations <= 0:
            raise ValueError(
                "Measured iterations must be greater than zero."
            )

    if args.warmup is not None:
        if args.warmup < 0:
            raise ValueError(
                "Warm-up iterations cannot be negative."
            )

    if args.workers is not None:

        if args.mode == "sequential":
            raise ValueError(
                "--workers is only supported in "
                "concurrent or both modes."
            )

        if any(workers <= 0 for workers in args.workers):
            raise ValueError(
                "Worker counts must be greater than zero."
            )

        if len(set(args.workers)) != len(args.workers):
            raise ValueError(
                "Worker configurations cannot contain duplicates."
            )

        if 1 not in args.workers:
            raise ValueError(
                "Worker configurations must include "
                "a one-worker baseline."
            )


def resolve_configuration(
    args: argparse.Namespace,
) -> dict[str, str | int | tuple[int, ...]]:
    """Resolve benchmark arguments into execution settings."""

    validate_arguments(args)

    sequential_iterations = (
        args.iterations
        if args.iterations is not None
        else BENCHMARK_ITERATIONS
    )

    sequential_warmup = (
        args.warmup
        if args.warmup is not None
        else WARMUP_ITERATIONS
    )

    concurrent_iterations = (
        args.iterations
        if args.iterations is not None
        else CONCURRENT_ITERATIONS
    )

    concurrent_warmup = (
        args.warmup
        if args.warmup is not None
        else CONCURRENT_WARMUP_ITERATIONS
    )

    workers = (
        tuple(args.workers)
        if args.workers is not None
        else CONCURRENT_WORKERS
    )

    return {
        "mode": args.mode,
        "sequential_iterations": sequential_iterations,
        "sequential_warmup": sequential_warmup,
        "concurrent_iterations": concurrent_iterations,
        "concurrent_warmup": concurrent_warmup,
        "workers": workers,
    }


def main(
    argv: list[str] | None = None,
) -> int:
    """Coordinate benchmark configuration and execution."""

    args = parse_arguments(argv)

    try:
        configuration = resolve_configuration(args)

    except ValueError as exc:

        print(
            f"Configuration error: {exc}",
            file=sys.stderr,
        )

        return 2

    print_environment(configuration)

    mode = configuration["mode"]

    # Execute sequential benchmark pipeline.
    if mode in ("sequential", "both"):

        print()
        print("Starting sequential benchmarks...")
        print()

        sequential_results = run_sequential_benchmarks(
            warmup_iterations=configuration[
                "sequential_warmup"
            ],
            iterations=configuration[
                "sequential_iterations"
            ],
        )

        print_results(sequential_results)

    # Execute concurrent benchmark pipeline.
    if mode in ("concurrent", "both"):

        print()
        print("Starting concurrent benchmarks...")
        print()

        concurrent_results = run_concurrent_benchmarks(
            worker_configurations=configuration["workers"],
            warmup_iterations=configuration[
                "concurrent_warmup"
            ],
            iterations=configuration[
                "concurrent_iterations"
            ],
        )

        enriched_results = enrich_concurrent_results(
            concurrent_results
        )

        print_concurrent_results(enriched_results)

    return 0


if __name__ == "__main__":
    sys.exit(main())