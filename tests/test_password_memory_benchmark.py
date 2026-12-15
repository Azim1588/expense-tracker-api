"""Tests for the password memory benchmarking components."""
import ast
import benchmarks.benchmark_password_memory as memory_benchmark
import os
import statistics
import subprocess
import sys
import threading
import time
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks.benchmark_password_memory import (
    MemorySample,
    MemoryMonitor,
    OperationMeasurement,
    SequentialBenchmarkResult,
    ConcurrentBatchMeasurement,
    ConcurrentBenchmarkResult,
    DurationPercentiles,
    MemoryPredictionAnalysis,
    MemoryGrowthAnalysis,
    ConcurrentBenchmarkAnalysis,
    MemoryCapacityEstimate,
    MemoryRequirementEstimate,
    run_sequential_workload,
    run_concurrent_workload,
    run_sustained_workload,
    calculate_measurement_statistics,
    analyze_sequential_result,
    analyze_concurrent_result,
    calculate_memory_capacity,
    estimate_required_memory,
    password_hashing_workload,
    create_password_verification_workload,
    BENCHMARK_PASSWORD,
    print_sequential_report,
    format_concurrent_report,
    print_concurrent_report,
    format_memory_capacity_report,
    print_memory_capacity_report,
    format_memory_requirement_report,
    print_memory_requirement_report,
    build_argument_parser,
    main,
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


def test_concurrent_workload_propagates_monitor_stop_failure_after_success(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    state = {"monitor_stopped": False, "executor_shutdown": False}

    class StopFailureMonitor:
        def __init__(self, interval_seconds):
            self.interval_seconds = interval_seconds

        def start(self):
            return None

        def stop(self):
            state["monitor_stopped"] = True
            raise OSError("Synthetic monitor stop failure")

        @property
        def samples(self):
            return ()

    class ImmediateFuture:
        def __init__(self, operation):
            self.error = None
            try:
                operation()
            except BaseException as exc:
                self.error = exc

        def result(self):
            if self.error is not None:
                raise self.error

    class TrackingExecutor:
        def __init__(self, max_workers):
            self.max_workers = max_workers

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            state["executor_shutdown"] = True
            return False

        def submit(self, operation):
            return ImmediateFuture(operation)

    monkeypatch.setattr(
        memory_benchmark,
        "MemoryMonitor",
        StopFailureMonitor,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        TrackingExecutor,
    )
    operations = []

    with pytest.raises(OSError, match="Synthetic monitor stop failure"):
        run_concurrent_workload(
            "Monitor stop failure",
            lambda: operations.append("completed"),
            workers=1,
        )

    assert operations == ["completed"]
    assert state == {
        "monitor_stopped": True,
        "executor_shutdown": True,
    }


def test_concurrent_workload_stops_monitor_when_executor_creation_fails(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    monitors = []

    class TrackingMonitor:
        def __init__(self, interval_seconds):
            self.stopped = False
            monitors.append(self)

        def start(self):
            return None

        def stop(self):
            self.stopped = True

    def fail_executor_creation(*args, **kwargs):
        raise RuntimeError("Synthetic executor construction failure")

    monkeypatch.setattr(memory_benchmark, "MemoryMonitor", TrackingMonitor)
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        fail_executor_creation,
    )

    with pytest.raises(
        RuntimeError,
        match="Synthetic executor construction failure",
    ):
        run_concurrent_workload(
            "Executor constructor failure",
            lambda: None,
            workers=1,
        )

    assert len(monitors) == 1
    assert monitors[0].stopped is True


def test_concurrent_partial_submission_preserves_error_when_barrier_abort_fails(
    monkeypatch,
):
    configure_sufficient_concurrent_memory(monkeypatch)
    state = {"aborted": False, "monitor_stopped": False, "shutdown": False}

    class FailedMonitor:
        def __init__(self, interval_seconds):
            pass

        def start(self):
            return None

        def stop(self):
            state["monitor_stopped"] = True

    class FailedBarrier:
        def __init__(self, parties, timeout=None):
            pass

        def abort(self):
            state["aborted"] = True
            raise OSError("Synthetic barrier abort failure")

    class FailedFuture:
        def result(self):
            raise ValueError("Synthetic submitted worker failure")

    class PartialExecutor:
        def __init__(self, max_workers):
            self.submissions = 0

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc_value, traceback):
            state["shutdown"] = True
            return False

        def submit(self, operation):
            self.submissions += 1
            if self.submissions == 1:
                return FailedFuture()
            raise RuntimeError("Synthetic primary submission failure")

    monkeypatch.setattr(memory_benchmark, "MemoryMonitor", FailedMonitor)
    monkeypatch.setattr(memory_benchmark.threading, "Barrier", FailedBarrier)
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        PartialExecutor,
    )

    with pytest.raises(
        RuntimeError,
        match="Synthetic primary submission failure",
    ) as error:
        run_concurrent_workload(
            "Partial submission with cleanup failure",
            lambda: None,
            workers=2,
        )

    assert any("barrier cleanup also failed" in note.lower() for note in error.value.__notes__)
    assert any("Synthetic submitted worker failure" in note for note in error.value.__notes__)
    assert state == {
        "aborted": True,
        "monitor_stopped": True,
        "shutdown": True,
    }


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


# ============================================================
# Sustained workload test doubles and tests
# ============================================================


def configure_sustained_doubles(
    monkeypatch,
    *,
    available_mib=(4096,),
    rss_values=(100,),
    barrier_failures=(),
    barrier_abort_failures=(),
    monitor_start_failures=(),
    monitor_stop_failures=(),
    fail_submit_at=None,
    fail_shutdown=False,
):
    state = {
        "available_checks": [],
        "barriers": [],
        "executors": [],
        "monitors": [],
        "process_ids": [],
    }

    class FakeProcess:
        def __init__(self):
            self.rss_index = 0

        def memory_info(self):
            index = min(self.rss_index, len(rss_values) - 1)
            self.rss_index += 1
            return SimpleNamespace(rss=rss_values[index])

    class FakeBarrier:
        def __init__(self, parties, timeout=None):
            self.parties = parties
            self.timeout = timeout
            self.aborted = False
            self.index = len(state["barriers"]) + 1
            state["barriers"].append(self)

        def wait(self):
            if self.index in barrier_failures:
                raise threading.BrokenBarrierError(
                    "Simulated sustained barrier failure"
                )

        def abort(self):
            self.aborted = True
            if self.index in barrier_abort_failures:
                raise OSError("Simulated sustained barrier abort failure")

    class FakeMonitor:
        def __init__(self, interval_seconds):
            self.interval_seconds = interval_seconds
            self.index = len(state["monitors"]) + 1
            self.started = False
            self.stopped = False
            self._samples = (
                MemorySample(
                    timestamp_ns=self.index,
                    rss_bytes=100 + self.index,
                ),
            )
            state["monitors"].append(self)

        def start(self):
            self.started = True
            if self.index in monitor_start_failures:
                raise OSError("Simulated sustained monitor startup failure")

        def stop(self):
            self.stopped = True
            if self.index in monitor_stop_failures:
                raise OSError("Simulated sustained monitor stop failure")

        @property
        def samples(self):
            return self._samples

    class FakeFuture:
        def __init__(self, operation=None):
            self.error = None
            self.value = None
            if operation is not None:
                try:
                    self.value = operation()
                except BaseException as exc:
                    self.error = exc

        def result(self):
            if self.error is not None:
                raise self.error
            return self.value

    class FakeExecutor:
        def __init__(self, max_workers):
            self.max_workers = max_workers
            self.submit_count = 0
            self.shutdown_called = False
            state["executors"].append(self)

        def submit(self, operation):
            self.submit_count += 1
            if self.submit_count == fail_submit_at:
                raise RuntimeError("Simulated sustained submission failure")
            return FakeFuture(operation)

        def shutdown(self, wait=True):
            self.shutdown_called = True
            self.shutdown_wait = wait
            if fail_shutdown:
                raise OSError("Simulated sustained executor shutdown failure")

    available_values = tuple(available_mib)
    available_index = 0

    def fake_virtual_memory():
        nonlocal available_index
        index = min(available_index, len(available_values) - 1)
        available_index += 1
        available = available_values[index]
        state["available_checks"].append(available)
        return SimpleNamespace(available=available * 1024**2)

    def fake_process(pid):
        state["process_ids"].append(pid)
        return FakeProcess()

    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        fake_virtual_memory,
    )
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "Process",
        fake_process,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        FakeExecutor,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "MemoryMonitor",
        FakeMonitor,
    )
    monkeypatch.setattr(
        memory_benchmark.threading,
        "Barrier",
        FakeBarrier,
    )

    return state


@pytest.mark.parametrize(
    "batches",
    [0, -1],
)
def test_sustained_workload_rejects_nonpositive_batches_before_resources(
    monkeypatch,
    batches,
):
    state = configure_sustained_doubles(monkeypatch)

    with pytest.raises(ValueError, match="Batch count must be greater"):
        run_sustained_workload(
            "Invalid batches",
            lambda: None,
            workers=1,
            batches=batches,
        )

    assert state["available_checks"] == []
    assert state["executors"] == []
    assert state["monitors"] == []


@pytest.mark.parametrize(
    "batches",
    [True, False, 1.5, "2", None],
)
def test_sustained_workload_rejects_noninteger_batches(
    monkeypatch,
    batches,
):
    state = configure_sustained_doubles(monkeypatch)

    with pytest.raises(TypeError, match="Batch count must be an integer"):
        run_sustained_workload(
            "Invalid batches",
            lambda: None,
            workers=1,
            batches=batches,
        )

    assert state["available_checks"] == []
    assert state["executors"] == []


@pytest.mark.parametrize(
    "recovery_seconds, exception",
    [
        (-0.1, ValueError),
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        (True, TypeError),
    ],
)
def test_sustained_workload_rejects_invalid_recovery_duration(
    monkeypatch,
    recovery_seconds,
    exception,
):
    state = configure_sustained_doubles(monkeypatch)

    with pytest.raises(exception, match="Recovery duration"):
        run_sustained_workload(
            "Invalid recovery",
            lambda: None,
            workers=1,
            batches=1,
            recovery_seconds=recovery_seconds,
        )

    assert state["available_checks"] == []
    assert state["executors"] == []


def test_sustained_workload_reuses_one_executor_and_measures_each_batch(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        rss_values=(100, 110, 120, 130, 140, 150, 160, 170),
    )
    sleeps = []
    operations = []
    monkeypatch.setattr(
        memory_benchmark.time,
        "sleep",
        sleeps.append,
    )

    result = run_sustained_workload(
        workload_name="Three batches",
        operation=lambda: operations.append("completed"),
        workers=2,
        batches=3,
        recovery_seconds=0.25,
    )

    assert isinstance(result, ConcurrentBenchmarkResult)
    assert result.workload_name == "Three batches"
    assert result.workers == 2
    assert result.batch_count == 3
    assert result.total_operations == 6
    assert [batch.batch_number for batch in result.batches] == [1, 2, 3]
    assert [batch.completed_operations for batch in result.batches] == [2] * 3
    assert [batch.baseline_rss_bytes for batch in result.batches] == [
        110,
        130,
        150,
    ]
    assert [batch.final_rss_bytes for batch in result.batches] == [
        120,
        140,
        160,
    ]
    assert result.baseline_rss_bytes == 100
    assert result.final_rss_bytes == 170
    assert all(
        batch.started_at_ns <= batch.finished_at_ns
        for batch in result.batches
    )
    assert all(
        isinstance(sample, MemorySample)
        for batch in result.batches
        for sample in batch.samples
    )
    assert operations == ["completed"] * 6
    assert len(state["executors"]) == 1
    executor = state["executors"][0]
    assert executor.max_workers == 2
    assert executor.submit_count == 6
    assert executor.shutdown_called is True
    assert executor.shutdown_wait is True
    assert len(state["monitors"]) == 3
    assert all(monitor.started and monitor.stopped for monitor in state["monitors"])
    assert len(state["barriers"]) == 3
    assert all(barrier.parties == 2 for barrier in state["barriers"])
    assert sleeps == [0.25, 0.25]
    assert len(state["available_checks"]) == 4
    assert result.total_batch_duration_ms == sum(
        batch.duration_ms for batch in result.batches
    )


