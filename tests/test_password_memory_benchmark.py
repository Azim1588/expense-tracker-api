"""Tests for the password memory benchmarking components."""
import benchmarks.benchmark_password_memory as memory_benchmark
import threading
import time
from dataclasses import FrozenInstanceError
from types import SimpleNamespace

import pytest

from benchmarks.benchmark_password_memory import (
    MemorySample,
    MemoryMonitor,
    OperationMeasurement,
    SequentialBenchmarkResult,
    ConcurrentBatchMeasurement,
    ConcurrentBenchmarkResult,
    run_sequential_workload,
    run_concurrent_workload,
    calculate_measurement_statistics,
    analyze_sequential_result,
    password_hashing_workload,
    create_password_verification_workload,
    BENCHMARK_PASSWORD,
    print_sequential_report,
)


# ============================================================
# MemorySample tests
# ============================================================


def test_memory_sample_converts_bytes_to_mib():
    sample = MemorySample(
        timestamp_ns=1000,
        rss_bytes=64 * 1024**2,
    )

    assert sample.rss_mib == 64.0


def test_memory_sample_is_immutable():
    sample = MemorySample(
        timestamp_ns=1000,
        rss_bytes=1024,
    )

    with pytest.raises(FrozenInstanceError):
        sample.rss_bytes = 2048


def test_memory_sample_uses_slots():
    sample = MemorySample(
        timestamp_ns=1000,
        rss_bytes=1024,
    )

    assert not hasattr(sample, "__dict__")


# ============================================================
# MemoryMonitor tests
# ============================================================


@pytest.mark.parametrize(
    "interval",
    [0, -0.001, -1],
)
def test_monitor_rejects_invalid_interval(interval):
    with pytest.raises(ValueError):
        MemoryMonitor(interval_seconds=interval)


def test_monitor_is_not_running_initially():
    monitor = MemoryMonitor()

    assert monitor.is_running is False


def test_monitor_starts_and_stops():
    monitor = MemoryMonitor()

    monitor.start()

    try:
        assert monitor.is_running is True
    finally:
        monitor.stop()

    assert monitor.is_running is False


def test_monitor_collects_samples():
    monitor = MemoryMonitor(
        interval_seconds=0.005,
    )

    monitor.start()

    try:
        time.sleep(0.1)
    finally:
        monitor.stop()

    samples = monitor.samples

    assert len(samples) >= 2

    assert all(
        sample.rss_bytes > 0
        for sample in samples
    )


def test_monitor_samples_are_ordered():
    monitor = MemoryMonitor(
        interval_seconds=0.005,
    )

    monitor.start()

    try:
        time.sleep(0.1)
    finally:
        monitor.stop()

    samples = monitor.samples

    assert len(samples) >= 2

    assert all(
        current.timestamp_ns > previous.timestamp_ns
        for previous, current in zip(
            samples,
            samples[1:],
        )
    )


def test_monitor_cannot_start_twice():
    monitor = MemoryMonitor()

    monitor.start()

    try:
        with pytest.raises(RuntimeError):
            monitor.start()
    finally:
        monitor.stop()


def test_monitor_rejects_sample_access_while_running():
    monitor = MemoryMonitor()

    monitor.start()

    try:
        with pytest.raises(RuntimeError):
            _ = monitor.samples
    finally:
        monitor.stop()


def test_monitor_can_stop_before_start():
    monitor = MemoryMonitor()

    monitor.stop()

    assert monitor.is_running is False


def test_monitor_returns_immutable_samples():
    monitor = MemoryMonitor()

    monitor.start()
    monitor.stop()

    assert isinstance(monitor.samples, tuple)
    assert len(monitor.samples) >= 1


def test_monitor_propagates_sampling_failure(monkeypatch):
    monitor = MemoryMonitor()

    def failing_capture():
        raise OSError("Simulated measurement failure")

    monkeypatch.setattr(
        monitor,
        "_capture_sample",
        failing_capture,
    )

    with pytest.raises(
        RuntimeError,
        match="Memory monitoring failed",
    ) as error:
        monitor.start()

    assert isinstance(error.value.__cause__, OSError)
    assert monitor.is_running is False


def test_monitor_can_stop_twice():
    monitor = MemoryMonitor()

    monitor.start()
    monitor.stop()
    monitor.stop()

    assert monitor.is_running is False


# ============================================================
# OperationMeasurement tests
# ============================================================


def test_operation_measurement_duration():
    measurement = OperationMeasurement(
        iteration=1,
        started_at_ns=1_000_000_000,
        finished_at_ns=1_080_000_000,
        rss_before_bytes=25 * 1024**2,
        rss_after_bytes=25 * 1024**2,
    )

    assert measurement.duration_ms == pytest.approx(80.0)


@pytest.mark.parametrize(
    "before_mib, after_mib, expected_change_mib",
    [
        (25, 30, 5),
        (30, 25, -5),
        (25, 25, 0),
    ],
)
def test_operation_measurement_memory_change(
    before_mib,
    after_mib,
    expected_change_mib,
):
    measurement = OperationMeasurement(
        iteration=1,
        started_at_ns=0,
        finished_at_ns=80_000_000,
        rss_before_bytes=before_mib * 1024**2,
        rss_after_bytes=after_mib * 1024**2,
    )

    assert measurement.rss_change_bytes == (
        expected_change_mib * 1024**2
    )

    assert measurement.rss_change_mib == pytest.approx(
        expected_change_mib
    )


def test_operation_measurement_fractional_memory_conversion():
    measurement = OperationMeasurement(
        iteration=1,
        started_at_ns=0,
        finished_at_ns=80_000_000,
        rss_before_bytes=25 * 1024**2,
        rss_after_bytes=(25 * 1024**2) + 524_288,
    )

    assert measurement.rss_change_mib == pytest.approx(0.5)


