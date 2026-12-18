from __future__ import annotations

import argparse
import json
import subprocess
import sys
from dataclasses import FrozenInstanceError, replace
from datetime import datetime, timedelta, timezone
from decimal import (
    Decimal,
    InvalidOperation,
    Overflow,
    ROUND_DOWN,
    getcontext,
    localcontext,
)
from pathlib import Path
from statistics import median
from types import SimpleNamespace

import pytest

import benchmarks.comparative_password_memory as comparative_password_memory
from benchmarks.comparative_password_memory import (
    Argon2Parameters,
    CompletenessPolicy,
    ConfigurationRequirements,
    COMPARATIVE_REPORT_SCHEMA_VERSION,
    ComparativePasswordMemoryAnalysis,
    DatasetEvidenceNote,
    DatasetSpec,
    DatasetValidationError,
    EnvironmentCompatibilityPolicy,
    ExperimentRecord,
    ExperimentScenario,
    FORMAL_PASSWORD_MEMORY_DATASET_SPEC,
    LEGACY_FORMAT_IDENTIFIER,
    LegacyReportParseError,
    MemoryPredictionObservation,
    RegressionObservation,
    ValidatedExperiment,
    ValidatedExperimentDataset,
    analyze_computational_scaling,
    analyze_comparative_password_memory,
    analyze_memory_scaling,
    analyze_memory_predictions,
    analyze_sustained_memory,
    analyze_workload_comparisons,
    build_argument_parser,
    calculate_prediction_error_statistics,
    calculate_coefficient_of_variation,
    compare_metric,
    comparative_analysis_to_dict,
    detect_mad_anomalies,
    estimate_empirical_memory,
    fit_linear_regression,
    format_comparative_report,
    format_comparative_json,
    load_experiment_dataset,
    parse_legacy_report,
    parse_legacy_report_text,
    validate_dataset,
    main,
    validate_dataset_spec,
)


def _format(value: Decimal | int, places: int = 2) -> str:
    return f"{value:.{places}f}"


def _statistics_group(
    label: str,
    values: list[Decimal],
    unit: str,
) -> list[str]:
    mean_value = sum(values, Decimal(0)) / len(values)
    variance = sum(
        ((value - mean_value) ** 2 for value in values),
        Decimal(0),
    ) / len(values)
    return [
        f"  {label}:",
        f"    Count                : {len(values)}",
        f"    Minimum              : {_format(min(values))} {unit}",
        f"    Maximum              : {_format(max(values))} {unit}",
        f"    Mean                 : {_format(mean_value)} {unit}",
        f"    Median               : {_format(median(values))} {unit}",
        f"    Standard deviation   : {_format(variance.sqrt())} {unit}",
    ]


def _synthetic_report(
    *,
    source_name: str = "memory-concurrent-hashing-w01-b2.txt",
    workload: str = "hashing",
    baselines: tuple[Decimal, ...] = (Decimal("100.00"), Decimal("100.00")),
    finals: tuple[Decimal, ...] = (Decimal("100.00"), Decimal("100.00")),
    increments: tuple[Decimal, ...] = (Decimal("64.00"), Decimal("64.00")),
    workers: int = 1,
    argon_memory_cost_kib: int = 65536,
    expected_memory_per_worker_mib: Decimal = Decimal("64.000000"),
    estimated_memory_per_worker_mib: Decimal = Decimal("65.000000"),
    durations: tuple[Decimal, ...] | None = None,
    duration_p95_ms: Decimal | None = None,
    duration_p99_ms: Decimal | None = None,
) -> tuple[str, Path]:
    batch_count = len(baselines)
    assert len(finals) == batch_count
    assert len(increments) == batch_count
    if durations is None:
        durations = (Decimal("100.00"),) * batch_count
    assert len(durations) == batch_count
    rows = []
    for index, (baseline, final, incremental) in enumerate(
        zip(baselines, finals, increments, strict=True),
        start=1,
    ):
        duration = durations[index - 1]
        rows.append(
            {
                "number": index,
                "operations": workers,
                "baseline": baseline,
                "peak": baseline + incremental,
                "incremental": incremental,
                "final": final,
                "residual": final - baseline,
                "duration": duration,
                "throughput": Decimal(workers * 1000) / duration,
                "samples": 2,
            }
        )

    def field(label: str, value: str) -> str:
        return f"  {label:<42}: {value}"

    lines = [
        "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT",
        "=" * 68,
        "",
        "A. REPORT IDENTIFICATION",
        field(
            "Workload",
            "Password hashing" if workload == "hashing" else "Password verification",
        ),
        field("Workers", str(workers)),
        field("Completed batches", str(batch_count)),
        field("Completed operations", str(batch_count * workers)),
        "",
        "B. RSS MEMORY SUMMARY (MiB)",
    ]
    report_baseline = rows[0]["baseline"]
    report_final = rows[-1]["final"]
    report_peak = max(
        [report_baseline, report_final, *(row["peak"] for row in rows)]
    )
    for label, value in (
        ("Baseline RSS", report_baseline),
        ("Maximum observed RSS", report_peak),
        ("Final RSS", report_final),
        ("Peak incremental RSS", report_peak - report_baseline),
        ("Experiment residual RSS", report_final - report_baseline),
    ):
        lines.append(field(label, f"{_format(value)} MiB"))

    lines.extend(["", "C. BATCH RSS STATISTICS (MiB)"])
    for label, key in (
        ("Baseline RSS", "baseline"),
        ("Peak RSS", "peak"),
        ("Final RSS", "final"),
        ("Incremental RSS", "incremental"),
        ("Residual RSS", "residual"),
    ):
        lines.extend(
            _statistics_group(
                label,
                [row[key] for row in rows],
                "MiB",
            )
        )

    durations = [row["duration"] for row in rows]
    duration_sum = sum(durations, Decimal(0))
    lines.extend(["", "D. BATCH DURATION (ms)"])
    lines.extend(_statistics_group("Duration statistics", durations, "ms"))
    sorted_durations = sorted(durations)

    def linear_percentile(percentile: Decimal) -> Decimal:
        position = Decimal(len(sorted_durations) - 1) * percentile
        lower = int(position)
        upper = min(lower + 1, len(sorted_durations) - 1)
        fraction = position - Decimal(lower)
        return (
            sorted_durations[lower]
            + (sorted_durations[upper] - sorted_durations[lower]) * fraction
        )

    p95_value = (
        duration_p95_ms
        if duration_p95_ms is not None
        else linear_percentile(Decimal("0.95"))
    )
    p99_value = (
        duration_p99_ms
        if duration_p99_ms is not None
        else linear_percentile(Decimal("0.99"))
    )
    for label, value in (
        ("P50", median(durations)),
        ("P95", p95_value),
        ("P99", p99_value),
    ):
        lines.append(field(label, f"{_format(value)} ms"))
    lines.append(field("Total active batch duration", f"{_format(duration_sum)} ms"))

    throughputs = [row["throughput"] for row in rows]
    lines.extend(["", "E. THROUGHPUT (operations/second)"])
    lines.extend(
        _statistics_group("Per-batch throughput", throughputs, "ops/s")
    )
    lines.append(
        field(
            "Aggregate active-batch throughput",
            f"{_format(Decimal(batch_count * workers) * 1000 / duration_sum)} ops/s",
        )
    )

    expected_per_worker = expected_memory_per_worker_mib
    expected_batch = expected_per_worker * workers
    observed_mean = (
        sum((row["incremental"] for row in rows), Decimal(0))
        / batch_count
    )
    signed_error = observed_mean - expected_batch
    lines.extend(["", "F. MEMORY PREDICTION (MiB)"])
    for label, value in (
        ("Expected memory per worker", expected_per_worker),
        ("Expected batch memory", expected_batch),
        ("Mean observed batch memory", observed_mean),
        ("Mean observed memory per worker", observed_mean / workers),
        ("Signed prediction error", signed_error),
        ("Absolute prediction error", abs(signed_error)),
    ):
        lines.append(field(label, f"{_format(value)} MiB"))
    lines.append(
        field(
            "Percentage prediction error",
            f"{_format(abs(signed_error) * 100 / expected_batch, 4)}%",
        )
    )

    lines.extend(["", "G. MEMORY GROWTH (MiB)"])
    for label, value in (
        ("First batch baseline RSS", rows[0]["baseline"]),
        ("Last batch baseline RSS", rows[-1]["baseline"]),
        ("Baseline RSS growth", rows[-1]["baseline"] - rows[0]["baseline"]),
        ("First batch final RSS", rows[0]["final"]),
        ("Last batch final RSS", rows[-1]["final"]),
        ("Final RSS growth", rows[-1]["final"] - rows[0]["final"]),
        ("Experiment residual RSS", report_final - report_baseline),
    ):
        lines.append(field(label, f"{_format(value)} MiB"))

    sample_count = batch_count * 2
    lines.extend(["", "H. MEMORY SAMPLING QUALITY"])
    lines.append(field("Total memory samples", str(sample_count)))
    lines.append(field("Measured adjacent-sample intervals", str(batch_count)))
    lines.extend(
        _statistics_group(
            "Adjacent-sample interval statistics",
            [Decimal("1.00")] * batch_count,
            "ms",
        )
    )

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
    for row in rows:
        lines.append(
            f"{row['number']:5d} | {row['operations']:10d} | "
            f"{_format(row['baseline']):>12} | {_format(row['peak']):>8} | "
            f"{_format(row['incremental']):>15} | {_format(row['final']):>9} | "
            f"{_format(row['residual']):>11} | {_format(row['duration']):>11} | "
            f"{_format(row['throughput']):>16} | {row['samples']:7d}"
        )
    lines.extend(
        [
            "",
            "J. INTERPRETATION LIMITATIONS",
            "  No synthetic workload is executed by this fixture.",
            "",
            "REPRODUCIBILITY METADATA",
            "  Report-level metadata follows.",
            "",
            "CLI REPRODUCIBILITY METADATA",
            "=" * 68,
            field("UTC experiment start", "2026-01-01T10:00:00Z"),
            field("UTC experiment completion", "2026-01-01T10:01:00Z"),
            field("Python version", "3.14.4"),
            field("Operating system", "Windows"),
            field("Machine architecture", "AMD64"),
            field("Logical CPU count", "1"),
            field("Available CPU count", "1"),
            field("Total host memory", "1024.00 MiB"),
            field("Available host memory before execution", "512.00 MiB"),
            field("Argon2-cffi version", "25.1.0"),
            field("psutil version", "7.2.2"),
            field("Actual workload mode", "concurrent"),
            field("Configured sampling interval", "0.001000 seconds"),
            field("Argon2 time cost", "3"),
            field("Argon2 memory cost", str(argon_memory_cost_kib)),
            field(
                "Argon2 memory cost MiB",
                _format(Decimal(argon_memory_cost_kib) / Decimal(1024)),
            ),
            field("Argon2 parallelism", "4"),
            field("Argon2 hash length", "32"),
            field("Argon2 salt length", "16"),
            field("Argon2 type", "ID"),
            field(
                "Actual workload",
                "Password hashing"
                if workload == "hashing"
                else "Password verification",
            ),
            field("Worker count", str(workers)),
            field("Batch count", str(batch_count)),
            field(
                "Theoretical expected memory per worker",
                f"{expected_memory_per_worker_mib:.6f} MiB",
            ),
            field(
                "Advisory memory safety configuration",
                f"{estimated_memory_per_worker_mib:.6f} MiB per worker plus "
                "512.000000 MiB available-memory reserve",
            ),
            field("Configured recovery interval", "0.500000 seconds"),
            field(
                "Observed sampling intervals",
                "See concurrent batch sampling statistics",
            ),
            "",
            "CONFIGURATION AND OBSERVATION NOTES",
            "  Values are deterministic synthetic report fixture data.",
        ]
    )
    return "\n".join(lines), Path(source_name)


def _replace_first(text: str, old: str, new: str) -> str:
    assert old in text
    return text.replace(old, new, 1)


def _set_field_value(text: str, label: str, value: str) -> str:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        prefix, separator, _ = line.partition(":")
        if separator and prefix.strip() == label:
            lines[index] = f"{prefix}: {value}"
            return "\n".join(lines)
    raise AssertionError(f"field not found: {label}")


def _set_field_value_in_range(
    text: str,
    label: str,
    value: str,
    start_heading: str | int,
    end_prefix: str | int,
) -> str:
    lines = text.splitlines()
    start = (
        lines.index(start_heading)
        if isinstance(start_heading, str)
        else start_heading
    )
    end = (
        end_prefix
        if isinstance(end_prefix, int)
        else next(
            index
            for index, line in enumerate(lines)
            if index > start and line.startswith(end_prefix)
        )
    )
    for index in range(start + 1, end):
        prefix, separator, _ = lines[index].partition(":")
        if separator and prefix.strip() == label:
            lines[index] = f"{prefix}: {value}"
            return "\n".join(lines)
    raise AssertionError(f"field not found in section: {label}")


def _remove_field(text: str, label: str) -> str:
    lines = text.splitlines()
    filtered = [
        line
        for line in lines
        if not (":" in line and line.partition(":")[0].strip() == label)
    ]
    assert len(filtered) < len(lines)
    return "\n".join(filtered)


def _duplicate_field(text: str, label: str) -> str:
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if ":" in line and line.partition(":")[0].strip() == label:
            lines.insert(index + 1, line)
            return "\n".join(lines)
    raise AssertionError(f"field not found: {label}")


def _parse(text: str, source_path: Path | None = None):
    if source_path is None:
        source_path = Path("memory-concurrent-hashing-w01-b2.txt")
    return parse_legacy_report_text(text, source_path=source_path)


def _scenario(
    identifier: str = "T-01",
    *,
    workload: str = "hashing",
    run_kind: str = "concurrent",
    workers: int = 1,
    batches: int = 2,
) -> ExperimentScenario:
    return ExperimentScenario(
        experiment_identifier=identifier,
        workload=workload,
        run_kind=run_kind,
        expected_worker_count=workers,
        expected_batch_count=batches,
        expected_operation_count=workers * batches,
    )


def _configuration_requirements(**overrides) -> ConfigurationRequirements:
    values = {
        "argon2_parameters": Argon2Parameters(
            algorithm_type="ID",
            time_cost=3,
            memory_cost_kib=65536,
            parallelism=4,
            hash_length=32,
            salt_length=16,
        ),
        "expected_memory_per_worker_mib": Decimal("64"),
        "estimated_memory_per_worker_mib": Decimal("65"),
        "minimum_available_memory_reserve_mib": Decimal("512"),
        "requested_sampling_interval_seconds": Decimal("0.001"),
        "configured_recovery_interval_seconds": Decimal("0.5"),
        "require_uniform_control_configuration": True,
    }
    values.update(overrides)
    return ConfigurationRequirements(**values)


def _dataset_spec(
    scenarios: tuple[ExperimentScenario, ...] | None = None,
    *,
    require_all: bool = True,
    reject_unexpected: bool = True,
    configuration_requirements: ConfigurationRequirements | None = None,
    environment_policy: EnvironmentCompatibilityPolicy | None = None,
    external_notes: tuple[DatasetEvidenceNote, ...] = (),
) -> DatasetSpec:
    if scenarios is None:
        scenarios = (_scenario(),)
    return DatasetSpec(
        dataset_identifier="synthetic-test-dataset",
        expected_scenarios=scenarios,
        configuration_requirements=(
            configuration_requirements or _configuration_requirements()
        ),
        completeness_policy=CompletenessPolicy(
            require_all_expected_scenarios=require_all,
            reject_unexpected_scenarios=reject_unexpected,
        ),
        environment_compatibility_policy=(
            environment_policy or EnvironmentCompatibilityPolicy()
        ),
        external_evidence_notes=external_notes,
    )


def _record(
    *,
    source_name: str = "memory-concurrent-hashing-w01-b2.txt",
    workload: str = "hashing",
    workers: int = 1,
    baselines: tuple[Decimal, ...] = (Decimal("100.00"), Decimal("100.00")),
    finals: tuple[Decimal, ...] = (Decimal("100.00"), Decimal("100.00")),
    increments: tuple[Decimal, ...] = (Decimal("64.00"), Decimal("64.00")),
    argon_memory_cost_kib: int = 65536,
    expected_memory_per_worker_mib: Decimal = Decimal("64.000000"),
    estimated_memory_per_worker_mib: Decimal = Decimal("65.000000"),
    durations: tuple[Decimal, ...] | None = None,
    duration_p95_ms: Decimal | None = None,
    duration_p99_ms: Decimal | None = None,
    source_directory: str = "",
):
    text, path = _synthetic_report(
        source_name=source_name,
        workload=workload,
        workers=workers,
        baselines=baselines,
        finals=finals,
        increments=increments,
        argon_memory_cost_kib=argon_memory_cost_kib,
        expected_memory_per_worker_mib=expected_memory_per_worker_mib,
        estimated_memory_per_worker_mib=estimated_memory_per_worker_mib,
        durations=durations,
        duration_p95_ms=duration_p95_ms,
        duration_p99_ms=duration_p99_ms,
    )
    if source_directory:
        path = Path(source_directory) / path.name
    return parse_legacy_report_text(text, source_path=path)


def _analysis_dataset(
    records: tuple[ExperimentRecord, ...],
    *,
    configuration_requirements: ConfigurationRequirements | None = None,
) -> ValidatedExperimentDataset:
    scenarios = tuple(
        _scenario(
            f"EXP-{index:02d}",
            workload=(
                "hashing"
                if record.config.workload == "Password hashing"
                else "verification"
            ),
            run_kind=record.config.run_kind,
            workers=record.config.worker_count,
            batches=record.config.configured_batch_count,
        )
        for index, record in enumerate(records, start=1)
    )
    return validate_dataset(
        records,
        _dataset_spec(
            scenarios,
            configuration_requirements=configuration_requirements,
        ),
    )


def _mean_ratio_records() -> tuple[ExperimentRecord, ...]:
    return (
        _record(
            source_name="memory-concurrent-hashing-w01-b2.txt",
            increments=(Decimal("10.00"), Decimal("10.00")),
        ),
        _record(
            source_name="memory-concurrent-hashing-w02-b2.txt",
            workers=2,
            increments=(Decimal("20.00"), Decimal("20.00")),
        ),
        _record(
            source_name="memory-concurrent-verification-w01-b2.txt",
            workload="verification",
            increments=(Decimal("30.00"), Decimal("30.00")),
        ),
        _record(
            source_name="memory-concurrent-verification-w02-b2.txt",
            workload="verification",
            workers=2,
            increments=(Decimal("80.00"), Decimal("80.00")),
        ),
        _record(
            source_name="memory-sustained-hashing-w04-b2.txt",
            workers=4,
            increments=(Decimal("400.00"), Decimal("400.00")),
        ),
    )


def _scaling_records(
    *,
    hashing_values: tuple[str, str, str, str] = ("10", "21", "43", "82"),
    verification_values: tuple[str, str, str, str] = ("20", "44", "86", "180"),
    include_sustained: bool = False,
    batch_counts: tuple[int, ...] = (2, 2, 2, 2, 2, 2, 2, 2),
) -> tuple[ExperimentRecord, ...]:
    records: list[ExperimentRecord] = []
    for workload, label, values in (
        ("hashing", "hashing", hashing_values),
        ("verification", "verification", verification_values),
    ):
        for workers, value in zip((1, 2, 4, 8), values, strict=True):
            incremental = Decimal(value)
            batch_count = batch_counts[len(records)]
            records.append(
                _record(
                    source_name=(
                        f"memory-concurrent-{workload}-w{workers:02d}-"
                        f"b{batch_count}.txt"
                    ),
                    workload=label,
                    workers=workers,
                    baselines=(Decimal("100.00"),) * batch_count,
                    finals=(Decimal("100.00"),) * batch_count,
                    increments=(incremental,) * batch_count,
                )
            )
    if include_sustained:
        records.append(
            _record(
                source_name="memory-sustained-hashing-w04-b2.txt",
                workers=4,
                increments=(Decimal("1000"), Decimal("1000")),
            )
        )
    return tuple(records)


def _workload_comparison_records() -> tuple[ExperimentRecord, ...]:
    records: list[ExperimentRecord] = []
    for workload, is_verification in (
        ("hashing", False),
        ("verification", True),
    ):
        for workers in (1, 2, 4, 8):
            increments = (
                (Decimal(65 * workers), Decimal(67 * workers))
                if is_verification
                else (Decimal(64 * workers), Decimal(65 * workers))
            )
            durations = (
                (Decimal("80"), Decimal("100"))
                if is_verification
                else (Decimal("100"), Decimal("120"))
            )
            records.append(
                _record(
                    source_name=(
                        f"memory-concurrent-{workload}-w{workers:02d}-b2.txt"
                    ),
                    workload=workload,
                    workers=workers,
                    increments=increments,
                    durations=durations,
                    duration_p95_ms=(
                        min(durations)
                        + (max(durations) - min(durations)) * Decimal("0.95")
                    ),
                    duration_p99_ms=(
                        min(durations)
                        + (max(durations) - min(durations)) * Decimal("0.99")
                    ),
                )
            )

    sustained_batch_count = 100
    for workload, is_verification in (
        ("hashing", False),
        ("verification", True),
    ):
        duration = Decimal("120") if is_verification else Decimal("100")
        incremental = Decimal("264") if is_verification else Decimal("256")
        records.append(
            _record(
                source_name=(
                    f"memory-sustained-{workload}-w04-b100.txt"
                ),
                workload=workload,
                workers=4,
                baselines=(Decimal("100.00"),) * sustained_batch_count,
                finals=(Decimal("100.00"),) * sustained_batch_count,
                increments=(incremental,) * sustained_batch_count,
                durations=(duration,) * sustained_batch_count,
                duration_p95_ms=duration,
                duration_p99_ms=duration,
            )
        )
    return tuple(records)


def _computational_scaling_records(
    *,
    worker_counts: tuple[int, ...] = (1, 2, 4, 8),
    hashing_durations: dict[int, tuple[Decimal, ...]] | None = None,
    verification_durations: dict[int, tuple[Decimal, ...]] | None = None,
    hashing_memory: dict[int, Decimal] | None = None,
    verification_memory: dict[int, Decimal] | None = None,
    duration_percentiles: dict[
        str,
        dict[int, tuple[Decimal, Decimal]],
    ] | None = None,
    include_sustained: bool = False,
) -> tuple[ExperimentRecord, ...]:
    records: list[ExperimentRecord] = []
    workload_values = (
        ("hashing", hashing_durations, hashing_memory),
        ("verification", verification_durations, verification_memory),
    )
    for workload, durations_by_worker, memory_by_worker in workload_values:
        for workers in worker_counts:
            durations = (
                durations_by_worker.get(
                    workers,
                    (Decimal("100"), Decimal("100")),
                )
                if durations_by_worker is not None
                else (Decimal("100"), Decimal("100"))
            )
            memory = (
                memory_by_worker.get(
                    workers,
                    Decimal(100 * workers),
                )
                if memory_by_worker is not None
                else Decimal(100 * workers)
            )
            percentiles = (
                duration_percentiles.get(workload, {}).get(workers)
                if duration_percentiles is not None
                else None
            )
            records.append(
                _record(
                    source_name=(
                        f"memory-concurrent-{workload}-"
                        f"w{workers:02d}-b2.txt"
                    ),
                    workload=workload,
                    workers=workers,
                    increments=(memory, memory),
                    durations=durations,
                    duration_p95_ms=(
                        percentiles[0] if percentiles is not None else None
                    ),
                    duration_p99_ms=(
                        percentiles[1] if percentiles is not None else None
                    ),
                )
            )
    if include_sustained:
        records.append(
            _record(
                source_name="memory-sustained-hashing-w04-b2.txt",
                workers=4,
                increments=(Decimal("400"), Decimal("400")),
            )
        )
    return tuple(records)


def _computational_scaling_dataset() -> ValidatedExperimentDataset:
    return _analysis_dataset(_computational_scaling_records())


def _replace_computational_summary(
    dataset: ValidatedExperimentDataset,
    experiment_identifier: str,
    **summary_changes: object,
) -> ValidatedExperimentDataset:
    experiments = tuple(
        replace(
            experiment,
            record=replace(
                experiment.record,
                summary=replace(
                    experiment.record.summary,
                    **summary_changes,
                ),
            ),
        )
        if experiment.experiment_identifier == experiment_identifier
        else experiment
        for experiment in dataset.experiments
    )
    return replace(dataset, experiments=experiments)


def _sustained_memory_records(
    *,
    hashing_baselines: tuple[Decimal, ...] | None = None,
    hashing_finals: tuple[Decimal, ...] | None = None,
    hashing_increments: tuple[Decimal, ...] | None = None,
    hashing_durations: tuple[Decimal, ...] | None = None,
    verification_baselines: tuple[Decimal, ...] | None = None,
    verification_finals: tuple[Decimal, ...] | None = None,
    verification_increments: tuple[Decimal, ...] | None = None,
    verification_durations: tuple[Decimal, ...] | None = None,
) -> tuple[ExperimentRecord, ExperimentRecord]:
    batch_count = 100

    def values(
        candidate: tuple[Decimal, ...] | None,
        default: Decimal,
    ) -> tuple[Decimal, ...]:
        result = candidate or (default,) * batch_count
        assert len(result) == batch_count
        return result

    records = []
    for workload, baselines, finals, increments, durations in (
        (
            "hashing",
            hashing_baselines,
            hashing_finals,
            hashing_increments,
            hashing_durations,
        ),
        (
            "verification",
            verification_baselines,
            verification_finals,
            verification_increments,
            verification_durations,
        ),
    ):
        baseline_values = values(baselines, Decimal("100"))
        final_values = values(finals, Decimal("100"))
        increment_values = values(increments, Decimal("64"))
        duration_values = values(durations, Decimal("100"))
        records.append(
            _record(
                source_name=(
                    f"memory-sustained-{workload}-w04-b100.txt"
                ),
                workload=workload,
                workers=4,
                baselines=baseline_values,
                finals=final_values,
                increments=increment_values,
                durations=duration_values,
                duration_p95_ms=max(duration_values),
                duration_p99_ms=max(duration_values),
            )
        )
    return records[0], records[1]


def test_computational_scaling_calculates_linear_sublinear_and_superlinear_values() -> None:
    dataset = _analysis_dataset(
        _computational_scaling_records(
            hashing_durations={
                1: (Decimal("100"), Decimal("100")),
                2: (Decimal("100"), Decimal("100")),
                4: (Decimal("200"), Decimal("200")),
                8: (Decimal("50"), Decimal("50")),
            },
            hashing_memory={
                1: Decimal("100"),
                2: Decimal("100"),
                4: Decimal("200"),
                8: Decimal("400"),
            },
        )
    )

    analysis = analyze_computational_scaling(dataset)
    points = analysis.hashing.points
    linear, sublinear, superlinear = points[1], points[2], points[3]

    assert analysis.calculation_precision == 34
    assert linear.speedup == Decimal("2")
    assert linear.scaling_efficiency_percentage == Decimal("100")
    assert linear.ideal_linear_throughput_ops_per_second == Decimal("20")
    assert linear.signed_throughput_difference_ops_per_second == 0
    assert linear.relative_throughput_difference_percentage == 0
    assert sublinear.speedup == Decimal("2")
    assert sublinear.scaling_efficiency_percentage == Decimal("50")
    assert sublinear.ideal_linear_throughput_ops_per_second == Decimal("40")
    assert sublinear.signed_throughput_difference_ops_per_second == Decimal("-20")
    assert sublinear.relative_throughput_difference_percentage == Decimal("-50")
    assert superlinear.speedup == Decimal("16")
    assert superlinear.scaling_efficiency_percentage == Decimal("200")
    assert superlinear.signed_throughput_difference_ops_per_second == Decimal("80")
    assert superlinear.relative_throughput_difference_percentage == Decimal("100")
    assert analysis.hashing.has_apparent_superlinear_speedup
    assert points[3].mean_duration_inflation_percentage == Decimal("-50")


def test_computational_scaling_calculates_resource_efficiency_relative_to_baseline() -> None:
    analysis = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("100")),
                    2: (Decimal("100"), Decimal("100")),
                    4: (Decimal("200"), Decimal("200")),
                    8: (Decimal("50"), Decimal("50")),
                },
                hashing_memory={
                    1: Decimal("100"),
                    2: Decimal("100"),
                    4: Decimal("200"),
                    8: Decimal("400"),
                },
            )
        )
    )

    baseline, two_workers = analysis.hashing.points[:2]
    assert baseline.resource_efficiency.incremental_rss_gib == (
        Decimal("100") / Decimal("1024")
    )
    assert baseline.resource_efficiency.operations_per_second_per_mib == Decimal(
        "0.1"
    )
    assert baseline.resource_efficiency.operations_per_second_per_gib == Decimal(
        "102.4"
    )
    assert baseline.resource_efficiency.relative_efficiency_to_one_worker == 1
    assert (
        two_workers.resource_efficiency.operations_per_second_per_gib
        == Decimal("204.8")
    )
    assert two_workers.resource_efficiency.relative_efficiency_to_one_worker == 2
    assert (
        two_workers.resource_efficiency
        .efficiency_change_from_one_worker_percentage
        == 100
    )