def test_sustained_workload_synchronizes_workers_across_batches(
    monkeypatch,
):
    real_executor = memory_benchmark.ThreadPoolExecutor
    real_barrier = threading.Barrier
    state = configure_sustained_doubles(monkeypatch)
    thread_ids = []
    thread_ids_lock = threading.Lock()
    operation_barrier = real_barrier(2, timeout=2)

    class TrackingExecutor:
        def __init__(self, max_workers):
            self.executor = real_executor(max_workers=max_workers)
            self.max_workers = max_workers
            self.submit_count = 0
            self.shutdown_called = False
            state["executors"].append(self)

        def submit(self, operation):
            self.submit_count += 1
            return self.executor.submit(operation)

        def shutdown(self, wait=True):
            self.shutdown_called = True
            self.executor.shutdown(wait=wait)

    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        TrackingExecutor,
    )

    def operation():
        operation_barrier.wait()
        with thread_ids_lock:
            thread_ids.append(threading.get_ident())

    result = run_sustained_workload(
        "Synchronized sustained batches",
        operation,
        workers=2,
        batches=2,
        recovery_seconds=0,
    )

    assert result.total_operations == 4
    assert len(thread_ids) == 4
    assert len(set(thread_ids)) == 2
    assert len(state["executors"]) == 1
    assert state["executors"][0].submit_count == 4
    assert state["executors"][0].shutdown_called is True
    assert len(state["barriers"]) == 2


def test_sustained_workload_supports_one_batch_and_zero_recovery(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch)
    sleeps = []
    monkeypatch.setattr(
        memory_benchmark.time,
        "sleep",
        sleeps.append,
    )

    result = run_sustained_workload(
        workload_name="Single sustained batch",
        operation=lambda: None,
        workers=1,
        batches=1,
        recovery_seconds=0,
    )

    assert result.batch_count == 1
    assert result.total_operations == 1
    assert sleeps == []
    assert len(state["executors"]) == 1
    assert len(state["monitors"]) == 1
    assert len(state["barriers"]) == 1


def test_sustained_workload_invocations_use_independent_resources(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch)

    first = run_sustained_workload("First", lambda: None, 1, 1)
    second = run_sustained_workload("Second", lambda: None, 1, 1)

    assert first is not second
    assert first.batches[0] is not second.batches[0]
    assert first.workload_name == "First"
    assert second.workload_name == "Second"
    assert len(state["executors"]) == 2
    assert all(executor.shutdown_called for executor in state["executors"])


def test_sustained_workload_rejects_initially_insufficient_memory(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        available_mib=(641,),
    )

    with pytest.raises(ValueError, match="Insufficient available system memory"):
        run_sustained_workload(
            "Insufficient memory",
            lambda: None,
            workers=2,
            batches=2,
        )

    assert state["available_checks"] == [641]
    assert state["executors"] == []
    assert state["monitors"] == []


def test_sustained_workload_rechecks_memory_before_each_batch(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        available_mib=(800, 800, 641),
    )
    operations = []

    with pytest.raises(ValueError, match="Insufficient available system memory"):
        run_sustained_workload(
            "Memory falls between batches",
            lambda: operations.append("called"),
            workers=2,
            batches=3,
        )

    assert operations == ["called", "called"]
    assert state["available_checks"] == [800, 800, 641]
    assert len(state["monitors"]) == 1
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True
    assert len(state["barriers"]) == 1


@pytest.mark.parametrize(
    "failure_at, expected_monitors, expected_sleeps",
    [
        (1, 1, 0),
        (2, 2, 1),
    ],
)
def test_sustained_workload_propagates_worker_failure_and_cleans_up(
    monkeypatch,
    failure_at,
    expected_monitors,
    expected_sleeps,
):
    state = configure_sustained_doubles(monkeypatch)
    calls = []
    sleeps = []
    monkeypatch.setattr(
        memory_benchmark.time,
        "sleep",
        sleeps.append,
    )

    def operation():
        calls.append(None)
        if len(calls) == failure_at:
            raise RuntimeError("Sustained worker failed")

    with pytest.raises(RuntimeError, match="Sustained worker failed"):
        run_sustained_workload(
            "Worker failure",
            operation,
            workers=1,
            batches=3,
        )

    assert len(calls) == failure_at
    assert len(state["monitors"]) == expected_monitors
    assert all(monitor.stopped for monitor in state["monitors"])
    assert state["executors"][0].shutdown_called is True
    assert len(sleeps) == expected_sleeps


def test_sustained_workload_cleans_up_after_monitor_start_failure(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        monitor_start_failures=(1,),
    )

    with pytest.raises(OSError, match="monitor startup failure"):
        run_sustained_workload(
            "Monitor startup failure",
            lambda: None,
            workers=1,
            batches=2,
        )

    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True
    assert state["barriers"][0].aborted is False


def test_sustained_workload_aborts_failed_barrier_and_stops_monitor(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        barrier_failures=(1,),
    )
    operations = []

    with pytest.raises(RuntimeError, match="barrier was broken or timed out"):
        run_sustained_workload(
            "Barrier failure",
            lambda: operations.append("called"),
            workers=1,
            batches=1,
        )

    assert operations == []
    assert state["barriers"][0].aborted is True
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


def test_sustained_workload_cleans_up_after_partial_submission_failure(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        fail_submit_at=2,
    )

    with pytest.raises(RuntimeError, match="sustained submission failure"):
        run_sustained_workload(
            "Submission failure",
            lambda: None,
            workers=2,
            batches=2,
        )

    assert state["executors"][0].submit_count == 2
    assert state["barriers"][0].aborted is True
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


def test_sustained_workload_propagates_later_monitor_failure(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        monitor_stop_failures=(2,),
    )
    operations = []

    with pytest.raises(OSError, match="monitor stop failure"):
        run_sustained_workload(
            "Later monitor failure",
            lambda: operations.append("called"),
            workers=1,
            batches=3,
        )

    assert operations == ["called", "called"]
    assert len(state["monitors"]) == 2
    assert all(monitor.stopped for monitor in state["monitors"])
    assert state["executors"][0].shutdown_called is True


def test_sustained_workload_cleans_up_when_recovery_is_interrupted(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch)
    operations = []
    recovery_intervals = []

    def interrupt_recovery(seconds):
        recovery_intervals.append(seconds)
        raise KeyboardInterrupt("Recovery interrupted")

    monkeypatch.setattr(
        memory_benchmark.time,
        "sleep",
        interrupt_recovery,
    )

    with pytest.raises(KeyboardInterrupt, match="Recovery interrupted"):
        run_sustained_workload(
            "Interrupted recovery",
            lambda: operations.append("called"),
            workers=1,
            batches=2,
        )

    assert operations == ["called"]
    assert recovery_intervals == [0.5]
    assert state["monitors"][0].stopped is True
    assert len(state["monitors"]) == 1
    assert state["executors"][0].shutdown_called is True


def test_sustained_workload_preserves_execution_error_during_cleanup(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        monitor_stop_failures=(1,),
        fail_shutdown=True,
    )

    def fail_operation():
        raise ValueError("Primary sustained execution error")

    with pytest.raises(
        ValueError,
        match="Primary sustained execution error",
    ) as error:
        run_sustained_workload(
            "Cleanup failures",
            fail_operation,
            workers=1,
            batches=1,
        )

    assert any(
        "Simulated sustained monitor stop failure" in note
        for note in error.value.__notes__
    )
    assert any(
        "Simulated sustained executor shutdown failure" in note
        for note in error.value.__notes__
    )
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


def test_sustained_workload_propagates_shutdown_failure_after_success(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch, fail_shutdown=True)

    with pytest.raises(OSError, match="executor shutdown failure"):
        run_sustained_workload(
            "Shutdown failure",
            lambda: None,
            workers=1,
            batches=1,
        )

    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


def test_sustained_executor_construction_failure_creates_no_resources(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch)

    def fail_executor_creation(*args, **kwargs):
        raise RuntimeError("Synthetic sustained executor construction failure")

    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        fail_executor_creation,
    )

    with pytest.raises(
        RuntimeError,
        match="Synthetic sustained executor construction failure",
    ):
        run_sustained_workload(
            "Executor constructor failure",
            lambda: None,
            workers=1,
            batches=2,
        )

    assert state["executors"] == []
    assert state["monitors"] == []


def test_sustained_workload_retains_multiple_worker_failures(
    monkeypatch,
):
    state = configure_sustained_doubles(monkeypatch)
    calls = []

    def fail_each_worker():
        calls.append(len(calls) + 1)
        raise RuntimeError(f"Synthetic worker {calls[-1]} failure")

    with pytest.raises(
        RuntimeError,
        match="Synthetic worker 1 failure",
    ) as error:
        run_sustained_workload(
            "Multiple worker failures",
            fail_each_worker,
            workers=3,
            batches=4,
        )

    assert calls == [1, 2, 3]
    assert len(state["barriers"]) == 1
    assert state["barriers"][0].aborted is True
    assert any("Synthetic worker 2 failure" in note for note in error.value.__notes__)
    assert any("Synthetic worker 3 failure" in note for note in error.value.__notes__)
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


def test_partial_submission_preserves_primary_and_secondary_failures(
    monkeypatch,
):
    state = configure_sustained_doubles(
        monkeypatch,
        fail_submit_at=2,
        barrier_abort_failures=(1,),
    )

    def fail_submitted_worker():
        raise ValueError("Synthetic submitted worker failure")

    with pytest.raises(
        RuntimeError,
        match="sustained submission failure",
    ) as error:
        run_sustained_workload(
            "Partial submission",
            fail_submitted_worker,
            workers=2,
            batches=3,
        )

    notes = error.value.__notes__
    assert any("barrier cleanup also failed" in note.lower() for note in notes)
    assert any("Synthetic submitted worker failure" in note for note in notes)
    assert state["barriers"][0].aborted is True
    assert len(state["barriers"]) == 1
    assert state["monitors"][0].stopped is True
    assert state["executors"][0].shutdown_called is True


# ============================================================
# Concurrent statistical analysis tests
# ============================================================


def make_analysis_batch(
    batch_number,
    duration_ms,
    baseline_mib,
    final_mib,
    sample_points=(),
    completed_operations=1,
):
    start_ns = batch_number * 1_000_000_000
    return ConcurrentBatchMeasurement(
        batch_number=batch_number,
        completed_operations=completed_operations,
        started_at_ns=start_ns,
        finished_at_ns=start_ns + int(duration_ms * 1_000_000),
        baseline_rss_bytes=baseline_mib * 1024**2,
        final_rss_bytes=final_mib * 1024**2,
        samples=tuple(
            MemorySample(
                timestamp_ns=(
                    start_ns + int(offset_ms * 1_000_000)
                ),
                rss_bytes=rss_mib * 1024**2,
            )
            for offset_ms, rss_mib in sample_points
        ),
    )


def make_analysis_result(
    batches,
    *,
    workers=2,
    baseline_mib=90,
    final_mib=95,
):
    return ConcurrentBenchmarkResult(
        workload_name="Synthetic analysis",
        workers=workers,
        baseline_rss_bytes=baseline_mib * 1024**2,
        final_rss_bytes=final_mib * 1024**2,
        batches=tuple(batches),
    )


@pytest.fixture
def concurrent_analysis_result():
    return make_analysis_result(
        [
            make_analysis_batch(
                1,
                300,
                100,
                101,
                sample_points=((10, 120), (11, 130)),
                completed_operations=2,
            ),
            make_analysis_batch(
                2,
                100,
                110,
                108,
                sample_points=((20, 150), (23, 140)),
                completed_operations=3,
            ),
            make_analysis_batch(
                3,
                200,
                120,
                125,
                sample_points=((30, 155), (31, 158), (35, 160)),
                completed_operations=7,
            ),
        ],
    )


def test_concurrent_analysis_returns_immutable_slotted_models(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    assert isinstance(analysis, ConcurrentBenchmarkAnalysis)
    assert isinstance(analysis.duration_percentiles, DurationPercentiles)
    assert isinstance(analysis.memory_prediction, MemoryPredictionAnalysis)
    assert isinstance(analysis.memory_growth, MemoryGrowthAnalysis)

    for model in (
        analysis,
        analysis.duration_percentiles,
        analysis.memory_prediction,
        analysis.memory_growth,
    ):
        assert not hasattr(model, "__dict__")

    with pytest.raises(FrozenInstanceError):
        analysis.batch_count = 0

    with pytest.raises(FrozenInstanceError):
        analysis.duration_percentiles.p50 = 0

    with pytest.raises(FrozenInstanceError):
        analysis.memory_prediction.expected_batch_memory_mib = 0

    with pytest.raises(FrozenInstanceError):
        analysis.memory_growth.baseline_growth_mib = 0


def test_concurrent_analysis_calculates_memory_statistics(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    assert analysis.batch_count == 3
    assert analysis.total_operations == 12

    baseline = analysis.baseline_rss_statistics
    assert baseline.count == 3
    assert baseline.minimum == pytest.approx(100)
    assert baseline.maximum == pytest.approx(120)
    assert baseline.mean == pytest.approx(110)
    assert baseline.median == pytest.approx(110)
    assert baseline.standard_deviation == pytest.approx(
        statistics.pstdev([100, 110, 120])
    )

    peak = analysis.peak_rss_statistics
    assert peak.minimum == pytest.approx(130)
    assert peak.maximum == pytest.approx(160)
    assert peak.mean == pytest.approx(440 / 3)

    final = analysis.final_rss_statistics
    assert final.minimum == pytest.approx(101)
    assert final.maximum == pytest.approx(125)
    assert final.median == pytest.approx(108)

    incremental = analysis.incremental_rss_statistics
    assert incremental.minimum == pytest.approx(30)
    assert incremental.maximum == pytest.approx(40)
    assert incremental.mean == pytest.approx(110 / 3)

    residual = analysis.residual_rss_statistics
    assert residual.minimum == pytest.approx(-2)
    assert residual.maximum == pytest.approx(5)
    assert residual.mean == pytest.approx(4 / 3)
    assert residual.median == pytest.approx(1)


@pytest.mark.parametrize(
    "final_mib, expected_residual",
    [
        (102, 2),
        (98, -2),
        (100, 0),
    ],
    ids=["positive", "negative", "zero"],
)
def test_concurrent_analysis_preserves_residual_memory_sign(
    final_mib,
    expected_residual,
):
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                final_mib,
                sample_points=((10, 110),),
            ),
        ],
        baseline_mib=100,
        final_mib=final_mib,
    )

    analysis = analyze_concurrent_result(result)

    assert analysis.residual_rss_statistics.mean == pytest.approx(
        expected_residual
    )