def test_operation_measurement_is_immutable():
    measurement = OperationMeasurement(
        iteration=1,
        started_at_ns=0,
        finished_at_ns=80_000_000,
        rss_before_bytes=0,
        rss_after_bytes=0,
    )

    with pytest.raises(FrozenInstanceError):
        measurement.iteration = 2


# ============================================================
# SequentialBenchmarkResult fixture
# ============================================================


@pytest.fixture
def sequential_result():
    mib = 1024**2

    operations = (
        OperationMeasurement(
            iteration=1,
            started_at_ns=0,
            finished_at_ns=80_000_000,
            rss_before_bytes=25 * mib,
            rss_after_bytes=26 * mib,
        ),
        OperationMeasurement(
            iteration=2,
            started_at_ns=100_000_000,
            finished_at_ns=180_000_000,
            rss_before_bytes=26 * mib,
            rss_after_bytes=27 * mib,
        ),
    )

    samples = (
        MemorySample(
            timestamp_ns=10_000_000,
            rss_bytes=50 * mib,
        ),
        MemorySample(
            timestamp_ns=20_000_000,
            rss_bytes=90 * mib,
        ),
        MemorySample(
            timestamp_ns=30_000_000,
            rss_bytes=60 * mib,
        ),
    )

    return SequentialBenchmarkResult(
        workload_name="Controlled test workload",
        baseline_rss_bytes=25 * mib,
        final_rss_bytes=27 * mib,
        operations=operations,
        samples=samples,
    )


# ============================================================
# SequentialBenchmarkResult calculated property tests
# ============================================================


def test_sequential_result_iteration_count(sequential_result):
    assert sequential_result.iterations == 2


def test_sequential_result_peak_from_samples(sequential_result):
    assert sequential_result.peak_rss_bytes == 90 * 1024**2


def test_sequential_result_incremental_memory(sequential_result):
    assert sequential_result.incremental_rss_bytes == 65 * 1024**2


def test_sequential_result_residual_memory(sequential_result):
    assert sequential_result.residual_rss_bytes == 2 * 1024**2


def test_sequential_result_is_immutable(sequential_result):
    with pytest.raises(FrozenInstanceError):
        sequential_result.workload_name = "Modified workload"


# ============================================================
# SequentialBenchmarkResult alternative peak source tests
# ============================================================


@pytest.mark.parametrize(
    "baseline, final, before, after, sampled, expected_peak",
    [
        (100, 25, 30, 30, 50, 100),
        (25, 100, 30, 30, 50, 100),
        (25, 25, 100, 30, 50, 100),
        (25, 25, 30, 100, 50, 100),
    ],
    ids=[
        "peak-from-baseline",
        "peak-from-final",
        "peak-from-operation-before",
        "peak-from-operation-after",
    ],
)
def test_sequential_result_alternative_peak_sources(
    baseline,
    final,
    before,
    after,
    sampled,
    expected_peak,
):
    mib = 1024**2

    result = SequentialBenchmarkResult(
        workload_name="Peak source test",
        baseline_rss_bytes=baseline * mib,
        final_rss_bytes=final * mib,
        operations=(
            OperationMeasurement(
                iteration=1,
                started_at_ns=0,
                finished_at_ns=80_000_000,
                rss_before_bytes=before * mib,
                rss_after_bytes=after * mib,
            ),
        ),
        samples=(
            MemorySample(
                timestamp_ns=40_000_000,
                rss_bytes=sampled * mib,
            ),
        ),
    )

    assert result.peak_rss_bytes == expected_peak * mib


# ============================================================
# SequentialBenchmarkResult edge case tests
# ============================================================


def test_sequential_result_negative_residual_memory():
    mib = 1024**2

    result = SequentialBenchmarkResult(
        workload_name="Negative residual test",
        baseline_rss_bytes=30 * mib,
        final_rss_bytes=25 * mib,
        operations=(),
        samples=(),
    )

    assert result.residual_rss_bytes == -5 * mib


def test_sequential_result_empty_measurements():
    mib = 1024**2

    result = SequentialBenchmarkResult(
        workload_name="Empty measurements test",
        baseline_rss_bytes=25 * mib,
        final_rss_bytes=26 * mib,
        operations=(),
        samples=(),
    )

    assert result.iterations == 0
    assert result.peak_rss_bytes == 26 * mib
    assert result.incremental_rss_bytes == 1 * mib
    assert result.residual_rss_bytes == 1 * mib


# ============================================================
# ConcurrentBatchMeasurement tests
# ============================================================


@pytest.fixture
def concurrent_batch_measurement():
    mib = 1024**2

    return ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=4,
        started_at_ns=1_000_000_000,
        finished_at_ns=1_100_000_000,
        baseline_rss_bytes=26 * mib,
        final_rss_bytes=27 * mib,
        samples=(
            MemorySample(
                timestamp_ns=1_050_000_000,
                rss_bytes=282 * mib,
            ),
        ),
    )


def test_concurrent_batch_measurement_duration(
    concurrent_batch_measurement,
):
    assert concurrent_batch_measurement.duration_ms == pytest.approx(
        100.0
    )


def test_concurrent_batch_measurement_peak_from_samples(
    concurrent_batch_measurement,
):
    assert (
        concurrent_batch_measurement.peak_rss_bytes
        == 282 * 1024**2
    )


def test_concurrent_batch_measurement_peak_from_baseline():
    mib = 1024**2
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=1,
        started_at_ns=0,
        finished_at_ns=1_000_000,
        baseline_rss_bytes=282 * mib,
        final_rss_bytes=27 * mib,
        samples=(
            MemorySample(
                timestamp_ns=500_000,
                rss_bytes=100 * mib,
            ),
        ),
    )

    assert batch.peak_rss_bytes == 282 * mib


