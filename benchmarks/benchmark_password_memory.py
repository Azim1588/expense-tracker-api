"""Memory consumption benchmarks for password security operations."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
import math
import os
import platform
import statistics
import sys
import threading
import time

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

import psutil
import security as benchmark_security
from security import (
    hash_password,
    verify_password,
)

BYTES_PER_MIB = 1024 ** 2
NANOSECONDS_PER_MILLISECOND = 1_000_000

BENCHMARK_PASSWORD = "BenchmarkPassword123!"


# ================================================================
# LAYER 1: MEMORY INSTRUMENTATION
# ================================================================


@dataclass(frozen=True, slots=True)
class MemorySample:
    """Represent a timestamped process memory measurement."""

    timestamp_ns: int
    rss_bytes: int

    @property
    def rss_mib(self) -> float:
        """Return resident memory in MiB."""

        return self.rss_bytes / BYTES_PER_MIB


class MemoryMonitor:
    """Collect timestamped process RSS measurements."""

    def __init__(
        self,
        interval_seconds: float = 0.001,
    ) -> None:

        if (
            not math.isfinite(interval_seconds)
            or interval_seconds <= 0
        ):
            raise ValueError(
                "Sampling interval must be positive and finite"
            )

        self._interval_seconds = interval_seconds
        self._process = psutil.Process(os.getpid())

        self._samples: list[MemorySample] = []

        self._stop_event = threading.Event()
        self._ready_event = threading.Event()

        self._thread: threading.Thread | None = None
        self._error: Exception | None = None

    def _capture_sample(self) -> MemorySample:
        """Capture the current process RSS."""

        return MemorySample(
            timestamp_ns=time.perf_counter_ns(),
            rss_bytes=self._process.memory_info().rss,
        )

    def _monitor_loop(self) -> None:
        """Collect samples until termination is requested."""

        try:
            while not self._stop_event.is_set():

                sample = self._capture_sample()

                self._samples.append(sample)

                self._ready_event.set()

                self._stop_event.wait(
                    self._interval_seconds
                )

        except Exception as exc:
            self._error = exc
            self._ready_event.set()

    def start(self) -> None:
        """Start the background monitoring thread."""

        if self._thread is not None:
            raise RuntimeError(
                "MemoryMonitor instances can only be started once"
            )

        self._thread = threading.Thread(
            target=self._monitor_loop,
            name="memory-monitor",
        )

        self._thread.start()

        if not self._ready_event.wait(timeout=5):
            self.stop()

            raise RuntimeError(
                "Memory monitor failed to start"
            )

        if self._error is not None:
            self.stop()

    def stop(self) -> None:
        """Stop monitoring and wait for thread termination."""

        if self._thread is None:
            return

        self._stop_event.set()
        self._thread.join()

        if self._error is not None:
            raise RuntimeError(
                "Memory monitoring failed"
            ) from self._error

    @property
    def samples(self) -> tuple[MemorySample, ...]:
        """Return an immutable snapshot of collected samples."""

        if self.is_running:
            raise RuntimeError(
                "Stop monitoring before accessing samples"
            )

        return tuple(self._samples)

    @property
    def is_running(self) -> bool:
        """Return whether the monitoring thread is active."""

        return (
            self._thread is not None
            and self._thread.is_alive()
        )


# ================================================================
# LAYER 2: WORKLOAD EXECUTION AND RESULT MODELS
# ================================================================


@dataclass(frozen=True, slots=True)
class OperationMeasurement:
    """Represent measurements for one workload operation."""

    iteration: int
    started_at_ns: int
    finished_at_ns: int
    rss_before_bytes: int
    rss_after_bytes: int

    @property
    def duration_ms(self) -> float:
        """Return operation duration in milliseconds."""

        return (
            self.finished_at_ns
            - self.started_at_ns
        ) / NANOSECONDS_PER_MILLISECOND

    @property
    def rss_change_bytes(self) -> int:
        """Return the net RSS change after the operation."""

        return (
            self.rss_after_bytes
            - self.rss_before_bytes
        )

    @property
    def rss_change_mib(self) -> float:
        """Return the net RSS change in MiB."""

        return self.rss_change_bytes / BYTES_PER_MIB


@dataclass(frozen=True, slots=True)
class SequentialBenchmarkResult:
    """Represent the results of a sequential workload."""

    workload_name: str
    baseline_rss_bytes: int
    final_rss_bytes: int

    operations: tuple[OperationMeasurement, ...]
    samples: tuple[MemorySample, ...]

    @property
    def iterations(self) -> int:
        """Return the number of completed operations."""

        return len(self.operations)

    @property
    def peak_rss_bytes(self) -> int:
        """Return the highest recorded RSS measurement."""

        peak = max(
            self.baseline_rss_bytes,
            self.final_rss_bytes,
        )

        for sample in self.samples:
            peak = max(
                peak,
                sample.rss_bytes,
            )

        for operation in self.operations:
            peak = max(
                peak,
                operation.rss_before_bytes,
                operation.rss_after_bytes,
            )

        return peak

    @property
    def incremental_rss_bytes(self) -> int:
        """Return the increase from baseline to peak RSS."""

        return (
            self.peak_rss_bytes
            - self.baseline_rss_bytes
        )

    @property
    def residual_rss_bytes(self) -> int:
        """Return the net RSS change after the workload."""

        return (
            self.final_rss_bytes
            - self.baseline_rss_bytes
        )


def run_sequential_workload(
    workload_name: str,
    operation: Callable[[], object],
    iterations: int,
    interval_seconds: float = 0.001,
) -> SequentialBenchmarkResult:
    """Execute and measure a sequential workload."""

    if iterations <= 0:
        raise ValueError(
            "Iterations must be positive"
        )

    process = psutil.Process(os.getpid())

    monitor = MemoryMonitor(
        interval_seconds=interval_seconds,
    )

    measurements: list[OperationMeasurement] = []

    baseline_rss = process.memory_info().rss

    monitor.start()

    try:
        for iteration in range(1, iterations + 1):

            rss_before = process.memory_info().rss

            started_at = time.perf_counter_ns()

            operation()

            finished_at = time.perf_counter_ns()

            rss_after = process.memory_info().rss

            measurement = OperationMeasurement(
                iteration=iteration,
                started_at_ns=started_at,
                finished_at_ns=finished_at,
                rss_before_bytes=rss_before,
                rss_after_bytes=rss_after,
            )

            measurements.append(measurement)

    finally:
        monitor.stop()

    final_rss = process.memory_info().rss

    return SequentialBenchmarkResult(
        workload_name=workload_name,
        baseline_rss_bytes=baseline_rss,
        final_rss_bytes=final_rss,
        operations=tuple(measurements),
        samples=monitor.samples,
    )


@dataclass(frozen=True, slots=True)
class ConcurrentBatchMeasurement:
    """Represent measurements for one concurrent workload batch."""

    batch_number: int
    completed_operations: int

    started_at_ns: int
    finished_at_ns: int

    baseline_rss_bytes: int
    final_rss_bytes: int

    samples: tuple[MemorySample, ...]

    @property
    def duration_ms(self) -> float:
        """Return batch execution duration in milliseconds."""

        return (
            self.finished_at_ns
            - self.started_at_ns
        ) / NANOSECONDS_PER_MILLISECOND

    @property
    def peak_rss_bytes(self) -> int:
        """Return the highest recorded batch RSS."""

        peak = max(
            self.baseline_rss_bytes,
            self.final_rss_bytes,
        )

        for sample in self.samples:
            peak = max(
                peak,
                sample.rss_bytes,
            )

        return peak

    @property
    def incremental_rss_bytes(self) -> int:
        """Return the increase from baseline to peak RSS."""

        return (
            self.peak_rss_bytes
            - self.baseline_rss_bytes
        )

    @property
    def residual_rss_bytes(self) -> int:
        """Return the net RSS change after the batch."""

        return (
            self.final_rss_bytes
            - self.baseline_rss_bytes
        )

    @property
    def throughput_per_second(self) -> float:
        """Return completed operations per second."""

        duration_seconds = self.duration_ms / 1000

        if duration_seconds <= 0:
            return 0.0

        return (
            self.completed_operations
            / duration_seconds
        )


@dataclass(frozen=True, slots=True)
class ConcurrentBenchmarkResult:
    """Represent the results of a concurrent workload."""

    workload_name: str
    workers: int

    baseline_rss_bytes: int
    final_rss_bytes: int

    batches: tuple[ConcurrentBatchMeasurement, ...]

    @property
    def batch_count(self) -> int:
        """Return the number of completed batches."""

        return len(self.batches)

    @property
    def total_operations(self) -> int:
        """Return the number of completed operations."""

        return sum(
            batch.completed_operations
            for batch in self.batches
        )

    @property
    def peak_rss_bytes(self) -> int:
        """Return the highest recorded workload RSS."""

        peak = max(
            self.baseline_rss_bytes,
            self.final_rss_bytes,
        )

        for batch in self.batches:
            peak = max(
                peak,
                batch.peak_rss_bytes,
            )

        return peak

    @property
    def incremental_rss_bytes(self) -> int:
        """Return the increase from initial to peak RSS."""

        return (
            self.peak_rss_bytes
            - self.baseline_rss_bytes
        )

    @property
    def residual_rss_bytes(self) -> int:
        """Return the net RSS change after the workload."""

        return (
            self.final_rss_bytes
            - self.baseline_rss_bytes
        )

    @property
    def total_batch_duration_ms(self) -> float:
        """Return batch durations, excluding recovery and experiment overhead."""

        return sum(
            batch.duration_ms
            for batch in self.batches
        )


def _validate_concurrent_number(
    value: object,
    name: str,
    *,
    allow_zero: bool = False,
) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number.")

    try:
        is_finite = math.isfinite(value)
    except OverflowError:
        is_finite = False

    if not is_finite or (
        value < 0 if allow_zero else value <= 0
    ):
        qualifier = "nonnegative" if allow_zero else "positive"
        raise ValueError(
            f"{name} must be finite and {qualifier}."
        )


def _validate_concurrent_configuration(
    operation: Callable[[], object],
    workers: int,
    interval_seconds: float,
    barrier_timeout_seconds: float,
    estimated_memory_per_worker_mib: float,
    minimum_available_memory_mib: float,
) -> None:
    if type(workers) is not int:
        raise TypeError("Worker count must be an integer.")

    if workers <= 0:
        raise ValueError("Worker count must be greater than zero.")

    if not callable(operation):
        raise TypeError("Operation must be callable.")

    _validate_concurrent_number(
        interval_seconds,
        "Sampling interval",
    )
    _validate_concurrent_number(
        barrier_timeout_seconds,
        "Barrier timeout",
    )
    _validate_concurrent_number(
        estimated_memory_per_worker_mib,
        "Estimated memory per worker",
    )
    _validate_concurrent_number(
        minimum_available_memory_mib,
        "Minimum available memory reserve",
        allow_zero=True,
    )


def _check_concurrent_memory_safety(
    workers: int,
    estimated_memory_per_worker_mib: float,
    minimum_available_memory_mib: float,
) -> None:
    available_memory_mib = (
        psutil.virtual_memory().available
        / BYTES_PER_MIB
    )
    estimated_workload_mib = (
        workers * estimated_memory_per_worker_mib
    )
    required_available_mib = (
        estimated_workload_mib
        + minimum_available_memory_mib
    )

    if available_memory_mib < required_available_mib:
        raise ValueError(
            "Insufficient available system memory: "
            f"workers={workers}, "
            f"available={available_memory_mib:.2f} MiB, "
            f"estimated workload={estimated_workload_mib:.2f} MiB, "
            f"required reserve={minimum_available_memory_mib:.2f} MiB, "
            f"total required={required_available_mib:.2f} MiB."
        )


def _abort_concurrent_barrier(
    barrier: threading.Barrier,
    execution_error: BaseException,
) -> None:
    try:
        barrier.abort()
    except BaseException as cleanup_error:
        execution_error.add_note(
            "Barrier cleanup also failed: "
            f"{cleanup_error!r}"
        )


def run_concurrent_workload(
    workload_name: str,
    operation: Callable[[], object],
    workers: int,
    interval_seconds: float = 0.001,
    *,
    barrier_timeout_seconds: float = 10.0,
    estimated_memory_per_worker_mib: float = 65.0,
    minimum_available_memory_mib: float = 512.0,
) -> ConcurrentBenchmarkResult:
    """Execute one synchronized batch and measure process RSS.

    The available-memory check is an advisory estimate and cannot guarantee
    protection from out-of-memory conditions or container-specific limits.
    The barrier timeout bounds synchronization waiting, not workload duration.
    """

    _validate_concurrent_configuration(
        operation,
        workers,
        interval_seconds,
        barrier_timeout_seconds,
        estimated_memory_per_worker_mib,
        minimum_available_memory_mib,
    )

    _check_concurrent_memory_safety(
        workers,
        estimated_memory_per_worker_mib,
        minimum_available_memory_mib,
    )

    process = psutil.Process(os.getpid())
    baseline_rss = process.memory_info().rss

    monitor = MemoryMonitor(
        interval_seconds=interval_seconds,
    )
    barrier = threading.Barrier(
        workers,
        timeout=barrier_timeout_seconds,
    )

    def synchronized_operation() -> object:
        try:
            barrier.wait()
        except threading.BrokenBarrierError as exc:
            raise RuntimeError(
                "Concurrent workload synchronization failed: "
                "barrier was broken or timed out."
            ) from exc

        return operation()

    execution_error: BaseException | None = None

    try:
        monitor.start()

        with ThreadPoolExecutor(max_workers=workers) as executor:
            started_at_ns = time.perf_counter_ns()
            futures = []

            try:
                for _ in range(workers):
                    futures.append(
                        executor.submit(synchronized_operation)
                    )
            except BaseException as submission_error:
                _abort_concurrent_barrier(
                    barrier,
                    submission_error,
                )

                for future in futures:
                    try:
                        future.result()
                    except BaseException as worker_error:
                        submission_error.add_note(
                            "A submitted worker also failed while the "
                            f"barrier was aborted: {worker_error!r}"
                        )

                raise

            try:
                worker_errors: list[Exception] = []

                for future in futures:
                    try:
                        future.result()
                    except Exception as exc:
                        worker_errors.append(exc)

                if worker_errors:
                    first_error = worker_errors[0]
                    for worker_error in worker_errors[1:]:
                        first_error.add_note(
                            "Another concurrent worker also failed: "
                            f"{worker_error!r}"
                        )
                    raise first_error
            except BaseException as batch_error:
                _abort_concurrent_barrier(
                    barrier,
                    batch_error,
                )
                raise

            finished_at_ns = time.perf_counter_ns()

    except BaseException as exc:
        execution_error = exc
        raise
    finally:
        try:
            monitor.stop()
        except BaseException as cleanup_error:
            if execution_error is None:
                raise

            execution_error.add_note(
                "Memory monitor cleanup also failed: "
                f"{cleanup_error!r}"
            )

    final_rss = process.memory_info().rss
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=workers,
        started_at_ns=started_at_ns,
        finished_at_ns=finished_at_ns,
        baseline_rss_bytes=baseline_rss,
        final_rss_bytes=final_rss,
        samples=monitor.samples,
    )

    return ConcurrentBenchmarkResult(
        workload_name=workload_name,
        workers=workers,
        baseline_rss_bytes=baseline_rss,
        final_rss_bytes=final_rss,
        batches=(batch,),
    )


def run_sustained_workload(
    workload_name: str,
    operation: Callable[[], object],
    workers: int,
    batches: int,
    recovery_seconds: float = 0.5,
    interval_seconds: float = 0.001,
    *,
    barrier_timeout_seconds: float = 10.0,
    estimated_memory_per_worker_mib: float = 65.0,
    minimum_available_memory_mib: float = 512.0,
) -> ConcurrentBenchmarkResult:
    """Execute measured batches on one persistent executor.

    Batch durations exclude recovery intervals, so
    ``total_batch_duration_ms`` is not the experiment's wall-clock duration.
    Available-memory checks are advisory and cannot guarantee protection
    against out-of-memory conditions or container-specific limits.
    """

    _validate_concurrent_configuration(
        operation,
        workers,
        interval_seconds,
        barrier_timeout_seconds,
        estimated_memory_per_worker_mib,
        minimum_available_memory_mib,
    )

    if type(batches) is not int:
        raise TypeError("Batch count must be an integer.")

    if batches <= 0:
        raise ValueError("Batch count must be greater than zero.")

    _validate_concurrent_number(
        recovery_seconds,
        "Recovery duration",
        allow_zero=True,
    )

    _check_concurrent_memory_safety(
        workers,
        estimated_memory_per_worker_mib,
        minimum_available_memory_mib,
    )

    process = psutil.Process(os.getpid())
    experiment_baseline = process.memory_info().rss
    batch_measurements: list[ConcurrentBatchMeasurement] = []
    executor = ThreadPoolExecutor(max_workers=workers)
    execution_error: BaseException | None = None

    try:
        for batch_number in range(1, batches + 1):
            _check_concurrent_memory_safety(
                workers,
                estimated_memory_per_worker_mib,
                minimum_available_memory_mib,
            )

            batch_baseline = process.memory_info().rss
            monitor = MemoryMonitor(
                interval_seconds=interval_seconds,
            )
            execution_error = None

            try:
                barrier = threading.Barrier(
                    workers,
                    timeout=barrier_timeout_seconds,
                )

                def synchronized_operation() -> object:
                    try:
                        barrier.wait()
                    except threading.BrokenBarrierError as exc:
                        raise RuntimeError(
                            "Concurrent workload synchronization failed: "
                            "barrier was broken or timed out."
                        ) from exc

                    return operation()

                monitor.start()
                started_at_ns = time.perf_counter_ns()
                futures = []

                try:
                    for _ in range(workers):
                        futures.append(
                            executor.submit(synchronized_operation)
                        )
                except BaseException as submission_error:
                    _abort_concurrent_barrier(
                        barrier,
                        submission_error,
                    )

                    for future in futures:
                        try:
                            future.result()
                        except BaseException as worker_error:
                            submission_error.add_note(
                                "A submitted worker also failed while the "
                                f"barrier was aborted: {worker_error!r}"
                            )

                    raise

                try:
                    worker_errors: list[Exception] = []

                    for future in futures:
                        try:
                            future.result()
                        except Exception as exc:
                            worker_errors.append(exc)

                    if worker_errors:
                        first_error = worker_errors[0]
                        for worker_error in worker_errors[1:]:
                            first_error.add_note(
                                "Another concurrent worker also failed: "
                                f"{worker_error!r}"
                            )
                        raise first_error
                except BaseException as batch_error:
                    _abort_concurrent_barrier(
                        barrier,
                        batch_error,
                    )
                    raise

                finished_at_ns = time.perf_counter_ns()
            except BaseException as exc:
                execution_error = exc
                raise
            finally:
                try:
                    monitor.stop()
                except BaseException as cleanup_error:
                    if execution_error is None:
                        raise

                    execution_error.add_note(
                        "Memory monitor cleanup also failed: "
                        f"{cleanup_error!r}"
                    )

            batch_final_rss = process.memory_info().rss
            batch_measurements.append(
                ConcurrentBatchMeasurement(
                    batch_number=batch_number,
                    completed_operations=workers,
                    started_at_ns=started_at_ns,
                    finished_at_ns=finished_at_ns,
                    baseline_rss_bytes=batch_baseline,
                    final_rss_bytes=batch_final_rss,
                    samples=monitor.samples,
                )
            )

            if batch_number < batches and recovery_seconds > 0:
                time.sleep(recovery_seconds)
    except BaseException as exc:
        execution_error = exc
        raise
    finally:
        try:
            executor.shutdown(wait=True)
        except BaseException as cleanup_error:
            if execution_error is None:
                raise

            execution_error.add_note(
                "Thread pool cleanup also failed: "
                f"{cleanup_error!r}"
            )

    experiment_final = process.memory_info().rss
    return ConcurrentBenchmarkResult(
        workload_name=workload_name,
        workers=workers,
        baseline_rss_bytes=experiment_baseline,
        final_rss_bytes=experiment_final,
        batches=tuple(batch_measurements),
    )


# ================================================================
# LAYER 3: STATISTICAL ANALYSIS
# ================================================================


@dataclass(frozen=True, slots=True)
class MeasurementStatistics:
    """Represent descriptive statistics for measurements."""

    count: int
    minimum: float
    maximum: float
    mean: float
    median: float
    standard_deviation: float


@dataclass(frozen=True, slots=True)
class SequentialBenchmarkAnalysis:
    """Represent analyzed sequential benchmark results."""

    duration_statistics: MeasurementStatistics

    sampling_statistics: MeasurementStatistics | None

    post_operation_rss_statistics: MeasurementStatistics

    post_operation_growth_mib: float


@dataclass(frozen=True, slots=True)
class DurationPercentiles:
    """Batch duration percentiles in milliseconds using linear interpolation.

    The sorted-sample position is (n - 1) × p, with p in [0, 1].
    """

    p50: float
    p95: float
    p99: float


@dataclass(frozen=True, slots=True)
class MemoryPredictionAnalysis:
    """Compare measured batch RSS increases with a theoretical estimate.

    Memory quantities and prediction errors are in MiB. Percentage error
    compares the mean observed batch increase with the theoretical batch
    estimate. The model assumes overlapping memory-intensive operations;
    configured worker count does not prove simultaneous allocation.
    """

    expected_memory_per_worker_mib: float
    expected_batch_memory_mib: float
    mean_observed_batch_memory_mib: float
    mean_observed_memory_per_worker_mib: float
    signed_prediction_error_mib: float
    absolute_prediction_error_mib: float
    percentage_prediction_error: float


@dataclass(frozen=True, slots=True)
class MemoryGrowthAnalysis:
    """Represent batch baseline and final RSS changes in MiB.

    The direction of a measured change alone does not establish a leak or
    prove healthy memory management.
    """

    first_batch_baseline_mib: float
    last_batch_baseline_mib: float
    baseline_growth_mib: float
    first_batch_final_mib: float
    last_batch_final_mib: float
    final_rss_growth_mib: float
    experiment_residual_mib: float


@dataclass(frozen=True, slots=True)
class ConcurrentBenchmarkAnalysis:
    """Summarize concurrent measurements with explicit units.

    RSS statistics, memory prediction, and memory growth use MiB. Duration
    and sampling interval statistics use milliseconds. Throughput uses
    operations per second. Duration percentiles describe batches, not
    individual requests. Active-batch throughput excludes recovery intervals
    and is not full experiment throughput. Sampling intervals are measured
    between adjacent samples within each batch, not across recovery periods.
    """

    batch_count: int
    total_operations: int

    baseline_rss_statistics: MeasurementStatistics
    peak_rss_statistics: MeasurementStatistics
    final_rss_statistics: MeasurementStatistics
    incremental_rss_statistics: MeasurementStatistics
    residual_rss_statistics: MeasurementStatistics

    duration_statistics: MeasurementStatistics
    duration_percentiles: DurationPercentiles

    throughput_statistics: MeasurementStatistics
    active_batch_throughput: float

    sampling_statistics: MeasurementStatistics | None
    total_memory_samples: int

    memory_prediction: MemoryPredictionAnalysis
    memory_growth: MemoryGrowthAnalysis


@dataclass(frozen=True, slots=True)
class MemoryCapacityEstimate:
    """Model forward workload capacity for a memory limit.

    Attributes:
        container_memory_mib: Total container memory, in MiB.
        baseline_memory_mib: Application baseline memory, in MiB.
        reserve_fraction: Unitless fraction of container memory reserved.
        reserved_memory_mib: Reserved memory, in MiB.
        memory_per_operation_mib: Modeled memory per operation, in MiB.
        available_workload_memory_mib: Budget available for operations, in MiB.
        maximum_concurrent_operations: Maximum whole operations in that budget.
        allocated_workload_memory_mib: Memory allocated to those operations, in MiB.
        remaining_workload_memory_mib: Unallocated workload budget, in MiB.
        total_modeled_memory_mib: Baseline, reserve, and allocation total, in MiB.
        baseline_and_reserve_fit: Whether baseline plus reserve fits the limit.
    """

    container_memory_mib: float
    baseline_memory_mib: float
    reserve_fraction: float
    reserved_memory_mib: float
    memory_per_operation_mib: float
    available_workload_memory_mib: float
    maximum_concurrent_operations: int
    allocated_workload_memory_mib: float
    remaining_workload_memory_mib: float
    total_modeled_memory_mib: float
    baseline_and_reserve_fit: bool


@dataclass(frozen=True, slots=True)
class MemoryRequirementEstimate:
    """Model the container memory needed for requested concurrency.

    Attributes:
        desired_concurrent_operations: Requested whole-operation concurrency.
        baseline_memory_mib: Application baseline memory, in MiB.
        memory_per_operation_mib: Modeled memory per operation, in MiB.
        reserve_fraction: Unitless fraction of container memory reserved.
        workload_memory_mib: Memory for requested operations, in MiB.
        minimum_unrounded_memory_mib: Mathematical minimum, in MiB.
        required_container_memory_mib: Minimum rounded-up whole MiB requirement.
        reserved_memory_mib: Reserve calculated from rounded container memory, in MiB.
        remaining_workload_memory_mib: Memory left after baseline, reserve, and
            requested operations, in MiB.

    If both baseline and desired concurrency are zero, the modeled requirement
    and all memory totals are zero.
    """

    desired_concurrent_operations: int
    baseline_memory_mib: float
    memory_per_operation_mib: float
    reserve_fraction: float
    workload_memory_mib: float
    minimum_unrounded_memory_mib: float
    required_container_memory_mib: int
    reserved_memory_mib: float
    remaining_workload_memory_mib: float


def calculate_measurement_statistics(
    values: list[float],
) -> MeasurementStatistics:
    """Calculate descriptive statistics for measurements."""

    if not values:
        raise ValueError(
            "At least one measurement is required"
        )

    return MeasurementStatistics(
        count=len(values),
        minimum=min(values),
        maximum=max(values),
        mean=statistics.mean(values),
        median=statistics.median(values),
        standard_deviation=statistics.pstdev(values),
    )


def analyze_sequential_result(
    result: SequentialBenchmarkResult,
) -> SequentialBenchmarkAnalysis:
    """Analyze sequential workload measurements."""

    if not result.operations:
        raise ValueError(
            "At least one completed operation is required"
        )

    durations = [
        operation.duration_ms
        for operation in result.operations
    ]

    sampling_intervals = [
        (
            current.timestamp_ns
            - previous.timestamp_ns
        ) / NANOSECONDS_PER_MILLISECOND

        for previous, current in zip(
            result.samples,
            result.samples[1:],
        )
    ]

    post_operation_rss = [
        operation.rss_after_bytes / BYTES_PER_MIB
        for operation in result.operations
    ]

    growth_mib = (
        post_operation_rss[-1]
        - post_operation_rss[0]
    )

    return SequentialBenchmarkAnalysis(
        duration_statistics=(
            calculate_measurement_statistics(
                durations
            )
        ),

        sampling_statistics=(
            calculate_measurement_statistics(
                sampling_intervals
            )
            if sampling_intervals
            else None
        ),

        post_operation_rss_statistics=(
            calculate_measurement_statistics(
                post_operation_rss
            )
        ),

        post_operation_growth_mib=growth_mib,
    )


def _validate_analysis_count(
    value: object,
    name: str,
    *,
    allow_zero: bool,
) -> None:
    if type(value) is not int:
        raise TypeError(f"{name} must be an integer.")

    if value < 0 or (not allow_zero and value == 0):
        qualifier = "nonnegative" if allow_zero else "greater than zero"
        raise ValueError(f"{name} must be {qualifier}.")


def _calculate_linear_percentile(
    values: list[float],
    percentile: float,
) -> float:
    """Return a percentile interpolated at position (n - 1) × p."""

    sorted_values = sorted(values)
    position = (len(sorted_values) - 1) * percentile
    lower_index = math.floor(position)
    upper_index = math.ceil(position)

    if lower_index == upper_index:
        return sorted_values[lower_index]

    weight = position - lower_index
    return (
        sorted_values[lower_index] * (1 - weight)
        + sorted_values[upper_index] * weight
    )


def analyze_concurrent_result(
    result: ConcurrentBenchmarkResult,
    *,
    expected_memory_per_worker_mib: float = 64.0,
) -> ConcurrentBenchmarkAnalysis:
    """Analyze concurrent batch measurements without executing operations.

    Memory statistics and growth use MiB, duration and sampling intervals
    use milliseconds, and throughput uses operations per second. Duration
    percentiles describe batch durations, not request latency. Aggregate
    active-batch throughput excludes recovery intervals and is not full
    experiment throughput. Sampling intervals are observed deltas, not the
    configured sampling interval.
    """

    if not isinstance(result, ConcurrentBenchmarkResult):
        raise TypeError(
            "Result must be a ConcurrentBenchmarkResult."
        )

    if not result.batches:
        raise ValueError(
            "At least one completed batch is required."
        )

    _validate_analysis_count(
        result.workers,
        "Worker count",
        allow_zero=False,
    )
    _validate_concurrent_number(
        expected_memory_per_worker_mib,
        "Expected memory per worker",
    )

    durations: list[float] = []
    sampling_intervals: list[float] = []
    total_memory_samples = 0

    for batch_number, batch in enumerate(result.batches, start=1):
        _validate_analysis_count(
            batch.completed_operations,
            f"Completed operations in batch {batch_number}",
            allow_zero=True,
        )

        try:
            duration_ms = batch.duration_ms
        except (OverflowError, TypeError) as exc:
            raise TypeError(
                f"Duration for batch {batch_number} must be numeric."
            ) from exc

        if not math.isfinite(duration_ms) or duration_ms < 0:
            raise ValueError(
                f"Duration for batch {batch_number} must be finite "
                "and nonnegative."
            )

        durations.append(duration_ms)
        total_memory_samples += len(batch.samples)

        previous_timestamp: int | None = None
        for sample in batch.samples:
            timestamp = sample.timestamp_ns
            if type(timestamp) is not int:
                raise TypeError(
                    "Memory sample timestamps must be integers."
                )

            if (
                previous_timestamp is not None
                and timestamp < previous_timestamp
            ):
                raise ValueError(
                    f"Memory sample timestamps in batch {batch_number} "
                    "must be nondecreasing."
                )

            if previous_timestamp is not None:
                sampling_intervals.append(
                    (
                        timestamp - previous_timestamp
                    ) / NANOSECONDS_PER_MILLISECOND
                )
            previous_timestamp = timestamp

    mib = BYTES_PER_MIB
    baseline_rss = [
        batch.baseline_rss_bytes / mib
        for batch in result.batches
    ]
    peak_rss = [
        batch.peak_rss_bytes / mib
        for batch in result.batches
    ]
    final_rss = [
        batch.final_rss_bytes / mib
        for batch in result.batches
    ]
    incremental_rss = [
        batch.incremental_rss_bytes / mib
        for batch in result.batches
    ]
    residual_rss = [
        batch.residual_rss_bytes / mib
        for batch in result.batches
    ]
    batch_throughput = [
        batch.throughput_per_second
        for batch in result.batches
    ]

    mean_observed_batch_memory = statistics.mean(
        incremental_rss
    )
    try:
        expected_batch_memory = (
            result.workers * expected_memory_per_worker_mib
        )
    except OverflowError as exc:
        raise ValueError(
            "Expected batch memory must be finite."
        ) from exc

    if not math.isfinite(expected_batch_memory):
        raise ValueError(
            "Expected batch memory must be finite."
        )
    signed_prediction_error = (
        mean_observed_batch_memory
        - expected_batch_memory
    )

    first_batch = result.batches[0]
    last_batch = result.batches[-1]
    first_batch_baseline = first_batch.baseline_rss_bytes / mib
    last_batch_baseline = last_batch.baseline_rss_bytes / mib
    first_batch_final = first_batch.final_rss_bytes / mib
    last_batch_final = last_batch.final_rss_bytes / mib
    total_batch_duration_seconds = sum(durations) / 1000

    return ConcurrentBenchmarkAnalysis(
        batch_count=len(result.batches),
        total_operations=sum(
            batch.completed_operations
            for batch in result.batches
        ),
        baseline_rss_statistics=calculate_measurement_statistics(
            baseline_rss
        ),
        peak_rss_statistics=calculate_measurement_statistics(
            peak_rss
        ),
        final_rss_statistics=calculate_measurement_statistics(
            final_rss
        ),
        incremental_rss_statistics=calculate_measurement_statistics(
            incremental_rss
        ),
        residual_rss_statistics=calculate_measurement_statistics(
            residual_rss
        ),
        duration_statistics=calculate_measurement_statistics(
            durations
        ),
        duration_percentiles=DurationPercentiles(
            p50=_calculate_linear_percentile(durations, 0.50),
            p95=_calculate_linear_percentile(durations, 0.95),
            p99=_calculate_linear_percentile(durations, 0.99),
        ),
        throughput_statistics=calculate_measurement_statistics(
            batch_throughput
        ),
        active_batch_throughput=(
            sum(
                batch.completed_operations
                for batch in result.batches
            )
            / total_batch_duration_seconds
            if total_batch_duration_seconds > 0
            else 0.0
        ),
        sampling_statistics=(
            calculate_measurement_statistics(sampling_intervals)
            if sampling_intervals
            else None
        ),
        total_memory_samples=total_memory_samples,
        memory_prediction=MemoryPredictionAnalysis(
            expected_memory_per_worker_mib=(
                expected_memory_per_worker_mib
            ),
            expected_batch_memory_mib=expected_batch_memory,
            mean_observed_batch_memory_mib=(
                mean_observed_batch_memory
            ),
            mean_observed_memory_per_worker_mib=(
                mean_observed_batch_memory / result.workers
            ),
            signed_prediction_error_mib=signed_prediction_error,
            absolute_prediction_error_mib=abs(
                signed_prediction_error
            ),
            percentage_prediction_error=(
                abs(signed_prediction_error)
                / expected_batch_memory
                * 100
            ),
        ),
        memory_growth=MemoryGrowthAnalysis(
            first_batch_baseline_mib=first_batch_baseline,
            last_batch_baseline_mib=last_batch_baseline,
            baseline_growth_mib=(
                last_batch_baseline - first_batch_baseline
            ),
            first_batch_final_mib=first_batch_final,
            last_batch_final_mib=last_batch_final,
            final_rss_growth_mib=(
                last_batch_final - first_batch_final
            ),
            experiment_residual_mib=(
                result.residual_rss_bytes / mib
            ),
        ),
    )


def _validate_capacity_parameters(
    baseline_memory_mib: float,
    memory_per_operation_mib: float,
    reserve_fraction: float,
) -> None:
    _validate_concurrent_number(
        baseline_memory_mib,
        "Baseline memory",
        allow_zero=True,
    )
    _validate_concurrent_number(
        memory_per_operation_mib,
        "Memory per operation",
    )
    _validate_concurrent_number(
        reserve_fraction,
        "Reserve fraction",
        allow_zero=True,
    )

    if reserve_fraction >= 1:
        raise ValueError(
            "Reserve fraction must be less than one."
        )


def _fraction_to_finite_float(
    value: Fraction,
    name: str,
) -> float:
    try:
        converted = float(value)
    except OverflowError as exc:
        raise ValueError(
            f"{name} cannot be represented as a finite float."
        ) from exc

    if (
        not math.isfinite(converted)
        or (value != 0 and converted == 0)
    ):
        raise ValueError(
            f"{name} cannot be represented as a finite float."
        )

    return converted


def _capacity_fraction(value: int | float) -> Fraction:
    """Preserve the supplied decimal representation for exact boundary math."""

    return Fraction(str(value))


def calculate_memory_capacity(
    container_memory_mib: float,
    baseline_memory_mib: float,
    *,
    memory_per_operation_mib: float = 65.0,
    reserve_fraction: float = 0.25,
) -> MemoryCapacityEstimate:
    """Estimate memory-limited whole-operation capacity.

    Inputs and returned memory amounts are in MiB. The reserve fraction is
    unitless. Calculations use exact rational forms of the supplied decimal
    representations when determining whole-operation boundaries.
    """

    _validate_concurrent_number(
        container_memory_mib,
        "Container memory",
    )
    _validate_capacity_parameters(
        baseline_memory_mib,
        memory_per_operation_mib,
        reserve_fraction,
    )

    container = _capacity_fraction(container_memory_mib)
    baseline = _capacity_fraction(baseline_memory_mib)
    per_operation = _capacity_fraction(memory_per_operation_mib)
    reserve_rate = _capacity_fraction(reserve_fraction)

    reserved = container * reserve_rate
    raw_workload_budget = container - baseline - reserved
    baseline_and_reserve_fit = raw_workload_budget >= 0
    available = max(Fraction(0), raw_workload_budget)
    maximum_operations = available // per_operation
    allocated = maximum_operations * per_operation
    remaining = available - allocated
    total_modeled = baseline + reserved + allocated

    return MemoryCapacityEstimate(
        container_memory_mib=_fraction_to_finite_float(
            container,
            "Container memory",
        ),
        baseline_memory_mib=_fraction_to_finite_float(
            baseline,
            "Baseline memory",
        ),
        reserve_fraction=_fraction_to_finite_float(
            reserve_rate,
            "Reserve fraction",
        ),
        reserved_memory_mib=_fraction_to_finite_float(
            reserved,
            "Reserved memory",
        ),
        memory_per_operation_mib=_fraction_to_finite_float(
            per_operation,
            "Memory per operation",
        ),
        available_workload_memory_mib=_fraction_to_finite_float(
            available,
            "Available workload memory",
        ),
        maximum_concurrent_operations=maximum_operations,
        allocated_workload_memory_mib=_fraction_to_finite_float(
            allocated,
            "Allocated workload memory",
        ),
        remaining_workload_memory_mib=_fraction_to_finite_float(
            remaining,
            "Remaining workload memory",
        ),
        total_modeled_memory_mib=_fraction_to_finite_float(
            total_modeled,
            "Total modeled memory",
        ),
        baseline_and_reserve_fit=baseline_and_reserve_fit,
    )


def estimate_required_memory(
    desired_concurrent_operations: int,
    baseline_memory_mib: float,
    *,
    memory_per_operation_mib: float = 65.0,
    reserve_fraction: float = 0.25,
) -> MemoryRequirementEstimate:
    """Estimate a rounded-up container memory requirement.

    Memory quantities are in MiB and the reserve fraction is unitless. The
    returned requirement is a modeled minimum, not a guaranteed ECS task size.
    """

    _validate_analysis_count(
        desired_concurrent_operations,
        "Desired concurrent operations",
        allow_zero=True,
    )
    _validate_capacity_parameters(
        baseline_memory_mib,
        memory_per_operation_mib,
        reserve_fraction,
    )

    baseline = _capacity_fraction(baseline_memory_mib)
    per_operation = _capacity_fraction(memory_per_operation_mib)
    reserve_rate = _capacity_fraction(reserve_fraction)
    workload_memory = (
        desired_concurrent_operations * per_operation
    )
    minimum_memory = (
        (baseline + workload_memory)
        / (1 - reserve_rate)
    )
    required_container_memory = math.ceil(minimum_memory)
    reserved_memory = (
        required_container_memory * reserve_rate
    )
    remaining_workload_memory = (
        required_container_memory
        - baseline
        - reserved_memory
        - workload_memory
    )

    if remaining_workload_memory < 0:
        raise ArithmeticError(
            "Rounded container memory is insufficient for the requested "
            "concurrency."
        )

    return MemoryRequirementEstimate(
        desired_concurrent_operations=desired_concurrent_operations,
        baseline_memory_mib=_fraction_to_finite_float(
            baseline,
            "Baseline memory",
        ),
        memory_per_operation_mib=_fraction_to_finite_float(
            per_operation,
            "Memory per operation",
        ),
        reserve_fraction=_fraction_to_finite_float(
            reserve_rate,
            "Reserve fraction",
        ),
        workload_memory_mib=_fraction_to_finite_float(
            workload_memory,
            "Workload memory",
        ),
        minimum_unrounded_memory_mib=_fraction_to_finite_float(
            minimum_memory,
            "Minimum unrounded memory",
        ),
        required_container_memory_mib=required_container_memory,
        reserved_memory_mib=_fraction_to_finite_float(
            reserved_memory,
            "Reserved memory",
        ),
        remaining_workload_memory_mib=_fraction_to_finite_float(
            remaining_workload_memory,
            "Remaining workload memory",
        ),
    )


# ================================================================
# LAYER 4: BENCHMARK REPORTING
# ================================================================


def _format_report_number(
    value: float,
    precision: int,
) -> str:
    formatted = f"{value:.{precision}f}"
    if formatted.startswith("-") and float(formatted) == 0:
        return formatted[1:]
    return formatted


def format_sequential_report(
    result: SequentialBenchmarkResult,
    analysis: SequentialBenchmarkAnalysis,
) -> str:
    """Return the sequential memory benchmark report."""

    durations = analysis.duration_statistics
    sampling = analysis.sampling_statistics
    memory = analysis.post_operation_rss_statistics
    incremental_rss_mib = (
        result.incremental_rss_bytes / BYTES_PER_MIB
    )
    lines = [
        "=" * 65,
        "SEQUENTIAL MEMORY BENCHMARK",
        "=" * 65,
        f"Workload:           {result.workload_name}",
        f"Iterations:         {result.iterations}",
        f"Samples collected:  {len(result.samples)}",
    ]

    # ------------------------------------------------------------
    # Memory consumption
    # ------------------------------------------------------------

    lines.extend([
        "",
        "MEMORY CONSUMPTION",
        "-" * 65,
        (
            f"Baseline RSS:       "
            f"{_format_report_number(result.baseline_rss_bytes / BYTES_PER_MIB, 2)} MiB"
        ),
        (
            f"Peak recorded RSS:  "
            f"{_format_report_number(result.peak_rss_bytes / BYTES_PER_MIB, 2)} MiB"
        ),
        (
            f"Incremental RSS:    "
            f"{_format_report_number(incremental_rss_mib, 2)} MiB"
        ),
        (
            f"Final RSS:          "
            f"{_format_report_number(result.final_rss_bytes / BYTES_PER_MIB, 2)} MiB"
        ),
        (
            f"Residual RSS:       "
            f"{_format_report_number(result.residual_rss_bytes / BYTES_PER_MIB, 2)} MiB"
        ),
    ])

    # ------------------------------------------------------------
    # Operation duration
    # ------------------------------------------------------------

    lines.extend([
        "",
        "OPERATION DURATION",
        "-" * 65,
        f"Minimum:            {_format_report_number(durations.minimum, 3)} ms",
        f"Maximum:            {_format_report_number(durations.maximum, 3)} ms",
        f"Mean:               {_format_report_number(durations.mean, 3)} ms",
        f"Median:             {_format_report_number(durations.median, 3)} ms",
        (
            f"Standard deviation: "
            f"{_format_report_number(durations.standard_deviation, 3)} ms"
        ),
    ])

    # ------------------------------------------------------------
    # Post-operation memory
    # ------------------------------------------------------------

    lines.extend([
        "",
        "POST-OPERATION MEMORY",
        "-" * 65,
        f"Minimum RSS:        {_format_report_number(memory.minimum, 3)} MiB",
        f"Maximum RSS:        {_format_report_number(memory.maximum, 3)} MiB",
        f"Average RSS:        {_format_report_number(memory.mean, 3)} MiB",
        f"Median RSS:         {_format_report_number(memory.median, 3)} MiB",
        (
            f"Standard deviation: "
            f"{_format_report_number(memory.standard_deviation, 3)} MiB"
        ),
        (
            f"Memory growth:      "
            f"{_format_report_number(analysis.post_operation_growth_mib, 3)} MiB"
        ),
    ])

    # ------------------------------------------------------------
    # Sampling performance
    # ------------------------------------------------------------

    lines.extend([
        "",
        "SAMPLING PERFORMANCE",
        "-" * 65,
    ])

    if sampling is not None:
        lines.extend([
            f"Intervals measured: {sampling.count}",
            f"Minimum interval:   {_format_report_number(sampling.minimum, 3)} ms",
            f"Maximum interval:   {_format_report_number(sampling.maximum, 3)} ms",
            f"Average interval:   {_format_report_number(sampling.mean, 3)} ms",
            f"Median interval:    {_format_report_number(sampling.median, 3)} ms",
            (
                f"Standard deviation: "
                f"{_format_report_number(sampling.standard_deviation, 3)} ms"
            ),
        ])
    else:
        lines.append(
            "Insufficient samples for interval analysis"
        )

    lines.append("=" * 65)
    return "\n".join(lines)


def print_sequential_report(
    result: SequentialBenchmarkResult,
    analysis: SequentialBenchmarkAnalysis,
) -> None:
    """Print sequential memory benchmark results."""

    print(format_sequential_report(result, analysis))


def _append_report_statistics(
    lines: list[str],
    label: str,
    values: MeasurementStatistics,
    unit: str,
) -> None:
    lines.append(f"  {label}:")
    lines.append(f"    {'Count':<21}: {values.count}")
    for statistic, value in (
        ("Minimum", values.minimum),
        ("Maximum", values.maximum),
        ("Mean", values.mean),
        ("Median", values.median),
        ("Standard deviation", values.standard_deviation),
    ):
        lines.append(
            f"    {statistic:<21}: "
            f"{_format_report_number(value, 2)} {unit}"
        )


def _append_report_line(
    lines: list[str],
    label: str,
    value: str,
) -> None:
    lines.append(f"  {label:<42}: {value}")


def _validate_concurrent_report_inputs(
    result: ConcurrentBenchmarkResult,
    analysis: ConcurrentBenchmarkAnalysis,
) -> None:
    if not isinstance(result, ConcurrentBenchmarkResult):
        raise TypeError(
            "Result must be a ConcurrentBenchmarkResult."
        )
    if not isinstance(analysis, ConcurrentBenchmarkAnalysis):
        raise TypeError(
            "Analysis must be a ConcurrentBenchmarkAnalysis."
        )
    if result.batch_count != analysis.batch_count:
        raise ValueError(
            "Result and analysis batch counts do not match."
        )
    if result.total_operations != analysis.total_operations:
        raise ValueError(
            "Result and analysis operation counts do not match."
        )


def format_concurrent_report(
    result: ConcurrentBenchmarkResult,
    analysis: ConcurrentBenchmarkAnalysis,
    *,
    include_batch_details: bool = False,
) -> str:
    """Return a deterministic concurrent benchmark report.

    Matching batch and operation counts are checked, but do not prove that
    the supplied analysis was calculated from this exact result.
    """
    _validate_concurrent_report_inputs(result, analysis)

    mib = BYTES_PER_MIB
    lines = [
        "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT",
        "=" * 68,
        "",
        "A. REPORT IDENTIFICATION",
    ]
    _append_report_line(lines, "Workload", result.workload_name)
    _append_report_line(lines, "Workers", str(result.workers))
    _append_report_line(lines, "Completed batches", str(result.batch_count))
    _append_report_line(lines, "Completed operations", str(result.total_operations))

    lines.extend(["", "B. RSS MEMORY SUMMARY (MiB)"])
    for label, value in (
        ("Baseline RSS", result.baseline_rss_bytes / mib),
        ("Maximum observed RSS", result.peak_rss_bytes / mib),
        ("Final RSS", result.final_rss_bytes / mib),
        ("Peak incremental RSS", result.incremental_rss_bytes / mib),
        ("Experiment residual RSS", result.residual_rss_bytes / mib),
    ):
        _append_report_line(
            lines,
            label,
            f"{_format_report_number(value, 2)} MiB",
        )

    lines.extend(["", "C. BATCH RSS STATISTICS (MiB)"])
    for label, values in (
        ("Baseline RSS", analysis.baseline_rss_statistics),
        ("Peak RSS", analysis.peak_rss_statistics),
        ("Final RSS", analysis.final_rss_statistics),
        ("Incremental RSS", analysis.incremental_rss_statistics),
        ("Residual RSS", analysis.residual_rss_statistics),
    ):
        _append_report_statistics(lines, label, values, "MiB")

    lines.extend(["", "D. BATCH DURATION (ms)"])
    _append_report_statistics(
        lines,
        "Duration statistics",
        analysis.duration_statistics,
        "ms",
    )
    for label, value in (
        ("P50", analysis.duration_percentiles.p50),
        ("P95", analysis.duration_percentiles.p95),
        ("P99", analysis.duration_percentiles.p99),
    ):
        _append_report_line(
            lines,
            label,
            f"{_format_report_number(value, 2)} ms",
        )
    _append_report_line(
        lines,
        "Total active batch duration",
        f"{_format_report_number(result.total_batch_duration_ms, 2)} ms",
    )

    lines.extend(["", "E. THROUGHPUT (operations/second)"])
    _append_report_statistics(
        lines,
        "Per-batch throughput",
        analysis.throughput_statistics,
        "ops/s",
    )
    _append_report_line(
        lines,
        "Aggregate active-batch throughput",
        f"{_format_report_number(analysis.active_batch_throughput, 2)} ops/s",
    )

    prediction = analysis.memory_prediction
    lines.extend(["", "F. MEMORY PREDICTION (MiB)"])
    for label, value in (
        ("Expected memory per worker", prediction.expected_memory_per_worker_mib),
        ("Expected batch memory", prediction.expected_batch_memory_mib),
        ("Mean observed batch memory", prediction.mean_observed_batch_memory_mib),
        (
            "Mean observed memory per worker",
            prediction.mean_observed_memory_per_worker_mib,
        ),
        ("Signed prediction error", prediction.signed_prediction_error_mib),
        ("Absolute prediction error", prediction.absolute_prediction_error_mib),
    ):
        _append_report_line(
            lines,
            label,
            f"{_format_report_number(value, 2)} MiB",
        )
    _append_report_line(
        lines,
        "Percentage prediction error",
        f"{_format_report_number(prediction.percentage_prediction_error, 4)}%",
    )

    growth = analysis.memory_growth
    lines.extend(["", "G. MEMORY GROWTH (MiB)"])
    for label, value in (
        ("First batch baseline RSS", growth.first_batch_baseline_mib),
        ("Last batch baseline RSS", growth.last_batch_baseline_mib),
        ("Baseline RSS growth", growth.baseline_growth_mib),
        ("First batch final RSS", growth.first_batch_final_mib),
        ("Last batch final RSS", growth.last_batch_final_mib),
        ("Final RSS growth", growth.final_rss_growth_mib),
        ("Experiment residual RSS", growth.experiment_residual_mib),
    ):
        _append_report_line(
            lines,
            label,
            f"{_format_report_number(value, 2)} MiB",
        )

    lines.extend(["", "H. MEMORY SAMPLING QUALITY"])
    _append_report_line(
        lines,
        "Total memory samples",
        str(analysis.total_memory_samples),
    )
    sampling = analysis.sampling_statistics
    _append_report_line(
        lines,
        "Measured adjacent-sample intervals",
        str(sampling.count if sampling is not None else 0),
    )
    if sampling is None:
        _append_report_line(
            lines,
            "Interval statistics",
            "Unavailable: insufficient adjacent samples.",
        )
    else:
        _append_report_statistics(
            lines,
            "Adjacent-sample interval statistics",
            sampling,
            "ms",
        )

    if include_batch_details:
        lines.extend(
            [
                "",
                "I. BATCH DETAILS (one row per batch)",
                (
                    "Batch | Operations | Baseline MiB | Peak MiB | "
                    "Incremental MiB | Final MiB | Residual MiB | "
                    "Duration ms | Throughput ops/s | Samples"
                ),
            ]
        )
        for batch in result.batches:
            lines.append(
                f"{batch.batch_number:5d} | "
                f"{batch.completed_operations:10d} | "
                f"{_format_report_number(batch.baseline_rss_bytes / mib, 2):>12} | "
                f"{_format_report_number(batch.peak_rss_bytes / mib, 2):>8} | "
                f"{_format_report_number(batch.incremental_rss_bytes / mib, 2):>15} | "
                f"{_format_report_number(batch.final_rss_bytes / mib, 2):>9} | "
                f"{_format_report_number(batch.residual_rss_bytes / mib, 2):>11} | "
                f"{_format_report_number(batch.duration_ms, 2):>11} | "
                f"{_format_report_number(batch.throughput_per_second, 2):>16} | "
                f"{len(batch.samples):7d}"
            )

    limitation_section = (
        "J. INTERPRETATION LIMITATIONS"
        if include_batch_details
        else "I. INTERPRETATION LIMITATIONS"
    )
    lines.extend(
        [
            "",
            limitation_section,
            "  Process RSS is process-wide and may include unrelated activity.",
            "  Sampled peak RSS can miss brief peaks between samples.",
            "  Batch durations are not individual request latencies.",
            "  Active-batch throughput excludes recovery intervals and is not",
            "  end-to-end HTTP throughput.",
            "  Short experiments cannot establish the absence of memory leaks.",
            "  Results depend on workload and runtime environment.",
            "  Small batch counts limit the reliability of percentiles.",
            "  Matching counts do not prove result-analysis provenance.",
            "",
            "REPRODUCIBILITY METADATA",
            (
                "  Result models contain measured observations. Execution "
                "configuration and environment metadata are supplied "
                "separately when available."
            ),
        ]
    )
    return "\n".join(lines)


def print_concurrent_report(
    result: ConcurrentBenchmarkResult,
    analysis: ConcurrentBenchmarkAnalysis,
    *,
    include_batch_details: bool = False,
) -> None:
    """Print a concurrent report using its string formatter."""
    print(
        format_concurrent_report(
            result,
            analysis,
            include_batch_details=include_batch_details,
        )
    )


def format_memory_capacity_report(
    estimate: MemoryCapacityEstimate,
) -> str:
    """Return a deterministic report for forward memory-capacity modeling."""
    if not isinstance(estimate, MemoryCapacityEstimate):
        raise TypeError(
            "Estimate must be a MemoryCapacityEstimate."
        )

    lines = [
        "MEMORY CAPACITY ESTIMATE",
        "=" * 68,
    ]
    for label, value in (
        (
            "Container memory",
            f"{_format_report_number(estimate.container_memory_mib, 2)} MiB",
        ),
        (
            "Application baseline memory",
            f"{_format_report_number(estimate.baseline_memory_mib, 2)} MiB",
        ),
        (
            "Reserve fraction",
            f"{_format_report_number(estimate.reserve_fraction * 100, 2)}%",
        ),
        (
            "Reserved memory",
            f"{_format_report_number(estimate.reserved_memory_mib, 2)} MiB",
        ),
        (
            "Memory per operation",
            f"{_format_report_number(estimate.memory_per_operation_mib, 2)} MiB",
        ),
        (
            "Available workload memory",
            f"{_format_report_number(estimate.available_workload_memory_mib, 2)} MiB",
        ),
        ("Maximum modeled concurrency", str(estimate.maximum_concurrent_operations)),
        (
            "Allocated workload memory",
            f"{_format_report_number(estimate.allocated_workload_memory_mib, 2)} MiB",
        ),
        (
            "Remaining workload memory",
            f"{_format_report_number(estimate.remaining_workload_memory_mib, 2)} MiB",
        ),
        (
            "Total modeled memory",
            f"{_format_report_number(estimate.total_modeled_memory_mib, 2)} MiB",
        ),
        (
            "Baseline and reserve fit",
            "Yes" if estimate.baseline_and_reserve_fit else "No",
        ),
    ):
        _append_report_line(lines, label, value)

    lines.extend(
        [
            "",
            "INTERPRETATION",
            "  Modeled concurrency is not a guaranteed safe production limit.",
        ]
    )
    if not estimate.baseline_and_reserve_fit:
        lines.extend(
            [
                "  WARNING: Baseline and reserve exceed container memory; "
                "no workload capacity is available.",
            ]
        )
    return "\n".join(lines)


def print_memory_capacity_report(
    estimate: MemoryCapacityEstimate,
) -> None:
    """Print a forward capacity report using its string formatter."""
    print(format_memory_capacity_report(estimate))


def format_memory_requirement_report(
    estimate: MemoryRequirementEstimate,
) -> str:
    """Return a deterministic report for reverse memory-capacity modeling."""
    if not isinstance(estimate, MemoryRequirementEstimate):
        raise TypeError(
            "Estimate must be a MemoryRequirementEstimate."
        )

    lines = [
        "MEMORY REQUIREMENT ESTIMATE",
        "=" * 68,
    ]
    for label, value in (
        (
            "Desired concurrent operations",
            str(estimate.desired_concurrent_operations),
        ),
        (
            "Application baseline memory",
            f"{_format_report_number(estimate.baseline_memory_mib, 2)} MiB",
        ),
        (
            "Memory per operation",
            f"{_format_report_number(estimate.memory_per_operation_mib, 2)} MiB",
        ),
        (
            "Reserve fraction",
            f"{_format_report_number(estimate.reserve_fraction * 100, 2)}%",
        ),
        (
            "Workload memory",
            f"{_format_report_number(estimate.workload_memory_mib, 2)} MiB",
        ),
        (
            "Minimum unrounded memory",
            f"{_format_report_number(estimate.minimum_unrounded_memory_mib, 2)} MiB",
        ),
        (
            "Required container memory",
            f"{estimate.required_container_memory_mib} MiB "
            "(modeled minimum, rounded up to whole MiB)",
        ),
        (
            "Reserved memory",
            f"{_format_report_number(estimate.reserved_memory_mib, 2)} MiB",
        ),
        (
            "Remaining workload memory",
            f"{_format_report_number(estimate.remaining_workload_memory_mib, 2)} MiB",
        ),
    ):
        _append_report_line(lines, label, value)

    lines.extend(
        [
            "",
            "INTERPRETATION",
            "  This modeled minimum is not a guaranteed ECS task size.",
            "  Deployment sizing may require additional rounding and allocation.",
        ]
    )
    return "\n".join(lines)


def print_memory_requirement_report(
    estimate: MemoryRequirementEstimate,
) -> None:
    """Print a reverse requirement report using its string formatter."""
    print(format_memory_requirement_report(estimate))


def _positive_int(value: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Value must be an integer."
        ) from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(
            "Value must be greater than zero."
        )
    return parsed


def _nonnegative_int(value: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Value must be an integer."
        ) from exc
    if parsed < 0:
        raise argparse.ArgumentTypeError(
            "Value must be nonnegative."
        )
    return parsed


def _positive_finite_float(value: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Value must be a number."
        ) from exc
    if not math.isfinite(parsed) or parsed <= 0:
        raise argparse.ArgumentTypeError(
            "Value must be finite and greater than zero."
        )
    return parsed


def _nonnegative_finite_float(value: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Value must be a number."
        ) from exc
    if not math.isfinite(parsed) or parsed < 0:
        raise argparse.ArgumentTypeError(
            "Value must be finite and nonnegative."
        )
    return parsed


def _reserve_fraction(value: str) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError(
            "Reserve fraction must be a number."
        ) from exc
    if not math.isfinite(parsed) or parsed < 0 or parsed >= 1:
        raise argparse.ArgumentTypeError(
            "Reserve fraction must be finite and in [0, 1)."
        )
    return parsed


def _add_sequential_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument(
        "--workload",
        choices=("hashing", "verification"),
        default="hashing",
        help="Workload type. Default: hashing.",
    )
    parser.add_argument(
        "--iterations",
        type=_positive_int,
        default=10,
        help="Positive sequential operation count. Default: 10.",
    )
    parser.add_argument(
        "--interval-seconds",
        type=_positive_finite_float,
        default=0.001,
        help="Configured memory sampling interval in seconds. Default: 0.001.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional UTF-8 report destination.",
    )


def _add_concurrent_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument(
        "--workload",
        choices=("hashing", "verification"),
        default="hashing",
        help="Workload type. Default: hashing.",
    )
    parser.add_argument(
        "--workers",
        type=_positive_int,
        default=1,
        help="Positive worker count. Default: 1.",
    )
    parser.add_argument(
        "--batches",
        type=_positive_int,
        default=1,
        help="Positive batch count. Default: 1.",
    )
    parser.add_argument(
        "--recovery-seconds",
        type=_nonnegative_finite_float,
        default=0.5,
        help="Finite nonnegative recovery interval in seconds. Default: 0.5.",
    )
    parser.add_argument(
        "--interval-seconds",
        type=_positive_finite_float,
        default=0.001,
        help="Configured memory sampling interval in seconds. Default: 0.001.",
    )
    parser.add_argument(
        "--barrier-timeout-seconds",
        type=_positive_finite_float,
        default=10.0,
        help="Positive worker barrier timeout in seconds. Default: 10.",
    )
    parser.add_argument(
        "--estimated-memory-per-worker",
        type=_positive_finite_float,
        default=65.0,
        help="Advisory MiB estimate per worker. Default: 65.",
    )
    parser.add_argument(
        "--minimum-available-memory",
        type=_nonnegative_finite_float,
        default=512.0,
        help="Advisory available-memory reserve in MiB. Default: 512.",
    )
    parser.add_argument(
        "--expected-memory-per-worker",
        type=_positive_finite_float,
        default=64.0,
        help="Theoretical MiB used for analysis. Default: 64.",
    )
    parser.add_argument(
        "--batch-details",
        action="store_true",
        default=False,
        help="Include one row for every measured batch.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional UTF-8 report destination.",
    )


def _add_capacity_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument(
        "--container-memory",
        type=_positive_finite_float,
        required=True,
        help="Container memory limit in MiB.",
    )
    parser.add_argument(
        "--baseline-memory",
        type=_nonnegative_finite_float,
        required=True,
        help="Application baseline memory in MiB.",
    )
    parser.add_argument(
        "--memory-per-operation",
        type=_positive_finite_float,
        default=65.0,
        help="Modeled memory per operation in MiB. Default: 65.",
    )
    parser.add_argument(
        "--reserve-fraction",
        type=_reserve_fraction,
        default=0.25,
        help="Unitless reserve fraction in [0, 1). Default: 0.25.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional UTF-8 report destination.",
    )


def _add_requirement_arguments(
    parser: argparse.ArgumentParser,
) -> None:
    parser.add_argument(
        "--desired-operations",
        type=_nonnegative_int,
        required=True,
        help="Desired whole-operation concurrency.",
    )
    parser.add_argument(
        "--baseline-memory",
        type=_nonnegative_finite_float,
        required=True,
        help="Application baseline memory in MiB.",
    )
    parser.add_argument(
        "--memory-per-operation",
        type=_positive_finite_float,
        default=65.0,
        help="Modeled memory per operation in MiB. Default: 65.",
    )
    parser.add_argument(
        "--reserve-fraction",
        type=_reserve_fraction,
        default=0.25,
        help="Unitless reserve fraction in [0, 1). Default: 0.25.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional UTF-8 report destination.",
    )


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the password memory benchmark command-line parser."""

    parser = argparse.ArgumentParser(
        description=(
            "Password memory benchmark: sequential execution, concurrent "
            "execution, forward capacity planning, or reverse requirements."
        ),
        epilog=(
            "Examples:\n"
            "  python -m benchmarks.benchmark_password_memory sequential "
            "--iterations 10\n"
            "  python -m benchmarks.benchmark_password_memory concurrent "
            "--workers 4 --batches 10\n"
            "  python -m benchmarks.benchmark_password_memory capacity "
            "--container-memory 2048 --baseline-memory 150\n"
            "  python -m benchmarks.benchmark_password_memory requirement "
            "--desired-operations 32 --baseline-memory 150"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )

    parser.add_argument(
        "--mode",
        choices=("sequential", "concurrent", "capacity", "requirement"),
        default=None,
        help="Explicit mode alternative to subcommands.",
    )

    suppressed = argparse.SUPPRESS
    parser.add_argument("--workload", choices=("hashing", "verification"), default=suppressed)
    parser.add_argument("--iterations", type=_positive_int, default=suppressed)
    parser.add_argument("--workers", type=_positive_int, default=suppressed)
    parser.add_argument("--batches", type=_positive_int, default=suppressed)
    parser.add_argument("--recovery-seconds", type=_nonnegative_finite_float, default=suppressed)
    parser.add_argument("--interval-seconds", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--barrier-timeout-seconds", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--estimated-memory-per-worker", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--minimum-available-memory", type=_nonnegative_finite_float, default=suppressed)
    parser.add_argument("--expected-memory-per-worker", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--batch-details", action="store_true", default=suppressed)
    parser.add_argument("--container-memory", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--baseline-memory", type=_nonnegative_finite_float, default=suppressed)
    parser.add_argument("--memory-per-operation", type=_positive_finite_float, default=suppressed)
    parser.add_argument("--reserve-fraction", type=_reserve_fraction, default=suppressed)
    parser.add_argument("--desired-operations", type=_nonnegative_int, default=suppressed)
    parser.add_argument("--output", type=Path, default=suppressed)

    subparsers = parser.add_subparsers(
        dest="command",
        metavar="{sequential,concurrent,capacity,requirement}",
    )
    sequential_parser = subparsers.add_parser(
        "sequential",
        help="Run a sequential password memory benchmark.",
    )
    sequential_parser.set_defaults(mode="sequential")
    _add_sequential_arguments(sequential_parser)

    concurrent_parser = subparsers.add_parser(
        "concurrent",
        help="Run one or more concurrent password memory batches.",
    )
    concurrent_parser.set_defaults(mode="concurrent")
    _add_concurrent_arguments(concurrent_parser)

    capacity_parser = subparsers.add_parser(
        "capacity",
        help="Calculate forward memory-limited modeled concurrency.",
    )
    capacity_parser.set_defaults(mode="capacity")
    _add_capacity_arguments(capacity_parser)

    requirement_parser = subparsers.add_parser(
        "requirement",
        help="Calculate a reverse modeled container memory requirement.",
    )
    requirement_parser.set_defaults(mode="requirement")
    _add_requirement_arguments(requirement_parser)

    return parser


def _utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%SZ"
    )


def _installed_package_version(
    distribution_name: str,
) -> str:
    try:
        return version(distribution_name)
    except PackageNotFoundError:
        return "not installed"


def _argon2_configuration() -> dict[str, str]:
    hasher = getattr(
        benchmark_security,
        "_password_hasher",
        None,
    )
    if hasher is None:
        return {}

    memory_cost = getattr(hasher, "memory_cost", None)
    memory_mib: str | None = None
    if isinstance(memory_cost, int):
        memory_mib = f"{memory_cost / 1024:.2f}"

    argon2_type = getattr(hasher, "type", None)
    type_name = (
        getattr(argon2_type, "name", None)
        if argon2_type is not None
        else None
    )
    if type_name is None and argon2_type is not None:
        type_name = str(argon2_type).rsplit(".", maxsplit=1)[-1]

    configuration: dict[str, str] = {}
    for name, field in (
        ("time_cost", "time_cost"),
        ("memory_cost_kib", "memory_cost"),
        ("parallelism", "parallelism"),
        ("hash_len", "hash_len"),
        ("salt_len", "salt_len"),
    ):
        value = getattr(hasher, field, None)
        if value is not None:
            configuration[name] = str(value)
    if memory_mib is not None:
        configuration["memory_cost_mib"] = memory_mib
    if type_name is not None:
        configuration["type"] = str(type_name)
    return configuration


def _collect_workload_metadata(
    *,
    experiment_start: str,
    experiment_completion: str,
    before_virtual_memory: object,
    mode: str,
    args: argparse.Namespace,
) -> dict[str, str]:
    available_cpu_count = None
    process_cpu_count = getattr(os, "process_cpu_count", None)
    if callable(process_cpu_count):
        try:
            available_cpu_count = process_cpu_count()
        except (AttributeError, OSError):
            available_cpu_count = None

    total_memory = getattr(before_virtual_memory, "total", None)
    available_memory = getattr(before_virtual_memory, "available", None)

    def format_host_memory(value: object) -> str:
        if type(value) is not int or value < 0:
            return "unavailable"
        return (
            f"{_format_report_number(value / BYTES_PER_MIB, 2)} MiB"
        )

    argon2 = _argon2_configuration()
    metadata = {
        "UTC experiment start": experiment_start,
        "UTC experiment completion": experiment_completion,
        "Python version": platform.python_version(),
        "Operating system": platform.platform(),
        "Machine architecture": platform.machine(),
        "Logical CPU count": str(os.cpu_count()),
        "Available CPU count": (
            str(available_cpu_count)
            if available_cpu_count is not None
            else "unavailable"
        ),
        "Total host memory": format_host_memory(total_memory),
        "Available host memory before execution": (
            format_host_memory(available_memory)
        ),
        "Argon2-cffi version": _installed_package_version("argon2-cffi"),
        "psutil version": _installed_package_version("psutil"),
        "Actual workload mode": mode,
        "Configured sampling interval": (
            f"{getattr(args, 'interval_seconds', 0.001):.6f} seconds"
        ),
    }

    for name, key in (
        ("time_cost", "Argon2 time cost"),
        ("memory_cost_kib", "Argon2 memory cost"),
        ("memory_cost_mib", "Argon2 memory cost MiB"),
        ("parallelism", "Argon2 parallelism"),
        ("hash_len", "Argon2 hash length"),
        ("salt_len", "Argon2 salt length"),
        ("type", "Argon2 type"),
    ):
        if name in argon2:
            metadata[key] = argon2[name]

    if mode == "sequential":
        metadata["Actual workload"] = (
            "Password hashing"
            if getattr(args, "workload", "hashing") == "hashing"
            else "Password verification"
        )
        metadata["Iteration count"] = str(args.iterations)
        metadata["Observed sampling intervals"] = (
            "See sequential sampling statistics"
        )
        memory_cost_mib = argon2.get("memory_cost_mib")
        if memory_cost_mib is None:
            metadata["Theoretical memory per operation"] = (
                "unavailable (Argon2 configuration unavailable)"
                if not argon2
                else "unavailable (Argon2 memory cost not available)"
            )
        else:
            metadata["Theoretical memory per operation"] = (
                f"{memory_cost_mib} MiB (configured Argon2 memory cost)"
            )
        metadata["Advisory memory safety configuration"] = (
            "65 MiB per sequential operation estimate plus "
            "512 MiB available-memory reserve"
        )
    else:
        metadata["Actual workload"] = (
            "Password hashing"
            if getattr(args, "workload", "hashing") == "hashing"
            else "Password verification"
        )
        metadata["Worker count"] = str(args.workers)
        metadata["Batch count"] = str(args.batches)
        metadata["Theoretical expected memory per worker"] = (
            f"{args.expected_memory_per_worker:.6f} MiB"
        )
        metadata["Advisory memory safety configuration"] = (
            f"{args.estimated_memory_per_worker:.6f} MiB per worker plus "
            f"{args.minimum_available_memory:.6f} MiB available-memory reserve"
        )
        metadata["Configured recovery interval"] = (
            f"{args.recovery_seconds:.6f} seconds"
            if args.batches > 1
            else "Not applicable for a single batch"
        )
        metadata["Observed sampling intervals"] = (
            "See concurrent batch sampling statistics"
        )
    return metadata


def _format_metadata_section(
    metadata: dict[str, str],
) -> str:
    lines = [
        "",
        "CLI REPRODUCIBILITY METADATA",
        "=" * 68,
    ]
    for label, value in metadata.items():
        lines.append(f"  {label:<42}: {value}")
    lines.extend([
        "",
        "CONFIGURATION AND OBSERVATION NOTES",
        "  Configured sampling/recovery intervals are requested settings.",
        "  Observed sampling intervals are calculated from recorded samples.",
        "  Theoretical memory values are planning assumptions.",
        "  Advisory safety estimates are not guarantees.",
        "  Actual measured RSS is process-wide and may include shared activity.",
    ])
    return "\n".join(lines)


def _validate_output_destination(
    output: Path | None,
) -> None:
    if output is None:
        return
    if output.exists():
        raise FileExistsError(
            f"Report destination already exists: {output}"
        )
    if output.parent != Path(".") and output.parent.exists():
        if not output.parent.is_dir():
            raise NotADirectoryError(
                f"Report parent is not a directory: {output.parent}"
            )


def _persist_report(
    report: str,
    output: Path,
) -> None:
    try:
        output.parent.mkdir(
            parents=True,
            exist_ok=True,
        )
        if not output.parent.is_dir():
            raise NotADirectoryError(
                f"Report parent is not a directory: {output.parent}"
            )
        with output.open(
            "x",
            encoding="utf-8",
            newline="\n",
        ) as report_file:
            report_file.write(report)
    except FileExistsError as exc:
        raise OSError(
            f"Report destination already exists: {output}"
        ) from exc
    except OSError as exc:
        raise OSError(
            f"Could not write report to {output}: {exc}"
        ) from exc


def _resolve_cli_configuration(
    args: argparse.Namespace,
) -> argparse.Namespace:
    mode = getattr(args, "mode", None)
    if mode is None:
        raise ValueError(
            "A mode is required: sequential, concurrent, capacity, "
            "or requirement."
        )

    allowed = {
        "sequential": {
            "workload",
            "iterations",
            "interval_seconds",
            "output",
        },
        "concurrent": {
            "workload",
            "workers",
            "batches",
            "recovery_seconds",
            "interval_seconds",
            "barrier_timeout_seconds",
            "estimated_memory_per_worker",
            "minimum_available_memory",
            "expected_memory_per_worker",
            "batch_details",
            "output",
        },
        "capacity": {
            "container_memory",
            "baseline_memory",
            "memory_per_operation",
            "reserve_fraction",
            "output",
        },
        "requirement": {
            "desired_operations",
            "baseline_memory",
            "memory_per_operation",
            "reserve_fraction",
            "output",
        },
    }

    incompatible = [
        name
        for name in vars(args)
        if name not in allowed[mode]
        and name not in ("mode", "command")
        and getattr(args, name, None) is not None
    ]
    if incompatible:
        names = ", ".join(
            f"--{name.replace('_', '-')}"
            for name in incompatible
        )
        raise ValueError(
            f"Arguments do not apply to {mode} mode: {names}"
        )

    if mode == "sequential":
        if not hasattr(args, "workload"):
            args.workload = "hashing"
        if not hasattr(args, "iterations"):
            args.iterations = 10
        if not hasattr(args, "interval_seconds"):
            args.interval_seconds = 0.001
    elif mode == "concurrent":
        defaults = {
            "workload": "hashing",
            "workers": 1,
            "batches": 1,
            "recovery_seconds": 0.5,
            "interval_seconds": 0.001,
            "barrier_timeout_seconds": 10.0,
            "estimated_memory_per_worker": 65.0,
            "minimum_available_memory": 512.0,
            "expected_memory_per_worker": 64.0,
            "batch_details": False,
        }
        for name, default in defaults.items():
            if not hasattr(args, name):
                setattr(args, name, default)
    elif mode == "capacity":
        if not hasattr(args, "container_memory"):
            raise ValueError(
                "--container-memory is required in capacity mode."
            )
        if not hasattr(args, "baseline_memory"):
            raise ValueError(
                "--baseline-memory is required in capacity mode."
            )
        if not hasattr(args, "memory_per_operation"):
            args.memory_per_operation = 65.0
        if not hasattr(args, "reserve_fraction"):
            args.reserve_fraction = 0.25
    elif mode == "requirement":
        if not hasattr(args, "desired_operations"):
            raise ValueError(
                "--desired-operations is required in requirement mode."
            )
        if not hasattr(args, "baseline_memory"):
            raise ValueError(
                "--baseline-memory is required in requirement mode."
            )
        if not hasattr(args, "memory_per_operation"):
            args.memory_per_operation = 65.0
        if not hasattr(args, "reserve_fraction"):
            args.reserve_fraction = 0.25

    if not hasattr(args, "output"):
        args.output = None
    return args


def _prepare_verification_workload():
    """Generate one stored benchmark hash outside measured operations."""
    stored_hash = password_hashing_workload()
    return create_password_verification_workload(stored_hash)


def main(
    argv: list[str] | None = None,
) -> int:
    """Execute the password memory benchmark CLI."""

    parser = build_argument_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code)

    try:
        args = _resolve_cli_configuration(args)
    except (TypeError, ValueError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2
    try:
        _validate_output_destination(args.output)
    except OSError as exc:
        print(f"Filesystem failure: {exc}", file=sys.stderr)
        return 1

    if args.mode in ("sequential", "concurrent"):
        experiment_start = _utc_timestamp()
        try:
            before_virtual_memory = psutil.virtual_memory()
        except (OSError, RuntimeError) as exc:
            print(
                f"Resource metadata failure: {exc}",
                file=sys.stderr,
            )
            return 1

    try:
        if args.mode == "capacity":
            estimate = calculate_memory_capacity(
                args.container_memory,
                args.baseline_memory,
                memory_per_operation_mib=(
                    args.memory_per_operation
                ),
                reserve_fraction=args.reserve_fraction,
            )
            report = format_memory_capacity_report(estimate)

        elif args.mode == "requirement":
            estimate = estimate_required_memory(
                args.desired_operations,
                args.baseline_memory,
                memory_per_operation_mib=(
                    args.memory_per_operation
                ),
                reserve_fraction=args.reserve_fraction,
            )
            report = format_memory_requirement_report(estimate)

        elif args.mode == "sequential":
            _check_concurrent_memory_safety(
                1,
                65.0,
                512.0,
            )

            if args.workload == "hashing":
                operation = password_hashing_workload
                workload_name = "Password hashing"
            else:
                workload_name = "Password verification"
                operation = _prepare_verification_workload()

            result = run_sequential_workload(
                workload_name,
                operation,
                args.iterations,
                args.interval_seconds,
            )
            analysis = analyze_sequential_result(result)
            report = format_sequential_report(
                result,
                analysis,
            )

        else:
            _check_concurrent_memory_safety(
                args.workers,
                args.estimated_memory_per_worker,
                args.minimum_available_memory,
            )

            if args.workload == "hashing":
                operation = password_hashing_workload
                workload_name = "Password hashing"
            else:
                workload_name = "Password verification"
                operation = _prepare_verification_workload()

            if args.batches == 1:
                result = run_concurrent_workload(
                    workload_name,
                    operation,
                    args.workers,
                    args.interval_seconds,
                    barrier_timeout_seconds=(
                        args.barrier_timeout_seconds
                    ),
                    estimated_memory_per_worker_mib=(
                        args.estimated_memory_per_worker
                    ),
                    minimum_available_memory_mib=(
                        args.minimum_available_memory
                    ),
                )
            else:
                result = run_sustained_workload(
                    workload_name,
                    operation,
                    args.workers,
                    args.batches,
                    args.recovery_seconds,
                    args.interval_seconds,
                    barrier_timeout_seconds=(
                        args.barrier_timeout_seconds
                    ),
                    estimated_memory_per_worker_mib=(
                        args.estimated_memory_per_worker
                    ),
                    minimum_available_memory_mib=(
                        args.minimum_available_memory
                    ),
                )

            analysis = analyze_concurrent_result(
                result,
                expected_memory_per_worker_mib=(
                    args.expected_memory_per_worker
                ),
            )
            report = format_concurrent_report(
                result,
                analysis,
                include_batch_details=args.batch_details,
            )

        if args.mode in ("sequential", "concurrent"):
            experiment_completion = _utc_timestamp()
            metadata = _collect_workload_metadata(
                experiment_start=experiment_start,
                experiment_completion=experiment_completion,
                before_virtual_memory=before_virtual_memory,
                mode=args.mode,
                args=args,
            )
            report = (
                report
                + "\n"
                + _format_metadata_section(metadata)
            )

    except KeyboardInterrupt:
        print(
            "Benchmark interrupted.",
            file=sys.stderr,
        )
        return 130
    except (OSError, RuntimeError, ValueError, ArithmeticError) as exc:
        print(f"Execution failure: {exc}", file=sys.stderr)
        return 1

    if args.output is not None:
        try:
            _persist_report(report, args.output)
        except OSError as exc:
            print(f"Filesystem failure: {exc}", file=sys.stderr)
            return 1

    print(report)
    return 0


# ================================================================
# LAYER 5: PASSWORD SECURITY WORKLOADS
# ================================================================


def password_hashing_workload() -> str:
    """Execute a password hashing operation."""

    return hash_password(
        BENCHMARK_PASSWORD
    )


def create_password_verification_workload(
    stored_hash: str,
) -> Callable[[], bool]:
    """Create a workload for password verification."""

    def verification_workload() -> bool:
        verified = verify_password(
            BENCHMARK_PASSWORD,
            stored_hash,
        )

        if not verified:
            raise RuntimeError(
                "Benchmark password verification failed"
            )

        return verified

    return verification_workload


if __name__ == "__main__":
    raise SystemExit(main())