def test_computational_scaling_calculates_mean_and_tail_duration_inflation() -> None:
    analysis = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("200")),
                    2: (Decimal("200"), Decimal("400")),
                    4: (Decimal("200"), Decimal("200")),
                    8: (Decimal("200"), Decimal("200")),
                },
                duration_percentiles={
                    "hashing": {
                        1: (Decimal("195"), Decimal("199")),
                        2: (Decimal("390"), Decimal("398")),
                    }
                },
            )
        )
    )

    two_workers = analysis.hashing.points[1]
    assert two_workers.mean_duration_ratio_to_one_worker == Decimal("2")
    assert two_workers.mean_duration_inflation_percentage == Decimal("100")
    assert two_workers.p95_duration_ratio_to_one_worker == Decimal("2")
    assert two_workers.p95_duration_inflation_percentage == Decimal("100")
    assert two_workers.p99_duration_ratio_to_one_worker is not None
    _assert_decimal_close(
        two_workers.p99_duration_ratio_to_one_worker,
        Decimal("398") / Decimal("199"),
    )
    assert two_workers.p99_duration_inflation_percentage is not None
    _assert_decimal_close(
        two_workers.p99_duration_inflation_percentage,
        (Decimal("398") / Decimal("199") - Decimal(1)) * Decimal(100),
    )


def test_marginal_analysis_preserves_zero_and_positive_memory_changes() -> None:
    analysis = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("100")),
                    2: (Decimal("100"), Decimal("100")),
                    4: (Decimal("200"), Decimal("200")),
                    8: (Decimal("50"), Decimal("50")),
                },
                hashing_memory={
                    1: Decimal("100"),
                    2: Decimal("100"),
                    4: Decimal("200"),
                    8: Decimal("400"),
                },
            )
        )
    )

    first, second, third = analysis.hashing.marginal_analyses
    assert first.additional_workers == 1
    assert first.additional_throughput_ops_per_second == Decimal("10")
    assert first.relative_throughput_improvement_percentage == Decimal("100")
    assert first.additional_throughput_per_added_worker_ops_per_second == 10
    assert first.additional_memory_mib == 0
    assert first.additional_throughput_per_additional_gib_ops_per_second is None
    assert first.marginal_memory_status == "zero"
    assert second.additional_throughput_ops_per_second == 0
    assert second.additional_memory_mib == Decimal("100")
    assert second.additional_throughput_per_additional_gib_ops_per_second == 0
    assert second.relative_mean_batch_duration_change_percentage == 100
    assert third.additional_workers == 4
    assert third.additional_throughput_ops_per_second == Decimal("140")
    assert third.relative_throughput_improvement_percentage == Decimal("700")
    assert third.additional_throughput_per_added_worker_ops_per_second == 35
    assert third.additional_throughput_per_additional_gib_ops_per_second == (
        Decimal("716.8")
    )
    assert third.relative_mean_batch_duration_change_percentage == Decimal("-75")


def test_marginal_analysis_preserves_negative_throughput_and_memory_changes() -> None:
    analysis = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("100")),
                    2: (Decimal("100"), Decimal("100")),
                    4: (Decimal("50"), Decimal("50")),
                    8: (Decimal("200"), Decimal("200")),
                },
                hashing_memory={
                    1: Decimal("100"),
                    2: Decimal("200"),
                    4: Decimal("300"),
                    8: Decimal("250"),
                },
            )
        )
    )

    last = analysis.hashing.marginal_analyses[-1]
    assert last.additional_throughput_ops_per_second == Decimal("-40")
    assert last.relative_throughput_improvement_percentage == Decimal("-50")
    assert last.additional_memory_mib == Decimal("-50")
    assert last.additional_throughput_per_additional_gib_ops_per_second is None
    assert last.marginal_memory_status == "negative"
    assert "must not be interpreted" in (
        last.marginal_memory_efficiency_limitation or ""
    )


def test_computational_scaling_preserves_undefined_zero_denominator_metrics() -> None:
    dataset = _computational_scaling_dataset()
    baseline = dataset.experiments[0]
    baseline_rss = replace(
        baseline.record.summary.batch_rss_statistics.incremental_rss,
        mean=Decimal("0"),
    )
    baseline_rss_statistics = replace(
        baseline.record.summary.batch_rss_statistics,
        incremental_rss=baseline_rss,
    )
    dataset = _replace_computational_summary(
        dataset,
        baseline.experiment_identifier or "",
        aggregate_active_batch_throughput_ops_per_second=Decimal("0"),
        batch_rss_statistics=baseline_rss_statistics,
        duration_statistics=replace(
            baseline.record.summary.duration_statistics,
            mean=Decimal("0"),
        ),
        duration_percentiles=replace(
            baseline.record.summary.duration_percentiles,
            p95_ms=Decimal("0"),
            p99_ms=Decimal("0"),
        ),
    )

    point = analyze_computational_scaling(dataset).hashing.points[0]
    assert point.speedup is None
    assert point.scaling_efficiency_percentage is None
    assert point.relative_throughput_difference_percentage is None
    assert point.signed_throughput_difference_ops_per_second == 0
    assert point.mean_duration_ratio_to_one_worker is None
    assert point.mean_duration_inflation_percentage is None
    assert point.p95_duration_inflation_percentage is None
    assert point.p99_duration_inflation_percentage is None
    assert point.resource_efficiency.operations_per_second_per_mib is None
    assert point.resource_efficiency.operations_per_second_per_gib is None
    assert point.resource_efficiency.relative_efficiency_to_one_worker is None


def test_computational_scaling_requires_each_workload_one_worker_baseline() -> None:
    dataset = _analysis_dataset(
        _computational_scaling_records(worker_counts=(2, 4, 8))
    )

    with pytest.raises(
        ValueError,
        match="hashing: missing one-worker concurrent baseline",
    ):
        analyze_computational_scaling(dataset)


def test_computational_scaling_rejects_ambiguous_worker_configuration() -> None:
    dataset = _computational_scaling_dataset()
    hashing_two_workers = next(
        experiment
        for experiment in dataset.experiments
        if experiment.record.config.run_kind == "concurrent"
        and experiment.record.config.workload == "Password hashing"
        and experiment.record.config.worker_count == 2
    )
    ambiguous = replace(
        dataset,
        experiments=(
            *dataset.experiments,
            ValidatedExperiment("EXTRA-HASH-W02", hashing_two_workers.record),
        ),
    )

    with pytest.raises(
        ValueError,
        match="hashing: ambiguous concurrent worker configuration at 2 workers",
    ):
        analyze_computational_scaling(ambiguous)


def test_computational_scaling_excludes_sustained_and_supports_other_worker_counts() -> None:
    dataset = _analysis_dataset(
        _computational_scaling_records(
            worker_counts=(6, 1, 3),
            include_sustained=True,
        )
    )

    analysis = analyze_computational_scaling(dataset)

    assert tuple(point.worker_count for point in analysis.hashing.points) == (
        1,
        3,
        6,
    )
    assert tuple(point.worker_count for point in analysis.verification.points) == (
        1,
        3,
        6,
    )
    analyzed_ids = {
        point.experiment_identifier
        for point in analysis.hashing.points + analysis.verification.points
    }
    concurrent_ids = {
        experiment.experiment_identifier
        for experiment in dataset.experiments
        if experiment.record.config.run_kind == "concurrent"
    }
    assert analyzed_ids == concurrent_ids
    assert tuple(
        item.additional_workers for item in analysis.hashing.marginal_analyses
    ) == (2, 3)


def test_computational_scaling_identifies_diminishing_and_non_diminishing_trends() -> None:
    diminishing = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("100")),
                    2: (Decimal("125"), Decimal("125")),
                    4: (Decimal("200"), Decimal("200")),
                    8: (Decimal("400"), Decimal("400")),
                }
            )
        )
    ).hashing
    assert diminishing.marginal_percentage_gains_decline_monotonically
    assert diminishing.marginal_absolute_gains_decline_monotonically
    assert diminishing.scaling_efficiency_declines_monotonically
    assert diminishing.mean_batch_duration_increases_monotonically
    assert diminishing.highest_throughput_worker_count == 4
    assert diminishing.highest_memory_efficiency_worker_count == 1
    assert diminishing.largest_marginal_throughput_gain is not None
    assert diminishing.largest_marginal_throughput_gain.additional_workers == 1
    assert not diminishing.has_apparent_superlinear_speedup

    non_diminishing = analyze_computational_scaling(
        _analysis_dataset(
            _computational_scaling_records(
                hashing_durations={
                    1: (Decimal("100"), Decimal("100")),
                    2: (Decimal("100"), Decimal("100")),
                    4: (Decimal("200"), Decimal("200")),
                    8: (Decimal("50"), Decimal("50")),
                }
            )
        )
    ).hashing
    assert not non_diminishing.marginal_percentage_gains_decline_monotonically
    assert not non_diminishing.marginal_absolute_gains_decline_monotonically
    assert not non_diminishing.scaling_efficiency_declines_monotonically


def test_computational_scaling_is_deterministic_and_immutable() -> None:
    dataset = _computational_scaling_dataset()
    first = analyze_computational_scaling(dataset)
    shuffled = analyze_computational_scaling(
        replace(dataset, experiments=tuple(reversed(dataset.experiments)))
    )

    assert first == shuffled
    assert first.hashing.points[0].numeric_measurements_are_rounded_report_values
    with pytest.raises(FrozenInstanceError):
        first.hashing.points[0].worker_count = 99  # type: ignore[misc]
    with pytest.raises(AttributeError):
        first.hashing.points.append(first.hashing.points[0])  # type: ignore[attr-defined]


def test_computational_scaling_rejects_nonfinite_report_statistics() -> None:
    dataset = _computational_scaling_dataset()
    baseline = dataset.experiments[0]
    dataset = _replace_computational_summary(
        dataset,
        baseline.experiment_identifier or "",
        aggregate_active_batch_throughput_ops_per_second=Decimal("NaN"),
    )

    with pytest.raises(ValueError, match="must be a finite Decimal"):
        analyze_computational_scaling(dataset)


def test_parses_valid_concurrent_report_and_preserves_decimal_precision() -> None:
    text, source = _synthetic_report()
    record = _parse(text, source)

    assert record.config.workload == "Password hashing"
    assert record.config.run_kind == "concurrent"
    assert record.config.worker_count == 1
    assert record.summary.completed_batch_count == 2
    assert record.summary.completed_operation_count == 2
    assert record.config.expected_memory_per_worker_mib == Decimal("64.000000")
    assert record.config.expected_memory_per_worker_mib.as_tuple().exponent == -6
    assert record.batches[0].baseline_rss_mib == Decimal("100.00")
    assert record.batches[0].baseline_rss_mib.as_tuple().exponent == -2
    assert record.provenance.legacy_format_identifier == LEGACY_FORMAT_IDENTIFIER
    assert record.provenance.numeric_measurements_are_rounded_report_values
    assert record.provenance.experiment_classification_origin == (
        "source filename pattern"
    )
    assert record.provenance.experiment_identifier is None
    assert record.provenance.experiment_identifier_origin is None


def test_parses_sustained_classification_from_filename_not_cli_mode() -> None:
    text, _ = _synthetic_report(
        source_name="memory-sustained-hashing-w01-b2.txt"
    )
    record = _parse(text, Path("memory-sustained-hashing-w01-b2.txt"))

    assert record.config.run_kind == "sustained"
    assert record.config.reported_cli_mode == "concurrent"


def test_supports_crlf_line_endings() -> None:
    text, source = _synthetic_report()
    record = _parse(text.replace("\n", "\r\n"), source)
    assert len(record.batches) == 2


def test_duplicate_metadata_section_is_rejected() -> None:
    text, source = _synthetic_report()
    lines = text.splitlines()
    heading_index = lines.index("CLI REPRODUCIBILITY METADATA")
    duplicated = (
        "\n".join(lines[: heading_index + 1])
        + "\n"
        + "CLI REPRODUCIBILITY METADATA\n"
        + "\n".join(lines[heading_index + 1 :])
    )
    with pytest.raises(
        LegacyReportParseError,
        match="metadata section occurs more than once",
    ):
        _parse(duplicated, source)


def test_unknown_lettered_section_boundary_is_rejected_and_valid_report_stays_valid() -> None:
    text, source = _synthetic_report()
    lines = text.splitlines()
    insertion = lines.index("REPRODUCIBILITY METADATA")
    malformed_boundary = "\n".join(
        (*lines[:insertion], "Z. UNKNOWN SECTION", "  unexpected field", *lines[insertion:])
    )
    record = _parse(malformed_boundary, source)
    assert record.summary.completed_batch_count == 2

    record = _parse(text, source)
    assert record.summary.completed_batch_count == 2


def test_zero_logical_and_available_cpu_counts_are_rejected() -> None:
    text, source = _synthetic_report()
    text = _set_field_value(text, "Logical CPU count", "0")
    with pytest.raises(LegacyReportParseError, match="positive"):
        _parse(text, source)

    text, source = _synthetic_report()
    text = _set_field_value(text, "Available CPU count", "0")
    with pytest.raises(LegacyReportParseError, match="positive"):
        _parse(text, source)


def test_preserves_negative_residual_and_memory_growth() -> None:
    text, source = _synthetic_report(
        baselines=(Decimal("100.00"), Decimal("99.90")),
        finals=(Decimal("99.90"), Decimal("99.80")),
    )
    record = _parse(text, source)

    assert record.batches[0].residual_rss_mib == Decimal("-0.10")
    assert record.summary.memory_growth.baseline_growth_mib == Decimal("-0.10")
    assert record.summary.memory_growth.final_rss_growth_mib == Decimal("-0.10")
    assert record.summary.experiment_residual_rss_mib == Decimal("-0.20")


def test_accepts_rounding_aware_summary_reconciliation() -> None:
    text, source = _synthetic_report(
        increments=(Decimal("64.004"), Decimal("64.006"))
    )
    record = _parse(text, source)

    assert [batch.incremental_rss_mib for batch in record.batches] == [
        Decimal("64.00"),
        Decimal("64.01"),
    ]
    assert record.summary.batch_rss_statistics.incremental_rss.mean == Decimal(
        "64.00"
    )


@pytest.mark.parametrize(
    ("actual", "expected", "tolerance", "should_pass"),
    (
        (Decimal("1.00"), Decimal("1.00"), Decimal("0.005"), True),
        (Decimal("1.004"), Decimal("1.000"), Decimal("0.004"), True),
        (Decimal("1.004"), Decimal("1.000"), Decimal("0.003"), False),
        (Decimal("0.000"), Decimal("0.001"), Decimal("0.001"), True),
        (Decimal("-1.00"), Decimal("-1.01"), Decimal("0.010"), True),
    ),
)
def test_assert_close_rounding_boundary_behavior(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
    should_pass: bool,
) -> None:
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if should_pass:
        comparative_password_memory._assert_close(
            actual,
            expected,
            tolerance,
            source,
            "synthetic",
            "boundary",
        )
    else:
        with pytest.raises(LegacyReportParseError, match="rounding tolerance"):
            comparative_password_memory._assert_close(
                actual,
                expected,
                tolerance,
                source,
                "synthetic",
                "boundary",
            )


def test_linear_percentile_matches_benchmark_interpolation() -> None:
    values = (Decimal("1.00"), Decimal("2.00"), Decimal("3.00"))
    assert comparative_password_memory._calculate_linear_percentile(
        values,
        Decimal("0.50"),
    ) == Decimal("2.00")
    assert comparative_password_memory._calculate_linear_percentile(
        values,
        Decimal("0.95"),
    ) == Decimal("2.90")
    with pytest.raises(ValueError, match="at least one"):
        comparative_password_memory._calculate_linear_percentile(
            (),
            Decimal("0.50"),
        )
    with pytest.raises(ValueError, match="between zero and one"):
        comparative_password_memory._calculate_linear_percentile(
            values,
            Decimal("1.01"),
        )


def test_rejects_inconsistent_reported_duration_percentiles() -> None:
    text, source = _synthetic_report(
        durations=(
            Decimal("100.00"),
            Decimal("200.00"),
        ),
        duration_p95_ms=Decimal("195.00"),
        duration_p99_ms=Decimal("199.00"),
    )
    record = _parse(text, source)
    assert record.summary.duration_percentiles.p95_ms == Decimal("195.00")

    malformed = _set_field_value(text, "P95", "999.00 ms")
    with pytest.raises(LegacyReportParseError, match="P95"):
        _parse(malformed, source)


@pytest.mark.parametrize(
    ("old", "new", "section", "field"),
    [
        (
            "B. RSS MEMORY SUMMARY (MiB)",
            "B. RSS SUMMARY REMOVED",
            "B. RSS MEMORY SUMMARY (MiB)",
            None,
        ),
        (
            "Completed operations",
            None,
            "A. REPORT IDENTIFICATION",
            "Completed operations",
        ),
        (
            "Workers",
            "duplicate",
            "A. REPORT IDENTIFICATION",
            "Workers",
        ),
    ],
)
def test_rejects_missing_sections_fields_and_duplicate_fields(
    old: str,
    new: str | None,
    section: str,
    field: str | None,
) -> None:
    text, source = _synthetic_report()
    if old == "Completed operations":
        malformed = _remove_field(text, old)
    elif new == "duplicate":
        malformed = _duplicate_field(text, old)
    else:
        malformed = _replace_first(text, old, new or "")
    with pytest.raises(LegacyReportParseError) as error:
        _parse(malformed, source)
    assert section in str(error.value)
    if field is not None:
        assert field in str(error.value)


@pytest.mark.parametrize("number", ["NaN", "Infinity", "-Infinity"])
def test_rejects_nonfinite_numeric_values(number: str) -> None:
    text, source = _synthetic_report()
    malformed = _replace_first(
        text,
        "    Mean                 : 100.00 MiB",
        f"    Mean                 : {number} MiB",
    )
    with pytest.raises(LegacyReportParseError, match="finite"):
        _parse(malformed, source)


def test_rejects_malformed_numeric_value_and_wrong_unit() -> None:
    text, source = _synthetic_report()
    malformed_number = _replace_first(
        text,
        "  Workers                                   : 1",
        "  Workers                                   : one",
    )
    with pytest.raises(LegacyReportParseError, match="integer"):
        _parse(malformed_number, source)

    malformed_unit = _replace_first(
        text,
        "    Mean                 : 100.00 MiB",
        "    Mean                 : 100.00 MB",
    )
    with pytest.raises(LegacyReportParseError, match="MiB"):
        _parse(malformed_unit, source)


def test_rejects_invalid_batch_row_and_nonsequential_numbers() -> None:
    text, source = _synthetic_report()
    malformed_row = _replace_first(
        text,
        "    1 |",
        "    x |",
    )
    with pytest.raises(LegacyReportParseError, match="batch row 1"):
        _parse(malformed_row, source)

    malformed_numbering = _replace_first(text, "    2 |", "    3 |")
    with pytest.raises(LegacyReportParseError, match="sequential"):
        _parse(malformed_numbering, source)


def test_rejects_duplicate_batch_header_and_missing_batch_rows() -> None:
    text, source = _synthetic_report()
    header = "Batch | Operations | Baseline MiB | Peak MiB | Incremental MiB | Final MiB | Residual MiB | Duration ms | Throughput ops/s | Samples"
    duplicated = text.replace(
        header,
        header + "\n" + header,
        1,
    )
    with pytest.raises(
        LegacyReportParseError,
        match="batch table header occurs more than once",
    ):
        _parse(duplicated, source)

    lines = text.splitlines()
    lines = [
        line
        for line in lines
        if not line.startswith("    1 |") and not line.startswith("    2 |")
    ]
    missing = "\n".join(lines)
    missing = _set_field_value(missing, "Completed batches", "2")
    with pytest.raises(LegacyReportParseError, match="found 0 batch rows"):
        _parse(missing, source)


def test_rejects_peak_below_baseline_and_inconsistent_throughput() -> None:
    text, source = _synthetic_report()
    lines = text.splitlines()
    row_index = next(
        index for index, line in enumerate(lines) if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[row_index].split("|")]
    cells[3] = "99.00"
    lines[row_index] = " | ".join(cells)
    malformed_peak = "\n".join(lines)
    with pytest.raises(LegacyReportParseError, match="Peak MiB"):
        _parse(malformed_peak, source)

    text, source = _synthetic_report()
    lines = text.splitlines()
    row_index = next(
        index for index, line in enumerate(lines) if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[row_index].split("|")]
    cells[7] = "100.00"
    cells[8] = "999.00"
    lines[row_index] = " | ".join(cells)
    malformed_throughput = "\n".join(lines)
    with pytest.raises(LegacyReportParseError, match="throughput is inconsistent"):
        _parse(malformed_throughput, source)


def test_rejects_inconsistent_operation_and_sample_totals() -> None:
    text, source = _synthetic_report()
    wrong_operations = _set_field_value(text, "Completed operations", "3")
    with pytest.raises(LegacyReportParseError, match="batch rows sum"):
        _parse(wrong_operations, source)

    lines = text.splitlines()
    row_index = next(
        index for index, line in enumerate(lines) if line.startswith("    1 |")
    )
    cells = lines[row_index].split("|")
    cells[1] = "          2 "
    lines[row_index] = "|".join(cells)
    wrong_batch_operations = "\n".join(lines)
    with pytest.raises(LegacyReportParseError, match="expected worker count"):
        _parse(wrong_batch_operations, source)

    lines = text.splitlines()
    row_index = next(
        index for index, line in enumerate(lines) if line.startswith("    1 |")
    )
    cells = lines[row_index].split("|")
    cells[-1] = "       3"
    lines[row_index] = "|".join(cells)
    wrong_samples = "\n".join(lines)
    with pytest.raises(LegacyReportParseError, match="Total memory samples"):
        _parse(wrong_samples, source)


def test_rejects_inconsistent_memory_prediction_and_growth() -> None:
    text, source = _synthetic_report()
    wrong_batch = _set_field_value(
        text,
        "Expected batch memory",
        "999.00 MiB",
    )
    with pytest.raises(LegacyReportParseError, match="Expected batch memory"):
        _parse(wrong_batch, source)

    text, source = _synthetic_report()
    wrong_error = _set_field_value(
        text,
        "Signed prediction error",
        "999.00 MiB",
    )
    with pytest.raises(LegacyReportParseError, match="Signed prediction error"):
        _parse(wrong_error, source)

    text, source = _synthetic_report()
    wrong_percentage = _set_field_value(
        text,
        "Percentage prediction error",
        "999.0000%",
    )
    with pytest.raises(
        LegacyReportParseError,
        match="percentage error is inconsistent",
    ):
        _parse(wrong_percentage, source)

    text, source = _synthetic_report()
    negative_growth = _set_field_value(
        text,
        "Baseline RSS growth",
        "-1.00 MiB",
    )
    with pytest.raises(LegacyReportParseError, match="Baseline RSS growth"):
        _parse(negative_growth, source)


def test_rejects_filename_configuration_mismatch() -> None:
    text, _ = _synthetic_report()
    with pytest.raises(LegacyReportParseError, match="filename says 2"):
        _parse(text, Path("memory-concurrent-hashing-w02-b2.txt"))

    with pytest.raises(LegacyReportParseError, match="filename classification"):
        _parse(text, Path("unclassified-report.txt"))


def test_rejects_metadata_configuration_mismatches() -> None:
    text, source = _synthetic_report()
    wrong_workers = _set_field_value(text, "Worker count", "2")
    with pytest.raises(LegacyReportParseError, match="metadata disagrees"):
        _parse(wrong_workers, source)

    wrong_workload = _set_field_value(
        text,
        "Actual workload",
        "Password verification",
    )
    with pytest.raises(LegacyReportParseError, match="metadata disagrees"):
        _parse(wrong_workload, source)


def test_rejects_invalid_and_out_of_order_timestamps() -> None:
    text, source = _synthetic_report()
    invalid = _replace_first(
        text,
        "2026-01-01T10:00:00Z",
        "not-a-timestamp",
    )
    with pytest.raises(LegacyReportParseError, match="ISO-8601"):
        _parse(invalid, source)

    out_of_order = _replace_first(
        text,
        "2026-01-01T10:01:00Z",
        "2026-01-01T09:00:00Z",
    )
    with pytest.raises(LegacyReportParseError, match="later than start"):
        _parse(out_of_order, source)


def test_rejects_inconsistent_sampling_totals_and_zero_interval_metadata() -> None:
    text, source = _synthetic_report()
    wrong_samples = _set_field_value(text, "Total memory samples", "999")
    with pytest.raises(LegacyReportParseError, match="batch rows sum"):
        _parse(wrong_samples, source)

    text, source = _synthetic_report(
        source_name="memory-concurrent-hashing-w01-b1.txt",
        baselines=(Decimal("100.00"),),
        finals=(Decimal("100.00"),),
        increments=(Decimal("64.00"),),
        durations=(Decimal("100.00"),),
    )
    text = _set_field_value(text, "Measured adjacent-sample intervals", "0")
    text = _set_field_value(text, "Total memory samples", "2")
    text = _replace_first(
        text,
        "Adjacent-sample interval statistics",
        "  Interval statistics: Unavailable: no adjacent samples",
    )
    text = text.replace(
        "    Count                : 1\n"
        "    Minimum              : 1.00 ms\n"
        "    Maximum              : 1.00 ms\n"
        "    Mean                 : 1.00 ms\n"
        "    Median               : 1.00 ms\n"
        "    Standard deviation   : 0.00 ms\n",
        "",
        1,
    )
    with pytest.raises(LegacyReportParseError):
        _parse(text, source)


def test_unavailable_optional_metadata_is_not_fabricated() -> None:
    text, source = _synthetic_report()
    text = _set_field_value(text, "Logical CPU count", "unavailable")
    text = _set_field_value(text, "Available CPU count", "unavailable")
    text = _set_field_value(text, "Total host memory", "unavailable")
    text = _set_field_value(text, "Argon2-cffi version", "not installed")
    text = _remove_field(text, "Argon2 time cost")
    record = _parse(text, source)

    assert record.environment.logical_cpu_count is None
    assert record.environment.available_cpu_count is None
    assert record.environment.total_host_memory_mib is None
    assert ("argon2-cffi", "not installed") in record.environment.package_versions
    assert record.config.argon2_parameters.time_cost is None


def test_immutable_models_and_tuple_batch_collection() -> None:
    text, source = _synthetic_report()
    record = _parse(text, source)

    assert isinstance(record.batches, tuple)
    with pytest.raises(FrozenInstanceError):
        record.config.worker_count = 8  # type: ignore[misc]
    with pytest.raises(AttributeError):
        record.batches.append(record.batches[0])  # type: ignore[attr-defined]


def test_file_parser_reports_missing_and_invalid_utf8_files(tmp_path: Path) -> None:
    missing = tmp_path / "missing" / "memory-concurrent-hashing-w01-b2.txt"
    with pytest.raises(LegacyReportParseError, match="could not read UTF-8"):
        parse_legacy_report(missing)

    invalid_utf8 = tmp_path / "memory-concurrent-hashing-w01-b2.txt"
    invalid_utf8.write_bytes(b"\xff")
    with pytest.raises(LegacyReportParseError, match="could not read UTF-8"):
        parse_legacy_report(invalid_utf8)


def test_valid_complete_dataset_assigns_external_identifier_and_aggregates() -> None:
    record = _record()
    dataset = validate_dataset((record,), _dataset_spec())

    assert dataset.dataset_identifier == "synthetic-test-dataset"
    assert dataset.experiment_count == 1
    assert dataset.experiments[0].experiment_identifier == "T-01"
    assert dataset.experiments[0].record.provenance.experiment_identifier is None
    assert dataset.total_batch_count == 2
    assert dataset.total_completed_operations == 2
    assert dataset.total_hashing_operations == 2
    assert dataset.total_verification_operations == 0
    assert dataset.total_memory_samples == 4
    assert len(dataset.concurrent_experiments) == 1
    assert dataset.sustained_experiments == ()


def test_rejects_empty_dataset_and_missing_scenarios() -> None:
    spec = _dataset_spec(
        (
            _scenario("T-01"),
            _scenario("T-02", workload="verification"),
        )
    )
    with pytest.raises(DatasetValidationError, match="contains no experiment"):
        validate_dataset((), spec)

    with pytest.raises(DatasetValidationError, match="missing required"):
        validate_dataset((_record(),), spec)


def test_rejects_unexpected_and_duplicate_scenarios_and_sources() -> None:
    spec = _dataset_spec()
    unexpected = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    with pytest.raises(DatasetValidationError, match="unexpected scenario"):
        validate_dataset((unexpected,), spec)

    record = _record()
    with pytest.raises(DatasetValidationError, match="duplicate source"):
        validate_dataset((record, record), spec)

    same_scenario_other_source = _record(source_directory="alternate-copy")
    with pytest.raises(DatasetValidationError, match="duplicate scenario"):
        validate_dataset((record, same_scenario_other_source), spec)