def test_concurrent_batch_measurement_peak_from_final():
    mib = 1024**2
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=1,
        started_at_ns=0,
        finished_at_ns=1_000_000,
        baseline_rss_bytes=26 * mib,
        final_rss_bytes=282 * mib,
        samples=(
            MemorySample(
                timestamp_ns=500_000,
                rss_bytes=100 * mib,
            ),
        ),
    )

    assert batch.peak_rss_bytes == 282 * mib


def test_concurrent_batch_measurement_incremental_rss(
    concurrent_batch_measurement,
):
    assert (
        concurrent_batch_measurement.incremental_rss_bytes
        == 256 * 1024**2
    )


@pytest.mark.parametrize(
    "final_mib, expected_residual_mib",
    [
        (27, 1),
        (25, -1),
        (26, 0),
    ],
    ids=[
        "positive-residual",
        "negative-residual",
        "zero-residual",
    ],
)
def test_concurrent_batch_measurement_residual_rss(
    concurrent_batch_measurement,
    final_mib,
    expected_residual_mib,
):
    batch = ConcurrentBatchMeasurement(
        batch_number=concurrent_batch_measurement.batch_number,
        completed_operations=(
            concurrent_batch_measurement.completed_operations
        ),
        started_at_ns=concurrent_batch_measurement.started_at_ns,
        finished_at_ns=concurrent_batch_measurement.finished_at_ns,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=final_mib * 1024**2,
        samples=concurrent_batch_measurement.samples,
    )

    assert batch.residual_rss_bytes == (
        expected_residual_mib * 1024**2
    )


def test_concurrent_batch_measurement_throughput(
    concurrent_batch_measurement,
):
    assert (
        concurrent_batch_measurement.throughput_per_second
        == pytest.approx(40.0)
    )


def test_concurrent_batch_measurement_zero_duration_throughput():
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=4,
        started_at_ns=1_000_000_000,
        finished_at_ns=1_000_000_000,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=26 * 1024**2,
        samples=(),
    )

    assert batch.throughput_per_second == 0.0


def test_concurrent_batch_measurement_empty_samples():
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=0,
        started_at_ns=0,
        finished_at_ns=0,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=27 * 1024**2,
        samples=(),
    )

    assert batch.peak_rss_bytes == 27 * 1024**2


def test_concurrent_batch_measurement_is_immutable(
    concurrent_batch_measurement,
):
    with pytest.raises(FrozenInstanceError):
        concurrent_batch_measurement.batch_number = 2


def test_concurrent_batch_measurement_uses_slots(
    concurrent_batch_measurement,
):
    assert not hasattr(concurrent_batch_measurement, "__dict__")


# ============================================================
# ConcurrentBenchmarkResult tests
# ============================================================


@pytest.fixture
def concurrent_benchmark_result(concurrent_batch_measurement):
    mib = 1024**2
    second_batch = ConcurrentBatchMeasurement(
        batch_number=2,
        completed_operations=2,
        started_at_ns=1_100_000_000,
        finished_at_ns=1_250_000_000,
        baseline_rss_bytes=27 * mib,
        final_rss_bytes=28 * mib,
        samples=(
            MemorySample(
                timestamp_ns=1_200_000_000,
                rss_bytes=300 * mib,
            ),
        ),
    )

    return ConcurrentBenchmarkResult(
        workload_name="Concurrent hashing",
        workers=4,
        baseline_rss_bytes=26 * mib,
        final_rss_bytes=27 * mib,
        batches=(
            concurrent_batch_measurement,
            second_batch,
        ),
    )


def test_concurrent_benchmark_result_batch_count(
    concurrent_benchmark_result,
):
    assert concurrent_benchmark_result.batch_count == 2


def test_concurrent_benchmark_result_total_operations(
    concurrent_benchmark_result,
):
    assert concurrent_benchmark_result.total_operations == 6


def test_concurrent_benchmark_result_peak_across_batches(
    concurrent_benchmark_result,
):
    assert concurrent_benchmark_result.peak_rss_bytes == 300 * 1024**2


def test_concurrent_benchmark_result_peak_from_baseline():
    result = ConcurrentBenchmarkResult(
        workload_name="Baseline peak",
        workers=1,
        baseline_rss_bytes=320 * 1024**2,
        final_rss_bytes=27 * 1024**2,
        batches=(),
    )

    assert result.peak_rss_bytes == 320 * 1024**2


def test_concurrent_benchmark_result_peak_from_final():
    result = ConcurrentBenchmarkResult(
        workload_name="Final peak",
        workers=1,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=320 * 1024**2,
        batches=(),
    )

    assert result.peak_rss_bytes == 320 * 1024**2


def test_concurrent_benchmark_result_incremental_rss(
    concurrent_benchmark_result,
):
    assert (
        concurrent_benchmark_result.incremental_rss_bytes
        == 274 * 1024**2
    )


@pytest.mark.parametrize(
    "final_mib, expected_residual_mib",
    [
        (27, 1),
        (25, -1),
    ],
    ids=[
        "positive-residual",
        "negative-residual",
    ],
)
def test_concurrent_benchmark_result_residual_rss(
    concurrent_benchmark_result,
    final_mib,
    expected_residual_mib,
):
    result = ConcurrentBenchmarkResult(
        workload_name=concurrent_benchmark_result.workload_name,
        workers=concurrent_benchmark_result.workers,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=final_mib * 1024**2,
        batches=concurrent_benchmark_result.batches,
    )

    assert result.residual_rss_bytes == (
        expected_residual_mib * 1024**2
    )


def test_concurrent_benchmark_result_combined_batch_duration(
    concurrent_benchmark_result,
):
    assert (
        concurrent_benchmark_result.total_batch_duration_ms
        == pytest.approx(250.0)
    )


def test_concurrent_benchmark_result_empty_batches():
    result = ConcurrentBenchmarkResult(
        workload_name="Empty workload",
        workers=4,
        baseline_rss_bytes=26 * 1024**2,
        final_rss_bytes=27 * 1024**2,
        batches=(),
    )

    assert result.batch_count == 0
    assert result.total_operations == 0
    assert result.peak_rss_bytes == 27 * 1024**2
    assert result.total_batch_duration_ms == 0