@pytest.mark.parametrize(
    "durations, expected",
    [
        ([250], (250, 250, 250)),
        ([10, 20], (15, 19.5, 19.9)),
        ([300, 100, 200], (200, 290, 298)),
        ([100, 100, 300], (100, 280, 296)),
        ([50, 10, 40, 20, 30], (30, 48, 49.6)),
    ],
    ids=[
        "single",
        "two-interpolated",
        "unsorted",
        "repeated",
        "exact-and-interpolated-positions",
    ],
)
def test_concurrent_analysis_calculates_linear_duration_percentiles(
    durations,
    expected,
):
    batches = [
        make_analysis_batch(
            index,
            duration,
            100,
            100,
        )
        for index, duration in enumerate(durations, start=1)
    ]

    analysis = analyze_concurrent_result(make_analysis_result(batches))

    assert analysis.duration_percentiles.p50 == pytest.approx(expected[0])
    assert analysis.duration_percentiles.p95 == pytest.approx(expected[1])
    assert analysis.duration_percentiles.p99 == pytest.approx(expected[2])
    duration_statistics = analysis.duration_statistics
    assert duration_statistics.count == len(durations)
    assert duration_statistics.minimum == pytest.approx(min(durations))
    assert duration_statistics.maximum == pytest.approx(max(durations))
    assert duration_statistics.mean == pytest.approx(
        statistics.mean(durations)
    )
    assert duration_statistics.median == pytest.approx(
        statistics.median(durations)
    )
    assert duration_statistics.standard_deviation == pytest.approx(
        statistics.pstdev(durations)
    )


def test_concurrent_analysis_calculates_individual_and_aggregate_throughput(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    batch_throughput = [
        2 / 0.3,
        3 / 0.1,
        7 / 0.2,
    ]
    assert analysis.throughput_statistics.count == 3
    assert analysis.throughput_statistics.minimum == pytest.approx(
        min(batch_throughput)
    )
    assert analysis.throughput_statistics.maximum == pytest.approx(
        max(batch_throughput)
    )
    assert analysis.throughput_statistics.mean == pytest.approx(
        statistics.mean(batch_throughput)
    )
    assert analysis.active_batch_throughput == pytest.approx(20)
    assert analysis.active_batch_throughput != pytest.approx(
        analysis.throughput_statistics.mean
    )


def test_concurrent_analysis_zero_durations_have_zero_throughput():
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                0,
                100,
                100,
                completed_operations=2,
            ),
            make_analysis_batch(
                2,
                0,
                100,
                100,
                completed_operations=3,
            ),
        ],
    )

    analysis = analyze_concurrent_result(result)

    assert analysis.duration_statistics.mean == 0
    assert analysis.duration_percentiles == DurationPercentiles(0, 0, 0)
    assert analysis.throughput_statistics.mean == 0
    assert analysis.active_batch_throughput == 0


def test_concurrent_analysis_accepts_zero_completed_operations():
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                100,
                completed_operations=0,
            ),
        ],
    )

    analysis = analyze_concurrent_result(result)

    assert analysis.total_operations == 0
    assert analysis.throughput_statistics.mean == 0
    assert analysis.active_batch_throughput == 0


def test_concurrent_analysis_predicts_memory_and_signed_error(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)
    prediction = analysis.memory_prediction
    mean_observed = 110 / 3
    expected = 2 * 64
    error = mean_observed - expected

    assert prediction.expected_memory_per_worker_mib == 64
    assert prediction.expected_batch_memory_mib == expected
    assert prediction.mean_observed_batch_memory_mib == pytest.approx(
        mean_observed
    )
    assert prediction.mean_observed_memory_per_worker_mib == pytest.approx(
        mean_observed / 2
    )
    assert prediction.signed_prediction_error_mib == pytest.approx(error)
    assert prediction.absolute_prediction_error_mib == pytest.approx(abs(error))
    assert prediction.percentage_prediction_error == pytest.approx(
        abs(error) / expected * 100
    )


@pytest.mark.parametrize(
    "observed_mib, expected_per_worker, expected_signed_error",
    [
        (140, 50, 40),
        (60, 50, -40),
    ],
    ids=["positive-error", "negative-error"],
)
def test_concurrent_analysis_prediction_error_sign_and_custom_expectation(
    observed_mib,
    expected_per_worker,
    expected_signed_error,
):
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                100,
                sample_points=((10, 100 + observed_mib),),
            ),
        ],
        workers=2,
    )

    prediction = analyze_concurrent_result(
        result,
        expected_memory_per_worker_mib=expected_per_worker,
    ).memory_prediction

    assert prediction.expected_memory_per_worker_mib == expected_per_worker
    assert prediction.expected_batch_memory_mib == 2 * expected_per_worker
    assert prediction.mean_observed_batch_memory_mib == pytest.approx(
        observed_mib
    )
    assert prediction.signed_prediction_error_mib == pytest.approx(
        expected_signed_error
    )
    assert prediction.absolute_prediction_error_mib == pytest.approx(
        abs(expected_signed_error)
    )
    assert prediction.percentage_prediction_error == pytest.approx(40)


def test_concurrent_analysis_memory_prediction_exact_match():
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                100,
                sample_points=((10, 228),),
                completed_operations=2,
            ),
        ],
        workers=2,
    )

    prediction = analyze_concurrent_result(result).memory_prediction

    assert prediction.expected_batch_memory_mib == pytest.approx(128)
    assert prediction.mean_observed_batch_memory_mib == pytest.approx(128)
    assert prediction.signed_prediction_error_mib == pytest.approx(0)
    assert prediction.absolute_prediction_error_mib == pytest.approx(0)
    assert prediction.percentage_prediction_error == pytest.approx(0)


@pytest.mark.parametrize(
    "expected_memory",
    [0, -1, float("nan"), float("inf")],
)
def test_concurrent_analysis_rejects_invalid_expected_memory(
    expected_memory,
):
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 100, 100)]
    )

    with pytest.raises(ValueError, match="Expected memory per worker"):
        analyze_concurrent_result(
            result,
            expected_memory_per_worker_mib=expected_memory,
        )


def test_concurrent_analysis_rejects_non_numeric_expected_memory():
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 100, 100)]
    )

    with pytest.raises(TypeError, match="Expected memory per worker"):
        analyze_concurrent_result(
            result,
            expected_memory_per_worker_mib=True,
        )


def test_concurrent_analysis_rejects_nonfinite_expected_batch_memory():
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 100, 100)],
        workers=10**1000,
    )

    with pytest.raises(ValueError, match="Expected batch memory must be finite"):
        analyze_concurrent_result(result)


@pytest.mark.parametrize(
    "baseline_first, baseline_last, final_first, final_last",
    [
        (100, 120, 101, 105),
        (120, 100, 105, 101),
        (100, 100, 101, 101),
    ],
    ids=["increasing", "decreasing", "stable"],
)
def test_concurrent_analysis_calculates_memory_growth(
    baseline_first,
    baseline_last,
    final_first,
    final_last,
):
    result = make_analysis_result(
        [
            make_analysis_batch(1, 100, baseline_first, final_first),
            make_analysis_batch(2, 100, baseline_last, final_last),
        ],
        baseline_mib=100,
        final_mib=98,
    )

    growth = analyze_concurrent_result(result).memory_growth

    assert growth.first_batch_baseline_mib == baseline_first
    assert growth.last_batch_baseline_mib == baseline_last
    assert growth.baseline_growth_mib == baseline_last - baseline_first
    assert growth.first_batch_final_mib == final_first
    assert growth.last_batch_final_mib == final_last
    assert growth.final_rss_growth_mib == final_last - final_first
    assert growth.experiment_residual_mib == -2


def test_concurrent_analysis_single_batch_growth_is_zero():
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 105, 107)],
        baseline_mib=105,
        final_mib=102,
    )

    growth = analyze_concurrent_result(result).memory_growth

    assert growth.baseline_growth_mib == 0
    assert growth.final_rss_growth_mib == 0
    assert growth.experiment_residual_mib == -3


@pytest.mark.parametrize(
    "experiment_final_mib, expected_residual_mib",
    [
        (102, 2),
        (100, 0),
        (98, -2),
    ],
    ids=["positive", "zero", "negative"],
)
def test_concurrent_analysis_preserves_experiment_residual_sign(
    experiment_final_mib,
    expected_residual_mib,
):
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 100, 100)],
        baseline_mib=100,
        final_mib=experiment_final_mib,
    )

    growth = analyze_concurrent_result(result).memory_growth

    assert growth.experiment_residual_mib == expected_residual_mib


def test_concurrent_analysis_sampling_intervals_exclude_batch_gaps(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)
    sampling = analysis.sampling_statistics

    assert analysis.total_memory_samples == 7
    assert sampling is not None
    assert sampling.count == 4
    assert sampling.minimum == pytest.approx(1)
    assert sampling.maximum == pytest.approx(4)
    assert sampling.mean == pytest.approx(2.25)
    assert sampling.median == pytest.approx(2)
    assert sampling.standard_deviation == pytest.approx(
        statistics.pstdev([1, 3, 1, 4])
    )


@pytest.mark.parametrize(
    "sample_points",
    [
        (),
        ((10, 120),),
    ],
    ids=["empty", "one-sample-per-batch"],
)
def test_concurrent_analysis_returns_no_sampling_statistics_without_pairs(
    sample_points,
):
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                100,
                sample_points=sample_points,
            ),
            make_analysis_batch(
                2,
                100,
                100,
                100,
                sample_points=sample_points,
            ),
        ],
    )

    analysis = analyze_concurrent_result(result)

    assert analysis.sampling_statistics is None
    assert analysis.total_memory_samples == 2 * len(sample_points)


def test_concurrent_analysis_rejects_decreasing_sample_timestamps(
    concurrent_analysis_result,
):
    first_batch = concurrent_analysis_result.batches[0]
    invalid_batch = replace(
        first_batch,
        samples=tuple(reversed(first_batch.samples)),
    )
    result = replace(
        concurrent_analysis_result,
        batches=(invalid_batch, *concurrent_analysis_result.batches[1:]),
    )

    with pytest.raises(ValueError, match="timestamps.*nondecreasing"):
        analyze_concurrent_result(result)


def test_concurrent_analysis_accepts_equal_sample_timestamps():
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                100,
                sample_points=((10, 120), (10, 125)),
            ),
        ],
    )

    sampling = analyze_concurrent_result(result).sampling_statistics

    assert sampling is not None
    assert sampling.count == 1
    assert sampling.mean == 0


@pytest.mark.parametrize(
    "workers, exception",
    [
        (0, ValueError),
        (-1, ValueError),
        (True, TypeError),
        (1.5, TypeError),
        ("2", TypeError),
    ],
)
def test_concurrent_analysis_validates_worker_count(
    concurrent_analysis_result,
    workers,
    exception,
):
    result = replace(concurrent_analysis_result, workers=workers)

    with pytest.raises(exception, match="Worker count"):
        analyze_concurrent_result(result)


def test_concurrent_analysis_requires_a_result_with_batches():
    with pytest.raises(TypeError, match="ConcurrentBenchmarkResult"):
        analyze_concurrent_result(None)

    result = make_analysis_result([])
    with pytest.raises(ValueError, match="At least one completed batch"):
        analyze_concurrent_result(result)