def test_rejects_invalid_dataset_specification_and_duplicate_scenarios() -> None:
    with pytest.raises(DatasetValidationError, match="at least one scenario"):
        DatasetSpec(dataset_identifier="empty", expected_scenarios=())

    with pytest.raises(DatasetValidationError, match="identifiers must be unique"):
        _dataset_spec(
            (
                _scenario("DUP"),
                _scenario("DUP", workload="verification"),
            )
        )

    with pytest.raises(DatasetValidationError, match="configurations must be unique"):
        _dataset_spec((_scenario("ONE"), _scenario("TWO")))

    with pytest.raises(DatasetValidationError, match="positive integer"):
        ExperimentScenario("BAD", "hashing", "concurrent", 0, 2, 0)

    with pytest.raises(DatasetValidationError, match="workers times batches"):
        ExperimentScenario("BAD", "hashing", "concurrent", 2, 2, 3)


def test_rejects_incorrect_report_operation_totals() -> None:
    record = _record()
    changed_summary = replace(
        record.summary,
        completed_operation_count=3,
    )
    changed_record = replace(record, summary=changed_summary)
    with pytest.raises(DatasetValidationError, match="batch rows sum to 2"):
        validate_dataset((changed_record,), _dataset_spec())


def test_rejects_argon2_configuration_mismatch() -> None:
    record = _record()
    changed_parameters = replace(
        record.config.argon2_parameters,
        time_cost=4,
    )
    changed_record = replace(
        record,
        config=replace(record.config, argon2_parameters=changed_parameters),
    )
    with pytest.raises(
        DatasetValidationError,
        match="argon2_parameters.time_cost",
    ):
        validate_dataset((changed_record,), _dataset_spec())


def test_uniform_but_incorrect_argon2_configuration_fails_formal_requirements() -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    wrong_parameters = replace(
        first.config.argon2_parameters,
        memory_cost_kib=32768,
    )
    first = replace(
        first,
        config=replace(first.config, argon2_parameters=wrong_parameters),
    )
    second = replace(
        second,
        config=replace(second.config, argon2_parameters=wrong_parameters),
    )
    spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        )
    )

    with pytest.raises(
        DatasetValidationError,
        match="argon2_parameters.memory_cost_kib",
    ):
        validate_dataset((first, second), spec)


@pytest.mark.parametrize(
    ("field", "wrong_value"),
    [
        ("requested_sampling_interval_seconds", Decimal("0.002")),
        ("configured_recovery_interval_seconds", Decimal("0.4")),
    ],
)
def test_rejects_sampling_and_recovery_configuration_mismatches(
    field: str,
    wrong_value: Decimal,
) -> None:
    record = _record()
    changed_record = replace(
        record,
        config=replace(record.config, **{field: wrong_value}),
    )
    with pytest.raises(DatasetValidationError, match=field):
        validate_dataset((changed_record,), _dataset_spec())


def test_environment_variation_warns_and_available_memory_may_vary() -> None:
    hashing = _record()
    verification = _record(
        source_name="memory-concurrent-verification-w01-b2.txt",
        workload="verification",
    )
    changed_environment = replace(
        verification.environment,
        python_version="3.15.0",
        operating_system="Linux-test",
        machine_architecture="ARM64",
        logical_cpu_count=8,
        available_cpu_count=4,
        total_host_memory_mib=Decimal("2048.00"),
        available_host_memory_before_execution_mib=Decimal("400.00"),
        package_versions=(("argon2-cffi", "26.0.0"),),
    )
    verification = replace(verification, environment=changed_environment)
    spec = _dataset_spec(
        (
            _scenario("T-01"),
            _scenario("T-02", workload="verification"),
        )
    )

    dataset = validate_dataset((hashing, verification), spec)
    varied_fields = {warning.field for warning in dataset.warnings}
    assert "python_version" in varied_fields
    assert "operating_system" in varied_fields
    assert "machine_architecture" in varied_fields
    assert "logical_cpu_count" in varied_fields
    assert "available_cpu_count" in varied_fields
    assert "total_host_memory_mib" in varied_fields
    assert "available_host_memory_before_execution_mib" in varied_fields
    assert "package_versions" in varied_fields

    strict_environment_spec = _dataset_spec(
        (
            _scenario("T-01"),
            _scenario("T-02", workload="verification"),
        ),
        environment_policy=EnvironmentCompatibilityPolicy(
            require_identical_fields=("operating_system",)
        ),
    )
    with pytest.raises(
        DatasetValidationError,
        match="environment.operating_system",
    ):
        validate_dataset((hashing, verification), strict_environment_spec)


def test_unavailable_optional_environment_metadata_is_preserved() -> None:
    text, source = _synthetic_report()
    text = _set_field_value(text, "Logical CPU count", "unavailable")
    text = _set_field_value(text, "Available CPU count", "unavailable")
    text = _set_field_value(text, "Total host memory", "unavailable")
    record = parse_legacy_report_text(text, source_path=source)

    dataset = validate_dataset((record,), _dataset_spec())
    validated = dataset.experiments[0].record
    assert validated.environment.logical_cpu_count is None
    assert validated.environment.available_cpu_count is None
    assert validated.environment.total_host_memory_mib is None


def test_dataset_order_is_defined_by_specification() -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    spec = _dataset_spec(
        (
            _scenario("FIRST", workers=1),
            _scenario("SECOND", workers=2),
        )
    )

    dataset = validate_dataset((second, first), spec)
    assert [item.experiment_identifier for item in dataset.experiments] == [
        "FIRST",
        "SECOND",
    ]


def test_dataset_models_are_immutable() -> None:
    dataset = validate_dataset((_record(),), _dataset_spec())
    with pytest.raises(FrozenInstanceError):
        dataset.dataset_identifier = "changed"  # type: ignore[misc]
    with pytest.raises(AttributeError):
        dataset.experiments.append(dataset.experiments[0])  # type: ignore[attr-defined]
    with pytest.raises(FrozenInstanceError):
        dataset.experiments[0].experiment_identifier = "changed"  # type: ignore[misc]


def test_load_dataset_uses_parser_and_propagates_file_errors(tmp_path: Path) -> None:
    text, source = _synthetic_report()
    report_path = tmp_path / source.name
    report_path.write_text(text, encoding="utf-8")
    loaded = load_experiment_dataset((report_path,), _dataset_spec())
    assert loaded.experiments[0].experiment_identifier == "T-01"

    missing = tmp_path / "missing" / "memory-concurrent-hashing-w01-b2.txt"
    with pytest.raises(LegacyReportParseError, match="could not read UTF-8"):
        load_experiment_dataset((missing,), _dataset_spec())


def test_load_dataset_rejects_string_paths_and_duplicate_source_names(
    tmp_path: Path,
) -> None:
    text, source = _synthetic_report()
    report_path = tmp_path / source.name
    report_path.write_text(text, encoding="utf-8")

    with pytest.raises(DatasetValidationError, match="must be an iterable"):
        load_experiment_dataset(str(report_path), _dataset_spec())

    record = _record()
    duplicate_name = replace(
        record,
        provenance=replace(
            record.provenance,
            source_filename="memory-concurrent-hashing-w02-b2.txt",
        ),
    )
    with pytest.raises(DatasetValidationError, match="duplicate source"):
        validate_dataset((record, duplicate_name), _dataset_spec())


def test_validates_all_ten_formal_reports_without_running_workloads() -> None:
    report_directory = Path(__file__).resolve().parents[1] / "benchmarks" / "results"
    filenames = (
        "memory-concurrent-hashing-w01-b20.txt",
        "memory-concurrent-hashing-w02-b20.txt",
        "memory-concurrent-hashing-w04-b20.txt",
        "memory-concurrent-hashing-w08-b20.txt",
        "memory-concurrent-verification-w01-b20.txt",
        "memory-concurrent-verification-w02-b20.txt",
        "memory-concurrent-verification-w04-b20.txt",
        "memory-concurrent-verification-w08-b20.txt",
        "memory-sustained-hashing-w04-b100.txt",
        "memory-sustained-verification-w04-b100.txt",
    )
    paths = tuple(report_directory / filename for filename in filenames)
    missing = tuple(path.name for path in paths if not path.is_file())
    if missing:
        pytest.skip(
            "formal reports are not present in this checkout: "
            + ", ".join(missing)
        )

    dataset = load_experiment_dataset(
        reversed(paths),
        FORMAL_PASSWORD_MEMORY_DATASET_SPEC,
    )
    expected_ids = tuple(
        scenario.experiment_identifier
        for scenario in FORMAL_PASSWORD_MEMORY_DATASET_SPEC.expected_scenarios
    )
    assert tuple(
        experiment.experiment_identifier
        for experiment in dataset.experiments
    ) == expected_ids
    assert dataset.experiment_count == 10
    assert len(dataset.concurrent_experiments) == 8
    assert len(dataset.sustained_experiments) == 2
    assert sum(
        experiment.record.summary.completed_batch_count
        for experiment in dataset.concurrent_experiments
    ) == 160
    assert sum(
        experiment.record.summary.completed_batch_count
        for experiment in dataset.sustained_experiments
    ) == 200
    assert dataset.total_batch_count == 360
    assert dataset.total_hashing_operations == 700
    assert dataset.total_verification_operations == 700
    assert dataset.total_completed_operations == 1400
    assert dataset.total_memory_samples == sum(
        experiment.record.summary.total_memory_sample_count
        for experiment in dataset.experiments
    )
    assert any("FM-03" in note.message for note in dataset.evidence_notes)
    analysis = analyze_memory_scaling(dataset)
    assert analysis.hashing.ordinary_least_squares.observation_count == 4
    assert analysis.verification.ordinary_least_squares.observation_count == 4
    assert analysis.combined.ordinary_least_squares.observation_count == 8
    assert len(analysis.hashing.scaling_points) == 4
    assert len(analysis.verification.scaling_points) == 4
    assert all(
        comparison.observation_count == 8
        for comparison in analysis.combined.model_comparisons
    )
    consolidated = analyze_comparative_password_memory(dataset)
    report = format_comparative_report(consolidated)
    assert format_comparative_report(consolidated) == report
    combined_r_squared = (
        analysis.combined.ordinary_least_squares.r_squared
    )
    assert combined_r_squared == Decimal(
        "0.9999999968293676590478271567061803"
    )
    assert comparative_password_memory._r_squared_report_value(
        combined_r_squared,
        analysis.combined.ordinary_least_squares.r_squared_status,
    ) == str(combined_r_squared)
    assert "1.00000" not in report
    assert dataset.total_batch_count == 360
    assert dataset.total_completed_operations == 1400
    assert dataset.total_memory_samples == 5487
    for experiment_id in expected_ids:
        assert experiment_id in report
    assert "Completed batches: 360" in report
    assert "Completed operations: 1400" in report
    assert "Hashing operations: 700" in report
    assert "Verification operations: 700" in report
    assert "Memory samples: 5487" in report
    assert "FM-03's original shell exit code was not captured" in report
    assert (
        f"Overall empirical coefficient (equal-weighted mean of ratios): "
        f"{consolidated.memory_prediction_analysis.empirical_estimate.coefficient_mib_per_worker:.4f} "
        "MiB/worker"
    ) in report
    assert (
        "All regression fits and model evaluations below are in-sample."
        in report
    )
    assert "unavailable_zero_mad" in report
    assert "No production optimum is declared." in report
    combined_regression_row = next(
        line
        for line in report.splitlines()
        if line.startswith("Combined") and "OLS with intercept" in line
    )
    combined_regression_columns = [
        column.strip()
        for column in combined_regression_row.split("|")
    ]
    assert combined_regression_columns[3] == (
        f"{consolidated.memory_scaling_analysis.combined.ordinary_least_squares.slope_mib_per_worker:.5f}"
    )
    anomaly_summary = report.split("9. ANOMALY SCREENING", 1)[1].split(
        "Flagged observations (batch, value, modified Z-score)",
        1,
    )[0]
    for anomaly_result in consolidated.anomaly_screening:
        anomaly_row = next(
            line
            for line in anomaly_summary.splitlines()
            if (
                anomaly_result.experiment_identifier is not None
                and anomaly_result.measurement_name is not None
                and anomaly_result.experiment_identifier in line
                and anomaly_result.measurement_name in line
            )
        )
        anomaly_columns = [
            column.strip()
            for column in anomaly_row.split("|")
        ]
        assert anomaly_columns[6] == str(
            anomaly_result.flagged_observation_count
        )
        assert anomaly_columns[7] == anomaly_result.scoring_status
        assert anomaly_columns[8] == str(
            len(anomaly_result.deviation_observations)
        )


def _prediction_observation(
    identifier: str,
    observed: str,
    predicted: str,
    *,
    level: str = "experiment_mean",
    batch_number: int | None = None,
) -> MemoryPredictionObservation:
    return MemoryPredictionObservation(
        model_identifier="synthetic-model",
        experiment_identifier=identifier,
        workload="hashing",
        run_kind="concurrent",
        observation_level=level,
        worker_count=1,
        observed_incremental_rss_mib=Decimal(observed),
        predicted_incremental_rss_mib=Decimal(predicted),
        batch_number=batch_number,
    )


def _assert_decimal_close(actual: Decimal, expected: Decimal) -> None:
    assert abs(actual - expected) < Decimal("1e-25")


def test_theoretical_prediction_uses_nondefault_argon2_memory_cost() -> None:
    record = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
        argon_memory_cost_kib=32768,
        expected_memory_per_worker_mib=Decimal("32.000000"),
    )
    requirements = _configuration_requirements(
        argon2_parameters=Argon2Parameters(
            algorithm_type="ID",
            time_cost=3,
            memory_cost_kib=32768,
            parallelism=4,
            hash_length=32,
            salt_length=16,
        ),
        expected_memory_per_worker_mib=Decimal("32"),
    )

    analysis = analyze_memory_predictions(
        _analysis_dataset(
            (record,),
            configuration_requirements=requirements,
        )
    )

    assert analysis.theoretical_model.coefficient_mib_per_worker == Decimal("32")
    theoretical_evaluation = next(
        evaluation
        for evaluation in analysis.evaluations_for("concurrent_experiment")
        if evaluation.model.model_identifier == "theoretical-argon2-memory"
    )
    assert (
        theoretical_evaluation.observations[0].predicted_incremental_rss_mib
        == Decimal("64")
    )


def test_empirical_estimate_uses_equal_weighted_concurrent_experiment_ratios() -> None:
    dataset = _analysis_dataset(_mean_ratio_records())

    estimate = estimate_empirical_memory(dataset)

    assert estimate.coefficient_mib_per_worker == Decimal("22.5")
    assert estimate.hashing_coefficient_mib_per_worker == Decimal("10")
    assert estimate.verification_coefficient_mib_per_worker == Decimal("35")
    assert estimate.observation_count == 4
    assert estimate.hashing_observation_count == 2
    assert estimate.verification_observation_count == 2
    assert tuple(
        observation.experiment_identifier
        for observation in estimate.experiment_ratios
    ) == ("EXP-01", "EXP-02", "EXP-03", "EXP-04")
    assert all(
        observation.run_kind == "concurrent"
        for observation in estimate.experiment_ratios
    )
    assert all(
        observation.numeric_measurements_are_rounded_report_values
        for observation in estimate.experiment_ratios
    )
    assert estimate.minimum_ratio_mib_per_worker == Decimal("10")
    assert estimate.maximum_ratio_mib_per_worker == Decimal("40")
    assert estimate.median_ratio_mib_per_worker == Decimal("20")
    _assert_decimal_close(
        estimate.population_standard_deviation_mib_per_worker,
        Decimal("168.75").sqrt(),
    )
    assert "not an ordinary least-squares" in estimate.coefficient_derivation_method


def test_prediction_error_statistics_match_signed_and_percentage_formulas() -> None:
    observations = (
        _prediction_observation("EXP-A", "10", "12"),
        _prediction_observation("EXP-B", "10", "8"),
        _prediction_observation("EXP-C", "10", "10"),
    )

    statistics = calculate_prediction_error_statistics(observations)

    assert statistics.observation_count == 3
    assert statistics.mean_signed_error_mib == Decimal(0)
    _assert_decimal_close(
        statistics.mean_absolute_error_mib,
        Decimal(4) / Decimal(3),
    )
    _assert_decimal_close(
        statistics.root_mean_squared_error_mib,
        (Decimal(8) / Decimal(3)).sqrt(),
    )
    assert statistics.minimum_signed_error_mib == Decimal("-2")
    assert statistics.maximum_signed_error_mib == Decimal("2")
    assert statistics.maximum_absolute_error_mib == Decimal("2")
    assert statistics.underprediction_count == 1
    assert statistics.overprediction_count == 1
    assert statistics.exact_prediction_count == 1
    assert statistics.mean_expected_denominator_percentage_error is not None
    _assert_decimal_close(
        statistics.mean_expected_denominator_percentage_error,
        (Decimal(100) / Decimal(6) + Decimal(25)) / Decimal(3),
    )
    assert statistics.conventional_mape is not None
    _assert_decimal_close(
        statistics.conventional_mape,
        Decimal(40) / Decimal(3),
    )
    assert statistics.expected_denominator_percentage_observation_count == 3
    assert statistics.conventional_mape_observation_count == 3


def test_prediction_error_statistics_report_zero_denominators_as_undefined() -> None:
    observations = (
        _prediction_observation("EXP-A", "0", "10"),
        _prediction_observation("EXP-B", "10", "0"),
    )

    statistics = calculate_prediction_error_statistics(observations)

    assert statistics.mean_expected_denominator_percentage_error is None
    assert statistics.undefined_expected_denominator_percentage_count == 1
    assert statistics.expected_denominator_percentage_observation_count == 1
    assert statistics.conventional_mape is None
    assert statistics.undefined_conventional_mape_count == 1
    assert statistics.conventional_mape_observation_count == 1


def test_prediction_error_statistics_do_not_pool_batch_and_experiment_levels() -> None:
    observations = (
        _prediction_observation("EXP-A", "10", "10"),
        _prediction_observation(
            "EXP-B",
            "10",
            "10",
            level="batch",
            batch_number=1,
        ),
    )

    with pytest.raises(ValueError, match="cannot be pooled"):
        calculate_prediction_error_statistics(observations)


def test_memory_prediction_analysis_keeps_four_evaluation_cohorts_separate() -> None:
    dataset = _analysis_dataset(_mean_ratio_records())

    analysis = analyze_memory_predictions(dataset)

    assert analysis.empirical_model.coefficient_mib_per_worker == Decimal("22.5")
    assert analysis.planning_model.coefficient_mib_per_worker == Decimal("65.000000")
    assert analysis.planning_allowance_mib == Decimal("42.500000")
    assert analysis.planning_allowance_percentage is not None
    _assert_decimal_close(
        analysis.planning_allowance_percentage,
        Decimal("42.500000") / Decimal("22.5") * Decimal(100),
    )
    assert tuple(
        evaluation.evaluation_group for evaluation in analysis.evaluations
    ) == (
        "concurrent_experiment",
        "concurrent_experiment",
        "concurrent_experiment",
        "concurrent_batch",
        "concurrent_batch",
        "concurrent_batch",
        "sustained_experiment",
        "sustained_experiment",
        "sustained_experiment",
        "sustained_batch",
        "sustained_batch",
        "sustained_batch",
    )
    assert all(
        evaluation.error_statistics.observation_count == expected_count
        for group, expected_count in (
            ("concurrent_experiment", 4),
            ("concurrent_batch", 8),
            ("sustained_experiment", 1),
            ("sustained_batch", 2),
        )
        for evaluation in analysis.evaluations_for(group)
    )
    for evaluation in analysis.evaluations:
        assert all(
            observation.numeric_measurements_are_rounded_report_values
            for observation in evaluation.observations
        )
        if evaluation.evaluation_group.endswith("batch"):
            assert "not independent repeated experiments" in evaluation.evaluation_design
    assert any(
        "rounded report values" in note
        for note in analysis.methodological_notes
    )


def test_planning_allowance_can_be_negative_and_explicit() -> None:
    analysis = analyze_memory_predictions(
        _analysis_dataset(_mean_ratio_records()),
        planning_memory_per_worker_mib=Decimal("5"),
    )

    assert analysis.planning_allowance_mib == Decimal("-17.5")
    assert analysis.planning_allowance_percentage is not None
    _assert_decimal_close(
        analysis.planning_allowance_percentage,
        Decimal("-17.5") / Decimal("22.5") * Decimal(100),
    )
    assert "caller-supplied" in analysis.planning_model.coefficient_derivation_method


def test_planning_allowance_percentage_is_undefined_for_zero_empirical_memory() -> None:
    analysis = analyze_memory_predictions(
        _analysis_dataset(
            (_record(increments=(Decimal("0.00"), Decimal("0.00"))),)
        )
    )

    assert analysis.empirical_model.coefficient_mib_per_worker == Decimal(0)
    assert analysis.planning_allowance_mib == Decimal("65.000000")
    assert analysis.planning_allowance_percentage is None


@pytest.mark.parametrize(
    "coefficient",
    (
        Decimal(0),
        Decimal("-1"),
        Decimal("NaN"),
        Decimal("Infinity"),
    ),
)
def test_planning_coefficient_rejects_nonpositive_or_nonfinite_values(
    coefficient: Decimal,
) -> None:
    dataset = _analysis_dataset((_record(),))

    with pytest.raises(ValueError, match="planning_memory_per_worker_mib|positive"):
        analyze_memory_predictions(
            dataset,
            planning_memory_per_worker_mib=coefficient,
        )


def test_memory_prediction_analysis_is_deterministic_and_models_are_immutable() -> None:
    dataset = _analysis_dataset(_mean_ratio_records())

    first = analyze_memory_predictions(dataset)
    second = analyze_memory_predictions(dataset)

    assert first == second
    with pytest.raises(FrozenInstanceError):
        first.empirical_model.coefficient_mib_per_worker = Decimal("1")  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        first.evaluations[0].observations[0].worker_count = 99  # type: ignore[misc]


@pytest.mark.parametrize(
    ("workers", "observed", "match"),
    [
        (0, Decimal("64"), "positive integer"),
        (True, Decimal("64"), "positive integer"),
        (1, Decimal("NaN"), "finite Decimal"),
        (1, Decimal("-1"), "nonnegative"),
    ],
)
def test_empirical_estimation_rejects_invalid_ratio_inputs(
    workers,
    observed: Decimal,
    match: str,
) -> None:
    dataset = _analysis_dataset((_record(),))
    record = dataset.experiments[0].record
    rss = record.summary.batch_rss_statistics
    invalid_summary = replace(
        record.summary,
        batch_rss_statistics=replace(
            rss,
            incremental_rss=replace(rss.incremental_rss, mean=observed),
        ),
    )
    invalid_config = replace(record.config, worker_count=workers)
    invalid_record = replace(
        record,
        config=invalid_config,
        summary=invalid_summary,
    )
    invalid_dataset = ValidatedExperimentDataset(
        dataset.dataset_identifier,
        (replace(dataset.experiments[0], record=invalid_record),),
    )
    with pytest.raises(ValueError, match=match):
        estimate_empirical_memory(invalid_dataset)


def test_empirical_estimation_zero_memory_and_workload_partition() -> None:
    dataset = _analysis_dataset(
        (
            _record(
                source_name="memory-concurrent-hashing-w01-b2.txt",
                workers=1,
                baselines=(Decimal("100"), Decimal("100")),
                finals=(Decimal("100"), Decimal("100")),
                increments=(Decimal("0"), Decimal("0")),
            ),
            _record(
                source_name="memory-concurrent-verification-w01-b2.txt",
                workload="verification",
                workers=1,
                baselines=(Decimal("100"), Decimal("100")),
                finals=(Decimal("100"), Decimal("100")),
                increments=(Decimal("20"), Decimal("20")),
            ),
        )
    )
    estimate = estimate_empirical_memory(dataset)

    assert estimate.coefficient_mib_per_worker == Decimal("10")
    assert estimate.hashing_coefficient_mib_per_worker == Decimal("0")
    assert estimate.verification_coefficient_mib_per_worker == Decimal("20")
    assert estimate.observation_count == 2
    assert estimate.minimum_ratio_mib_per_worker == Decimal("0")
    assert estimate.maximum_ratio_mib_per_worker == Decimal("20")
    assert estimate.median_ratio_mib_per_worker == Decimal("10")


def test_prediction_error_statistics_mae_rmse_and_signed_counts() -> None:
    observations = (
        _prediction_observation("EXP-A", "90", "100"),
        _prediction_observation("EXP-B", "100", "100"),
        _prediction_observation("EXP-C", "110", "100"),
    )
    statistics = calculate_prediction_error_statistics(observations)

    assert statistics.mean_signed_error_mib == Decimal("0")
    _assert_decimal_close(
        statistics.mean_absolute_error_mib,
        Decimal("20") / Decimal("3"),
    )
    _assert_decimal_close(
        statistics.root_mean_squared_error_mib,
        (Decimal("200") / Decimal("3")).sqrt(),
    )
    assert statistics.maximum_absolute_error_mib == Decimal("10")
    assert statistics.underprediction_count == 1
    assert statistics.overprediction_count == 1
    assert statistics.exact_prediction_count == 1


@pytest.mark.parametrize(
    ("observed", "predicted", "expected_signed", "expected_absolute"),
    [
        ("90", "100", Decimal("-10"), Decimal("10")),
        ("100", "100", Decimal("0"), Decimal("0")),
        ("110", "100", Decimal("10"), Decimal("10")),
    ],
)
def test_prediction_observation_signed_error_boundaries(
    observed: str,
    predicted: str,
    expected_signed: Decimal,
    expected_absolute: Decimal,
) -> None:
    observation = _prediction_observation(
        "EXP",
        observed,
        predicted,
    )
    assert observation.signed_prediction_error_mib == expected_signed
    assert observation.absolute_prediction_error_mib == expected_absolute


def test_prediction_all_percentage_denominators_undefined() -> None:
    observations = (
        _prediction_observation("EXP-A", "0", "10"),
        _prediction_observation("EXP-B", "10", "0"),
    )
    statistics = calculate_prediction_error_statistics(observations)

    assert statistics.mean_expected_denominator_percentage_error is None
    assert statistics.undefined_expected_denominator_percentage_count == 1
    assert statistics.expected_denominator_percentage_observation_count == 1
    assert statistics.conventional_mape is None
    assert statistics.undefined_conventional_mape_count == 1


def test_prediction_both_zero_denominator_is_explicitly_undefined() -> None:
    observation = _prediction_observation("EXP-A", "0", "0")
    statistics = calculate_prediction_error_statistics((observation,))

    assert observation.expected_denominator_percentage_error is None
    assert observation.observed_denominator_absolute_percentage_error is None
    assert statistics.mean_expected_denominator_percentage_error is None
    assert statistics.conventional_mape is None


def test_prediction_cohort_empty_optional_cohorts_are_skipped() -> None:
    dataset = _analysis_dataset(
        (
            _record(
                source_name="memory-concurrent-hashing-w01-b2.txt",
                workload="hashing",
                workers=1,
                baselines=(Decimal("100"), Decimal("100")),
            ),
        )
    )
    sustained_free = replace(
        dataset,
        experiments=tuple(
            experiment
            for experiment in dataset.experiments
            if experiment.record.config.run_kind == "concurrent"
        ),
    )
    analysis = analyze_memory_predictions(sustained_free)

    groups = tuple(
        evaluation.evaluation_group
        for evaluation in analysis.evaluations
    )
    assert "sustained_experiment" not in groups
    assert "sustained_batch" not in groups
    assert "concurrent_experiment" in groups
    assert "concurrent_batch" in groups


def _regression_observations(
    points: tuple[tuple[int, str], ...],
    *,
    workload: str = "hashing",
    prefix: str = "REG",
) -> tuple[RegressionObservation, ...]:
    return tuple(
        RegressionObservation(
            experiment_identifier=f"{prefix}-{index:02d}",
            workload=workload,
            worker_count=worker_count,
            observed_mean_incremental_rss_mib=Decimal(value),
        )
        for index, (worker_count, value) in enumerate(points, start=1)
    )


def test_ols_fits_perfect_linear_relationship_with_nonzero_intercept() -> None:
    observations = _regression_observations(
        ((1, "5"), (2, "8"), (3, "11"))
    )

    result = fit_linear_regression(observations)

    assert result.regression_method == "ordinary_least_squares"
    assert result.observation_count == 3
    assert result.slope_mib_per_worker == Decimal("3")
    assert result.intercept_mib == Decimal("2")
    assert result.sum_squared_errors_mib_squared == Decimal(0)
    assert result.mean_absolute_error_mib == Decimal(0)
    assert result.root_mean_squared_error_mib == Decimal(0)
    assert result.r_squared == Decimal(1)
    assert result.r_squared_status == "defined"
    assert tuple(
        prediction.predicted_incremental_rss_mib
        for prediction in result.predictions
    ) == (Decimal("5"), Decimal("8"), Decimal("11"))
    assert result.numeric_measurements_are_rounded_report_values
    assert result == fit_linear_regression(tuple(reversed(observations)))