def test_concurrent_benchmark_result_preserves_workload_name(
    concurrent_benchmark_result,
):
    assert concurrent_benchmark_result.workload_name == "Concurrent hashing"


def test_concurrent_benchmark_result_preserves_worker_count(
    concurrent_benchmark_result,
):
    assert concurrent_benchmark_result.workers == 4


def test_concurrent_benchmark_result_is_immutable(
    concurrent_benchmark_result,
):
    with pytest.raises(FrozenInstanceError):
        concurrent_benchmark_result.workers = 8


def test_concurrent_benchmark_result_uses_slots(
    concurrent_benchmark_result,
):
    assert not hasattr(concurrent_benchmark_result, "__dict__")


# ============================================================
# Sequential workload runner tests
# ============================================================


def test_sequential_workload_returns_result():
    result = run_sequential_workload(
        workload_name="Test workload",
        operation=lambda: None,
        iterations=3,
    )

    assert isinstance(result, SequentialBenchmarkResult)


def test_sequential_workload_executes_expected_iterations():
    calls = []

    def operation():
        calls.append("executed")

    result = run_sequential_workload(
        workload_name="Iteration test",
        operation=operation,
        iterations=5,
    )

    assert len(calls) == 5
    assert result.iterations == 5


def test_sequential_workload_operation_numbering():
    result = run_sequential_workload(
        workload_name="Numbering test",
        operation=lambda: None,
        iterations=5,
    )

    iteration_numbers = [
        measurement.iteration
        for measurement in result.operations
    ]

    assert iteration_numbers == [1, 2, 3, 4, 5]


def test_sequential_workload_preserves_name():
    result = run_sequential_workload(
        workload_name="Custom workload",
        operation=lambda: None,
        iterations=1,
    )

    assert result.workload_name == "Custom workload"


@pytest.mark.parametrize("iterations", [0, -1])
def test_sequential_workload_rejects_invalid_iterations(
    iterations,
):
    with pytest.raises(ValueError):
        run_sequential_workload(
            workload_name="Invalid workload",
            operation=lambda: None,
            iterations=iterations,
        )


def test_sequential_workload_propagates_operation_error():
    def failing_operation():
        raise RuntimeError("Simulated workload failure")

    with pytest.raises(
        RuntimeError,
        match="Simulated workload failure",
    ):
        run_sequential_workload(
            workload_name="Failing workload",
            operation=failing_operation,
            iterations=3,
        )


def test_sequential_workload_stops_monitor_on_failure(
    monkeypatch,
):
    stopped_monitors = []

    original_stop = MemoryMonitor.stop

    def tracked_stop(self):
        original_stop(self)
        stopped_monitors.append(self)

    monkeypatch.setattr(
        MemoryMonitor,
        "stop",
        tracked_stop,
    )

    def failing_operation():
        raise RuntimeError("Simulated workload failure")

    with pytest.raises(
        RuntimeError,
        match="Simulated workload failure",
    ):
        run_sequential_workload(
            workload_name="Cleanup test",
            operation=failing_operation,
            iterations=3,
        )

    assert len(stopped_monitors) == 1
    assert stopped_monitors[0].is_running is False


def test_sequential_workload_collects_memory_samples():
    result = run_sequential_workload(
        workload_name="Memory collection test",
        operation=lambda: time.sleep(0.02),
        iterations=3,
    )

    assert len(result.samples) >= 1

    assert all(
        sample.rss_bytes > 0
        for sample in result.samples
    )

    assert result.baseline_rss_bytes > 0
    assert result.final_rss_bytes > 0


def test_sequential_workload_records_operation_durations():
    result = run_sequential_workload(
        workload_name="Duration test",
        operation=lambda: None,
        iterations=3,
    )

    assert all(
        measurement.duration_ms >= 0
        for measurement in result.operations
    )

# ============================================================
# Measurement statistics tests
# ============================================================


@pytest.fixture
def measurement_statistics():
    values = [
        10.0,
        20.0,
        30.0,
        40.0,
        50.0,
    ]

    return calculate_measurement_statistics(values)

def test_measurement_statistics_count(measurement_statistics):
    assert measurement_statistics.count == 5


def test_measurement_statistics_minimum(measurement_statistics):
    assert measurement_statistics.minimum == pytest.approx(10.0)


def test_measurement_statistics_maximum(measurement_statistics):
    assert measurement_statistics.maximum == pytest.approx(50.0)


def test_measurement_statistics_mean(measurement_statistics):
    assert measurement_statistics.mean == pytest.approx(30.0)


def test_measurement_statistics_median(measurement_statistics):
    assert measurement_statistics.median == pytest.approx(30.0)


def test_measurement_statistics_standard_deviation(
    measurement_statistics,
):
    assert measurement_statistics.standard_deviation == pytest.approx(
        14.1421356237
    )

def test_measurement_statistics_single_value():
    result = calculate_measurement_statistics([25.0])

    assert result.count == 1
    assert result.minimum == pytest.approx(25.0)
    assert result.maximum == pytest.approx(25.0)
    assert result.mean == pytest.approx(25.0)
    assert result.median == pytest.approx(25.0)
    assert result.standard_deviation == pytest.approx(0.0)


def test_measurement_statistics_identical_values():
    result = calculate_measurement_statistics(
        [20.0, 20.0, 20.0, 20.0]
    )

    assert result.mean == pytest.approx(20.0)
    assert result.standard_deviation == pytest.approx(0.0)


def test_measurement_statistics_rejects_empty_values():
    with pytest.raises(ValueError):
        calculate_measurement_statistics([])