@pytest.mark.parametrize(
    "completed_operations, exception",
    [
        (-1, ValueError),
        (True, TypeError),
        (1.5, TypeError),
    ],
)
def test_concurrent_analysis_validates_completed_operation_counts(
    concurrent_analysis_result,
    completed_operations,
    exception,
):
    invalid_batch = replace(
        concurrent_analysis_result.batches[0],
        completed_operations=completed_operations,
    )
    result = replace(
        concurrent_analysis_result,
        batches=(invalid_batch, *concurrent_analysis_result.batches[1:]),
    )

    with pytest.raises(exception, match="Completed operations"):
        analyze_concurrent_result(result)


@pytest.mark.parametrize(
    "started_at_ns, finished_at_ns",
    [
        (100, 99),
        (0, float("nan")),
    ],
    ids=["negative", "non-finite"],
)
def test_concurrent_analysis_rejects_invalid_batch_duration(
    started_at_ns,
    finished_at_ns,
):
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=1,
        started_at_ns=started_at_ns,
        finished_at_ns=finished_at_ns,
        baseline_rss_bytes=100 * 1024**2,
        final_rss_bytes=100 * 1024**2,
        samples=(),
    )

    with pytest.raises(ValueError, match="Duration.*nonnegative"):
        analyze_concurrent_result(make_analysis_result([batch]))


def test_concurrent_analysis_rejects_non_numeric_duration():
    batch = ConcurrentBatchMeasurement(
        batch_number=1,
        completed_operations=1,
        started_at_ns="invalid",
        finished_at_ns=1,
        baseline_rss_bytes=100 * 1024**2,
        final_rss_bytes=100 * 1024**2,
        samples=(),
    )

    with pytest.raises(TypeError, match="Duration.*numeric"):
        analyze_concurrent_result(make_analysis_result([batch]))


@pytest.mark.parametrize(
    "timestamp",
    [1.5, True],
    ids=["float", "boolean"],
)
def test_concurrent_analysis_rejects_non_integer_sample_timestamps(
    timestamp,
):
    batch = make_analysis_batch(
        1,
        100,
        100,
        101,
        sample_points=((1, 120),),
    )
    invalid_sample = replace(batch.samples[0], timestamp_ns=timestamp)
    result = make_analysis_result(
        [replace(batch, samples=(invalid_sample,))],
    )

    with pytest.raises(TypeError, match="timestamps must be integers"):
        analyze_concurrent_result(result)


def test_concurrent_analysis_rejects_non_finite_derived_batch_memory():
    result = make_analysis_result(
        [make_analysis_batch(1, 100, 100, 101)],
        workers=2,
    )

    with pytest.raises(ValueError, match="Expected batch memory must be finite"):
        analyze_concurrent_result(
            result,
            expected_memory_per_worker_mib=1e308,
        )


def test_huge_integer_configuration_is_rejected_before_resource_creation(
    monkeypatch,
):
    def unexpected_resource(*args, **kwargs):
        pytest.fail("A resource was created before numeric validation.")

    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        unexpected_resource,
    )
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "Process",
        unexpected_resource,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "MemoryMonitor",
        unexpected_resource,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "ThreadPoolExecutor",
        unexpected_resource,
    )

    with pytest.raises(ValueError, match="Estimated memory per worker"):
        run_concurrent_workload(
            "Huge integer configuration",
            lambda: None,
            workers=1,
            estimated_memory_per_worker_mib=10**1000,
        )


def test_concurrent_analysis_does_not_mutate_input_or_cache_results(
    concurrent_analysis_result,
):
    original_batches = concurrent_analysis_result.batches
    original_measurements = tuple(
        (
            batch.started_at_ns,
            batch.finished_at_ns,
            batch.baseline_rss_bytes,
            batch.final_rss_bytes,
            batch.samples,
        )
        for batch in original_batches
    )

    first = analyze_concurrent_result(concurrent_analysis_result)
    second = analyze_concurrent_result(concurrent_analysis_result)

    assert first == second
    assert first is not second
    assert concurrent_analysis_result.batches is original_batches
    assert tuple(
        (
            batch.started_at_ns,
            batch.finished_at_ns,
            batch.baseline_rss_bytes,
            batch.final_rss_bytes,
            batch.samples,
        )
        for batch in concurrent_analysis_result.batches
    ) == original_measurements


# ============================================================
# Memory capacity planning tests
# ============================================================


def invoke_capacity_calculation(
    direction,
    *,
    container_memory_mib=512,
    desired_concurrent_operations=4,
    baseline_memory_mib=150,
    memory_per_operation_mib=65,
    reserve_fraction=0.25,
):
    if direction == "forward":
        return calculate_memory_capacity(
            container_memory_mib,
            baseline_memory_mib,
            memory_per_operation_mib=memory_per_operation_mib,
            reserve_fraction=reserve_fraction,
        )

    return estimate_required_memory(
        desired_concurrent_operations,
        baseline_memory_mib,
        memory_per_operation_mib=memory_per_operation_mib,
        reserve_fraction=reserve_fraction,
    )


@pytest.mark.parametrize(
    "container_mib, expected_reserve, expected_budget, expected_operations, expected_remaining",
    [
        (512, 128, 234, 3, 39),
        (1024, 256, 618, 9, 33),
        (2048, 512, 1386, 21, 21),
        (4096, 1024, 2922, 44, 62),
        (8192, 2048, 5994, 92, 14),
    ],
)
def test_forward_capacity_matches_reference_scenarios(
    container_mib,
    expected_reserve,
    expected_budget,
    expected_operations,
    expected_remaining,
):
    estimate = calculate_memory_capacity(
        container_mib,
        baseline_memory_mib=150,
        memory_per_operation_mib=65,
        reserve_fraction=0.25,
    )

    assert isinstance(estimate, MemoryCapacityEstimate)
    assert estimate.container_memory_mib == container_mib
    assert estimate.baseline_memory_mib == 150
    assert estimate.reserve_fraction == 0.25
    assert estimate.reserved_memory_mib == pytest.approx(expected_reserve)
    assert estimate.available_workload_memory_mib == pytest.approx(
        expected_budget
    )
    assert estimate.maximum_concurrent_operations == expected_operations
    assert estimate.allocated_workload_memory_mib == pytest.approx(
        expected_operations * 65
    )
    assert estimate.remaining_workload_memory_mib == pytest.approx(
        expected_remaining
    )
    assert estimate.total_modeled_memory_mib == pytest.approx(
        150 + expected_reserve + expected_operations * 65
    )
    assert estimate.baseline_and_reserve_fit is True


def test_forward_capacity_handles_exact_boundaries_and_custom_values():
    exact = calculate_memory_capacity(
        200,
        100,
        memory_per_operation_mib=100,
        reserve_fraction=0,
    )
    assert exact.maximum_concurrent_operations == 1
    assert exact.available_workload_memory_mib == 100
    assert exact.allocated_workload_memory_mib == 100
    assert exact.remaining_workload_memory_mib == 0
    assert exact.total_modeled_memory_mib == 200

    custom = calculate_memory_capacity(
        200,
        50,
        memory_per_operation_mib=20,
        reserve_fraction=0.1,
    )
    assert custom.reserved_memory_mib == pytest.approx(20)
    assert custom.available_workload_memory_mib == pytest.approx(130)
    assert custom.maximum_concurrent_operations == 6
    assert custom.allocated_workload_memory_mib == pytest.approx(120)
    assert custom.remaining_workload_memory_mib == pytest.approx(10)
    assert custom.total_modeled_memory_mib == pytest.approx(190)


def test_forward_capacity_supports_fractional_memory_values():
    estimate = calculate_memory_capacity(
        100.5,
        20.25,
        memory_per_operation_mib=10.1,
        reserve_fraction=0.1,
    )

    assert estimate.reserved_memory_mib == pytest.approx(10.05)
    assert estimate.available_workload_memory_mib == pytest.approx(70.2)
    assert estimate.maximum_concurrent_operations == 6
    assert estimate.allocated_workload_memory_mib == pytest.approx(60.6)
    assert estimate.remaining_workload_memory_mib == pytest.approx(9.6)
    assert estimate.total_modeled_memory_mib == pytest.approx(90.9)


def test_forward_capacity_uses_decimal_boundary_arithmetic():
    estimate = calculate_memory_capacity(
        0.3,
        0,
        memory_per_operation_mib=0.1,
        reserve_fraction=0,
    )

    assert estimate.maximum_concurrent_operations == 3
    assert estimate.allocated_workload_memory_mib == pytest.approx(0.3)
    assert estimate.remaining_workload_memory_mib == pytest.approx(0)


def test_forward_capacity_handles_zero_reserve_and_baseline():
    zero_reserve = calculate_memory_capacity(
        200,
        50,
        memory_per_operation_mib=65,
        reserve_fraction=0,
    )
    assert zero_reserve.reserved_memory_mib == 0
    assert zero_reserve.maximum_concurrent_operations == 2
    assert zero_reserve.remaining_workload_memory_mib == pytest.approx(20)

    zero_baseline = calculate_memory_capacity(
        128,
        0,
        memory_per_operation_mib=32,
        reserve_fraction=0.25,
    )
    assert zero_baseline.baseline_memory_mib == 0
    assert zero_baseline.reserved_memory_mib == pytest.approx(32)
    assert zero_baseline.maximum_concurrent_operations == 3
    assert zero_baseline.total_modeled_memory_mib == pytest.approx(128)


def test_forward_capacity_reports_insufficient_memory_for_one_operation():
    estimate = calculate_memory_capacity(
        512,
        150,
        memory_per_operation_mib=300,
        reserve_fraction=0.25,
    )

    assert estimate.baseline_and_reserve_fit is True
    assert estimate.available_workload_memory_mib == pytest.approx(234)
    assert estimate.maximum_concurrent_operations == 0
    assert estimate.allocated_workload_memory_mib == 0
    assert estimate.remaining_workload_memory_mib == pytest.approx(234)


@pytest.mark.parametrize(
    "container_mib, baseline_mib, reserve_mib, total_modeled_mib",
    [
        (100, 101, 25, 126),
        (100, 80, 25, 105),
    ],
    ids=["baseline-exceeds-limit", "baseline-plus-reserve-exceeds-limit"],
)
def test_forward_capacity_preserves_infeasible_configurations(
    container_mib,
    baseline_mib,
    reserve_mib,
    total_modeled_mib,
):
    estimate = calculate_memory_capacity(
        container_mib,
        baseline_mib,
        reserve_fraction=0.25,
    )

    assert estimate.baseline_memory_mib == baseline_mib
    assert estimate.reserved_memory_mib == reserve_mib
    assert estimate.baseline_and_reserve_fit is False
    assert estimate.available_workload_memory_mib == 0
    assert estimate.maximum_concurrent_operations == 0
    assert estimate.allocated_workload_memory_mib == 0
    assert estimate.remaining_workload_memory_mib == 0
    assert estimate.total_modeled_memory_mib == total_modeled_mib


def test_forward_capacity_exact_baseline_and_reserve_fit():
    estimate = calculate_memory_capacity(
        200,
        150,
        reserve_fraction=0.25,
    )

    assert estimate.baseline_and_reserve_fit is True
    assert estimate.available_workload_memory_mib == 0
    assert estimate.maximum_concurrent_operations == 0
    assert estimate.total_modeled_memory_mib == 200


@pytest.mark.parametrize(
    "desired, expected_required",
    [
        (4, 547),
        (8, 894),
        (16, 1587),
        (32, 2974),
        (64, 5747),
        (100, 8867),
    ],
)
def test_reverse_capacity_matches_reference_scenarios(
    desired,
    expected_required,
):
    estimate = estimate_required_memory(
        desired,
        baseline_memory_mib=150,
        memory_per_operation_mib=65,
        reserve_fraction=0.25,
    )

    assert isinstance(estimate, MemoryRequirementEstimate)
    assert estimate.desired_concurrent_operations == desired
    assert estimate.baseline_memory_mib == 150
    assert estimate.memory_per_operation_mib == 65
    assert estimate.reserve_fraction == 0.25
    assert estimate.workload_memory_mib == pytest.approx(desired * 65)
    assert estimate.minimum_unrounded_memory_mib == pytest.approx(
        (150 + desired * 65) / 0.75
    )
    assert estimate.required_container_memory_mib == expected_required
    assert estimate.reserved_memory_mib == pytest.approx(
        expected_required * 0.25
    )
    assert estimate.remaining_workload_memory_mib == pytest.approx(
        expected_required
        - 150
        - expected_required * 0.25
        - desired * 65
    )


