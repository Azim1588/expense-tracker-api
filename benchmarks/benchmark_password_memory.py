"""Memory consumption benchmarks for password security operations."""

from concurrent.futures import ThreadPoolExecutor
import math
import os
import statistics
import threading
import time

from collections.abc import Callable
from dataclasses import dataclass
from fractions import Fraction

import psutil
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
                barrier.abort()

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
            except BaseException:
                barrier.abort()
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


def print_sequential_report(
    result: SequentialBenchmarkResult,
    analysis: SequentialBenchmarkAnalysis,
) -> None:
    """Print sequential memory benchmark results."""

    durations = analysis.duration_statistics
    sampling = analysis.sampling_statistics
    memory = analysis.post_operation_rss_statistics

    print("=" * 65)
    print("SEQUENTIAL MEMORY BENCHMARK")
    print("=" * 65)

    print(f"Workload:           {result.workload_name}")
    print(f"Iterations:         {result.iterations}")
    print(f"Samples collected:  {len(result.samples)}")

    # ------------------------------------------------------------
    # Memory consumption
    # ------------------------------------------------------------

    print("\nMEMORY CONSUMPTION")
    print("-" * 65)

    print(
        f"Baseline RSS:       "
        f"{result.baseline_rss_bytes / BYTES_PER_MIB:.2f} MiB"
    )

    print(
        f"Peak recorded RSS:  "
        f"{result.peak_rss_bytes / BYTES_PER_MIB:.2f} MiB"
    )

    print(
        f"Incremental RSS:    "
        f"{result.incremental_rss_bytes / BYTES_PER_MIB:.2f} MiB"
    )

    print(
        f"Final RSS:          "
        f"{result.final_rss_bytes / BYTES_PER_MIB:.2f} MiB"
    )

    print(
        f"Residual RSS:       "
        f"{result.residual_rss_bytes / BYTES_PER_MIB:.2f} MiB"
    )

    # ------------------------------------------------------------
    # Operation duration
    # ------------------------------------------------------------

    print("\nOPERATION DURATION")
    print("-" * 65)

    print(
        f"Minimum:            "
        f"{durations.minimum:.3f} ms"
    )

    print(
        f"Maximum:            "
        f"{durations.maximum:.3f} ms"
    )

    print(
        f"Mean:               "
        f"{durations.mean:.3f} ms"
    )

    print(
        f"Median:             "
        f"{durations.median:.3f} ms"
    )

    print(
        f"Standard deviation: "
        f"{durations.standard_deviation:.3f} ms"
    )

    # ------------------------------------------------------------
    # Post-operation memory
    # ------------------------------------------------------------

    print("\nPOST-OPERATION MEMORY")
    print("-" * 65)

    print(
        f"Minimum RSS:        "
        f"{memory.minimum:.3f} MiB"
    )

    print(
        f"Maximum RSS:        "
        f"{memory.maximum:.3f} MiB"
    )

    print(
        f"Average RSS:        "
        f"{memory.mean:.3f} MiB"
    )

    print(
        f"Median RSS:         "
        f"{memory.median:.3f} MiB"
    )

    print(
        f"Standard deviation: "
        f"{memory.standard_deviation:.3f} MiB"
    )

    print(
        f"Memory growth:      "
        f"{analysis.post_operation_growth_mib:.3f} MiB"
    )

    # ------------------------------------------------------------
    # Sampling performance
    # ------------------------------------------------------------

    print("\nSAMPLING PERFORMANCE")
    print("-" * 65)

    if sampling is not None:

        print(
            f"Intervals measured: "
            f"{sampling.count}"
        )

        print(
            f"Minimum interval:   "
            f"{sampling.minimum:.3f} ms"
        )

        print(
            f"Maximum interval:   "
            f"{sampling.maximum:.3f} ms"
        )

        print(
            f"Average interval:   "
            f"{sampling.mean:.3f} ms"
        )

        print(
            f"Median interval:    "
            f"{sampling.median:.3f} ms"
        )

        print(
            f"Standard deviation: "
            f"{sampling.standard_deviation:.3f} ms"
        )

    else:
        print(
            "Insufficient samples for interval analysis"
        )

    print("=" * 65)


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
            f"    {statistic:<21}: {value:.2f} {unit}"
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
        _append_report_line(lines, label, f"{value:.2f} MiB")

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
        _append_report_line(lines, label, f"{value:.2f} ms")
    _append_report_line(
        lines,
        "Total active batch duration",
        f"{result.total_batch_duration_ms:.2f} ms",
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
        f"{analysis.active_batch_throughput:.2f} ops/s",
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
        _append_report_line(lines, label, f"{value:.2f} MiB")
    _append_report_line(
        lines,
        "Percentage prediction error",
        f"{prediction.percentage_prediction_error:.4f}%",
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
        _append_report_line(lines, label, f"{value:.2f} MiB")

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
                f"{batch.baseline_rss_bytes / mib:12.2f} | "
                f"{batch.peak_rss_bytes / mib:8.2f} | "
                f"{batch.incremental_rss_bytes / mib:15.2f} | "
                f"{batch.final_rss_bytes / mib:9.2f} | "
                f"{batch.residual_rss_bytes / mib:11.2f} | "
                f"{batch.duration_ms:11.2f} | "
                f"{batch.throughput_per_second:16.2f} | "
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
                "  Result models do not capture configured sampling/recovery "
                "intervals, experiment timestamps, Argon2 parameters, OS, "
                "or hardware. CLI integration should capture these explicitly; "
                "this report does not infer them."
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
        ("Container memory", f"{estimate.container_memory_mib:.2f} MiB"),
        ("Application baseline memory", f"{estimate.baseline_memory_mib:.2f} MiB"),
        ("Reserve fraction", f"{estimate.reserve_fraction * 100:.2f}%"),
        ("Reserved memory", f"{estimate.reserved_memory_mib:.2f} MiB"),
        ("Memory per operation", f"{estimate.memory_per_operation_mib:.2f} MiB"),
        (
            "Available workload memory",
            f"{estimate.available_workload_memory_mib:.2f} MiB",
        ),
        ("Maximum modeled concurrency", str(estimate.maximum_concurrent_operations)),
        (
            "Allocated workload memory",
            f"{estimate.allocated_workload_memory_mib:.2f} MiB",
        ),
        (
            "Remaining workload memory",
            f"{estimate.remaining_workload_memory_mib:.2f} MiB",
        ),
        ("Total modeled memory", f"{estimate.total_modeled_memory_mib:.2f} MiB"),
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
        ("Application baseline memory", f"{estimate.baseline_memory_mib:.2f} MiB"),
        ("Memory per operation", f"{estimate.memory_per_operation_mib:.2f} MiB"),
        ("Reserve fraction", f"{estimate.reserve_fraction * 100:.2f}%"),
        ("Workload memory", f"{estimate.workload_memory_mib:.2f} MiB"),
        (
            "Minimum unrounded memory",
            f"{estimate.minimum_unrounded_memory_mib:.2f} MiB",
        ),
        (
            "Required container memory",
            f"{estimate.required_container_memory_mib} MiB "
            "(modeled minimum, rounded up to whole MiB)",
        ),
        ("Reserved memory", f"{estimate.reserved_memory_mib:.2f} MiB"),
        (
            "Remaining workload memory",
            f"{estimate.remaining_workload_memory_mib:.2f} MiB",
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