def test_measurement_statistics_unsorted_values():
    result = calculate_measurement_statistics(
        [50.0, 10.0, 40.0, 20.0, 30.0]
    )

    assert result.minimum == pytest.approx(10.0)
    assert result.maximum == pytest.approx(50.0)
    assert result.mean == pytest.approx(30.0)
    assert result.median == pytest.approx(30.0)


def test_measurement_statistics_negative_values():
    result = calculate_measurement_statistics(
        [-10.0, 0.0, 10.0]
    )

    assert result.minimum == pytest.approx(-10.0)
    assert result.maximum == pytest.approx(10.0)
    assert result.mean == pytest.approx(0.0)
    assert result.median == pytest.approx(0.0)
    assert result.standard_deviation == pytest.approx(
        8.1649658093
    )

# ============================================================
# Sequential benchmark analysis tests
# ============================================================


@pytest.fixture
def sequential_analysis(sequential_result):
    return analyze_sequential_result(sequential_result)


def test_sequential_analysis_duration_count(
    sequential_analysis,
):
    assert sequential_analysis.duration_statistics.count == 2


def test_sequential_analysis_mean_duration(
    sequential_analysis,
):
    assert (
        sequential_analysis.duration_statistics.mean
        == pytest.approx(80.0)
    )


def test_sequential_analysis_duration_deviation(
    sequential_analysis,
):
    assert (
        sequential_analysis.duration_statistics.standard_deviation
        == pytest.approx(0.0)
    )


def test_sequential_analysis_sampling_count(
    sequential_analysis,
):
    assert sequential_analysis.sampling_statistics is not None
    assert sequential_analysis.sampling_statistics.count == 2


def test_sequential_analysis_mean_sampling_interval(
    sequential_analysis,
):
    assert sequential_analysis.sampling_statistics is not None

    assert (
        sequential_analysis.sampling_statistics.mean
        == pytest.approx(10.0)
    )


def test_sequential_analysis_post_operation_count(
    sequential_analysis,
):
    assert (
        sequential_analysis.post_operation_rss_statistics.count
        == 2
    )


def test_sequential_analysis_mean_post_operation_rss(
    sequential_analysis,
):
    assert (
        sequential_analysis.post_operation_rss_statistics.mean
        == pytest.approx(26.5)
    )


def test_sequential_analysis_post_operation_growth(
    sequential_analysis,
):
    assert (
        sequential_analysis.post_operation_growth_mib
        == pytest.approx(1.0)
    )


@pytest.mark.parametrize(
    "samples",
    [
        (),
        (
            MemorySample(
                timestamp_ns=10_000_000,
                rss_bytes=50 * 1024**2,
            ),
        ),
    ],
    ids=[
        "no-samples",
        "single-sample",
    ],
)
def test_sequential_analysis_insufficient_samples(
    sequential_result,
    samples,
):
    result = SequentialBenchmarkResult(
        workload_name=sequential_result.workload_name,
        baseline_rss_bytes=sequential_result.baseline_rss_bytes,
        final_rss_bytes=sequential_result.final_rss_bytes,
        operations=sequential_result.operations,
        samples=samples,
    )

    analysis = analyze_sequential_result(result)

    assert analysis.sampling_statistics is None


def test_sequential_analysis_rejects_empty_operations():
    result = SequentialBenchmarkResult(
        workload_name="Empty workload",
        baseline_rss_bytes=25 * 1024**2,
        final_rss_bytes=25 * 1024**2,
        operations=(),
        samples=(),
    )

    with pytest.raises(ValueError):
        analyze_sequential_result(result)

# ============================================================
# Password workload tests
# ============================================================


def test_password_workload_hashing(monkeypatch):
    calls = []

    def fake_hash_password(password):
        calls.append(password)
        return "simulated-password-hash"

    monkeypatch.setattr(
        memory_benchmark,
        "hash_password",
        fake_hash_password,
    )

    result = password_hashing_workload()

    assert result == "simulated-password-hash"
    assert calls == [BENCHMARK_PASSWORD]


def test_password_workload_hashing_propagates_error(
    monkeypatch,
):
    def failing_hash_password(password):
        raise RuntimeError("Simulated hashing failure")

    monkeypatch.setattr(
        memory_benchmark,
        "hash_password",
        failing_hash_password,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated hashing failure",
    ):
        password_hashing_workload()


def test_password_workload_verification_factory():
    workload = create_password_verification_workload(
        "simulated-password-hash"
    )

    assert callable(workload)


def test_password_workload_successful_verification(
    monkeypatch,
):
    calls = []

    def fake_verify_password(password, stored_hash):
        calls.append((password, stored_hash))
        return True

    monkeypatch.setattr(
        memory_benchmark,
        "verify_password",
        fake_verify_password,
    )

    stored_hash = "simulated-password-hash"

    workload = create_password_verification_workload(
        stored_hash
    )

    assert workload() is True

    assert calls == [
        (BENCHMARK_PASSWORD, stored_hash)
    ]


def test_password_workload_failed_verification(
    monkeypatch,
):
    def fake_verify_password(password, stored_hash):
        return False

    monkeypatch.setattr(
        memory_benchmark,
        "verify_password",
        fake_verify_password,
    )

    workload = create_password_verification_workload(
        "simulated-password-hash"
    )

    with pytest.raises(RuntimeError):
        workload()


def test_password_workload_verification_propagates_error(
    monkeypatch,
):
    def failing_verify_password(password, stored_hash):
        raise RuntimeError("Simulated verification failure")

    monkeypatch.setattr(
        memory_benchmark,
        "verify_password",
        failing_verify_password,
    )

    workload = create_password_verification_workload(
        "simulated-password-hash"
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated verification failure",
    ):
        workload()