def test_ols_computes_known_residual_sse_mae_rmse_and_centered_r_squared() -> None:
    observations = _regression_observations(
        ((1, "3"), (2, "5"), (3, "8"))
    )

    result = fit_linear_regression(observations)

    assert result.slope_mib_per_worker == Decimal("2.5")
    _assert_decimal_close(
        result.intercept_mib,
        Decimal(1) / Decimal(3),
    )
    _assert_decimal_close(
        result.sum_squared_errors_mib_squared,
        Decimal(1) / Decimal(6),
    )
    _assert_decimal_close(
        result.mean_absolute_error_mib,
        Decimal(2) / Decimal(9),
    )
    assert abs(
        result.root_mean_squared_error_mib
        - (Decimal(1) / Decimal(18)).sqrt()
    ) < Decimal("1e-25")
    assert result.r_squared is not None
    _assert_decimal_close(
        result.r_squared,
        Decimal(75) / Decimal(76),
    )
    for prediction, expected in zip(
        result.predictions,
        (
            Decimal(1) / Decimal(6),
            Decimal(-1) / Decimal(3),
            Decimal(1) / Decimal(6),
        ),
        strict=True,
    ):
        _assert_decimal_close(prediction.residual_mib, expected)
    _assert_decimal_close(
        result.maximum_absolute_residual_mib,
        Decimal(1) / Decimal(3),
    )


def test_regression_through_origin_computes_slope_and_residual_statistics() -> None:
    observations = _regression_observations(
        ((1, "2"), (2, "5"), (3, "6"))
    )

    result = fit_linear_regression(observations, through_origin=True)

    assert result.regression_method == "through_origin"
    _assert_decimal_close(
        result.slope_mib_per_worker,
        Decimal(15) / Decimal(7),
    )
    assert result.intercept_mib == Decimal(0)
    _assert_decimal_close(
        result.sum_squared_errors_mib_squared,
        Decimal(5) / Decimal(7),
    )
    _assert_decimal_close(
        result.mean_absolute_error_mib,
        Decimal(3) / Decimal(7),
    )
    assert abs(
        result.root_mean_squared_error_mib
        - (Decimal(5) / Decimal(21)).sqrt()
    ) < Decimal("1e-25")
    for prediction, expected in zip(
        result.predictions,
        (
            Decimal(-1) / Decimal(7),
            Decimal(5) / Decimal(7),
            Decimal(-3) / Decimal(7),
        ),
        strict=True,
    ):
        _assert_decimal_close(prediction.residual_mib, expected)
    assert result.r_squared is None
    assert result.r_squared_status == "not_reported_for_through_origin"
    assert "not directly comparable" in result.fitting_methodology


def test_ols_reports_undefined_r_squared_for_constant_dependent_values() -> None:
    observations = _regression_observations(
        ((1, "7"), (2, "7"), (3, "7"))
    )

    result = fit_linear_regression(observations)

    assert result.slope_mib_per_worker == Decimal(0)
    assert result.intercept_mib == Decimal("7")
    assert result.sum_squared_errors_mib_squared == Decimal(0)
    assert result.r_squared is None
    assert result.r_squared_status == "undefined_zero_dependent_variance"


def test_regression_rejects_insufficient_observations_and_zero_variance() -> None:
    with pytest.raises(ValueError, match="at least two"):
        fit_linear_regression(_regression_observations(((1, "4"),)))
    with pytest.raises(ValueError, match="at least two"):
        fit_linear_regression(
            _regression_observations(((1, "4"),)),
            through_origin=True,
        )

    with pytest.raises(ValueError, match="worker-count variance"):
        fit_linear_regression(
            _regression_observations(((2, "4"), (2, "6")))
        )


def test_origin_regression_rejects_zero_denominator() -> None:
    observations = _regression_observations(((0, "4"), (0, "6")))

    with pytest.raises(ValueError, match="denominator must be nonzero"):
        fit_linear_regression(observations, through_origin=True)


@pytest.mark.parametrize(
    ("worker_count", "workload", "observed"),
    (
        (-1, "hashing", Decimal("1")),
        (True, "hashing", Decimal("1")),
        (1, "unsupported", Decimal("1")),
        (1, "hashing", Decimal("NaN")),
        (1, "hashing", Decimal("Infinity")),
        (1, "hashing", Decimal("-1")),
    ),
)
def test_regression_observations_reject_invalid_values(
    worker_count: int,
    workload: str,
    observed: Decimal,
) -> None:
    with pytest.raises(ValueError):
        RegressionObservation(
            experiment_identifier="INVALID",
            workload=workload,
            worker_count=worker_count,
            observed_mean_incremental_rss_mib=observed,
        )


def test_fit_linear_regression_rejects_invalid_sequence_items_and_mode() -> None:
    with pytest.raises(TypeError, match="RegressionObservation"):
        fit_linear_regression((object(), object()))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="through_origin"):
        fit_linear_regression(
            _regression_observations(((1, "1"), (2, "2"))),
            through_origin=1,  # type: ignore[arg-type]
        )


@pytest.mark.parametrize(
    ("residuals", "sse", "mae", "rmse", "maximum"),
    [
        ((), None, None, None, None),
        ((Decimal("-2"),), Decimal("4"), Decimal("2"), Decimal("2"), Decimal("2")),
        (
            (Decimal("-2"), Decimal("0"), Decimal("2")),
            Decimal("8"),
            Decimal("4") / Decimal("3"),
            (Decimal("8") / Decimal("3")).sqrt(),
            Decimal("2"),
        ),
    ],
)
def test_residual_statistics_boundaries(
    residuals: tuple[Decimal, ...],
    sse,
    mae,
    rmse,
    maximum,
) -> None:
    if not residuals:
        with pytest.raises(ValueError, match="at least one residual"):
            comparative_password_memory._residual_statistics(residuals)
        return
    actual_sse, actual_mae, actual_rmse, actual_maximum = (
        comparative_password_memory._residual_statistics(residuals)
    )
    assert actual_sse == sse
    assert abs(actual_mae - mae) < Decimal("1e-25")
    assert abs(actual_rmse - rmse) < Decimal("1e-25")
    assert actual_maximum == maximum


def test_negative_slope_fit_and_duplicate_identifier_rejection() -> None:
    observations = _regression_observations(
        ((1, "10"), (2, "8"), (3, "6"))
    )
    result = fit_linear_regression(observations)
    assert result.slope_mib_per_worker == Decimal("-2")
    assert result.intercept_mib == Decimal("12")
    assert result.sum_squared_errors_mib_squared == Decimal("0")
    assert result.r_squared == Decimal("1")

    duplicate = replace(
        observations[1],
        experiment_identifier=observations[0].experiment_identifier,
    )
    with pytest.raises(ValueError, match="unique experiment identifiers"):
        fit_linear_regression((observations[0], duplicate))


@pytest.mark.parametrize(
    ("observations", "match"),
    [
        ("not-a-sequence", "observations must be a sequence"),
        ((object(), object()), "RegressionObservation"),
    ],
)
def test_fit_linear_regression_invalid_sequence_variants(
    observations,
    match: str,
) -> None:
    with pytest.raises((TypeError, ValueError), match=match):
        fit_linear_regression(observations)


def test_decimal_context_isolation_success_and_exception() -> None:
    with localcontext() as caller:
        caller.prec = 7
        caller.rounding = ROUND_DOWN
        caller.Emin = -99
        caller.Emax = 99
        caller.clear_traps()
        caller.traps[InvalidOperation] = True
        before = (caller.prec, caller.rounding, caller.Emin, caller.Emax)
        with comparative_password_memory._decimal_calculation_context():
            assert getcontext().prec == 34
            assert getcontext().rounding == comparative_password_memory.ROUND_HALF_EVEN
            assert getcontext().Emin == caller.Emin
            assert getcontext().Emax == caller.Emax
        assert (caller.prec, caller.rounding, caller.Emin, caller.Emax) == before

        try:
            with comparative_password_memory._decimal_calculation_context():
                raise RuntimeError("context test")
        except RuntimeError:
            pass
        assert (caller.prec, caller.rounding, caller.Emin, caller.Emax) == before


def test_decimal_extreme_exponent_limit_is_explicit() -> None:
    with comparative_password_memory._decimal_calculation_context():
        tiny = Decimal("1e-999999")
        assert tiny.is_finite()
        assert tiny - comparative_password_memory._half_quantum(tiny) > 0

        with localcontext() as probe:
            probe.prec = 34
            probe.Emin = -999999
            probe.Emax = 999999
            probe.clear_traps()
            probe.traps[Overflow] = True
            with pytest.raises(Overflow):
                _ = Decimal("1e999999") * Decimal("10")


def test_theoretical_and_default_planning_coefficient_rejections() -> None:
    record = _record()

    invalid_memory_cost = replace(
        record,
        config=replace(
            record.config,
            argon2_parameters=replace(
                record.config.argon2_parameters,
                memory_cost_kib=0,
            ),
        ),
    )
    invalid_memory_dataset = ValidatedExperimentDataset(
        "invalid-memory-cost",
        (ValidatedExperiment("EXP-01", invalid_memory_cost),),
    )
    with pytest.raises(ValueError, match="positive Argon2 memory_cost_kib"):
        comparative_password_memory._theoretical_memory_coefficient(
            invalid_memory_dataset
        )

    invalid_expected = replace(
        record,
        config=replace(
            record.config,
            expected_memory_per_worker_mib=Decimal("0"),
        ),
    )
    invalid_expected_dataset = ValidatedExperimentDataset(
        "invalid-expected",
        (ValidatedExperiment("EXP-01", invalid_expected),),
    )
    with pytest.raises(ValueError, match="expected memory per worker"):
        comparative_password_memory._theoretical_memory_coefficient(
            invalid_expected_dataset
        )

    mismatch = replace(
        record,
        config=replace(
            record.config,
            argon2_parameters=replace(
                record.config.argon2_parameters,
                memory_cost_kib=65537,
            ),
        ),
    )
    mismatch_dataset = ValidatedExperimentDataset(
        "mismatch",
        (ValidatedExperiment("EXP-01", mismatch),),
    )
    with pytest.raises(ValueError, match="does not agree"):
        comparative_password_memory._theoretical_memory_coefficient(
            mismatch_dataset
        )

    inconsistent = replace(
        record,
        config=replace(
            record.config,
            argon2_parameters=replace(
                record.config.argon2_parameters,
                memory_cost_kib=32768,
            ),
            estimated_memory_per_worker_mib=Decimal("32"),
        ),
    )
    inconsistent_dataset = ValidatedExperimentDataset(
        "inconsistent",
        (
            ValidatedExperiment("EXP-01", record),
            ValidatedExperiment("EXP-02", inconsistent),
        ),
    )
    with pytest.raises(ValueError, match="advisory estimate"):
        comparative_password_memory._default_planning_coefficient(
            inconsistent_dataset
        )

    second_record = replace(
        record,
        config=replace(
            record.config,
            argon2_parameters=replace(
                record.config.argon2_parameters,
                memory_cost_kib=32768,
            ),
            expected_memory_per_worker_mib=Decimal("32"),
        ),
    )
    coefficient_inconsistent_dataset = ValidatedExperimentDataset(
        "coefficient-inconsistent",
        (
            ValidatedExperiment("EXP-01", record),
            ValidatedExperiment("EXP-02", second_record),
        ),
    )
    with pytest.raises(ValueError, match="theoretical memory coefficient"):
        comparative_password_memory._theoretical_memory_coefficient(
            coefficient_inconsistent_dataset
        )

    zero_planning_record = replace(
        record,
        config=replace(
            record.config,
            estimated_memory_per_worker_mib=Decimal("0"),
        ),
    )
    zero_planning_dataset = ValidatedExperimentDataset(
        "zero-planning",
        (ValidatedExperiment("EXP-01", zero_planning_record),),
    )
    with pytest.raises(ValueError, match="planning coefficient must be positive"):
        comparative_password_memory._default_planning_coefficient(
            zero_planning_dataset
        )


def test_memory_scaling_rejects_missing_workloads_workers_and_identifiers() -> None:
    record = _record(
        source_name="memory-concurrent-hashing-w03-b2.txt",
        workers=3,
        baselines=(Decimal("100"), Decimal("100")),
        finals=(Decimal("100"), Decimal("100")),
        increments=(Decimal("64"), Decimal("64")),
    )
    record = replace(record, config=replace(record.config, worker_count=3))
    dataset = ValidatedExperimentDataset(
        "unsupported-worker",
        (ValidatedExperiment("EXP-01", record),),
    )
    with pytest.raises(ValueError, match="unsupported concurrent"):
        comparative_password_memory._concurrent_regression_cohorts(dataset)

    valid_record = _record()
    missing_identifier_dataset = ValidatedExperimentDataset(
        "missing-id",
        (ValidatedExperiment(None, valid_record),),
    )
    with pytest.raises(ValueError, match="externally assigned"):
        comparative_password_memory._concurrent_regression_cohorts(
            missing_identifier_dataset
        )


def test_mean_and_residual_helpers_reject_empty_values() -> None:
    with pytest.raises(ValueError, match="at least one value"):
        comparative_password_memory._mean_decimal(())
    with pytest.raises(ValueError, match="at least one residual"):
        comparative_password_memory._residual_statistics(())


def test_prediction_cohort_rejects_missing_external_identifier() -> None:
    record = _record()
    experiment = ValidatedExperiment(None, record)
    model = comparative_password_memory.MemoryPredictionModel(
        model_identifier="model",
        description="synthetic",
        coefficient_mib_per_worker=Decimal("64"),
        coefficient_derivation_method="synthetic",
    )
    with pytest.raises(ValueError, match="assigned experiment identifiers"):
        comparative_password_memory._prediction_observations_for_cohort(
            model,
            (experiment,),
            "experiment_mean",
        )


def test_concurrent_regression_cohort_rejects_negative_and_missing_worker_counts() -> None:
    record = _record()
    rss = record.summary.batch_rss_statistics
    negative_record = replace(
        record,
        summary=replace(
            record.summary,
            batch_rss_statistics=replace(
                rss,
                incremental_rss=replace(
                    rss.incremental_rss,
                    mean=Decimal("-1"),
                ),
            ),
        ),
    )
    negative_dataset = ValidatedExperimentDataset(
        "negative",
        (ValidatedExperiment("EXP-01", negative_record),),
    )
    with pytest.raises(ValueError, match="mean incremental RSS"):
        comparative_password_memory._concurrent_regression_cohorts(
            negative_dataset
        )

    missing_worker_record = _record(
        source_name="memory-concurrent-hashing-w04-b2.txt",
        workers=4,
    )
    missing_worker_dataset = ValidatedExperimentDataset(
        "missing-worker",
        (ValidatedExperiment("EXP-01", missing_worker_record),),
    )
    with pytest.raises(ValueError, match="expected exactly one"):
        comparative_password_memory._concurrent_regression_cohorts(
            missing_worker_dataset
        )


def test_memory_scaling_analyzes_three_equal_weighted_concurrent_cohorts() -> None:
    records = _scaling_records(
        include_sustained=True,
        batch_counts=(2, 2, 4, 8, 2, 2, 2, 20),
    )
    analysis = analyze_memory_scaling(_analysis_dataset(records))

    assert len(analysis.hashing.observations) == 4
    assert len(analysis.verification.observations) == 4
    assert len(analysis.combined.observations) == 8
    assert all(
        observation.experiment_identifier != "EXP-09"
        for observation in analysis.combined.observations
    )
    assert analysis.hashing.ordinary_least_squares.observation_count == 4
    assert analysis.verification.ordinary_least_squares.observation_count == 4
    assert analysis.combined.ordinary_least_squares.observation_count == 8
    assert analysis.combined.ordinary_least_squares.numeric_measurements_are_rounded_report_values
    assert analysis.hashing.model_comparisons[1].slope_mib_per_worker == (
        Decimal("10.375")
    )
    assert analysis.verification.model_comparisons[1].slope_mib_per_worker == (
        Decimal("21.5")
    )
    assert analysis.combined.model_comparisons[1].slope_mib_per_worker == (
        Decimal("15.9375")
    )
    assert all(len(cohort.model_comparisons) == 5 for cohort in (
        analysis.hashing,
        analysis.verification,
        analysis.combined,
    ))
    for cohort in (analysis.hashing, analysis.verification, analysis.combined):
        assert {item.observation_count for item in cohort.model_comparisons} == {
            len(cohort.observations)
        }
        assert all(
            "In-sample" in comparison.evaluation_design
            for comparison in cohort.model_comparisons
        )
        assert all(
            comparison.numeric_measurements_are_rounded_report_values
            for comparison in cohort.model_comparisons
        )


def test_memory_scaling_reports_observed_theoretical_and_marginal_values() -> None:
    analysis = analyze_memory_scaling(
        _analysis_dataset(_scaling_records())
    )

    hashing = analysis.hashing.scaling_points
    assert tuple(point.worker_count for point in hashing) == (1, 2, 4, 8)
    assert tuple(
        point.observed_scaling_relative_to_one_worker for point in hashing
    ) == tuple(map(Decimal, ("1", "2.1", "4.3", "8.2")))
    assert tuple(
        point.theoretical_scaling_relative_to_one_worker for point in hashing
    ) == tuple(map(Decimal, ("1", "2", "4", "8")))
    assert tuple(
        point.observed_memory_per_worker_mib for point in hashing
    ) == tuple(map(Decimal, ("10", "10.5", "10.75", "10.25")))
    assert tuple(
        point.marginal_memory_increase_mib for point in hashing
    ) == (None, Decimal("11"), Decimal("22"), Decimal("39"))
    assert tuple(
        point.marginal_memory_increase_per_additional_worker_mib
        for point in hashing
    ) == (None, Decimal("11"), Decimal("11"), Decimal("9.75"))

    verification = analysis.verification.scaling_points
    assert tuple(
        point.observed_scaling_relative_to_one_worker
        for point in verification
    ) == tuple(map(Decimal, ("1", "2.2", "4.3", "9")))
    assert tuple(
        point.marginal_memory_increase_mib for point in verification
    ) == (None, Decimal("24"), Decimal("42"), Decimal("94"))
    assert tuple(
        point.marginal_memory_increase_per_additional_worker_mib
        for point in verification
    ) == (None, Decimal("24"), Decimal("21"), Decimal("23.5"))
    assert analysis.combined.scaling_points == ()


def test_memory_scaling_preserves_undefined_observed_ratio_for_zero_baseline() -> None:
    analysis = analyze_memory_scaling(
        _analysis_dataset(
            _scaling_records(hashing_values=("0", "10", "20", "40"))
        )
    )

    assert tuple(
        point.observed_scaling_relative_to_one_worker
        for point in analysis.hashing.scaling_points
    ) == (None, None, None, None)


def test_memory_scaling_is_deterministic_and_result_models_are_immutable() -> None:
    dataset = _analysis_dataset(_scaling_records())

    first = analyze_memory_scaling(dataset)
    second = analyze_memory_scaling(dataset)

    assert first == second
    with pytest.raises(FrozenInstanceError):
        first.hashing.ordinary_least_squares.slope_mib_per_worker = (
            Decimal("1")
        )  # type: ignore[misc]
    with pytest.raises(AttributeError):
        first.hashing.scaling_points.append(first.hashing.scaling_points[0])  # type: ignore[attr-defined]


def test_monotonic_trend_and_marginal_throughput_boundaries() -> None:
    assert comparative_password_memory._monotonic_trend(
        (Decimal("1"), Decimal("2"), Decimal("3")),
        decreasing=False,
    ) is True
    assert comparative_password_memory._monotonic_trend(
        (Decimal("3"), Decimal("2"), Decimal("1")),
        decreasing=True,
    ) is True
    assert comparative_password_memory._monotonic_trend(
        (Decimal("1"), None, Decimal("3")),
        decreasing=False,
    ) is None

    previous = comparative_password_memory.ComputationalScalingPoint(
        experiment_identifier="EXP-2",
        workload="hashing",
        worker_count=2,
        aggregate_active_throughput_ops_per_second=Decimal("20"),
        mean_batch_duration_ms=Decimal("100"),
        p95_batch_duration_ms=Decimal("119"),
        p99_batch_duration_ms=Decimal("120"),
        mean_incremental_rss_mib=Decimal("20"),
        speedup=Decimal("2"),
        scaling_efficiency_percentage=Decimal("100"),
        ideal_linear_throughput_ops_per_second=Decimal("20"),
        signed_throughput_difference_ops_per_second=Decimal("0"),
        relative_throughput_difference_percentage=Decimal("0"),
        mean_duration_ratio_to_one_worker=Decimal("1"),
        mean_duration_inflation_percentage=Decimal("0"),
        p95_duration_ratio_to_one_worker=Decimal("1"),
        p95_duration_inflation_percentage=Decimal("0"),
        p99_duration_ratio_to_one_worker=Decimal("1"),
        p99_duration_inflation_percentage=Decimal("0"),
        resource_efficiency=comparative_password_memory.ResourceEfficiencyAnalysis(
            experiment_identifier="EXP-2",
            workload="hashing",
            worker_count=2,
            aggregate_active_throughput_ops_per_second=Decimal("20"),
            mean_incremental_rss_mib=Decimal("20"),
            incremental_rss_gib=Decimal("20") / Decimal("1024"),
            operations_per_second_per_mib=Decimal("1"),
            operations_per_second_per_gib=Decimal("1024"),
            relative_efficiency_to_one_worker=Decimal("1"),
            efficiency_change_from_one_worker_percentage=Decimal("0"),
            numeric_measurements_are_rounded_report_values=True,
            interpretation_limitations=(),
        ),
        numeric_measurements_are_rounded_report_values=True,
        interpretation_limitations=(),
    )
    current = replace(
        previous,
        experiment_identifier="EXP-4",
        worker_count=4,
        aggregate_active_throughput_ops_per_second=Decimal("30"),
        mean_incremental_rss_mib=Decimal("24"),
        mean_batch_duration_ms=Decimal("90"),
        p95_batch_duration_ms=Decimal("100"),
        p99_batch_duration_ms=Decimal("110"),
    )
    marginal = comparative_password_memory._build_marginal_throughput_analysis(
        previous,
        current,
    )
    assert marginal.additional_workers == 2
    assert marginal.additional_throughput_ops_per_second == Decimal("10")
    assert marginal.relative_throughput_improvement_percentage == Decimal("50")
    assert marginal.additional_throughput_per_added_worker_ops_per_second == Decimal("5")
    assert marginal.additional_memory_mib == Decimal("4")
    assert marginal.additional_throughput_per_additional_gib_ops_per_second == Decimal("2560")
    assert marginal.relative_mean_batch_duration_change_percentage == Decimal("-10")


def test_resource_efficiency_zero_memory_is_undefined() -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    dataset = analysis.dataset
    experiment = next(
        item
        for item in dataset.experiments
        if item.record.config.worker_count == 1
    )
    efficiency = comparative_password_memory._build_resource_efficiency_analysis(
        experiment,
        baseline_throughput=Decimal("10"),
        baseline_memory_mib=Decimal("0"),
    )
    assert efficiency.operations_per_second_per_gib is not None
    assert efficiency.relative_efficiency_to_one_worker is None


def test_compare_metric_reports_direction_ratio_and_zero_denominators() -> None:
    equal = compare_metric(
        Decimal("10"),
        Decimal("10"),
        metric_name="synthetic metric",
        unit="units",
    )
    increase = compare_metric(
        Decimal("10"),
        Decimal("15"),
        metric_name="synthetic metric",
        unit="units",
    )
    decrease = compare_metric(
        Decimal("10"),
        Decimal("8"),
        metric_name="synthetic metric",
        unit="units",
    )
    zero_reference = compare_metric(
        Decimal(0),
        Decimal("5"),
        metric_name="synthetic metric",
        unit="units",
    )

    assert equal.signed_difference == Decimal(0)
    assert equal.absolute_difference == Decimal(0)
    assert equal.relative_difference_percentage == Decimal(0)
    assert equal.verification_to_hashing_ratio == Decimal(1)
    assert increase.signed_difference == Decimal("5")
    assert increase.absolute_difference == Decimal("5")
    assert increase.relative_difference_percentage == Decimal("50")
    assert increase.verification_to_hashing_ratio == Decimal("1.5")
    assert decrease.signed_difference == Decimal("-2")
    assert decrease.absolute_difference == Decimal("2")
    assert decrease.relative_difference_percentage == Decimal("-20")
    assert decrease.verification_to_hashing_ratio == Decimal("0.8")
    assert zero_reference.signed_difference == Decimal("5")
    assert zero_reference.absolute_difference == Decimal("5")
    assert zero_reference.relative_difference_percentage is None
    assert zero_reference.verification_to_hashing_ratio is None


@pytest.mark.parametrize(
    "values",
    (
        (Decimal("NaN"), Decimal("1")),
        (Decimal("1"), Decimal("Infinity")),
        (Decimal("-Infinity"), Decimal("1")),
    ),
)
def test_compare_metric_rejects_nonfinite_values(
    values: tuple[Decimal, Decimal],
) -> None:
    with pytest.raises(ValueError, match="finite Decimal"):
        compare_metric(
            *values,
            metric_name="synthetic metric",
            unit="units",
        )


def test_compare_metric_rejects_missing_metric_metadata() -> None:
    with pytest.raises(ValueError, match="metric_name"):
        compare_metric(
            Decimal("1"),
            Decimal("2"),
            metric_name=" ",
            unit="units",
        )
    with pytest.raises(ValueError, match="unit"):
        compare_metric(
            Decimal("1"),
            Decimal("2"),
            metric_name="synthetic metric",
            unit=" ",
        )


def test_coefficient_of_variation_uses_population_statistics_and_zero_mean() -> None:
    assert calculate_coefficient_of_variation(
        Decimal("10"),
        Decimal("2"),
    ) == Decimal("20")
    assert calculate_coefficient_of_variation(
        Decimal("0"),
        Decimal("2"),
    ) is None
    assert calculate_coefficient_of_variation(
        Decimal("10"),
        Decimal("0"),
    ) == Decimal("0")


@pytest.mark.parametrize(
    ("mean", "standard_deviation"),
    (
        (Decimal("-1"), Decimal("1")),
        (Decimal("1"), Decimal("-1")),
        (Decimal("NaN"), Decimal("1")),
        (Decimal("1"), Decimal("Infinity")),
    ),
)
def test_coefficient_of_variation_rejects_invalid_values(
    mean: Decimal,
    standard_deviation: Decimal,
) -> None:
    with pytest.raises(ValueError):
        calculate_coefficient_of_variation(mean, standard_deviation)


@pytest.mark.parametrize(
    ("hashing_value", "verification_value"),
    [
        (None, None),
        (Decimal("10"), None),
        (None, Decimal("12")),
    ],
)
def test_optional_metric_comparison_preserves_undefined_values(
    hashing_value,
    verification_value,
) -> None:
    result = comparative_password_memory._compare_optional_metric(
        hashing_value,
        verification_value,
        metric_name="synthetic",
        unit="units",
        hashing_observation_count=1,
        verification_observation_count=1,
        numeric_measurements_are_rounded_report_values=True,
    )
    assert result.signed_difference is None
    assert result.absolute_difference is None
    assert result.relative_difference_percentage is None
    assert result.verification_to_hashing_ratio is None


@pytest.mark.parametrize(
    ("hashing_count", "verification_count", "match"),
    [
        (0, 1, "positive integers"),
        (1, 0, "positive integers"),
        (True, 1, "positive integers"),
    ],
)
def test_optional_metric_comparison_rejects_invalid_counts(
    hashing_count,
    verification_count,
    match: str,
) -> None:
    with pytest.raises(ValueError, match=match):
        comparative_password_memory._compare_optional_metric(
            None,
            None,
            metric_name="synthetic",
            unit="units",
            hashing_observation_count=hashing_count,
            verification_observation_count=verification_count,
            numeric_measurements_are_rounded_report_values=True,
        )


def test_optional_metric_comparison_rejects_invalid_metadata() -> None:
    with pytest.raises(ValueError, match="metric_name"):
        comparative_password_memory._compare_optional_metric(
            None,
            None,
            metric_name=" ",
            unit="units",
            hashing_observation_count=1,
            verification_observation_count=1,
            numeric_measurements_are_rounded_report_values=True,
        )
    with pytest.raises(ValueError, match="unit"):
        comparative_password_memory._compare_optional_metric(
            None,
            None,
            metric_name="synthetic",
            unit=" ",
            hashing_observation_count=1,
            verification_observation_count=1,
            numeric_measurements_are_rounded_report_values=True,
        )
    with pytest.raises(ValueError, match="measurement provenance"):
        comparative_password_memory._compare_optional_metric(
            None,
            None,
            metric_name="synthetic",
            unit="units",
            hashing_observation_count=1,
            verification_observation_count=1,
            numeric_measurements_are_rounded_report_values=1,
        )