def test_reverse_capacity_handles_exact_and_fractional_requirements():
    exact = estimate_required_memory(
        1,
        8,
        memory_per_operation_mib=1,
        reserve_fraction=0.1,
    )
    assert exact.minimum_unrounded_memory_mib == pytest.approx(10)
    assert exact.required_container_memory_mib == 10
    assert exact.reserved_memory_mib == pytest.approx(1)
    assert exact.remaining_workload_memory_mib == pytest.approx(0)

    fractional = estimate_required_memory(
        4,
        150,
        memory_per_operation_mib=65,
        reserve_fraction=0.25,
    )
    assert fractional.minimum_unrounded_memory_mib == pytest.approx(
        546 + 2 / 3
    )
    assert fractional.required_container_memory_mib == 547
    assert fractional.remaining_workload_memory_mib == pytest.approx(0.25)


def test_reverse_capacity_supports_zero_concurrency_and_baseline():
    zero = estimate_required_memory(
        0,
        0,
        memory_per_operation_mib=65,
        reserve_fraction=0.25,
    )
    assert zero.desired_concurrent_operations == 0
    assert zero.baseline_memory_mib == 0
    assert zero.workload_memory_mib == 0
    assert zero.minimum_unrounded_memory_mib == 0
    assert zero.required_container_memory_mib == 0
    assert zero.reserved_memory_mib == 0
    assert zero.remaining_workload_memory_mib == 0

    baseline_only = estimate_required_memory(
        0,
        150,
        reserve_fraction=0.25,
    )
    assert baseline_only.minimum_unrounded_memory_mib == 200
    assert baseline_only.required_container_memory_mib == 200
    assert baseline_only.reserved_memory_mib == 50
    assert baseline_only.remaining_workload_memory_mib == 0


def test_reverse_capacity_supports_zero_reserve_and_custom_values():
    estimate = estimate_required_memory(
        3,
        10,
        memory_per_operation_mib=20,
        reserve_fraction=0,
    )

    assert estimate.workload_memory_mib == 60
    assert estimate.minimum_unrounded_memory_mib == 70
    assert estimate.required_container_memory_mib == 70
    assert estimate.reserved_memory_mib == 0
    assert estimate.remaining_workload_memory_mib == 0


def test_reverse_capacity_results_are_sufficient_and_minimal_whole_mib():
    scenarios = [
        (4, 547),
        (8, 894),
        (16, 1587),
        (32, 2974),
        (64, 5747),
        (100, 8867),
    ]

    for desired, required_mib in scenarios:
        requirement = estimate_required_memory(desired, 150)
        capacity = calculate_memory_capacity(
            requirement.required_container_memory_mib,
            requirement.baseline_memory_mib,
        )
        assert capacity.maximum_concurrent_operations >= desired

        reduced_container_mib = required_mib - 1
        assert reduced_container_mib > 0
        reduced_capacity = calculate_memory_capacity(
            reduced_container_mib,
            150,
        )
        assert reduced_capacity.maximum_concurrent_operations < desired


def test_capacity_models_are_immutable_slotted_and_deterministic():
    forward_first = calculate_memory_capacity(1024, 150)
    forward_second = calculate_memory_capacity(1024, 150)
    reverse_first = estimate_required_memory(8, 150)
    reverse_second = estimate_required_memory(8, 150)

    assert forward_first == forward_second
    assert forward_first is not forward_second
    assert reverse_first == reverse_second
    assert reverse_first is not reverse_second
    assert not hasattr(forward_first, "__dict__")
    assert not hasattr(reverse_first, "__dict__")

    with pytest.raises(FrozenInstanceError):
        forward_first.maximum_concurrent_operations = 0

    with pytest.raises(FrozenInstanceError):
        reverse_first.required_container_memory_mib = 0


def test_capacity_calculations_satisfy_forward_monotonicity():
    container_capacities = [
        calculate_memory_capacity(size, 150).maximum_concurrent_operations
        for size in (512, 1024, 2048, 4096)
    ]
    baseline_capacities = [
        calculate_memory_capacity(2048, baseline).maximum_concurrent_operations
        for baseline in (0, 100, 200, 400)
    ]
    reserve_capacities = [
        calculate_memory_capacity(
            2048,
            150,
            reserve_fraction=reserve,
        ).maximum_concurrent_operations
        for reserve in (0, 0.15, 0.25, 0.35)
    ]
    per_operation_capacities = [
        calculate_memory_capacity(
            2048,
            150,
            memory_per_operation_mib=per_operation,
        ).maximum_concurrent_operations
        for per_operation in (32, 65, 100, 200)
    ]

    assert container_capacities == sorted(container_capacities)
    assert baseline_capacities == sorted(
        baseline_capacities,
        reverse=True,
    )
    assert reserve_capacities == sorted(
        reserve_capacities,
        reverse=True,
    )
    assert per_operation_capacities == sorted(
        per_operation_capacities,
        reverse=True,
    )


def test_capacity_calculations_satisfy_reverse_monotonicity():
    requirements = [
        estimate_required_memory(desired, 150).required_container_memory_mib
        for desired in (0, 1, 4, 16, 64, 100)
    ]

    assert requirements == sorted(requirements)


def test_forward_allocations_fit_and_leave_less_than_one_operation():
    for container_mib in (512, 1024, 2048, 4096, 8192):
        estimate = calculate_memory_capacity(container_mib, 150)
        assert estimate.baseline_and_reserve_fit is True
        assert estimate.total_modeled_memory_mib <= container_mib
        assert estimate.remaining_workload_memory_mib >= 0
        assert (
            estimate.remaining_workload_memory_mib
            < estimate.memory_per_operation_mib
        )


def test_reverse_remaining_memory_is_nonnegative():
    for desired in (0, 1, 4, 16, 64, 100):
        estimate = estimate_required_memory(desired, 150)
        assert estimate.remaining_workload_memory_mib >= 0


@pytest.mark.parametrize(
    "direction",
    ["forward", "reverse"],
)
@pytest.mark.parametrize(
    "parameter, value, exception",
    [
        ("baseline_memory_mib", -1, ValueError),
        ("baseline_memory_mib", float("nan"), ValueError),
        ("baseline_memory_mib", float("inf"), ValueError),
        ("baseline_memory_mib", float("-inf"), ValueError),
        ("baseline_memory_mib", True, TypeError),
        ("baseline_memory_mib", "150", TypeError),
        ("memory_per_operation_mib", 0, ValueError),
        ("memory_per_operation_mib", -1, ValueError),
        ("memory_per_operation_mib", float("nan"), ValueError),
        ("memory_per_operation_mib", float("inf"), ValueError),
        ("memory_per_operation_mib", float("-inf"), ValueError),
        ("memory_per_operation_mib", True, TypeError),
        ("memory_per_operation_mib", "65", TypeError),
        ("reserve_fraction", -0.1, ValueError),
        ("reserve_fraction", 1, ValueError),
        ("reserve_fraction", 1.1, ValueError),
        ("reserve_fraction", float("nan"), ValueError),
        ("reserve_fraction", float("inf"), ValueError),
        ("reserve_fraction", float("-inf"), ValueError),
        ("reserve_fraction", True, TypeError),
        ("reserve_fraction", "0.25", TypeError),
    ],
)
def test_capacity_functions_validate_shared_numeric_inputs(
    direction,
    parameter,
    value,
    exception,
):
    with pytest.raises(exception):
        invoke_capacity_calculation(
            direction,
            **{parameter: value},
        )


@pytest.mark.parametrize(
    "container_mib, exception",
    [
        (0, ValueError),
        (-1, ValueError),
        (float("nan"), ValueError),
        (float("inf"), ValueError),
        (float("-inf"), ValueError),
        (True, TypeError),
        ("512", TypeError),
    ],
)
def test_forward_capacity_validates_container_memory(
    container_mib,
    exception,
):
    with pytest.raises(exception):
        calculate_memory_capacity(container_mib, 150)


@pytest.mark.parametrize(
    "desired, exception",
    [
        (-1, ValueError),
        (True, TypeError),
        (1.5, TypeError),
        ("4", TypeError),
    ],
)
def test_reverse_capacity_validates_desired_concurrency(
    desired,
    exception,
):
    with pytest.raises(exception):
        estimate_required_memory(desired, 150)


def test_capacity_functions_reject_unrepresentable_derived_values():
    with pytest.raises(ValueError, match="Total modeled memory"):
        calculate_memory_capacity(
            1e308,
            1e308,
            reserve_fraction=0.9,
        )

    with pytest.raises(ValueError, match="Workload memory"):
        estimate_required_memory(
            10**1000,
            0,
        )

    with pytest.raises(ValueError, match="Reserved memory"):
        calculate_memory_capacity(
            1e-320,
            0,
            memory_per_operation_mib=1e-320,
            reserve_fraction=1e-320,
        )


def test_capacity_calculations_do_not_mutate_inputs():
    values = (512, 150, 65, 0.25, 4)
    original_values = tuple(values)

    calculate_memory_capacity(
        values[0],
        values[1],
        memory_per_operation_mib=values[2],
        reserve_fraction=values[3],
    )
    estimate_required_memory(
        values[4],
        values[1],
        memory_per_operation_mib=values[2],
        reserve_fraction=values[3],
    )

    assert values == original_values


# ============================================================
# Concurrent and capacity reporting tests
# ============================================================


def test_concurrent_report_is_deterministic_and_contains_analysis(
    concurrent_analysis_result,
    capsys,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    report = format_concurrent_report(
        concurrent_analysis_result,
        analysis,
    )

    assert format_concurrent_report(
        concurrent_analysis_result,
        analysis,
    ) == report
    assert "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT" in report
    assert "Synthetic analysis" in report
    assert "Completed batches" in report
    assert "Completed operations" in report
    assert "Maximum observed RSS" in report
    assert "Baseline RSS:" in report
    assert "P50" in report and "P95" in report and "P99" in report
    assert "200.00 ms" in next(
        line for line in report.splitlines()
        if line.strip().startswith("P50")
    )
    assert "Aggregate active-batch throughput" in report
    assert "Percentage prediction error" in report
    assert (
        f"{analysis.memory_prediction.percentage_prediction_error:.4f}%"
        in report
    )
    assert "Baseline RSS growth" in report
    assert "Measured adjacent-sample intervals" in report
    assert "ms" in report and "MiB" in report and "ops/s" in report
    assert "Matching counts do not prove result-analysis provenance." in report
    assert "Result models contain measured observations." in report
    assert (
        "Execution configuration and environment metadata are supplied "
        "separately when available."
    ) in report
    assert "CLI integration should capture these explicitly" not in report
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "changed_analysis, message",
    [
        ("batch_count", "batch counts"),
        ("total_operations", "operation counts"),
    ],
)
def test_concurrent_report_rejects_mismatched_analysis_counts(
    concurrent_analysis_result,
    changed_analysis,
    message,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)
    mismatched_analysis = replace(
        analysis,
        **{
            changed_analysis: getattr(analysis, changed_analysis) + 1,
        },
    )

    with pytest.raises(ValueError, match=message):
        format_concurrent_report(
            concurrent_analysis_result,
            mismatched_analysis,
        )