def test_password_workload_reuses_stored_hash(
    monkeypatch,
):
    calls = []

    def fake_verify_password(password, stored_hash):
        calls.append(stored_hash)
        return True

    monkeypatch.setattr(
        memory_benchmark,
        "verify_password",
        fake_verify_password,
    )

    stored_hash = "simulated-password-hash"

    workload = create_password_verification_workload(
        stored_hash
    )

    for _ in range(3):
        assert workload() is True

    assert calls == [stored_hash] * 3


def test_password_workload_security_integration():
    stored_hash = password_hashing_workload()

    assert isinstance(stored_hash, str)
    assert stored_hash.startswith("$argon2id$")

    workload = create_password_verification_workload(
        stored_hash
    )

    assert workload() is True

# ============================================================
# Sequential benchmark reporting tests
# ============================================================


@pytest.fixture
def sequential_report_output(
    sequential_result,
    sequential_analysis,
    capsys,
):
    print_sequential_report(
        sequential_result,
        sequential_analysis,
    )

    captured = capsys.readouterr()

    return captured.out


def test_sequential_report_contains_workload_name(
    sequential_report_output,
    sequential_result,
):
    assert (
        sequential_result.workload_name
        in sequential_report_output
    )


def test_sequential_report_contains_iteration_count(
    sequential_report_output,
):
    assert any(
        "iteration" in line.lower()
        and line.split(":")[-1].strip() == "2"
        for line in sequential_report_output.splitlines()
    )


@pytest.mark.parametrize(
    "label, expected",
    [
        ("baseline", "25.00"),
        ("peak", "90.00"),
        ("incremental", "65.00"),
        ("final", "27.00"),
        ("residual", "2.00"),
    ],
    ids=[
        "baseline-memory",
        "peak-memory",
        "incremental-memory",
        "final-memory",
        "residual-memory",
    ],
)
def test_sequential_report_contains_memory_values(
    sequential_report_output,
    label,
    expected,
):
    assert any(
        label in line.lower()
        and expected in line
        for line in sequential_report_output.splitlines()
    )


def test_sequential_report_contains_duration_statistics(
    sequential_report_output,
):
    assert "80.000" in sequential_report_output


def test_sequential_report_contains_post_operation_growth(
    sequential_report_output,
):
    assert any(
        "growth" in line.lower()
        and "1.000" in line
        for line in sequential_report_output.splitlines()
    )


def test_sequential_report_handles_missing_sampling_statistics(
    sequential_result,
    capsys,
):
    result = SequentialBenchmarkResult(
        workload_name=sequential_result.workload_name,
        baseline_rss_bytes=sequential_result.baseline_rss_bytes,
        final_rss_bytes=sequential_result.final_rss_bytes,
        operations=sequential_result.operations,
        samples=(),
    )

    analysis = analyze_sequential_result(result)

    assert analysis.sampling_statistics is None

    print_sequential_report(result, analysis)

    captured = capsys.readouterr()

    assert result.workload_name in captured.out
    assert captured.err == ""

# ============================================================
# Memory monitor startup timeout test
# ============================================================


def test_monitor_startup_timeout(monkeypatch):
    monitor = MemoryMonitor(
        interval_seconds=0.001
    )

    def fake_wait(timeout=None):
        return False

    monkeypatch.setattr(
        monitor._ready_event,
        "wait",
        fake_wait,
    )

    with pytest.raises(
        RuntimeError,
        match="Memory monitor failed to start",
    ):
        monitor.start()

    assert monitor.is_running is False


# ============================================================
# Concurrent workload configuration tests
# ============================================================


def configure_sufficient_concurrent_memory(monkeypatch):
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            available=4096 * 1024**2,
        ),
    )


@pytest.mark.parametrize(
    "workers",
    [0, -1],
)
def test_concurrent_workload_rejects_nonpositive_workers(
    workers,
):
    with pytest.raises(ValueError, match="greater than zero"):
        run_concurrent_workload(
            workload_name="Invalid workers",
            operation=lambda: None,
            workers=workers,
        )


@pytest.mark.parametrize(
    "workers",
    [1.5, "2", None, True],
)
def test_concurrent_workload_rejects_noninteger_workers(
    workers,
):
    with pytest.raises(TypeError, match="must be an integer"):
        run_concurrent_workload(
            workload_name="Invalid workers",
            operation=lambda: None,
            workers=workers,
        )


def test_concurrent_workload_rejects_noncallable_operation():
    with pytest.raises(TypeError, match="must be callable"):
        run_concurrent_workload(
            workload_name="Invalid operation",
            operation=None,
            workers=1,
        )


@pytest.mark.parametrize(
    "option, value, expected_exception",
    [
        ("interval_seconds", 0, ValueError),
        ("interval_seconds", -0.1, ValueError),
        ("interval_seconds", float("nan"), ValueError),
        ("interval_seconds", float("inf"), ValueError),
        ("interval_seconds", None, TypeError),
        ("barrier_timeout_seconds", 0, ValueError),
        ("barrier_timeout_seconds", -1, ValueError),
        ("barrier_timeout_seconds", float("nan"), ValueError),
        ("barrier_timeout_seconds", float("inf"), ValueError),
        ("estimated_memory_per_worker_mib", 0, ValueError),
        ("estimated_memory_per_worker_mib", -1, ValueError),
        ("estimated_memory_per_worker_mib", float("nan"), ValueError),
        ("estimated_memory_per_worker_mib", float("inf"), ValueError),
        ("minimum_available_memory_mib", -1, ValueError),
        ("minimum_available_memory_mib", float("nan"), ValueError),
        ("minimum_available_memory_mib", float("inf"), ValueError),
    ],
)
def test_concurrent_workload_rejects_invalid_numeric_configuration(
    monkeypatch,
    option,
    value,
    expected_exception,
):
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: pytest.fail(
            "System memory must not be checked for invalid configuration"
        ),
    )

    with pytest.raises(expected_exception):
        run_concurrent_workload(
            workload_name="Invalid numeric configuration",
            operation=lambda: None,
            workers=1,
            **{option: value},
        )