def test_one_workload_experiment_requires_unique_match() -> None:
    record = _record()
    experiment = ValidatedExperiment("EXP-01", record)

    assert comparative_password_memory._one_workload_experiment(
        (experiment,),
        workload="hashing",
        run_kind="concurrent",
        worker_count=1,
    ) is experiment

    with pytest.raises(ValueError, match="missing"):
        comparative_password_memory._one_workload_experiment(
            (),
            workload="hashing",
            run_kind="concurrent",
            worker_count=1,
        )
    with pytest.raises(ValueError, match="ambiguous"):
        comparative_password_memory._one_workload_experiment(
            (experiment, experiment),
            workload="hashing",
            run_kind="concurrent",
            worker_count=1,
        )


def test_workload_match_rejects_summary_and_controlled_configuration_differences() -> None:
    records = _workload_comparison_records()
    hashing = next(
        ValidatedExperiment(
            "HASH",
            record,
        )
        for record in records
        if record.config.run_kind == "concurrent"
        and record.config.workload == "Password hashing"
        and record.config.worker_count == 1
    )
    verification = next(
        ValidatedExperiment(
            "VERIFY",
            record,
        )
        for record in records
        if record.config.run_kind == "concurrent"
        and record.config.workload == "Password verification"
        and record.config.worker_count == 1
    )

    mismatched_config = replace(
        verification,
        record=replace(
            verification.record,
            config=replace(
                verification.record.config,
                configured_recovery_interval_seconds=Decimal("0.6"),
            ),
        ),
    )
    with pytest.raises(ValueError, match="incompatible controlled"):
        comparative_password_memory._validate_workload_match(
            hashing,
            mismatched_config,
        )

    mismatched_summary = replace(
        verification,
        record=replace(
            verification.record,
            summary=replace(
                verification.record.summary,
                completed_operation_count=999,
            ),
        ),
    )
    with pytest.raises(ValueError, match="summary counts disagree"):
        comparative_password_memory._validate_workload_match(
            hashing,
            mismatched_summary,
        )


def test_computational_scaling_cohorts_reject_missing_baseline_and_duplicates() -> None:
    records = _workload_comparison_records()
    hashing_only = tuple(
        record
        for record in records
        if record.config.workload == "Password hashing"
    )
    missing_verification = ValidatedExperimentDataset(
        "missing-verification",
        tuple(
            ValidatedExperiment(f"H-{index}", record)
            for index, record in enumerate(hashing_only)
        ),
    )
    with pytest.raises(ValueError, match="requires concurrent verification"):
        comparative_password_memory._validate_computational_scaling_cohorts(
            missing_verification
        )

    dataset = _analysis_dataset(_scaling_records())
    records = list(dataset.experiments)
    one = next(
        experiment
        for experiment in records
        if experiment.record.config.workload == "Password hashing"
        and experiment.record.config.worker_count == 1
    )
    duplicate = replace(records[-1], experiment_identifier="DUP-HASH")
    duplicate_dataset = ValidatedExperimentDataset(
        "duplicate",
        (one, duplicate),
    )
    with pytest.raises(ValueError, match="missing|requires|ambiguous"):
        comparative_password_memory._validate_computational_scaling_cohorts(
            duplicate_dataset
        )


def test_workload_analysis_compares_matching_concurrent_and_sustained_reports() -> None:
    dataset = _analysis_dataset(_workload_comparison_records())

    analysis = analyze_workload_comparisons(dataset)

    assert tuple(
        comparison.worker_count
        for comparison in analysis.concurrent_comparisons
    ) == (1, 2, 4, 8)
    assert all(
        comparison.run_kind == "concurrent"
        and comparison.batch_count == 2
        for comparison in analysis.concurrent_comparisons
    )
    first = analysis.concurrent_comparisons[0]
    memory = first.metric("Mean batch incremental RSS")
    assert memory.hashing_value == Decimal("64.50")
    assert memory.verification_value == Decimal("66.00")
    assert memory.signed_difference == Decimal("1.50")
    assert memory.absolute_difference == Decimal("1.50")
    assert memory.relative_difference_percentage is not None
    _assert_decimal_close(
        memory.relative_difference_percentage,
        Decimal("1.50") / Decimal("64.50") * Decimal(100),
    )
    assert memory.verification_to_hashing_ratio is not None
    _assert_decimal_close(
        memory.verification_to_hashing_ratio,
        Decimal("66.00") / Decimal("64.50"),
    )
    assert memory.hashing_observation_count == 2
    assert memory.verification_observation_count == 2
    assert memory.numeric_measurements_are_rounded_report_values
    assert first.metric("Minimum batch incremental RSS").hashing_value == Decimal("64")
    assert first.metric("Maximum batch incremental RSS").verification_value == Decimal("67")
    assert first.metric(
        "Population standard deviation of batch incremental RSS"
    ).hashing_value == Decimal("0.50")
    assert first.metric("Experiment maximum observed RSS").verification_value == Decimal("167.00")
    assert first.metric("Mean observed memory per worker").hashing_value == Decimal("64.50")
    assert first.metric("Experiment residual RSS").hashing_value == Decimal("0")
    assert first.metric(
        "Reported signed memory prediction error"
    ).verification_value == Decimal("2.00")
    assert first.metric(
        "Reported absolute memory prediction error"
    ).hashing_value == Decimal("0.50")
    assert first.metric(
        "Reported percentage memory prediction error"
    ).verification_value == Decimal("3.1250")
    memory_cv = first.metric("Batch incremental RSS coefficient of variation")
    assert memory_cv.hashing_value is not None
    _assert_decimal_close(
        memory_cv.hashing_value,
        Decimal("0.50") / Decimal("64.50") * Decimal(100),
    )
    duration_cv = first.metric("Batch duration coefficient of variation")
    assert duration_cv.hashing_value is not None
    _assert_decimal_close(
        duration_cv.hashing_value,
        Decimal("10") / Decimal("110") * Decimal(100),
    )
    duration = first.metric("Mean batch duration")
    assert duration.hashing_value == Decimal("110")
    assert duration.verification_value == Decimal("90")
    assert duration.signed_difference == Decimal("-20")
    assert first.metric("Minimum batch duration").verification_value == Decimal("80")
    assert first.metric("Maximum batch duration").hashing_value == Decimal("120")
    assert first.metric(
        "Population standard deviation of batch duration"
    ).hashing_value == Decimal("10")
    assert first.metric("P95 batch duration").hashing_value == Decimal("119")
    assert first.metric("P99 batch duration").verification_value == Decimal("99.80")
    throughput = first.metric("Aggregate active throughput")
    assert throughput.hashing_value == Decimal("9.09")
    assert throughput.verification_value == Decimal("11.11")
    assert throughput.signed_difference == Decimal("2.02")
    assert analysis.sustained_comparison.run_kind == "sustained"
    assert analysis.sustained_comparison.worker_count == 4
    assert analysis.sustained_comparison.batch_count == 100
    assert analysis.sustained_comparison.hashing_experiment_identifier == "EXP-09"
    assert analysis.sustained_comparison.verification_experiment_identifier == "EXP-10"
    assert "not paired repeated trials" in " ".join(
        analysis.methodological_notes
    )


def test_workload_comparison_preserves_undefined_coefficient_values() -> None:
    records = list(_workload_comparison_records())
    records[0] = _record(
        source_name="memory-concurrent-hashing-w01-b2.txt",
        workload="hashing",
        workers=1,
        increments=(Decimal("0"), Decimal("0")),
        durations=(Decimal("100"), Decimal("120")),
        duration_p95_ms=Decimal("119"),
        duration_p99_ms=Decimal("119.80"),
    )
    analysis = analyze_workload_comparisons(_analysis_dataset(tuple(records)))

    memory_cv = analysis.concurrent_comparisons[0].metric(
        "Batch incremental RSS coefficient of variation"
    )
    assert memory_cv.hashing_value is None
    assert memory_cv.verification_value is not None
    assert memory_cv.signed_difference is None
    assert memory_cv.relative_difference_percentage is None
    assert memory_cv.verification_to_hashing_ratio is None


def test_workload_comparison_rejects_missing_concurrent_match() -> None:
    records = tuple(
        record
        for record in _workload_comparison_records()
        if not (
            record.config.run_kind == "concurrent"
            and record.config.workload == "Password verification"
            and record.config.worker_count == 2
        )
    )

    with pytest.raises(
        ValueError,
        match="missing concurrent verification experiment at 2 workers",
    ):
        analyze_workload_comparisons(_analysis_dataset(records))


def test_workload_comparison_rejects_ambiguous_match() -> None:
    dataset = _analysis_dataset(_workload_comparison_records())
    hashing_one_worker = next(
        experiment
        for experiment in dataset.experiments
        if experiment.record.config.run_kind == "concurrent"
        and experiment.record.config.workload == "Password hashing"
        and experiment.record.config.worker_count == 1
    )
    ambiguous = ValidatedExperimentDataset(
        dataset_identifier=dataset.dataset_identifier,
        experiments=(
            *dataset.experiments,
            ValidatedExperiment("EXTRA-HASH", hashing_one_worker.record),
        ),
    )

    with pytest.raises(
        ValueError,
        match="ambiguous concurrent hashing experiment at 1 workers",
    ):
        analyze_workload_comparisons(ambiguous)


def test_workload_comparison_rejects_batch_count_mismatch() -> None:
    records = list(_workload_comparison_records())
    original = records[0]
    records[0] = _record(
        source_name="memory-concurrent-hashing-w01-b3.txt",
        workload="hashing",
        workers=1,
        baselines=(Decimal("100"),) * 3,
        finals=(Decimal("100"),) * 3,
        increments=(Decimal("64"), Decimal("65"), Decimal("66")),
        durations=(Decimal("100"), Decimal("110"), Decimal("120")),
        duration_p95_ms=Decimal("119"),
        duration_p99_ms=Decimal("119.80"),
    )
    assert original.config.configured_batch_count == 2

    with pytest.raises(
        ValueError,
        match="configured_batch_count differs",
    ):
        analyze_workload_comparisons(_analysis_dataset(tuple(records)))


def test_workload_comparison_rejects_incompatible_controlled_configuration() -> None:
    records = list(_workload_comparison_records())
    records[0] = _record(
        source_name="memory-concurrent-hashing-w01-b2.txt",
        workload="hashing",
        workers=1,
        argon_memory_cost_kib=32768,
        expected_memory_per_worker_mib=Decimal("32"),
        increments=(Decimal("64"), Decimal("65")),
        durations=(Decimal("100"), Decimal("120")),
        duration_p95_ms=Decimal("119"),
        duration_p99_ms=Decimal("119.80"),
    )
    requirements = ConfigurationRequirements(
        require_uniform_control_configuration=False,
    )

    with pytest.raises(
        ValueError,
        match="incompatible controlled configuration.*argon2_parameters",
    ):
        analyze_workload_comparisons(
            _analysis_dataset(
                tuple(records),
                configuration_requirements=requirements,
            )
        )


def test_workload_comparison_models_are_deterministic_and_immutable() -> None:
    dataset = _analysis_dataset(_workload_comparison_records())

    first = analyze_workload_comparisons(dataset)
    second = analyze_workload_comparisons(dataset)

    assert first == second
    with pytest.raises(FrozenInstanceError):
        first.concurrent_comparisons[0].worker_count = 99  # type: ignore[misc]
    with pytest.raises(AttributeError):
        first.concurrent_comparisons.append(  # type: ignore[attr-defined]
            first.concurrent_comparisons[0]
        )


def test_sustained_memory_analysis_calculates_trends_and_rolling_windows() -> None:
    hashing_baselines = tuple(
        Decimal(99 + batch_number)
        for batch_number in range(1, 101)
    )
    verification_baselines = tuple(
        Decimal(201 - batch_number)
        for batch_number in range(1, 101)
    )
    dataset = _analysis_dataset(
        _sustained_memory_records(
            hashing_baselines=hashing_baselines,
            hashing_finals=tuple(value + 20 for value in hashing_baselines),
            verification_baselines=verification_baselines,
            verification_finals=tuple(
                value + 20 for value in verification_baselines
            ),
            hashing_increments=(Decimal("20"),) * 100,
            verification_increments=(Decimal("20"),) * 100,
        )
    )

    analysis = analyze_sustained_memory(dataset)
    hashing_baseline = next(
        item
        for item in analysis.hashing.memory_drift_statistics
        if item.measurement_name == "Baseline RSS"
    )
    verification_baseline = next(
        item
        for item in analysis.verification.memory_drift_statistics
        if item.measurement_name == "Baseline RSS"
    )
    residual = next(
        item
        for item in analysis.hashing.memory_drift_statistics
        if item.measurement_name == "Residual RSS"
    )
    rolling = next(
        item
        for item in analysis.hashing.rolling_statistics
        if item.measurement_name == "Baseline RSS"
    )
    early_late = next(
        item
        for item in analysis.hashing.early_late_comparisons
        if item.measurement_name == "Baseline RSS"
    )

    assert analysis.calculation_precision == 34
    assert analysis.hashing.batch_count == 100
    assert len(analysis.hashing.observations) == 400
    assert hashing_baseline.observation_count == 100
    assert hashing_baseline.first_value == Decimal("100")
    assert hashing_baseline.last_value == Decimal("199")
    assert hashing_baseline.signed_net_change == Decimal("99")
    assert hashing_baseline.relative_net_change_percentage == Decimal("99")
    assert hashing_baseline.minimum == Decimal("100")
    assert hashing_baseline.maximum == Decimal("199")
    assert hashing_baseline.value_range == Decimal("99")
    assert hashing_baseline.mean == Decimal("149.5")
    assert hashing_baseline.median == Decimal("149.5")
    _assert_decimal_close(
        hashing_baseline.population_standard_deviation,
        Decimal("833.25").sqrt(),
    )
    assert hashing_baseline.regression_slope_per_batch == Decimal("1")
    assert hashing_baseline.regression_intercept == Decimal("99")
    assert hashing_baseline.root_mean_squared_error == 0
    assert hashing_baseline.r_squared == 1
    assert verification_baseline.signed_net_change == Decimal("-99")
    assert verification_baseline.relative_net_change_percentage == (
        Decimal("-49.5")
    )
    assert verification_baseline.regression_slope_per_batch == Decimal("-1")
    assert verification_baseline.regression_intercept == Decimal("201")
    assert residual.mean == Decimal("20")
    assert residual.r_squared is None
    assert residual.r_squared_status == "undefined_zero_dependent_variance"
    assert rolling.availability_status == "available"
    assert rolling.observation_count == 100
    assert len(rolling.windows) == 91
    assert rolling.windows[0].start_batch_number == 1
    assert rolling.windows[0].end_batch_number == 10
    assert rolling.windows[0].mean == Decimal("104.5")
    assert rolling.windows[-1].start_batch_number == 91
    assert rolling.windows[-1].end_batch_number == 100
    assert rolling.windows[-1].mean == Decimal("194.5")
    assert early_late.first_window_mean == Decimal("104.5")
    assert early_late.last_window_mean == Decimal("194.5")
    assert early_late.signed_difference == Decimal("90")
    assert early_late.relative_difference_percentage is not None
    _assert_decimal_close(
        early_late.relative_difference_percentage,
        Decimal("90") / Decimal("104.5") * Decimal(100),
    )


def test_sustained_memory_analysis_preserves_constant_sequences_and_undefined_r_squared() -> None:
    analysis = analyze_sustained_memory(
        _analysis_dataset(_sustained_memory_records())
    )

    for statistic in analysis.hashing.memory_drift_statistics:
        assert statistic.observation_count == 100
        assert statistic.signed_net_change == 0
        assert statistic.regression_slope_per_batch == 0
        assert statistic.sum_squared_errors == 0
        assert statistic.root_mean_squared_error == 0
        assert statistic.r_squared is None
        assert statistic.r_squared_status == (
            "undefined_zero_dependent_variance"
        )
    residual = next(
        item
        for item in analysis.hashing.memory_drift_statistics
        if item.measurement_name == "Residual RSS"
    )
    assert residual.first_value == 0
    assert residual.relative_net_change_percentage is None
    assert all(
        item.availability_status == "available"
        and len(item.windows) == 91
        for item in analysis.hashing.rolling_statistics
    )
    assert analysis.hashing.recovery_analysis.mean_recovery_percentage == 100


def test_sustained_rolling_windows_reject_invalid_sizes_and_explain_large_windows() -> None:
    dataset = _analysis_dataset(_sustained_memory_records())
    for invalid_size in (0, -1, True, 10.0):
        with pytest.raises(ValueError, match="positive integer"):
            analyze_sustained_memory(
                dataset,
                rolling_window_size=invalid_size,  # type: ignore[arg-type]
            )

    analysis = analyze_sustained_memory(
        dataset,
        rolling_window_size=101,
    )
    assert all(
        item.availability_status
        == "unavailable_window_exceeds_observations"
        and item.windows == ()
        and "exceeds" in (item.explanation or "")
        for item in analysis.hashing.rolling_statistics
    )
    assert all(
        item.first_window_mean is None
        and item.last_window_mean is None
        and item.availability_status
        == "unavailable_window_exceeds_observations"
        for item in analysis.hashing.early_late_comparisons
    )


def test_sustained_memory_recovery_preserves_over_100_and_zero_denominators() -> None:
    increments = (Decimal("0"),) + (Decimal("10"),) * 99
    analysis = analyze_sustained_memory(
        _analysis_dataset(
            _sustained_memory_records(
                hashing_finals=(Decimal("80"),) * 100,
                hashing_increments=increments,
            )
        )
    )
    recovery = analysis.hashing.recovery_analysis

    assert recovery.observation_count == 100
    assert recovery.recovery_percentages[0] is None
    assert recovery.undefined_batch_numbers == (1,)
    assert recovery.recovery_percentages[1] == 300
    assert recovery.minimum_recovery_percentage == 300
    assert recovery.maximum_recovery_percentage == 300
    assert recovery.mean_recovery_percentage == 300
    assert len(recovery.above_100_batch_numbers) == 99
    assert recovery.above_100_batch_numbers[0] == 2
    assert recovery.above_100_batch_numbers[-1] == 100


def test_detect_mad_anomalies_calculates_signed_scores_and_flags_extremes() -> None:
    positive = detect_mad_anomalies(
        (
            Decimal("1"),
            Decimal("2"),
            Decimal("2"),
            Decimal("4"),
            Decimal("100"),
        )
    )
    negative = detect_mad_anomalies(
        (
            Decimal("-100"),
            Decimal("1"),
            Decimal("2"),
            Decimal("2"),
            Decimal("4"),
        )
    )

    assert positive.median == 2
    assert positive.median_absolute_deviation == 1
    assert positive.scoring_status == "available"
    assert positive.flagged_observation_count == 1
    assert positive.flagged_observations[0].observation_index == 5
    assert positive.flagged_observations[0].observed_value == 100
    assert positive.flagged_observations[0].modified_z_score == Decimal(
        "66.09999550"
    )
    assert negative.flagged_observation_count == 1
    assert negative.flagged_observations[0].observation_index == 1
    assert negative.flagged_observations[0].modified_z_score is not None
    assert negative.flagged_observations[0].modified_z_score < 0
    assert len(positive.observations) == 5


def test_detect_mad_anomalies_uses_strict_threshold_boundary() -> None:
    values = tuple(Decimal(value) for value in ("0", "1", "2", "3", "4"))
    boundary = detect_mad_anomalies(
        values,
        threshold=Decimal("1.34897950"),
    )
    below_boundary = detect_mad_anomalies(
        values,
        threshold=Decimal("1.34897949"),
    )

    assert boundary.median == Decimal("2")
    assert boundary.median_absolute_deviation == Decimal("1")
    assert boundary.flagged_observation_count == 0
    assert below_boundary.flagged_observation_count == 2


def test_detect_mad_anomalies_reports_zero_mad_deviations_without_flagging() -> None:
    result = detect_mad_anomalies(
        (
            Decimal("1"),
            Decimal("1"),
            Decimal("1"),
            Decimal("100"),
        )
    )

    assert result.scoring_status == "unavailable_zero_mad"
    assert result.median == Decimal("1")
    assert result.median_absolute_deviation == 0
    assert result.flagged_observations == ()
    assert len(result.deviation_observations) == 1
    assert result.deviation_observations[0].classification == (
        "deviation_mad_unavailable"
    )
    assert result.deviation_observations[0].observed_value == 100
    assert all(item.modified_z_score is None for item in result.observations)


@pytest.mark.parametrize(
    ("observations", "threshold", "error"),
    (
        ((), Decimal("3.5"), ValueError),
        ((Decimal("NaN"),), Decimal("3.5"), ValueError),
        ((Decimal("Infinity"),), Decimal("3.5"), ValueError),
        ((Decimal("1"),), Decimal("0"), ValueError),
        ((Decimal("1"),), Decimal("-1"), ValueError),
        ((Decimal("1"),), Decimal("Infinity"), ValueError),
        ((1,), Decimal("3.5"), ValueError),
    ),
)
def test_detect_mad_anomalies_rejects_empty_nonfinite_and_invalid_inputs(
    observations: tuple[object, ...],
    threshold: Decimal,
    error: type[Exception],
) -> None:
    with pytest.raises(error):
        detect_mad_anomalies(
            observations,  # type: ignore[arg-type]
            threshold=threshold,
        )


def test_sustained_anomaly_screening_keeps_workloads_and_batches_separate() -> None:
    hashing_baselines = tuple(
        Decimal("200")
        if batch_number == 15
        else Decimal(100 + batch_number % 5)
        for batch_number in range(1, 101)
    )
    verification_baselines = tuple(
        Decimal("150")
        if batch_number == 61
        else Decimal(100 + batch_number % 5)
        for batch_number in range(1, 101)
    )
    analysis = analyze_sustained_memory(
        _analysis_dataset(
            _sustained_memory_records(
                hashing_baselines=hashing_baselines,
                hashing_finals=hashing_baselines,
                verification_baselines=verification_baselines,
                verification_finals=verification_baselines,
            )
        )
    )
    hashing_screen = next(
        item
        for item in analysis.hashing.anomaly_results
        if item.measurement_name == "Baseline RSS"
    )
    verification_screen = next(
        item
        for item in analysis.verification.anomaly_results
        if item.measurement_name == "Baseline RSS"
    )

    assert hashing_screen.experiment_identifier == "EXP-01"
    assert hashing_screen.workload == "hashing"
    assert hashing_screen.flagged_batch_numbers == (15,)
    assert hashing_screen.flagged_observations[0].observed_value == 200
    assert verification_screen.experiment_identifier == "EXP-02"
    assert verification_screen.workload == "verification"
    assert verification_screen.flagged_batch_numbers == (61,)
    assert verification_screen.flagged_observations[0].observed_value == 150
    assert len(hashing_screen.observations) == 100


def test_adjacent_memory_changes_report_largest_increase_and_decrease() -> None:
    baseline_values = tuple(
        Decimal("100")
        if batch_number < 50
        else (
            Decimal("150")
            if batch_number < 80
            else Decimal("80")
        )
        for batch_number in range(1, 101)
    )
    analysis = analyze_sustained_memory(
        _analysis_dataset(
            _sustained_memory_records(
                hashing_baselines=baseline_values,
                hashing_finals=baseline_values,
            )
        )
    )
    baseline_changes = next(
        item
        for item in analysis.hashing.adjacent_change_analyses
        if item.measurement_name == "Baseline RSS"
    )

    assert len(baseline_changes.changes) == 99
    assert baseline_changes.largest_increase is not None
    assert baseline_changes.largest_increase.start_batch_number == 49
    assert baseline_changes.largest_increase.end_batch_number == 50
    assert baseline_changes.largest_increase.signed_change == 50
    assert baseline_changes.largest_decrease is not None
    assert baseline_changes.largest_decrease.start_batch_number == 79
    assert baseline_changes.largest_decrease.end_batch_number == 80
    assert baseline_changes.largest_decrease.signed_change == -70


def test_sustained_analysis_preserves_reported_summary_separately() -> None:
    dataset = _analysis_dataset(_sustained_memory_records())
    experiment = dataset.experiments[0]
    summary = experiment.record.summary
    incremental_statistics = replace(
        summary.batch_rss_statistics.incremental_rss,
        mean=Decimal("999"),
    )
    batch_statistics = replace(
        summary.batch_rss_statistics,
        incremental_rss=incremental_statistics,
    )
    changed_summary = replace(
        summary,
        batch_rss_statistics=batch_statistics,
    )
    dataset = replace(
        dataset,
        experiments=(
            replace(
                experiment,
                record=replace(experiment.record, summary=changed_summary),
            ),
            dataset.experiments[1],
        ),
    )

    analysis = analyze_sustained_memory(dataset)
    recalculated = next(
        item
        for item in analysis.hashing.memory_drift_statistics
        if item.measurement_name == "Incremental RSS"
    )

    assert recalculated.mean == Decimal("64")
    assert (
        analysis.hashing.reported_experiment_summary
        .batch_rss_statistics.incremental_rss.mean
        == Decimal("999")
    )


def test_sustained_analysis_selects_only_sustained_hashing_and_verification() -> None:
    dataset = _analysis_dataset(
        (*_scaling_records(), *_sustained_memory_records())
    )

    analysis = analyze_sustained_memory(dataset)

    assert analysis.hashing.experiment_identifier == "EXP-09"
    assert analysis.hashing.workload == "hashing"
    assert analysis.verification.experiment_identifier == "EXP-10"
    assert analysis.verification.workload == "verification"
    assert analysis.hashing.batch_count == 100
    assert analysis.verification.batch_count == 100


def test_sustained_analysis_is_deterministic_and_models_are_immutable() -> None:
    dataset = _analysis_dataset(_sustained_memory_records())

    first = analyze_sustained_memory(dataset)
    second = analyze_sustained_memory(dataset)

    assert first == second
    with pytest.raises(FrozenInstanceError):
        first.hashing.memory_drift_statistics[0].mean = Decimal("999")  # type: ignore[misc]
    with pytest.raises(AttributeError):
        first.hashing.memory_drift_statistics.append(  # type: ignore[attr-defined]
            first.hashing.memory_drift_statistics[0]
        )


def test_mad_even_observation_median_and_deviations() -> None:
    result = detect_mad_anomalies(
        (
            Decimal("1"),
            Decimal("2"),
            Decimal("3"),
            Decimal("4"),
        )
    )
    assert result.median == Decimal("2.5")
    assert result.median_absolute_deviation == Decimal("1")
    assert tuple(
        item.observed_value
        for item in result.deviation_observations
    ) == ()


def test_mad_batch_numbers_require_one_positive_integer_per_observation() -> None:
    with pytest.raises(ValueError, match="one positive integer"):
        comparative_password_memory._detect_mad_anomalies(
            (Decimal("1"), Decimal("2")),
            threshold=Decimal("3.5"),
            batch_numbers=(1,),
        )
    with pytest.raises(ValueError, match="one positive integer"):
        comparative_password_memory._detect_mad_anomalies(
            (Decimal("1"), Decimal("2")),
            threshold=Decimal("3.5"),
            batch_numbers=(1, 0),
        )


def test_sustained_analysis_rejects_missing_pair_and_ambiguous_matching() -> None:
    dataset = _analysis_dataset(_sustained_memory_records())
    records = tuple(
        experiment.record
        for experiment in dataset.experiments
    )
    hashing_only_records = tuple(
        record
        for record in records
        if record.config.run_kind == "sustained"
        and record.config.workload == "Password hashing"
    )
    hashing_only_dataset = ValidatedExperimentDataset(
        "hashing-only",
        tuple(
            ValidatedExperiment(f"S-{index}", record)
            for index, record in enumerate(hashing_only_records)
        ),
    )
    with pytest.raises(ValueError, match="exactly the FM-09/FM-10"):
        analyze_sustained_memory(hashing_only_dataset)

    base = _analysis_dataset(_sustained_memory_records())
    hashing = next(
        experiment
        for experiment in base.experiments
        if experiment.record.config.run_kind == "sustained"
        and experiment.record.config.workload == "Password hashing"
    )
    ambiguous_dataset = ValidatedExperimentDataset(
        base.dataset_identifier,
        (
            *base.experiments,
            ValidatedExperiment("EXTRA-HASH", hashing.record),
        ),
    )
    with pytest.raises(ValueError, match="exactly the FM-09/FM-10"):
        analyze_sustained_memory(ambiguous_dataset)


def test_sustained_recovery_negative_and_decreasing_memory_is_preserved() -> None:
    dataset = _analysis_dataset(
        _sustained_memory_records(
            hashing_baselines=tuple(
                Decimal("200") - Decimal(index)
                for index in range(100)
            ),
            hashing_finals=tuple(
                Decimal("190") - Decimal(index)
                for index in range(100)
            ),
        )
    )
    analysis = analyze_sustained_memory(dataset)
    baseline = next(
        item
        for item in analysis.hashing.memory_drift_statistics
        if item.measurement_name == "Baseline RSS"
    )
    assert baseline.signed_net_change == Decimal("-99")
    assert baseline.relative_net_change_percentage == Decimal("-49.500")