def test_concurrent_report_can_include_ordered_batch_details(
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    without_details = format_concurrent_report(
        concurrent_analysis_result,
        analysis,
    )
    with_details = format_concurrent_report(
        concurrent_analysis_result,
        analysis,
        include_batch_details=True,
    )

    assert "BATCH DETAILS" not in without_details
    assert "BATCH DETAILS (one row per batch)" in with_details
    batch_section = with_details.split(
        "I. BATCH DETAILS (one row per batch)\n",
        maxsplit=1,
    )[1].split("\nJ. INTERPRETATION LIMITATIONS", maxsplit=1)[0]
    batch_rows = [
        line
        for line in batch_section.splitlines()
        if line[:5].strip().isdigit()
    ]
    assert [int(line.split("|", maxsplit=1)[0]) for line in batch_rows] == [
        1,
        2,
        3,
    ]
    assert all("ops/s" not in row for row in batch_rows)
    assert "Throughput ops/s" in batch_section
    assert "Samples" in batch_section


def test_concurrent_report_handles_negative_memory_changes():
    result = make_analysis_result(
        [
            make_analysis_batch(1, 100, 120, 100),
            make_analysis_batch(2, 100, 105, 98),
        ],
        baseline_mib=100,
        final_mib=90,
    )
    report = format_concurrent_report(
        result,
        analyze_concurrent_result(result),
    )

    assert "Baseline RSS growth" in report
    assert "-15.00 MiB" in next(
        line for line in report.splitlines()
        if "Baseline RSS growth" in line
    )
    assert "-2.00 MiB" in next(
        line for line in report.splitlines()
        if "Final RSS growth" in line
    )
    assert "-10.00 MiB" in next(
        line for line in report.splitlines()
        if "Experiment residual RSS" in line
    )


def test_concurrent_report_explains_unavailable_sampling_statistics():
    result = make_analysis_result(
        [
            make_analysis_batch(
                1,
                100,
                100,
                101,
                sample_points=((10, 110),),
            ),
        ],
    )
    analysis = analyze_concurrent_result(result)

    assert analysis.sampling_statistics is None
    report = format_concurrent_report(result, analysis)

    assert "Measured adjacent-sample intervals" in report
    assert "Interval statistics" in report
    assert "Unavailable: insufficient adjacent samples." in report


def test_capacity_report_flags_infeasible_configuration():
    estimate = calculate_memory_capacity(
        container_memory_mib=100,
        baseline_memory_mib=90,
        reserve_fraction=0.25,
    )
    report = format_memory_capacity_report(estimate)

    assert "MEMORY CAPACITY ESTIMATE" in report
    assert "Container memory" in report and "100.00 MiB" in report
    assert "Reserve fraction" in report and "25.00%" in report
    assert "Maximum modeled concurrency" in report
    assert "0" in report
    assert "Baseline and reserve fit" in report and "No" in report
    assert "WARNING: Baseline and reserve exceed container memory" in report
    assert "not a guaranteed safe production limit" in report


def test_capacity_report_without_warning_for_feasible_configuration():
    estimate = calculate_memory_capacity(
        container_memory_mib=512,
        baseline_memory_mib=150,
    )

    report = format_memory_capacity_report(estimate)

    assert "Baseline and reserve fit" in report and "Yes" in report
    assert "WARNING:" not in report
    assert "Maximum modeled concurrency" in report


def test_memory_requirement_report_calls_out_rounded_modeled_minimum():
    estimate = estimate_required_memory(
        desired_concurrent_operations=1,
        baseline_memory_mib=150,
        memory_per_operation_mib=65,
        reserve_fraction=0.25,
    )

    report = format_memory_requirement_report(estimate)

    assert "MEMORY REQUIREMENT ESTIMATE" in report
    assert "Minimum unrounded memory" in report
    assert (
        f"{estimate.required_container_memory_mib} MiB "
        "(modeled minimum, rounded up to whole MiB)"
    ) in report
    assert "not a guaranteed ECS task size" in report
    assert "additional rounding and allocation" in report


def test_memory_requirement_report_supports_zero_capacity():
    estimate = estimate_required_memory(
        desired_concurrent_operations=0,
        baseline_memory_mib=0,
    )

    report = format_memory_requirement_report(estimate)

    assert "Desired concurrent operations" in report
    assert "Required container memory" in report
    assert "0 MiB (modeled minimum, rounded up to whole MiB)" in report
    assert "0.00 MiB" in report


@pytest.mark.parametrize(
    "printer, formatter, arguments",
    [
        (
            print_concurrent_report,
            "format_concurrent_report",
            "concurrent",
        ),
        (
            print_memory_capacity_report,
            "format_memory_capacity_report",
            "forward",
        ),
        (
            print_memory_requirement_report,
            "format_memory_requirement_report",
            "reverse",
        ),
    ],
)
def test_print_reporters_delegate_to_formatters(
    monkeypatch,
    capsys,
    concurrent_analysis_result,
    printer,
    formatter,
    arguments,
):
    if arguments == "concurrent":
        analysis = analyze_concurrent_result(concurrent_analysis_result)
        call_arguments = (concurrent_analysis_result, analysis)
    elif arguments == "forward":
        call_arguments = (calculate_memory_capacity(512, 150),)
    else:
        call_arguments = (estimate_required_memory(1, 150),)

    calls = []

    def fake_formatter(*args, **kwargs):
        calls.append((args, kwargs))
        return "formatted report"

    monkeypatch.setattr(
        memory_benchmark,
        formatter,
        fake_formatter,
    )

    printer(*call_arguments)

    expected_kwargs = (
        {"include_batch_details": False}
        if arguments == "concurrent"
        else {}
    )
    assert calls == [(call_arguments, expected_kwargs)]
    assert capsys.readouterr().out == "formatted report\n"


def test_report_formatters_do_not_run_workloads_or_read_process_resources(
    monkeypatch,
    concurrent_analysis_result,
):
    analysis = analyze_concurrent_result(concurrent_analysis_result)

    def unexpected_call(*args, **kwargs):
        pytest.fail(
            "A reporting function attempted runtime work: "
            f"{args!r} {kwargs!r}"
        )

    monkeypatch.setattr(memory_benchmark, "hash_password", unexpected_call)
    monkeypatch.setattr(memory_benchmark, "verify_password", unexpected_call)
    monkeypatch.setattr(memory_benchmark.psutil, "Process", unexpected_call)
    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        unexpected_call,
    )

    format_concurrent_report(concurrent_analysis_result, analysis)
    format_memory_capacity_report(calculate_memory_capacity(512, 150))
    format_memory_requirement_report(estimate_required_memory(1, 150))


@pytest.mark.parametrize(
    "formatter, args, expected_message",
    [
        (
            memory_benchmark.format_concurrent_report,
            (None, None),
            "Result must be a ConcurrentBenchmarkResult",
        ),
        (
            memory_benchmark.format_memory_capacity_report,
            (None,),
            "Estimate must be a MemoryCapacityEstimate",
        ),
        (
            memory_benchmark.format_memory_requirement_report,
            (None,),
            "Estimate must be a MemoryRequirementEstimate",
        ),
    ],
)
def test_report_formatters_reject_invalid_public_input_types(
    formatter,
    args,
    expected_message,
):
    with pytest.raises(TypeError, match=expected_message):
        formatter(*args)


def test_concurrent_report_rejects_invalid_analysis_type(
    concurrent_analysis_result,
):
    with pytest.raises(
        TypeError,
        match="Analysis must be a ConcurrentBenchmarkAnalysis",
    ):
        format_concurrent_report(concurrent_analysis_result, None)


def test_report_number_formatting_policy_for_rounded_zero():
    formatter = memory_benchmark._format_report_number

    assert formatter(-0.004, 2) == "0.00"
    assert formatter(-0.006, 2) == "-0.01"
    assert formatter(-12.345, 2) == "-12.35"
    assert formatter(12.345, 2) == "12.35"


def test_concurrent_report_normalizes_negative_zero_without_changing_metrics():
    baseline = 100 * 1024**2
    result = ConcurrentBenchmarkResult(
        workload_name="Negative zero formatting",
        workers=1,
        baseline_rss_bytes=baseline,
        final_rss_bytes=baseline - 1,
        batches=(
            ConcurrentBatchMeasurement(
                batch_number=1,
                completed_operations=1,
                started_at_ns=0,
                finished_at_ns=1_000_000_000,
                baseline_rss_bytes=baseline,
                final_rss_bytes=baseline - 1,
                samples=(),
            ),
        ),
    )
    analysis = analyze_concurrent_result(result)
    report = format_concurrent_report(result, analysis, include_batch_details=True)

    assert result.residual_rss_bytes == -1
    assert analysis.residual_rss_statistics.mean < 0
    assert "Experiment residual RSS" in report
    assert "-0.00 MiB" not in report
    assert "-64.00 MiB" in report
    batch_row = next(
        line
        for line in report.splitlines()
        if line.startswith("    1 |")
    )
    assert batch_row.split("|")[6].strip() == "0.00"


def test_all_report_formatters_normalize_values_at_display_precision():
    sequential = make_sequential_result_stub()
    sequential = replace(
        sequential,
        final_rss_bytes=sequential.baseline_rss_bytes - 1,
        operations=(
            replace(
                sequential.operations[0],
                rss_before_bytes=sequential.baseline_rss_bytes,
                rss_after_bytes=sequential.baseline_rss_bytes - 1,
            ),
        ),
    )
    sequential_report = memory_benchmark.format_sequential_report(
        sequential,
        make_sequential_analysis_stub(),
    )
    assert "Residual RSS:       0.00 MiB" in sequential_report
    assert "-0.000" not in sequential_report

    capacity = replace(
        calculate_memory_capacity(512, 150),
        available_workload_memory_mib=-0.004,
    )
    capacity_report = format_memory_capacity_report(capacity)
    assert "Available workload memory" in capacity_report
    assert "0.00 MiB" in capacity_report
    assert "-0.00 MiB" not in capacity_report

    requirement = replace(
        estimate_required_memory(1, 150),
        workload_memory_mib=-0.004,
    )
    requirement_report = format_memory_requirement_report(requirement)
    assert "Workload memory" in requirement_report
    assert "-0.00 MiB" not in requirement_report


# ============================================================
# Password memory benchmark CLI tests
# ============================================================


def test_cli_parser_help_contains_modes_and_examples(capsys):
    with pytest.raises(SystemExit) as error:
        build_argument_parser().parse_args(["--help"])

    assert error.value.code == 0
    captured = capsys.readouterr()
    assert "sequential" in captured.out
    assert "concurrent" in captured.out
    assert "capacity" in captured.out
    assert "requirement" in captured.out
    assert "Examples:" in captured.out
    assert "Modeled" not in captured.out or "modeled" in captured.out.lower()


@pytest.mark.parametrize(
    "argv, mode",
    [
        (["sequential"], "sequential"),
        (["concurrent"], "concurrent"),
        (
            [
                "capacity",
                "--container-memory",
                "2048",
                "--baseline-memory",
                "150",
            ],
            "capacity",
        ),
        (
            [
                "requirement",
                "--desired-operations",
                "32",
                "--baseline-memory",
                "150",
            ],
            "requirement",
        ),
    ],
)
def test_cli_parser_accepts_supported_modes(argv, mode):
    args = build_argument_parser().parse_args(argv)

    assert args.mode == mode


def test_cli_parser_returns_subcommand_defaults():
    sequential = build_argument_parser().parse_args(["sequential"])
    concurrent = build_argument_parser().parse_args(["concurrent"])

    assert sequential.workload == "hashing"
    assert sequential.iterations == 10
    assert sequential.interval_seconds == 0.001
    assert concurrent.workload == "hashing"
    assert concurrent.workers == 1
    assert concurrent.batches == 1
    assert concurrent.recovery_seconds == 0.5
    assert concurrent.interval_seconds == 0.001
    assert concurrent.barrier_timeout_seconds == 10
    assert concurrent.estimated_memory_per_worker == 65
    assert concurrent.minimum_available_memory == 512
    assert concurrent.expected_memory_per_worker == 64
    assert concurrent.batch_details is False


def test_cli_parser_accepts_explicit_configuration():
    args = build_argument_parser().parse_args([
        "concurrent",
        "--workload",
        "verification",
        "--workers",
        "4",
        "--batches",
        "10",
        "--recovery-seconds",
        "0.25",
        "--interval-seconds",
        "0.002",
        "--barrier-timeout-seconds",
        "3",
        "--estimated-memory-per-worker",
        "70",
        "--minimum-available-memory",
        "600",
        "--expected-memory-per-worker",
        "64",
        "--batch-details",
    ])

    assert args.workload == "verification"
    assert args.workers == 4
    assert args.batches == 10
    assert args.recovery_seconds == 0.25
    assert args.interval_seconds == 0.002
    assert args.barrier_timeout_seconds == 3
    assert args.estimated_memory_per_worker == 70
    assert args.minimum_available_memory == 600
    assert args.expected_memory_per_worker == 64
    assert args.batch_details is True


@pytest.mark.parametrize(
    "argv",
    [
        ["capacity"],
        ["requirement"],
        ["sequential", "--iterations", "0"],
        ["concurrent", "--workers", "0"],
        ["concurrent", "--batches", "-1"],
        ["concurrent", "--recovery-seconds", "nan"],
        ["concurrent", "--interval-seconds", "inf"],
        ["capacity", "--container-memory", "nan", "--baseline-memory", "0"],
        [
            "capacity",
            "--container-memory",
            "2048",
            "--baseline-memory",
            "150",
            "--reserve-fraction",
            "1",
        ],
        [
            "requirement",
            "--desired-operations",
            "-1",
            "--baseline-memory",
            "150",
        ],
    ],
)
def test_cli_parser_rejects_invalid_values(argv, capsys):
    with pytest.raises(SystemExit) as error:
        build_argument_parser().parse_args(argv)

    assert error.value.code == 2
    assert capsys.readouterr().err


def test_cli_main_requires_explicit_mode(capsys):
    assert main([]) == 2
    assert "A mode is required" in capsys.readouterr().err


def test_cli_main_rejects_incompatible_arguments(capsys):
    assert main([
        "sequential",
        "--workers",
        "4",
    ]) == 2
    assert "unrecognized arguments" in capsys.readouterr().err