# ============================================================
# Concurrent workload memory safety tests
# ============================================================


def test_concurrent_workload_runs_with_sufficient_memory(
    monkeypatch,
):
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            available=800 * 1024**2,
        ),
    )
    calls = []

    result = run_concurrent_workload(
        workload_name="Sufficient memory",
        operation=lambda: calls.append("called"),
        workers=2,
    )

    assert len(calls) == 2
    assert result.total_operations == 2


def test_concurrent_workload_runs_at_exact_memory_requirement(
    monkeypatch,
):
    required_memory_mib = (
        2 * 65.0
        + 512.0
    )
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            available=int(required_memory_mib * 1024**2),
        ),
    )

    result = run_concurrent_workload(
        workload_name="Exact memory requirement",
        operation=lambda: None,
        workers=2,
    )

    assert result.total_operations == 2


def test_concurrent_workload_allows_zero_memory_reserve(
    monkeypatch,
):
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            available=130 * 1024**2,
        ),
    )

    result = run_concurrent_workload(
        workload_name="Zero memory reserve",
        operation=lambda: None,
        workers=2,
        estimated_memory_per_worker_mib=65,
        minimum_available_memory_mib=0,
    )

    assert result.total_operations == 2


def test_concurrent_workload_rejects_insufficient_memory_before_starting(
    monkeypatch,
):
    available_memory_mib = 641
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        lambda: SimpleNamespace(
            available=available_memory_mib * 1024**2,
        ),
    )
    operations = []
    monitors = []
    executors = []

    def forbidden_monitor(*args, **kwargs):
        monitors.append((args, kwargs))
        raise AssertionError("Memory monitor must not start")

    def forbidden_executor(*args, **kwargs):
        executors.append((args, kwargs))
        raise AssertionError("Executor must not start")

    monkeypatch.setattr(
        memory_benchmark,
        "MemoryMonitor",
        forbidden_monitor,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        forbidden_executor,
    )

    with pytest.raises(ValueError) as error:
        run_concurrent_workload(
            workload_name="Insufficient memory",
            operation=lambda: operations.append("called"),
            workers=2,
        )

    assert operations == []
    assert monitors == []
    assert executors == []
    assert "workers=2" in str(error.value)
    assert "available=641.00 MiB" in str(error.value)
    assert "estimated workload=130.00 MiB" in str(error.value)
    assert "required reserve=512.00 MiB" in str(error.value)
    assert "total required=642.00 MiB" in str(error.value)


# ============================================================
# Concurrent workload execution tests
# ============================================================