def _full_synthetic_comparative_dataset(
    *,
    hashing_baselines: tuple[Decimal, ...] | None = None,
    hashing_finals: tuple[Decimal, ...] | None = None,
) -> ValidatedExperimentDataset:
    sustained_records = _sustained_memory_records(
        hashing_baselines=hashing_baselines,
        hashing_finals=hashing_finals,
    )
    return _analysis_dataset(
        (*_scaling_records(batch_counts=(20,) * 8), *sustained_records)
    )


def test_comparative_analysis_orchestrates_existing_apis_and_is_immutable() -> None:
    dataset = _full_synthetic_comparative_dataset()

    analysis = analyze_comparative_password_memory(
        dataset,
        planning_memory_per_worker_mib=Decimal("70"),
        rolling_window_size=10,
        anomaly_threshold=Decimal("3.5"),
    )

    assert isinstance(analysis, ComparativePasswordMemoryAnalysis)
    assert analysis.dataset == dataset
    assert analysis.memory_prediction_analysis == analyze_memory_predictions(
        dataset,
        planning_memory_per_worker_mib=Decimal("70"),
    )
    assert analysis.memory_scaling_analysis == analyze_memory_scaling(
        dataset,
        planning_memory_per_worker_mib=Decimal("70"),
    )
    assert analysis.workload_comparison_analysis == analyze_workload_comparisons(
        dataset
    )
    assert analysis.computational_scaling_analysis == (
        analyze_computational_scaling(dataset)
    )
    assert analysis.sustained_memory_analysis == analyze_sustained_memory(
        dataset,
        rolling_window_size=10,
        anomaly_threshold=Decimal("3.5"),
    )
    assert len(analysis.anomaly_screening) == 10
    assert analysis.analysis_configuration.planning_memory_per_worker_mib == 70
    assert analysis.analysis_configuration.calculation_precision == 34
    with pytest.raises(FrozenInstanceError):
        analysis.dataset = dataset  # type: ignore[misc]
    with pytest.raises(AttributeError):
        analysis.anomaly_screening.append(  # type: ignore[attr-defined]
            analysis.anomaly_screening[0]
        )


def test_comparative_report_contains_all_sections_and_is_deterministic(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )

    def reject_write(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError(
            "report formatting must not write files; "
            f"received {len(args)} positional and {len(kwargs)} keyword arguments"
        )

    monkeypatch.setattr(Path, "write_text", reject_write)
    report = format_comparative_report(analysis)
    repeated = format_comparative_report(analysis)

    assert report == repeated
    assert len(report.splitlines()) > 100
    assert "Completed batches: 360" in report
    assert "Completed operations: 1400" in report
    assert "Hashing operations: 700" in report
    assert "Verification operations: 700" in report
    assert "Memory samples: 720" in report
    for section_number, section_title in (
        (1, "EXECUTIVE SUMMARY"),
        (2, "EXPERIMENTAL CONFIGURATION"),
        (3, "DATASET INVENTORY AND PROVENANCE"),
        (4, "MEMORY PREDICTION STATISTICS"),
        (5, "REGRESSION AND MEMORY SCALING"),
        (6, "HASHING VERSUS VERIFICATION"),
        (7, "COMPUTATIONAL SCALING"),
        (8, "SUSTAINED MEMORY DRIFT"),
        (9, "ANOMALY SCREENING"),
        (10, "EVIDENCE LIMITATIONS"),
        (11, "ENGINEERING OBSERVATIONS"),
    ):
        assert f"{section_number}. {section_title}" in report
    assert "Evaluation cohort: concurrent_experiment" in report
    assert "Evaluation cohort: concurrent_batch" in report
    assert "Evaluation cohort: sustained_experiment" in report
    assert "Evaluation cohort: sustained_batch" in report
    assert "Hashing empirical coefficient" in report
    assert "Through origin" in report
    assert "P95 batch duration" in report
    assert "Memory ops/s/GiB" in report
    assert "Rolling-window observations" in report
    assert "MAD-zero deviations" in report
    assert "FM-03" not in report
    assert tuple(tmp_path.iterdir()) == ()


def test_comparative_report_can_omit_anomaly_details_without_losing_summary() -> None:
    baseline_values = tuple(
        Decimal("100") + Decimal(index)
        for index in range(100)
    )
    baseline_values = (*baseline_values[:49], Decimal("500"), *baseline_values[50:])
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset(
            hashing_baselines=baseline_values,
            hashing_finals=baseline_values,
        )
    )

    detailed = format_comparative_report(analysis)
    summary_only = format_comparative_report(
        analysis,
        include_anomaly_details=False,
    )

    assert "Flagged observations (batch, value, modified Z-score)" in detailed
    assert "Deviations for which zero MAD prevents scoring" in detailed
    assert "Anomaly details: omitted by request." in summary_only
    assert "Flagged observations (batch, value, modified Z-score)" not in summary_only
    assert "50 | 500.000" not in summary_only
    flagged_baseline = next(
        result
        for result in analysis.anomaly_screening
        if result.experiment_identifier == "EXP-09"
        and result.measurement_name == "Baseline RSS"
    )
    assert flagged_baseline.flagged_observation_count > 0
    flagged_detail = next(
        item
        for item in flagged_baseline.flagged_observations
        if item.batch_number == 50
    )
    assert flagged_detail.modified_z_score is not None
    assert str(flagged_detail.batch_number) in detailed


def test_comparative_report_preserves_zero_mad_deviations_and_undefined_values() -> None:
    final_values = [Decimal("100")] * 100
    final_values[49] = Decimal("101")
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset(
            hashing_finals=tuple(final_values)
        )
    )

    residual_result = next(
        result
        for result in analysis.anomaly_screening
        if result.experiment_identifier == "EXP-09"
        and result.measurement_name == "Residual RSS"
    )
    report = format_comparative_report(analysis)

    assert residual_result.scoring_status == "unavailable_zero_mad"
    assert residual_result.flagged_observation_count == 0
    assert len(residual_result.deviation_observations) == 1
    assert "unavailable_zero_mad" in report
    assert "n/a (not reported for through-origin fit)" in report
    assert any(
        "EXP-09" in line
        and "Residual RSS" in line
        and "50" in line
        and "1.000" in line
        and "deviation_mad_unavailable" in line
        for line in report.splitlines()
    )


def test_comparative_report_normalizes_rounded_negative_zero() -> None:
    from benchmarks.comparative_password_memory import (
        _format_comparative_number,
    )

    assert _format_comparative_number(
        Decimal("-0.0001"),
        precision=2,
    ) == "0.00"


@pytest.mark.parametrize(
    ("value", "precision", "expected"),
    [
        (None, 3, "n/a"),
        (12, 3, "12"),
        (Decimal("12.3456"), 2, "12.35"),
        (Decimal("-12.3456"), 2, "-12.35"),
        (Decimal("-0.0001"), 2, "0.00"),
        (Decimal("0.0001"), 2, "0.00"),
    ],
)
def test_comparative_number_formatting_boundaries(
    value,
    precision: int,
    expected: str,
) -> None:
    assert comparative_password_memory._format_comparative_number(
        value,
        precision=precision,
    ) == expected


@pytest.mark.parametrize(
    "value",
    [64.0, "64", object()],
)
def test_comparative_number_formatting_rejects_unsupported_types(value) -> None:
    with pytest.raises(
        TypeError,
        match="report values",
    ):
        comparative_password_memory._format_comparative_number(value)


def test_comparative_table_formatting_validates_structure() -> None:
    assert comparative_password_memory._format_comparative_table(
        ["Name", "Value"],
        [],
    )[-1] == "(none)"

    with pytest.raises(ValueError, match="at least one column"):
        comparative_password_memory._format_comparative_table([], [])
    with pytest.raises(ValueError, match="row width"):
        comparative_password_memory._format_comparative_table(
            ["Name", "Value"],
            [("only-name",)],
        )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, "unavailable"),
        (True, "yes"),
        (False, "no"),
    ],
)
def test_format_optional_bool(value, expected: str) -> None:
    assert comparative_password_memory._format_optional_bool(value) == expected


def test_comparative_report_rejects_invalid_arguments() -> None:
    with pytest.raises(TypeError, match="analysis must be"):
        format_comparative_report(object())  # type: ignore[arg-type]
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    with pytest.raises(TypeError, match="include_anomaly_details"):
        format_comparative_report(
            analysis,
            include_anomaly_details=1,  # type: ignore[arg-type]
        )


def test_comparative_report_handles_empty_optional_collections() -> None:
    dataset = replace(
        _full_synthetic_comparative_dataset(),
        evidence_notes=(),
        warnings=(),
    )
    analysis = analyze_comparative_password_memory(dataset)
    report = format_comparative_report(analysis)

    assert "Evidence notes:" in report
    assert "  - None supplied." in report
    assert "Dataset validation warnings:" not in report


def test_comparative_report_handles_unavailable_available_memory_range() -> None:
    dataset = _full_synthetic_comparative_dataset()
    experiments = tuple(
        replace(
            experiment,
            record=replace(
                experiment.record,
                environment=replace(
                    experiment.record.environment,
                    available_host_memory_before_execution_mib=None,
                ),
            ),
        )
        for experiment in dataset.experiments
    )
    dataset = replace(dataset, experiments=experiments)
    analysis = analyze_comparative_password_memory(dataset)
    report = format_comparative_report(analysis)

    assert "variation unavailable" in report
    assert "range " not in report


def test_comparative_report_skips_empty_prediction_evaluation_cohorts() -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    prediction = replace(
        analysis.memory_prediction_analysis,
        evaluations=(),
    )
    analysis = replace(
        analysis,
        memory_prediction_analysis=prediction,
    )
    report = format_comparative_report(analysis)

    assert "Evaluation cohort:" not in report


def _write_formal_cli_reports(results_dir: Path) -> None:
    results_dir.mkdir()
    for scenario in FORMAL_PASSWORD_MEMORY_DATASET_SPEC.expected_scenarios:
        filename = (
            f"memory-{scenario.run_kind}-{scenario.workload}-"
            f"w{scenario.expected_worker_count:02d}-"
            f"b{scenario.expected_batch_count}.txt"
        )
        workers = scenario.expected_worker_count
        batch_count = scenario.expected_batch_count
        coefficient = Decimal(
            "64" if scenario.workload == "hashing" else "66"
        )
        duration = Decimal("100") + Decimal(workers * 10)
        if scenario.workload == "verification":
            duration += Decimal("5")
        report, _ = _synthetic_report(
            source_name=filename,
            workload=scenario.workload,
            workers=workers,
            expected_memory_per_worker_mib=Decimal("64"),
            estimated_memory_per_worker_mib=Decimal("65"),
            baselines=(Decimal("100"),) * batch_count,
            finals=(Decimal("100"),) * batch_count,
            increments=(coefficient * workers,) * batch_count,
            durations=(duration,) * batch_count,
            duration_p95_ms=duration,
            duration_p99_ms=duration,
        )
        (results_dir / filename).write_text(report, encoding="utf-8")


def _assert_no_json_floats(value: object) -> None:
    if type(value) is float:
        raise AssertionError(f"JSON numeric measurements must not be floats: {value}")
    if isinstance(value, dict):
        for nested_value in value.values():
            _assert_no_json_floats(nested_value)
    elif isinstance(value, list):
        for nested_value in value:
            _assert_no_json_floats(nested_value)


def test_json_serialization_preserves_schema_types_and_determinism(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )

    def reject_file_access(*args: object, **kwargs: object) -> None:
        del args, kwargs
        raise AssertionError(
            "JSON formatting must not access the filesystem; "
            f"received {len(args)} positional and {len(kwargs)} keyword arguments"
        )

    monkeypatch.setattr(Path, "open", reject_file_access)
    monkeypatch.setattr(Path, "read_text", reject_file_access)
    monkeypatch.setattr(Path, "write_text", reject_file_access)
    payload = comparative_analysis_to_dict(analysis)
    serialized = format_comparative_json(analysis)
    repeated = format_comparative_json(analysis)
    decoded = json.loads(serialized)

    assert serialized == repeated
    assert decoded == payload
    assert set(decoded) == {
        "analysis_configuration",
        "anomaly_screening",
        "computational_scaling",
        "dataset_inventory",
        "engineering_observations",
        "environment_metadata",
        "evidence_limitations",
        "experiment_provenance",
        "experimental_configuration",
        "memory_prediction_analysis",
        "regression_and_memory_scaling",
        "report_type",
        "schema_version",
        "sustained_memory_analysis",
        "workload_comparisons",
    }
    assert decoded["schema_version"] == COMPARATIVE_REPORT_SCHEMA_VERSION
    assert decoded["report_type"] == "comparative_password_memory"
    assert decoded["dataset_inventory"]["completed_batch_count"] == 360
    assert decoded["dataset_inventory"]["completed_operation_count"] == 1400
    assert decoded["dataset_inventory"]["memory_sample_count"] == 720
    assert isinstance(
        decoded["dataset_inventory"]["experiment_count"],
        int,
    )
    assert isinstance(
        decoded["analysis_configuration"]["rolling_window_size"],
        int,
    )
    assert isinstance(
        decoded["experiment_provenance"][0][
            "measurement_values_are_rounded_report_values"
        ],
        bool,
    )
    assert decoded["experiment_provenance"][0]["source_filename"].startswith(
        "memory-"
    )
    assert decoded["environment_metadata"]["by_experiment"][0][
        "experiment_start_utc"
    ].endswith("Z")
    assert (
        decoded["experimental_configuration"][
            "theoretical_memory_coefficient_mib_per_worker"
        ]
        == str(
            analysis.memory_prediction_analysis
            .theoretical_model.coefficient_mib_per_worker
        )
    )
    assert (
        decoded["regression_and_memory_scaling"]["hashing"]["through_origin"][
            "r_squared"
        ]
        is None
    )
    assert isinstance(
        decoded["regression_and_memory_scaling"]["hashing"][
            "ordinary_least_squares"
        ]["r_squared"],
        str,
    )
    assert len(decoded["memory_prediction_analysis"]["evaluations"]) == 12
    assert len(
        decoded["regression_and_memory_scaling"]["combined"][
            "model_comparisons"
        ]
    ) == 5
    assert len(
        decoded["workload_comparisons"]["concurrent_comparisons"]
    ) == 4
    assert len(decoded["computational_scaling"]["hashing"]["points"]) == 4
    assert decoded["sustained_memory_analysis"]["rolling_window_size"] == 10
    assert decoded["anomaly_screening"][0]["details"]["included"] is True
    assert str(Path.cwd()) not in serialized
    _assert_no_json_floats(decoded)


def test_json_serialization_can_omit_anomaly_details_and_keeps_counts() -> None:
    baseline_values = tuple(
        Decimal("100") + Decimal(index)
        for index in range(100)
    )
    baseline_values = (*baseline_values[:49], Decimal("500"), *baseline_values[50:])
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset(
            hashing_baselines=baseline_values,
            hashing_finals=baseline_values,
        )
    )

    payload = comparative_analysis_to_dict(
        analysis,
        include_anomaly_details=False,
    )
    flagged_result = next(
        result
        for result in payload["anomaly_screening"]
        if result["experiment_identifier"] == "EXP-09"
        and result["measurement_name"] == "Baseline RSS"
    )
    details = flagged_result["details"]

    assert flagged_result["flagged_observation_count"] > 0
    assert details["included"] is False
    assert details["omission_reason"] == "omitted by request"
    assert details["observations"] is None
    assert details["flagged_observations"] is None
    assert details["zero_mad_deviations"] is None
    assert comparative_analysis_to_dict(analysis)["anomaly_screening"][
        payload["anomaly_screening"].index(flagged_result)
    ]["details"]["included"] is True


def test_json_serialization_includes_zero_mad_deviations() -> None:
    final_values = [Decimal("100")] * 100
    final_values[49] = Decimal("101")
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset(
            hashing_finals=tuple(final_values)
        )
    )

    payload = comparative_analysis_to_dict(analysis)
    zero_mad_result = next(
        result
        for result in payload["anomaly_screening"]
        if result["experiment_identifier"] == "EXP-09"
        and result["measurement_name"] == "Residual RSS"
    )

    assert zero_mad_result["scoring_status"] == "unavailable_zero_mad"
    assert zero_mad_result["flagged_observation_count"] == 0
    assert zero_mad_result["zero_mad_deviation_count"] == 1
    assert len(zero_mad_result["details"]["zero_mad_deviations"]) == 1
    assert (
        zero_mad_result["details"]["zero_mad_deviations"][0]["observed_value"]
        == "1.00"
    )


def test_json_serialization_rejects_invalid_arguments() -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )

    with pytest.raises(TypeError, match="analysis must be"):
        comparative_analysis_to_dict(object())  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="include_anomaly_details"):
        comparative_analysis_to_dict(
            analysis,
            include_anomaly_details=1,  # type: ignore[arg-type]
        )
    with pytest.raises(ValueError, match="indent must be"):
        format_comparative_json(analysis, indent=-1)
    with pytest.raises(ValueError, match="indent must be"):
        format_comparative_json(analysis, indent=True)


def test_json_serialization_rejects_nonfinite_decimal_values() -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    invalid_configuration = replace(
        analysis.analysis_configuration,
        anomaly_threshold=Decimal("NaN"),
    )
    invalid_analysis = replace(
        analysis,
        analysis_configuration=invalid_configuration,
    )

    with pytest.raises(ValueError, match="finite Decimal"):
        comparative_analysis_to_dict(invalid_analysis)
    with pytest.raises(ValueError, match="finite Decimal"):
        format_comparative_json(invalid_analysis)


def test_argument_parser_exposes_defaults_and_all_options() -> None:
    parser = build_argument_parser()
    defaults = parser.parse_args([])
    help_text = parser.format_help()

    assert defaults.format == "text"
    assert defaults.results_dir == (
        comparative_password_memory.DEFAULT_COMPARATIVE_RESULTS_DIRECTORY
    )
    assert defaults.output is None
    assert defaults.planning_memory_per_worker_mib is None
    assert defaults.rolling_window_size == 10
    assert defaults.anomaly_threshold == Decimal("3.5")
    assert defaults.no_anomaly_details is False
    for option in (
        "--format",
        "--results-dir",
        "--output",
        "--planning-memory-per-worker-mib",
        "--rolling-window-size",
        "--anomaly-threshold",
        "--no-anomaly-details",
    ):
        assert option in help_text


def test_cli_default_text_and_custom_json_options(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    (results_dir / "unrelated-report.txt").write_text(
        "not a benchmark report",
        encoding="utf-8",
    )

    result = main(["--results-dir", str(results_dir)])
    text_capture = capsys.readouterr()

    assert result == 0
    assert "EXECUTIVE SUMMARY" in text_capture.out
    assert "Completed batches: 360" in text_capture.out
    assert text_capture.err == ""

    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--planning-memory-per-worker-mib",
            "70",
            "--rolling-window-size",
            "5",
            "--anomaly-threshold",
            "4.25",
            "--no-anomaly-details",
        ]
    )
    json_capture = capsys.readouterr()
    document = json.loads(json_capture.out)

    assert result == 0
    assert document["schema_version"] == COMPARATIVE_REPORT_SCHEMA_VERSION
    assert document["analysis_configuration"]["planning_memory_per_worker_mib"] == "70"
    assert document["analysis_configuration"]["rolling_window_size"] == 5
    assert document["analysis_configuration"]["anomaly_threshold"] == "4.25"
    assert all(
        not result["details"]["included"]
        for result in document["anomaly_screening"]
    )
    assert json_capture.err == ""


def test_cli_writes_json_exclusively_without_creating_parent_directories(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    output = tmp_path / "analysis.json"
    arguments = [
        "--format",
        "json",
        "--results-dir",
        str(results_dir),
        "--output",
        str(output),
    ]

    result = main(arguments)
    first_capture = capsys.readouterr()

    assert result == 0
    assert first_capture.out == ""
    assert first_capture.err == ""
    assert json.loads(output.read_text(encoding="utf-8"))["report_type"] == (
        "comparative_password_memory"
    )

    original = output.read_bytes()
    result = main(arguments)
    second_capture = capsys.readouterr()
    assert result == 1
    assert second_capture.out == ""
    assert "already exists" in second_capture.err
    assert output.read_bytes() == original

    absent_parent_output = tmp_path / "absent" / "analysis.json"
    result = main(
        [
            "--results-dir",
            str(results_dir),
            "--output",
            str(absent_parent_output),
        ]
    )
    third_capture = capsys.readouterr()
    assert result == 2
    assert "parent directory does not exist" in third_capture.err
    assert not absent_parent_output.parent.exists()


def test_cli_removes_partial_output_after_short_write(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    output = tmp_path / "partial.json"
    original_open = Path.open

    class ShortWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> ShortWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            return self._file.write(value[:4])

        def flush(self) -> None:
            self._file.flush()

    def short_open(
        path: Path,
        *args: object,
        **kwargs: object,
    ) -> object:
        if path == output and args and args[0] == "x":
            return ShortWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", short_open)
    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--output",
            str(output),
        ]
    )
    captured = capsys.readouterr()

    assert result == 1
    assert "short write" in captured.err
    assert captured.out == ""
    assert not output.exists()


@pytest.mark.parametrize(
    ("arguments", "expected_code", "message"),
    (
        (["--format", "yaml"], 2, "invalid choice"),
        (["--rolling-window-size", "0"], 2, "positive integer"),
        (["--anomaly-threshold", "NaN"], 2, "finite positive decimal"),
        (["--planning-memory-per-worker-mib", "Infinity"], 2, "finite positive decimal"),
        (["--results-dir", "missing-results"], 2, "existing directory"),
    ),
)
def test_cli_reports_argument_and_path_errors(
    arguments: list[str],
    expected_code: int,
    message: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = main(arguments)
    captured = capsys.readouterr()

    assert result == expected_code
    assert message in captured.err
    assert captured.out == ""


def test_cli_reports_missing_and_invalid_formal_reports(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    empty_results = tmp_path / "empty"
    empty_results.mkdir()
    result = main(["--results-dir", str(empty_results)])
    missing_capture = capsys.readouterr()
    assert result == 1
    assert "could not read UTF-8" in missing_capture.err
    assert missing_capture.out == ""

    invalid_results = tmp_path / "invalid"
    invalid_results.mkdir()
    first_scenario = FORMAL_PASSWORD_MEMORY_DATASET_SPEC.expected_scenarios[0]
    first_filename = (
        f"memory-{first_scenario.run_kind}-{first_scenario.workload}-"
        f"w{first_scenario.expected_worker_count:02d}-"
        f"b{first_scenario.expected_batch_count}.txt"
    )
    (invalid_results / first_filename).write_text("invalid", encoding="utf-8")
    result = main(["--results-dir", str(invalid_results)])
    invalid_capture = capsys.readouterr()
    assert result == 1
    assert "unsupported report title or format" in invalid_capture.err
    assert invalid_capture.out == ""


def test_cli_returns_interrupted_status(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)

    def interrupt(*args: object, **kwargs: object) -> object:
        positional_count = len(args)
        keyword_count = len(kwargs)
        del args, kwargs
        raise KeyboardInterrupt(
            f"called with {positional_count} positional and "
            f"{keyword_count} keyword arguments"
        )

    monkeypatch.setattr(
        comparative_password_memory,
        "load_experiment_dataset",
        interrupt,
    )
    result = main(["--results-dir", str(results_dir)])
    captured = capsys.readouterr()

    assert result == 130
    assert captured.out == ""
    assert "Comparative analysis interrupted." in captured.err


@pytest.mark.parametrize(
    ("converter", "value"),
    [
        (comparative_password_memory._positive_decimal_argument, "abc"),
        (comparative_password_memory._positive_integer_argument, "abc"),
    ],
)
def test_positive_argument_converters_reject_malformed_text(converter, value: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        converter(value)


@pytest.mark.parametrize(
    ("converter", "value"),
    [
        (comparative_password_memory._positive_decimal_argument, "1.25"),
        (comparative_password_memory._positive_integer_argument, "5"),
    ],
)
def test_positive_argument_converters_accept_valid_text(converter, value: str) -> None:
    result = converter(value)
    assert isinstance(result, (Decimal, int))


def test_cli_path_validation_rejects_inaccessible_results_and_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = build_argument_parser()
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    original_iterdir = Path.iterdir

    def inaccessible_iterdir(path: Path):
        del path
        raise OSError("simulated inspection failure")

    monkeypatch.setattr(Path, "iterdir", inaccessible_iterdir)
    with pytest.raises(SystemExit) as results_error:
        comparative_password_memory._validate_cli_paths(
            parser,
            results_dir=results_dir,
            output=None,
        )
    assert results_error.value.code == 2

    monkeypatch.setattr(Path, "iterdir", original_iterdir)
    output = tmp_path / "output.json"

    def inaccessible_output_iterdir(path: Path):
        del path
        raise OSError("simulated output inspection failure")

    monkeypatch.setattr(Path, "iterdir", inaccessible_output_iterdir)
    with pytest.raises(SystemExit) as output_error:
        comparative_password_memory._validate_cli_paths(
            parser,
            results_dir=results_dir,
            output=output,
        )
    assert output_error.value.code == 2


def test_cli_path_validation_rejects_unwritable_output_parent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = build_argument_parser()
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    output = tmp_path / "analysis.json"

    def deny_access(*args: object, **kwargs: object) -> bool:
        del args, kwargs
        return False

    monkeypatch.setattr(comparative_password_memory.os, "access", deny_access)
    with pytest.raises(SystemExit) as error:
        comparative_password_memory._validate_cli_paths(
            parser,
            results_dir=results_dir,
            output=output,
        )
    assert error.value.code == 2


def test_persistence_success_and_cleanup_race(tmp_path: Path) -> None:
    output = tmp_path / "analysis.json"
    comparative_password_memory._persist_comparative_report(
        '{"status":"ok","é":"verified"}',
        output,
    )
    assert output.read_text(encoding="utf-8") == (
        '{"status":"ok","é":"verified"}\n'
    )


def test_persistence_cleanup_file_not_found_is_preserved(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "partial.json"
    original_open = Path.open

    class ShortWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> ShortWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            return self._file.write(value[:4])

        def flush(self) -> None:
            self._file.flush()

    def short_open(path: Path, *args: object, **kwargs: object) -> object:
        if path == output and args and args[0] == "x":
            return ShortWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", short_open)
    real_unlink = Path.unlink

    def race_unlink(path: Path, *args: object, **kwargs: object) -> None:
        if path == output:
            raise FileNotFoundError
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", race_unlink)

    with pytest.raises(OSError, match="short write"):
        comparative_password_memory._persist_comparative_report(
            '{"partial":"value"}',
            output,
        )


def test_module_entry_point_json_and_invalid_arguments(tmp_path: Path) -> None:
    repository_root = Path(__file__).resolve().parents[1]

    text_process = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.comparative_password_memory",
            "--format",
            "text",
        ],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert text_process.returncode == 0
    assert "EXECUTIVE SUMMARY" in text_process.stdout
    assert text_process.stderr == ""

    json_output = tmp_path / "analysis.json"
    process = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.comparative_password_memory",
            "--format",
            "json",
            "--output",
            str(json_output),
        ],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert process.returncode == 0
    assert process.stdout == ""
    assert process.stderr == ""
    document = json.loads(json_output.read_text(encoding="utf-8"))
    assert document["schema_version"] == "1.0.0"
    assert document["dataset_inventory"]["completed_operation_count"] == 1400

    invalid = subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmarks.comparative_password_memory",
            "--format",
            "yaml",
        ],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert invalid.returncode == 2
    assert invalid.stdout == ""
    assert "invalid choice" in invalid.stderr


def test_output_parent_iterdir_oserror_is_argument_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    parser = build_argument_parser()
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    output = tmp_path / "analysis.json"
    original_iterdir = Path.iterdir

    def inspect_output_parent(path: Path):
        if path == tmp_path:
            raise OSError("simulated parent inspection failure")
        return original_iterdir(path)

    monkeypatch.setattr(Path, "iterdir", inspect_output_parent)
    with pytest.raises(SystemExit) as error:
        comparative_password_memory._validate_cli_paths(
            parser,
            results_dir=results_dir,
            output=output,
        )
    assert error.value.code == 2


def test_persistence_unexpected_exception_is_preserved_and_cleaned(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "analysis.json"
    original_open = Path.open

    class UnexpectedFailureWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> UnexpectedFailureWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            del value
            raise RuntimeError("unexpected persistence implementation failure")

        def flush(self) -> None:
            self._file.flush()

    def unexpected_open(path: Path, *args: object, **kwargs: object) -> object:
        if path == output and args and args[0] == "x":
            return UnexpectedFailureWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", unexpected_open)

    with pytest.raises(
        RuntimeError,
        match="unexpected persistence implementation failure",
    ):
        comparative_password_memory._persist_comparative_report(
            '{"unexpected":true}',
            output,
        )
    assert not output.exists()


def test_module_entry_point_displays_help() -> None:
    repository_root = Path(__file__).resolve().parents[1]
    process = subprocess.run(
        [sys.executable, "-m", "benchmarks.comparative_password_memory", "--help"],
        cwd=repository_root,
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert process.returncode == 0
    assert "Analyze the ten formal password-memory experiment reports" in process.stdout
    assert "--format {text,json}" in process.stdout
    assert process.stderr == ""


def test_decimal_calculation_context_restores_surrounding_context() -> None:
    context = getcontext()
    original_precision = context.prec
    original_rounding = context.rounding
    context.prec = 7
    context.rounding = ROUND_DOWN
    try:
        with comparative_password_memory._decimal_calculation_context():
            assert getcontext().prec == 34
            assert getcontext().rounding == comparative_password_memory.ROUND_HALF_EVEN
            with pytest.raises(ZeroDivisionError):
                Decimal("1") / Decimal("0")
        assert getcontext().prec == 7
        assert getcontext().rounding == ROUND_DOWN
    finally:
        context.prec = original_precision
        context.rounding = original_rounding


@pytest.mark.parametrize(
    ("value", "status", "expected"),
    (
        (None, "undefined_zero_dependent_variance", "n/a (zero dependent-variable variance)"),
        (None, "not_reported_for_through_origin", "n/a (not reported for through-origin fit)"),
        (Decimal("0"), "defined", "0"),
        (Decimal("1"), "defined", "1"),
        (Decimal("0.123456789"), "defined", "0.123456789"),
        (Decimal("0.9999999968293676590478271567061803"), "defined", "0.9999999968293676590478271567061803"),
        (Decimal("-0.25"), "defined", "-0.25"),
        (Decimal("0.9999999999999999999999999999999999"), "defined", "0.9999999999999999999999999999999999"),
    ),
)
def test_r_squared_report_formatting_preserves_precision(
    value: Decimal | None,
    status: str,
    expected: str,
) -> None:
    assert comparative_password_memory._r_squared_report_value(
        value,
        status,
    ) == expected
    if value is not None:
        assert comparative_password_memory._json_decimal(value) == str(value)


def test_r_squared_formatter_rejects_nonfinite_value() -> None:
    with pytest.raises(ValueError, match="finite"):
        comparative_password_memory._r_squared_report_value(
            Decimal("NaN"),
            "defined",
        )


def test_formal_combined_r_squared_never_displays_as_perfect_fit() -> None:
    dataset = _full_synthetic_comparative_dataset()
    analysis = analyze_comparative_password_memory(dataset)
    result = analysis.memory_scaling_analysis.combined.ordinary_least_squares
    rendered = comparative_password_memory._r_squared_report_value(
        result.r_squared,
        result.r_squared_status,
    )
    assert rendered != "1"
    assert rendered == str(result.r_squared)
    assert comparative_password_memory._json_decimal(result.r_squared) == str(
        result.r_squared
    )


def test_cli_existing_output_directory_is_not_modified(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    output_directory = tmp_path / "existing-output"
    output_directory.mkdir()
    unrelated = output_directory / "keep.txt"
    unrelated.write_text("unchanged", encoding="utf-8")

    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--output",
            str(output_directory),
        ]
    )
    captured = capsys.readouterr()

    assert result == 2
    assert "must name a file" in captured.err
    assert captured.out == ""
    assert unrelated.read_text(encoding="utf-8") == "unchanged"
    assert tuple(output_directory.iterdir()) == (unrelated,)


def test_cli_parent_regular_file_is_rejected(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    parent_file = tmp_path / "not-a-directory"
    parent_file.write_text("unchanged", encoding="utf-8")
    output = parent_file / "analysis.json"

    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--output",
            str(output),
        ]
    )
    captured = capsys.readouterr()

    assert result == 2
    assert "parent is not a directory" in captured.err
    assert captured.out == ""
    assert parent_file.read_text(encoding="utf-8") == "unchanged"


@pytest.mark.parametrize(
    ("operation", "message"),
    (
        ("permission", "operational failure"),
        ("filesystem", "operational failure"),
    ),
)
def test_cli_persistence_filesystem_errors(
    operation: str,
    message: str,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)
    output = tmp_path / "analysis.json"

    def fail_persistence(_report: str, _path: Path) -> None:
        del _report, _path
        if operation == "permission":
            raise PermissionError("read-only filesystem")
        raise OSError("device write failure")

    monkeypatch.setattr(
        comparative_password_memory,
        "_persist_comparative_report",
        fail_persistence,
    )
    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--output",
            str(output),
        ]
    )
    captured = capsys.readouterr()

    assert result == 1
    assert message in captured.err.lower()
    assert captured.out == ""
    assert not output.exists()