def test_cli_mode_alias_support_and_capacity_dispatch(capsys):
    exit_code = main([
        "--mode",
        "capacity",
        "--container-memory",
        "2048",
        "--baseline-memory",
        "150",
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Maximum modeled concurrency" in captured.out
    assert "21" in captured.out
    assert captured.err == ""


def test_cli_requirement_dispatch(capsys):
    exit_code = main([
        "requirement",
        "--desired-operations",
        "32",
        "--baseline-memory",
        "150",
    ])

    captured = capsys.readouterr()
    assert exit_code == 0
    assert "Required container memory" in captured.out
    assert "2974 MiB" in captured.out
    assert captured.err == ""


def test_cli_capacity_does_not_execute_password_workloads(monkeypatch, capsys):
    def unexpected(*args, **kwargs):
        pytest.fail("Capacity mode executed password or resource work.")

    monkeypatch.setattr(memory_benchmark, "hash_password", unexpected)
    monkeypatch.setattr(memory_benchmark, "verify_password", unexpected)
    monkeypatch.setattr(memory_benchmark.psutil, "virtual_memory", unexpected)
    monkeypatch.setattr(memory_benchmark.psutil, "Process", unexpected)

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
    ]) == 0
    assert "MEMORY CAPACITY ESTIMATE" in capsys.readouterr().out


def test_cli_sequential_hash_dispatch(monkeypatch, capsys):
    calls = []

    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: calls.append(("safety", args)),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=16 * 1024**3,
                available=8 * 1024**3,
            ),
        ),
    )

    def fake_run(name, operation, iterations, interval):
        calls.append(("run", name, iterations, interval))
        return make_sequential_result_stub()

    monkeypatch.setattr(memory_benchmark, "run_sequential_workload", fake_run)
    monkeypatch.setattr(
        memory_benchmark,
        "analyze_sequential_result",
        lambda result: make_sequential_analysis_stub(),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: "Password hashing operation",
    )

    assert main([
        "sequential",
        "--workload",
        "hashing",
        "--iterations",
        "3",
        "--interval-seconds",
        "0.002",
    ]) == 0

    assert calls[0] == (
        "safety",
        (1, 65.0, 512.0),
    )
    assert calls[-1][0:4] == (
        "run",
        "Password hashing",
        3,
        0.002,
    )
    captured = capsys.readouterr()
    assert "CLI REPRODUCIBILITY METADATA" in captured.out
    assert "Configured sampling interval" in captured.out
    assert "0.002000 seconds" in captured.out


def make_sequential_result_stub():
    operations = (
        OperationMeasurement(
            iteration=1,
            started_at_ns=1_000,
            finished_at_ns=2_000,
            rss_before_bytes=100 * 1024**2,
            rss_after_bytes=101 * 1024**2,
        ),
    )
    return SequentialBenchmarkResult(
        workload_name="Password hashing",
        baseline_rss_bytes=100 * 1024**2,
        final_rss_bytes=101 * 1024**2,
        operations=operations,
        samples=(MemorySample(1_000, 100 * 1024**2),),
    )


def make_sequential_analysis_stub():
    duration = calculate_measurement_statistics([1.0])
    memory = calculate_measurement_statistics([101.0])
    return memory_benchmark.SequentialBenchmarkAnalysis(
        duration_statistics=duration,
        sampling_statistics=None,
        post_operation_rss_statistics=memory,
        post_operation_growth_mib=0.0,
    )


def test_cli_sequential_verification_prepares_hash_before_run(monkeypatch, capsys):
    events = []

    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: events.append("safety"),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: events.append("hash") or "stored-hash",
    )
    monkeypatch.setattr(
        memory_benchmark,
        "create_password_verification_workload",
        lambda stored_hash: (
            events.append(("create", stored_hash))
            or (lambda: True)
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_sequential_workload",
        lambda name, operation, iterations, interval: (
            events.append("run")
            or make_sequential_result_stub()
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "analyze_sequential_result",
        lambda result: make_sequential_analysis_stub(),
    )

    assert main([
        "sequential",
        "--workload",
        "verification",
        "--iterations",
        "1",
    ]) == 0
    assert events[:3] == ["safety", "hash", ("create", "stored-hash")]
    assert events[-1] == "run"
    assert "stored-hash" not in capsys.readouterr().out


def test_cli_concurrent_dispatch_uses_single_batch(monkeypatch, capsys):
    calls = []

    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: calls.append(("safety", args)),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: "hash",
    )

    def fake_concurrent(*args, **kwargs):
        calls.append(("concurrent", args, kwargs))
        return make_concurrent_result_stub()

    monkeypatch.setattr(
        memory_benchmark,
        "run_concurrent_workload",
        fake_concurrent,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_sustained_workload",
        lambda *args, **kwargs: pytest.fail(
            "Sustained runner used for one batch."
        ),
    )

    assert main([
        "concurrent",
        "--workers",
        "4",
        "--batches",
        "1",
        "--batch-details",
    ]) == 0
    assert calls[-1][0] == "concurrent"
    assert calls[-1][1][2] == 4
    captured = capsys.readouterr()
    assert "BATCH DETAILS" in captured.out
    assert "Configured recovery interval" in captured.out
    assert "Not applicable for a single batch" in captured.out
    assert "CLI integration should capture these explicitly" not in captured.out
    assert "Execution configuration and environment metadata" in captured.out
    assert "UTC experiment start" in captured.out
    assert "Argon2-cffi version" in captured.out


def test_cli_concurrent_dispatch_uses_sustained_runner(monkeypatch, capsys):
    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: None,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: "hash",
    )
    calls = []

    def fake_sustained(*args, **kwargs):
        calls.append((args, kwargs))
        return make_concurrent_result_stub(batches=2)

    monkeypatch.setattr(
        memory_benchmark,
        "run_sustained_workload",
        fake_sustained,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_concurrent_workload",
        lambda *args, **kwargs: pytest.fail(
            "Single-batch runner used for sustained workload."
        ),
    )

    assert main([
        "concurrent",
        "--workers",
        "4",
        "--batches",
        "2",
        "--recovery-seconds",
        "0.25",
    ]) == 0
    assert calls[0][0][2] == 4
    assert calls[0][0][3] == 2
    assert calls[0][0][4] == 0.25
    captured = capsys.readouterr()
    assert "0.250000 seconds" in captured.out


def test_cli_concurrent_verification_prepares_and_dispatches_workload(
    monkeypatch,
    capsys,
):
    events = []
    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: None,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: events.append("hash") or "stored-hash",
    )
    monkeypatch.setattr(
        memory_benchmark,
        "create_password_verification_workload",
        lambda stored_hash: (
            events.append(("create-verifier", stored_hash))
            or (lambda: events.append("verify") or True)
        ),
    )

    def fake_runner(name, operation, workers, interval, **kwargs):
        events.append(("runner", name, workers))
        assert operation() is True
        return ConcurrentBenchmarkResult(
            workload_name=name,
            workers=workers,
            baseline_rss_bytes=100 * 1024**2,
            final_rss_bytes=101 * 1024**2,
            batches=(
                make_analysis_batch(
                    1,
                    100,
                    100,
                    101,
                    completed_operations=workers,
                ),
            ),
        )

    monkeypatch.setattr(
        memory_benchmark,
        "run_concurrent_workload",
        fake_runner,
    )

    assert main([
        "--mode",
        "concurrent",
        "--workload",
        "verification",
    ]) == 0

    assert events == [
        "hash",
        ("create-verifier", "stored-hash"),
        ("runner", "Password verification", 1),
        "verify",
    ]
    assert "Password verification" in capsys.readouterr().out


def make_concurrent_result_stub(batches=1):
    batch_list = tuple(
        make_analysis_batch(
            index,
            100,
            100,
            101,
            completed_operations=4,
        )
        for index in range(1, batches + 1)
    )
    return ConcurrentBenchmarkResult(
        workload_name="Password hashing",
        workers=4,
        baseline_rss_bytes=100 * 1024**2,
        final_rss_bytes=101 * 1024**2,
        batches=batch_list,
    )


def test_cli_output_persists_utf8_report_creates_parents(
    tmp_path,
    capsys,
):
    destination = (
        tmp_path
        / "missing"
        / "nested"
        / "capacity.txt"
    )

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 0

    captured = capsys.readouterr()
    assert destination.is_file()
    assert destination.read_text(
        encoding="utf-8",
    ) == captured.out.rstrip("\n")


def test_cli_output_rejects_existing_destination_before_execution(
    tmp_path,
    monkeypatch,
    capsys,
):
    destination = tmp_path / "existing.txt"
    destination.write_text("existing", encoding="utf-8")
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda *args, **kwargs: pytest.fail(
            "Password workload ran despite an existing destination."
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args, **kwargs: pytest.fail(
            "Execution preflight ran before destination validation."
        ),
    )

    assert main([
        "sequential",
        "--output",
        str(destination),
    ]) == 1
    error_output = capsys.readouterr().err
    assert "Filesystem failure" in error_output
    assert "already exists" in error_output
    assert destination.read_text(encoding="utf-8") == "existing"


def test_cli_output_rejects_late_destination_conflict(
    tmp_path,
    monkeypatch,
    capsys,
):
    destination = tmp_path / "created-after-preflight.txt"
    original_calculator = memory_benchmark.calculate_memory_capacity

    def create_destination_then_calculate(*args, **kwargs):
        destination.write_text("late occupant", encoding="utf-8")
        return original_calculator(*args, **kwargs)

    monkeypatch.setattr(
        memory_benchmark,
        "calculate_memory_capacity",
        create_destination_then_calculate,
    )

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 1
    error_output = capsys.readouterr().err
    assert "Filesystem failure" in error_output
    assert "already exists" in error_output
    assert destination.read_text(encoding="utf-8") == "late occupant"


def test_cli_other_filesystem_failure_returns_one(
    tmp_path,
    monkeypatch,
    capsys,
):
    def fail_persist(report, output):
        raise PermissionError("synthetic filesystem denial")

    monkeypatch.setattr(
        memory_benchmark,
        "_persist_report",
        fail_persist,
    )

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(tmp_path / "denied.txt"),
    ]) == 1
    error_output = capsys.readouterr().err
    assert "Filesystem failure" in error_output
    assert "synthetic filesystem denial" in error_output


def test_cli_persistence_rejects_file_as_destination_parent(
    tmp_path,
    capsys,
):
    parent_file = tmp_path / "not-a-directory"
    parent_file.write_text("preserve parent contents", encoding="utf-8")
    destination = parent_file / "report.txt"

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 1

    assert parent_file.read_text(encoding="utf-8") == "preserve parent contents"
    assert "Report parent is not a directory" in capsys.readouterr().err


def test_cli_persistence_reports_target_open_permission_failure(
    tmp_path,
    monkeypatch,
    capsys,
):
    destination = tmp_path / "denied.txt"
    original_open = Path.open

    def fail_target_open(path, *args, **kwargs):
        if path == destination:
            raise PermissionError("synthetic target permission denial")
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", fail_target_open)

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 1

    assert not destination.exists()
    error_output = capsys.readouterr().err
    assert "Filesystem failure" in error_output
    assert "synthetic target permission denial" in error_output


def test_cli_persistence_reports_parent_creation_failure(
    tmp_path,
    monkeypatch,
    capsys,
):
    parent = tmp_path / "unavailable"
    destination = parent / "report.txt"
    original_mkdir = Path.mkdir

    def fail_parent_creation(path, *args, **kwargs):
        if path == parent:
            raise PermissionError("synthetic parent creation denial")
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(Path, "mkdir", fail_parent_creation)

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 1

    assert not destination.exists()
    error_output = capsys.readouterr().err
    assert "Filesystem failure" in error_output
    assert "synthetic parent creation denial" in error_output


def test_cli_persistence_reports_parent_removed_after_creation(
    tmp_path,
    monkeypatch,
    capsys,
):
    parent = tmp_path / "removed-after-create"
    destination = parent / "report.txt"
    original_mkdir = Path.mkdir

    def remove_created_parent(path, *args, **kwargs):
        result = original_mkdir(path, *args, **kwargs)
        if path == parent:
            path.rmdir()
        return result

    monkeypatch.setattr(Path, "mkdir", remove_created_parent)

    assert main([
        "capacity",
        "--container-memory",
        "512",
        "--baseline-memory",
        "150",
        "--output",
        str(destination),
    ]) == 1

    assert not parent.exists()
    assert not destination.exists()
    assert "Report parent is not a directory" in capsys.readouterr().err


def test_cli_mode_alias_resolves_sequential_and_concurrent_defaults():
    parser = build_argument_parser()
    sequential = memory_benchmark._resolve_cli_configuration(
        parser.parse_args(["--mode", "sequential"]),
    )
    concurrent = memory_benchmark._resolve_cli_configuration(
        parser.parse_args(["--mode", "concurrent"]),
    )

    assert sequential.workload == "hashing"
    assert sequential.iterations == 10
    assert sequential.interval_seconds == 0.001
    assert concurrent.workload == "hashing"
    assert concurrent.workers == 1
    assert concurrent.batches == 1
    assert concurrent.recovery_seconds == 0.5