def test_concurrent_workload_executes_single_worker(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    calls = []

    result = run_concurrent_workload(
        workload_name="Single worker",
        operation=lambda: calls.append("called"),
        workers=1,
    )

    assert calls == ["called"]
    assert isinstance(result, ConcurrentBenchmarkResult)
    assert result.batch_count == 1
    assert isinstance(result.batches[0], ConcurrentBatchMeasurement)
    assert result.batches[0].completed_operations == 1


def test_concurrent_workload_executes_one_operation_per_worker(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    calls = []
    calls_lock = threading.Lock()

    def operation():
        with calls_lock:
            calls.append(threading.get_ident())

    result = run_concurrent_workload(
        workload_name="Multiple workers",
        operation=operation,
        workers=4,
    )

    assert len(calls) == 4
    assert result.total_operations == 4
    assert result.workers == 4


def test_concurrent_workload_synchronizes_workers(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    operation_barrier = threading.Barrier(
        4,
        timeout=2,
    )

    def operation():
        operation_barrier.wait()

    result = run_concurrent_workload(
        workload_name="Synchronized workers",
        operation=operation,
        workers=4,
        barrier_timeout_seconds=3,
    )

    assert result.total_operations == 4


def test_concurrent_workload_preserves_metadata_and_timestamps(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    result = run_concurrent_workload(
        workload_name="Metadata workload",
        operation=lambda: None,
        workers=2,
    )
    batch = result.batches[0]

    assert result.workload_name == "Metadata workload"
    assert result.workers == 2
    assert result.batch_count == 1
    assert batch.batch_number == 1
    assert batch.completed_operations == 2
    assert batch.started_at_ns <= batch.finished_at_ns
    assert batch.baseline_rss_bytes == result.baseline_rss_bytes
    assert batch.final_rss_bytes == result.final_rss_bytes


def test_concurrent_workload_collects_memory_samples(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    result = run_concurrent_workload(
        workload_name="Sample collection",
        operation=lambda: None,
        workers=1,
    )

    assert result.batches[0].samples
    assert all(
        isinstance(sample, MemorySample)
        for sample in result.batches[0].samples
    )


def test_concurrent_workload_invocations_are_independent(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    first = run_concurrent_workload(
        workload_name="First invocation",
        operation=lambda: None,
        workers=1,
    )
    second = run_concurrent_workload(
        workload_name="Second invocation",
        operation=lambda: None,
        workers=1,
    )

    assert first is not second
    assert first.batches[0] is not second.batches[0]
    assert first.workload_name == "First invocation"
    assert second.workload_name == "Second invocation"


# ============================================================
# Concurrent workload failure and cleanup tests
# ============================================================


def test_concurrent_workload_propagates_worker_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    result = None

    def failing_operation():
        raise RuntimeError("Simulated concurrent worker failure")

    with pytest.raises(
        RuntimeError,
        match="Simulated concurrent worker failure",
    ):
        result = run_concurrent_workload(
            workload_name="Failing workload",
            operation=failing_operation,
            workers=2,
        )

    assert result is None


def test_concurrent_workload_surfaces_additional_worker_failures(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)

    def failing_operation():
        raise RuntimeError("Concurrent operation failed")

    with pytest.raises(
        RuntimeError,
        match="Concurrent operation failed",
    ) as error:
        run_concurrent_workload(
            workload_name="Multiple worker failures",
            operation=failing_operation,
            workers=2,
        )

    assert any(
        "Another concurrent worker also failed" in note
        for note in error.value.__notes__
    )


def test_concurrent_workload_stops_monitor_after_worker_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    stopped_monitors = []
    original_stop = MemoryMonitor.stop

    def tracked_stop(self):
        original_stop(self)
        stopped_monitors.append(self)

    monkeypatch.setattr(
        MemoryMonitor,
        "stop",
        tracked_stop,
    )

    def failing_operation():
        raise RuntimeError("Worker failure during cleanup test")

    with pytest.raises(
        RuntimeError,
        match="Worker failure during cleanup test",
    ):
        run_concurrent_workload(
            workload_name="Cleanup after worker failure",
            operation=failing_operation,
            workers=1,
        )

    assert len(stopped_monitors) == 1
    assert stopped_monitors[0].is_running is False


def test_concurrent_workload_preserves_worker_failure_when_monitor_cleanup_fails(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    original_stop = MemoryMonitor.stop

    def failing_stop(self):
        original_stop(self)
        raise OSError("Simulated monitor cleanup failure")

    monkeypatch.setattr(
        MemoryMonitor,
        "stop",
        failing_stop,
    )

    def failing_operation():
        raise RuntimeError("Primary worker failure")

    with pytest.raises(
        RuntimeError,
        match="Primary worker failure",
    ) as error:
        run_concurrent_workload(
            workload_name="Multiple failures",
            operation=failing_operation,
            workers=1,
        )

    assert any(
        "Simulated monitor cleanup failure" in note
        for note in error.value.__notes__
    )


def test_concurrent_workload_propagates_barrier_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    barriers = []

    class BrokenBarrier:
        def __init__(self, parties, timeout=None):
            self.parties = parties
            self.timeout = timeout
            self.aborted = False
            barriers.append(self)

        def wait(self):
            raise threading.BrokenBarrierError("Simulated barrier timeout")

        def abort(self):
            self.aborted = True

    monkeypatch.setattr(
        memory_benchmark.threading,
        "Barrier",
        BrokenBarrier,
    )

    with pytest.raises(
        RuntimeError,
        match="barrier was broken or timed out",
    ) as error:
        run_concurrent_workload(
            workload_name="Broken barrier",
            operation=lambda: None,
            workers=1,
            barrier_timeout_seconds=0.25,
        )

    assert isinstance(error.value.__cause__, threading.BrokenBarrierError)
    assert barriers[0].parties == 1
    assert barriers[0].timeout == pytest.approx(0.25)
    assert barriers[0].aborted is True


def test_concurrent_workload_aborts_barrier_after_partial_submission_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    real_executor = memory_benchmark.ThreadPoolExecutor
    real_barrier = threading.Barrier
    executors = []
    barriers = []
    calls = []

    class TrackingBarrier:
        def __init__(self, parties, timeout=None):
            self.barrier = real_barrier(
                parties,
                timeout=timeout,
            )
            self.aborted = False
            barriers.append(self)

        def wait(self):
            return self.barrier.wait()

        def abort(self):
            self.aborted = True
            self.barrier.abort()

    class PartialSubmissionExecutor:
        def __init__(self, max_workers):
            self.executor = real_executor(max_workers=max_workers)
            self.submit_count = 0
            self.shutdown_called = False
            self.barrier_aborted_before_shutdown = False
            executors.append(self)

        def __enter__(self):
            self.executor.__enter__()
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            self.barrier_aborted_before_shutdown = barriers[0].aborted
            result = self.executor.__exit__(
                exc_type,
                exc_value,
                traceback,
            )
            self.shutdown_called = True
            return result

        def submit(self, operation):
            self.submit_count += 1

            if self.submit_count == 2:
                raise RuntimeError("Simulated submission failure")

            return self.executor.submit(operation)

    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        PartialSubmissionExecutor,
    )
    monkeypatch.setattr(
        memory_benchmark.threading,
        "Barrier",
        TrackingBarrier,
    )

    with pytest.raises(
        RuntimeError,
        match="Simulated submission failure",
    ) as error:
        run_concurrent_workload(
            workload_name="Partial submission",
            operation=lambda: calls.append("called"),
            workers=3,
            barrier_timeout_seconds=1,
        )

    assert calls == []
    assert executors[0].submit_count == 2
    assert executors[0].barrier_aborted_before_shutdown is True
    assert executors[0].shutdown_called is True
    assert any(
        "barrier was broken or timed out" in note
        for note in error.value.__notes__
    )


def test_concurrent_workload_stops_monitor_after_startup_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    monitors = []

    class StartupFailureMonitor:
        def __init__(self, interval_seconds):
            self.interval_seconds = interval_seconds
            self.stop_called = False
            monitors.append(self)

        def start(self):
            raise OSError("Simulated monitor startup failure")

        def stop(self):
            self.stop_called = True

    monkeypatch.setattr(
        memory_benchmark,
        "MemoryMonitor",
        StartupFailureMonitor,
    )

    with pytest.raises(
        OSError,
        match="Simulated monitor startup failure",
    ):
        run_concurrent_workload(
            workload_name="Monitor startup failure",
            operation=lambda: None,
            workers=1,
        )

    assert monitors[0].stop_called is True


def test_concurrent_workload_propagates_memory_sampling_failure(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    operations = []

    def failing_capture(self):
        assert isinstance(self, MemoryMonitor)
        raise OSError("Simulated concurrent sampling failure")

    monkeypatch.setattr(
        MemoryMonitor,
        "_capture_sample",
        failing_capture,
    )

    with pytest.raises(
        RuntimeError,
        match="Memory monitoring failed",
    ) as error:
        run_concurrent_workload(
            workload_name="Memory sampling failure",
            operation=lambda: operations.append("called"),
            workers=1,
        )

    assert isinstance(error.value.__cause__, OSError)
    assert operations == []