def test_cli_persistence_keyboard_interrupt_returns_130(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    results_dir = tmp_path / "results"
    _write_formal_cli_reports(results_dir)

    def interrupt_persistence(_report: str, _path: Path) -> None:
        del _report, _path
        raise KeyboardInterrupt

    monkeypatch.setattr(
        comparative_password_memory,
        "_persist_comparative_report",
        interrupt_persistence,
    )
    result = main(
        [
            "--format",
            "json",
            "--results-dir",
            str(results_dir),
            "--output",
            str(tmp_path / "analysis.json"),
        ]
    )
    captured = capsys.readouterr()

    assert result == 130
    assert captured.out == ""
    assert "interrupted" in captured.err.lower()


def test_persistence_unicode_encoding_failure_cleans_partial_output(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "analysis.json"
    original_open = Path.open

    class EncodingFailureWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> EncodingFailureWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            raise UnicodeEncodeError("utf-8", value, 0, 1, "encoding failure")

        def flush(self) -> None:
            self._file.flush()

    def encoding_open(
        path: Path,
        *args: object,
        **kwargs: object,
    ) -> object:
        if path == output and args and args[0] == "x":
            return EncodingFailureWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", encoding_open)

    with pytest.raises(OSError, match="could not write report"):
        comparative_password_memory._persist_comparative_report(
            '{"value":"é"}',
            output,
        )
    assert not output.exists()


def test_persistence_identity_mismatch_preserves_replacement(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "analysis.json"
    original_open = Path.open

    class ShortWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> ShortWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            return self._file.write(value[:4])

        def flush(self) -> None:
            self._file.flush()

    def short_open(
        path: Path,
        *args: object,
        **kwargs: object,
    ) -> object:
        if path == output and args and args[0] == "x":
            return ShortWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", short_open)
    real_stat = Path.stat

    def mismatched_stat(
        path: Path,
        *args: object,
        **kwargs: object,
    ) -> object:
        if path == output:
            return SimpleNamespace(st_dev=2, st_ino=202)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", mismatched_stat)

    with pytest.raises(OSError, match="short write"):
        comparative_password_memory._persist_comparative_report(
            '{"replacement":"unchanged"}',
            output,
        )
    assert output.read_text(encoding="utf-8") == '{"re'


def test_persistence_cleanup_failure_preserves_primary_and_unrelated_file(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    output = tmp_path / "partial.json"
    unrelated = tmp_path / "keep.txt"
    unrelated.write_text("unchanged", encoding="utf-8")
    original_open = Path.open
    original_unlink = Path.unlink

    class ShortWriter:
        def __init__(self, path: Path, *args: object, **kwargs: object) -> None:
            self._file = original_open(path, *args, **kwargs)

        def __enter__(self) -> ShortWriter:
            return self

        def __exit__(self, *_args: object) -> None:
            del _args
            self._file.close()

        def fileno(self) -> int:
            return self._file.fileno()

        def write(self, value: str) -> int:
            return self._file.write(value[:4])

        def flush(self) -> None:
            self._file.flush()

    def short_open(
        path: Path,
        *args: object,
        **kwargs: object,
    ) -> object:
        if path == output and args and args[0] == "x":
            return ShortWriter(path, *args, **kwargs)
        return original_open(path, *args, **kwargs)

    def fail_unlink(_path: Path, *_args: object, **_kwargs: object) -> None:
        del _path, _args, _kwargs
        raise PermissionError("cleanup denied")

    monkeypatch.setattr(Path, "open", short_open)
    monkeypatch.setattr(Path, "unlink", fail_unlink)

    with pytest.raises(OSError) as raised:
        comparative_password_memory._persist_comparative_report(
            '{"partial":true}',
            output,
        )

    assert "short write" in str(raised.value.__cause__)
    assert "cleanup denied" in str(raised.value)
    assert unrelated.read_text(encoding="utf-8") == "unchanged"
    original_unlink(output)


def test_optional_metadata_integer_and_decimal_validation() -> None:
    text, source = _synthetic_report()
    lines = text.splitlines()
    metadata = next(
        index
        for index, line in enumerate(lines)
        if line.strip() == "CLI REPRODUCIBILITY METADATA"
    )
    section = comparative_password_memory._Section(
        "CLI REPRODUCIBILITY METADATA",
        tuple(lines[metadata + 1 :]),
    )

    with pytest.raises(LegacyReportParseError, match="integer"):
        comparative_password_memory._parse_optional_int(
            "one",
            source,
            section.name,
            "Logical CPU count",
            minimum=1,
        )
    with pytest.raises(LegacyReportParseError, match="positive"):
        comparative_password_memory._parse_optional_int(
            "-1",
            source,
            section.name,
            "Logical CPU count",
            minimum=1,
        )
    assert comparative_password_memory._parse_optional_int(
        "unavailable",
        source,
        section.name,
        "Logical CPU count",
        minimum=1,
    ) is None

    with pytest.raises(LegacyReportParseError, match="finite"):
        comparative_password_memory._parse_optional_decimal(
            "NaN",
            source,
            section.name,
            "Available host memory",
            unit="MiB",
        )
    assert comparative_password_memory._parse_optional_decimal(
        "not available",
        source,
        section.name,
        "Available host memory",
        unit="MiB",
    ) is None
    with pytest.raises(LegacyReportParseError, match="memory value must be nonnegative"):
        comparative_password_memory._parse_optional_memory(
            "-1.00 MiB",
            source,
            "Available host memory",
        )
    assert comparative_password_memory._parse_optional_memory(
        "N/A",
        source,
        "Available host memory",
    ) is None


def test_optional_timestamp_and_argon2_metadata_validation() -> None:
    text, source = _synthetic_report()

    with pytest.raises(LegacyReportParseError, match="UTC offset"):
        comparative_password_memory._parse_timestamp(
            "2026-01-01T10:00:00+02:00",
            source,
            "UTC experiment start",
        )
    with pytest.raises(LegacyReportParseError, match="ISO-8601"):
        comparative_password_memory._parse_timestamp(
            "not-a-timestamp",
            source,
            "UTC experiment start",
        )

    duplicated = _duplicate_field(text, "Argon2 time cost")
    with pytest.raises(LegacyReportParseError, match="Argon2 time cost"):
        _parse(duplicated, source)

    malformed_memory = _set_field_value(text, "Argon2 memory cost", "one")
    with pytest.raises(LegacyReportParseError, match="Argon2 memory cost"):
        _parse(malformed_memory, source)

    negative_memory = _set_field_value(text, "Argon2 memory cost", "-1")
    with pytest.raises(LegacyReportParseError, match="Argon2 memory cost"):
        _parse(negative_memory, source)


def test_batch_row_reconciliation_negative_duration_and_peak_residual() -> None:
    text, source = _synthetic_report()
    lines = text.splitlines()
    row_index = next(
        index
        for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[row_index].split("|")]
    cells[7] = "-1.00"
    negative_duration = "\n".join(
        (
            *lines[:row_index],
            " | ".join(cells),
            *lines[row_index + 1 :],
        )
    )
    with pytest.raises(LegacyReportParseError, match="Duration ms"):
        _parse(negative_duration, source)

    text, source = _synthetic_report()
    lines = text.splitlines()
    row_index = next(
        index
        for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[row_index].split("|")]
    cells[3] = "99.00"
    cells[5] = "164.00"
    malformed_peak = "\n".join(
        (
            *lines[:row_index],
            " | ".join(cells),
            *lines[row_index + 1 :],
        )
    )
    with pytest.raises(LegacyReportParseError, match="Peak MiB"):
        _parse(malformed_peak, source)


def test_summary_reconciliation_rejects_wrong_medians_and_percentiles() -> None:
    text, source = _synthetic_report(
        durations=(Decimal("100.00"), Decimal("200.00")),
        duration_p95_ms=Decimal("195.00"),
        duration_p99_ms=Decimal("199.00"),
    )
    duration_heading = text.splitlines().index("D. BATCH DURATION (ms)")
    duration_end = next(
        index
        for index, line in enumerate(text.splitlines())
        if index > duration_heading and line.startswith("E. ")
    )
    malformed_median = _set_field_value_in_range(
        text,
        "Median",
        "999.00 ms",
        duration_heading,
        duration_end,
    )
    with pytest.raises(LegacyReportParseError, match="Duration statistics"):
        _parse(malformed_median, source)

    malformed_p95 = _set_field_value(text, "P95", "999.00 ms")
    with pytest.raises(LegacyReportParseError, match="P95"):
        _parse(malformed_p95, source)

    lines = text.splitlines()
    duration_heading = lines.index("D. BATCH DURATION (ms)")
    duration_end = next(
        index
        for index in range(duration_heading + 1, len(lines))
        if lines[index].startswith("E. ")
    )
    malformed_lines = list(lines)
    minimum_index = next(
        index
        for index in range(duration_heading + 1, duration_end)
        if malformed_lines[index].strip().startswith("Minimum")
    )
    prefix = malformed_lines[minimum_index].partition(":")[0]
    malformed_lines[minimum_index] = f"{prefix}: 999.00 ms"
    malformed_minimum = "\n".join(malformed_lines)
    with pytest.raises(LegacyReportParseError, match="Duration statistics"):
        _parse(malformed_minimum, source)


def test_memory_prediction_reconciliation_rejects_inconsistent_growth() -> None:
    text, source = _synthetic_report()
    wrong_expected = _set_field_value(
        text,
        "Expected batch memory",
        "999.00 MiB",
    )
    with pytest.raises(LegacyReportParseError, match="Expected batch memory"):
        _parse(wrong_expected, source)

    wrong_signed_error = _set_field_value(
        text,
        "Signed prediction error",
        "-999.00 MiB",
    )
    with pytest.raises(LegacyReportParseError, match="Signed prediction error"):
        _parse(wrong_signed_error, source)

    wrong_percentage = _set_field_value(
        text,
        "Percentage prediction error",
        "999.0000%",
    )
    with pytest.raises(LegacyReportParseError, match="percentage error"):
        _parse(wrong_percentage, source)


@pytest.mark.parametrize(
    ("duration", "throughput", "should_pass"),
    [
        (Decimal("0.00"), Decimal("0.00"), True),
        (Decimal("0.00"), Decimal("1.00"), False),
        (Decimal("100.00"), Decimal("10.00"), True),
        (Decimal("100.00"), Decimal("99.00"), False),
    ],
)
def test_batch_throughput_reconciliation_targeted_branches(
    duration: Decimal,
    throughput: Decimal,
    should_pass: bool,
) -> None:
    batch = comparative_password_memory.BatchRecord(
        batch_number=1,
        completed_operations=1,
        baseline_rss_mib=Decimal("100.00"),
        peak_rss_mib=Decimal("164.00"),
        incremental_rss_mib=Decimal("64.00"),
        final_rss_mib=Decimal("100.00"),
        residual_rss_mib=Decimal("0.00"),
        duration_ms=duration,
        throughput_ops_per_second=throughput,
        memory_sample_count=2,
    )
    source = Path("memory-concurrent-hashing-w01-b1.txt")
    if should_pass:
        comparative_password_memory._validate_batch_throughput(
            batch,
            source,
            "I. BATCH DETAILS",
            "batch row 1",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="throughput",
        ):
            comparative_password_memory._validate_batch_throughput(
                batch,
                source,
                "I. BATCH DETAILS",
                "batch row 1",
            )


@pytest.mark.parametrize(
    ("reported", "operations", "durations", "should_pass"),
    [
        (Decimal("0.00"), 2, (Decimal("0.00"), Decimal("0.00")), True),
        (Decimal("1.00"), 2, (Decimal("0.00"), Decimal("0.00")), False),
        (Decimal("10.00"), 2, (Decimal("100.00"), Decimal("100.00")), True),
        (Decimal("999.00"), 2, (Decimal("100.00"), Decimal("100.00")), False),
    ],
)
def test_aggregate_throughput_reconciliation_targeted_branches(
    reported: Decimal,
    operations: int,
    durations: tuple[Decimal, ...],
    should_pass: bool,
) -> None:
    batches = tuple(
        comparative_password_memory.BatchRecord(
            batch_number=index,
            completed_operations=1,
            baseline_rss_mib=Decimal("100.00"),
            peak_rss_mib=Decimal("164.00"),
            incremental_rss_mib=Decimal("64.00"),
            final_rss_mib=Decimal("100.00"),
            residual_rss_mib=Decimal("0.00"),
            duration_ms=duration,
            throughput_ops_per_second=(
                Decimal("0.00")
                if duration == 0
                else Decimal("10.00")
            ),
            memory_sample_count=2,
        )
        for index, duration in enumerate(durations, start=1)
    )
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if should_pass:
        comparative_password_memory._validate_aggregate_throughput(
            reported,
            operations,
            batches,
            source,
            "E. THROUGHPUT",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="throughput",
        ):
            comparative_password_memory._validate_aggregate_throughput(
                reported,
                operations,
                batches,
                source,
                "E. THROUGHPUT",
            )


@pytest.mark.parametrize(
    ("lines", "match"),
    [
        (["P50: 100.00 ms"], "required statistics group is missing"),
        (
            [
                "Duration statistics:",
                "Count: 2",
                "Minimum: 100.00 ms",
                "Maximum: 200.00 ms",
                "Mean: 150.00 ms",
                "Median: 150.00 ms",
                "Standard deviation: 50.00 ms",
                "Duration statistics:",
            ],
            "statistics group occurs more than once",
        ),
        (
            [
                "Duration statistics:",
                "Count: 1",
                "Minimum: 100.00 ms",
                "Maximum: 200.00 ms",
                "Mean: 150.00 ms",
                "Median: 150.00 ms",
                "Standard deviation: 50.00 ms",
            ],
            "expected 2",
        ),
        (
            [
                "Duration statistics:",
                "Count: 2",
                "Minimum: 200.00 ms",
                "Maximum: 100.00 ms",
                "Mean: 150.00 ms",
                "Median: 150.00 ms",
                "Standard deviation: 50.00 ms",
            ],
            "minimum exceeds maximum",
        ),
        (
            [
                "Duration statistics:",
                "Count: 2",
                "Minimum: 100.00 ms",
                "Maximum: 200.00 ms",
                "Mean: 250.00 ms",
                "Median: 150.00 ms",
                "Standard deviation: 50.00 ms",
            ],
            "mean is outside",
        ),
        (
            [
                "Duration statistics:",
                "Count: 2",
                "Minimum: 100.00 ms",
                "Maximum: 200.00 ms",
                "Mean: 150.00 ms",
                "Median: 250.00 ms",
                "Standard deviation: 50.00 ms",
            ],
            "median is outside",
        ),
        (
            [
                "Duration statistics:",
                "Count: 2",
                "Minimum: 100.00 ms",
                "Maximum: 200.00 ms",
                "Mean: 150.00 ms",
                "Median: 150.00 ms",
                "Standard deviation: -1.00 ms",
            ],
            "standard deviation must be nonnegative",
        ),
    ],
)
def test_parse_statistics_group_targeted_validation_branches(
    lines: list[str],
    match: str,
) -> None:
    section = comparative_password_memory._Section("D. BATCH DURATION", tuple(lines))
    with pytest.raises(LegacyReportParseError, match=match):
        comparative_password_memory._parse_statistics_group(
            section,
            "Duration statistics",
            "ms",
            Path("memory-concurrent-hashing-w01-b2.txt"),
            expected_count=2,
        )


@pytest.mark.parametrize(
    ("reported", "match"),
    [
        (
            comparative_password_memory.ReportedStatistics(
                2, Decimal("999.00"), Decimal("200.00"),
                Decimal("150.00"), Decimal("150.00"),
                Decimal("50.00"), "ms",
            ),
            "Duration statistics / Minimum",
        ),
        (
            comparative_password_memory.ReportedStatistics(
                2, Decimal("100.00"), Decimal("999.00"),
                Decimal("150.00"), Decimal("150.00"),
                Decimal("50.00"), "ms",
            ),
            "Duration statistics / Maximum",
        ),
        (
            comparative_password_memory.ReportedStatistics(
                2, Decimal("100.00"), Decimal("200.00"),
                Decimal("999.00"), Decimal("150.00"),
                Decimal("50.00"), "ms",
            ),
            "Duration statistics / Mean",
        ),
        (
            comparative_password_memory.ReportedStatistics(
                2, Decimal("100.00"), Decimal("200.00"),
                Decimal("150.00"), Decimal("999.00"),
                Decimal("50.00"), "ms",
            ),
            "Duration statistics / Median",
        ),
        (
            comparative_password_memory.ReportedStatistics(
                2, Decimal("100.00"), Decimal("200.00"),
                Decimal("150.00"), Decimal("150.00"),
                Decimal("999.00"), "ms",
            ),
            "Duration statistics / Standard deviation",
        ),
    ],
)
def test_statistics_against_rows_targeted_field_mismatches(
    reported: comparative_password_memory.ReportedStatistics,
    match: str,
) -> None:
    with pytest.raises(LegacyReportParseError, match=match):
        comparative_password_memory._validate_statistics_against_rows(
            reported,
            [Decimal("100.00"), Decimal("200.00")],
            Path("memory-concurrent-hashing-w01-b2.txt"),
            "D. BATCH DURATION",
            "Duration statistics",
        )


@pytest.mark.parametrize(
    ("actual", "expected", "tolerance", "should_pass"),
    (
        (Decimal("1.000"), Decimal("1.000"), Decimal("0.000"), True),
        (Decimal("1.005"), Decimal("1.000"), Decimal("0.005"), True),
        (Decimal("1.004"), Decimal("1.000"), Decimal("0.003"), False),
        (Decimal("-1.005"), Decimal("-1.000"), Decimal("0.005"), True),
        (Decimal("-1.006"), Decimal("-1.000"), Decimal("0.005"), False),
        (Decimal("0.000"), Decimal("0.001"), Decimal("0.001"), True),
        (Decimal("0.000"), Decimal("0.002"), Decimal("0.001"), False),
    ),
)
def test_numerical_close_helper_exact_boundaries(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
    should_pass: bool,
) -> None:
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if should_pass:
        comparative_password_memory._assert_close(
            actual,
            expected,
            tolerance,
            source,
            "synthetic",
            "numerical boundary",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="rounding tolerance",
        ):
            comparative_password_memory._assert_close(
                actual,
                expected,
                tolerance,
                source,
                "synthetic",
                "numerical boundary",
            )


@pytest.mark.parametrize(
    ("actual", "expected", "tolerance", "should_pass"),
    [
        (Decimal("1.00"), Decimal("1.00"), Decimal("0.005"), True),
        (Decimal("0.995"), Decimal("1.000"), Decimal("0.005"), True),
        (Decimal("0.994"), Decimal("1.000"), Decimal("0.005"), False),
        (Decimal("-1.000"), Decimal("-1.005"), Decimal("0.005"), True),
        (Decimal("0.000"), Decimal("0.010"), Decimal("0.009"), False),
    ],
)
def test_numerical_lower_bound_boundaries(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
    should_pass: bool,
) -> None:
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if should_pass:
        comparative_password_memory._assert_at_least(
            actual,
            expected,
            tolerance,
            source,
            "synthetic",
            "lower bound",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="below required lower bound",
        ):
            comparative_password_memory._assert_at_least(
                actual,
                expected,
                tolerance,
                source,
                "synthetic",
                "lower bound",
            )


@pytest.mark.parametrize(
    ("row_count", "reported_count"),
    [
        (0, 0),
        (1, 2),
        (2, 1),
    ],
)
def test_statistics_row_count_mismatch_branch(
    row_count: int,
    reported_count: int,
) -> None:
    reported = comparative_password_memory.ReportedStatistics(
        reported_count,
        Decimal("100.00"),
        Decimal("200.00"),
        Decimal("150.00"),
        Decimal("150.00"),
        Decimal("50.00"),
        "ms",
    )
    rows = [Decimal("100.00"), Decimal("200.00")][:row_count]
    with pytest.raises(
        LegacyReportParseError,
        match="statistics count does not match",
    ):
        comparative_password_memory._validate_statistics_against_rows(
            reported,
            rows,
            Path("memory-concurrent-hashing-w01-b2.txt"),
            "D. BATCH DURATION",
            "Duration statistics",
        )


@pytest.mark.parametrize(
    ("duration", "throughput", "should_pass"),
    [
        (Decimal("0.00"), Decimal("0.00"), True),
        (Decimal("0.00"), Decimal("0.001"), False),
        (Decimal("0.001"), Decimal("1000000.00"), True),
        (Decimal("100.00"), Decimal("10.00"), True),
    ],
)
def test_batch_throughput_zero_and_small_denominator_boundaries(
    duration: Decimal,
    throughput: Decimal,
    should_pass: bool,
) -> None:
    batch = comparative_password_memory.BatchRecord(
        batch_number=1,
        completed_operations=1,
        baseline_rss_mib=Decimal("100.00"),
        peak_rss_mib=Decimal("164.00"),
        incremental_rss_mib=Decimal("64.00"),
        final_rss_mib=Decimal("100.00"),
        residual_rss_mib=Decimal("0.00"),
        duration_ms=duration,
        throughput_ops_per_second=throughput,
        memory_sample_count=2,
    )
    source = Path("memory-concurrent-hashing-w01-b1.txt")
    if should_pass:
        comparative_password_memory._validate_batch_throughput(
            batch,
            source,
            "I. BATCH DETAILS",
            "batch row 1",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="zero-duration batch",
        ):
            comparative_password_memory._validate_batch_throughput(
                batch,
                source,
                "I. BATCH DETAILS",
                "batch row 1",
            )


@pytest.mark.parametrize(
    ("reported", "operations", "durations", "should_pass"),
    [
        (Decimal("0.00"), 2, (Decimal("0.00"), Decimal("0.00")), True),
        (Decimal("0.001"), 2, (Decimal("0.00"), Decimal("0.00")), False),
        (Decimal("500000.000"), 1, (Decimal("0.001"), Decimal("0.000")), True),
        (Decimal("2000000.000"), 1, (Decimal("0.001"), Decimal("0.000")), False),
    ],
)
def test_aggregate_throughput_zero_and_mixed_uncertainty_boundaries(
    reported: Decimal,
    operations: int,
    durations: tuple[Decimal, ...],
    should_pass: bool,
) -> None:
    batches = tuple(
        comparative_password_memory.BatchRecord(
            batch_number=index,
            completed_operations=1,
            baseline_rss_mib=Decimal("100.00"),
            peak_rss_mib=Decimal("164.00"),
            incremental_rss_mib=Decimal("64.00"),
            final_rss_mib=Decimal("100.00"),
            residual_rss_mib=Decimal("0.00"),
            duration_ms=duration,
            throughput_ops_per_second=(
                Decimal("0.00")
                if duration == 0
                else Decimal("10.00")
            ),
            memory_sample_count=2,
        )
        for index, duration in enumerate(durations, start=1)
    )
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if should_pass:
        comparative_password_memory._validate_aggregate_throughput(
            reported,
            operations,
            batches,
            source,
            "E. THROUGHPUT",
        )
    else:
        with pytest.raises(
            LegacyReportParseError,
            match="throughput",
        ):
            comparative_password_memory._validate_aggregate_throughput(
                reported,
                operations,
                batches,
                source,
                "E. THROUGHPUT",
            )


@pytest.mark.parametrize(
    "label",
    [
        "Expected memory per worker",
        "Mean observed batch memory",
        "Mean observed memory per worker",
        "Absolute prediction error",
    ],
)
def test_prediction_rejects_negative_nonnegative_memory_fields(label: str) -> None:
    text, source = _synthetic_report()
    malformed = _set_field_value(text, label, "-1.00 MiB")
    with pytest.raises(LegacyReportParseError, match=label):
        _parse(malformed, source)


def test_prediction_rejects_negative_percentage_error() -> None:
    text, source = _synthetic_report()
    malformed = _set_field_value(
        text,
        "Percentage prediction error",
        "-0.5000%",
    )
    with pytest.raises(
        LegacyReportParseError,
        match="percentage prediction error",
    ):
        _parse(malformed, source)


@pytest.mark.parametrize(
    ("reported", "signed_error", "expected_batch", "match"),
    [
        (Decimal("0.0000"), Decimal("0.00"), Decimal("0.00"), "positive"),
        (Decimal("0.0000"), Decimal("0.00"), Decimal("-1.00"), "positive"),
        (Decimal("1.0000"), Decimal("1.00"), Decimal("100.00"), None),
        (Decimal("1.0100"), Decimal("1.00"), Decimal("100.00"), "inconsistent"),
    ],
)
def test_percentage_error_zero_denominator_and_boundaries(
    reported: Decimal,
    signed_error: Decimal,
    expected_batch: Decimal,
    match: str | None,
) -> None:
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    if match is None:
        comparative_password_memory._validate_percentage_error(
            reported,
            signed_error,
            expected_batch,
            source,
            "F. MEMORY PREDICTION",
        )
    else:
        with pytest.raises(LegacyReportParseError, match=match):
            comparative_password_memory._validate_percentage_error(
                reported,
                signed_error,
                expected_batch,
                source,
                "F. MEMORY PREDICTION",
            )


@pytest.mark.parametrize(
    "label",
    [
        "First batch baseline RSS",
        "Last batch baseline RSS",
        "First batch final RSS",
        "Last batch final RSS",
    ],
)
def test_memory_growth_rejects_negative_first_last_rss(label: str) -> None:
    text, source = _synthetic_report()
    malformed = _set_field_value(text, label, "-1.00 MiB")
    with pytest.raises(LegacyReportParseError, match=label):
        _parse(malformed, source)


def test_sampling_rejects_incorrect_interval_count_and_unavailable_conflicts() -> None:
    text, source = _synthetic_report()
    wrong_intervals = _set_field_value(
        text,
        "Measured adjacent-sample intervals",
        "999",
    )
    with pytest.raises(
        LegacyReportParseError,
        match="intervals",
    ):
        _parse(wrong_intervals, source)

    text, source = _synthetic_report(
        source_name="memory-concurrent-hashing-w01-b1.txt",
        baselines=(Decimal("100.00"),),
        finals=(Decimal("100.00"),),
        increments=(Decimal("64.00"),),
        durations=(Decimal("100.00"),),
    )
    lines = text.splitlines()
    batch_index = next(
        index for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[batch_index].split("|")]
    cells[-1] = "1"
    lines[batch_index] = " | ".join(cells)
    text = "\n".join(lines)
    text = _set_field_value(text, "Total memory samples", "1")
    text = _set_field_value(text, "Measured adjacent-sample intervals", "0")
    text = _replace_first(
        text,
        "  Adjacent-sample interval statistics:",
        "  Interval statistics: Unavailable: no adjacent samples",
    )
    text = text.replace(
        "    Count                : 1\n"
        "    Minimum              : 1.00 ms\n"
        "    Maximum              : 1.00 ms\n"
        "    Mean                 : 1.00 ms\n"
        "    Median               : 1.00 ms\n"
        "    Standard deviation   : 0.00 ms\n",
        "",
        1,
    )
    record = _parse(text, source)
    assert record.summary.adjacent_sample_interval_count == 0
    assert record.summary.adjacent_sample_interval_statistics is None

    text, source = _synthetic_report(
        source_name="memory-concurrent-hashing-w01-b1.txt",
        baselines=(Decimal("100.00"),),
        finals=(Decimal("100.00"),),
        increments=(Decimal("64.00"),),
        durations=(Decimal("100.00"),),
    )
    missing_unavailable = _replace_first(
        text,
        "  Adjacent-sample interval statistics:",
        "  Other interval statistics:",
    )
    missing_unavailable = _set_field_value(
        missing_unavailable,
        "Measured adjacent-sample intervals",
        "0",
    )
    missing_unavailable = _set_field_value(
        missing_unavailable,
        "Total memory samples",
        "1",
    )
    lines = missing_unavailable.splitlines()
    batch_index = next(
        index for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[batch_index].split("|")]
    cells[-1] = "1"
    lines[batch_index] = " | ".join(cells)
    missing_unavailable = "\n".join(lines)
    with pytest.raises(
        LegacyReportParseError,
        match="zero intervals",
    ):
        _parse(missing_unavailable, source)


def test_sampling_zero_intervals_reject_present_statistics_block() -> None:
    text, source = _synthetic_report(
        source_name="memory-concurrent-hashing-w01-b1.txt",
        baselines=(Decimal("100.00"),),
        finals=(Decimal("100.00"),),
        increments=(Decimal("64.00"),),
        durations=(Decimal("100.00"),),
    )
    lines = text.splitlines()
    batch_index = next(
        index for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell.strip() for cell in lines[batch_index].split("|")]
    cells[-1] = "1"
    lines[batch_index] = " | ".join(cells)
    text = "\n".join(lines)
    text = _set_field_value(text, "Total memory samples", "1")
    text = _set_field_value(text, "Measured adjacent-sample intervals", "0")
    text = _replace_first(
        text,
        "  Adjacent-sample interval statistics:",
        "  Interval statistics: Unavailable: no adjacent samples",
    )
    text = text.replace(
        "  Interval statistics: Unavailable: no adjacent samples",
        (
            "  Interval statistics: Unavailable: no adjacent samples\n"
            "  Adjacent-sample interval statistics:"
        ),
        1,
    )
    with pytest.raises(
        LegacyReportParseError,
        match="interval statistics cannot be present",
    ):
        _parse(text, source)


def test_sampling_positive_intervals_reject_unavailable_note_and_negative_stats() -> None:
    text, source = _synthetic_report()
    with_unavailable = text.replace(
        "  Adjacent-sample interval statistics:",
        "  Interval statistics: Unavailable: no adjacent samples",
        1,
    )
    with pytest.raises(
        LegacyReportParseError,
        match="unavailable interval note conflicts",
    ):
        _parse(with_unavailable, source)

    text, source = _synthetic_report()
    lines = text.splitlines()
    sampling_heading = lines.index("H. MEMORY SAMPLING QUALITY")
    sampling_end = next(
        index
        for index in range(sampling_heading + 1, len(lines))
        if lines[index].startswith("I. ")
    )
    negative_minimum = _set_field_value_in_range(
        text,
        "Minimum",
        "-1.00 ms",
        sampling_heading,
        sampling_end,
    )
    with pytest.raises(
        LegacyReportParseError,
        match="sampling interval statistics",
    ):
        _parse(negative_minimum, source)


@pytest.mark.parametrize(
    ("field", "invalid_value", "match"),
    [
        ("dataset_identifier", "", "dataset identifier"),
        ("expected_scenarios", ("not-a-scenario",), "ExperimentScenario"),
        ("configuration_requirements", "invalid", "configuration_requirements"),
        ("completeness_policy", "invalid", "completeness_policy"),
        (
            "environment_compatibility_policy",
            "invalid",
            "environment_compatibility_policy",
        ),
        ("external_evidence_notes", ("invalid-note",), "evidence notes"),
    ],
)
def test_dataset_spec_invalid_types_and_identifiers(
    field: str,
    invalid_value,
    match: str,
) -> None:
    values = {
        "dataset_identifier": "synthetic",
        "expected_scenarios": (_scenario(),),
        "configuration_requirements": ConfigurationRequirements(),
        "completeness_policy": CompletenessPolicy(),
        "environment_compatibility_policy": EnvironmentCompatibilityPolicy(),
        "external_evidence_notes": (),
    }
    values[field] = invalid_value
    with pytest.raises(DatasetValidationError, match=match):
        DatasetSpec(**values)


def test_validate_dataset_spec_and_container_types() -> None:
    with pytest.raises(DatasetValidationError, match="must be a DatasetSpec"):
        validate_dataset_spec("invalid")

    spec = _dataset_spec()
    with pytest.raises(DatasetValidationError, match="sequence"):
        validate_dataset("not-a-sequence", spec)

    with pytest.raises(DatasetValidationError, match="ExperimentRecord"):
        validate_dataset((object(),), spec)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("source_filename", "renamed.txt", "source_filename"),
        ("legacy_format_identifier", "unsupported", "legacy report format"),
        ("experiment_classification_origin", "cli argument", "filename"),
        (
            "numeric_measurements_are_rounded_report_values",
            False,
            "rounded report values",
        ),
        ("experiment_identifier", "EMBEDDED", "formal identifiers"),
    ],
)
def test_validate_dataset_rejects_provenance_mismatches(
    field: str,
    value,
    match: str,
) -> None:
    record = _record()
    changed = replace(record, provenance=replace(record.provenance, **{field: value}))
    with pytest.raises(DatasetValidationError, match=match):
        validate_dataset((changed,), _dataset_spec())


def test_validate_dataset_rejects_source_path_and_filename_mismatch() -> None:
    record = _record()
    mismatched_path = replace(
        record,
        provenance=replace(
            record.provenance,
            source_path=Path("different") / "renamed.txt",
        ),
    )
    with pytest.raises(DatasetValidationError, match="source filename"):
        validate_dataset((mismatched_path,), _dataset_spec())


def test_validate_dataset_completeness_warning_policies() -> None:
    spec = _dataset_spec(
        (
            _scenario("T-01"),
            _scenario("T-02", workload="verification"),
        ),
        require_all=False,
        reject_unexpected=False,
    )
    dataset = validate_dataset((_record(),), spec)
    assert any(
        warning.code == "missing-scenarios"
        for warning in dataset.warnings
    )

    unexpected = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    unexpected_spec = _dataset_spec(
        require_all=False,
        reject_unexpected=False,
    )
    dataset = validate_dataset((unexpected,), unexpected_spec)
    assert any(
        warning.code == "unexpected-scenario"
        for warning in dataset.warnings
    )


@pytest.mark.parametrize(
    ("mutation", "match"),
    [
        ("configured_batch_count", "configured batch count disagrees"),
        ("batch_count", "record contains"),
        ("batch_number", "batch numbers are not sequential"),
        ("batch_operation_count", "operation count does not equal"),
        ("operation_sum", "batch rows sum"),
        ("sample_sum", "batch rows sum"),
        ("interval_sum", "batch rows imply"),
        ("interval_statistics_count", "adjacent-sample statistics count"),
        ("duration_statistics_count", "duration statistics count"),
        ("throughput_statistics_count", "throughput statistics count"),
        ("rss_statistics_count", "RSS statistics count"),
    ],
)
def test_validate_record_report_counts_targeted_mutations(
    mutation: str,
    match: str,
) -> None:
    record = _record()

    if mutation == "configured_batch_count":
        changed = replace(
            record,
            config=replace(record.config, configured_batch_count=3),
        )
    elif mutation == "batch_count":
        changed = replace(
            record,
            summary=replace(record.summary, completed_batch_count=3),
            config=replace(record.config, configured_batch_count=3),
        )
    elif mutation == "batch_number":
        batch = replace(record.batches[0], batch_number=99)
        changed = replace(record, batches=(batch, *record.batches[1:]))
    elif mutation == "batch_operation_count":
        batch = replace(record.batches[0], completed_operations=2)
        changed = replace(record, batches=(batch, *record.batches[1:]))
    elif mutation == "operation_sum":
        changed = replace(
            record,
            summary=replace(record.summary, completed_operation_count=99),
        )
    elif mutation == "sample_sum":
        changed = replace(
            record,
            summary=replace(record.summary, total_memory_sample_count=99),
        )
    elif mutation == "interval_sum":
        changed = replace(
            record,
            summary=replace(record.summary, adjacent_sample_interval_count=99),
        )
    elif mutation == "interval_statistics_count":
        statistics = replace(
            record.summary.adjacent_sample_interval_statistics,
            count=99,
        )
        changed = replace(
            record,
            summary=replace(
                record.summary,
                adjacent_sample_interval_statistics=statistics,
            ),
        )
    elif mutation == "duration_statistics_count":
        changed = replace(
            record,
            summary=replace(
                record.summary,
                duration_statistics=replace(
                    record.summary.duration_statistics,
                    count=99,
                ),
            ),
        )
    elif mutation == "throughput_statistics_count":
        changed = replace(
            record,
            summary=replace(
                record.summary,
                throughput_statistics=replace(
                    record.summary.throughput_statistics,
                    count=99,
                ),
            ),
        )
    else:
        rss = record.summary.batch_rss_statistics
        changed = replace(
            record,
            summary=replace(
                record.summary,
                batch_rss_statistics=replace(
                    rss,
                    baseline_rss=replace(rss.baseline_rss, count=99),
                ),
            ),
        )

    with pytest.raises(DatasetValidationError, match=match):
        validate_dataset((changed,), _dataset_spec())


def test_uniform_configuration_variation_policy_warning_and_error() -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    changed_second = replace(
        second,
        config=replace(
            second.config,
            configured_recovery_interval_seconds=Decimal("0.6"),
        ),
    )
    warning_spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        ),
        configuration_requirements=_configuration_requirements(
            require_uniform_control_configuration=False,
            configured_recovery_interval_seconds=None,
        ),
    )
    dataset = validate_dataset((first, changed_second), warning_spec)
    assert any(
        warning.field == "configured_recovery_interval_seconds"
        for warning in dataset.warnings
    )

    strict_spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        )
    )
    with pytest.raises(
        DatasetValidationError,
        match="configured_recovery_interval_seconds",
    ):
        validate_dataset((first, changed_second), strict_spec)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("python_version", "3.15.0"),
        ("operating_system", "Linux-test"),
        ("machine_architecture", "ARM64"),
        ("logical_cpu_count", 8),
        ("available_cpu_count", 4),
        ("total_host_memory_mib", Decimal("2048.00")),
        ("package_versions", (("argon2-cffi", "26.0.0"),)),
    ],
)
def test_environment_compatibility_individual_warnings(field: str, value) -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    changed_second = replace(
        second,
        environment=replace(second.environment, **{field: value}),
    )
    spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        )
    )
    dataset = validate_dataset((first, changed_second), spec)
    assert field in {warning.field for warning in dataset.warnings}