@pytest.mark.parametrize(
    "argv, message",
    [
        (
            ["--mode", "capacity", "--baseline-memory", "150"],
            "--container-memory is required",
        ),
        (
            ["--mode", "capacity", "--container-memory", "2048"],
            "--baseline-memory is required",
        ),
        (
            ["--mode", "requirement", "--baseline-memory", "150"],
            "--desired-operations is required",
        ),
        (
            ["--mode", "requirement", "--desired-operations", "1"],
            "--baseline-memory is required",
        ),
        (
            [
                "--mode",
                "capacity",
                "--container-memory",
                "2048",
                "--baseline-memory",
                "150",
                "--workers",
                "2",
            ],
            "Arguments do not apply to capacity mode",
        ),
    ],
)
def test_cli_mode_alias_rejects_missing_or_incompatible_arguments(
    argv,
    message,
    capsys,
):
    assert main(argv) == 2
    assert message in capsys.readouterr().err


@pytest.mark.parametrize(
    "argv",
    [
        ["--mode", "sequential", "--iterations", "not-an-integer"],
        ["--mode", "concurrent", "--recovery-seconds", "not-a-float"],
        ["--mode", "sequential", "--interval-seconds", "not-a-float"],
        [
            "--mode",
            "requirement",
            "--desired-operations",
            "not-an-integer",
            "--baseline-memory",
            "150",
        ],
        [
            "--mode",
            "capacity",
            "--container-memory",
            "2048",
            "--baseline-memory",
            "150",
            "--reserve-fraction",
            "not-a-float",
        ],
    ],
    ids=[
        "malformed-positive-integer",
        "malformed-nonnegative-float",
        "malformed-positive-float",
        "malformed-nonnegative-integer",
        "malformed-reserve-fraction",
    ],
)
def test_cli_mode_alias_rejects_malformed_numeric_tokens(
    argv,
    capsys,
):
    assert main(argv) == 2
    assert capsys.readouterr().err


def test_cli_mode_alias_accepts_explicit_reserve_fraction(capsys):
    assert main([
        "--mode",
        "capacity",
        "--container-memory",
        "2048",
        "--baseline-memory",
        "150",
        "--reserve-fraction",
        "0.1",
    ]) == 0

    assert "10.00%" in capsys.readouterr().out


def test_cli_resource_metadata_failure_stops_before_workload_or_persistence(
    tmp_path,
    monkeypatch,
    capsys,
):
    destination = tmp_path / "must-not-exist.txt"

    def fail_virtual_memory():
        raise OSError("synthetic host memory metadata failure")

    monkeypatch.setattr(
        memory_benchmark.psutil,
        "virtual_memory",
        fail_virtual_memory,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: pytest.fail("The password workload should not execute."),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_sequential_workload",
        lambda *args, **kwargs: pytest.fail(
            "The sequential runner should not execute."
        ),
    )

    assert main([
        "sequential",
        "--output",
        str(destination),
    ]) == 1

    assert not destination.exists()
    error_output = capsys.readouterr().err
    assert "Resource metadata failure" in error_output
    assert "synthetic host memory metadata failure" in error_output


def test_workload_metadata_marks_unavailable_optional_values_explicitly(
    monkeypatch,
):
    monkeypatch.setattr(os, "process_cpu_count", None, raising=False)
    monkeypatch.setattr(
        memory_benchmark,
        "_argon2_configuration",
        lambda: {},
    )
    monkeypatch.setattr(
        memory_benchmark,
        "_installed_package_version",
        lambda name: "not installed",
    )
    args = memory_benchmark._resolve_cli_configuration(
        build_argument_parser().parse_args(["--mode", "sequential"]),
    )

    metadata = memory_benchmark._collect_workload_metadata(
        experiment_start="start",
        experiment_completion="finish",
        before_virtual_memory=SimpleNamespace(),
        mode="sequential",
        args=args,
    )

    assert metadata["Available CPU count"] == "unavailable"
    assert metadata["Total host memory"] == "unavailable"
    assert metadata["Available host memory before execution"] == "unavailable"
    assert metadata["Argon2-cffi version"] == "not installed"
    assert metadata["Theoretical memory per operation"] == (
        "unavailable (Argon2 configuration unavailable)"
    )
    assert "Argon2 memory cost" not in metadata


@pytest.mark.parametrize(
    "failure",
    [AttributeError("provider unavailable"), OSError("provider failed")],
    ids=["attribute-error", "os-error"],
)
def test_workload_metadata_marks_failing_cpu_count_provider_unavailable(
    monkeypatch,
    failure,
):
    def fail_process_cpu_count():
        raise failure

    monkeypatch.setattr(os, "process_cpu_count", fail_process_cpu_count, raising=False)
    monkeypatch.setattr(memory_benchmark, "_argon2_configuration", lambda: {})
    monkeypatch.setattr(
        memory_benchmark,
        "_installed_package_version",
        lambda name: "available",
    )
    args = memory_benchmark._resolve_cli_configuration(
        build_argument_parser().parse_args(["--mode", "sequential"]),
    )

    metadata = memory_benchmark._collect_workload_metadata(
        experiment_start="start",
        experiment_completion="finish",
        before_virtual_memory=SimpleNamespace(total=1, available=1),
        mode="sequential",
        args=args,
    )

    assert metadata["Available CPU count"] == "unavailable"


def test_argon2_metadata_omits_missing_fields_and_supports_type_repr(
    monkeypatch,
):
    class TypeRepresentation:
        name = None

        def __str__(self):
            return "ArgonType.ID"

    monkeypatch.setattr(
        memory_benchmark.benchmark_security,
        "_password_hasher",
        SimpleNamespace(
            time_cost=3,
            memory_cost=65_536,
            parallelism=2,
            type=TypeRepresentation(),
        ),
    )

    configuration = memory_benchmark._argon2_configuration()

    assert configuration["time_cost"] == "3"
    assert configuration["memory_cost_mib"] == "64.00"
    assert configuration["parallelism"] == "2"
    assert configuration["type"] == "ID"
    assert "hash_len" not in configuration
    assert "salt_len" not in configuration


def test_argon2_metadata_handles_missing_memory_and_type_fields(monkeypatch):
    monkeypatch.setattr(
        memory_benchmark.benchmark_security,
        "_password_hasher",
        None,
    )
    assert memory_benchmark._argon2_configuration() == {}

    monkeypatch.setattr(
        memory_benchmark.benchmark_security,
        "_password_hasher",
        SimpleNamespace(
            time_cost=2,
            memory_cost=None,
            parallelism=1,
            type=None,
        ),
    )
    configuration = memory_benchmark._argon2_configuration()

    assert configuration == {
        "time_cost": "2",
        "parallelism": "1",
    }


def test_cli_mode_alias_requirement_defaults_without_real_workload(capsys):
    assert main([
        "--mode",
        "requirement",
        "--desired-operations",
        "1",
        "--baseline-memory",
        "0",
    ]) == 0

    assert "MEMORY REQUIREMENT ESTIMATE" in capsys.readouterr().out


def test_missing_installed_package_metadata_is_explicit(monkeypatch):
    def unavailable_version(distribution_name):
        raise memory_benchmark.PackageNotFoundError(distribution_name)

    monkeypatch.setattr(memory_benchmark, "version", unavailable_version)

    assert memory_benchmark._installed_package_version("missing-package") == (
        "not installed"
    )


def test_cli_infeasible_capacity_returns_success(capsys):
    assert main([
        "capacity",
        "--container-memory",
        "100",
        "--baseline-memory",
        "90",
    ]) == 0
    assert "WARNING:" in capsys.readouterr().out


def test_cli_runtime_failure_has_exit_code_one(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: None,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: "hash",
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_sequential_workload",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            RuntimeError("Synthetic execution failure")
        ),
    )

    assert main([
        "sequential",
        "--iterations",
        "1",
    ]) == 1
    assert "Synthetic execution failure" in capsys.readouterr().err


def test_cli_keyboard_interrupt_returns_130(
    monkeypatch,
    capsys,
):
    monkeypatch.setattr(
        memory_benchmark,
        "_check_concurrent_memory_safety",
        lambda *args: None,
    )
    monkeypatch.setattr(
        memory_benchmark,
        "psutil",
        SimpleNamespace(
            virtual_memory=lambda: SimpleNamespace(
                total=1024**3,
                available=512 * 1024**2,
            ),
        ),
    )
    monkeypatch.setattr(
        memory_benchmark,
        "password_hashing_workload",
        lambda: "hash",
    )
    monkeypatch.setattr(
        memory_benchmark,
        "run_sequential_workload",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            KeyboardInterrupt()
        ),
    )

    assert main(["sequential"]) == 130
    assert "interrupted" in capsys.readouterr().err.lower()


def _cli_subprocess_environment(tmp_path):
    support_path = tmp_path / "cli_test_support"
    support_path.mkdir()
    (support_path / "sitecustomize.py").write_text(
        "\n".join(
            [
                "import psutil",
                "import security",
                "from types import SimpleNamespace",
                "security.hash_password = lambda password: 'synthetic-hash'",
                (
                    "security.verify_password = "
                    "lambda password, stored_hash: "
                    "stored_hash == 'synthetic-hash'"
                ),
                (
                    "psutil.virtual_memory = lambda: "
                    "SimpleNamespace("
                    "total=64 * 1024**3, "
                    "available=64 * 1024**3)"
                ),
                "",
            ]
        ),
        encoding="utf-8",
    )
    env = os.environ.copy()
    existing_pythonpath = env.get("PYTHONPATH")
    env["PYTHONPATH"] = os.pathsep.join(
        part
        for part in (
            str(support_path),
            existing_pythonpath,
        )
        if part
    )
    return env


def _run_cli_module(argv, env):
    repository_root = Path(memory_benchmark.__file__).resolve().parents[1]
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.benchmark_password_memory",
            *argv,
        ],
        cwd=repository_root,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    "argv, expected_report",
    [
        (
            [
                "sequential",
                "--workload",
                "hashing",
                "--iterations",
                "1",
            ],
            "SEQUENTIAL MEMORY BENCHMARK",
        ),
        (
            [
                "--mode",
                "sequential",
                "--workload",
                "verification",
                "--iterations",
                "1",
            ],
            "SEQUENTIAL MEMORY BENCHMARK",
        ),
        (
            [
                "concurrent",
                "--workload",
                "hashing",
                "--workers",
                "1",
            ],
            "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT",
        ),
        (
            [
                "--mode",
                "concurrent",
                "--workload",
                "verification",
                "--workers",
                "1",
            ],
            "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT",
        ),
        (
            [
                "concurrent",
                "--workload",
                "hashing",
                "--workers",
                "1",
                "--batches",
                "2",
                "--recovery-seconds",
                "0",
            ],
            "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT",
        ),
    ],
    ids=[
        "sequential-hashing-subcommand",
        "sequential-verification-mode",
        "concurrent-hashing-subcommand",
        "concurrent-verification-mode",
        "sustained-hashing-subcommand",
    ],
)
def test_cli_module_entry_dispatches_password_workloads(
    tmp_path,
    argv,
    expected_report,
):
    completed = _run_cli_module(
        argv,
        _cli_subprocess_environment(tmp_path),
    )

    assert completed.returncode == 0, completed.stderr
    assert expected_report in completed.stdout
    assert "synthetic-hash" not in completed.stdout
    assert "BenchmarkPassword123!" not in completed.stdout
    assert "NameError" not in completed.stderr


def test_cli_module_entry_is_after_workload_definitions():
    source_path = Path(memory_benchmark.__file__)
    module_ast = ast.parse(source_path.read_text(encoding="utf-8"))
    entry_index = next(
        index
        for index, node in enumerate(module_ast.body)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "__name__"
    )
    definition_indexes = {
        node.name: index
        for index, node in enumerate(module_ast.body)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }

    for function_name in (
        "password_hashing_workload",
        "create_password_verification_workload",
        "build_argument_parser",
        "main",
    ):
        assert definition_indexes[function_name] < entry_index
        assert callable(getattr(memory_benchmark, function_name))


@pytest.mark.parametrize(
    "argv",
    [
        ["capacity", "--container-memory", "2048"],
        [
            "capacity",
            "--container-memory",
            "2048",
            "--baseline-memory",
            "150",
            "--workers",
            "4",
        ],
        [
            "--mode",
            "capacity",
            "--container-memory",
            "2048",
            "--baseline-memory",
            "150",
            "--workers",
            "4",
        ],
    ],
    ids=[
        "missing-required-baseline",
        "incompatible-subcommand-argument",
        "incompatible-mode-argument",
    ],
)
def test_cli_module_entry_rejects_missing_or_incompatible_arguments(
    tmp_path,
    argv,
):
    completed = _run_cli_module(
        argv,
        _cli_subprocess_environment(tmp_path),
    )

    assert completed.returncode == 2