def test_dataset_evidence_notes_preserve_historical_limitations() -> None:
    record = _record()
    spec = _dataset_spec(
        external_notes=(
            DatasetEvidenceNote(
                origin="external test note",
                message="Original shell exit code was not captured.",
            ),
        ),
    )
    dataset = validate_dataset((record,), spec)
    notes = {note.origin + ":" + note.message for note in dataset.evidence_notes}
    assert any("rounded report values" in note for note in notes)
    assert any("no embedded schema version" in note for note in notes)
    assert any("not embedded report identifiers" in note for note in notes)
    assert any("do not embed a source commit identifier" in note for note in notes)
    assert any("Original shell exit code was not captured" in note for note in notes)


@pytest.mark.parametrize(
    ("model_values", "match"),
    [
        (
            {
                "model_identifier": "",
                "description": "description",
                "coefficient_mib_per_worker": Decimal("64"),
                "coefficient_derivation_method": "method",
            },
            "model identifier",
        ),
        (
            {
                "model_identifier": "model",
                "description": "description",
                "coefficient_mib_per_worker": Decimal("-1"),
                "coefficient_derivation_method": "method",
            },
            "nonnegative",
        ),
        (
            {
                "model_identifier": "model",
                "description": "description",
                "coefficient_mib_per_worker": Decimal("64"),
                "coefficient_derivation_method": "",
            },
            "derivation method",
        ),
    ],
)
def test_dataset_prediction_model_field_validation(model_values, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        comparative_password_memory.MemoryPredictionModel(**model_values)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        (Decimal("0"), "0"),
        (Decimal("-0"), "-0"),
        (Decimal("-0.000"), "-0.000"),
        (Decimal("64.08765625"), "64.08765625"),
        (Decimal("0.0000000000000000000000000000000001"), "1E-34"),
        (Decimal("9999999999999999999999999999999999"), "9999999999999999999999999999999999"),
    ],
)
def test_json_decimal_precision_and_signed_zero(value, expected: str | None) -> None:
    assert comparative_password_memory._json_decimal(value) == expected


@pytest.mark.parametrize(
    ("value", "error", "match"),
    [
        (64.0, TypeError, "Decimal or None"),
        (int(64), TypeError, "Decimal or None"),
        (Decimal("NaN"), ValueError, "nonfinite"),
        (Decimal("Infinity"), ValueError, "nonfinite"),
        (Decimal("-Infinity"), ValueError, "nonfinite"),
    ],
)
def test_json_decimal_rejects_invalid_types_and_nonfinite(
    value,
    error,
    match: str,
) -> None:
    with pytest.raises(error, match=match):
        comparative_password_memory._json_decimal(value)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (
            datetime(2026, 1, 1, 10, 0, tzinfo=timezone.utc),
            "2026-01-01T10:00:00Z",
        ),
        (
            datetime(2026, 1, 1, 12, 0, tzinfo=timezone(timedelta(hours=2))),
            "2026-01-01T10:00:00Z",
        ),
    ],
)
def test_json_datetime_serializes_as_utc(value: datetime, expected: str) -> None:
    assert comparative_password_memory._json_datetime(value) == expected


def test_json_datetime_rejects_invalid_inputs() -> None:
    with pytest.raises(TypeError, match="datetime values"):
        comparative_password_memory._json_datetime("2026-01-01")
    with pytest.raises(ValueError, match="timezone-aware"):
        comparative_password_memory._json_datetime(datetime(2026, 1, 1))


@pytest.mark.parametrize("indent", [None, 0, 2, 8])
def test_json_formatting_preserves_payload_across_indent_modes(
    indent: int | None,
) -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    payload = comparative_analysis_to_dict(analysis)
    compact = format_comparative_json(analysis, indent=indent)
    repeated = format_comparative_json(analysis, indent=indent)

    assert compact == repeated
    assert json.loads(compact) == payload
    assert json.loads(compact)["schema_version"] == "1.0.0"


@pytest.mark.parametrize("indent", [-1, True, 1.5, "2"])
def test_json_formatting_rejects_invalid_indent(indent) -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    with pytest.raises((TypeError, ValueError), match="indent"):
        format_comparative_json(analysis, indent=indent)


def test_parse_legacy_report_rejects_nontext_and_bad_title() -> None:
    source = Path("memory-concurrent-hashing-w01-b2.txt")
    with pytest.raises(LegacyReportParseError, match="report contents must be text"):
        parse_legacy_report_text(b"binary", source_path=source)

    with pytest.raises(LegacyReportParseError, match="unsupported report title"):
        parse_legacy_report_text("NOT A PASSWORD REPORT", source_path=source)


def test_parse_batch_table_missing_unsupported_and_malformed_width() -> None:
    text, source = _synthetic_report()
    header = (
        "Batch | Operations | Baseline MiB | Peak MiB | Incremental MiB "
        "| Final MiB | Residual MiB | Duration ms | Throughput ops/s | Samples"
    )
    missing_header = text.replace(header + "\n", "", 1)
    with pytest.raises(LegacyReportParseError, match="batch table header is missing"):
        _parse(missing_header, source)

    unsupported_header = text.replace(
        header,
        header.replace("Operations", "Operation count"),
        1,
    )
    with pytest.raises(LegacyReportParseError, match="unsupported batch table columns"):
        _parse(unsupported_header, source)

    lines = text.splitlines()
    row_index = next(
        index for index, line in enumerate(lines)
        if line.startswith("    1 |")
    )
    cells = [cell for cell in lines[row_index].split("|")[:-1]]
    lines[row_index] = "|".join(cells)
    malformed_width = "\n".join(lines)
    with pytest.raises(LegacyReportParseError, match="expected 10 pipe-delimited"):
        _parse(malformed_width, source)


@pytest.mark.parametrize(
    ("workload", "match"),
    [
        (123, "workload label must be text"),
        ("cpu", "unsupported workload label"),
    ],
)
def test_dataset_normalize_workload_rejects_invalid_identity(
    workload,
    match: str,
) -> None:
    with pytest.raises(DatasetValidationError, match=match):
        comparative_password_memory._normalize_workload(workload)


def test_dataset_filename_identity_rejects_malformed_filename() -> None:
    with pytest.raises(DatasetValidationError, match="filename does not match"):
        comparative_password_memory._filename_scenario_key(
            "unexpected-report.txt",
            _dataset_spec(),
        )


def test_load_dataset_rejects_non_path_iterable_items() -> None:
    with pytest.raises(DatasetValidationError, match="path entries must be Path"):
        load_experiment_dataset((object(),), _dataset_spec())


def test_strict_environment_policy_rejects_python_version_variation() -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    second = replace(
        second,
        environment=replace(second.environment, python_version="3.15.0"),
    )
    spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        ),
        environment_policy=EnvironmentCompatibilityPolicy(
            require_identical_fields=("python_version",)
        ),
    )
    with pytest.raises(
        DatasetValidationError,
        match="environment.python_version",
    ):
        validate_dataset((first, second), spec)


def test_uniform_configuration_strict_policy_reaches_error_branch() -> None:
    first = _record()
    second = _record(
        source_name="memory-concurrent-hashing-w02-b2.txt",
        workers=2,
    )
    second = replace(
        second,
        config=replace(
            second.config,
            configured_recovery_interval_seconds=Decimal("0.6"),
        ),
    )
    spec = _dataset_spec(
        (
            _scenario("T-01", workers=1),
            _scenario("T-02", workers=2),
        ),
        configuration_requirements=_configuration_requirements(
            configured_recovery_interval_seconds=None,
        ),
    )
    with pytest.raises(
        DatasetValidationError,
        match="configured_recovery_interval_seconds",
    ):
        validate_dataset((first, second), spec)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("model_identifier", "", "model identifier"),
        ("description", "", "model identifier"),
        ("coefficient_derivation_method", "", "derivation method"),
        ("coefficient_mib_per_worker", Decimal("NaN"), "finite Decimal"),
        ("coefficient_mib_per_worker", Decimal("-1"), "nonnegative"),
    ],
)
def test_memory_prediction_model_constructor_boundaries(
    field: str,
    value,
    match: str,
) -> None:
    values = {
        "model_identifier": "model",
        "description": "description",
        "coefficient_mib_per_worker": Decimal("64"),
        "coefficient_derivation_method": "method",
    }
    values[field] = value
    with pytest.raises(ValueError, match=match):
        comparative_password_memory.MemoryPredictionModel(**values)


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("model_identifier", "", "model and experiment identifiers"),
        ("experiment_identifier", "", "model and experiment identifiers"),
        ("workload", "cpu", "workload"),
        ("run_kind", "other", "run kind"),
        ("observation_level", "other", "observation level"),
        ("worker_count", True, "worker count"),
        ("worker_count", 0, "worker count"),
        ("batch_number", 0, "positive batch number"),
        ("observed_incremental_rss_mib", Decimal("-1"), "nonnegative"),
        ("predicted_incremental_rss_mib", Decimal("NaN"), "finite Decimal"),
        ("numeric_measurements_are_rounded_report_values", 1, "boolean"),
    ],
)
def test_memory_prediction_observation_constructor_boundaries(
    field: str,
    value,
    match: str,
) -> None:
    values = {
        "model_identifier": "model",
        "experiment_identifier": "EXP-01",
        "workload": "hashing",
        "run_kind": "concurrent",
        "observation_level": "batch",
        "worker_count": 1,
        "observed_incremental_rss_mib": Decimal("64"),
        "predicted_incremental_rss_mib": Decimal("64"),
        "batch_number": 1,
        "numeric_measurements_are_rounded_report_values": True,
    }
    values[field] = value
    with pytest.raises(ValueError, match=match):
        MemoryPredictionObservation(**values)


def test_memory_prediction_observation_signed_and_undefined_semantics() -> None:
    positive = MemoryPredictionObservation(
        "model",
        "EXP-01",
        "hashing",
        "concurrent",
        "batch",
        1,
        Decimal("64"),
        Decimal("70"),
        batch_number=1,
    )
    zero_predicted = replace(positive, predicted_incremental_rss_mib=Decimal("0"))
    zero_observed = replace(positive, observed_incremental_rss_mib=Decimal("0"))

    assert positive.signed_prediction_error_mib == Decimal("-6")
    assert positive.absolute_prediction_error_mib == Decimal("6")
    with comparative_password_memory._decimal_calculation_context():
        independently_calculated = (
            Decimal("6") / Decimal("70") * Decimal("100")
        )
    assert (
        positive.expected_denominator_percentage_error
        == independently_calculated
    )
    assert zero_predicted.expected_denominator_percentage_error is None
    assert zero_observed.observed_denominator_absolute_percentage_error is None


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("experiment_identifier", "", "experiment_identifier"),
        ("workload", "cpu", "workload"),
        ("worker_count", True, "nonnegative integer"),
        ("worker_count", -1, "nonnegative integer"),
        ("observed_mean_incremental_rss_mib", Decimal("-1"), "nonnegative"),
        ("observed_mean_incremental_rss_mib", Decimal("NaN"), "finite Decimal"),
        ("numeric_measurements_are_rounded_report_values", 1, "boolean"),
    ],
)
def test_regression_observation_constructor_boundaries(
    field: str,
    value,
    match: str,
) -> None:
    values = {
        "experiment_identifier": "EXP-01",
        "workload": "hashing",
        "worker_count": 1,
        "observed_mean_incremental_rss_mib": Decimal("64"),
        "numeric_measurements_are_rounded_report_values": True,
    }
    values[field] = value
    with pytest.raises(ValueError, match=match):
        RegressionObservation(**values)


def test_workload_comparison_metric_lookup_requires_unique_name() -> None:
    analysis = analyze_comparative_password_memory(
        _full_synthetic_comparative_dataset()
    )
    comparison = analysis.workload_comparison_analysis.concurrent_comparisons[0]
    with pytest.raises(KeyError, match="found 0"):
        comparison.metric("not-a-metric")


def test_validate_analysis_dataset_rejects_invalid_preconditions() -> None:
    with pytest.raises(TypeError, match="dataset must be"):
        comparative_password_memory._validate_analysis_dataset(object())

    with pytest.raises(ValueError, match="at least one experiment"):
        comparative_password_memory._validate_analysis_dataset(
            ValidatedExperimentDataset(
                "empty",
                (),
            )
        )

    record = _record()
    missing_identifier = ValidatedExperiment(
        experiment_identifier=None,
        record=record,
    )
    dataset = ValidatedExperimentDataset(
        "missing-id",
        (missing_identifier,),
    )
    with pytest.raises(ValueError, match="externally assigned"):
        estimate_empirical_memory(dataset)

    duplicate = ValidatedExperiment("EXP-01", record)
    duplicate_dataset = ValidatedExperimentDataset(
        "duplicate",
        (duplicate, duplicate),
    )
    with pytest.raises(ValueError, match="duplicate"):
        estimate_empirical_memory(duplicate_dataset)

    unrounded = replace(
        record,
        provenance=replace(
            record.provenance,
            numeric_measurements_are_rounded_report_values=False,
        ),
    )
    unrounded_dataset = ValidatedExperimentDataset(
        "unrounded",
        (ValidatedExperiment("EXP-01", unrounded),),
    )
    with pytest.raises(ValueError, match="rounded legacy"):
        estimate_empirical_memory(unrounded_dataset)


def test_estimate_empirical_memory_rejects_no_concurrency_and_invalid_worker() -> None:
    full = _full_synthetic_comparative_dataset()
    sustained = tuple(
        experiment
        for experiment in full.experiments
        if experiment.record.config.run_kind == "sustained"
    )
    sustained_dataset = replace(full, experiments=sustained)
    with pytest.raises(ValueError, match="concurrent"):
        estimate_empirical_memory(sustained_dataset)

    record = _record()
    invalid_worker_record = replace(
        record,
        config=replace(record.config, worker_count=0),
    )
    invalid_worker_dataset = ValidatedExperimentDataset(
        "invalid-worker",
        (ValidatedExperiment("EXP-01", invalid_worker_record),),
    )
    with pytest.raises(ValueError, match="worker count"):
        estimate_empirical_memory(invalid_worker_dataset)


@pytest.mark.parametrize(
    ("observations", "match"),
    [
        ("not-a-sequence", "observations must be a sequence"),
        ((), "at least one"),
        ((object(),), "MemoryPredictionObservation"),
    ],
)
def test_prediction_error_statistics_reject_invalid_collections(
    observations,
    match: str,
) -> None:
    with pytest.raises((TypeError, ValueError), match=match):
        calculate_prediction_error_statistics(observations)


def test_prediction_error_statistics_reject_mixed_models_and_levels() -> None:
    observation = MemoryPredictionObservation(
        "model",
        "EXP-01",
        "hashing",
        "concurrent",
        "experiment_mean",
        1,
        Decimal("64"),
        Decimal("64"),
    )
    mixed_model = replace(observation, model_identifier="other")
    with pytest.raises(ValueError, match="one prediction model"):
        calculate_prediction_error_statistics((observation, mixed_model))

    batch = replace(
        observation,
        observation_level="batch",
        batch_number=1,
    )
    with pytest.raises(ValueError, match="cannot be pooled"):
        calculate_prediction_error_statistics((observation, batch))

    duplicate = replace(observation, experiment_identifier="EXP-01")
    with pytest.raises(ValueError, match="duplicate"):
        calculate_prediction_error_statistics((observation, duplicate))
