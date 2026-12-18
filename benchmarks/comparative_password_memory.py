"""Immutable records and a strict parser for legacy password-memory reports.

The report text currently has no embedded schema version.  The parser accepts
the observed concurrent-report layout and records displayed values as rounded
report measurements; it cannot recover the benchmark's full-precision data.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
from pathlib import Path
from statistics import median
from typing import Final, Generator, Literal


LEGACY_FORMAT_IDENTIFIER: Final = "legacy-unversioned-password-memory-text"
DECIMAL_CALCULATION_PRECISION: Final = 34
MAD_MODIFIED_Z_CONSTANT: Final = Decimal("0.67448975")
COMPARATIVE_REPORT_SCHEMA_VERSION: Final = "1.0.0"
COMPARATIVE_REPORT_TYPE: Final = "comparative_password_memory"
DEFAULT_COMPARATIVE_RESULTS_DIRECTORY: Final = (
    Path(__file__).resolve().parent / "results"
)
_REPORT_TITLE: Final = "CONCURRENT PASSWORD MEMORY BENCHMARK REPORT"
_FILENAME_PATTERN: Final = re.compile(
    r"memory-(?P<run_kind>concurrent|sustained)-"
    r"(?P<workload>hashing|verification)-"
    r"w(?P<workers>[0-9]+)-b(?P<batches>[0-9]+)\.txt"
)
_LETTERED_SECTION_PATTERN: Final = re.compile(r"^[A-Z]\.\s")
_NUMBER_PATTERN: Final = re.compile(
    r"^[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
    r"(?:[eE][+-]?[0-9]+)?$"
)
_SPECIAL_NUMBER_PATTERN: Final = re.compile(
    r"^[+-]?(?:s?nan|inf(?:inity)?)$",
    re.IGNORECASE,
)
_UNAVAILABLE: Final = {"unavailable", "not available", "n/a"}
_STATISTIC_FIELDS: Final = (
    "Count",
    "Minimum",
    "Maximum",
    "Mean",
    "Median",
    "Standard deviation",
)
_BATCH_RSS_GROUPS: Final = (
    "Baseline RSS",
    "Peak RSS",
    "Final RSS",
    "Incremental RSS",
    "Residual RSS",
)
_BATCH_TABLE_HEADER: Final = (
    "Batch",
    "Operations",
    "Baseline MiB",
    "Peak MiB",
    "Incremental MiB",
    "Final MiB",
    "Residual MiB",
    "Duration ms",
    "Throughput ops/s",
    "Samples",
)


class LegacyReportParseError(ValueError):
    """A malformed or internally inconsistent legacy report."""

    def __init__(
        self,
        message: str,
        *,
        source_path: Path,
        section: str | None = None,
        field: str | None = None,
    ) -> None:
        self.source_path = source_path
        self.section = section
        self.field = field
        location = [str(source_path)]
        if section is not None:
            location.append(section)
        if field is not None:
            location.append(field)
        super().__init__(f"{' / '.join(location)}: {message}")


class DatasetValidationError(ValueError):
    """A dataset specification or collection violates its declared rules."""

    def __init__(
        self,
        message: str,
        *,
        dataset_identifier: str | None = None,
        experiment_identifier: str | None = None,
        field: str | None = None,
    ) -> None:
        self.dataset_identifier = dataset_identifier
        self.experiment_identifier = experiment_identifier
        self.field = field
        location = [
            str(item)
            for item in (dataset_identifier, experiment_identifier, field)
            if item is not None
        ]
        super().__init__(
            f"{' / '.join(location)}: {message}" if location else message
        )


@dataclass(frozen=True, slots=True)
class Argon2Parameters:
    algorithm_type: str | None
    time_cost: int | None
    memory_cost_kib: int | None
    parallelism: int | None
    hash_length: int | None
    salt_length: int | None


@dataclass(frozen=True, slots=True)
class ExperimentConfig:
    workload: str
    run_kind: str
    worker_count: int
    configured_batch_count: int
    expected_memory_per_worker_mib: Decimal
    estimated_memory_per_worker_mib: Decimal
    minimum_available_memory_reserve_mib: Decimal
    requested_sampling_interval_seconds: Decimal
    configured_recovery_interval_seconds: Decimal | None
    argon2_parameters: Argon2Parameters
    reported_cli_mode: str
    recovery_interval_note: str | None = None


@dataclass(frozen=True, slots=True)
class EnvironmentMetadata:
    python_version: str
    operating_system: str
    machine_architecture: str
    logical_cpu_count: int | None
    available_cpu_count: int | None
    total_host_memory_mib: Decimal | None
    available_host_memory_before_execution_mib: Decimal | None
    package_versions: tuple[tuple[str, str], ...]
    experiment_start_utc: datetime
    experiment_completion_utc: datetime


@dataclass(frozen=True, slots=True)
class ExperimentProvenance:
    source_filename: str
    source_path: Path
    legacy_format_identifier: str
    numeric_measurements_are_rounded_report_values: bool
    experiment_classification_origin: str
    experiment_identifier: str | None
    experiment_identifier_origin: str | None


@dataclass(frozen=True, slots=True)
class BatchRecord:
    batch_number: int
    completed_operations: int
    baseline_rss_mib: Decimal
    peak_rss_mib: Decimal
    incremental_rss_mib: Decimal
    final_rss_mib: Decimal
    residual_rss_mib: Decimal
    duration_ms: Decimal
    throughput_ops_per_second: Decimal
    memory_sample_count: int


@dataclass(frozen=True, slots=True)
class ReportedStatistics:
    """Statistics printed by the source report, not recalculated values."""

    count: int
    minimum: Decimal
    maximum: Decimal
    mean: Decimal
    median: Decimal
    standard_deviation: Decimal
    unit: str


@dataclass(frozen=True, slots=True)
class ReportedBatchRSSStatistics:
    baseline_rss: ReportedStatistics
    peak_rss: ReportedStatistics
    final_rss: ReportedStatistics
    incremental_rss: ReportedStatistics
    residual_rss: ReportedStatistics


@dataclass(frozen=True, slots=True)
class ReportedDurationPercentiles:
    p50_ms: Decimal
    p95_ms: Decimal
    p99_ms: Decimal


@dataclass(frozen=True, slots=True)
class ReportedMemoryPrediction:
    expected_memory_per_worker_mib: Decimal
    expected_batch_memory_mib: Decimal
    mean_observed_batch_memory_mib: Decimal
    mean_observed_memory_per_worker_mib: Decimal
    signed_prediction_error_mib: Decimal
    absolute_prediction_error_mib: Decimal
    percentage_prediction_error: Decimal


@dataclass(frozen=True, slots=True)
class ReportedMemoryGrowth:
    first_batch_baseline_mib: Decimal
    last_batch_baseline_mib: Decimal
    baseline_growth_mib: Decimal
    first_batch_final_mib: Decimal
    last_batch_final_mib: Decimal
    final_rss_growth_mib: Decimal
    experiment_residual_mib: Decimal


@dataclass(frozen=True, slots=True)
class ExperimentSummary:
    workload: str
    worker_count: int
    completed_batch_count: int
    completed_operation_count: int
    baseline_rss_mib: Decimal
    maximum_observed_rss_mib: Decimal
    final_rss_mib: Decimal
    peak_incremental_rss_mib: Decimal
    experiment_residual_rss_mib: Decimal
    batch_rss_statistics: ReportedBatchRSSStatistics
    duration_statistics: ReportedStatistics
    duration_percentiles: ReportedDurationPercentiles
    total_active_batch_duration_ms: Decimal
    throughput_statistics: ReportedStatistics
    aggregate_active_batch_throughput_ops_per_second: Decimal
    memory_prediction: ReportedMemoryPrediction
    memory_growth: ReportedMemoryGrowth
    total_memory_sample_count: int
    adjacent_sample_interval_count: int
    adjacent_sample_interval_statistics: ReportedStatistics | None


@dataclass(frozen=True, slots=True)
class ExperimentRecord:
    config: ExperimentConfig
    environment: EnvironmentMetadata
    provenance: ExperimentProvenance
    summary: ExperimentSummary
    batches: tuple[BatchRecord, ...]


@dataclass(frozen=True, slots=True)
class ExperimentScenario:
    experiment_identifier: str
    workload: str
    run_kind: str
    expected_worker_count: int
    expected_batch_count: int
    expected_operation_count: int

    def __post_init__(self) -> None:
        if (
            not isinstance(self.experiment_identifier, str)
            or not self.experiment_identifier.strip()
        ):
            raise DatasetValidationError(
                "formal experiment identifier must not be empty",
                experiment_identifier=(
                    self.experiment_identifier
                    if isinstance(self.experiment_identifier, str)
                    else None
                ),
                field="experiment_identifier",
            )
        if not isinstance(self.workload, str) or self.workload not in {
            "hashing",
            "verification",
        }:
            raise DatasetValidationError(
                "workload must be 'hashing' or 'verification'",
                experiment_identifier=self.experiment_identifier,
                field="workload",
            )
        if not isinstance(self.run_kind, str) or self.run_kind not in {
            "concurrent",
            "sustained",
        }:
            raise DatasetValidationError(
                "run kind must be 'concurrent' or 'sustained'",
                experiment_identifier=self.experiment_identifier,
                field="run_kind",
            )
        counts = (
            ("expected_worker_count", self.expected_worker_count),
            ("expected_batch_count", self.expected_batch_count),
            ("expected_operation_count", self.expected_operation_count),
        )
        for field_name, value in counts:
            if type(value) is not int or value <= 0:
                raise DatasetValidationError(
                    "expected count must be a positive integer",
                    experiment_identifier=self.experiment_identifier,
                    field=field_name,
                )
        if (
            self.expected_operation_count
            != self.expected_worker_count * self.expected_batch_count
        ):
            raise DatasetValidationError(
                "expected operation count must equal workers times batches",
                experiment_identifier=self.experiment_identifier,
                field="expected_operation_count",
            )

    @property
    def scenario_key(self) -> tuple[str, str, int, int]:
        return (
            self.workload,
            self.run_kind,
            self.expected_worker_count,
            self.expected_batch_count,
        )


@dataclass(frozen=True, slots=True)
class ConfigurationRequirements:
    argon2_parameters: Argon2Parameters | None = None
    expected_memory_per_worker_mib: Decimal | None = None
    estimated_memory_per_worker_mib: Decimal | None = None
    minimum_available_memory_reserve_mib: Decimal | None = None
    requested_sampling_interval_seconds: Decimal | None = None
    configured_recovery_interval_seconds: Decimal | None = None
    require_uniform_control_configuration: bool = True

    def __post_init__(self) -> None:
        if (
            self.argon2_parameters is not None
            and not isinstance(self.argon2_parameters, Argon2Parameters)
        ):
            raise DatasetValidationError(
                "Argon2 requirements must be Argon2Parameters or None",
                field="argon2_parameters",
            )
        if self.argon2_parameters is not None:
            if (
                self.argon2_parameters.algorithm_type is not None
                and (
                    not isinstance(
                        self.argon2_parameters.algorithm_type,
                        str,
                    )
                    or not self.argon2_parameters.algorithm_type.strip()
                )
            ):
                raise DatasetValidationError(
                    "Argon2 algorithm type must be nonempty text",
                    field="argon2_parameters.algorithm_type",
                )
            for field_name in (
                "time_cost",
                "memory_cost_kib",
                "parallelism",
                "hash_length",
                "salt_length",
            ):
                value = getattr(self.argon2_parameters, field_name)
                if value is not None and (type(value) is not int or value <= 0):
                    raise DatasetValidationError(
                        "Argon2 requirement must be a positive integer",
                        field=f"argon2_parameters.{field_name}",
                    )
        for field_name in (
            "expected_memory_per_worker_mib",
            "estimated_memory_per_worker_mib",
            "minimum_available_memory_reserve_mib",
            "requested_sampling_interval_seconds",
            "configured_recovery_interval_seconds",
        ):
            value = getattr(self, field_name)
            if value is not None and (
                not isinstance(value, Decimal) or not value.is_finite()
            ):
                raise DatasetValidationError(
                    "configuration requirement must be a finite Decimal",
                    field=field_name,
                )
        for field_name in (
            "expected_memory_per_worker_mib",
            "estimated_memory_per_worker_mib",
            "requested_sampling_interval_seconds",
        ):
            value = getattr(self, field_name)
            if value is not None and value <= 0:
                raise DatasetValidationError(
                    "configuration requirement must be positive",
                    field=field_name,
                )
        for field_name in (
            "minimum_available_memory_reserve_mib",
            "configured_recovery_interval_seconds",
        ):
            value = getattr(self, field_name)
            if value is not None and value < 0:
                raise DatasetValidationError(
                    "configuration requirement must be nonnegative",
                    field=field_name,
                )
        if type(self.require_uniform_control_configuration) is not bool:
            raise DatasetValidationError(
                "uniform-configuration policy must be a boolean",
                field="require_uniform_control_configuration",
            )


_ENVIRONMENT_COMPARISON_FIELDS: Final = (
    "python_version",
    "operating_system",
    "machine_architecture",
    "logical_cpu_count",
    "available_cpu_count",
    "total_host_memory_mib",
    "available_host_memory_before_execution_mib",
    "package_versions",
)


@dataclass(frozen=True, slots=True)
class EnvironmentCompatibilityPolicy:
    """Differences warn by default; named fields can instead be required equal."""

    require_identical_fields: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        fields = tuple(self.require_identical_fields)
        object.__setattr__(self, "require_identical_fields", fields)
        if any(not isinstance(item, str) for item in fields):
            raise DatasetValidationError(
                "environment field names must be text",
                field="require_identical_fields",
            )
        unknown = set(fields).difference(_ENVIRONMENT_COMPARISON_FIELDS)
        if unknown:
            raise DatasetValidationError(
                f"unknown environment field(s): {', '.join(sorted(unknown))}",
                field="require_identical_fields",
            )
        if len(set(fields)) != len(fields):
            raise DatasetValidationError(
                "environment compatibility fields must be unique",
                field="require_identical_fields",
            )


@dataclass(frozen=True, slots=True)
class CompletenessPolicy:
    require_all_expected_scenarios: bool = True
    reject_unexpected_scenarios: bool = True

    def __post_init__(self) -> None:
        if type(self.require_all_expected_scenarios) is not bool:
            raise DatasetValidationError(
                "completeness option must be a boolean",
                field="require_all_expected_scenarios",
            )
        if type(self.reject_unexpected_scenarios) is not bool:
            raise DatasetValidationError(
                "completeness option must be a boolean",
                field="reject_unexpected_scenarios",
            )


@dataclass(frozen=True, slots=True)
class DatasetEvidenceNote:
    origin: str
    message: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.origin, str)
            or not self.origin.strip()
            or not isinstance(self.message, str)
            or not self.message.strip()
        ):
            raise DatasetValidationError(
                "evidence note origin and message must not be empty",
                field="evidence_notes",
            )


@dataclass(frozen=True, slots=True)
class DatasetValidationWarning:
    code: str
    message: str
    origin: str
    field: str | None = None
    experiment_identifiers: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "experiment_identifiers",
            tuple(self.experiment_identifiers),
        )


@dataclass(frozen=True, slots=True)
class DatasetSpec:
    dataset_identifier: str
    expected_scenarios: tuple[ExperimentScenario, ...]
    configuration_requirements: ConfigurationRequirements = (
        ConfigurationRequirements()
    )
    completeness_policy: CompletenessPolicy = CompletenessPolicy()
    environment_compatibility_policy: EnvironmentCompatibilityPolicy = (
        EnvironmentCompatibilityPolicy()
    )
    external_evidence_notes: tuple[DatasetEvidenceNote, ...] = ()

    def __post_init__(self) -> None:
        try:
            scenarios = tuple(self.expected_scenarios)
            notes = tuple(self.external_evidence_notes)
        except TypeError as exc:
            raise DatasetValidationError(
                "scenarios and evidence notes must be iterable",
                dataset_identifier=(
                    self.dataset_identifier
                    if isinstance(self.dataset_identifier, str)
                    else None
                ),
                field="expected_scenarios",
            ) from exc
        object.__setattr__(self, "expected_scenarios", scenarios)
        object.__setattr__(self, "external_evidence_notes", notes)
        if (
            not isinstance(self.dataset_identifier, str)
            or not self.dataset_identifier.strip()
        ):
            raise DatasetValidationError(
                "dataset identifier must not be empty",
                field="dataset_identifier",
            )
        if not scenarios:
            raise DatasetValidationError(
                "dataset specification must contain at least one scenario",
                dataset_identifier=self.dataset_identifier,
                field="expected_scenarios",
            )
        if any(not isinstance(item, ExperimentScenario) for item in scenarios):
            raise DatasetValidationError(
                "expected scenarios must be ExperimentScenario instances",
                dataset_identifier=self.dataset_identifier,
                field="expected_scenarios",
            )
        identifiers = [item.experiment_identifier for item in scenarios]
        if len(set(identifiers)) != len(identifiers):
            raise DatasetValidationError(
                "scenario identifiers must be unique",
                dataset_identifier=self.dataset_identifier,
                field="experiment_identifier",
            )
        scenario_keys = [item.scenario_key for item in scenarios]
        if len(set(scenario_keys)) != len(scenario_keys):
            raise DatasetValidationError(
                "scenario configurations must be unique",
                dataset_identifier=self.dataset_identifier,
                field="scenario_key",
            )
        if not isinstance(
            self.configuration_requirements,
            ConfigurationRequirements,
        ):
            raise DatasetValidationError(
                "configuration_requirements has an invalid type",
                dataset_identifier=self.dataset_identifier,
                field="configuration_requirements",
            )
        if not isinstance(self.completeness_policy, CompletenessPolicy):
            raise DatasetValidationError(
                "completeness_policy has an invalid type",
                dataset_identifier=self.dataset_identifier,
                field="completeness_policy",
            )
        if not isinstance(
            self.environment_compatibility_policy,
            EnvironmentCompatibilityPolicy,
        ):
            raise DatasetValidationError(
                "environment_compatibility_policy has an invalid type",
                dataset_identifier=self.dataset_identifier,
                field="environment_compatibility_policy",
            )
        if any(not isinstance(note, DatasetEvidenceNote) for note in notes):
            raise DatasetValidationError(
                "external evidence notes must be DatasetEvidenceNote instances",
                dataset_identifier=self.dataset_identifier,
                field="external_evidence_notes",
            )


@dataclass(frozen=True, slots=True)
class ValidatedExperiment:
    experiment_identifier: str | None
    record: ExperimentRecord


@dataclass(frozen=True, slots=True)
class ValidatedExperimentDataset:
    dataset_identifier: str
    experiments: tuple[ValidatedExperiment, ...]
    warnings: tuple[DatasetValidationWarning, ...] = ()
    evidence_notes: tuple[DatasetEvidenceNote, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "experiments", tuple(self.experiments))
        object.__setattr__(self, "warnings", tuple(self.warnings))
        object.__setattr__(self, "evidence_notes", tuple(self.evidence_notes))

    @property
    def experiment_count(self) -> int:
        return len(self.experiments)

    @property
    def total_batch_count(self) -> int:
        return sum(
            experiment.record.summary.completed_batch_count
            for experiment in self.experiments
        )

    @property
    def total_completed_operations(self) -> int:
        return sum(
            experiment.record.summary.completed_operation_count
            for experiment in self.experiments
        )

    @property
    def total_hashing_operations(self) -> int:
        return sum(
            experiment.record.summary.completed_operation_count
            for experiment in self.experiments
            if _normalize_workload(experiment.record.config.workload) == "hashing"
        )

    @property
    def total_verification_operations(self) -> int:
        return sum(
            experiment.record.summary.completed_operation_count
            for experiment in self.experiments
            if _normalize_workload(experiment.record.config.workload)
            == "verification"
        )

    @property
    def total_memory_samples(self) -> int:
        return sum(
            experiment.record.summary.total_memory_sample_count
            for experiment in self.experiments
        )

    @property
    def concurrent_experiments(self) -> tuple[ValidatedExperiment, ...]:
        return tuple(
            experiment
            for experiment in self.experiments
            if experiment.record.config.run_kind == "concurrent"
        )

    @property
    def sustained_experiments(self) -> tuple[ValidatedExperiment, ...]:
        return tuple(
            experiment
            for experiment in self.experiments
            if experiment.record.config.run_kind == "sustained"
        )


@dataclass(frozen=True, slots=True)
class MemoryPredictionModel:
    model_identifier: str
    description: str
    coefficient_mib_per_worker: Decimal
    coefficient_derivation_method: str

    def __post_init__(self) -> None:
        if not self.model_identifier.strip() or not self.description.strip():
            raise ValueError("model identifier and description must not be empty")
        if not self.coefficient_derivation_method.strip():
            raise ValueError("coefficient derivation method must not be empty")
        _require_finite_decimal(
            self.coefficient_mib_per_worker,
            "coefficient_mib_per_worker",
        )
        if self.coefficient_mib_per_worker < 0:
            raise ValueError("memory coefficient must be nonnegative")


@dataclass(frozen=True, slots=True)
class MemoryPredictionObservation:
    model_identifier: str
    experiment_identifier: str
    workload: str
    run_kind: str
    observation_level: Literal["experiment_mean", "batch"]
    worker_count: int
    observed_incremental_rss_mib: Decimal
    predicted_incremental_rss_mib: Decimal
    batch_number: int | None = None
    numeric_measurements_are_rounded_report_values: bool = True

    def __post_init__(self) -> None:
        if not self.model_identifier.strip() or not self.experiment_identifier.strip():
            raise ValueError("model and experiment identifiers must not be empty")
        if self.workload not in {"hashing", "verification"}:
            raise ValueError("observation workload is unsupported")
        if self.run_kind not in {"concurrent", "sustained"}:
            raise ValueError("observation run kind is unsupported")
        if self.observation_level not in {"experiment_mean", "batch"}:
            raise ValueError("observation level is unsupported")
        if type(self.worker_count) is not int or self.worker_count <= 0:
            raise ValueError("observation worker count must be positive")
        if self.observation_level == "batch":
            if type(self.batch_number) is not int or self.batch_number <= 0:
                raise ValueError("batch observations require a positive batch number")
        elif self.batch_number is not None:
            raise ValueError("experiment-mean observations cannot have a batch number")
        _require_finite_decimal(
            self.observed_incremental_rss_mib,
            "observed_incremental_rss_mib",
        )
        _require_finite_decimal(
            self.predicted_incremental_rss_mib,
            "predicted_incremental_rss_mib",
        )
        if (
            self.observed_incremental_rss_mib < 0
            or self.predicted_incremental_rss_mib < 0
        ):
            raise ValueError("observed and predicted memory must be nonnegative")
        if type(self.numeric_measurements_are_rounded_report_values) is not bool:
            raise ValueError("measurement provenance flag must be a boolean")

    @property
    def signed_prediction_error_mib(self) -> Decimal:
        with _decimal_calculation_context():
            return (
                self.observed_incremental_rss_mib
                - self.predicted_incremental_rss_mib
            )

    @property
    def absolute_prediction_error_mib(self) -> Decimal:
        return abs(self.signed_prediction_error_mib)

    @property
    def expected_denominator_percentage_error(self) -> Decimal | None:
        if self.predicted_incremental_rss_mib == 0:
            return None
        with _decimal_calculation_context():
            return (
                self.absolute_prediction_error_mib
                / self.predicted_incremental_rss_mib
                * Decimal(100)
            )

    @property
    def observed_denominator_absolute_percentage_error(
        self,
    ) -> Decimal | None:
        if self.observed_incremental_rss_mib == 0:
            return None
        with _decimal_calculation_context():
            return (
                self.absolute_prediction_error_mib
                / abs(self.observed_incremental_rss_mib)
                * Decimal(100)
            )


@dataclass(frozen=True, slots=True)
class PredictionErrorStatistics:
    observation_count: int
    expected_denominator_percentage_observation_count: int
    undefined_expected_denominator_percentage_count: int
    conventional_mape_observation_count: int
    undefined_conventional_mape_count: int
    mean_signed_error_mib: Decimal
    mean_absolute_error_mib: Decimal
    root_mean_squared_error_mib: Decimal
    mean_expected_denominator_percentage_error: Decimal | None
    conventional_mape: Decimal | None
    minimum_signed_error_mib: Decimal
    maximum_signed_error_mib: Decimal
    maximum_absolute_error_mib: Decimal
    underprediction_count: int
    overprediction_count: int
    exact_prediction_count: int


@dataclass(frozen=True, slots=True)
class EmpiricalMemoryRatioObservation:
    experiment_identifier: str
    workload: str
    run_kind: str
    worker_count: int
    observed_mean_incremental_rss_mib: Decimal
    observed_memory_per_worker_mib: Decimal
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class EmpiricalMemoryEstimate:
    coefficient_mib_per_worker: Decimal
    hashing_coefficient_mib_per_worker: Decimal | None
    verification_coefficient_mib_per_worker: Decimal | None
    observation_count: int
    hashing_observation_count: int
    verification_observation_count: int
    experiment_ratios: tuple[EmpiricalMemoryRatioObservation, ...]
    minimum_ratio_mib_per_worker: Decimal
    maximum_ratio_mib_per_worker: Decimal
    median_ratio_mib_per_worker: Decimal
    population_standard_deviation_mib_per_worker: Decimal
    coefficient_derivation_method: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "experiment_ratios", tuple(self.experiment_ratios))


@dataclass(frozen=True, slots=True)
class MemoryModelEvaluation:
    model: MemoryPredictionModel
    evaluation_group: Literal[
        "concurrent_experiment",
        "concurrent_batch",
        "sustained_experiment",
        "sustained_batch",
    ]
    observations: tuple[MemoryPredictionObservation, ...]
    error_statistics: PredictionErrorStatistics
    evaluation_design: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))


@dataclass(frozen=True, slots=True)
class ComparativeMemoryPredictionAnalysis:
    dataset_identifier: str
    theoretical_model: MemoryPredictionModel
    empirical_model: MemoryPredictionModel
    planning_model: MemoryPredictionModel
    empirical_estimate: EmpiricalMemoryEstimate
    evaluations: tuple[MemoryModelEvaluation, ...]
    planning_allowance_mib: Decimal
    planning_allowance_percentage: Decimal | None
    calculation_precision: int
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "evaluations", tuple(self.evaluations))
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )

    def evaluations_for(
        self,
        group: Literal[
            "concurrent_experiment",
            "concurrent_batch",
            "sustained_experiment",
            "sustained_batch",
        ],
    ) -> tuple[MemoryModelEvaluation, ...]:
        return tuple(
            evaluation
            for evaluation in self.evaluations
            if evaluation.evaluation_group == group
        )


@dataclass(frozen=True, slots=True)
class RegressionObservation:
    """One experiment-level datum; zero workers is valid only for generic fit edge cases."""

    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    observed_mean_incremental_rss_mib: Decimal
    numeric_measurements_are_rounded_report_values: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.experiment_identifier, str) or not self.experiment_identifier.strip():
            raise ValueError("experiment_identifier must not be empty")
        if (
            not isinstance(self.workload, str)
            or self.workload not in {"hashing", "verification"}
        ):
            raise ValueError("regression workload must be hashing or verification")
        if type(self.worker_count) is not int or self.worker_count < 0:
            raise ValueError("worker_count must be a nonnegative integer")
        _require_finite_decimal(
            self.observed_mean_incremental_rss_mib,
            "observed_mean_incremental_rss_mib",
        )
        if self.observed_mean_incremental_rss_mib < 0:
            raise ValueError("observed memory must be nonnegative")
        if type(self.numeric_measurements_are_rounded_report_values) is not bool:
            raise ValueError("measurement provenance flag must be a boolean")


@dataclass(frozen=True, slots=True)
class RegressionPrediction:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    observed_mean_incremental_rss_mib: Decimal
    predicted_incremental_rss_mib: Decimal
    residual_mib: Decimal
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class LinearRegressionResult:
    regression_method: Literal["ordinary_least_squares", "through_origin"]
    observation_count: int
    slope_mib_per_worker: Decimal
    intercept_mib: Decimal
    sum_squared_errors_mib_squared: Decimal
    r_squared: Decimal | None
    r_squared_status: Literal[
        "defined",
        "undefined_zero_dependent_variance",
        "not_reported_for_through_origin",
    ]
    mean_absolute_error_mib: Decimal
    root_mean_squared_error_mib: Decimal
    maximum_absolute_residual_mib: Decimal
    predictions: tuple[RegressionPrediction, ...]
    fitting_methodology: str
    numeric_measurements_are_rounded_report_values: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "predictions", tuple(self.predictions))


@dataclass(frozen=True, slots=True)
class MemoryModelComparison:
    model_identifier: str
    model_label: str
    observation_count: int
    slope_mib_per_worker: Decimal
    intercept_mib: Decimal
    sum_squared_errors_mib_squared: Decimal
    mean_absolute_error_mib: Decimal
    root_mean_squared_error_mib: Decimal
    maximum_absolute_residual_mib: Decimal
    evaluation_design: str
    fitting_methodology: str
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class MemoryScalingPoint:
    experiment_identifier: str
    worker_count: int
    observed_mean_incremental_rss_mib: Decimal
    observed_scaling_relative_to_one_worker: Decimal | None
    theoretical_scaling_relative_to_one_worker: Decimal
    observed_memory_per_worker_mib: Decimal
    previous_worker_count: int | None
    marginal_memory_increase_mib: Decimal | None
    marginal_memory_increase_per_additional_worker_mib: Decimal | None
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class MemoryScalingAnalysis:
    """Cohort regressions and comparisons; combined cohorts have no single baseline."""

    cohort: Literal["hashing", "verification", "combined"]
    observations: tuple[RegressionObservation, ...]
    scaling_points: tuple[MemoryScalingPoint, ...]
    ordinary_least_squares: LinearRegressionResult
    through_origin: LinearRegressionResult
    model_comparisons: tuple[MemoryModelComparison, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(self, "scaling_points", tuple(self.scaling_points))
        object.__setattr__(
            self,
            "model_comparisons",
            tuple(self.model_comparisons),
        )


@dataclass(frozen=True, slots=True)
class ComparativeMemoryScalingAnalysis:
    dataset_identifier: str
    hashing: MemoryScalingAnalysis
    verification: MemoryScalingAnalysis
    combined: MemoryScalingAnalysis
    calculation_precision: int
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )


@dataclass(frozen=True, slots=True)
class MetricComparison:
    metric_name: str
    unit: str
    hashing_value: Decimal | None
    verification_value: Decimal | None
    signed_difference: Decimal | None
    absolute_difference: Decimal | None
    relative_difference_percentage: Decimal | None
    verification_to_hashing_ratio: Decimal | None
    hashing_observation_count: int
    verification_observation_count: int
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class WorkloadComparison:
    run_kind: Literal["concurrent", "sustained"]
    worker_count: int
    batch_count: int
    hashing_experiment_identifier: str
    verification_experiment_identifier: str
    hashing_source_filename: str
    verification_source_filename: str
    hashing_observation_count: int
    verification_observation_count: int
    hashing_memory_sample_count: int
    verification_memory_sample_count: int
    metrics: tuple[MetricComparison, ...]
    numeric_measurements_are_rounded_report_values: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "metrics", tuple(self.metrics))

    def metric(self, metric_name: str) -> MetricComparison:
        matches = tuple(
            metric
            for metric in self.metrics
            if metric.metric_name == metric_name
        )
        if len(matches) != 1:
            raise KeyError(
                f"expected one metric named {metric_name!r}, found {len(matches)}"
            )
        return matches[0]


@dataclass(frozen=True, slots=True)
class ComparativeWorkloadAnalysis:
    dataset_identifier: str
    concurrent_comparisons: tuple[WorkloadComparison, ...]
    sustained_comparison: WorkloadComparison
    calculation_precision: int
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "concurrent_comparisons",
            tuple(self.concurrent_comparisons),
        )
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )


@dataclass(frozen=True, slots=True)
class ResourceEfficiencyAnalysis:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    aggregate_active_throughput_ops_per_second: Decimal
    mean_incremental_rss_mib: Decimal
    incremental_rss_gib: Decimal
    operations_per_second_per_mib: Decimal | None
    operations_per_second_per_gib: Decimal | None
    relative_efficiency_to_one_worker: Decimal | None
    efficiency_change_from_one_worker_percentage: Decimal | None
    numeric_measurements_are_rounded_report_values: bool
    interpretation_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )


@dataclass(frozen=True, slots=True)
class ComputationalScalingPoint:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    aggregate_active_throughput_ops_per_second: Decimal
    mean_batch_duration_ms: Decimal
    p95_batch_duration_ms: Decimal
    p99_batch_duration_ms: Decimal
    mean_incremental_rss_mib: Decimal
    speedup: Decimal | None
    scaling_efficiency_percentage: Decimal | None
    ideal_linear_throughput_ops_per_second: Decimal
    signed_throughput_difference_ops_per_second: Decimal
    relative_throughput_difference_percentage: Decimal | None
    mean_duration_ratio_to_one_worker: Decimal | None
    mean_duration_inflation_percentage: Decimal | None
    p95_duration_ratio_to_one_worker: Decimal | None
    p95_duration_inflation_percentage: Decimal | None
    p99_duration_ratio_to_one_worker: Decimal | None
    p99_duration_inflation_percentage: Decimal | None
    resource_efficiency: ResourceEfficiencyAnalysis
    numeric_measurements_are_rounded_report_values: bool
    interpretation_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )


@dataclass(frozen=True, slots=True)
class MarginalThroughputAnalysis:
    workload: Literal["hashing", "verification"]
    previous_experiment_identifier: str
    experiment_identifier: str
    previous_worker_count: int
    worker_count: int
    additional_workers: int
    previous_aggregate_active_throughput_ops_per_second: Decimal
    aggregate_active_throughput_ops_per_second: Decimal
    additional_throughput_ops_per_second: Decimal
    relative_throughput_improvement_percentage: Decimal | None
    additional_throughput_per_added_worker_ops_per_second: Decimal
    previous_mean_incremental_rss_mib: Decimal
    mean_incremental_rss_mib: Decimal
    additional_memory_mib: Decimal
    additional_throughput_per_additional_gib_ops_per_second: Decimal | None
    marginal_memory_status: Literal["positive", "zero", "negative"]
    marginal_memory_efficiency_limitation: str | None
    previous_mean_batch_duration_ms: Decimal
    mean_batch_duration_ms: Decimal
    relative_mean_batch_duration_change_percentage: Decimal | None
    numeric_measurements_are_rounded_report_values: bool
    interpretation_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )


@dataclass(frozen=True, slots=True)
class WorkloadComputationalScaling:
    workload: Literal["hashing", "verification"]
    points: tuple[ComputationalScalingPoint, ...]
    marginal_analyses: tuple[MarginalThroughputAnalysis, ...]
    highest_throughput_experiment_identifier: str
    highest_throughput_worker_count: int
    highest_throughput_ops_per_second: Decimal
    highest_memory_efficiency_experiment_identifier: str | None
    highest_memory_efficiency_worker_count: int | None
    highest_memory_efficiency_ops_per_second_per_gib: Decimal | None
    largest_marginal_throughput_gain: MarginalThroughputAnalysis | None
    marginal_percentage_gains_decline_monotonically: bool | None
    marginal_absolute_gains_decline_monotonically: bool | None
    scaling_efficiency_declines_monotonically: bool | None
    mean_batch_duration_increases_monotonically: bool | None
    has_apparent_superlinear_speedup: bool
    numeric_measurements_are_rounded_report_values: bool
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "points", tuple(self.points))
        object.__setattr__(
            self,
            "marginal_analyses",
            tuple(self.marginal_analyses),
        )
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )


@dataclass(frozen=True, slots=True)
class ComparativeComputationalScalingAnalysis:
    dataset_identifier: str
    hashing: WorkloadComputationalScaling
    verification: WorkloadComputationalScaling
    calculation_precision: int
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )


@dataclass(frozen=True, slots=True)
class MemoryTrendObservation:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    batch_number: int
    measurement_name: str
    unit: str
    value: Decimal
    numeric_measurements_are_rounded_report_values: bool


@dataclass(frozen=True, slots=True)
class MemoryDriftStatistics:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    measurement_name: str
    unit: str
    observation_count: int
    first_batch_number: int
    last_batch_number: int
    first_value: Decimal
    last_value: Decimal
    signed_net_change: Decimal
    relative_net_change_percentage: Decimal | None
    minimum: Decimal
    maximum: Decimal
    value_range: Decimal
    mean: Decimal
    median: Decimal
    population_standard_deviation: Decimal
    regression_slope_per_batch: Decimal
    regression_intercept: Decimal
    sum_squared_errors: Decimal
    root_mean_squared_error: Decimal
    r_squared: Decimal | None
    r_squared_status: Literal[
        "defined",
        "undefined_zero_dependent_variance",
    ]
    observations: tuple[MemoryTrendObservation, ...]
    regression_methodology: str
    numeric_measurements_are_rounded_report_values: bool
    interpretation_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )


@dataclass(frozen=True, slots=True)
class RollingWindowObservation:
    start_batch_number: int
    end_batch_number: int
    mean: Decimal


@dataclass(frozen=True, slots=True)
class RollingMemoryStatistics:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    measurement_name: str
    unit: str
    observation_count: int
    window_size: int
    windows: tuple[RollingWindowObservation, ...]
    availability_status: Literal[
        "available",
        "unavailable_window_exceeds_observations",
    ]
    explanation: str | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "windows", tuple(self.windows))

    @property
    def rolling_means(self) -> tuple[Decimal, ...]:
        return tuple(window.mean for window in self.windows)


@dataclass(frozen=True, slots=True)
class MemoryWindowComparison:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    measurement_name: str
    unit: str
    window_size: int
    first_window_mean: Decimal | None
    last_window_mean: Decimal | None
    signed_difference: Decimal | None
    relative_difference_percentage: Decimal | None
    availability_status: Literal[
        "available",
        "unavailable_window_exceeds_observations",
    ]
    explanation: str | None


@dataclass(frozen=True, slots=True)
class MemoryRecoveryAnalysis:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    observation_count: int
    batch_numbers: tuple[int, ...]
    observed_rss_reductions_mib: tuple[Decimal, ...]
    recovery_percentages: tuple[Decimal | None, ...]
    minimum_recovery_percentage: Decimal | None
    maximum_recovery_percentage: Decimal | None
    mean_recovery_percentage: Decimal | None
    above_100_batch_numbers: tuple[int, ...]
    undefined_batch_numbers: tuple[int, ...]
    numeric_measurements_are_rounded_report_values: bool
    interpretation_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "batch_numbers", tuple(self.batch_numbers))
        object.__setattr__(
            self,
            "observed_rss_reductions_mib",
            tuple(self.observed_rss_reductions_mib),
        )
        object.__setattr__(
            self,
            "recovery_percentages",
            tuple(self.recovery_percentages),
        )
        object.__setattr__(
            self,
            "above_100_batch_numbers",
            tuple(self.above_100_batch_numbers),
        )
        object.__setattr__(
            self,
            "undefined_batch_numbers",
            tuple(self.undefined_batch_numbers),
        )
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )


@dataclass(frozen=True, slots=True)
class AnomalyObservation:
    observation_index: int
    observed_value: Decimal
    modified_z_score: Decimal | None
    classification: Literal[
        "anomaly",
        "not_flagged",
        "deviation_mad_unavailable",
        "scoring_unavailable",
    ]
    reason: str
    experiment_identifier: str | None = None
    workload: Literal["hashing", "verification"] | None = None
    measurement_name: str | None = None
    unit: str | None = None
    batch_number: int | None = None


@dataclass(frozen=True, slots=True)
class AnomalyDetectionResult:
    method: str
    threshold: Decimal
    observation_count: int
    median: Decimal
    median_absolute_deviation: Decimal
    scoring_status: Literal["available", "unavailable_zero_mad"]
    observations: tuple[AnomalyObservation, ...]
    flagged_observations: tuple[AnomalyObservation, ...]
    deviation_observations: tuple[AnomalyObservation, ...]
    experiment_identifier: str | None = None
    workload: Literal["hashing", "verification"] | None = None
    measurement_name: str | None = None
    unit: str | None = None
    numeric_measurements_are_rounded_report_values: bool | None = None
    interpretation_limitations: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        object.__setattr__(self, "observations", tuple(self.observations))
        object.__setattr__(
            self,
            "flagged_observations",
            tuple(self.flagged_observations),
        )
        object.__setattr__(
            self,
            "deviation_observations",
            tuple(self.deviation_observations),
        )
        object.__setattr__(
            self,
            "interpretation_limitations",
            tuple(self.interpretation_limitations),
        )

    @property
    def flagged_observation_count(self) -> int:
        return len(self.flagged_observations)

    @property
    def flagged_batch_numbers(self) -> tuple[int, ...]:
        return tuple(
            item.batch_number
            for item in self.flagged_observations
            if item.batch_number is not None
        )


@dataclass(frozen=True, slots=True)
class AdjacentBatchChange:
    start_batch_number: int
    end_batch_number: int
    signed_change: Decimal


@dataclass(frozen=True, slots=True)
class AdjacentMemoryChangeAnalysis:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    measurement_name: str
    unit: str
    observation_count: int
    changes: tuple[AdjacentBatchChange, ...]
    largest_increase: AdjacentBatchChange | None
    largest_decrease: AdjacentBatchChange | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "changes", tuple(self.changes))


@dataclass(frozen=True, slots=True)
class SustainedWorkloadAnalysis:
    experiment_identifier: str
    workload: Literal["hashing", "verification"]
    worker_count: int
    batch_count: int
    reported_experiment_summary: ExperimentSummary
    observations: tuple[MemoryTrendObservation, ...]
    memory_drift_statistics: tuple[MemoryDriftStatistics, ...]
    rolling_statistics: tuple[RollingMemoryStatistics, ...]
    early_late_comparisons: tuple[MemoryWindowComparison, ...]
    recovery_analysis: MemoryRecoveryAnalysis
    anomaly_results: tuple[AnomalyDetectionResult, ...]
    adjacent_change_analyses: tuple[AdjacentMemoryChangeAnalysis, ...]
    numeric_measurements_are_rounded_report_values: bool
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        for field_name in (
            "observations",
            "memory_drift_statistics",
            "rolling_statistics",
            "early_late_comparisons",
            "anomaly_results",
            "adjacent_change_analyses",
            "methodological_notes",
        ):
            object.__setattr__(self, field_name, tuple(getattr(self, field_name)))


@dataclass(frozen=True, slots=True)
class ComparativeSustainedMemoryAnalysis:
    dataset_identifier: str
    hashing: SustainedWorkloadAnalysis
    verification: SustainedWorkloadAnalysis
    rolling_window_size: int
    anomaly_threshold: Decimal
    calculation_precision: int
    methodological_notes: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "methodological_notes",
            tuple(self.methodological_notes),
        )


@dataclass(frozen=True, slots=True)
class ComparativeAnalysisConfiguration:
    planning_memory_per_worker_mib: Decimal
    planning_coefficient_derivation_method: str
    rolling_window_size: int
    anomaly_threshold: Decimal
    calculation_precision: int
    rounding_mode: str


@dataclass(frozen=True, slots=True)
class ComparativePasswordMemoryAnalysis:
    dataset: ValidatedExperimentDataset
    memory_prediction_analysis: ComparativeMemoryPredictionAnalysis
    memory_scaling_analysis: ComparativeMemoryScalingAnalysis
    workload_comparison_analysis: ComparativeWorkloadAnalysis
    computational_scaling_analysis: ComparativeComputationalScalingAnalysis
    sustained_memory_analysis: ComparativeSustainedMemoryAnalysis
    anomaly_screening: tuple[AnomalyDetectionResult, ...]
    analysis_configuration: ComparativeAnalysisConfiguration
    evidence_limitations: tuple[str, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, "anomaly_screening", tuple(self.anomaly_screening))
        object.__setattr__(
            self,
            "evidence_limitations",
            tuple(self.evidence_limitations),
        )


@dataclass(frozen=True, slots=True)
class _Section:
    name: str
    lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class _ParsedMetadataConfig:
    expected_memory_per_worker_mib: Decimal
    estimated_memory_per_worker_mib: Decimal
    minimum_available_memory_reserve_mib: Decimal
    requested_sampling_interval_seconds: Decimal
    configured_recovery_interval_seconds: Decimal | None
    argon2_parameters: Argon2Parameters
    recovery_interval_note: str | None


def parse_legacy_report_text(
    text: str,
    *,
    source_path: Path,
) -> ExperimentRecord:
    """Parse one report in the observed unversioned legacy text format."""

    source_path = Path(source_path)
    if not isinstance(text, str):
        raise LegacyReportParseError(
            "report contents must be text",
            source_path=source_path,
            section="report",
            field="contents",
        )

    lines = text.splitlines()
    first_content = next((line.strip() for line in lines if line.strip()), "")
    if first_content != _REPORT_TITLE:
        raise LegacyReportParseError(
            "unsupported report title or format",
            source_path=source_path,
            section="report",
            field="title",
        )

    filename_config = _classify_filename(source_path)
    sections = {
        name: _find_section(lines, heading, source_path)
        for name, heading in _REQUIRED_SECTIONS
    }
    metadata = _find_metadata_section(lines, source_path)

    identity = sections["identification"]
    workload = _required_field(identity, "Workload", source_path)
    expected_workload = (
        "Password hashing"
        if filename_config[1] == "hashing"
        else "Password verification"
    )
    if workload != expected_workload:
        _error(
            source_path,
            "report identification disagrees with filename classification",
            section=identity.name,
            field="Workload",
        )

    worker_count = _parse_int(
        _required_field(identity, "Workers", source_path),
        source_path,
        identity.name,
        "Workers",
        minimum=1,
    )
    completed_batches = _parse_int(
        _required_field(identity, "Completed batches", source_path),
        source_path,
        identity.name,
        "Completed batches",
        minimum=1,
    )
    completed_operations = _parse_int(
        _required_field(identity, "Completed operations", source_path),
        source_path,
        identity.name,
        "Completed operations",
        minimum=1,
    )
    expected_run_kind, _, expected_workers, expected_batches = filename_config
    if worker_count != expected_workers:
        _error(
            source_path,
            f"report says {worker_count}, filename says {expected_workers}",
            section=identity.name,
            field="Workers",
        )
    if completed_batches != expected_batches:
        _error(
            source_path,
            (
                f"report says {completed_batches}, filename says "
                f"{expected_batches}"
            ),
            section=identity.name,
            field="Completed batches",
        )

    environment, metadata_config, cli_mode = _parse_metadata(
        metadata,
        source_path,
    )
    _validate_metadata_identity(
        metadata,
        source_path,
        workload=workload,
        workers=worker_count,
        batches=completed_batches,
        cli_mode=cli_mode,
    )
    config = ExperimentConfig(
        workload=workload,
        run_kind=expected_run_kind,
        worker_count=worker_count,
        configured_batch_count=completed_batches,
        expected_memory_per_worker_mib=(
            metadata_config.expected_memory_per_worker_mib
        ),
        estimated_memory_per_worker_mib=(
            metadata_config.estimated_memory_per_worker_mib
        ),
        minimum_available_memory_reserve_mib=(
            metadata_config.minimum_available_memory_reserve_mib
        ),
        requested_sampling_interval_seconds=(
            metadata_config.requested_sampling_interval_seconds
        ),
        configured_recovery_interval_seconds=(
            metadata_config.configured_recovery_interval_seconds
        ),
        argon2_parameters=metadata_config.argon2_parameters,
        reported_cli_mode=cli_mode,
        recovery_interval_note=metadata_config.recovery_interval_note,
    )
    batches = _parse_batch_table(
        sections["batch_details"],
        source_path,
        worker_count=worker_count,
    )
    summary = _parse_summary(
        sections,
        source_path,
        workload=workload,
        worker_count=worker_count,
        completed_batches=completed_batches,
        completed_operations=completed_operations,
        batches=batches,
        config=config,
    )
    provenance = ExperimentProvenance(
        source_filename=source_path.name,
        source_path=source_path,
        legacy_format_identifier=LEGACY_FORMAT_IDENTIFIER,
        numeric_measurements_are_rounded_report_values=True,
        experiment_classification_origin="source filename pattern",
        experiment_identifier=None,
        experiment_identifier_origin=None,
    )
    return ExperimentRecord(
        config=config,
        environment=environment,
        provenance=provenance,
        summary=summary,
        batches=batches,
    )


def parse_legacy_report(path: Path) -> ExperimentRecord:
    """Read and parse one legacy report as UTF-8."""

    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        raise LegacyReportParseError(
            f"could not read UTF-8 report: {exc}",
            source_path=path,
            section="file",
            field="source",
        ) from exc
    return parse_legacy_report_text(text, source_path=path)


_REQUIRED_SECTIONS: Final = (
    ("identification", "A. REPORT IDENTIFICATION"),
    ("rss_summary", "B. RSS MEMORY SUMMARY (MiB)"),
    ("batch_rss_statistics", "C. BATCH RSS STATISTICS (MiB)"),
    ("duration", "D. BATCH DURATION (ms)"),
    ("throughput", "E. THROUGHPUT (operations/second)"),
    ("prediction", "F. MEMORY PREDICTION (MiB)"),
    ("growth", "G. MEMORY GROWTH (MiB)"),
    ("sampling", "H. MEMORY SAMPLING QUALITY"),
    ("batch_details", "I. BATCH DETAILS (one row per batch)"),
)


def _classify_filename(
    source_path: Path,
) -> tuple[str, str, int, int]:
    match = _FILENAME_PATTERN.fullmatch(source_path.name)
    if match is None:
        _error(
            source_path,
            "filename does not match the supported legacy scenario pattern",
            section="filename classification",
            field="source filename",
        )
    assert match is not None
    return (
        match.group("run_kind"),
        match.group("workload"),
        int(match.group("workers")),
        int(match.group("batches")),
    )


def _find_section(
    lines: list[str],
    heading: str,
    source_path: Path,
) -> _Section:
    matches = [
        index
        for index, line in enumerate(lines)
        if line.strip() == heading
    ]
    if not matches:
        _error(
            source_path,
            "required section is missing",
            section=heading,
        )
    if len(matches) > 1:
        _error(
            source_path,
            "required section occurs more than once",
            section=heading,
        )

    start = matches[0] + 1
    end = len(lines)
    for index in range(start, len(lines)):
        stripped = lines[index].strip()
        if _LETTERED_SECTION_PATTERN.match(stripped):
            # A recognized or unknown lettered heading both terminates the
            # current historical section.  Unknown future-compatible headings
            # are not evidence of a malformed required section.
            end = index
            break
        if stripped in {
            "REPRODUCIBILITY METADATA",
            "CLI REPRODUCIBILITY METADATA",
        }:
            end = index
            break
    return _Section(heading, tuple(lines[start:end]))


def _find_metadata_section(
    lines: list[str],
    source_path: Path,
) -> _Section:
    heading = "CLI REPRODUCIBILITY METADATA"
    matches = [
        index
        for index, line in enumerate(lines)
        if line.strip() == heading
    ]
    if not matches:
        _error(
            source_path,
            "required metadata section is missing",
            section=heading,
        )
    if len(matches) > 1:
        _error(
            source_path,
            "metadata section occurs more than once",
            section=heading,
        )
    end = len(lines)
    for index in range(matches[0] + 1, len(lines)):
        if lines[index].strip() == "CONFIGURATION AND OBSERVATION NOTES":
            end = index
            break
    return _Section(heading, tuple(lines[matches[0] + 1 : end]))


def _field_matches(
    lines: tuple[str, ...],
    label: str,
) -> list[str]:
    pattern = re.compile(rf"^\s*{re.escape(label)}\s*:\s*(.*?)\s*$")
    return [
        match.group(1).strip()
        for line in lines
        if (match := pattern.match(line)) is not None
    ]


def _required_field(
    section: _Section,
    label: str,
    source_path: Path,
) -> str:
    values = _field_matches(section.lines, label)
    if not values:
        _error(
            source_path,
            "required field is missing",
            section=section.name,
            field=label,
        )
    if len(values) > 1:
        _error(
            source_path,
            "required field occurs more than once",
            section=section.name,
            field=label,
        )
    return values[0]


def _optional_field(
    section: _Section,
    label: str,
    source_path: Path,
) -> str | None:
    values = _field_matches(section.lines, label)
    if len(values) > 1:
        _error(
            source_path,
            "optional field occurs more than once",
            section=section.name,
            field=label,
        )
    return values[0] if values else None


def _error(
    source_path: Path,
    message: str,
    *,
    section: str | None = None,
    field: str | None = None,
) -> None:
    raise LegacyReportParseError(
        message,
        source_path=source_path,
        section=section,
        field=field,
    )


def _parse_decimal(
    value: str,
    source_path: Path,
    section: str,
    field: str,
    *,
    unit: str | None = None,
) -> Decimal:
    if value.casefold() in {"nan", "+nan", "-nan", "inf", "+inf", "-inf",
                            "infinity", "+infinity", "-infinity"}:
        _error(
            source_path,
            "numeric value must be finite",
            section=section,
            field=field,
        )
    parts = value.split()
    if unit is None:
        if len(parts) != 1:
            _error(
                source_path,
                f"expected a number without a unit, got {value!r}",
                section=section,
                field=field,
            )
        token = parts[0]
    elif unit == "%" and len(parts) == 1 and parts[0].endswith("%"):
        token = parts[0][:-1]
    else:
        if len(parts) != 2 or parts[1] != unit:
            _error(
                source_path,
                f"expected a number followed by {unit!r}, got {value!r}",
                section=section,
                field=field,
            )
        token = parts[0]

    if not (
        _NUMBER_PATTERN.fullmatch(token)
        or _SPECIAL_NUMBER_PATTERN.fullmatch(token)
    ):
        _error(
            source_path,
            f"malformed numeric value {token!r}",
            section=section,
            field=field,
        )
    try:
        parsed = Decimal(token)
    except InvalidOperation as exc:
        raise LegacyReportParseError(
            f"malformed numeric value {token!r}",
            source_path=source_path,
            section=section,
            field=field,
        ) from exc
    if not parsed.is_finite():
        _error(
            source_path,
            "numeric value must be finite",
            section=section,
            field=field,
        )
    return parsed


def _parse_optional_decimal(
    value: str | None,
    source_path: Path,
    section: str,
    field: str,
    *,
    unit: str | None = None,
) -> Decimal | None:
    if value is None or value.casefold() in _UNAVAILABLE:
        return None
    return _parse_decimal(value, source_path, section, field, unit=unit)


def _parse_int(
    value: str,
    source_path: Path,
    section: str,
    field: str,
    *,
    minimum: int,
) -> int:
    if not re.fullmatch(r"[+-]?[0-9]+", value):
        _error(
            source_path,
            f"expected an integer, got {value!r}",
            section=section,
            field=field,
        )
    parsed = int(value)
    if parsed < minimum:
        qualifier = "positive" if minimum == 1 else "nonnegative"
        _error(
            source_path,
            f"value must be {qualifier}",
            section=section,
            field=field,
        )
    return parsed


def _parse_optional_int(
    value: str | None,
    source_path: Path,
    section: str,
    field: str,
    *,
    minimum: int = 0,
) -> int | None:
    if value is None or value.casefold() in _UNAVAILABLE or value.casefold() == "none":
        return None
    return _parse_int(value, source_path, section, field, minimum=minimum)


def _parse_optional_memory(
    value: str | None,
    source_path: Path,
    field: str,
) -> Decimal | None:
    if value is None or value.casefold() in _UNAVAILABLE:
        return None
    parsed = _parse_decimal(
        value,
        source_path,
        "CLI REPRODUCIBILITY METADATA",
        field,
        unit="MiB",
    )
    if parsed < 0:
        _error(
            source_path,
            "memory value must be nonnegative",
            section="CLI REPRODUCIBILITY METADATA",
            field=field,
        )
    return parsed


def _parse_timestamp(
    value: str,
    source_path: Path,
    field: str,
) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LegacyReportParseError(
            f"invalid ISO-8601 timestamp {value!r}",
            source_path=source_path,
            section="CLI REPRODUCIBILITY METADATA",
            field=field,
        ) from exc
    if parsed.tzinfo is None or parsed.utcoffset() != timezone.utc.utcoffset(parsed):
        _error(
            source_path,
            "timestamp must include a UTC offset",
            section="CLI REPRODUCIBILITY METADATA",
            field=field,
        )
    return parsed.astimezone(timezone.utc)


def _parse_metadata(
    section: _Section,
    source_path: Path,
) -> tuple[EnvironmentMetadata, _ParsedMetadataConfig, str]:
    python_version = _required_field(section, "Python version", source_path)
    operating_system = _required_field(section, "Operating system", source_path)
    machine_architecture = _required_field(
        section,
        "Machine architecture",
        source_path,
    )
    logical_cpu_count = _parse_optional_int(
        _optional_field(section, "Logical CPU count", source_path),
        source_path,
        section.name,
        "Logical CPU count",
        minimum=1,
    )
    available_cpu_count = _parse_optional_int(
        _optional_field(section, "Available CPU count", source_path),
        source_path,
        section.name,
        "Available CPU count",
        minimum=1,
    )
    total_host_memory = _parse_optional_memory(
        _optional_field(section, "Total host memory", source_path),
        source_path,
        "Total host memory",
    )
    available_host_memory = _parse_optional_memory(
        _optional_field(
            section,
            "Available host memory before execution",
            source_path,
        ),
        source_path,
        "Available host memory before execution",
    )

    package_versions: list[tuple[str, str]] = []
    for label, package in (
        ("Argon2-cffi version", "argon2-cffi"),
        ("psutil version", "psutil"),
    ):
        value = _optional_field(section, label, source_path)
        if value is not None:
            package_versions.append((package, value))

    start = _parse_timestamp(
        _required_field(section, "UTC experiment start", source_path),
        source_path,
        "UTC experiment start",
    )
    completion = _parse_timestamp(
        _required_field(section, "UTC experiment completion", source_path),
        source_path,
        "UTC experiment completion",
    )
    if completion <= start:
        _error(
            source_path,
            "completion timestamp must be later than start timestamp",
            section=section.name,
            field="UTC experiment completion",
        )

    cli_mode = _required_field(section, "Actual workload mode", source_path)
    if cli_mode != "concurrent":
        _error(
            source_path,
            f"unsupported legacy CLI mode {cli_mode!r}",
            section=section.name,
            field="Actual workload mode",
        )

    expected_memory = _parse_decimal(
        _required_field(
            section,
            "Theoretical expected memory per worker",
            source_path,
        ),
        source_path,
        section.name,
        "Theoretical expected memory per worker",
        unit="MiB",
    )
    if expected_memory <= 0:
        _error(
            source_path,
            "expected memory per worker must be positive",
            section=section.name,
            field="Theoretical expected memory per worker",
        )

    safety_value = _required_field(
        section,
        "Advisory memory safety configuration",
        source_path,
    )
    safety_match = re.fullmatch(
        r"(.+?) MiB per worker plus (.+?) MiB "
        r"available-memory reserve",
        safety_value,
    )
    if safety_match is None:
        _error(
            source_path,
            f"unsupported advisory safety configuration {safety_value!r}",
            section=section.name,
            field="Advisory memory safety configuration",
        )
    estimated_memory = _parse_decimal(
        safety_match.group(1),
        source_path,
        section.name,
        "Estimated memory per worker",
    )
    reserve = _parse_decimal(
        safety_match.group(2),
        source_path,
        section.name,
        "Minimum available memory reserve",
    )
    if estimated_memory <= 0 or reserve < 0:
        _error(
            source_path,
            "safety estimate must be positive and reserve nonnegative",
            section=section.name,
            field="Advisory memory safety configuration",
        )

    sampling_value = _required_field(
        section,
        "Configured sampling interval",
        source_path,
    )
    sampling_match = re.fullmatch(r"(.+?) seconds", sampling_value)
    if sampling_match is None:
        _error(
            source_path,
            f"expected seconds, got {sampling_value!r}",
            section=section.name,
            field="Configured sampling interval",
        )
    sampling_interval = _parse_decimal(
        sampling_match.group(1),
        source_path,
        section.name,
        "Configured sampling interval",
    )
    if sampling_interval <= 0:
        _error(
            source_path,
            "sampling interval must be positive",
            section=section.name,
            field="Configured sampling interval",
        )

    recovery_value = _required_field(
        section,
        "Configured recovery interval",
        source_path,
    )
    recovery_note: str | None = None
    if recovery_value == "Not applicable for a single batch":
        recovery_interval = None
        recovery_note = recovery_value
    else:
        recovery_match = re.fullmatch(r"(.+?) seconds", recovery_value)
        if recovery_match is None:
            _error(
                source_path,
                f"expected seconds or an explicit not-applicable value, got {recovery_value!r}",
                section=section.name,
                field="Configured recovery interval",
            )
        recovery_interval = _parse_decimal(
            recovery_match.group(1),
            source_path,
            section.name,
            "Configured recovery interval",
        )
        if recovery_interval < 0:
            _error(
                source_path,
                "recovery interval must be nonnegative",
                section=section.name,
                field="Configured recovery interval",
            )

    argon2 = _parse_argon2_parameters(section, source_path)
    environment = EnvironmentMetadata(
        python_version=python_version,
        operating_system=operating_system,
        machine_architecture=machine_architecture,
        logical_cpu_count=logical_cpu_count,
        available_cpu_count=available_cpu_count,
        total_host_memory_mib=total_host_memory,
        available_host_memory_before_execution_mib=available_host_memory,
        package_versions=tuple(package_versions),
        experiment_start_utc=start,
        experiment_completion_utc=completion,
    )
    config = _ParsedMetadataConfig(
        expected_memory_per_worker_mib=expected_memory,
        estimated_memory_per_worker_mib=estimated_memory,
        minimum_available_memory_reserve_mib=reserve,
        requested_sampling_interval_seconds=sampling_interval,
        configured_recovery_interval_seconds=recovery_interval,
        argon2_parameters=argon2,
        recovery_interval_note=recovery_note,
    )
    return environment, config, cli_mode


def _parse_argon2_parameters(
    section: _Section,
    source_path: Path,
) -> Argon2Parameters:
    type_value = _optional_field(section, "Argon2 type", source_path)
    time_cost = _parse_optional_int(
        _optional_field(section, "Argon2 time cost", source_path),
        source_path,
        section.name,
        "Argon2 time cost",
    )
    memory_cost = _parse_optional_int(
        _optional_field(section, "Argon2 memory cost", source_path),
        source_path,
        section.name,
        "Argon2 memory cost",
        minimum=0,
    )
    parallelism = _parse_optional_int(
        _optional_field(section, "Argon2 parallelism", source_path),
        source_path,
        section.name,
        "Argon2 parallelism",
    )
    hash_length = _parse_optional_int(
        _optional_field(section, "Argon2 hash length", source_path),
        source_path,
        section.name,
        "Argon2 hash length",
    )
    salt_length = _parse_optional_int(
        _optional_field(section, "Argon2 salt length", source_path),
        source_path,
        section.name,
        "Argon2 salt length",
    )
    memory_mib_value = _optional_field(
        section,
        "Argon2 memory cost MiB",
        source_path,
    )
    memory_mib = _parse_optional_decimal(
        memory_mib_value,
        source_path,
        section.name,
        "Argon2 memory cost MiB",
    )

    if memory_mib is not None and memory_cost is not None:
        expected_mib = Decimal(memory_cost) / Decimal(1024)
        _assert_close(
            memory_mib,
            expected_mib,
            _half_quantum(memory_mib),
            source_path,
            section.name,
            "Argon2 memory cost MiB",
        )

    for name, value in (
        ("Argon2 time cost", time_cost),
        ("Argon2 memory cost", memory_cost),
        ("Argon2 parallelism", parallelism),
        ("Argon2 hash length", hash_length),
        ("Argon2 salt length", salt_length),
    ):
        if value is not None and value <= 0:
            _error(
                source_path,
                "Argon2 parameter must be positive",
                section=section.name,
                field=name,
            )
    return Argon2Parameters(
        algorithm_type=(
            None
            if type_value is None or type_value.casefold() in _UNAVAILABLE
            else type_value
        ),
        time_cost=time_cost,
        memory_cost_kib=memory_cost,
        parallelism=parallelism,
        hash_length=hash_length,
        salt_length=salt_length,
    )


def _validate_metadata_identity(
    section: _Section,
    source_path: Path,
    *,
    workload: str,
    workers: int,
    batches: int,
    cli_mode: str,
) -> None:
    if _required_field(section, "Actual workload", source_path) != workload:
        _error(
            source_path,
            "metadata disagrees with report identification",
            section=section.name,
            field="Actual workload",
        )
    if _parse_int(
        _required_field(section, "Worker count", source_path),
        source_path,
        section.name,
        "Worker count",
        minimum=1,
    ) != workers:
        _error(
            source_path,
            "metadata disagrees with report identification",
            section=section.name,
            field="Worker count",
        )
    if _parse_int(
        _required_field(section, "Batch count", source_path),
        source_path,
        section.name,
        "Batch count",
        minimum=1,
    ) != batches:
        _error(
            source_path,
            "metadata disagrees with report identification",
            section=section.name,
            field="Batch count",
        )
    if cli_mode != "concurrent":
        _error(
            source_path,
            "legacy report execution mode must be concurrent",
            section=section.name,
            field="Actual workload mode",
        )


def _parse_batch_table(
    section: _Section,
    source_path: Path,
    *,
    worker_count: int,
) -> tuple[BatchRecord, ...]:
    header_indexes = [
        index
        for index, line in enumerate(section.lines)
        if line.strip().startswith("Batch |")
    ]
    if not header_indexes:
        _error(
            source_path,
            "batch table header is missing",
            section=section.name,
            field="Batch table header",
        )
    if len(header_indexes) > 1:
        _error(
            source_path,
            "batch table header occurs more than once",
            section=section.name,
            field="Batch table header",
        )
    header_index = header_indexes[0]
    header = tuple(part.strip() for part in section.lines[header_index].split("|"))
    if header != _BATCH_TABLE_HEADER:
        _error(
            source_path,
            f"unsupported batch table columns: {header!r}",
            section=section.name,
            field="Batch table header",
        )

    records: list[BatchRecord] = []
    for row_index, line in enumerate(section.lines[header_index + 1 :], start=1):
        if not line.strip():
            continue
        columns = [column.strip() for column in line.split("|")]
        if len(columns) != len(_BATCH_TABLE_HEADER):
            _error(
                source_path,
                f"expected 10 pipe-delimited cells, got {len(columns)}",
                section=section.name,
                field=f"batch row {row_index}",
            )

        prefix = f"batch row {row_index}"
        batch_number = _parse_int(
            columns[0],
            source_path,
            section.name,
            f"{prefix} / Batch",
            minimum=1,
        )
        operations = _parse_int(
            columns[1],
            source_path,
            section.name,
            f"{prefix} / Operations",
            minimum=0,
        )
        baseline = _parse_decimal(
            columns[2], source_path, section.name, f"{prefix} / Baseline MiB"
        )
        peak = _parse_decimal(
            columns[3], source_path, section.name, f"{prefix} / Peak MiB"
        )
        incremental = _parse_decimal(
            columns[4], source_path, section.name, f"{prefix} / Incremental MiB"
        )
        final = _parse_decimal(
            columns[5], source_path, section.name, f"{prefix} / Final MiB"
        )
        residual = _parse_decimal(
            columns[6], source_path, section.name, f"{prefix} / Residual MiB"
        )
        duration = _parse_decimal(
            columns[7], source_path, section.name, f"{prefix} / Duration ms"
        )
        throughput = _parse_decimal(
            columns[8], source_path, section.name, f"{prefix} / Throughput ops/s"
        )
        samples = _parse_int(
            columns[9],
            source_path,
            section.name,
            f"{prefix} / Samples",
            minimum=0,
        )
        batch = BatchRecord(
            batch_number=batch_number,
            completed_operations=operations,
            baseline_rss_mib=baseline,
            peak_rss_mib=peak,
            incremental_rss_mib=incremental,
            final_rss_mib=final,
            residual_rss_mib=residual,
            duration_ms=duration,
            throughput_ops_per_second=throughput,
            memory_sample_count=samples,
        )
        _validate_batch_row(
            batch,
            source_path,
            section.name,
            row_label=prefix,
            worker_count=worker_count,
        )
        records.append(batch)
    return tuple(records)


def _validate_batch_row(
    batch: BatchRecord,
    source_path: Path,
    section: str,
    *,
    row_label: str,
    worker_count: int,
) -> None:
    if batch.completed_operations != worker_count:
        _error(
            source_path,
            (
                f"successful batch has {batch.completed_operations} operations; "
                f"expected worker count {worker_count}"
            ),
            section=section,
            field=f"{row_label} / Operations",
        )
    for field, value in (
        ("Baseline MiB", batch.baseline_rss_mib),
        ("Peak MiB", batch.peak_rss_mib),
        ("Incremental MiB", batch.incremental_rss_mib),
        ("Final MiB", batch.final_rss_mib),
        ("Duration ms", batch.duration_ms),
        ("Throughput ops/s", batch.throughput_ops_per_second),
    ):
        if value < 0:
            _error(
                source_path,
                "value must be nonnegative",
                section=section,
                field=f"{row_label} / {field}",
            )

    _assert_at_least(
        batch.peak_rss_mib,
        max(batch.baseline_rss_mib, batch.final_rss_mib),
        _half_quantum(batch.peak_rss_mib)
        + max(
            _half_quantum(batch.baseline_rss_mib),
            _half_quantum(batch.final_rss_mib),
        ),
        source_path,
        section,
        f"{row_label} / Peak MiB",
    )
    _assert_linear_relation(
        batch.incremental_rss_mib,
        (
            (batch.peak_rss_mib, Decimal(1)),
            (batch.baseline_rss_mib, Decimal(-1)),
        ),
        source_path,
        section,
        f"{row_label} / Incremental MiB",
    )
    _assert_linear_relation(
        batch.residual_rss_mib,
        (
            (batch.final_rss_mib, Decimal(1)),
            (batch.baseline_rss_mib, Decimal(-1)),
        ),
        source_path,
        section,
        f"{row_label} / Residual MiB",
    )
    _validate_batch_throughput(batch, source_path, section, row_label)


def _validate_batch_throughput(
    batch: BatchRecord,
    source_path: Path,
    section: str,
    row_label: str,
) -> None:
    observed = batch.throughput_ops_per_second
    if batch.duration_ms == 0:
        if observed != 0:
            _error(
                source_path,
                "zero-duration batch must report zero throughput",
                section=section,
                field=f"{row_label} / Throughput ops/s",
            )
        return

    duration_half = _half_quantum(batch.duration_ms)
    low_duration = batch.duration_ms - duration_half
    high_duration = batch.duration_ms + duration_half
    if low_duration <= 0:
        low_duration = batch.duration_ms
    expected_low = Decimal(batch.completed_operations) * 1000 / high_duration
    expected_high = Decimal(batch.completed_operations) * 1000 / low_duration
    observed_half = _half_quantum(observed)
    if (
        observed + observed_half < expected_low
        or observed - observed_half > expected_high
    ):
        _error(
            source_path,
            "throughput is inconsistent with operations and duration at displayed precision",
            section=section,
            field=f"{row_label} / Throughput ops/s",
        )


def _parse_summary(
    sections: dict[str, _Section],
    source_path: Path,
    *,
    workload: str,
    worker_count: int,
    completed_batches: int,
    completed_operations: int,
    batches: tuple[BatchRecord, ...],
    config: ExperimentConfig,
) -> ExperimentSummary:
    if len(batches) != completed_batches:
        _error(
            source_path,
            f"found {len(batches)} batch rows, expected {completed_batches}",
            section=sections["batch_details"].name,
            field="batch row count",
        )
    expected_numbers = list(range(1, completed_batches + 1))
    actual_numbers = [batch.batch_number for batch in batches]
    if actual_numbers != expected_numbers:
        _error(
            source_path,
            "batch numbers must be sequential starting at 1",
            section=sections["batch_details"].name,
            field="Batch",
        )
    operation_sum = sum(batch.completed_operations for batch in batches)
    if operation_sum != completed_operations:
        _error(
            source_path,
            f"batch rows sum to {operation_sum}, report says {completed_operations}",
            section=sections["batch_details"].name,
            field="Operations",
        )

    rss_section = sections["rss_summary"]
    baseline = _measure(rss_section, "Baseline RSS", source_path, unit="MiB")
    maximum = _measure(
        rss_section,
        "Maximum observed RSS",
        source_path,
        unit="MiB",
    )
    final = _measure(rss_section, "Final RSS", source_path, unit="MiB")
    incremental = _measure(
        rss_section,
        "Peak incremental RSS",
        source_path,
        unit="MiB",
    )
    residual = _measure(
        rss_section,
        "Experiment residual RSS",
        source_path,
        unit="MiB",
    )
    for name, value in (
        ("Baseline RSS", baseline),
        ("Maximum observed RSS", maximum),
        ("Final RSS", final),
        ("Peak incremental RSS", incremental),
    ):
        if value < 0:
            _error(
                source_path,
                "RSS measurement must be nonnegative",
                section=rss_section.name,
                field=name,
            )
    _assert_linear_relation(
        incremental,
        ((maximum, Decimal(1)), (baseline, Decimal(-1))),
        source_path,
        rss_section.name,
        "Peak incremental RSS",
    )
    _assert_linear_relation(
        residual,
        ((final, Decimal(1)), (baseline, Decimal(-1))),
        source_path,
        rss_section.name,
        "Experiment residual RSS",
    )

    rss_stats = _parse_batch_rss_statistics(
        sections["batch_rss_statistics"],
        source_path,
        expected_count=completed_batches,
        batches=batches,
    )
    duration_stats = _parse_statistics_group(
        sections["duration"],
        "Duration statistics",
        "ms",
        source_path,
        expected_count=completed_batches,
    )
    _validate_statistics_against_rows(
        duration_stats,
        [batch.duration_ms for batch in batches],
        source_path,
        sections["duration"].name,
        "Duration statistics",
    )
    percentiles = ReportedDurationPercentiles(
        p50_ms=_measure(sections["duration"], "P50", source_path, unit="ms"),
        p95_ms=_measure(sections["duration"], "P95", source_path, unit="ms"),
        p99_ms=_measure(sections["duration"], "P99", source_path, unit="ms"),
    )
    for name, value in (
        ("P50", percentiles.p50_ms),
        ("P95", percentiles.p95_ms),
        ("P99", percentiles.p99_ms),
    ):
        if value < 0:
            _error(
                source_path,
                "duration percentile must be nonnegative",
                section=sections["duration"].name,
                field=name,
            )
    _assert_close(
        percentiles.p50_ms,
        duration_stats.median,
        _half_quantum(percentiles.p50_ms) + _half_quantum(duration_stats.median),
        source_path,
        sections["duration"].name,
        "P50",
    )
    duration_rows = [batch.duration_ms for batch in batches]
    for percentile_label, percentile_value, percentile_fraction in (
        ("P50", percentiles.p50_ms, Decimal("0.50")),
        ("P95", percentiles.p95_ms, Decimal("0.95")),
        ("P99", percentiles.p99_ms, Decimal("0.99")),
    ):
        interpolated = _calculate_linear_percentile(
            duration_rows,
            percentile_fraction,
        )
        row_uncertainty = max(
            _half_quantum(duration) for duration in duration_rows
        )
        _assert_close(
            percentile_value,
            interpolated,
            (
                _half_quantum(percentile_value)
                + _half_quantum(interpolated)
                + row_uncertainty
            ),
            source_path,
            sections["duration"].name,
            percentile_label,
        )
    _assert_at_least(
        percentiles.p95_ms,
        percentiles.p50_ms,
        _half_quantum(percentiles.p95_ms)
        + _half_quantum(percentiles.p50_ms),
        source_path,
        sections["duration"].name,
        "P95",
    )
    _assert_at_least(
        percentiles.p99_ms,
        percentiles.p95_ms,
        _half_quantum(percentiles.p99_ms)
        + _half_quantum(percentiles.p95_ms),
        source_path,
        sections["duration"].name,
        "P99",
    )
    _assert_at_least(
        duration_stats.maximum,
        percentiles.p99_ms,
        _half_quantum(duration_stats.maximum)
        + _half_quantum(percentiles.p99_ms),
        source_path,
        sections["duration"].name,
        "P99",
    )

    total_duration = _measure(
        sections["duration"],
        "Total active batch duration",
        source_path,
        unit="ms",
    )
    if total_duration < 0:
        _error(
            source_path,
            "duration must be nonnegative",
            section=sections["duration"].name,
            field="Total active batch duration",
        )
    _assert_close(
        total_duration,
        sum((batch.duration_ms for batch in batches), Decimal(0)),
        _half_quantum(total_duration)
        + sum((_half_quantum(batch.duration_ms) for batch in batches), Decimal(0)),
        source_path,
        sections["duration"].name,
        "Total active batch duration",
    )

    throughput_stats = _parse_statistics_group(
        sections["throughput"],
        "Per-batch throughput",
        "ops/s",
        source_path,
        expected_count=completed_batches,
    )
    _validate_statistics_against_rows(
        throughput_stats,
        [batch.throughput_ops_per_second for batch in batches],
        source_path,
        sections["throughput"].name,
        "Per-batch throughput",
    )
    aggregate_throughput = _measure(
        sections["throughput"],
        "Aggregate active-batch throughput",
        source_path,
        unit="ops/s",
    )
    if aggregate_throughput < 0:
        _error(
            source_path,
            "throughput must be nonnegative",
            section=sections["throughput"].name,
            field="Aggregate active-batch throughput",
        )
    _validate_aggregate_throughput(
        aggregate_throughput,
        completed_operations,
        batches,
        source_path,
        sections["throughput"].name,
    )

    prediction = _parse_memory_prediction(
        sections["prediction"],
        source_path,
        config,
        rss_stats,
    )
    growth = _parse_memory_growth(
        sections["growth"],
        source_path,
        batches,
        residual,
    )
    total_samples, adjacent_count, sampling_stats = _parse_sampling(
        sections["sampling"],
        source_path,
        batches,
    )

    observed_maximum = max(
        [baseline, final, *(batch.peak_rss_mib for batch in batches)]
    )
    _assert_close(
        maximum,
        observed_maximum,
        _half_quantum(maximum)
        + max(
            _half_quantum(baseline),
            _half_quantum(final),
            *(_half_quantum(batch.peak_rss_mib) for batch in batches),
        ),
        source_path,
        rss_section.name,
        "Maximum observed RSS",
    )

    return ExperimentSummary(
        workload=workload,
        worker_count=worker_count,
        completed_batch_count=completed_batches,
        completed_operation_count=completed_operations,
        baseline_rss_mib=baseline,
        maximum_observed_rss_mib=maximum,
        final_rss_mib=final,
        peak_incremental_rss_mib=incremental,
        experiment_residual_rss_mib=residual,
        batch_rss_statistics=rss_stats,
        duration_statistics=duration_stats,
        duration_percentiles=percentiles,
        total_active_batch_duration_ms=total_duration,
        throughput_statistics=throughput_stats,
        aggregate_active_batch_throughput_ops_per_second=aggregate_throughput,
        memory_prediction=prediction,
        memory_growth=growth,
        total_memory_sample_count=total_samples,
        adjacent_sample_interval_count=adjacent_count,
        adjacent_sample_interval_statistics=sampling_stats,
    )


def _parse_batch_rss_statistics(
    section: _Section,
    source_path: Path,
    *,
    expected_count: int,
    batches: tuple[BatchRecord, ...],
) -> ReportedBatchRSSStatistics:
    parsed = {
        group: _parse_statistics_group(
            section,
            group,
            "MiB",
            source_path,
            expected_count=expected_count,
            group_names=_BATCH_RSS_GROUPS,
        )
        for group in _BATCH_RSS_GROUPS
    }
    row_fields = {
        "Baseline RSS": [batch.baseline_rss_mib for batch in batches],
        "Peak RSS": [batch.peak_rss_mib for batch in batches],
        "Final RSS": [batch.final_rss_mib for batch in batches],
        "Incremental RSS": [batch.incremental_rss_mib for batch in batches],
        "Residual RSS": [batch.residual_rss_mib for batch in batches],
    }
    for group, values in row_fields.items():
        _validate_statistics_against_rows(
            parsed[group],
            values,
            source_path,
            section.name,
            group,
        )
    return ReportedBatchRSSStatistics(
        baseline_rss=parsed["Baseline RSS"],
        peak_rss=parsed["Peak RSS"],
        final_rss=parsed["Final RSS"],
        incremental_rss=parsed["Incremental RSS"],
        residual_rss=parsed["Residual RSS"],
    )


def _parse_statistics_group(
    section: _Section,
    group_name: str,
    unit: str,
    source_path: Path,
    *,
    expected_count: int,
    group_names: tuple[str, ...] = (),
) -> ReportedStatistics:
    group_pattern = re.compile(rf"^\s*{re.escape(group_name)}\s*:\s*$")
    starts = [
        index
        for index, line in enumerate(section.lines)
        if group_pattern.match(line)
    ]
    if not starts:
        _error(
            source_path,
            "required statistics group is missing",
            section=section.name,
            field=group_name,
        )
    if len(starts) > 1:
        _error(
            source_path,
            "statistics group occurs more than once",
            section=section.name,
            field=group_name,
        )
    start = starts[0] + 1
    end = len(section.lines)
    for index in range(start, len(section.lines)):
        line = section.lines[index]
        if any(
            re.fullmatch(rf"\s*{re.escape(name)}\s*:\s*", line)
            for name in group_names
        ):
            end = index
            break
    block = _Section(section.name, section.lines[start:end])
    count = _parse_int(
        _required_field(block, "Count", source_path),
        source_path,
        section.name,
        f"{group_name} / Count",
        minimum=1,
    )
    if count != expected_count:
        _error(
            source_path,
            f"statistics count is {count}, expected {expected_count}",
            section=section.name,
            field=f"{group_name} / Count",
        )
    values = {
        label: _parse_decimal(
            _required_field(block, label, source_path),
            source_path,
            section.name,
            f"{group_name} / {label}",
            unit=unit,
        )
        for label in _STATISTIC_FIELDS[1:]
    }
    result = ReportedStatistics(
        count=count,
        minimum=values["Minimum"],
        maximum=values["Maximum"],
        mean=values["Mean"],
        median=values["Median"],
        standard_deviation=values["Standard deviation"],
        unit=unit,
    )
    if result.minimum > result.maximum:
        _error(
            source_path,
            "minimum exceeds maximum",
            section=section.name,
            field=group_name,
        )
    if not result.minimum <= result.mean <= result.maximum:
        _error(
            source_path,
            "mean is outside the minimum/maximum range",
            section=section.name,
            field=group_name,
        )
    if not result.minimum <= result.median <= result.maximum:
        _error(
            source_path,
            "median is outside the minimum/maximum range",
            section=section.name,
            field=group_name,
        )
    if result.standard_deviation < 0:
        _error(
            source_path,
            "standard deviation must be nonnegative",
            section=section.name,
            field=f"{group_name} / Standard deviation",
        )
    return result


def _validate_statistics_against_rows(
    reported: ReportedStatistics,
    rows: list[Decimal],
    source_path: Path,
    section: str,
    field: str,
) -> None:
    if not rows or len(rows) != reported.count:
        _error(
            source_path,
            "statistics count does not match available batch rows",
            section=section,
            field=f"{field} / Count",
        )
    expected_mean = sum(rows, Decimal(0)) / Decimal(len(rows))
    expected_median = median(rows)
    expected_sd = _decimal_population_stdev(rows)
    maximum_row_half_quantum = max(_half_quantum(value) for value in rows)
    mean_input_tolerance = (
        sum((_half_quantum(value) for value in rows), Decimal(0))
        / Decimal(len(rows))
    )
    checks = (
        (
            "Minimum",
            reported.minimum,
            min(rows),
            maximum_row_half_quantum,
        ),
        (
            "Maximum",
            reported.maximum,
            max(rows),
            maximum_row_half_quantum,
        ),
        (
            "Mean",
            reported.mean,
            expected_mean,
            mean_input_tolerance,
        ),
        (
            "Median",
            reported.median,
            expected_median,
            maximum_row_half_quantum,
        ),
        (
            "Standard deviation",
            reported.standard_deviation,
            expected_sd,
            maximum_row_half_quantum,
        ),
    )
    for name, actual, expected, input_tolerance in checks:
        tolerance = _half_quantum(actual) + input_tolerance
        _assert_close(
            actual,
            expected,
            tolerance,
            source_path,
            section,
            f"{field} / {name}",
        )


def _decimal_population_stdev(values: list[Decimal]) -> Decimal:
    mean_value = sum(values, Decimal(0)) / Decimal(len(values))
    variance = sum(
        ((value - mean_value) ** 2 for value in values),
        Decimal(0),
    ) / Decimal(len(values))
    return variance.sqrt()


def _calculate_linear_percentile(
    values: Sequence[Decimal],
    percentile: Decimal,
) -> Decimal:
    """Match the benchmark's (n - 1) * percentile linear interpolation."""

    if not values:
        raise ValueError("percentile requires at least one value")
    if not Decimal(0) <= percentile <= Decimal(1):
        raise ValueError("percentile must be between zero and one")
    sorted_values = sorted(values)
    position = Decimal(len(sorted_values) - 1) * percentile
    lower_index = int(position)
    upper_index = min(lower_index + 1, len(sorted_values) - 1)
    fraction = position - Decimal(lower_index)
    lower = sorted_values[lower_index]
    upper = sorted_values[upper_index]
    return lower + (upper - lower) * fraction


def _parse_memory_prediction(
    section: _Section,
    source_path: Path,
    config: ExperimentConfig,
    rss_statistics: ReportedBatchRSSStatistics,
) -> ReportedMemoryPrediction:
    fields = (
        ("Expected memory per worker", "Expected memory per worker"),
        ("Expected batch memory", "Expected batch memory"),
        ("Mean observed batch memory", "Mean observed batch memory"),
        ("Mean observed memory per worker", "Mean observed memory per worker"),
        ("Signed prediction error", "Signed prediction error"),
        ("Absolute prediction error", "Absolute prediction error"),
    )
    values = {
        key: _measure(section, label, source_path, unit="MiB")
        for key, label in fields
    }
    percentage = _measure(
        section,
        "Percentage prediction error",
        source_path,
        unit="%",
    )
    for label in (
        "Expected memory per worker",
        "Expected batch memory",
        "Mean observed batch memory",
        "Mean observed memory per worker",
        "Absolute prediction error",
    ):
        if values[label] < 0:
            _error(
                source_path,
                "value must be nonnegative",
                section=section.name,
                field=label,
            )
    if percentage < 0:
        _error(
            source_path,
            "percentage prediction error must be nonnegative",
            section=section.name,
            field="Percentage prediction error",
        )

    _assert_close(
        values["Expected memory per worker"],
        config.expected_memory_per_worker_mib,
        _half_quantum(values["Expected memory per worker"])
        + _half_quantum(config.expected_memory_per_worker_mib),
        source_path,
        section.name,
        "Expected memory per worker",
    )
    _assert_linear_relation(
        values["Expected batch memory"],
        ((config.expected_memory_per_worker_mib, Decimal(config.worker_count)),),
        source_path,
        section.name,
        "Expected batch memory",
    )
    observed_mean = values["Mean observed batch memory"]
    _assert_close(
        observed_mean,
        rss_statistics.incremental_rss.mean,
        _half_quantum(observed_mean)
        + _half_quantum(rss_statistics.incremental_rss.mean),
        source_path,
        section.name,
        "Mean observed batch memory",
    )
    _assert_linear_relation(
        observed_mean,
        (
            (
                values["Mean observed memory per worker"],
                Decimal(config.worker_count),
            ),
        ),
        source_path,
        section.name,
        "Mean observed memory per worker",
    )
    signed = values["Signed prediction error"]
    expected_batch = values["Expected batch memory"]
    _assert_linear_relation(
        signed,
        ((observed_mean, Decimal(1)), (expected_batch, Decimal(-1))),
        source_path,
        section.name,
        "Signed prediction error",
    )
    _assert_close(
        values["Absolute prediction error"],
        abs(signed),
        _half_quantum(values["Absolute prediction error"])
        + _half_quantum(signed),
        source_path,
        section.name,
        "Absolute prediction error",
    )
    _validate_percentage_error(
        percentage,
        signed,
        expected_batch,
        source_path,
        section.name,
    )
    return ReportedMemoryPrediction(
        expected_memory_per_worker_mib=values["Expected memory per worker"],
        expected_batch_memory_mib=expected_batch,
        mean_observed_batch_memory_mib=observed_mean,
        mean_observed_memory_per_worker_mib=(
            values["Mean observed memory per worker"]
        ),
        signed_prediction_error_mib=signed,
        absolute_prediction_error_mib=values["Absolute prediction error"],
        percentage_prediction_error=percentage,
    )


def _validate_percentage_error(
    reported: Decimal,
    signed_error: Decimal,
    expected_batch: Decimal,
    source_path: Path,
    section: str,
) -> None:
    denominator_half = _half_quantum(expected_batch)
    denominator_low = expected_batch - denominator_half
    denominator_high = expected_batch + denominator_half
    if denominator_low <= 0:
        _error(
            source_path,
            "expected batch memory must be positive for percentage error",
            section=section,
            field="Percentage prediction error",
        )
    signed_half = _half_quantum(signed_error)
    absolute_low = (
        Decimal(0)
        if abs(signed_error) <= signed_half
        else abs(signed_error) - signed_half
    )
    absolute_high = abs(signed_error) + signed_half
    expected_low = absolute_low * 100 / denominator_high
    expected_high = absolute_high * 100 / denominator_low
    reported_half = _half_quantum(reported)
    if (
        reported + reported_half < expected_low
        or reported - reported_half > expected_high
    ):
        _error(
            source_path,
            "percentage error is inconsistent at displayed precision",
            section=section,
            field="Percentage prediction error",
        )


def _parse_memory_growth(
    section: _Section,
    source_path: Path,
    batches: tuple[BatchRecord, ...],
    experiment_residual: Decimal,
) -> ReportedMemoryGrowth:
    labels = (
        "First batch baseline RSS",
        "Last batch baseline RSS",
        "Baseline RSS growth",
        "First batch final RSS",
        "Last batch final RSS",
        "Final RSS growth",
        "Experiment residual RSS",
    )
    values = {
        label: _measure(section, label, source_path, unit="MiB")
        for label in labels
    }
    for label in (
        "First batch baseline RSS",
        "Last batch baseline RSS",
        "First batch final RSS",
        "Last batch final RSS",
    ):
        if values[label] < 0:
            _error(
                source_path,
                "RSS measurement must be nonnegative",
                section=section.name,
                field=label,
            )
    _assert_close(
        values["First batch baseline RSS"],
        batches[0].baseline_rss_mib,
        _half_quantum(values["First batch baseline RSS"])
        + _half_quantum(batches[0].baseline_rss_mib),
        source_path,
        section.name,
        "First batch baseline RSS",
    )
    _assert_close(
        values["Last batch baseline RSS"],
        batches[-1].baseline_rss_mib,
        _half_quantum(values["Last batch baseline RSS"])
        + _half_quantum(batches[-1].baseline_rss_mib),
        source_path,
        section.name,
        "Last batch baseline RSS",
    )
    _assert_close(
        values["First batch final RSS"],
        batches[0].final_rss_mib,
        _half_quantum(values["First batch final RSS"])
        + _half_quantum(batches[0].final_rss_mib),
        source_path,
        section.name,
        "First batch final RSS",
    )
    _assert_close(
        values["Last batch final RSS"],
        batches[-1].final_rss_mib,
        _half_quantum(values["Last batch final RSS"])
        + _half_quantum(batches[-1].final_rss_mib),
        source_path,
        section.name,
        "Last batch final RSS",
    )
    _assert_linear_relation(
        values["Baseline RSS growth"],
        (
            (values["Last batch baseline RSS"], Decimal(1)),
            (values["First batch baseline RSS"], Decimal(-1)),
        ),
        source_path,
        section.name,
        "Baseline RSS growth",
    )
    _assert_linear_relation(
        values["Final RSS growth"],
        (
            (values["Last batch final RSS"], Decimal(1)),
            (values["First batch final RSS"], Decimal(-1)),
        ),
        source_path,
        section.name,
        "Final RSS growth",
    )
    _assert_close(
        values["Experiment residual RSS"],
        experiment_residual,
        _half_quantum(values["Experiment residual RSS"])
        + _half_quantum(experiment_residual),
        source_path,
        section.name,
        "Experiment residual RSS",
    )
    return ReportedMemoryGrowth(
        first_batch_baseline_mib=values["First batch baseline RSS"],
        last_batch_baseline_mib=values["Last batch baseline RSS"],
        baseline_growth_mib=values["Baseline RSS growth"],
        first_batch_final_mib=values["First batch final RSS"],
        last_batch_final_mib=values["Last batch final RSS"],
        final_rss_growth_mib=values["Final RSS growth"],
        experiment_residual_mib=values["Experiment residual RSS"],
    )


def _parse_sampling(
    section: _Section,
    source_path: Path,
    batches: tuple[BatchRecord, ...],
) -> tuple[int, int, ReportedStatistics | None]:
    total_samples = _parse_int(
        _required_field(section, "Total memory samples", source_path),
        source_path,
        section.name,
        "Total memory samples",
        minimum=0,
    )
    adjacent_count = _parse_int(
        _required_field(
            section,
            "Measured adjacent-sample intervals",
            source_path,
        ),
        source_path,
        section.name,
        "Measured adjacent-sample intervals",
        minimum=0,
    )
    expected_samples = sum(batch.memory_sample_count for batch in batches)
    expected_intervals = sum(
        max(0, batch.memory_sample_count - 1)
        for batch in batches
    )
    if total_samples != expected_samples:
        _error(
            source_path,
            f"batch rows sum to {expected_samples}, report says {total_samples}",
            section=section.name,
            field="Total memory samples",
        )
    if adjacent_count != expected_intervals:
        _error(
            source_path,
            (
                f"batch sample counts imply {expected_intervals} adjacent "
                f"intervals, report says {adjacent_count}"
            ),
            section=section.name,
            field="Measured adjacent-sample intervals",
        )

    if adjacent_count == 0:
        unavailable = _field_matches(section.lines, "Interval statistics")
        if len(unavailable) != 1 or not unavailable[0].startswith(
            "Unavailable:"
        ):
            _error(
                source_path,
                "zero intervals require an explicit unavailable explanation",
                section=section.name,
                field="Interval statistics",
            )
        if _field_matches(section.lines, "Adjacent-sample interval statistics"):
            _error(
                source_path,
                "interval statistics cannot be present when interval count is zero",
                section=section.name,
                field="Adjacent-sample interval statistics",
            )
        return total_samples, adjacent_count, None

    if _field_matches(section.lines, "Interval statistics"):
        _error(
            source_path,
            "unavailable interval note conflicts with a positive interval count",
            section=section.name,
            field="Interval statistics",
        )
    statistics = _parse_statistics_group(
        section,
        "Adjacent-sample interval statistics",
        "ms",
        source_path,
        expected_count=adjacent_count,
    )
    if any(
        value < 0
        for value in (
            statistics.minimum,
            statistics.maximum,
            statistics.mean,
            statistics.median,
            statistics.standard_deviation,
        )
    ):
        _error(
            source_path,
            "sampling interval statistics must be nonnegative",
            section=section.name,
            field="Adjacent-sample interval statistics",
        )
    return total_samples, adjacent_count, statistics


def _measure(
    section: _Section,
    label: str,
    source_path: Path,
    *,
    unit: str,
) -> Decimal:
    return _parse_decimal(
        _required_field(section, label, source_path),
        source_path,
        section.name,
        label,
        unit=unit,
    )


def _quantum(value: Decimal) -> Decimal:
    return Decimal(1).scaleb(value.as_tuple().exponent)


def _half_quantum(value: Decimal) -> Decimal:
    """Half the displayed unit; Decimal exponent preserves report precision."""

    return abs(_quantum(value)) / Decimal(2)


def _assert_linear_relation(
    actual: Decimal,
    terms: tuple[tuple[Decimal, Decimal], ...],
    source_path: Path,
    section: str,
    field: str,
) -> None:
    expected = sum(
        (value * coefficient for value, coefficient in terms),
        Decimal(0),
    )
    tolerance = _half_quantum(actual) + sum(
        (
            abs(coefficient) * _half_quantum(value)
            for value, coefficient in terms
        ),
        Decimal(0),
    )
    _assert_close(
        actual,
        expected,
        tolerance,
        source_path,
        section,
        field,
    )


def _assert_at_least(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
    source_path: Path,
    section: str,
    field: str,
) -> None:
    if actual + tolerance < expected:
        _error(
            source_path,
            f"value {actual} is below required lower bound {expected}",
            section=section,
            field=field,
        )


def _assert_close(
    actual: Decimal,
    expected: Decimal,
    tolerance: Decimal,
    source_path: Path,
    section: str,
    field: str,
) -> None:
    if abs(actual - expected) > tolerance:
        _error(
            source_path,
            (
                f"value {actual} differs from expected {expected} by more "
                f"than rounding tolerance {tolerance}"
            ),
            section=section,
            field=field,
        )


def _validate_aggregate_throughput(
    reported: Decimal,
    operations: int,
    batches: tuple[BatchRecord, ...],
    source_path: Path,
    section: str,
) -> None:
    duration_sum = sum(
        (batch.duration_ms for batch in batches),
        Decimal(0),
    )
    duration_uncertainty = sum(
        (_half_quantum(batch.duration_ms) for batch in batches),
        Decimal(0),
    )
    if duration_sum == 0:
        if reported != 0:
            _error(
                source_path,
                "zero total batch duration must report zero aggregate throughput",
                section=section,
                field="Aggregate active-batch throughput",
            )
        return
    low_duration = duration_sum - duration_uncertainty
    high_duration = duration_sum + duration_uncertainty
    if low_duration <= 0:
        low_duration = duration_sum
    expected_low = Decimal(operations) * 1000 / high_duration
    expected_high = Decimal(operations) * 1000 / low_duration
    reported_half = _half_quantum(reported)
    if (
        reported + reported_half < expected_low
        or reported - reported_half > expected_high
    ):
        _error(
            source_path,
            "aggregate throughput is inconsistent with operations and duration at displayed precision",
            section=section,
            field="Aggregate active-batch throughput",
        )


def validate_dataset_spec(spec: DatasetSpec) -> None:
    """Validate a dataset specification independently of any report records."""

    if not isinstance(spec, DatasetSpec):
        raise DatasetValidationError("spec must be a DatasetSpec")
    if not spec.expected_scenarios:
        raise DatasetValidationError(
            "dataset specification must contain at least one scenario",
            dataset_identifier=spec.dataset_identifier,
            field="expected_scenarios",
        )
    identifiers = [scenario.experiment_identifier for scenario in spec.expected_scenarios]
    if len(identifiers) != len(set(identifiers)):
        raise DatasetValidationError(
            "scenario identifiers must be unique",
            dataset_identifier=spec.dataset_identifier,
            field="experiment_identifier",
        )
    scenario_keys = [scenario.scenario_key for scenario in spec.expected_scenarios]
    if len(scenario_keys) != len(set(scenario_keys)):
        raise DatasetValidationError(
            "scenario configurations must be unique",
            dataset_identifier=spec.dataset_identifier,
            field="scenario_key",
        )


def validate_dataset(
    records: Sequence[ExperimentRecord],
    spec: DatasetSpec,
) -> ValidatedExperimentDataset:
    """Validate report records against a reusable dataset specification."""

    validate_dataset_spec(spec)
    if not isinstance(records, Sequence) or isinstance(records, (str, bytes)):
        raise DatasetValidationError(
            "records must be a sequence of ExperimentRecord instances",
            dataset_identifier=spec.dataset_identifier,
            field="records",
        )
    if not records:
        raise DatasetValidationError(
            "dataset contains no experiment records",
            dataset_identifier=spec.dataset_identifier,
            field="records",
        )

    scenarios_by_key = {
        scenario.scenario_key: scenario
        for scenario in spec.expected_scenarios
    }
    found: dict[tuple[str, str, int, int], ValidatedExperiment] = {}
    unexpected: list[ValidatedExperiment] = []
    seen_sources: dict[str, str] = {}
    warnings: list[DatasetValidationWarning] = []

    for record in records:
        if not isinstance(record, ExperimentRecord):
            raise DatasetValidationError(
                "every record must be an ExperimentRecord",
                dataset_identifier=spec.dataset_identifier,
                field="records",
            )
        source_path = record.provenance.source_path
        source_filename = record.provenance.source_filename
        source_identity = str(source_path.resolve(strict=False)).casefold()
        if source_identity in seen_sources:
            raise DatasetValidationError(
                (
                    f"duplicate source record; already supplied as "
                    f"{seen_sources[source_identity]!r}"
                ),
                dataset_identifier=spec.dataset_identifier,
                field="source_path",
            )
        seen_sources[source_identity] = source_filename

        _validate_record_report_counts(record, spec)
        if source_path.name != source_filename:
            _dataset_error(
                spec,
                "source filename does not agree with source path provenance",
                source_filename,
                "source_filename",
            )
        if (
            record.provenance.legacy_format_identifier
            != LEGACY_FORMAT_IDENTIFIER
        ):
            _dataset_error(
                spec,
                "record does not use the supported legacy report format",
                source_filename,
                "legacy_format_identifier",
            )
        if (
            record.provenance.experiment_classification_origin
            != "source filename pattern"
        ):
            _dataset_error(
                spec,
                "run classification provenance must identify the source filename",
                source_filename,
                "experiment_classification_origin",
            )
        if not record.provenance.numeric_measurements_are_rounded_report_values:
            _dataset_error(
                spec,
                "formal legacy dataset values must remain identified as rounded report values",
                source_filename,
                "numeric_measurements_are_rounded_report_values",
            )
        if record.provenance.experiment_identifier is not None:
            _dataset_error(
                spec,
                "formal identifiers must be assigned by the dataset specification",
                source_filename,
                "experiment_identifier",
            )

        workload = _normalize_workload(record.config.workload)
        config_key = (
            workload,
            record.config.run_kind,
            record.config.worker_count,
            record.config.configured_batch_count,
        )
        filename_key = _filename_scenario_key(source_filename, spec)
        if filename_key != config_key:
            _dataset_error(
                spec,
                (
                    "filename-derived classification disagrees with parsed "
                    "workload or configuration"
                ),
                source_filename,
                "source_filename",
            )

        scenario = scenarios_by_key.get(config_key)
        if scenario is None:
            if spec.completeness_policy.reject_unexpected_scenarios:
                _dataset_error(
                    spec,
                    f"unexpected scenario configuration {config_key!r}",
                    source_filename,
                    "scenario",
                )
            unexpected.append(
                ValidatedExperiment(experiment_identifier=None, record=record)
            )
            warnings.append(
                DatasetValidationWarning(
                    code="unexpected-scenario",
                    message=f"Unspecified scenario was retained: {config_key!r}.",
                    origin="dataset specification comparison",
                    field="scenario",
                )
            )
            _validate_configuration_requirements(record, spec, None)
            continue

        if config_key in found:
            _dataset_error(
                spec,
                (
                    f"duplicate scenario configuration; already assigned "
                    f"{found[config_key].experiment_identifier}"
                ),
                scenario.experiment_identifier,
                "scenario",
            )
        if (
            record.summary.completed_operation_count
            != scenario.expected_operation_count
        ):
            _dataset_error(
                spec,
                (
                    f"report has {record.summary.completed_operation_count} "
                    f"operations; expected {scenario.expected_operation_count}"
                ),
                scenario.experiment_identifier,
                "completed_operation_count",
            )

        _validate_configuration_requirements(record, spec, scenario)
        found[config_key] = ValidatedExperiment(
            experiment_identifier=scenario.experiment_identifier,
            record=record,
        )

    missing = [
        scenario
        for scenario in spec.expected_scenarios
        if scenario.scenario_key not in found
    ]
    if missing and spec.completeness_policy.require_all_expected_scenarios:
        identifiers = ", ".join(
            scenario.experiment_identifier for scenario in missing
        )
        raise DatasetValidationError(
            f"missing required experiment scenario(s): {identifiers}",
            dataset_identifier=spec.dataset_identifier,
            field="expected_scenarios",
        )
    if missing:
        warnings.append(
            DatasetValidationWarning(
                code="missing-scenarios",
                message=(
                    "Missing expected scenarios were permitted by policy: "
                    + ", ".join(
                        scenario.experiment_identifier for scenario in missing
                    )
                ),
                origin="dataset completeness policy",
                field="expected_scenarios",
                experiment_identifiers=tuple(
                    scenario.experiment_identifier for scenario in missing
                ),
            )
        )

    ordered = [
        found[scenario.scenario_key]
        for scenario in spec.expected_scenarios
        if scenario.scenario_key in found
    ]
    unexpected.sort(
        key=lambda item: (
            _record_scenario_key(item.record),
            item.record.provenance.source_path.as_posix().casefold(),
        )
    )
    ordered.extend(unexpected)

    _validate_uniform_configuration(ordered, spec, warnings)
    warnings.extend(_environment_warnings(ordered, spec))
    evidence_notes = _dataset_evidence_notes(ordered, spec)
    return ValidatedExperimentDataset(
        dataset_identifier=spec.dataset_identifier,
        experiments=tuple(ordered),
        warnings=tuple(warnings),
        evidence_notes=evidence_notes,
    )


def load_experiment_dataset(
    paths: Iterable[Path],
    spec: DatasetSpec,
) -> ValidatedExperimentDataset:
    """Read legacy reports and validate them without running workloads."""

    validate_dataset_spec(spec)
    if isinstance(paths, (str, bytes)):
        raise DatasetValidationError(
            "paths must be an iterable of Path values, not a string",
            dataset_identifier=spec.dataset_identifier,
            field="paths",
        )
    try:
        path_entries = tuple(paths)
    except TypeError as exc:
        raise DatasetValidationError(
            "paths must be an iterable of Path values",
            dataset_identifier=spec.dataset_identifier,
            field="paths",
        ) from exc
    if any(not isinstance(path, Path) for path in path_entries):
        raise DatasetValidationError(
            "path entries must be Path values",
            dataset_identifier=spec.dataset_identifier,
            field="paths",
        )
    records = tuple(parse_legacy_report(path) for path in path_entries)
    return validate_dataset(records, spec)


def create_formal_password_memory_dataset_spec() -> DatasetSpec:
    """Build the formal FM-01 through FM-10 dataset specification."""

    scenarios = (
        ExperimentScenario("FM-01", "hashing", "concurrent", 1, 20, 20),
        ExperimentScenario("FM-02", "hashing", "concurrent", 2, 20, 40),
        ExperimentScenario("FM-03", "hashing", "concurrent", 4, 20, 80),
        ExperimentScenario("FM-04", "hashing", "concurrent", 8, 20, 160),
        ExperimentScenario("FM-05", "verification", "concurrent", 1, 20, 20),
        ExperimentScenario("FM-06", "verification", "concurrent", 2, 20, 40),
        ExperimentScenario("FM-07", "verification", "concurrent", 4, 20, 80),
        ExperimentScenario("FM-08", "verification", "concurrent", 8, 20, 160),
        ExperimentScenario("FM-09", "hashing", "sustained", 4, 100, 400),
        ExperimentScenario("FM-10", "verification", "sustained", 4, 100, 400),
    )
    return DatasetSpec(
        dataset_identifier="formal-password-memory-fm-01-fm-10",
        expected_scenarios=scenarios,
        configuration_requirements=ConfigurationRequirements(
            argon2_parameters=Argon2Parameters(
                algorithm_type="ID",
                time_cost=3,
                memory_cost_kib=65536,
                parallelism=4,
                hash_length=32,
                salt_length=16,
            ),
            expected_memory_per_worker_mib=Decimal("64"),
            estimated_memory_per_worker_mib=Decimal("65"),
            minimum_available_memory_reserve_mib=Decimal("512"),
            requested_sampling_interval_seconds=Decimal("0.001"),
            configured_recovery_interval_seconds=Decimal("0.5"),
            require_uniform_control_configuration=True,
        ),
        completeness_policy=CompletenessPolicy(
            require_all_expected_scenarios=True,
            reject_unexpected_scenarios=True,
        ),
        environment_compatibility_policy=EnvironmentCompatibilityPolicy(),
        external_evidence_notes=(
            DatasetEvidenceNote(
                origin="external experimental note",
                message=(
                    "FM-03's original shell exit code was not captured in "
                    "the supplied transcript."
                ),
            ),
            DatasetEvidenceNote(
                origin="external experimental note",
                message=(
                    "Host activity was not experimentally controlled; "
                    "the reports note that process RSS may include unrelated activity."
                ),
            ),
        ),
    )


FORMAL_PASSWORD_MEMORY_DATASET_SPEC: Final = (
    create_formal_password_memory_dataset_spec()
)


def _normalize_workload(workload: str) -> str:
    if not isinstance(workload, str):
        raise DatasetValidationError(
            "workload label must be text",
            field="workload",
        )
    normalized = workload.strip().casefold()
    if normalized in {"hashing", "password hashing"}:
        return "hashing"
    if normalized in {"verification", "password verification"}:
        return "verification"
    raise DatasetValidationError(
        f"unsupported workload label {workload!r}",
        field="workload",
    )


def _record_scenario_key(
    record: ExperimentRecord,
) -> tuple[str, str, int, int]:
    return (
        _normalize_workload(record.config.workload),
        record.config.run_kind,
        record.config.worker_count,
        record.config.configured_batch_count,
    )


def _filename_scenario_key(
    source_filename: str,
    spec: DatasetSpec,
) -> tuple[str, str, int, int]:
    match = _FILENAME_PATTERN.fullmatch(source_filename)
    if match is None:
        raise DatasetValidationError(
            "filename does not match the supported legacy scenario pattern",
            dataset_identifier=spec.dataset_identifier,
            field="source_filename",
        )
    return (
        match.group("workload"),
        match.group("run_kind"),
        int(match.group("workers")),
        int(match.group("batches")),
    )


def _dataset_error(
    spec: DatasetSpec,
    message: str,
    experiment_identifier: str | None,
    field: str,
) -> None:
    raise DatasetValidationError(
        message,
        dataset_identifier=spec.dataset_identifier,
        experiment_identifier=experiment_identifier,
        field=field,
    )


def _validate_record_report_counts(
    record: ExperimentRecord,
    spec: DatasetSpec,
) -> None:
    source_label = record.provenance.source_filename
    config = record.config
    summary = record.summary
    for field_name in ("worker_count", "configured_batch_count"):
        value = getattr(config, field_name)
        if type(value) is not int or value <= 0:
            _dataset_error(
                spec,
                "configuration count must be a positive integer",
                source_label,
                field_name,
            )
    for field_name in (
        "completed_batch_count",
        "completed_operation_count",
    ):
        value = getattr(summary, field_name)
        if type(value) is not int or value <= 0:
            _dataset_error(
                spec,
                "reported count must be a positive integer",
                source_label,
                field_name,
            )
    if (
        summary.workload != config.workload
        or summary.worker_count != config.worker_count
    ):
        _dataset_error(
            spec,
            "summary workload or worker count disagrees with configuration",
            source_label,
            "summary identification",
        )
    if config.configured_batch_count != summary.completed_batch_count:
        _dataset_error(
            spec,
            "configured batch count disagrees with report summary",
            source_label,
            "completed_batch_count",
        )
    if len(record.batches) != summary.completed_batch_count:
        _dataset_error(
            spec,
            (
                f"record contains {len(record.batches)} batches, summary "
                f"reports {summary.completed_batch_count}"
            ),
            source_label,
            "batches",
        )
    if [batch.batch_number for batch in record.batches] != list(
        range(1, summary.completed_batch_count + 1)
    ):
        _dataset_error(
            spec,
            "batch numbers are not sequential",
            source_label,
            "batch_number",
        )
    if any(
        batch.completed_operations != config.worker_count
        for batch in record.batches
    ):
        _dataset_error(
            spec,
            "a batch operation count does not equal configured workers",
            source_label,
            "completed_operations",
        )
    operation_sum = sum(
        batch.completed_operations for batch in record.batches
    )
    if operation_sum != summary.completed_operation_count:
        _dataset_error(
            spec,
            (
                f"batch rows sum to {operation_sum} operations, report "
                f"summary has {summary.completed_operation_count}"
            ),
            source_label,
            "completed_operation_count",
        )
    sample_sum = sum(batch.memory_sample_count for batch in record.batches)
    if sample_sum != summary.total_memory_sample_count:
        _dataset_error(
            spec,
            (
                f"batch rows sum to {sample_sum} samples, report summary "
                f"has {summary.total_memory_sample_count}"
            ),
            source_label,
            "total_memory_sample_count",
        )
    interval_sum = sum(
        max(0, batch.memory_sample_count - 1)
        for batch in record.batches
    )
    if interval_sum != summary.adjacent_sample_interval_count:
        _dataset_error(
            spec,
            (
                f"batch rows imply {interval_sum} intervals, report summary "
                f"has {summary.adjacent_sample_interval_count}"
            ),
            source_label,
            "adjacent_sample_interval_count",
        )
    interval_statistics = summary.adjacent_sample_interval_statistics
    if (
        interval_statistics is None
        and summary.adjacent_sample_interval_count != 0
    ) or (
        interval_statistics is not None
        and interval_statistics.count != summary.adjacent_sample_interval_count
    ):
        _dataset_error(
            spec,
            "adjacent-sample statistics count disagrees with report summary",
            source_label,
            "adjacent_sample_interval_statistics",
        )
    if summary.duration_statistics.count != summary.completed_batch_count:
        _dataset_error(
            spec,
            "duration statistics count disagrees with completed batches",
            source_label,
            "duration_statistics.count",
        )
    if summary.throughput_statistics.count != summary.completed_batch_count:
        _dataset_error(
            spec,
            "throughput statistics count disagrees with completed batches",
            source_label,
            "throughput_statistics.count",
        )
    for statistics in (
        summary.batch_rss_statistics.baseline_rss,
        summary.batch_rss_statistics.peak_rss,
        summary.batch_rss_statistics.final_rss,
        summary.batch_rss_statistics.incremental_rss,
        summary.batch_rss_statistics.residual_rss,
    ):
        if statistics.count != summary.completed_batch_count:
            _dataset_error(
                spec,
                "RSS statistics count disagrees with completed batches",
                source_label,
                "batch_rss_statistics.count",
            )


def _validate_configuration_requirements(
    record: ExperimentRecord,
    spec: DatasetSpec,
    scenario: ExperimentScenario | None,
) -> None:
    config = record.config
    identifier = (
        scenario.experiment_identifier
        if scenario is not None
        else record.provenance.source_filename
    )
    requirements = spec.configuration_requirements
    if requirements.argon2_parameters is not None:
        expected_parameters = requirements.argon2_parameters
        actual_parameters = config.argon2_parameters
        for attribute in (
            "algorithm_type",
            "time_cost",
            "memory_cost_kib",
            "parallelism",
            "hash_length",
            "salt_length",
        ):
            expected_value = getattr(expected_parameters, attribute)
            if (
                expected_value is not None
                and getattr(actual_parameters, attribute) != expected_value
            ):
                _dataset_error(
                    spec,
                    (
                        f"expected {expected_value!r}, got "
                        f"{getattr(actual_parameters, attribute)!r}"
                    ),
                    identifier,
                    f"argon2_parameters.{attribute}",
                )
    for field_name in (
        "expected_memory_per_worker_mib",
        "estimated_memory_per_worker_mib",
        "minimum_available_memory_reserve_mib",
        "requested_sampling_interval_seconds",
        "configured_recovery_interval_seconds",
    ):
        expected_value = getattr(requirements, field_name)
        actual_value = getattr(config, field_name)
        if expected_value is not None and actual_value != expected_value:
            _dataset_error(
                spec,
                f"expected {expected_value}, got {actual_value}",
                identifier,
                field_name,
            )


def _control_configuration_values(
    config: ExperimentConfig,
) -> tuple[tuple[str, object], ...]:
    return (
        ("argon2_parameters.algorithm_type", config.argon2_parameters.algorithm_type),
        ("argon2_parameters.time_cost", config.argon2_parameters.time_cost),
        (
            "argon2_parameters.memory_cost_kib",
            config.argon2_parameters.memory_cost_kib,
        ),
        ("argon2_parameters.parallelism", config.argon2_parameters.parallelism),
        ("argon2_parameters.hash_length", config.argon2_parameters.hash_length),
        ("argon2_parameters.salt_length", config.argon2_parameters.salt_length),
        (
            "expected_memory_per_worker_mib",
            config.expected_memory_per_worker_mib,
        ),
        (
            "estimated_memory_per_worker_mib",
            config.estimated_memory_per_worker_mib,
        ),
        (
            "minimum_available_memory_reserve_mib",
            config.minimum_available_memory_reserve_mib,
        ),
        (
            "requested_sampling_interval_seconds",
            config.requested_sampling_interval_seconds,
        ),
        (
            "configured_recovery_interval_seconds",
            config.configured_recovery_interval_seconds,
        ),
    )


def _validate_uniform_configuration(
    experiments: list[ValidatedExperiment],
    spec: DatasetSpec,
    warnings: list[DatasetValidationWarning],
) -> None:
    if len(experiments) < 2:
        return
    reference = experiments[0]
    reference_values = dict(
        _control_configuration_values(reference.record.config)
    )
    for experiment in experiments[1:]:
        current_values = dict(
            _control_configuration_values(experiment.record.config)
        )
        for field_name, expected_value in reference_values.items():
            actual_value = current_values[field_name]
            if actual_value == expected_value:
                continue
            identifiers = tuple(
                item
                for item in (
                    reference.experiment_identifier
                    or reference.record.provenance.source_filename,
                    experiment.experiment_identifier
                    or experiment.record.provenance.source_filename,
                )
            )
            message = (
                f"controlled configuration differs for {field_name}: "
                f"{expected_value!r} vs {actual_value!r}"
            )
            if (
                spec.configuration_requirements
                .require_uniform_control_configuration
            ):
                raise DatasetValidationError(
                    message,
                    dataset_identifier=spec.dataset_identifier,
                    experiment_identifier=experiment.experiment_identifier,
                    field=field_name,
                )
            warnings.append(
                DatasetValidationWarning(
                    code="configuration-variation",
                    message=message,
                    origin="parsed report configuration",
                    field=field_name,
                    experiment_identifiers=identifiers,
                )
            )


def _environment_warnings(
    experiments: list[ValidatedExperiment],
    spec: DatasetSpec,
) -> tuple[DatasetValidationWarning, ...]:
    if len(experiments) < 2:
        return ()
    warnings: list[DatasetValidationWarning] = []
    required_fields = set(
        spec.environment_compatibility_policy.require_identical_fields
    )
    for field_name in _ENVIRONMENT_COMPARISON_FIELDS:
        values = [
            getattr(experiment.record.environment, field_name)
            for experiment in experiments
        ]
        if all(value == values[0] for value in values[1:]):
            continue
        identifiers = tuple(
            experiment.experiment_identifier
            or experiment.record.provenance.source_filename
            for experiment in experiments
        )
        rendered_values = tuple(repr(value) for value in values)
        message = (
            f"environment field {field_name!r} varies across experiments: "
            f"{rendered_values!r}"
        )
        if field_name in required_fields:
            raise DatasetValidationError(
                message,
                dataset_identifier=spec.dataset_identifier,
                field=f"environment.{field_name}",
            )
        warnings.append(
            DatasetValidationWarning(
                code="environment-variation",
                message=message,
                origin="parsed environment metadata",
                field=field_name,
                experiment_identifiers=identifiers,
            )
        )
    return tuple(warnings)


def _dataset_evidence_notes(
    experiments: list[ValidatedExperiment],
    spec: DatasetSpec,
) -> tuple[DatasetEvidenceNote, ...]:
    records = [experiment.record for experiment in experiments]
    notes: list[DatasetEvidenceNote] = []
    if any(
        record.provenance.numeric_measurements_are_rounded_report_values
        for record in records
    ):
        notes.append(
            DatasetEvidenceNote(
                origin="parsed report provenance",
                message=(
                    "Numeric measurements are rounded report values; full-precision "
                    "raw measurements are not available."
                ),
            )
        )
    if any(
        record.provenance.legacy_format_identifier
        == LEGACY_FORMAT_IDENTIFIER
        for record in records
    ):
        notes.append(
            DatasetEvidenceNote(
                origin="legacy report format",
                message="The historical report format has no embedded schema version.",
            )
        )
    if all(
        record.provenance.experiment_identifier is None
        for record in records
    ):
        notes.append(
            DatasetEvidenceNote(
                origin="dataset specification",
                message=(
                    "The FM identifiers are assigned externally by the dataset "
                    "specification; they are not embedded report identifiers."
                ),
            )
        )
    notes.append(
        DatasetEvidenceNote(
            origin="legacy report format",
            message=(
                "The supported reports do not embed a source commit identifier."
            ),
        )
    )
    if any(
        experiment.record.config.run_kind == "sustained"
        for experiment in experiments
    ):
        notes.append(
            DatasetEvidenceNote(
                origin="parsed report provenance",
                message=(
                    "Sustained classification is derived from filename provenance "
                    "and checked against parsed configuration; CLI mode remains "
                    "concurrent."
                ),
            )
        )
    notes.extend(spec.external_evidence_notes)
    return tuple(notes)


@contextmanager
def _decimal_calculation_context() -> Generator[None, None, None]:
    with localcontext() as context:
        context.prec = DECIMAL_CALCULATION_PRECISION
        context.rounding = ROUND_HALF_EVEN
        yield


def _require_finite_decimal(value: Decimal, field: str) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"{field} must be a finite Decimal")


def _mean_decimal(values: Sequence[Decimal]) -> Decimal:
    if not values:
        raise ValueError("at least one value is required to calculate a mean")
    return sum(values, Decimal(0)) / Decimal(len(values))


def _validate_analysis_dataset(
    dataset: ValidatedExperimentDataset,
) -> None:
    if not isinstance(dataset, ValidatedExperimentDataset):
        raise TypeError("dataset must be a ValidatedExperimentDataset")
    if not dataset.experiments:
        raise ValueError("memory analysis requires at least one experiment")
    identifiers: set[str] = set()
    for experiment in dataset.experiments:
        identifier = experiment.experiment_identifier
        if identifier is None or not identifier.strip():
            raise ValueError(
                "memory analysis requires externally assigned experiment identifiers"
            )
        if identifier in identifiers:
            raise ValueError(
                f"duplicate validated experiment identifier {identifier!r}"
            )
        identifiers.add(identifier)
        if not experiment.record.provenance.numeric_measurements_are_rounded_report_values:
            raise ValueError(
                f"{identifier}: expected rounded legacy report measurement provenance"
            )


def estimate_empirical_memory(
    dataset: ValidatedExperimentDataset,
) -> EmpiricalMemoryEstimate:
    """Estimate memory per worker as an equal-weighted mean of experiment ratios.

    Only concurrent experiment-level reported means are used. Sustained
    records and individual batch rows are excluded from coefficient fitting.
    """

    _validate_analysis_dataset(dataset)
    concurrent = sorted(
        dataset.concurrent_experiments,
        key=lambda item: item.experiment_identifier or "",
    )
    if not concurrent:
        raise ValueError("empirical memory estimation requires concurrent experiments")

    ratios: list[EmpiricalMemoryRatioObservation] = []
    with _decimal_calculation_context():
        for experiment in concurrent:
            identifier = experiment.experiment_identifier
            assert identifier is not None
            record = experiment.record
            workers = record.config.worker_count
            if type(workers) is not int or workers <= 0:
                raise ValueError(
                    f"{identifier}: worker count must be a positive integer"
                )
            observed = record.summary.batch_rss_statistics.incremental_rss.mean
            _require_finite_decimal(
                observed,
                f"{identifier}.reported_mean_incremental_rss_mib",
            )
            if observed < 0:
                raise ValueError(
                    f"{identifier}: mean incremental RSS must be nonnegative"
                )
            ratio = observed / Decimal(workers)
            ratios.append(
                EmpiricalMemoryRatioObservation(
                    experiment_identifier=identifier,
                    workload=_normalize_workload(record.config.workload),
                    run_kind=record.config.run_kind,
                    worker_count=workers,
                    observed_mean_incremental_rss_mib=observed,
                    observed_memory_per_worker_mib=ratio,
                    numeric_measurements_are_rounded_report_values=(
                        record.provenance.numeric_measurements_are_rounded_report_values
                    ),
                )
            )

        all_ratios = [
            item.observed_memory_per_worker_mib
            for item in ratios
        ]
        hashing_ratios = [
            item.observed_memory_per_worker_mib
            for item in ratios
            if item.workload == "hashing"
        ]
        verification_ratios = [
            item.observed_memory_per_worker_mib
            for item in ratios
            if item.workload == "verification"
        ]
        return EmpiricalMemoryEstimate(
            coefficient_mib_per_worker=_mean_decimal(all_ratios),
            hashing_coefficient_mib_per_worker=(
                _mean_decimal(hashing_ratios) if hashing_ratios else None
            ),
            verification_coefficient_mib_per_worker=(
                _mean_decimal(verification_ratios)
                if verification_ratios
                else None
            ),
            observation_count=len(ratios),
            hashing_observation_count=len(hashing_ratios),
            verification_observation_count=len(verification_ratios),
            experiment_ratios=tuple(ratios),
            minimum_ratio_mib_per_worker=min(all_ratios),
            maximum_ratio_mib_per_worker=max(all_ratios),
            median_ratio_mib_per_worker=median(all_ratios),
            population_standard_deviation_mib_per_worker=(
                _decimal_population_stdev(all_ratios)
            ),
            coefficient_derivation_method=(
                "Equally weighted arithmetic mean of concurrent "
                "experiment-level mean-incremental-RSS-per-worker ratios; "
                "not an ordinary least-squares regression coefficient."
            ),
        )


def _residual_statistics(
    signed_errors: Sequence[Decimal],
) -> tuple[Decimal, Decimal, Decimal, Decimal]:
    if not signed_errors:
        raise ValueError("at least one residual is required")
    with _decimal_calculation_context():
        absolute_errors = [abs(error) for error in signed_errors]
        sum_squared_errors = sum(
            (error * error for error in signed_errors),
            Decimal(0),
        )
        mean_absolute_error = _mean_decimal(absolute_errors)
        root_mean_squared_error = (
            sum_squared_errors / Decimal(len(signed_errors))
        ).sqrt()
        return (
            sum_squared_errors,
            mean_absolute_error,
            root_mean_squared_error,
            max(absolute_errors),
        )


def _build_regression_predictions(
    observations: Sequence[RegressionObservation],
    *,
    slope: Decimal,
    intercept: Decimal,
) -> tuple[RegressionPrediction, ...]:
    with _decimal_calculation_context():
        predictions: list[RegressionPrediction] = []
        for observation in observations:
            predicted = (
                intercept
                + slope * Decimal(observation.worker_count)
            )
            predictions.append(
                RegressionPrediction(
                    experiment_identifier=observation.experiment_identifier,
                    workload=observation.workload,
                    worker_count=observation.worker_count,
                    observed_mean_incremental_rss_mib=(
                        observation.observed_mean_incremental_rss_mib
                    ),
                    predicted_incremental_rss_mib=predicted,
                    residual_mib=(
                        observation.observed_mean_incremental_rss_mib
                        - predicted
                    ),
                    numeric_measurements_are_rounded_report_values=(
                        observation.numeric_measurements_are_rounded_report_values
                    ),
                )
            )
    return tuple(predictions)


def calculate_prediction_error_statistics(
    observations: Sequence[MemoryPredictionObservation],
) -> PredictionErrorStatistics:
    """Calculate aggregate errors without hiding undefined percentage metrics."""

    if not isinstance(observations, Sequence) or isinstance(
        observations,
        (str, bytes),
    ):
        raise TypeError("observations must be a sequence")
    if not observations:
        raise ValueError("at least one prediction observation is required")
    if any(
        not isinstance(item, MemoryPredictionObservation)
        for item in observations
    ):
        raise TypeError(
            "all observations must be MemoryPredictionObservation instances"
        )

    model_identifiers = {item.model_identifier for item in observations}
    levels = {item.observation_level for item in observations}
    if len(model_identifiers) != 1:
        raise ValueError("all observations must belong to one prediction model")
    if len(levels) != 1:
        raise ValueError("experiment and batch observations cannot be pooled")
    identities = [
        (
            item.experiment_identifier,
            item.observation_level,
            item.batch_number,
        )
        for item in observations
    ]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate prediction observations are not allowed")

    with _decimal_calculation_context():
        signed_errors = [
            item.signed_prediction_error_mib
            for item in observations
        ]
        (
            _,
            mean_absolute_error,
            root_mean_squared_error,
            maximum_absolute_error,
        ) = _residual_statistics(signed_errors)
        expected_percentages = [
            item.expected_denominator_percentage_error
            for item in observations
        ]
        observed_percentages = [
            item.observed_denominator_absolute_percentage_error
            for item in observations
        ]
        defined_expected = [
            value for value in expected_percentages if value is not None
        ]
        defined_observed = [
            value for value in observed_percentages if value is not None
        ]
        expected_undefined_count = len(observations) - len(defined_expected)
        observed_undefined_count = len(observations) - len(defined_observed)
        return PredictionErrorStatistics(
            observation_count=len(observations),
            expected_denominator_percentage_observation_count=len(
                defined_expected
            ),
            undefined_expected_denominator_percentage_count=(
                expected_undefined_count
            ),
            conventional_mape_observation_count=len(defined_observed),
            undefined_conventional_mape_count=observed_undefined_count,
            mean_signed_error_mib=_mean_decimal(signed_errors),
            mean_absolute_error_mib=mean_absolute_error,
            root_mean_squared_error_mib=root_mean_squared_error,
            mean_expected_denominator_percentage_error=(
                _mean_decimal(defined_expected)
                if expected_undefined_count == 0
                else None
            ),
            conventional_mape=(
                _mean_decimal(defined_observed)
                if observed_undefined_count == 0
                else None
            ),
            minimum_signed_error_mib=min(signed_errors),
            maximum_signed_error_mib=max(signed_errors),
            maximum_absolute_error_mib=maximum_absolute_error,
            underprediction_count=sum(error > 0 for error in signed_errors),
            overprediction_count=sum(error < 0 for error in signed_errors),
            exact_prediction_count=sum(error == 0 for error in signed_errors),
        )


def analyze_memory_predictions(
    dataset: ValidatedExperimentDataset,
    *,
    planning_memory_per_worker_mib: Decimal | None = None,
) -> ComparativeMemoryPredictionAnalysis:
    """Compare theoretical, empirical and preliminary planning models.

    All calculations use Decimal arithmetic with 34 significant digits and
    ROUND_HALF_EVEN. Intermediate values are not presentation-rounded. The
    input measurements themselves are rounded values from legacy reports.
    """

    _validate_analysis_dataset(dataset)
    theoretical_coefficient = _theoretical_memory_coefficient(dataset)
    empirical_estimate = estimate_empirical_memory(dataset)
    if planning_memory_per_worker_mib is None:
        planning_coefficient = _default_planning_coefficient(dataset)
        planning_method = (
            "Derived from the validated advisory estimated-memory-per-worker "
            "configuration; preliminary planning assumption, not a validated "
            "production safety limit."
        )
    else:
        planning_coefficient = planning_memory_per_worker_mib
        _require_finite_decimal(
            planning_coefficient,
            "planning_memory_per_worker_mib",
        )
        if planning_coefficient <= 0:
            raise ValueError("planning coefficient must be positive")
        planning_method = (
            "Explicit caller-supplied planning coefficient; preliminary "
            "planning assumption, not a validated production safety limit."
        )

    theoretical_model = MemoryPredictionModel(
        model_identifier="theoretical-argon2-memory",
        description="Argon2 theoretical memory cost scaled by configured workers.",
        coefficient_mib_per_worker=theoretical_coefficient,
        coefficient_derivation_method=(
            "Argon2 memory_cost_kib / 1024, validated against each "
            "experiment's configured expected memory per worker."
        ),
    )
    empirical_model = MemoryPredictionModel(
        model_identifier="empirical-concurrent-mean-of-ratios",
        description=(
            "Equal-weighted empirical concurrent memory estimate per worker."
        ),
        coefficient_mib_per_worker=(
            empirical_estimate.coefficient_mib_per_worker
        ),
        coefficient_derivation_method=(
            empirical_estimate.coefficient_derivation_method
        ),
    )
    planning_model = MemoryPredictionModel(
        model_identifier="preliminary-planning-assumption",
        description=(
            "Advisory memory planning coefficient; not a production safety limit."
        ),
        coefficient_mib_per_worker=planning_coefficient,
        coefficient_derivation_method=planning_method,
    )
    models = (theoretical_model, empirical_model, planning_model)
    concurrent = tuple(
        sorted(
            dataset.concurrent_experiments,
            key=lambda item: item.experiment_identifier or "",
        )
    )
    sustained = tuple(
        sorted(
            dataset.sustained_experiments,
            key=lambda item: item.experiment_identifier or "",
        )
    )
    cohorts: tuple[
        tuple[
            Literal[
                "concurrent_experiment",
                "concurrent_batch",
                "sustained_experiment",
                "sustained_batch",
            ],
            tuple[ValidatedExperiment, ...],
            Literal["experiment_mean", "batch"],
        ],
        ...,
    ] = (
        ("concurrent_experiment", concurrent, "experiment_mean"),
        ("concurrent_batch", concurrent, "batch"),
        ("sustained_experiment", sustained, "experiment_mean"),
        ("sustained_batch", sustained, "batch"),
    )

    evaluations: list[MemoryModelEvaluation] = []
    for group, cohort, level in cohorts:
        if not cohort:
            continue
        for model in models:
            observations = _prediction_observations_for_cohort(
                model,
                cohort,
                level,
            )
            design = (
                "In-sample comparison against the concurrent experiments used "
                "to estimate the empirical coefficient; not independent "
                "predictive validation."
                if group.startswith("concurrent")
                else "Sustained comparison; sustained observations were "
                "excluded from empirical coefficient fitting and do not "
                "constitute independent validation."
            )
            if level == "batch":
                design += (
                    " Batch rows are reported rounded observations and are "
                    "not independent repeated experiments."
                )
            evaluations.append(
                MemoryModelEvaluation(
                    model=model,
                    evaluation_group=group,
                    observations=observations,
                    error_statistics=calculate_prediction_error_statistics(
                        observations
                    ),
                    evaluation_design=design,
                )
            )

    with _decimal_calculation_context():
        allowance = (
            planning_coefficient
            - empirical_estimate.coefficient_mib_per_worker
        )
        allowance_percentage = (
            allowance
            / empirical_estimate.coefficient_mib_per_worker
            * Decimal(100)
            if empirical_estimate.coefficient_mib_per_worker != 0
            else None
        )

    return ComparativeMemoryPredictionAnalysis(
        dataset_identifier=dataset.dataset_identifier,
        theoretical_model=theoretical_model,
        empirical_model=empirical_model,
        planning_model=planning_model,
        empirical_estimate=empirical_estimate,
        evaluations=tuple(evaluations),
        planning_allowance_mib=allowance,
        planning_allowance_percentage=allowance_percentage,
        calculation_precision=DECIMAL_CALCULATION_PRECISION,
        methodological_notes=(
            (
                "Calculated metrics are derived from rounded report values, "
                "not raw measurements."
            ),
            (
                "The empirical coefficient is the equally weighted mean of "
                "concurrent experiment-level ratios, not an ordinary least-squares "
                "coefficient; sustained experiments are excluded from fitting."
            ),
            (
                "Concurrent evaluations are in-sample comparisons. Sustained "
                "evaluations are descriptive comparisons, not independent "
                "predictive validation."
            ),
            (
                "Batch-level observations are kept separate from experiment-level "
                "means and are not treated as independent experiments."
            ),
            (
                "The planning coefficient is a preliminary assumption, not a "
                "validated production safety limit."
            ),
            (
                "Conventional MAPE is None for a group if any observed value is "
                "zero; the undefined observation count is reported explicitly."
            ),
        ),
    )


def _theoretical_memory_coefficient(
    dataset: ValidatedExperimentDataset,
) -> Decimal:
    coefficients: list[tuple[str, Decimal]] = []
    for experiment in dataset.experiments:
        identifier = experiment.experiment_identifier
        assert identifier is not None
        config = experiment.record.config
        memory_cost_kib = config.argon2_parameters.memory_cost_kib
        if type(memory_cost_kib) is not int or memory_cost_kib <= 0:
            raise ValueError(
                f"{identifier}: positive Argon2 memory_cost_kib is required"
            )
        expected_memory = config.expected_memory_per_worker_mib
        _require_finite_decimal(
            expected_memory,
            f"{identifier}.expected_memory_per_worker_mib",
        )
        with _decimal_calculation_context():
            coefficient = Decimal(memory_cost_kib) / Decimal(1024)
        if expected_memory <= 0:
            raise ValueError(
                f"{identifier}: expected memory per worker must be positive"
            )
        tolerance = _half_quantum(expected_memory)
        if abs(expected_memory - coefficient) > tolerance:
            raise ValueError(
                f"{identifier}: Argon2-derived coefficient {coefficient} MiB "
                f"does not agree with configured expected memory "
                f"{expected_memory} MiB within displayed precision"
            )
        coefficients.append((identifier, coefficient))

    first_identifier, first_coefficient = coefficients[0]
    for identifier, coefficient in coefficients[1:]:
        if coefficient != first_coefficient:
            raise ValueError(
                f"{identifier}: theoretical memory coefficient {coefficient} "
                f"MiB differs from {first_identifier}'s {first_coefficient} MiB"
            )
    return first_coefficient


def _default_planning_coefficient(
    dataset: ValidatedExperimentDataset,
) -> Decimal:
    estimates: list[tuple[str, Decimal]] = []
    for experiment in dataset.experiments:
        identifier = experiment.experiment_identifier
        assert identifier is not None
        estimate = experiment.record.config.estimated_memory_per_worker_mib
        _require_finite_decimal(
            estimate,
            f"{identifier}.estimated_memory_per_worker_mib",
        )
        if estimate <= 0:
            raise ValueError(
                f"{identifier}: advisory planning coefficient must be positive"
            )
        estimates.append((identifier, estimate))
    first_identifier, first_estimate = estimates[0]
    for identifier, estimate in estimates[1:]:
        if estimate != first_estimate:
            raise ValueError(
                f"{identifier}: advisory estimate {estimate} MiB differs from "
                f"{first_identifier}'s {first_estimate} MiB; provide an explicit "
                "planning coefficient"
            )
    return first_estimate


def _prediction_observations_for_cohort(
    model: MemoryPredictionModel,
    cohort: tuple[ValidatedExperiment, ...],
    level: Literal["experiment_mean", "batch"],
) -> tuple[MemoryPredictionObservation, ...]:
    observations: list[MemoryPredictionObservation] = []
    with _decimal_calculation_context():
        for experiment in cohort:
            identifier = experiment.experiment_identifier
            if identifier is None:
                raise ValueError(
                    "prediction analysis requires assigned experiment identifiers"
                )
            record = experiment.record
            config = record.config
            workload = _normalize_workload(config.workload)
            predicted = (
                Decimal(config.worker_count)
                * model.coefficient_mib_per_worker
            )
            if level == "experiment_mean":
                observed = (
                    record.summary.batch_rss_statistics.incremental_rss.mean
                )
                observations.append(
                    MemoryPredictionObservation(
                        model_identifier=model.model_identifier,
                        experiment_identifier=identifier,
                        workload=workload,
                        run_kind=config.run_kind,
                        observation_level="experiment_mean",
                        worker_count=config.worker_count,
                        observed_incremental_rss_mib=observed,
                        predicted_incremental_rss_mib=predicted,
                        numeric_measurements_are_rounded_report_values=(
                            record.provenance.numeric_measurements_are_rounded_report_values
                        ),
                    )
                )
                continue
            for batch in sorted(record.batches, key=lambda item: item.batch_number):
                observations.append(
                    MemoryPredictionObservation(
                        model_identifier=model.model_identifier,
                        experiment_identifier=identifier,
                        workload=workload,
                        run_kind=config.run_kind,
                        observation_level="batch",
                        worker_count=config.worker_count,
                        observed_incremental_rss_mib=batch.incremental_rss_mib,
                        predicted_incremental_rss_mib=predicted,
                        batch_number=batch.batch_number,
                        numeric_measurements_are_rounded_report_values=(
                            record.provenance.numeric_measurements_are_rounded_report_values
                        ),
                    )
                )
    return tuple(observations)


def fit_linear_regression(
    observations: Sequence[RegressionObservation],
    *,
    through_origin: bool = False,
) -> LinearRegressionResult:
    """Fit an experiment-level memory regression using 34-digit Decimal math.

    At least two observations are required for either method. The ordinary
    least-squares model includes an intercept and reports centered R-squared.
    Through-origin regression fixes the intercept at zero and intentionally
    omits R-squared because its uncentered alternative is not comparable to
    conventional centered R-squared.
    """

    if not isinstance(observations, Sequence) or isinstance(
        observations,
        (str, bytes),
    ):
        raise TypeError("observations must be a sequence")
    if type(through_origin) is not bool:
        raise TypeError("through_origin must be a boolean")
    if len(observations) < 2:
        raise ValueError("linear regression requires at least two observations")
    if any(
        not isinstance(item, RegressionObservation)
        for item in observations
    ):
        raise TypeError(
            "all observations must be RegressionObservation instances"
        )
    identifiers = [item.experiment_identifier for item in observations]
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("regression observations must have unique experiment identifiers")

    ordered = tuple(
        sorted(
            observations,
            key=lambda item: (
                item.worker_count,
                item.workload,
                item.experiment_identifier,
            ),
        )
    )
    x_values = tuple(Decimal(item.worker_count) for item in ordered)
    y_values = tuple(
        item.observed_mean_incremental_rss_mib
        for item in ordered
    )

    with _decimal_calculation_context():
        if through_origin:
            denominator = sum(
                (x_value * x_value for x_value in x_values),
                Decimal(0),
            )
            if denominator == 0:
                raise ValueError(
                    "through-origin regression denominator must be nonzero"
                )
            slope = sum(
                (
                    x_value * y_value
                    for x_value, y_value in zip(
                        x_values,
                        y_values,
                        strict=True,
                    )
                ),
                Decimal(0),
            ) / denominator
            intercept = Decimal(0)
            method: Literal["ordinary_least_squares", "through_origin"] = (
                "through_origin"
            )
            r_squared = None
            r_squared_status: Literal[
                "defined",
                "undefined_zero_dependent_variance",
                "not_reported_for_through_origin",
            ] = "not_reported_for_through_origin"
            methodology = (
                "Constrained least squares through the origin: "
                "slope = sum(x*y) / sum(x^2), intercept = 0. R-squared is "
                "omitted because uncentered R-squared is not directly "
                "comparable with centered R-squared."
            )
        else:
            mean_x = _mean_decimal(x_values)
            mean_y = _mean_decimal(y_values)
            centered_x_sum_squares = sum(
                ((x_value - mean_x) ** 2 for x_value in x_values),
                Decimal(0),
            )
            if centered_x_sum_squares == 0:
                raise ValueError(
                    "ordinary least-squares regression requires nonzero "
                    "worker-count variance"
                )
            centered_xy_sum = sum(
                (
                    (x_value - mean_x) * (y_value - mean_y)
                    for x_value, y_value in zip(
                        x_values,
                        y_values,
                        strict=True,
                    )
                ),
                Decimal(0),
            )
            slope = centered_xy_sum / centered_x_sum_squares
            intercept = mean_y - slope * mean_x
            method = "ordinary_least_squares"
            methodology = (
                "Ordinary least squares with an intercept: "
                "slope = sum((x-mean_x)*(y-mean_y)) / sum((x-mean_x)^2), "
                "intercept = mean_y - slope*mean_x."
            )
            r_squared = None
            r_squared_status = "undefined_zero_dependent_variance"

        predictions = _build_regression_predictions(
            ordered,
            slope=slope,
            intercept=intercept,
        )
        residuals = tuple(item.residual_mib for item in predictions)
        sum_squared_errors, mean_absolute_error, root_mean_squared_error, max_abs = (
            _residual_statistics(residuals)
        )
        if not through_origin:
            centered_y_sum_squares = sum(
                ((y_value - mean_y) ** 2 for y_value in y_values),
                Decimal(0),
            )
            if centered_y_sum_squares != 0:
                r_squared = (
                    Decimal(1)
                    - sum_squared_errors / centered_y_sum_squares
                )
                r_squared_status = "defined"

        return LinearRegressionResult(
            regression_method=method,
            observation_count=len(ordered),
            slope_mib_per_worker=slope,
            intercept_mib=intercept,
            sum_squared_errors_mib_squared=sum_squared_errors,
            r_squared=r_squared,
            r_squared_status=r_squared_status,
            mean_absolute_error_mib=mean_absolute_error,
            root_mean_squared_error_mib=root_mean_squared_error,
            maximum_absolute_residual_mib=max_abs,
            predictions=predictions,
            fitting_methodology=methodology,
            numeric_measurements_are_rounded_report_values=all(
                item.numeric_measurements_are_rounded_report_values
                for item in ordered
            ),
        )


def analyze_memory_scaling(
    dataset: ValidatedExperimentDataset,
    *,
    planning_memory_per_worker_mib: Decimal | None = None,
) -> ComparativeMemoryScalingAnalysis:
    """Analyze descriptive memory scaling for the formal concurrent cohorts.

    The regression unit is one reported experiment mean, not a batch row. All
    calculations use Decimal arithmetic with 34 significant digits and
    ROUND_HALF_EVEN. The fitted models are evaluated in-sample.
    """

    _validate_analysis_dataset(dataset)
    cohorts = _concurrent_regression_cohorts(dataset)
    prediction_analysis = analyze_memory_predictions(
        dataset,
        planning_memory_per_worker_mib=planning_memory_per_worker_mib,
    )
    if (
        prediction_analysis.empirical_estimate.hashing_coefficient_mib_per_worker
        is None
        or prediction_analysis.empirical_estimate.verification_coefficient_mib_per_worker
        is None
    ):
        raise ValueError(
            "both hashing and verification concurrent ratios are required"
        )

    theoretical_slope = (
        prediction_analysis.theoretical_model.coefficient_mib_per_worker
    )
    planning_slope = (
        prediction_analysis.planning_model.coefficient_mib_per_worker
    )
    theoretical_model = (
        prediction_analysis.theoretical_model.model_identifier,
        "Theoretical Argon2",
        theoretical_slope,
        "Argon2 memory cost per worker; zero intercept.",
    )
    planning_model = (
        prediction_analysis.planning_model.model_identifier,
        "Preliminary planning",
        planning_slope,
        "Advisory configured memory per worker; zero intercept; not a "
        "production safety limit.",
    )

    hashing = _analyze_memory_cohort(
        "hashing",
        cohorts["hashing"],
        empirical_slope=(
            prediction_analysis.empirical_estimate
            .hashing_coefficient_mib_per_worker
        ),
        theoretical_slope=theoretical_slope,
        planning_slope=planning_slope,
        theoretical_model=theoretical_model,
        planning_model=planning_model,
    )
    verification = _analyze_memory_cohort(
        "verification",
        cohorts["verification"],
        empirical_slope=(
            prediction_analysis.empirical_estimate
            .verification_coefficient_mib_per_worker
        ),
        theoretical_slope=theoretical_slope,
        planning_slope=planning_slope,
        theoretical_model=theoretical_model,
        planning_model=planning_model,
    )
    combined_observations = tuple(
        sorted(
            (*cohorts["hashing"], *cohorts["verification"]),
            key=lambda item: (
                item.worker_count,
                item.workload,
                item.experiment_identifier,
            ),
        )
    )
    combined = _analyze_memory_cohort(
        "combined",
        combined_observations,
        empirical_slope=(
            prediction_analysis.empirical_model.coefficient_mib_per_worker
        ),
        theoretical_slope=theoretical_slope,
        planning_slope=planning_slope,
        theoretical_model=theoretical_model,
        planning_model=planning_model,
    )

    return ComparativeMemoryScalingAnalysis(
        dataset_identifier=dataset.dataset_identifier,
        hashing=hashing,
        verification=verification,
        combined=combined,
        calculation_precision=DECIMAL_CALCULATION_PRECISION,
        methodological_notes=(
            (
                "Each workload has four concurrent worker configurations "
                "(1, 2, 4, and 8) and one formal experiment per configuration."
            ),
            (
                "Regression uses one experiment-level reported mean per "
                "experiment; individual batch rows are not independent "
                "regression observations."
            ),
            (
                "Historical measurements are rounded report values. The "
                "measured quantity is process-wide RSS, not isolated Argon2 "
                "allocations."
            ),
            (
                "Background system activity was uncontrolled; regression "
                "coefficients are descriptive and have no causal "
                "interpretation."
            ),
            (
                "All fitted-model comparisons are in-sample. No statistical "
                "significance claims or production capacity guarantees are "
                "made."
            ),
            (
                "Extrapolation beyond eight workers is unvalidated. A "
                "preliminary planning model's deliberate overprediction is "
                "not an implementation defect."
            ),
        ),
    )


def _concurrent_regression_cohorts(
    dataset: ValidatedExperimentDataset,
) -> dict[str, tuple[RegressionObservation, ...]]:
    expected_workers = (1, 2, 4, 8)
    grouped: dict[str, dict[int, list[RegressionObservation]]] = {
        "hashing": {worker_count: [] for worker_count in expected_workers},
        "verification": {worker_count: [] for worker_count in expected_workers},
    }
    for experiment in dataset.concurrent_experiments:
        record = experiment.record
        workload = _normalize_workload(record.config.workload)
        worker_count = record.config.worker_count
        if worker_count not in expected_workers:
            raise ValueError(
                f"{experiment.experiment_identifier}: unsupported concurrent "
                f"worker configuration {worker_count}; expected {expected_workers}"
            )
        identifier = experiment.experiment_identifier
        if identifier is None:
            raise ValueError(
                "memory scaling requires externally assigned experiment identifiers"
            )
        observed = record.summary.batch_rss_statistics.incremental_rss.mean
        _require_finite_decimal(
            observed,
            f"{identifier}.reported_mean_incremental_rss_mib",
        )
        if observed < 0:
            raise ValueError(
                f"{identifier}: reported mean incremental RSS must be nonnegative"
            )
        grouped[workload][worker_count].append(
            RegressionObservation(
                experiment_identifier=identifier,
                workload=workload,
                worker_count=worker_count,
                observed_mean_incremental_rss_mib=observed,
                numeric_measurements_are_rounded_report_values=(
                    record.provenance.numeric_measurements_are_rounded_report_values
                ),
            )
        )

    cohorts: dict[str, tuple[RegressionObservation, ...]] = {}
    for workload, by_worker_count in grouped.items():
        observations: list[RegressionObservation] = []
        for worker_count in expected_workers:
            matches = by_worker_count[worker_count]
            if len(matches) != 1:
                raise ValueError(
                    f"{workload}: expected exactly one concurrent experiment "
                    f"at {worker_count} workers, found {len(matches)}"
                )
            observations.extend(matches)
        cohorts[workload] = tuple(observations)
    return cohorts


def _analyze_memory_cohort(
    cohort: Literal["hashing", "verification", "combined"],
    observations: tuple[RegressionObservation, ...],
    *,
    empirical_slope: Decimal,
    theoretical_slope: Decimal,
    planning_slope: Decimal,
    theoretical_model: tuple[str, str, Decimal, str],
    planning_model: tuple[str, str, Decimal, str],
) -> MemoryScalingAnalysis:
    ols = fit_linear_regression(observations)
    through_origin = fit_linear_regression(
        observations,
        through_origin=True,
    )
    fixed_models = (
        (
            theoretical_model[0],
            theoretical_model[1],
            theoretical_slope,
            Decimal(0),
            theoretical_model[3],
        ),
        (
            "empirical-concurrent-mean-of-ratios",
            "Empirical mean-of-ratios",
            empirical_slope,
            Decimal(0),
            (
                "Equally weighted mean of experiment-level incremental-RSS "
                "per-worker ratios for the applicable cohort; zero intercept."
            ),
        ),
        (
            planning_model[0],
            planning_model[1],
            planning_slope,
            Decimal(0),
            planning_model[3],
        ),
    )
    comparisons = [
        _compare_memory_model(
            cohort,
            observations,
            model_identifier=model_identifier,
            model_label=model_label,
            slope=slope,
            intercept=intercept,
            methodology=methodology,
        )
        for (
            model_identifier,
            model_label,
            slope,
            intercept,
            methodology,
        ) in fixed_models
    ]
    comparisons.extend(
        (
            _compare_memory_model(
                cohort,
                observations,
                model_identifier="ordinary-least-squares",
                model_label="Ordinary least squares",
                slope=ols.slope_mib_per_worker,
                intercept=ols.intercept_mib,
                methodology=ols.fitting_methodology,
            ),
            _compare_memory_model(
                cohort,
                observations,
                model_identifier="regression-through-origin",
                model_label="Regression through origin",
                slope=through_origin.slope_mib_per_worker,
                intercept=through_origin.intercept_mib,
                methodology=through_origin.fitting_methodology,
            ),
        )
    )
    scaling_points = (
        _memory_scaling_points(observations)
        if cohort != "combined"
        else ()
    )
    return MemoryScalingAnalysis(
        cohort=cohort,
        observations=observations,
        scaling_points=scaling_points,
        ordinary_least_squares=ols,
        through_origin=through_origin,
        model_comparisons=tuple(comparisons),
    )


def _compare_memory_model(
    cohort: str,
    observations: tuple[RegressionObservation, ...],
    *,
    model_identifier: str,
    model_label: str,
    slope: Decimal,
    intercept: Decimal,
    methodology: str,
) -> MemoryModelComparison:
    predictions = _build_regression_predictions(
        observations,
        slope=slope,
        intercept=intercept,
    )
    residuals = tuple(item.residual_mib for item in predictions)
    sse, mae, rmse, max_abs = _residual_statistics(residuals)
    return MemoryModelComparison(
        model_identifier=model_identifier,
        model_label=model_label,
        observation_count=len(observations),
        slope_mib_per_worker=slope,
        intercept_mib=intercept,
        sum_squared_errors_mib_squared=sse,
        mean_absolute_error_mib=mae,
        root_mean_squared_error_mib=rmse,
        maximum_absolute_residual_mib=max_abs,
        evaluation_design=(
            f"In-sample comparison for the {cohort} cohort; all models use "
            f"the same {len(observations)} concurrent experiment-level means."
        ),
        fitting_methodology=methodology,
        numeric_measurements_are_rounded_report_values=all(
            item.numeric_measurements_are_rounded_report_values
            for item in observations
        ),
    )


def _memory_scaling_points(
    observations: tuple[RegressionObservation, ...],
) -> tuple[MemoryScalingPoint, ...]:
    ordered = tuple(sorted(observations, key=lambda item: item.worker_count))
    one_worker = next(
        item for item in ordered if item.worker_count == 1
    )
    previous: RegressionObservation | None = None
    points: list[MemoryScalingPoint] = []
    with _decimal_calculation_context():
        for observation in ordered:
            observed_scaling = (
                observation.observed_mean_incremental_rss_mib
                / one_worker.observed_mean_incremental_rss_mib
                if one_worker.observed_mean_incremental_rss_mib != 0
                else None
            )
            marginal_increase = (
                observation.observed_mean_incremental_rss_mib
                - previous.observed_mean_incremental_rss_mib
                if previous is not None
                else None
            )
            marginal_per_worker = (
                marginal_increase
                / Decimal(observation.worker_count - previous.worker_count)
                if previous is not None and marginal_increase is not None
                else None
            )
            points.append(
                MemoryScalingPoint(
                    experiment_identifier=observation.experiment_identifier,
                    worker_count=observation.worker_count,
                    observed_mean_incremental_rss_mib=(
                        observation.observed_mean_incremental_rss_mib
                    ),
                    observed_scaling_relative_to_one_worker=observed_scaling,
                    theoretical_scaling_relative_to_one_worker=(
                        Decimal(observation.worker_count)
                    ),
                    observed_memory_per_worker_mib=(
                        observation.observed_mean_incremental_rss_mib
                        / Decimal(observation.worker_count)
                    ),
                    previous_worker_count=(
                        previous.worker_count if previous is not None else None
                    ),
                    marginal_memory_increase_mib=marginal_increase,
                    marginal_memory_increase_per_additional_worker_mib=(
                        marginal_per_worker
                    ),
                    numeric_measurements_are_rounded_report_values=(
                        observation.numeric_measurements_are_rounded_report_values
                    ),
                )
            )
            previous = observation
    return tuple(points)


def compare_metric(
    hashing_value: Decimal,
    verification_value: Decimal,
    *,
    metric_name: str,
    unit: str,
    hashing_observation_count: int = 1,
    verification_observation_count: int = 1,
    numeric_measurements_are_rounded_report_values: bool = False,
) -> MetricComparison:
    """Compare verification with hashing as the reference workload."""

    if not isinstance(metric_name, str) or not metric_name.strip():
        raise ValueError("metric_name must not be empty")
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("unit must not be empty")
    for field_name, count in (
        ("hashing_observation_count", hashing_observation_count),
        ("verification_observation_count", verification_observation_count),
    ):
        if type(count) is not int or count <= 0:
            raise ValueError(f"{field_name} must be a positive integer")
    if type(numeric_measurements_are_rounded_report_values) is not bool:
        raise ValueError("measurement provenance flag must be a boolean")
    _require_finite_decimal(hashing_value, "hashing_value")
    _require_finite_decimal(verification_value, "verification_value")

    with _decimal_calculation_context():
        signed_difference = verification_value - hashing_value
        if hashing_value == 0:
            relative_difference = None
            ratio = None
        else:
            relative_difference = (
                signed_difference / abs(hashing_value) * Decimal(100)
            )
            ratio = verification_value / hashing_value
        return MetricComparison(
            metric_name=metric_name,
            unit=unit,
            hashing_value=hashing_value,
            verification_value=verification_value,
            signed_difference=signed_difference,
            absolute_difference=abs(signed_difference),
            relative_difference_percentage=relative_difference,
            verification_to_hashing_ratio=ratio,
            hashing_observation_count=hashing_observation_count,
            verification_observation_count=verification_observation_count,
            numeric_measurements_are_rounded_report_values=(
                numeric_measurements_are_rounded_report_values
            ),
        )


def _compare_optional_metric(
    hashing_value: Decimal | None,
    verification_value: Decimal | None,
    *,
    metric_name: str,
    unit: str,
    hashing_observation_count: int,
    verification_observation_count: int,
    numeric_measurements_are_rounded_report_values: bool,
) -> MetricComparison:
    if hashing_value is not None and verification_value is not None:
        return compare_metric(
            hashing_value,
            verification_value,
            metric_name=metric_name,
            unit=unit,
            hashing_observation_count=hashing_observation_count,
            verification_observation_count=verification_observation_count,
            numeric_measurements_are_rounded_report_values=(
                numeric_measurements_are_rounded_report_values
            ),
        )
    if hashing_value is not None:
        _require_finite_decimal(hashing_value, "hashing_value")
    if verification_value is not None:
        _require_finite_decimal(verification_value, "verification_value")
    if not isinstance(metric_name, str) or not metric_name.strip():
        raise ValueError("metric_name must not be empty")
    if not isinstance(unit, str) or not unit.strip():
        raise ValueError("unit must not be empty")
    if (
        type(hashing_observation_count) is not int
        or hashing_observation_count <= 0
        or type(verification_observation_count) is not int
        or verification_observation_count <= 0
    ):
        raise ValueError("observation counts must be positive integers")
    if type(numeric_measurements_are_rounded_report_values) is not bool:
        raise ValueError("measurement provenance flag must be a boolean")
    return MetricComparison(
        metric_name=metric_name,
        unit=unit,
        hashing_value=hashing_value,
        verification_value=verification_value,
        signed_difference=None,
        absolute_difference=None,
        relative_difference_percentage=None,
        verification_to_hashing_ratio=None,
        hashing_observation_count=hashing_observation_count,
        verification_observation_count=verification_observation_count,
        numeric_measurements_are_rounded_report_values=(
            numeric_measurements_are_rounded_report_values
        ),
    )


def calculate_coefficient_of_variation(
    mean: Decimal,
    population_standard_deviation: Decimal,
) -> Decimal | None:
    """Return population CV percent, or None when the reported mean is zero."""

    _require_finite_decimal(mean, "mean")
    _require_finite_decimal(
        population_standard_deviation,
        "population_standard_deviation",
    )
    if mean < 0:
        raise ValueError("mean must be nonnegative")
    if population_standard_deviation < 0:
        raise ValueError("population_standard_deviation must be nonnegative")
    if mean == 0:
        return None
    with _decimal_calculation_context():
        return population_standard_deviation / mean * Decimal(100)


def analyze_workload_comparisons(
    dataset: ValidatedExperimentDataset,
) -> ComparativeWorkloadAnalysis:
    """Compare matching hashing and verification reports descriptively."""

    _validate_analysis_dataset(dataset)
    concurrent = tuple(
        _build_workload_comparison(hashing, verification)
        for hashing, verification in _match_concurrent_workloads(dataset)
    )
    sustained_hashing, sustained_verification = _match_sustained_workloads(
        dataset
    )
    sustained = _build_workload_comparison(
        sustained_hashing,
        sustained_verification,
    )
    return ComparativeWorkloadAnalysis(
        dataset_identifier=dataset.dataset_identifier,
        concurrent_comparisons=concurrent,
        sustained_comparison=sustained,
        calculation_precision=DECIMAL_CALCULATION_PRECISION,
        methodological_notes=(
            (
                "Hashing is the reference workload. Signed differences are "
                "verification minus hashing; relative differences divide by "
                "the absolute hashing value."
            ),
            (
                "Concurrent worker counts are matched configurations; the "
                "two experiments were conducted at different times and are "
                "not paired repeated trials."
            ),
            (
                "Sustained reports are compared only with each other as the "
                "separate four-worker, 100-batch cohort."
            ),
            (
                "Comparisons use rounded historical report measurements. "
                "RSS is process-wide and does not isolate Argon2 allocations."
            ),
            (
                "Batch durations are not individual operation or HTTP "
                "request latency. Aggregate active throughput excludes "
                "recovery time and is not wall-clock throughput."
            ),
            (
                "P95 and P99 estimates from 20 concurrent batches have "
                "limited reliability; no hypothesis or significance tests "
                "are performed."
            ),
            (
                "Host background activity was uncontrolled and available "
                "host memory varied. Comparisons are descriptive, not causal."
            ),
            (
                "No mixed hashing/verification workloads or production "
                "resource guarantees are established. These results do not "
                "show that either workload is inherently faster."
            ),
        ),
    )


def _match_concurrent_workloads(
    dataset: ValidatedExperimentDataset,
) -> tuple[tuple[ValidatedExperiment, ValidatedExperiment], ...]:
    worker_counts = (1, 2, 4, 8)
    concurrent = tuple(
        experiment
        for experiment in dataset.experiments
        if experiment.record.config.run_kind == "concurrent"
    )
    unexpected_workers = sorted(
        {
            experiment.record.config.worker_count
            for experiment in concurrent
        }.difference(worker_counts)
    )
    if unexpected_workers:
        raise ValueError(
            "concurrent workload comparisons only support worker counts "
            f"{worker_counts}; found {unexpected_workers}"
        )

    pairs: list[tuple[ValidatedExperiment, ValidatedExperiment]] = []
    for worker_count in worker_counts:
        hashing = tuple(
            experiment
            for experiment in concurrent
            if _normalize_workload(experiment.record.config.workload) == "hashing"
            and experiment.record.config.worker_count == worker_count
        )
        verification = tuple(
            experiment
            for experiment in concurrent
            if _normalize_workload(experiment.record.config.workload)
            == "verification"
            and experiment.record.config.worker_count == worker_count
        )
        hashing_experiment = _one_workload_experiment(
            hashing,
            workload="hashing",
            run_kind="concurrent",
            worker_count=worker_count,
        )
        verification_experiment = _one_workload_experiment(
            verification,
            workload="verification",
            run_kind="concurrent",
            worker_count=worker_count,
        )
        pairs.append((hashing_experiment, verification_experiment))
    return tuple(pairs)


def _match_sustained_workloads(
    dataset: ValidatedExperimentDataset,
) -> tuple[ValidatedExperiment, ValidatedExperiment]:
    sustained = tuple(
        experiment
        for experiment in dataset.experiments
        if experiment.record.config.run_kind == "sustained"
    )
    if len(sustained) != 2:
        raise ValueError(
            "sustained workload comparison requires exactly the FM-09/FM-10 "
            f"pair; found {len(sustained)} sustained experiments"
        )
    hashing = _one_workload_experiment(
        tuple(
            experiment
            for experiment in sustained
            if _normalize_workload(experiment.record.config.workload) == "hashing"
        ),
        workload="hashing",
        run_kind="sustained",
        worker_count=4,
    )
    verification = _one_workload_experiment(
        tuple(
            experiment
            for experiment in sustained
            if _normalize_workload(experiment.record.config.workload)
            == "verification"
        ),
        workload="verification",
        run_kind="sustained",
        worker_count=4,
    )
    if (
        hashing.record.config.worker_count != 4
        or verification.record.config.worker_count != 4
        or hashing.record.config.configured_batch_count != 100
        or verification.record.config.configured_batch_count != 100
    ):
        raise ValueError(
            "sustained comparison requires the four-worker, 100-batch cohort"
        )
    return hashing, verification


def _one_workload_experiment(
    matches: tuple[ValidatedExperiment, ...],
    *,
    workload: Literal["hashing", "verification"],
    run_kind: Literal["concurrent", "sustained"],
    worker_count: int,
) -> ValidatedExperiment:
    if len(matches) != 1:
        condition = "missing" if not matches else "ambiguous"
        raise ValueError(
            f"{condition} {run_kind} {workload} experiment at "
            f"{worker_count} workers; found {len(matches)}"
        )
    return matches[0]


def _validate_workload_match(
    hashing: ValidatedExperiment,
    verification: ValidatedExperiment,
) -> None:
    hashing_config = hashing.record.config
    verification_config = verification.record.config
    hashing_identifier = hashing.experiment_identifier or "hashing"
    verification_identifier = verification.experiment_identifier or "verification"
    for field_name in ("run_kind", "worker_count", "configured_batch_count"):
        if getattr(hashing_config, field_name) != getattr(
            verification_config,
            field_name,
        ):
            raise ValueError(
                f"incompatible workload pair {hashing_identifier}/"
                f"{verification_identifier}: {field_name} differs"
            )

    controlled_fields = (
        "argon2_parameters",
        "expected_memory_per_worker_mib",
        "estimated_memory_per_worker_mib",
        "minimum_available_memory_reserve_mib",
        "requested_sampling_interval_seconds",
        "configured_recovery_interval_seconds",
        "reported_cli_mode",
    )
    differences = tuple(
        field_name
        for field_name in controlled_fields
        if getattr(hashing_config, field_name)
        != getattr(verification_config, field_name)
    )
    if differences:
        raise ValueError(
            f"incompatible controlled configuration for "
            f"{hashing_identifier}/{verification_identifier}: "
            + ", ".join(differences)
        )
    _validate_summary_matches_config(hashing)
    _validate_summary_matches_config(verification)


def _validate_summary_matches_config(
    experiment: ValidatedExperiment,
) -> None:
    record = experiment.record
    identifier = experiment.experiment_identifier or "unknown"
    if (
        record.summary.worker_count != record.config.worker_count
        or _normalize_workload(record.summary.workload)
        != _normalize_workload(record.config.workload)
        or record.summary.completed_batch_count
        != record.config.configured_batch_count
        or record.summary.completed_operation_count
        != record.config.worker_count * record.config.configured_batch_count
    ):
        raise ValueError(
            f"{identifier}: summary counts disagree with the experiment configuration"
        )


def _build_workload_comparison(
    hashing: ValidatedExperiment,
    verification: ValidatedExperiment,
) -> WorkloadComparison:
    _validate_workload_match(hashing, verification)
    hashing_record = hashing.record
    verification_record = verification.record
    hashing_summary = hashing_record.summary
    verification_summary = verification_record.summary
    measurement_provenance = (
        hashing_record.provenance.numeric_measurements_are_rounded_report_values
        and verification_record.provenance.numeric_measurements_are_rounded_report_values
    )
    if not measurement_provenance:
        raise ValueError(
            "workload comparisons require rounded report-value provenance"
        )

    metrics: list[MetricComparison] = []

    def add(
        name: str,
        unit: str,
        hashing_value: Decimal | None,
        verification_value: Decimal | None,
        *,
        hashing_count: int = 1,
        verification_count: int = 1,
    ) -> None:
        metrics.append(
            _compare_optional_metric(
                hashing_value,
                verification_value,
                metric_name=name,
                unit=unit,
                hashing_observation_count=hashing_count,
                verification_observation_count=verification_count,
                numeric_measurements_are_rounded_report_values=(
                    measurement_provenance
                ),
            )


        )

    for field_name, display_name in (
        ("mean", "Mean batch incremental RSS"),
        ("median", "Median batch incremental RSS"),
        ("minimum", "Minimum batch incremental RSS"),
        ("maximum", "Maximum batch incremental RSS"),
        ("standard_deviation", "Population standard deviation of batch incremental RSS"),
    ):
        hashing_stat = getattr(
            hashing_summary.batch_rss_statistics.incremental_rss,
            field_name,
        )
        verification_stat = getattr(
            verification_summary.batch_rss_statistics.incremental_rss,
            field_name,
        )
        if (
            hashing_summary.batch_rss_statistics.incremental_rss.unit
            != verification_summary.batch_rss_statistics.incremental_rss.unit
        ):
            raise ValueError("incremental RSS units differ between workloads")
        add(
            display_name,
            hashing_summary.batch_rss_statistics.incremental_rss.unit,
            hashing_stat,
            verification_stat,
            hashing_count=(
                hashing_summary.batch_rss_statistics.incremental_rss.count
            ),
            verification_count=(
                verification_summary.batch_rss_statistics.incremental_rss.count
            ),
        )

    add(
        "Experiment maximum observed RSS",
        "MiB",
        hashing_summary.maximum_observed_rss_mib,
        verification_summary.maximum_observed_rss_mib,
    )
    add(
        "Mean observed memory per worker",
        "MiB",
        hashing_summary.memory_prediction.mean_observed_memory_per_worker_mib,
        verification_summary.memory_prediction.mean_observed_memory_per_worker_mib,
    )
    add(
        "Experiment residual RSS",
        "MiB",
        hashing_summary.experiment_residual_rss_mib,
        verification_summary.experiment_residual_rss_mib,
    )
    add(
        "Reported signed memory prediction error",
        "MiB",
        hashing_summary.memory_prediction.signed_prediction_error_mib,
        verification_summary.memory_prediction.signed_prediction_error_mib,
    )
    add(
        "Reported absolute memory prediction error",
        "MiB",
        hashing_summary.memory_prediction.absolute_prediction_error_mib,
        verification_summary.memory_prediction.absolute_prediction_error_mib,
    )
    add(
        "Reported percentage memory prediction error",
        "%",
        hashing_summary.memory_prediction.percentage_prediction_error,
        verification_summary.memory_prediction.percentage_prediction_error,
    )

    for field_name, display_name in (
        ("mean", "Mean batch duration"),
        ("median", "Median batch duration"),
        ("minimum", "Minimum batch duration"),
        ("maximum", "Maximum batch duration"),
        ("standard_deviation", "Population standard deviation of batch duration"),
    ):
        hashing_stat = getattr(hashing_summary.duration_statistics, field_name)
        verification_stat = getattr(
            verification_summary.duration_statistics,
            field_name,
        )
        if (
            hashing_summary.duration_statistics.unit
            != verification_summary.duration_statistics.unit
        ):
            raise ValueError("duration units differ between workloads")
        add(
            display_name,
            hashing_summary.duration_statistics.unit,
            hashing_stat,
            verification_stat,
            hashing_count=hashing_summary.duration_statistics.count,
            verification_count=verification_summary.duration_statistics.count,
        )
    add(
        "P95 batch duration",
        "ms",
        hashing_summary.duration_percentiles.p95_ms,
        verification_summary.duration_percentiles.p95_ms,
        hashing_count=hashing_summary.duration_statistics.count,
        verification_count=verification_summary.duration_statistics.count,
    )
    add(
        "P99 batch duration",
        "ms",
        hashing_summary.duration_percentiles.p99_ms,
        verification_summary.duration_percentiles.p99_ms,
        hashing_count=hashing_summary.duration_statistics.count,
        verification_count=verification_summary.duration_statistics.count,
    )
    add(
        "Aggregate active throughput",
        "operations/s",
        hashing_summary.aggregate_active_batch_throughput_ops_per_second,
        verification_summary.aggregate_active_batch_throughput_ops_per_second,
    )

    for stat_name, stat_pair in (
        (
            "Batch incremental RSS coefficient of variation",
            (
                hashing_summary.batch_rss_statistics.incremental_rss,
                verification_summary.batch_rss_statistics.incremental_rss,
            ),
        ),
        (
            "Batch duration coefficient of variation",
            (
                hashing_summary.duration_statistics,
                verification_summary.duration_statistics,
            ),
        ),
    ):
        hashing_stat, verification_stat = stat_pair
        hashing_cv = calculate_coefficient_of_variation(
            hashing_stat.mean,
            hashing_stat.standard_deviation,
        )
        verification_cv = calculate_coefficient_of_variation(
            verification_stat.mean,
            verification_stat.standard_deviation,
        )
        add(
            stat_name,
            "%",
            hashing_cv,
            verification_cv,
            hashing_count=hashing_stat.count,
            verification_count=verification_stat.count,
        )

    return WorkloadComparison(
        run_kind=hashing_record.config.run_kind,
        worker_count=hashing_record.config.worker_count,
        batch_count=hashing_record.config.configured_batch_count,
        hashing_experiment_identifier=hashing.experiment_identifier or "",
        verification_experiment_identifier=(
            verification.experiment_identifier or ""
        ),
        hashing_source_filename=hashing_record.provenance.source_filename,
        verification_source_filename=(
            verification_record.provenance.source_filename
        ),
        hashing_observation_count=hashing_summary.completed_batch_count,
        verification_observation_count=(
            verification_summary.completed_batch_count
        ),
        hashing_memory_sample_count=hashing_summary.total_memory_sample_count,
        verification_memory_sample_count=(
            verification_summary.total_memory_sample_count
        ),
        metrics=tuple(metrics),
        numeric_measurements_are_rounded_report_values=(
            measurement_provenance
        ),
    )


def _validate_computational_scaling_cohorts(
    dataset: ValidatedExperimentDataset,
) -> dict[str, tuple[ValidatedExperiment, ...]]:
    grouped: dict[str, list[ValidatedExperiment]] = {
        "hashing": [],
        "verification": [],
    }
    for experiment in dataset.concurrent_experiments:
        workload = _normalize_workload(experiment.record.config.workload)
        grouped[workload].append(experiment)

    controlled_fields = (
        "configured_batch_count",
        "argon2_parameters",
        "expected_memory_per_worker_mib",
        "estimated_memory_per_worker_mib",
        "minimum_available_memory_reserve_mib",
        "requested_sampling_interval_seconds",
        "configured_recovery_interval_seconds",
        "reported_cli_mode",
    )
    cohorts: dict[str, tuple[ValidatedExperiment, ...]] = {}
    for workload, experiments in grouped.items():
        if not experiments:
            raise ValueError(
                f"computational scaling requires concurrent {workload} experiments"
            )
        by_worker: dict[int, ValidatedExperiment] = {}
        for experiment in experiments:
            record = experiment.record
            worker_count = record.config.worker_count
            identifier = experiment.experiment_identifier or workload
            if worker_count in by_worker:
                previous = by_worker[worker_count].experiment_identifier
                raise ValueError(
                    f"{workload}: ambiguous concurrent worker configuration "
                    f"at {worker_count} workers "
                    f"({previous} and {identifier})"
                )
            _validate_summary_matches_config(experiment)
            by_worker[worker_count] = experiment

        if 1 not in by_worker:
            raise ValueError(
                f"{workload}: missing one-worker concurrent baseline"
            )
        baseline = by_worker[1]
        baseline_config = baseline.record.config
        for worker_count, experiment in by_worker.items():
            config = experiment.record.config
            for field_name in controlled_fields:
                if getattr(config, field_name) != getattr(
                    baseline_config,
                    field_name,
                ):
                    raise ValueError(
                        f"{experiment.experiment_identifier}: incompatible "
                        f"{workload} scaling configuration; {field_name} "
                        f"differs from the one-worker baseline"
                    )

        ordered = tuple(
            by_worker[worker_count]
            for worker_count in sorted(by_worker)
        )
        for experiment in ordered:
            summary = experiment.record.summary
            identifier = experiment.experiment_identifier or workload
            for field_name, value in (
                (
                    "aggregate_active_batch_throughput_ops_per_second",
                    summary.aggregate_active_batch_throughput_ops_per_second,
                ),
                ("mean_batch_duration_ms", summary.duration_statistics.mean),
                ("p95_batch_duration_ms", summary.duration_percentiles.p95_ms),
                ("p99_batch_duration_ms", summary.duration_percentiles.p99_ms),
                (
                    "mean_incremental_rss_mib",
                    summary.batch_rss_statistics.incremental_rss.mean,
                ),
            ):
                _require_finite_decimal(value, f"{identifier}.{field_name}")
                if value < 0:
                    raise ValueError(
                        f"{identifier}: {field_name} must be nonnegative"
                    )
        cohorts[workload] = ordered
    return cohorts


def _ratio_and_percentage_change(
    value: Decimal,
    baseline: Decimal,
) -> tuple[Decimal | None, Decimal | None]:
    if baseline == 0:
        return None, None
    with _decimal_calculation_context():
        ratio = value / baseline
        return ratio, (ratio - Decimal(1)) * Decimal(100)


def _build_resource_efficiency_analysis(
    experiment: ValidatedExperiment,
    *,
    baseline_throughput: Decimal,
    baseline_memory_mib: Decimal,
) -> ResourceEfficiencyAnalysis:
    record = experiment.record
    summary = record.summary
    identifier = experiment.experiment_identifier
    assert identifier is not None
    workload = _normalize_workload(record.config.workload)
    throughput = summary.aggregate_active_batch_throughput_ops_per_second
    memory_mib = summary.batch_rss_statistics.incremental_rss.mean

    with _decimal_calculation_context():
        memory_gib = memory_mib / Decimal(1024)
        throughput_per_mib = (
            throughput / memory_mib if memory_mib != 0 else None
        )
        throughput_per_gib = (
            throughput / memory_gib if memory_gib != 0 else None
        )

        baseline_memory_gib = baseline_memory_mib / Decimal(1024)
        baseline_efficiency = (
            baseline_throughput / baseline_memory_gib
            if baseline_memory_gib != 0
            else None
        )
        relative_efficiency = (
            throughput_per_gib / baseline_efficiency
            if (
                throughput_per_gib is not None
                and baseline_efficiency is not None
                and baseline_efficiency != 0
            )
            else None
        )
        efficiency_change = (
            (relative_efficiency - Decimal(1)) * Decimal(100)
            if relative_efficiency is not None
            else None
        )

    return ResourceEfficiencyAnalysis(
        experiment_identifier=identifier,
        workload=workload,
        worker_count=record.config.worker_count,
        aggregate_active_throughput_ops_per_second=throughput,
        mean_incremental_rss_mib=memory_mib,
        incremental_rss_gib=memory_gib,
        operations_per_second_per_mib=throughput_per_mib,
        operations_per_second_per_gib=throughput_per_gib,
        relative_efficiency_to_one_worker=relative_efficiency,
        efficiency_change_from_one_worker_percentage=efficiency_change,
        numeric_measurements_are_rounded_report_values=(
            record.provenance.numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "Efficiency uses process-wide mean incremental RSS, not isolated "
            "Argon2 allocations.",
            "Incremental RSS efficiency is not total application or "
            "infrastructure efficiency.",
        ),
    )


def _build_computational_scaling_point(
    experiment: ValidatedExperiment,
    *,
    baseline: ValidatedExperiment,
) -> ComputationalScalingPoint:
    record = experiment.record
    summary = record.summary
    baseline_summary = baseline.record.summary
    identifier = experiment.experiment_identifier
    assert identifier is not None
    workload = _normalize_workload(record.config.workload)
    worker_count = record.config.worker_count
    throughput = summary.aggregate_active_batch_throughput_ops_per_second
    baseline_throughput = (
        baseline_summary.aggregate_active_batch_throughput_ops_per_second
    )
    duration = summary.duration_statistics.mean
    baseline_duration = baseline_summary.duration_statistics.mean
    p95_duration = summary.duration_percentiles.p95_ms
    baseline_p95_duration = baseline_summary.duration_percentiles.p95_ms
    p99_duration = summary.duration_percentiles.p99_ms
    baseline_p99_duration = baseline_summary.duration_percentiles.p99_ms
    memory_mib = summary.batch_rss_statistics.incremental_rss.mean
    with _decimal_calculation_context():
        speedup = (
            throughput / baseline_throughput
            if baseline_throughput != 0
            else None
        )
        efficiency = (
            speedup / Decimal(worker_count) * Decimal(100)
            if speedup is not None
            else None
        )
        ideal_throughput = baseline_throughput * Decimal(worker_count)
        throughput_difference = throughput - ideal_throughput
        relative_throughput_difference = (
            throughput_difference / ideal_throughput * Decimal(100)
            if ideal_throughput != 0
            else None
        )
    duration_ratio, duration_inflation = _ratio_and_percentage_change(
        duration,
        baseline_duration,
    )
    p95_ratio, p95_inflation = _ratio_and_percentage_change(
        p95_duration,
        baseline_p95_duration,
    )
    p99_ratio, p99_inflation = _ratio_and_percentage_change(
        p99_duration,
        baseline_p99_duration,
    )
    resource_efficiency = _build_resource_efficiency_analysis(
        experiment,
        baseline_throughput=baseline_throughput,
        baseline_memory_mib=(
            baseline_summary.batch_rss_statistics.incremental_rss.mean
        ),
    )
    return ComputationalScalingPoint(
        experiment_identifier=identifier,
        workload=workload,
        worker_count=worker_count,
        aggregate_active_throughput_ops_per_second=throughput,
        mean_batch_duration_ms=duration,
        p95_batch_duration_ms=p95_duration,
        p99_batch_duration_ms=p99_duration,
        mean_incremental_rss_mib=memory_mib,
        speedup=speedup,
        scaling_efficiency_percentage=efficiency,
        ideal_linear_throughput_ops_per_second=ideal_throughput,
        signed_throughput_difference_ops_per_second=throughput_difference,
        relative_throughput_difference_percentage=(
            relative_throughput_difference
        ),
        mean_duration_ratio_to_one_worker=duration_ratio,
        mean_duration_inflation_percentage=duration_inflation,
        p95_duration_ratio_to_one_worker=p95_ratio,
        p95_duration_inflation_percentage=p95_inflation,
        p99_duration_ratio_to_one_worker=p99_ratio,
        p99_duration_inflation_percentage=p99_inflation,
        resource_efficiency=resource_efficiency,
        numeric_measurements_are_rounded_report_values=(
            record.provenance.numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "Throughput is aggregate active-batch throughput and excludes "
            "recovery intervals.",
            "Batch duration is not individual password-operation or HTTP "
            "request latency.",
        ),
    )


def _build_marginal_throughput_analysis(
    previous: ComputationalScalingPoint,
    current: ComputationalScalingPoint,
) -> MarginalThroughputAnalysis:
    additional_workers = current.worker_count - previous.worker_count
    if additional_workers <= 0:
        raise ValueError("marginal analysis requires increasing worker counts")
    previous_throughput = (
        previous.aggregate_active_throughput_ops_per_second
    )
    previous_memory = previous.mean_incremental_rss_mib
    previous_duration = previous.mean_batch_duration_ms
    with _decimal_calculation_context():
        throughput_gain = (
            current.aggregate_active_throughput_ops_per_second
            - previous_throughput
        )
        memory_change = current.mean_incremental_rss_mib - previous_memory
        duration_change = (
            current.mean_batch_duration_ms - previous_duration
        )
        relative_gain = (
            throughput_gain / previous_throughput * Decimal(100)
            if previous_throughput != 0
            else None
        )
        throughput_per_worker = (
            throughput_gain / Decimal(additional_workers)
        )
        duration_change_percentage = (
            duration_change / previous_duration * Decimal(100)
            if previous_duration != 0
            else None
        )
        if memory_change > 0:
            throughput_per_gib = (
                throughput_gain / (memory_change / Decimal(1024))
            )
            memory_status: Literal["positive", "zero", "negative"] = "positive"
            memory_limitation = None
        elif memory_change == 0:
            throughput_per_gib = None
            memory_status = "zero"
            memory_limitation = (
                "Incremental RSS did not increase; throughput per added GiB "
                "is undefined."
            )
        else:
            throughput_per_gib = None
            memory_status = "negative"
            memory_limitation = (
                "Incremental RSS decreased; throughput per added GiB is "
                "undefined and must not be interpreted as a memory benefit."
            )

    return MarginalThroughputAnalysis(
        workload=current.workload,
        previous_experiment_identifier=previous.experiment_identifier,
        experiment_identifier=current.experiment_identifier,
        previous_worker_count=previous.worker_count,
        worker_count=current.worker_count,
        additional_workers=additional_workers,
        previous_aggregate_active_throughput_ops_per_second=(
            previous_throughput
        ),
        aggregate_active_throughput_ops_per_second=(
            current.aggregate_active_throughput_ops_per_second
        ),
        additional_throughput_ops_per_second=throughput_gain,
        relative_throughput_improvement_percentage=relative_gain,
        additional_throughput_per_added_worker_ops_per_second=(
            throughput_per_worker
        ),
        previous_mean_incremental_rss_mib=previous_memory,
        mean_incremental_rss_mib=current.mean_incremental_rss_mib,
        additional_memory_mib=memory_change,
        additional_throughput_per_additional_gib_ops_per_second=(
            throughput_per_gib
        ),
        marginal_memory_status=memory_status,
        marginal_memory_efficiency_limitation=memory_limitation,
        previous_mean_batch_duration_ms=previous_duration,
        mean_batch_duration_ms=current.mean_batch_duration_ms,
        relative_mean_batch_duration_change_percentage=(
            duration_change_percentage
        ),
        numeric_measurements_are_rounded_report_values=(
            previous.numeric_measurements_are_rounded_report_values
            and current.numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "Runs at different worker counts are independent experiments, "
            "not statistically paired trials.",
            "Batch-duration changes describe reported batch means, not "
            "individual operation latency.",
        ),
    )


def _monotonic_trend(
    values: Sequence[Decimal | None],
    *,
    decreasing: bool,
) -> bool | None:
    if len(values) < 2 or any(value is None for value in values):
        return None
    numeric = tuple(value for value in values if value is not None)
    comparisons = tuple(zip(numeric, numeric[1:]))
    if decreasing:
        return all(right <= left for left, right in comparisons) and any(
            right < left for left, right in comparisons
        )
    return all(right >= left for left, right in comparisons) and any(
        right > left for left, right in comparisons
    )


def _analyze_computational_workload(
    workload: Literal["hashing", "verification"],
    experiments: tuple[ValidatedExperiment, ...],
) -> WorkloadComputationalScaling:
    baseline = next(
        experiment
        for experiment in experiments
        if experiment.record.config.worker_count == 1
    )
    points = tuple(
        _build_computational_scaling_point(
            experiment,
            baseline=baseline,
        )
        for experiment in experiments
    )
    marginals = tuple(
        _build_marginal_throughput_analysis(previous, current)
        for previous, current in zip(points, points[1:])
    )
    highest_throughput = max(
        points,
        key=lambda item: item.aggregate_active_throughput_ops_per_second,
    )
    memory_efficiency_points = tuple(
        point
        for point in points
        if point.resource_efficiency.operations_per_second_per_gib is not None
    )

    def memory_efficiency_key(point: ComputationalScalingPoint) -> Decimal:
        value = point.resource_efficiency.operations_per_second_per_gib
        assert value is not None
        return value

    highest_memory_efficiency = (
        max(
            memory_efficiency_points,
            key=memory_efficiency_key,
        )
        if memory_efficiency_points
        else None
    )
    largest_marginal = (
        max(
            marginals,
            key=lambda item: item.additional_throughput_ops_per_second,
        )
        if marginals
        else None
    )
    return WorkloadComputationalScaling(
        workload=workload,
        points=points,
        marginal_analyses=marginals,
        highest_throughput_experiment_identifier=(
            highest_throughput.experiment_identifier
        ),
        highest_throughput_worker_count=highest_throughput.worker_count,
        highest_throughput_ops_per_second=(
            highest_throughput.aggregate_active_throughput_ops_per_second
        ),
        highest_memory_efficiency_experiment_identifier=(
            highest_memory_efficiency.experiment_identifier
            if highest_memory_efficiency is not None
            else None
        ),
        highest_memory_efficiency_worker_count=(
            highest_memory_efficiency.worker_count
            if highest_memory_efficiency is not None
            else None
        ),
        highest_memory_efficiency_ops_per_second_per_gib=(
            highest_memory_efficiency.resource_efficiency
            .operations_per_second_per_gib
            if highest_memory_efficiency is not None
            else None
        ),
        largest_marginal_throughput_gain=largest_marginal,
        marginal_percentage_gains_decline_monotonically=_monotonic_trend(
            tuple(
                item.relative_throughput_improvement_percentage
                for item in marginals
            ),
            decreasing=True,
        ),
        marginal_absolute_gains_decline_monotonically=_monotonic_trend(
            tuple(
                item.additional_throughput_ops_per_second
                for item in marginals
            ),
            decreasing=True,
        ),
        scaling_efficiency_declines_monotonically=_monotonic_trend(
            tuple(point.scaling_efficiency_percentage for point in points),
            decreasing=True,
        ),
        mean_batch_duration_increases_monotonically=_monotonic_trend(
            tuple(point.mean_batch_duration_ms for point in points),
            decreasing=False,
        ),
        has_apparent_superlinear_speedup=any(
            point.scaling_efficiency_percentage is not None
            and point.scaling_efficiency_percentage > Decimal(100)
            for point in points
        ),
        numeric_measurements_are_rounded_report_values=all(
            point.numeric_measurements_are_rounded_report_values
            for point in points
        ),
        methodological_notes=(
            (
                "Each point uses one concurrent experiment's rounded "
                "historical report statistics."
            ),
            (
                "The one-worker experiment is the independent baseline; "
                "different worker-count runs are not paired trials."
            ),
            (
                "Apparent superlinear speedup is descriptive and does not "
                "establish a causal scaling effect."
            ),
        ),
    )


def analyze_computational_scaling(
    dataset: ValidatedExperimentDataset,
) -> ComparativeComputationalScalingAnalysis:
    """Analyze descriptive throughput and RSS scaling for concurrent runs."""

    _validate_analysis_dataset(dataset)
    cohorts = _validate_computational_scaling_cohorts(dataset)
    hashing = _analyze_computational_workload(
        "hashing",
        cohorts["hashing"],
    )
    verification = _analyze_computational_workload(
        "verification",
        cohorts["verification"],
    )
    return ComparativeComputationalScalingAnalysis(
        dataset_identifier=dataset.dataset_identifier,
        hashing=hashing,
        verification=verification,
        calculation_precision=DECIMAL_CALCULATION_PRECISION,
        methodological_notes=(
            (
                "Only concurrent experiments are analyzed. Sustained "
                "experiments are excluded from baselines and scaling."
            ),
            (
                "Aggregate active throughput excludes recovery intervals; "
                "it is not wall-clock throughput."
            ),
            (
                "Batch duration is not individual password-operation or "
                "HTTP request latency."
            ),
            (
                "One experiment exists per workload and worker "
                "configuration; host background activity was uncontrolled."
            ),
            (
                "Historical report values are rounded. CPU utilization and "
                "memory bandwidth were not measured during individual batches."
            ),
            (
                "Memory efficiency uses process-wide incremental RSS and "
                "does not represent total application or infrastructure efficiency."
            ),
            (
                "No mixed workloads or production throughput guarantees "
                "are established; extrapolation beyond eight workers is "
                "unvalidated."
            ),
        ),
    )


def _median_decimal(values: Sequence[Decimal]) -> Decimal:
    if not values:
        raise ValueError("at least one value is required to calculate a median")
    with _decimal_calculation_context():
        return median(values)


def _validate_anomaly_threshold(threshold: Decimal) -> None:
    _require_finite_decimal(threshold, "threshold")
    if threshold <= 0:
        raise ValueError("threshold must be positive")


def detect_mad_anomalies(
    observations: Sequence[Decimal],
    *,
    threshold: Decimal = Decimal("3.5"),
) -> AnomalyDetectionResult:
    """Screen finite Decimal observations with the modified Z-score method."""

    return _detect_mad_anomalies(
        observations,
        threshold=threshold,
    )


def _detect_mad_anomalies(
    observations: Sequence[Decimal],
    *,
    threshold: Decimal,
    experiment_identifier: str | None = None,
    workload: Literal["hashing", "verification"] | None = None,
    measurement_name: str | None = None,
    unit: str | None = None,
    batch_numbers: Sequence[int] | None = None,
    numeric_measurements_are_rounded_report_values: bool | None = None,
) -> AnomalyDetectionResult:
    if not isinstance(observations, Sequence) or isinstance(
        observations,
        (str, bytes),
    ):
        raise TypeError("observations must be a sequence of Decimal values")
    if not observations:
        raise ValueError("observations must not be empty")
    _validate_anomaly_threshold(threshold)
    values = tuple(observations)
    for index, value in enumerate(values, start=1):
        _require_finite_decimal(value, f"observations[{index - 1}]")
    if batch_numbers is not None:
        if len(batch_numbers) != len(values) or any(
            type(batch_number) is not int or batch_number <= 0
            for batch_number in batch_numbers
        ):
            raise ValueError(
                "batch_numbers must contain one positive integer per observation"
            )

    center = _median_decimal(values)
    with _decimal_calculation_context():
        deviations = tuple(abs(value - center) for value in values)
        mad = _median_decimal(deviations)
        detected: list[AnomalyObservation] = []
        flagged: list[AnomalyObservation] = []
        mad_unavailable_deviations: list[AnomalyObservation] = []
        for index, value in enumerate(values, start=1):
            batch_number = (
                batch_numbers[index - 1]
                if batch_numbers is not None
                else None
            )
            if mad == 0:
                is_deviation = value != center
                observation = AnomalyObservation(
                    observation_index=index,
                    observed_value=value,
                    modified_z_score=None,
                    classification=(
                        "deviation_mad_unavailable"
                        if is_deviation
                        else "scoring_unavailable"
                    ),
                    reason=(
                        "MAD is zero; this observation differs from the median "
                        "but cannot receive a modified Z-score."
                        if is_deviation
                        else "MAD is zero; modified Z-score is unavailable."
                    ),
                    experiment_identifier=experiment_identifier,
                    workload=workload,
                    measurement_name=measurement_name,
                    unit=unit,
                    batch_number=batch_number,
                )
                if is_deviation:
                    mad_unavailable_deviations.append(observation)
            else:
                modified_z = (
                    MAD_MODIFIED_Z_CONSTANT * (value - center) / mad
                )
                is_flagged = abs(modified_z) > threshold
                observation = AnomalyObservation(
                    observation_index=index,
                    observed_value=value,
                    modified_z_score=modified_z,
                    classification=(
                        "anomaly" if is_flagged else "not_flagged"
                    ),
                    reason=(
                        "Absolute modified Z-score exceeds the configured "
                        "threshold."
                        if is_flagged
                        else "Modified Z-score does not exceed the threshold."
                    ),
                    experiment_identifier=experiment_identifier,
                    workload=workload,
                    measurement_name=measurement_name,
                    unit=unit,
                    batch_number=batch_number,
                )
                if is_flagged:
                    flagged.append(observation)
            detected.append(observation)

    return AnomalyDetectionResult(
        method=(
            "Median absolute deviation modified Z-score "
            f"(constant {MAD_MODIFIED_Z_CONSTANT})"
        ),
        threshold=threshold,
        observation_count=len(values),
        median=center,
        median_absolute_deviation=mad,
        scoring_status=(
            "unavailable_zero_mad" if mad == 0 else "available"
        ),
        observations=tuple(detected),
        flagged_observations=tuple(flagged),
        deviation_observations=tuple(mad_unavailable_deviations),
        experiment_identifier=experiment_identifier,
        workload=workload,
        measurement_name=measurement_name,
        unit=unit,
        numeric_measurements_are_rounded_report_values=(
            numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "MAD screening is descriptive and does not confirm a measurement "
            "error.",
        ),
    )


def _batch_measurement_value(
    batch: BatchRecord,
    measurement_name: str,
) -> Decimal:
    measurements = {
        "Baseline RSS": batch.baseline_rss_mib,
        "Final RSS": batch.final_rss_mib,
        "Incremental RSS": batch.incremental_rss_mib,
        "Residual RSS": batch.residual_rss_mib,
        "Peak RSS": batch.peak_rss_mib,
        "Batch duration": batch.duration_ms,
    }
    try:
        return measurements[measurement_name]
    except KeyError as error:
        raise ValueError(
            f"unsupported sustained measurement {measurement_name!r}"
        ) from error


def _build_memory_trend_statistics(
    experiment: ValidatedExperiment,
    batches: tuple[BatchRecord, ...],
    *,
    measurement_name: str,
) -> MemoryDriftStatistics:
    record = experiment.record
    identifier = experiment.experiment_identifier
    assert identifier is not None
    workload = _normalize_workload(record.config.workload)
    unit = "ms" if measurement_name == "Batch duration" else "MiB"
    values = tuple(
        _batch_measurement_value(batch, measurement_name)
        for batch in batches
    )
    observations = tuple(
        MemoryTrendObservation(
            experiment_identifier=identifier,
            workload=workload,
            worker_count=record.config.worker_count,
            batch_number=batch.batch_number,
            measurement_name=measurement_name,
            unit=unit,
            value=value,
            numeric_measurements_are_rounded_report_values=(
                record.provenance.numeric_measurements_are_rounded_report_values
            ),
        )
        for batch, value in zip(batches, values, strict=True)
    )
    if len(values) < 2:
        raise ValueError(
            f"{identifier}: trend regression requires at least two batches"
        )

    x_values = tuple(Decimal(batch.batch_number) for batch in batches)
    with _decimal_calculation_context():
        mean_x = _mean_decimal(x_values)
        mean_y = _mean_decimal(values)
        centered_x_sum_squares = sum(
            ((x_value - mean_x) ** 2 for x_value in x_values),
            Decimal(0),
        )
        if centered_x_sum_squares == 0:
            raise ValueError(
                f"{identifier}: batch-number variance must be nonzero"
            )
        slope = sum(
            (
                (x_value - mean_x) * (y_value - mean_y)
                for x_value, y_value in zip(
                    x_values,
                    values,
                    strict=True,
                )
            ),
            Decimal(0),
        ) / centered_x_sum_squares
        intercept = mean_y - slope * mean_x
        residuals = tuple(
            y_value - (intercept + slope * x_value)
            for x_value, y_value in zip(
                x_values,
                values,
                strict=True,
            )
        )
        sse, _, rmse, _ = _residual_statistics(residuals)
        centered_y_sum_squares = sum(
            ((value - mean_y) ** 2 for value in values),
            Decimal(0),
        )
        if centered_y_sum_squares == 0:
            r_squared = None
            r_squared_status: Literal[
                "defined",
                "undefined_zero_dependent_variance",
            ] = "undefined_zero_dependent_variance"
        else:
            r_squared = Decimal(1) - sse / centered_y_sum_squares
            r_squared_status = "defined"
        first_value = values[0]
        last_value = values[-1]
        net_change = last_value - first_value
        relative_change = (
            net_change / abs(first_value) * Decimal(100)
            if first_value != 0
            else None
        )
        average = _mean_decimal(values)
        median_value = _median_decimal(values)
        standard_deviation = _decimal_population_stdev(list(values))

    return MemoryDriftStatistics(
        experiment_identifier=identifier,
        workload=workload,
        worker_count=record.config.worker_count,
        measurement_name=measurement_name,
        unit=unit,
        observation_count=len(values),
        first_batch_number=batches[0].batch_number,
        last_batch_number=batches[-1].batch_number,
        first_value=first_value,
        last_value=last_value,
        signed_net_change=net_change,
        relative_net_change_percentage=relative_change,
        minimum=min(values),
        maximum=max(values),
        value_range=max(values) - min(values),
        mean=average,
        median=median_value,
        population_standard_deviation=standard_deviation,
        regression_slope_per_batch=slope,
        regression_intercept=intercept,
        sum_squared_errors=sse,
        root_mean_squared_error=rmse,
        r_squared=r_squared,
        r_squared_status=r_squared_status,
        observations=observations,
        regression_methodology=(
            "Ordinary least squares with batch number as x and the displayed "
            "batch measurement as y; the slope is per batch, not per unit time."
        ),
        numeric_measurements_are_rounded_report_values=(
            record.provenance.numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "Regression is descriptive and the slope is not a causal "
            "memory-leak rate.",
            "Rounded displayed measurements are used; raw memory samples "
            "are not reconstructed.",
        ),
    )


def _build_rolling_memory_statistics(
    observations: tuple[MemoryTrendObservation, ...],
    *,
    window_size: int,
) -> RollingMemoryStatistics:
    first = observations[0]
    if window_size > len(observations):
        return RollingMemoryStatistics(
            experiment_identifier=first.experiment_identifier,
            workload=first.workload,
            measurement_name=first.measurement_name,
            unit=first.unit,
            observation_count=len(observations),
            window_size=window_size,
            windows=(),
            availability_status="unavailable_window_exceeds_observations",
            explanation=(
                f"Window size {window_size} exceeds the "
                f"{len(observations)} available observations."
            ),
        )

    windows: list[RollingWindowObservation] = []
    with _decimal_calculation_context():
        for start in range(len(observations) - window_size + 1):
            window = observations[start : start + window_size]
            windows.append(
                RollingWindowObservation(
                    start_batch_number=window[0].batch_number,
                    end_batch_number=window[-1].batch_number,
                    mean=_mean_decimal(
                        tuple(item.value for item in window)
                    ),
                )
            )
    return RollingMemoryStatistics(
        experiment_identifier=first.experiment_identifier,
        workload=first.workload,
        measurement_name=first.measurement_name,
        unit=first.unit,
        observation_count=len(observations),
        window_size=window_size,
        windows=tuple(windows),
        availability_status="available",
        explanation=None,
    )


def _build_memory_window_comparison(
    observations: tuple[MemoryTrendObservation, ...],
    *,
    window_size: int,
) -> MemoryWindowComparison:
    first = observations[0]
    if window_size > len(observations):
        return MemoryWindowComparison(
            experiment_identifier=first.experiment_identifier,
            workload=first.workload,
            measurement_name=first.measurement_name,
            unit=first.unit,
            window_size=window_size,
            first_window_mean=None,
            last_window_mean=None,
            signed_difference=None,
            relative_difference_percentage=None,
            availability_status="unavailable_window_exceeds_observations",
            explanation=(
                f"Window size {window_size} exceeds the "
                f"{len(observations)} available observations."
            ),
        )
    with _decimal_calculation_context():
        first_mean = _mean_decimal(
            tuple(item.value for item in observations[:window_size])
        )
        last_mean = _mean_decimal(
            tuple(item.value for item in observations[-window_size:])
        )
        difference = last_mean - first_mean
        relative_difference = (
            difference / abs(first_mean) * Decimal(100)
            if first_mean != 0
            else None
        )
    overlap_note = (
        "Early and late windows overlap; they are descriptive and are not "
        "independent observations."
        if window_size * 2 > len(observations)
        else "Early and late windows are descriptive, not independent trials."
    )
    return MemoryWindowComparison(
        experiment_identifier=first.experiment_identifier,
        workload=first.workload,
        measurement_name=first.measurement_name,
        unit=first.unit,
        window_size=window_size,
        first_window_mean=first_mean,
        last_window_mean=last_mean,
        signed_difference=difference,
        relative_difference_percentage=relative_difference,
        availability_status="available",
        explanation=overlap_note,
    )


def _build_memory_recovery_analysis(
    experiment: ValidatedExperiment,
    batches: tuple[BatchRecord, ...],
) -> MemoryRecoveryAnalysis:
    identifier = experiment.experiment_identifier
    assert identifier is not None
    workload = _normalize_workload(experiment.record.config.workload)
    reductions: list[Decimal] = []
    percentages: list[Decimal | None] = []
    above_100: list[int] = []
    undefined: list[int] = []
    with _decimal_calculation_context():
        for batch in batches:
            reduction = batch.peak_rss_mib - batch.final_rss_mib
            percentage = (
                reduction / batch.incremental_rss_mib * Decimal(100)
                if batch.incremental_rss_mib != 0
                else None
            )
            reductions.append(reduction)
            percentages.append(percentage)
            if percentage is None:
                undefined.append(batch.batch_number)
            elif percentage > Decimal(100):
                above_100.append(batch.batch_number)
    defined_percentages = tuple(
        value for value in percentages if value is not None
    )
    with _decimal_calculation_context():
        minimum = min(defined_percentages) if defined_percentages else None
        maximum = max(defined_percentages) if defined_percentages else None
        average = (
            _mean_decimal(defined_percentages)
            if defined_percentages
            else None
        )
    return MemoryRecoveryAnalysis(
        experiment_identifier=identifier,
        workload=workload,
        worker_count=experiment.record.config.worker_count,
        observation_count=len(batches),
        batch_numbers=tuple(batch.batch_number for batch in batches),
        observed_rss_reductions_mib=tuple(reductions),
        recovery_percentages=tuple(percentages),
        minimum_recovery_percentage=minimum,
        maximum_recovery_percentage=maximum,
        mean_recovery_percentage=average,
        above_100_batch_numbers=tuple(above_100),
        undefined_batch_numbers=tuple(undefined),
        numeric_measurements_are_rounded_report_values=(
            experiment.record.provenance.numeric_measurements_are_rounded_report_values
        ),
        interpretation_limitations=(
            "Observed RSS reduction is not proof that an equivalent amount "
            "of allocated or committed memory was released.",
            "The historical report records immediate final RSS, not a "
            "separate post-recovery-interval measurement.",
        ),
    )


def _build_adjacent_memory_change_analysis(
    observations: tuple[MemoryTrendObservation, ...],
) -> AdjacentMemoryChangeAnalysis:
    first = observations[0]
    with _decimal_calculation_context():
        changes = tuple(
            AdjacentBatchChange(
                start_batch_number=previous.batch_number,
                end_batch_number=current.batch_number,
                signed_change=current.value - previous.value,
            )
            for previous, current in zip(
                observations,
                observations[1:],
            )
        )
    positive_changes = tuple(
        change for change in changes if change.signed_change > 0
    )
    negative_changes = tuple(
        change for change in changes if change.signed_change < 0
    )
    return AdjacentMemoryChangeAnalysis(
        experiment_identifier=first.experiment_identifier,
        workload=first.workload,
        measurement_name=first.measurement_name,
        unit=first.unit,
        observation_count=len(observations),
        changes=changes,
        largest_increase=(
            max(positive_changes, key=lambda change: change.signed_change)
            if positive_changes
            else None
        ),
        largest_decrease=(
            min(negative_changes, key=lambda change: change.signed_change)
            if negative_changes
            else None
        ),
    )


def _analyze_sustained_experiment(
    experiment: ValidatedExperiment,
    *,
    rolling_window_size: int,
    anomaly_threshold: Decimal,
) -> SustainedWorkloadAnalysis:
    record = experiment.record
    identifier = experiment.experiment_identifier
    assert identifier is not None
    workload = _normalize_workload(record.config.workload)
    batches = tuple(
        sorted(record.batches, key=lambda batch: batch.batch_number)
    )
    if len(batches) != record.summary.completed_batch_count:
        raise ValueError(
            f"{identifier}: batch rows disagree with the reported batch count"
        )

    memory_measurements = (
        "Baseline RSS",
        "Final RSS",
        "Incremental RSS",
        "Residual RSS",
    )
    drift_statistics = tuple(
        _build_memory_trend_statistics(
            experiment,
            batches,
            measurement_name=measurement_name,
        )
        for measurement_name in memory_measurements
    )
    observations = tuple(
        observation
        for statistic in drift_statistics
        for observation in statistic.observations
    )
    rolling_statistics = tuple(
        _build_rolling_memory_statistics(
            statistic.observations,
            window_size=rolling_window_size,
        )
        for statistic in drift_statistics
    )
    early_late_comparisons = tuple(
        _build_memory_window_comparison(
            statistic.observations,
            window_size=rolling_window_size,
        )
        for statistic in drift_statistics
        if statistic.measurement_name
        in {"Baseline RSS", "Final RSS", "Incremental RSS"}
    )

    anomaly_measurements = (
        ("Baseline RSS", "MiB"),
        ("Final RSS", "MiB"),
        ("Incremental RSS", "MiB"),
        ("Residual RSS", "MiB"),
        ("Batch duration", "ms"),
    )
    anomaly_results = tuple(
        _detect_mad_anomalies(
            tuple(
                _batch_measurement_value(batch, measurement_name)
                for batch in batches
            ),
            threshold=anomaly_threshold,
            experiment_identifier=identifier,
            workload=workload,
            measurement_name=measurement_name,
            unit=unit,
            batch_numbers=tuple(batch.batch_number for batch in batches),
            numeric_measurements_are_rounded_report_values=(
                record.provenance.numeric_measurements_are_rounded_report_values
            ),
        )
        for measurement_name, unit in anomaly_measurements
    )
    adjacent_changes = tuple(
        _build_adjacent_memory_change_analysis(
            statistic.observations
        )
        for statistic in drift_statistics
        if statistic.measurement_name
        in {"Baseline RSS", "Final RSS", "Incremental RSS"}
    )
    return SustainedWorkloadAnalysis(
        experiment_identifier=identifier,
        workload=workload,
        worker_count=record.config.worker_count,
        batch_count=len(batches),
        reported_experiment_summary=record.summary,
        observations=observations,
        memory_drift_statistics=drift_statistics,
        rolling_statistics=rolling_statistics,
        early_late_comparisons=early_late_comparisons,
        recovery_analysis=_build_memory_recovery_analysis(
            experiment,
            batches,
        ),
        anomaly_results=anomaly_results,
        adjacent_change_analyses=adjacent_changes,
        numeric_measurements_are_rounded_report_values=(
            record.provenance.numeric_measurements_are_rounded_report_values
        ),
        methodological_notes=(
            "All drift, regression, rolling, window, recovery, and anomaly "
            "calculations use displayed batch measurements.",
            "Rounded report summaries remain separately available as "
            "reported_experiment_summary and are not required to equal "
            "recalculations from rounded rows.",
            "MAD screening is descriptive; a flagged value is not a "
            "confirmed measurement error.",
            "A sustained shift can create a cluster of flagged observations.",
            "Rounded measurements and nonstationary trends can influence "
            "MAD-based screening.",
            "An abrupt RSS change does not identify a particular "
            "operating-system mechanism.",
            "Per-batch timestamps are unavailable, so no time-based trend "
            "slope is reported.",
        ),
    )


def _comparative_evidence_limitations(
    dataset: ValidatedExperimentDataset,
    prediction: ComparativeMemoryPredictionAnalysis,
    scaling: ComparativeMemoryScalingAnalysis,
    workload: ComparativeWorkloadAnalysis,
    computational: ComparativeComputationalScalingAnalysis,
    sustained: ComparativeSustainedMemoryAnalysis,
) -> tuple[str, ...]:
    limitations: list[str] = []
    limitations.extend(
        f"Dataset evidence ({note.origin}): {note.message}"
        for note in dataset.evidence_notes
    )
    limitations.extend(
        f"Dataset validation ({warning.code}; {warning.origin}): "
        f"{warning.message}"
        for warning in dataset.warnings
    )
    limitations.extend(prediction.methodological_notes)
    limitations.extend(
        evaluation.evaluation_design
        for evaluation in prediction.evaluations
    )
    limitations.extend(scaling.methodological_notes)
    limitations.extend(
        comparison.evaluation_design
        for cohort in (scaling.hashing, scaling.verification, scaling.combined)
        for comparison in cohort.model_comparisons
    )
    limitations.extend(workload.methodological_notes)
    limitations.extend(computational.methodological_notes)
    for cohort in (computational.hashing, computational.verification):
        limitations.extend(cohort.methodological_notes)
        for point in cohort.points:
            limitations.extend(point.interpretation_limitations)
            limitations.extend(
                point.resource_efficiency.interpretation_limitations
            )
        for marginal in cohort.marginal_analyses:
            limitations.extend(marginal.interpretation_limitations)
            if marginal.marginal_memory_efficiency_limitation is not None:
                limitations.append(
                    marginal.marginal_memory_efficiency_limitation
                )
    limitations.extend(sustained.methodological_notes)
    for cohort in (sustained.hashing, sustained.verification):
        limitations.extend(cohort.methodological_notes)
        for statistic in cohort.memory_drift_statistics:
            limitations.extend(statistic.interpretation_limitations)
        limitations.extend(cohort.recovery_analysis.interpretation_limitations)
        for result in cohort.anomaly_results:
            limitations.extend(result.interpretation_limitations)
    limitations.extend(
        (
            "Process-wide RSS does not isolate Argon2 allocations.",
            "Aggregate active throughput excludes recovery time and is not "
            "wall-clock throughput.",
            "Batch duration is not individual operation or HTTP request latency.",
            "In-sample model fit is not independent validation.",
            "Observed RSS recovery is not proof of committed-memory release.",
            "Descriptive anomaly flags are not confirmed measurement errors.",
            "One formal experiment per workload and concurrency configuration "
            "does not establish repeatability or production safety.",
            "Available-host-memory variation and uncontrolled system activity "
            "can confound cross-run comparisons.",
            "No mixed hashing/verification workload or production capacity "
            "guarantee is established.",
            "P95 and P99 estimates from 20 concurrent batches have limited "
            "reliability.",
            "No universal linear scaling relationship, causal effect, or "
            "optimal concurrency limit is established.",
        )
    )
    return tuple(dict.fromkeys(limitations))


def analyze_comparative_password_memory(
    dataset: ValidatedExperimentDataset,
    *,
    planning_memory_per_worker_mib: Decimal | None = None,
    rolling_window_size: int = 10,
    anomaly_threshold: Decimal = Decimal("3.5"),
) -> ComparativePasswordMemoryAnalysis:
    """Run all existing comparative analyses without duplicating calculations."""

    _validate_analysis_dataset(dataset)
    prediction = analyze_memory_predictions(
        dataset,
        planning_memory_per_worker_mib=planning_memory_per_worker_mib,
    )
    scaling = analyze_memory_scaling(
        dataset,
        planning_memory_per_worker_mib=planning_memory_per_worker_mib,
    )
    workload = analyze_workload_comparisons(dataset)
    computational = analyze_computational_scaling(dataset)
    sustained = analyze_sustained_memory(
        dataset,
        rolling_window_size=rolling_window_size,
        anomaly_threshold=anomaly_threshold,
    )
    anomaly_screening = (
        *sustained.hashing.anomaly_results,
        *sustained.verification.anomaly_results,
    )
    return ComparativePasswordMemoryAnalysis(
        dataset=dataset,
        memory_prediction_analysis=prediction,
        memory_scaling_analysis=scaling,
        workload_comparison_analysis=workload,
        computational_scaling_analysis=computational,
        sustained_memory_analysis=sustained,
        anomaly_screening=anomaly_screening,
        analysis_configuration=ComparativeAnalysisConfiguration(
            planning_memory_per_worker_mib=(
                prediction.planning_model.coefficient_mib_per_worker
            ),
            planning_coefficient_derivation_method=(
                prediction.planning_model.coefficient_derivation_method
            ),
            rolling_window_size=rolling_window_size,
            anomaly_threshold=anomaly_threshold,
            calculation_precision=DECIMAL_CALCULATION_PRECISION,
            rounding_mode=ROUND_HALF_EVEN.__str__(),
        ),
        evidence_limitations=_comparative_evidence_limitations(
            dataset,
            prediction,
            scaling,
            workload,
            computational,
            sustained,
        ),
    )


def _format_comparative_number(
    value: Decimal | int | None,
    *,
    precision: int = 3,
) -> str:
    if value is None:
        return "n/a"
    if type(value) is int:
        return str(value)
    if not isinstance(value, Decimal):
        raise TypeError("report values must be Decimal, int, or None")
    rendered = f"{value:.{precision}f}"
    if rendered.startswith("-") and Decimal(rendered) == 0:
        rendered = rendered[1:]
    return rendered


def _format_comparative_table(
    headers: Sequence[str],
    rows: Sequence[Sequence[str]],
) -> list[str]:
    if not headers:
        raise ValueError("report tables require at least one column")
    if any(len(row) != len(headers) for row in rows):
        raise ValueError("report table row width does not match its header")
    widths = [
        max([len(headers[index]), *(len(row[index]) for row in rows)])
        for index in range(len(headers))
    ]
    lines = [
        " | ".join(
            header.ljust(widths[index])
            for index, header in enumerate(headers)
        ),
        "-+-".join("-" * width for width in widths),
    ]
    lines.extend(
        " | ".join(
            value.ljust(widths[index])
            for index, value in enumerate(row)
        )
        for row in rows
    )
    if not rows:
        lines.append("(none)")
    return lines


def _format_comparative_report_value(
    value: Decimal | None,
    unit: str,
    *,
    precision: int = 3,
) -> str:
    rendered = _format_comparative_number(value, precision=precision)
    return rendered if value is None or not unit else f"{rendered} {unit}"


def _distinct_report_values(
    values: Iterable[object],
) -> str:
    rendered = {
        "unavailable" if value is None else str(value)
        for value in values
    }
    return ", ".join(sorted(rendered)) if rendered else "unavailable"


def _r_squared_report_value(
    value: Decimal | None,
    status: str,
) -> str:
    """Format R-squared without rounding a strictly fractional value to 1."""

    if value is not None:
        if not isinstance(value, Decimal) or not value.is_finite():
            raise ValueError("R-squared value must be finite")
        if value == 0:
            return "0"
        if value == 1:
            return "1"
        return str(value)
    if status == "not_reported_for_through_origin":
        return "n/a (not reported for through-origin fit)"
    return "n/a (zero dependent-variable variance)"


def format_comparative_report(
    analysis: ComparativePasswordMemoryAnalysis,
    *,
    include_anomaly_details: bool = True,
) -> str:
    """Return a deterministic engineering report without filesystem writes."""

    if not isinstance(analysis, ComparativePasswordMemoryAnalysis):
        raise TypeError("analysis must be a ComparativePasswordMemoryAnalysis")
    if type(include_anomaly_details) is not bool:
        raise TypeError("include_anomaly_details must be a boolean")

    dataset = analysis.dataset
    prediction = analysis.memory_prediction_analysis
    scaling = analysis.memory_scaling_analysis
    workload = analysis.workload_comparison_analysis
    computational = analysis.computational_scaling_analysis
    sustained = analysis.sustained_memory_analysis
    configuration = analysis.analysis_configuration
    lines = [
        "COMPARATIVE PASSWORD MEMORY ENGINEERING REPORT",
        "=" * 70,
        f"Dataset: {dataset.dataset_identifier}",
        (
            "Display policy: fixed decimal places by metric; n/a denotes an "
            "undefined or unavailable value as indicated by its status."
        ),
        (
            f"Calculation policy: Decimal precision "
            f"{configuration.calculation_precision}, "
            f"{configuration.rounding_mode}."
        ),
    ]

    def section(number: int, title: str) -> None:
        lines.extend(["", f"{number}. {title}", "-" * 70])

    def table(headers: Sequence[str], rows: Sequence[Sequence[str]]) -> None:
        lines.extend(_format_comparative_table(headers, rows))

    # 1. Executive summary
    section(1, "EXECUTIVE SUMMARY")
    lines.extend(
        (
            f"Dataset identifier: {dataset.dataset_identifier}",
            f"Experiments: {dataset.experiment_count}",
            f"Concurrent experiments: {len(dataset.concurrent_experiments)}",
            f"Sustained experiments: {len(dataset.sustained_experiments)}",
            f"Completed batches: {dataset.total_batch_count}",
            f"Completed operations: {dataset.total_completed_operations}",
            f"Hashing operations: {dataset.total_hashing_operations}",
            f"Verification operations: {dataset.total_verification_operations}",
            f"Memory samples: {dataset.total_memory_samples}",
            (
                "Overall concurrent mean-of-ratios empirical coefficient: "
                f"{_format_comparative_number(prediction.empirical_estimate.coefficient_mib_per_worker, precision=4)} "
                "MiB/worker."
            ),
            (
                "Combined concurrent OLS: slope "
                f"{_format_comparative_number(scaling.combined.ordinary_least_squares.slope_mib_per_worker, precision=4)} "
                "MiB/worker, intercept "
                f"{_format_comparative_number(scaling.combined.ordinary_least_squares.intercept_mib, precision=4)} "
                "MiB, in-sample R-squared "
                f"{_r_squared_report_value(scaling.combined.ordinary_least_squares.r_squared, scaling.combined.ordinary_least_squares.r_squared_status)}."
            ),
            (
                "Sustained incremental-RSS net changes (first to last batch): "
                f"FM-09 {_format_comparative_report_value(next(item.signed_net_change for item in sustained.hashing.memory_drift_statistics if item.measurement_name == 'Incremental RSS'), 'MiB')}; "
                f"FM-10 {_format_comparative_report_value(next(item.signed_net_change for item in sustained.verification.memory_drift_statistics if item.measurement_name == 'Incremental RSS'), 'MiB')}."
            ),
            (
                "Findings are descriptive; they do not establish causal "
                "effects, production safety, or a validated concurrency optimum."
            ),
        )
    )

    # 2. Experimental configuration
    section(2, "EXPERIMENTAL CONFIGURATION")
    records = tuple(item.record for item in dataset.experiments)
    lines.extend(
        (
            "Argon2 parameters (per parsed experiment):",
            f"  Type: {_distinct_report_values(record.config.argon2_parameters.algorithm_type for record in records)}",
            f"  Time cost: {_distinct_report_values(record.config.argon2_parameters.time_cost for record in records)}",
            f"  Memory cost: {_distinct_report_values(record.config.argon2_parameters.memory_cost_kib for record in records)} KiB",
            f"  Parallelism: {_distinct_report_values(record.config.argon2_parameters.parallelism for record in records)}",
            f"  Hash length: {_distinct_report_values(record.config.argon2_parameters.hash_length for record in records)} bytes",
            f"  Salt length: {_distinct_report_values(record.config.argon2_parameters.salt_length for record in records)} bytes",
            (
                "Theoretical memory coefficient: "
                f"{_format_comparative_report_value(prediction.theoretical_model.coefficient_mib_per_worker, 'MiB/worker', precision=4)}."
            ),
            (
                "Preliminary planning coefficient: "
                f"{_format_comparative_report_value(prediction.planning_model.coefficient_mib_per_worker, 'MiB/worker', precision=4)}; "
                f"{prediction.planning_model.coefficient_derivation_method}"
            ),
            f"Requested sampling interval: {_distinct_report_values(record.config.requested_sampling_interval_seconds for record in records)} seconds",
            f"Configured recovery interval: {_distinct_report_values(record.config.configured_recovery_interval_seconds for record in records)} seconds",
            f"Recovery interval notes: {_distinct_report_values(record.config.recovery_interval_note for record in records)}",
            f"Reported CLI modes: {_distinct_report_values(record.config.reported_cli_mode for record in records)}",
        )
    )
    environment_fields: tuple[tuple[str, str], ...] = (
        ("Python version", "python_version"),
        ("Operating system", "operating_system"),
        ("Machine architecture", "machine_architecture"),
        ("Logical CPU count", "logical_cpu_count"),
        ("Available CPU count", "available_cpu_count"),
        ("Total host memory", "total_host_memory_mib"),
        ("Available host memory before execution", "available_host_memory_before_execution_mib"),
    )
    lines.append("Environment metadata across experiments:")
    for label, field_name in environment_fields:
        values = tuple(
            getattr(record.environment, field_name)
            for record in records
        )
        if field_name.endswith("_mib"):
            available_values = tuple(
                value for value in values if isinstance(value, Decimal)
            )
            value_text = _distinct_report_values(
                (
                    _format_comparative_report_value(value, "MiB")
                    if isinstance(value, Decimal)
                    else None
                    for value in values
                )
            )
            if field_name == "available_host_memory_before_execution_mib":
                if available_values:
                    value_text += (
                        f"; range {_format_comparative_report_value(min(available_values), 'MiB')}-"
                        f"{_format_comparative_report_value(max(available_values), 'MiB')}"
                    )
                else:
                    value_text += "; variation unavailable"
        else:
            value_text = _distinct_report_values(values)
        lines.append(f"  {label}: {value_text}")
    package_versions = sorted(
        {
            f"{name} {version}"
            for record in records
            for name, version in record.environment.package_versions
        }
    )
    lines.append(
        "  Package versions: "
        + (", ".join(package_versions) if package_versions else "unavailable")
    )
    for label, values in (
        (
            "Expected memory per worker",
            (record.config.expected_memory_per_worker_mib for record in records),
        ),
        (
            "Estimated memory per worker",
            (record.config.estimated_memory_per_worker_mib for record in records),
        ),
        (
            "Minimum available-memory reserve",
            (
                record.config.minimum_available_memory_reserve_mib
                for record in records
            ),
        ),
    ):
        lines.append(
            f"  {label}: {_distinct_report_values(values)} MiB"
        )

    # 3. Dataset inventory and provenance
    section(3, "DATASET INVENTORY AND PROVENANCE")
    table(
        (
            "ID",
            "Workload",
            "Run",
            "Workers",
            "Batches",
            "Operations",
            "Samples",
            "Source filename",
        ),
        tuple(
            (
                experiment.experiment_identifier or "unassigned",
                _normalize_workload(experiment.record.config.workload),
                experiment.record.config.run_kind,
                str(experiment.record.config.worker_count),
                str(experiment.record.summary.completed_batch_count),
                str(experiment.record.summary.completed_operation_count),
                str(experiment.record.summary.total_memory_sample_count),
                experiment.record.provenance.source_filename,
            )
            for experiment in dataset.experiments
        ),
    )
    lines.extend(
        (
            "Formal experiment identifiers are externally assigned by the "
            "dataset specification; they are not embedded report identifiers.",
            "Evidence notes:",
        )
    )
    if dataset.evidence_notes:
        lines.extend(
            f"  - {note.origin}: {note.message}"
            for note in dataset.evidence_notes
        )
    else:
        lines.append("  - None supplied.")
    if dataset.warnings:
        lines.append("Dataset validation warnings:")
        lines.extend(
            f"  - {warning.code} ({warning.origin}): {warning.message}"
            for warning in dataset.warnings
        )

    # 4. Memory prediction statistics
    section(4, "MEMORY PREDICTION STATISTICS")
    empirical = prediction.empirical_estimate
    lines.extend(
        (
            f"Theoretical coefficient: {_format_comparative_report_value(prediction.theoretical_model.coefficient_mib_per_worker, 'MiB/worker', precision=4)}",
            f"Overall empirical coefficient (equal-weighted mean of ratios): {_format_comparative_report_value(empirical.coefficient_mib_per_worker, 'MiB/worker', precision=4)} (n={empirical.observation_count})",
            f"Hashing empirical coefficient: {_format_comparative_report_value(empirical.hashing_coefficient_mib_per_worker, 'MiB/worker', precision=4)} (n={empirical.hashing_observation_count})",
            f"Verification empirical coefficient: {_format_comparative_report_value(empirical.verification_coefficient_mib_per_worker, 'MiB/worker', precision=4)} (n={empirical.verification_observation_count})",
            f"Preliminary planning coefficient: {_format_comparative_report_value(prediction.planning_model.coefficient_mib_per_worker, 'MiB/worker', precision=4)}",
            f"Planning allowance over overall empirical coefficient: {_format_comparative_report_value(prediction.planning_allowance_mib, 'MiB/worker', precision=4)} ({_format_comparative_report_value(prediction.planning_allowance_percentage, '%', precision=2)})",
            "The planning model is an advisory preliminary assumption. Its deliberate overprediction is not an implementation defect or a production safety guarantee.",
        )
    )
    evaluation_groups: tuple[
        Literal[
            "concurrent_experiment",
            "concurrent_batch",
            "sustained_experiment",
            "sustained_batch",
        ],
        ...,
    ] = (
        "concurrent_experiment",
        "concurrent_batch",
        "sustained_experiment",
        "sustained_batch",
    )
    for group in evaluation_groups:
        evaluations = prediction.evaluations_for(group)
        if not evaluations:
            continue
        lines.extend(["", f"Evaluation cohort: {group}"])
        lines.append(f"Evaluation design: {evaluations[0].evaluation_design}")
        table(
            (
                "Model",
                "N",
                "Bias MiB",
                "MAE MiB",
                "RMSE MiB",
                "Expected-denominator error %",
                "Conventional MAPE %",
                "Max abs error MiB",
                "Under",
                "Over",
                "Exact",
                "Undefined expected %",
                "Undefined MAPE",
            ),
            tuple(
                (
                    evaluation.model.description,
                    str(evaluation.error_statistics.observation_count),
                    _format_comparative_number(
                        evaluation.error_statistics.mean_signed_error_mib
                    ),
                    _format_comparative_number(
                        evaluation.error_statistics.mean_absolute_error_mib
                    ),
                    _format_comparative_number(
                        evaluation.error_statistics.root_mean_squared_error_mib
                    ),
                    _format_comparative_number(
                        evaluation.error_statistics.mean_expected_denominator_percentage_error,
                        precision=2,
                    ),
                    _format_comparative_number(
                        evaluation.error_statistics.conventional_mape,
                        precision=2,
                    ),
                    _format_comparative_number(
                        evaluation.error_statistics.maximum_absolute_error_mib
                    ),
                    str(evaluation.error_statistics.underprediction_count),
                    str(evaluation.error_statistics.overprediction_count),
                    str(evaluation.error_statistics.exact_prediction_count),
                    str(
                        evaluation.error_statistics
                        .undefined_expected_denominator_percentage_count
                    ),
                    str(
                        evaluation.error_statistics
                        .undefined_conventional_mape_count
                    ),
                )
                for evaluation in evaluations
            ),
        )

    # 5. Regression and memory scaling
    section(5, "REGRESSION AND MEMORY SCALING")
    regression_rows: list[tuple[str, ...]] = []
    for label, cohort in (
        ("Hashing", scaling.hashing),
        ("Verification", scaling.verification),
        ("Combined", scaling.combined),
    ):
        for model_label, result in (
            ("OLS with intercept", cohort.ordinary_least_squares),
            ("Through origin", cohort.through_origin),
        ):
            regression_rows.append(
                (
                    label,
                    model_label,
                    str(result.observation_count),
                    _format_comparative_number(
                        result.slope_mib_per_worker,
                        precision=5,
                    ),
                    _format_comparative_number(
                        result.intercept_mib,
                        precision=5,
                    ),
                    _format_comparative_number(
                        result.sum_squared_errors_mib_squared
                    ),
                    _format_comparative_number(
                        result.mean_absolute_error_mib
                    ),
                    _format_comparative_number(
                        result.root_mean_squared_error_mib
                    ),
                    _r_squared_report_value(
                        result.r_squared,
                        result.r_squared_status,
                    ),
                )
            )
    table(
        (
            "Cohort",
            "Fit",
            "N",
            "Slope MiB/worker",
            "Intercept MiB",
            "SSE MiB^2",
            "MAE MiB",
            "RMSE MiB",
            "R-squared",
        ),
        regression_rows,
    )
    lines.extend(
        (
            "All regression fits and model evaluations below are in-sample. "
            "The empirical model is the mean of experiment-level ratios; the "
            "planning coefficient is preliminary.",
            "Five-model comparisons:",
        )
    )
    table(
        (
            "Cohort",
            "Model",
            "N",
            "Slope MiB/worker",
            "Intercept MiB",
            "SSE MiB^2",
            "MAE MiB",
            "RMSE MiB",
            "Max abs residual MiB",
        ),
        tuple(
            (
                cohort.cohort,
                comparison.model_label,
                str(comparison.observation_count),
                _format_comparative_number(
                    comparison.slope_mib_per_worker,
                    precision=5,
                ),
                _format_comparative_number(
                    comparison.intercept_mib,
                    precision=5,
                ),
                _format_comparative_number(
                    comparison.sum_squared_errors_mib_squared
                ),
                _format_comparative_number(
                    comparison.mean_absolute_error_mib
                ),
                _format_comparative_number(
                    comparison.root_mean_squared_error_mib
                ),
                _format_comparative_number(
                    comparison.maximum_absolute_residual_mib
                ),
            )
            for cohort in (scaling.hashing, scaling.verification, scaling.combined)
            for comparison in cohort.model_comparisons
        ),
    )
    lines.extend(
        (
            "Descriptive memory scaling (observed values are experiment-level "
            "reported means; transitions are adjacent worker configurations):",
        )
    )
    table(
        (
            "Workload",
            "Workers",
            "Observed MiB",
            "Observed / 1-worker",
            "Theoretical / 1-worker",
            "Observed MiB/worker",
            "Marginal increase MiB",
            "Marginal MiB/additional worker",
        ),
        tuple(
            (
                cohort.cohort,
                str(point.worker_count),
                _format_comparative_number(
                    point.observed_mean_incremental_rss_mib
                ),
                _format_comparative_number(
                    point.observed_scaling_relative_to_one_worker,
                    precision=4,
                ),
                _format_comparative_number(
                    point.theoretical_scaling_relative_to_one_worker,
                    precision=4,
                ),
                _format_comparative_number(
                    point.observed_memory_per_worker_mib
                ),
                _format_comparative_number(
                    point.marginal_memory_increase_mib
                ),
                _format_comparative_number(
                    point.marginal_memory_increase_per_additional_worker_mib
                ),
            )
            for cohort in (scaling.hashing, scaling.verification)
            for point in cohort.scaling_points
        ),
    )

    # 6. Hashing versus verification
    section(6, "HASHING VERSUS VERIFICATION")
    lines.append(
        "Signed differences are verification minus hashing; relative "
        "differences use the absolute hashing value. Ratios are "
        "verification-to-hashing."
    )
    comparison_metrics = (
        "Mean batch incremental RSS",
        "Batch incremental RSS coefficient of variation",
        "Mean batch duration",
        "P95 batch duration",
        "P99 batch duration",
        "Batch duration coefficient of variation",
        "Aggregate active throughput",
    )

    def workload_metric_rows(
        comparison: WorkloadComparison,
    ) -> tuple[tuple[str, ...], ...]:
        rows: list[tuple[str, ...]] = []
        for metric_name in comparison_metrics:
            metric = comparison.metric(metric_name)
            rows.append(
                (
                    comparison.run_kind,
                    str(comparison.worker_count),
                    comparison.hashing_experiment_identifier,
                    comparison.verification_experiment_identifier,
                    metric.metric_name,
                    _format_comparative_number(metric.hashing_value),
                    _format_comparative_number(metric.verification_value),
                    _format_comparative_number(metric.signed_difference),
                    _format_comparative_number(
                        metric.relative_difference_percentage,
                        precision=2,
                    ),
                    _format_comparative_number(
                        metric.verification_to_hashing_ratio,
                        precision=4,
                    ),
                    metric.unit,
                )
            )
        return tuple(rows)

    table(
        (
            "Run",
            "Workers",
            "Hash ID",
            "Verification ID",
            "Metric",
            "Hashing",
            "Verification",
            "Signed diff",
            "Relative diff %",
            "V/H ratio",
            "Unit",
        ),
        tuple(
            row
            for comparison in workload.concurrent_comparisons
            for row in workload_metric_rows(comparison)
        ),
    )
    lines.extend(
        (
            "Sustained comparison (separate four-worker, 100-batch cohort):",
        )
    )
    table(
        (
            "Run",
            "Workers",
            "Hash ID",
            "Verification ID",
            "Metric",
            "Hashing",
            "Verification",
            "Signed diff",
            "Relative diff %",
            "V/H ratio",
            "Unit",
        ),
        workload_metric_rows(workload.sustained_comparison),
    )
    lines.append(
        "Comparisons use rounded historical report statistics. These runs "
        "occurred at different times and are not paired repeated trials."
    )

    # 7. Computational scaling
    section(7, "COMPUTATIONAL SCALING")
    lines.append(
        "Throughput is aggregate active throughput, excluding recovery "
        "intervals; it is not wall-clock throughput. Duration values are "
        "batch durations, not request latency."
    )
    computational_cohorts = (
        computational.hashing,
        computational.verification,
    )
    table(
        (
            "Workload",
            "Workers",
            "Experiment",
            "Active ops/s",
            "Speedup",
            "Efficiency %",
            "Ideal ops/s",
            "Signed diff ops/s",
            "Mean duration inflation %",
            "P95 inflation %",
            "P99 inflation %",
            "Memory ops/s/GiB",
        ),
        tuple(
            (
                cohort.workload,
                str(point.worker_count),
                point.experiment_identifier,
                _format_comparative_number(
                    point.aggregate_active_throughput_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(point.speedup, precision=4),
                _format_comparative_number(
                    point.scaling_efficiency_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    point.ideal_linear_throughput_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(
                    point.signed_throughput_difference_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(
                    point.mean_duration_inflation_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    point.p95_duration_inflation_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    point.p99_duration_inflation_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    point.resource_efficiency.operations_per_second_per_gib,
                    precision=2,
                ),
            )
            for cohort in computational_cohorts
            for point in cohort.points
        ),
    )
    lines.append("Marginal throughput and resource efficiency:")
    table(
        (
            "Workload",
            "Workers",
            "Additional ops/s",
            "Gain %",
            "Ops/s per added worker",
            "Additional memory MiB",
            "Ops/s per added GiB",
            "Mean duration change %",
            "Memory status",
        ),
        tuple(
            (
                cohort.workload,
                f"{item.previous_worker_count}->{item.worker_count}",
                _format_comparative_number(
                    item.additional_throughput_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(
                    item.relative_throughput_improvement_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    item.additional_throughput_per_added_worker_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(
                    item.additional_memory_mib,
                    precision=3,
                ),
                _format_comparative_number(
                    item.additional_throughput_per_additional_gib_ops_per_second,
                    precision=2,
                ),
                _format_comparative_number(
                    item.relative_mean_batch_duration_change_percentage,
                    precision=2,
                ),
                item.marginal_memory_status,
            )
            for cohort in computational_cohorts
            for item in cohort.marginal_analyses
        ),
    )
    table(
        (
            "Workload",
            "Highest active throughput",
            "Highest memory efficiency",
            "Apparent superlinear speedup",
            "Marginal percentage gains decline",
            "Marginal absolute gains decline",
            "Efficiency declines",
            "Mean duration rises",
        ),
        tuple(
            (
                cohort.workload,
                f"{cohort.highest_throughput_ops_per_second:.2f} ops/s "
                f"at {cohort.highest_throughput_worker_count} workers "
                f"({cohort.highest_throughput_experiment_identifier})",
                (
                    f"{cohort.highest_memory_efficiency_ops_per_second_per_gib:.2f} "
                    f"ops/s/GiB at {cohort.highest_memory_efficiency_worker_count} "
                    f"workers ({cohort.highest_memory_efficiency_experiment_identifier})"
                    if cohort.highest_memory_efficiency_ops_per_second_per_gib
                    is not None
                    else "n/a"
                ),
                "yes" if cohort.has_apparent_superlinear_speedup else "no",
                _format_optional_bool(
                    cohort.marginal_percentage_gains_decline_monotonically
                ),
                _format_optional_bool(
                    cohort.marginal_absolute_gains_decline_monotonically
                ),
                _format_optional_bool(
                    cohort.scaling_efficiency_declines_monotonically
                ),
                _format_optional_bool(
                    cohort.mean_batch_duration_increases_monotonically
                ),
            )
            for cohort in computational_cohorts
        ),
    )
    lines.append(
        "Apparent superlinear observations are preserved as descriptive "
        "results. No production optimum is declared."
    )

    # 8. Sustained memory drift
    section(8, "SUSTAINED MEMORY DRIFT")
    lines.append(
        f"Rolling window: {sustained.rolling_window_size} batches; "
        "complete trailing windows only."
    )
    for cohort in (sustained.hashing, sustained.verification):
        summary = cohort.reported_experiment_summary
        lines.extend(
            (
                "",
                f"{cohort.experiment_identifier} ({cohort.workload}, "
                f"{cohort.worker_count} workers, {cohort.batch_count} batches)",
                "Reported experiment-level summary (as printed in source report):",
                (
                    f"  Baseline RSS {_format_comparative_report_value(summary.baseline_rss_mib, 'MiB')}; "
                    f"maximum observed RSS {_format_comparative_report_value(summary.maximum_observed_rss_mib, 'MiB')}; "
                    f"final RSS {_format_comparative_report_value(summary.final_rss_mib, 'MiB')}."
                ),
                (
                    f"  Peak incremental RSS {_format_comparative_report_value(summary.peak_incremental_rss_mib, 'MiB')}; "
                    f"experiment residual RSS {_format_comparative_report_value(summary.experiment_residual_rss_mib, 'MiB')}; "
                    f"samples {summary.total_memory_sample_count}."
                ),
                "Recalculated statistics use the displayed batch rows:",
            )
        )
        table(
            (
                "Measurement",
                "N",
                "First (batch)",
                "Last (batch)",
                "Net MiB",
                "Relative %",
                "Min MiB",
                "Max MiB",
                "Mean MiB",
                "Median MiB",
                "Population SD MiB",
                "Slope MiB/batch",
                "Intercept MiB",
                "SSE MiB^2",
                "RMSE MiB",
                "R-squared",
            ),
            tuple(
                (
                    statistic.measurement_name,
                    str(statistic.observation_count),
                    f"{_format_comparative_number(statistic.first_value)} "
                    f"({statistic.first_batch_number})",
                    f"{_format_comparative_number(statistic.last_value)} "
                    f"({statistic.last_batch_number})",
                    _format_comparative_number(statistic.signed_net_change),
                    _format_comparative_number(
                        statistic.relative_net_change_percentage,
                        precision=2,
                    ),
                    _format_comparative_number(statistic.minimum),
                    _format_comparative_number(statistic.maximum),
                    _format_comparative_number(statistic.mean),
                    _format_comparative_number(statistic.median),
                    _format_comparative_number(
                        statistic.population_standard_deviation
                    ),
                    _format_comparative_number(
                        statistic.regression_slope_per_batch,
                        precision=6,
                    ),
                    _format_comparative_number(
                        statistic.regression_intercept,
                        precision=4,
                    ),
                    _format_comparative_number(statistic.sum_squared_errors),
                    _format_comparative_number(
                        statistic.root_mean_squared_error
                    ),
                    _r_squared_report_value(
                        statistic.r_squared,
                        statistic.r_squared_status,
                    ),
                )
                for statistic in cohort.memory_drift_statistics
            ),
        )
        lines.append(
            "Rolling-window observations (number of complete windows and endpoint means):"
        )
        table(
            (
                "Measurement",
                "Observations",
                "Window size",
                "Window count",
                "Status",
                "First rolling mean",
                "Last rolling mean",
            ),
            tuple(
                (
                    item.measurement_name,
                    str(item.observation_count),
                    str(item.window_size),
                    str(len(item.windows)),
                    item.availability_status,
                    _format_comparative_number(
                        item.windows[0].mean if item.windows else None
                    ),
                    _format_comparative_number(
                        item.windows[-1].mean if item.windows else None
                    ),
                )
                for item in cohort.rolling_statistics
            ),
        )
        lines.append("Early-versus-late window comparisons:")
        table(
            ("Measurement", "Window", "First mean", "Last mean", "Difference", "Relative %", "Status"),
            tuple(
                (
                    item.measurement_name,
                    str(item.window_size),
                    _format_comparative_number(item.first_window_mean),
                    _format_comparative_number(item.last_window_mean),
                    _format_comparative_number(item.signed_difference),
                    _format_comparative_number(
                        item.relative_difference_percentage,
                        precision=2,
                    ),
                    item.availability_status,
                )
                for item in cohort.early_late_comparisons
            ),
        )
        recovery = cohort.recovery_analysis
        lines.append(
            "Recovery percentage = (peak RSS - final RSS) / "
            "incremental RSS * 100; it is an observed RSS ratio."
        )
        lines.append("RSS-recovery calculations:")
        table(
            (
                "N",
                "Minimum %",
                "Maximum %",
                "Mean %",
                "Above 100% batches",
                "Undefined batches",
            ),
            ((
                str(recovery.observation_count),
                _format_comparative_number(
                    recovery.minimum_recovery_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    recovery.maximum_recovery_percentage,
                    precision=2,
                ),
                _format_comparative_number(
                    recovery.mean_recovery_percentage,
                    precision=2,
                ),
                str(len(recovery.above_100_batch_numbers)),
                str(len(recovery.undefined_batch_numbers)),
            ),),
        )
        lines.append(
            "Largest adjacent-batch RSS changes (increases and decreases):"
        )
        table(
            (
                "Measurement",
                "Largest increase MiB",
                "Transition",
                "Largest decrease MiB",
                "Transition",
            ),
            tuple(
                (
                    item.measurement_name,
                    _format_comparative_number(
                        item.largest_increase.signed_change
                        if item.largest_increase is not None
                        else None
                    ),
                    (
                        f"{item.largest_increase.start_batch_number}->"
                        f"{item.largest_increase.end_batch_number}"
                        if item.largest_increase is not None
                        else "n/a"
                    ),
                    _format_comparative_number(
                        item.largest_decrease.signed_change
                        if item.largest_decrease is not None
                        else None
                    ),
                    (
                        f"{item.largest_decrease.start_batch_number}->"
                        f"{item.largest_decrease.end_batch_number}"
                        if item.largest_decrease is not None
                        else "n/a"
                    ),
                )
                for item in cohort.adjacent_change_analyses
            ),
        )
        lines.append(
            "Reported experiment summaries are not required to equal "
            "recalculations from rounded batch rows."
        )

    # 9. Anomaly screening
    section(9, "ANOMALY SCREENING")
    lines.extend(
        (
            "Method: median absolute deviation (MAD), modified Z-score "
            "0.67448975 * (value - median) / MAD.",
            (
                f"Threshold: absolute modified Z-score > "
                f"{_format_comparative_number(configuration.anomaly_threshold, precision=2)}; "
                "MAD=0 yields unavailable scores, not zero scores."
            ),
            "Anomaly flags do not remove observations from any analysis.",
            (
                "Anomaly details: "
                + ("included below." if include_anomaly_details else "omitted by request.")
            ),
        )
    )
    table(
        (
            "Experiment",
            "Measurement",
            "Unit",
            "N",
            "Median",
            "MAD",
            "Flagged",
            "Scoring status",
            "MAD-zero deviations",
        ),
        tuple(
            (
                result.experiment_identifier or "unspecified",
                result.measurement_name or "unspecified",
                result.unit or "unspecified",
                str(result.observation_count),
                _format_comparative_number(result.median),
                _format_comparative_number(
                    result.median_absolute_deviation
                ),
                str(result.flagged_observation_count),
                result.scoring_status,
                str(len(result.deviation_observations)),
            )
            for result in analysis.anomaly_screening
        ),
    )
    if include_anomaly_details:
        flagged_rows = tuple(
            (
                result.experiment_identifier or "unspecified",
                result.measurement_name or "unspecified",
                str(item.batch_number or item.observation_index),
                _format_comparative_number(item.observed_value),
                _format_comparative_number(
                    item.modified_z_score,
                    precision=4,
                ),
            )
            for result in analysis.anomaly_screening
            for item in result.flagged_observations
        )
        lines.append("Flagged observations (batch, value, modified Z-score):")
        table(
            ("Experiment", "Measurement", "Batch", "Observed value", "Modified Z"),
            flagged_rows,
        )
        deviation_rows = tuple(
            (
                result.experiment_identifier or "unspecified",
                result.measurement_name or "unspecified",
                str(item.batch_number or item.observation_index),
                _format_comparative_number(item.observed_value),
                item.classification,
            )
            for result in analysis.anomaly_screening
            for item in result.deviation_observations
        )
        lines.append(
            "Deviations for which zero MAD prevents scoring "
            "(not classified as MAD anomalies):"
        )
        table(
            ("Experiment", "Measurement", "Batch", "Observed value", "Status"),
            deviation_rows,
        )
    else:
        lines.append(
            "Flagged-observation and zero-MAD deviation details were omitted; "
            "their summary counts and scoring statuses remain above."
        )

    # 10. Evidence limitations
    section(10, "EVIDENCE LIMITATIONS")
    lines.extend(f"- {limitation}" for limitation in analysis.evidence_limitations)

    # 11. Engineering observations
    section(11, "ENGINEERING OBSERVATIONS")
    combined_ols = scaling.combined.ordinary_least_squares
    hashing_memory_change = next(
        item
        for item in sustained.hashing.memory_drift_statistics
        if item.measurement_name == "Incremental RSS"
    )
    verification_memory_change = next(
        item
        for item in sustained.verification.memory_drift_statistics
        if item.measurement_name == "Incremental RSS"
    )
    lines.extend(
        (
            (
                "- The descriptive combined concurrent OLS slope is "
                f"{_format_comparative_report_value(combined_ols.slope_mib_per_worker, 'MiB/worker', precision=4)} "
                f"with intercept {_format_comparative_report_value(combined_ols.intercept_mib, 'MiB', precision=4)}; "
                "this in-sample fit is not evidence of a universal linear law."
            ),
            (
                "- The equal-weighted empirical coefficient and theoretical "
                "coefficient are "
                f"{_format_comparative_report_value(prediction.empirical_estimate.coefficient_mib_per_worker, 'MiB/worker', precision=4)} "
                "and "
                f"{_format_comparative_report_value(prediction.theoretical_model.coefficient_mib_per_worker, 'MiB/worker', precision=4)}; "
                "the planning coefficient remains preliminary."
            ),
            (
                "- Sustained incremental RSS changed by "
                f"{_format_comparative_report_value(hashing_memory_change.signed_net_change, 'MiB')} "
                f"for FM-09 and "
                f"{_format_comparative_report_value(verification_memory_change.signed_net_change, 'MiB')} "
                "for FM-10 from first to last displayed batch. The declines "
                "in baseline/final RSS have no established cause."
            ),
            (
                "- Concurrent throughput, efficiency, memory, and duration "
                "patterns vary by workload and worker configuration; "
                "superlinear observations are retained where present but "
                "do not identify a production optimum."
            ),
            (
                "- No observation in this report establishes production "
                "safety, absence of memory leaks, or causal workload effects."
            ),
        )
    )
    return "\n".join(lines)


def _format_optional_bool(value: bool | None) -> str:
    if value is None:
        return "unavailable"
    return "yes" if value else "no"


def analyze_sustained_memory(
    dataset: ValidatedExperimentDataset,
    *,
    rolling_window_size: int = 10,
    anomaly_threshold: Decimal = Decimal("3.5"),
) -> ComparativeSustainedMemoryAnalysis:
    """Analyze sustained batches using 34-digit Decimal arithmetic.

    The existing ROUND_HALF_EVEN precision policy is used throughout. The
    descriptive regression uses batch numbers, not elapsed time.
    """

    _validate_analysis_dataset(dataset)
    if type(rolling_window_size) is not int or rolling_window_size <= 0:
        raise ValueError("rolling_window_size must be a positive integer")
    _validate_anomaly_threshold(anomaly_threshold)
    hashing, verification = _match_sustained_workloads(dataset)
    _validate_workload_match(hashing, verification)
    hashing_analysis = _analyze_sustained_experiment(
        hashing,
        rolling_window_size=rolling_window_size,
        anomaly_threshold=anomaly_threshold,
    )
    verification_analysis = _analyze_sustained_experiment(
        verification,
        rolling_window_size=rolling_window_size,
        anomaly_threshold=anomaly_threshold,
    )
    return ComparativeSustainedMemoryAnalysis(
        dataset_identifier=dataset.dataset_identifier,
        hashing=hashing_analysis,
        verification=verification_analysis,
        rolling_window_size=rolling_window_size,
        anomaly_threshold=anomaly_threshold,
        calculation_precision=DECIMAL_CALCULATION_PRECISION,
        methodological_notes=(
            "FM-09 and FM-10 are analyzed separately; sustained batches are "
            "not pooled across workloads.",
            "Only two experiments are available, each with four workers and "
            "100 batches.",
            "Recovery intervals occurred between batches; durations and "
            "slopes are not continuous time-series measurements.",
            "All source values are rounded historical measurements of "
            "process-wide RSS; raw memory samples are not reconstructed.",
            "Host activity was uncontrolled and Windows working-set "
            "behavior may affect reported RSS.",
            "MAD screening is descriptive and does not prove a measurement "
            "error or absence of memory leaks.",
            "Immediate final RSS is not a separate post-recovery-interval "
            "measurement; no production memory-leak guarantees are made.",
        ),
    )


def _json_decimal(value: Decimal | None) -> str | None:
    if value is None:
        return None
    if not isinstance(value, Decimal):
        raise TypeError("JSON Decimal fields must contain Decimal or None")
    if not value.is_finite():
        raise ValueError("nonfinite Decimal values cannot be serialized")
    return str(value)


def _json_datetime(value: datetime) -> str:
    if not isinstance(value, datetime):
        raise TypeError("timestamp fields must contain datetime values")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamp fields must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _serialize_statistics(statistics: ReportedStatistics) -> dict[str, object]:
    return {
        "count": statistics.count,
        "minimum": _json_decimal(statistics.minimum),
        "maximum": _json_decimal(statistics.maximum),
        "mean": _json_decimal(statistics.mean),
        "median": _json_decimal(statistics.median),
        "population_standard_deviation": _json_decimal(
            statistics.standard_deviation
        ),
        "unit": statistics.unit,
    }


def _serialize_experiment_summary(summary: ExperimentSummary) -> dict[str, object]:
    return {
        "workload": summary.workload,
        "worker_count": summary.worker_count,
        "completed_batch_count": summary.completed_batch_count,
        "completed_operation_count": summary.completed_operation_count,
        "baseline_rss_mib": _json_decimal(summary.baseline_rss_mib),
        "maximum_observed_rss_mib": _json_decimal(
            summary.maximum_observed_rss_mib
        ),
        "final_rss_mib": _json_decimal(summary.final_rss_mib),
        "peak_incremental_rss_mib": _json_decimal(
            summary.peak_incremental_rss_mib
        ),
        "experiment_residual_rss_mib": _json_decimal(
            summary.experiment_residual_rss_mib
        ),
        "batch_rss_statistics": {
            "baseline_rss": _serialize_statistics(
                summary.batch_rss_statistics.baseline_rss
            ),
            "peak_rss": _serialize_statistics(
                summary.batch_rss_statistics.peak_rss
            ),
            "final_rss": _serialize_statistics(
                summary.batch_rss_statistics.final_rss
            ),
            "incremental_rss": _serialize_statistics(
                summary.batch_rss_statistics.incremental_rss
            ),
            "residual_rss": _serialize_statistics(
                summary.batch_rss_statistics.residual_rss
            ),
        },
        "duration_statistics": _serialize_statistics(
            summary.duration_statistics
        ),
        "duration_percentiles_ms": {
            "p50": _json_decimal(summary.duration_percentiles.p50_ms),
            "p95": _json_decimal(summary.duration_percentiles.p95_ms),
            "p99": _json_decimal(summary.duration_percentiles.p99_ms),
        },
        "total_active_batch_duration_ms": _json_decimal(
            summary.total_active_batch_duration_ms
        ),
        "throughput_statistics": _serialize_statistics(
            summary.throughput_statistics
        ),
        "aggregate_active_batch_throughput_ops_per_second": _json_decimal(
            summary.aggregate_active_batch_throughput_ops_per_second
        ),
        "memory_prediction": {
            "expected_memory_per_worker_mib": _json_decimal(
                summary.memory_prediction.expected_memory_per_worker_mib
            ),
            "expected_batch_memory_mib": _json_decimal(
                summary.memory_prediction.expected_batch_memory_mib
            ),
            "mean_observed_batch_memory_mib": _json_decimal(
                summary.memory_prediction.mean_observed_batch_memory_mib
            ),
            "mean_observed_memory_per_worker_mib": _json_decimal(
                summary.memory_prediction.mean_observed_memory_per_worker_mib
            ),
            "signed_prediction_error_mib": _json_decimal(
                summary.memory_prediction.signed_prediction_error_mib
            ),
            "absolute_prediction_error_mib": _json_decimal(
                summary.memory_prediction.absolute_prediction_error_mib
            ),
            "percentage_prediction_error": _json_decimal(
                summary.memory_prediction.percentage_prediction_error
            ),
        },
        "memory_growth": {
            "first_batch_baseline_mib": _json_decimal(
                summary.memory_growth.first_batch_baseline_mib
            ),
            "last_batch_baseline_mib": _json_decimal(
                summary.memory_growth.last_batch_baseline_mib
            ),
            "baseline_growth_mib": _json_decimal(
                summary.memory_growth.baseline_growth_mib
            ),
            "first_batch_final_mib": _json_decimal(
                summary.memory_growth.first_batch_final_mib
            ),
            "last_batch_final_mib": _json_decimal(
                summary.memory_growth.last_batch_final_mib
            ),
            "final_rss_growth_mib": _json_decimal(
                summary.memory_growth.final_rss_growth_mib
            ),
            "experiment_residual_mib": _json_decimal(
                summary.memory_growth.experiment_residual_mib
            ),
        },
        "total_memory_sample_count": summary.total_memory_sample_count,
        "adjacent_sample_interval_count": summary.adjacent_sample_interval_count,
        "adjacent_sample_interval_statistics": (
            _serialize_statistics(summary.adjacent_sample_interval_statistics)
            if summary.adjacent_sample_interval_statistics is not None
            else None
        ),
    }


def _serialize_prediction_model(model: MemoryPredictionModel) -> dict[str, object]:
    return {
        "model_identifier": model.model_identifier,
        "description": model.description,
        "coefficient_mib_per_worker": _json_decimal(
            model.coefficient_mib_per_worker
        ),
        "coefficient_derivation_method": model.coefficient_derivation_method,
    }


def _serialize_prediction_observation(
    observation: MemoryPredictionObservation,
) -> dict[str, object]:
    return {
        "model_identifier": observation.model_identifier,
        "experiment_identifier": observation.experiment_identifier,
        "workload": observation.workload,
        "run_kind": observation.run_kind,
        "observation_level": observation.observation_level,
        "worker_count": observation.worker_count,
        "batch_number": observation.batch_number,
        "observed_incremental_rss_mib": _json_decimal(
            observation.observed_incremental_rss_mib
        ),
        "predicted_incremental_rss_mib": _json_decimal(
            observation.predicted_incremental_rss_mib
        ),
        "signed_prediction_error_mib": _json_decimal(
            observation.signed_prediction_error_mib
        ),
        "absolute_prediction_error_mib": _json_decimal(
            observation.absolute_prediction_error_mib
        ),
        "expected_denominator_percentage_error": _json_decimal(
            observation.expected_denominator_percentage_error
        ),
        "conventional_absolute_percentage_error": _json_decimal(
            observation.observed_denominator_absolute_percentage_error
        ),
        "measurement_values_are_rounded_report_values": (
            observation.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_prediction_error_statistics(
    statistics: PredictionErrorStatistics,
) -> dict[str, object]:
    return {
        "observation_count": statistics.observation_count,
        "expected_denominator_percentage_observation_count": (
            statistics.expected_denominator_percentage_observation_count
        ),
        "undefined_expected_denominator_percentage_count": (
            statistics.undefined_expected_denominator_percentage_count
        ),
        "conventional_mape_observation_count": (
            statistics.conventional_mape_observation_count
        ),
        "undefined_conventional_mape_count": (
            statistics.undefined_conventional_mape_count
        ),
        "mean_signed_error_mib": _json_decimal(
            statistics.mean_signed_error_mib
        ),
        "mean_absolute_error_mib": _json_decimal(
            statistics.mean_absolute_error_mib
        ),
        "root_mean_squared_error_mib": _json_decimal(
            statistics.root_mean_squared_error_mib
        ),
        "mean_expected_denominator_percentage_error": _json_decimal(
            statistics.mean_expected_denominator_percentage_error
        ),
        "conventional_mape": _json_decimal(statistics.conventional_mape),
        "minimum_signed_error_mib": _json_decimal(
            statistics.minimum_signed_error_mib
        ),
        "maximum_signed_error_mib": _json_decimal(
            statistics.maximum_signed_error_mib
        ),
        "maximum_absolute_error_mib": _json_decimal(
            statistics.maximum_absolute_error_mib
        ),
        "underprediction_count": statistics.underprediction_count,
        "overprediction_count": statistics.overprediction_count,
        "exact_prediction_count": statistics.exact_prediction_count,
    }


def _serialize_memory_prediction_analysis(
    analysis: ComparativeMemoryPredictionAnalysis,
) -> dict[str, object]:
    estimate = analysis.empirical_estimate
    return {
        "dataset_identifier": analysis.dataset_identifier,
        "calculation_precision": analysis.calculation_precision,
        "theoretical_model": _serialize_prediction_model(
            analysis.theoretical_model
        ),
        "empirical_model": _serialize_prediction_model(analysis.empirical_model),
        "planning_model": _serialize_prediction_model(analysis.planning_model),
        "empirical_estimate": {
            "coefficient_mib_per_worker": _json_decimal(
                estimate.coefficient_mib_per_worker
            ),
            "hashing_coefficient_mib_per_worker": _json_decimal(
                estimate.hashing_coefficient_mib_per_worker
            ),
            "verification_coefficient_mib_per_worker": _json_decimal(
                estimate.verification_coefficient_mib_per_worker
            ),
            "observation_count": estimate.observation_count,
            "hashing_observation_count": estimate.hashing_observation_count,
            "verification_observation_count": (
                estimate.verification_observation_count
            ),
            "minimum_ratio_mib_per_worker": _json_decimal(
                estimate.minimum_ratio_mib_per_worker
            ),
            "maximum_ratio_mib_per_worker": _json_decimal(
                estimate.maximum_ratio_mib_per_worker
            ),
            "median_ratio_mib_per_worker": _json_decimal(
                estimate.median_ratio_mib_per_worker
            ),
            "population_standard_deviation_mib_per_worker": _json_decimal(
                estimate.population_standard_deviation_mib_per_worker
            ),
            "coefficient_derivation_method": (
                estimate.coefficient_derivation_method
            ),
            "experiment_ratios": [
                {
                    "experiment_identifier": item.experiment_identifier,
                    "workload": item.workload,
                    "run_kind": item.run_kind,
                    "worker_count": item.worker_count,
                    "observed_mean_incremental_rss_mib": _json_decimal(
                        item.observed_mean_incremental_rss_mib
                    ),
                    "observed_memory_per_worker_mib": _json_decimal(
                        item.observed_memory_per_worker_mib
                    ),
                    "measurement_values_are_rounded_report_values": (
                        item.numeric_measurements_are_rounded_report_values
                    ),
                }
                for item in estimate.experiment_ratios
            ],
        },
        "planning_allowance_mib": _json_decimal(
            analysis.planning_allowance_mib
        ),
        "planning_allowance_percentage": _json_decimal(
            analysis.planning_allowance_percentage
        ),
        "evaluations": [
            {
                "evaluation_group": evaluation.evaluation_group,
                "model": _serialize_prediction_model(evaluation.model),
                "evaluation_design": evaluation.evaluation_design,
                "error_statistics": _serialize_prediction_error_statistics(
                    evaluation.error_statistics
                ),
                "observations": [
                    _serialize_prediction_observation(observation)
                    for observation in evaluation.observations
                ],
            }
            for evaluation in analysis.evaluations
        ],
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_regression_observation(
    observation: RegressionObservation,
) -> dict[str, object]:
    return {
        "experiment_identifier": observation.experiment_identifier,
        "workload": observation.workload,
        "worker_count": observation.worker_count,
        "observed_mean_incremental_rss_mib": _json_decimal(
            observation.observed_mean_incremental_rss_mib
        ),
        "measurement_values_are_rounded_report_values": (
            observation.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_regression_result(
    result: LinearRegressionResult,
) -> dict[str, object]:
    return {
        "regression_method": result.regression_method,
        "observation_count": result.observation_count,
        "slope_mib_per_worker": _json_decimal(result.slope_mib_per_worker),
        "intercept_mib": _json_decimal(result.intercept_mib),
        "sum_squared_errors_mib_squared": _json_decimal(
            result.sum_squared_errors_mib_squared
        ),
        "r_squared": _json_decimal(result.r_squared),
        "r_squared_status": result.r_squared_status,
        "mean_absolute_error_mib": _json_decimal(
            result.mean_absolute_error_mib
        ),
        "root_mean_squared_error_mib": _json_decimal(
            result.root_mean_squared_error_mib
        ),
        "maximum_absolute_residual_mib": _json_decimal(
            result.maximum_absolute_residual_mib
        ),
        "fitting_methodology": result.fitting_methodology,
        "measurement_values_are_rounded_report_values": (
            result.numeric_measurements_are_rounded_report_values
        ),
        "predictions": [
            {
                "experiment_identifier": item.experiment_identifier,
                "workload": item.workload,
                "worker_count": item.worker_count,
                "observed_mean_incremental_rss_mib": _json_decimal(
                    item.observed_mean_incremental_rss_mib
                ),
                "predicted_incremental_rss_mib": _json_decimal(
                    item.predicted_incremental_rss_mib
                ),
                "residual_mib": _json_decimal(item.residual_mib),
                "measurement_values_are_rounded_report_values": (
                    item.numeric_measurements_are_rounded_report_values
                ),
            }
            for item in result.predictions
        ],
    }


def _serialize_memory_scaling_point(
    point: MemoryScalingPoint,
) -> dict[str, object]:
    return {
        "experiment_identifier": point.experiment_identifier,
        "worker_count": point.worker_count,
        "observed_mean_incremental_rss_mib": _json_decimal(
            point.observed_mean_incremental_rss_mib
        ),
        "observed_scaling_relative_to_one_worker": _json_decimal(
            point.observed_scaling_relative_to_one_worker
        ),
        "theoretical_scaling_relative_to_one_worker": _json_decimal(
            point.theoretical_scaling_relative_to_one_worker
        ),
        "observed_memory_per_worker_mib": _json_decimal(
            point.observed_memory_per_worker_mib
        ),
        "previous_worker_count": point.previous_worker_count,
        "marginal_memory_increase_mib": _json_decimal(
            point.marginal_memory_increase_mib
        ),
        "marginal_memory_increase_per_additional_worker_mib": _json_decimal(
            point.marginal_memory_increase_per_additional_worker_mib
        ),
        "measurement_values_are_rounded_report_values": (
            point.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_memory_model_comparison(
    comparison: MemoryModelComparison,
) -> dict[str, object]:
    return {
        "model_identifier": comparison.model_identifier,
        "model_label": comparison.model_label,
        "observation_count": comparison.observation_count,
        "slope_mib_per_worker": _json_decimal(
            comparison.slope_mib_per_worker
        ),
        "intercept_mib": _json_decimal(comparison.intercept_mib),
        "sum_squared_errors_mib_squared": _json_decimal(
            comparison.sum_squared_errors_mib_squared
        ),
        "mean_absolute_error_mib": _json_decimal(
            comparison.mean_absolute_error_mib
        ),
        "root_mean_squared_error_mib": _json_decimal(
            comparison.root_mean_squared_error_mib
        ),
        "maximum_absolute_residual_mib": _json_decimal(
            comparison.maximum_absolute_residual_mib
        ),
        "evaluation_design": comparison.evaluation_design,
        "fitting_methodology": comparison.fitting_methodology,
        "measurement_values_are_rounded_report_values": (
            comparison.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_memory_scaling_cohort(
    cohort: MemoryScalingAnalysis,
) -> dict[str, object]:
    return {
        "cohort": cohort.cohort,
        "observations": [
            _serialize_regression_observation(observation)
            for observation in cohort.observations
        ],
        "ordinary_least_squares": _serialize_regression_result(
            cohort.ordinary_least_squares
        ),
        "through_origin": _serialize_regression_result(cohort.through_origin),
        "model_comparisons": [
            _serialize_memory_model_comparison(comparison)
            for comparison in cohort.model_comparisons
        ],
        "scaling_points": [
            _serialize_memory_scaling_point(point)
            for point in cohort.scaling_points
        ],
    }


def _serialize_memory_scaling_analysis(
    analysis: ComparativeMemoryScalingAnalysis,
) -> dict[str, object]:
    return {
        "dataset_identifier": analysis.dataset_identifier,
        "calculation_precision": analysis.calculation_precision,
        "hashing": _serialize_memory_scaling_cohort(analysis.hashing),
        "verification": _serialize_memory_scaling_cohort(analysis.verification),
        "combined": _serialize_memory_scaling_cohort(analysis.combined),
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_metric_comparison(
    metric: MetricComparison,
) -> dict[str, object]:
    return {
        "metric_name": metric.metric_name,
        "unit": metric.unit,
        "hashing_value": _json_decimal(metric.hashing_value),
        "verification_value": _json_decimal(metric.verification_value),
        "signed_difference_verification_minus_hashing": _json_decimal(
            metric.signed_difference
        ),
        "absolute_difference": _json_decimal(metric.absolute_difference),
        "relative_difference_percentage": _json_decimal(
            metric.relative_difference_percentage
        ),
        "verification_to_hashing_ratio": _json_decimal(
            metric.verification_to_hashing_ratio
        ),
        "hashing_observation_count": metric.hashing_observation_count,
        "verification_observation_count": metric.verification_observation_count,
        "measurement_values_are_rounded_report_values": (
            metric.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_workload_comparison(
    comparison: WorkloadComparison,
) -> dict[str, object]:
    return {
        "run_kind": comparison.run_kind,
        "worker_count": comparison.worker_count,
        "batch_count": comparison.batch_count,
        "hashing_experiment_identifier": (
            comparison.hashing_experiment_identifier
        ),
        "verification_experiment_identifier": (
            comparison.verification_experiment_identifier
        ),
        "hashing_source_filename": comparison.hashing_source_filename,
        "verification_source_filename": comparison.verification_source_filename,
        "hashing_observation_count": comparison.hashing_observation_count,
        "verification_observation_count": (
            comparison.verification_observation_count
        ),
        "hashing_memory_sample_count": comparison.hashing_memory_sample_count,
        "verification_memory_sample_count": (
            comparison.verification_memory_sample_count
        ),
        "measurement_values_are_rounded_report_values": (
            comparison.numeric_measurements_are_rounded_report_values
        ),
        "metrics": [
            _serialize_metric_comparison(metric)
            for metric in comparison.metrics
        ],
    }


def _serialize_workload_comparisons(
    analysis: ComparativeWorkloadAnalysis,
) -> dict[str, object]:
    return {
        "dataset_identifier": analysis.dataset_identifier,
        "calculation_precision": analysis.calculation_precision,
        "concurrent_comparisons": [
            _serialize_workload_comparison(comparison)
            for comparison in analysis.concurrent_comparisons
        ],
        "sustained_comparison": _serialize_workload_comparison(
            analysis.sustained_comparison
        ),
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_resource_efficiency(
    result: ResourceEfficiencyAnalysis,
) -> dict[str, object]:
    return {
        "experiment_identifier": result.experiment_identifier,
        "workload": result.workload,
        "worker_count": result.worker_count,
        "aggregate_active_throughput_ops_per_second": _json_decimal(
            result.aggregate_active_throughput_ops_per_second
        ),
        "mean_incremental_rss_mib": _json_decimal(
            result.mean_incremental_rss_mib
        ),
        "incremental_rss_gib": _json_decimal(result.incremental_rss_gib),
        "operations_per_second_per_mib": _json_decimal(
            result.operations_per_second_per_mib
        ),
        "operations_per_second_per_gib": _json_decimal(
            result.operations_per_second_per_gib
        ),
        "relative_efficiency_to_one_worker": _json_decimal(
            result.relative_efficiency_to_one_worker
        ),
        "efficiency_change_from_one_worker_percentage": _json_decimal(
            result.efficiency_change_from_one_worker_percentage
        ),
        "measurement_values_are_rounded_report_values": (
            result.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(result.interpretation_limitations),
    }


def _serialize_computational_point(
    point: ComputationalScalingPoint,
) -> dict[str, object]:
    return {
        "experiment_identifier": point.experiment_identifier,
        "workload": point.workload,
        "worker_count": point.worker_count,
        "aggregate_active_throughput_ops_per_second": _json_decimal(
            point.aggregate_active_throughput_ops_per_second
        ),
        "mean_batch_duration_ms": _json_decimal(point.mean_batch_duration_ms),
        "p95_batch_duration_ms": _json_decimal(point.p95_batch_duration_ms),
        "p99_batch_duration_ms": _json_decimal(point.p99_batch_duration_ms),
        "mean_incremental_rss_mib": _json_decimal(
            point.mean_incremental_rss_mib
        ),
        "speedup": _json_decimal(point.speedup),
        "scaling_efficiency_percentage": _json_decimal(
            point.scaling_efficiency_percentage
        ),
        "ideal_linear_throughput_ops_per_second": _json_decimal(
            point.ideal_linear_throughput_ops_per_second
        ),
        "signed_throughput_difference_ops_per_second": _json_decimal(
            point.signed_throughput_difference_ops_per_second
        ),
        "relative_throughput_difference_percentage": _json_decimal(
            point.relative_throughput_difference_percentage
        ),
        "mean_duration_ratio_to_one_worker": _json_decimal(
            point.mean_duration_ratio_to_one_worker
        ),
        "mean_duration_inflation_percentage": _json_decimal(
            point.mean_duration_inflation_percentage
        ),
        "p95_duration_ratio_to_one_worker": _json_decimal(
            point.p95_duration_ratio_to_one_worker
        ),
        "p95_duration_inflation_percentage": _json_decimal(
            point.p95_duration_inflation_percentage
        ),
        "p99_duration_ratio_to_one_worker": _json_decimal(
            point.p99_duration_ratio_to_one_worker
        ),
        "p99_duration_inflation_percentage": _json_decimal(
            point.p99_duration_inflation_percentage
        ),
        "resource_efficiency": _serialize_resource_efficiency(
            point.resource_efficiency
        ),
        "measurement_values_are_rounded_report_values": (
            point.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(point.interpretation_limitations),
    }


def _serialize_marginal_analysis(
    analysis: MarginalThroughputAnalysis,
) -> dict[str, object]:
    return {
        "workload": analysis.workload,
        "previous_experiment_identifier": (
            analysis.previous_experiment_identifier
        ),
        "experiment_identifier": analysis.experiment_identifier,
        "previous_worker_count": analysis.previous_worker_count,
        "worker_count": analysis.worker_count,
        "additional_workers": analysis.additional_workers,
        "previous_aggregate_active_throughput_ops_per_second": _json_decimal(
            analysis.previous_aggregate_active_throughput_ops_per_second
        ),
        "aggregate_active_throughput_ops_per_second": _json_decimal(
            analysis.aggregate_active_throughput_ops_per_second
        ),
        "additional_throughput_ops_per_second": _json_decimal(
            analysis.additional_throughput_ops_per_second
        ),
        "relative_throughput_improvement_percentage": _json_decimal(
            analysis.relative_throughput_improvement_percentage
        ),
        "additional_throughput_per_added_worker_ops_per_second": _json_decimal(
            analysis.additional_throughput_per_added_worker_ops_per_second
        ),
        "previous_mean_incremental_rss_mib": _json_decimal(
            analysis.previous_mean_incremental_rss_mib
        ),
        "mean_incremental_rss_mib": _json_decimal(
            analysis.mean_incremental_rss_mib
        ),
        "additional_memory_mib": _json_decimal(analysis.additional_memory_mib),
        "additional_throughput_per_additional_gib_ops_per_second": (
            _json_decimal(
                analysis.additional_throughput_per_additional_gib_ops_per_second
            )
        ),
        "marginal_memory_status": analysis.marginal_memory_status,
        "marginal_memory_efficiency_limitation": (
            analysis.marginal_memory_efficiency_limitation
        ),
        "previous_mean_batch_duration_ms": _json_decimal(
            analysis.previous_mean_batch_duration_ms
        ),
        "mean_batch_duration_ms": _json_decimal(
            analysis.mean_batch_duration_ms
        ),
        "relative_mean_batch_duration_change_percentage": _json_decimal(
            analysis.relative_mean_batch_duration_change_percentage
        ),
        "measurement_values_are_rounded_report_values": (
            analysis.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(analysis.interpretation_limitations),
    }


def _serialize_computational_workload(
    analysis: WorkloadComputationalScaling,
) -> dict[str, object]:
    largest = analysis.largest_marginal_throughput_gain
    return {
        "workload": analysis.workload,
        "points": [
            _serialize_computational_point(point)
            for point in analysis.points
        ],
        "marginal_analyses": [
            _serialize_marginal_analysis(item)
            for item in analysis.marginal_analyses
        ],
        "highest_throughput": {
            "experiment_identifier": (
                analysis.highest_throughput_experiment_identifier
            ),
            "worker_count": analysis.highest_throughput_worker_count,
            "ops_per_second": _json_decimal(
                analysis.highest_throughput_ops_per_second
            ),
        },
        "highest_memory_efficiency": {
            "experiment_identifier": (
                analysis.highest_memory_efficiency_experiment_identifier
            ),
            "worker_count": analysis.highest_memory_efficiency_worker_count,
            "ops_per_second_per_gib": _json_decimal(
                analysis.highest_memory_efficiency_ops_per_second_per_gib
            ),
        },
        "largest_marginal_throughput_gain": (
            _serialize_marginal_analysis(largest)
            if largest is not None
            else None
        ),
        "marginal_percentage_gains_decline_monotonically": (
            analysis.marginal_percentage_gains_decline_monotonically
        ),
        "marginal_absolute_gains_decline_monotonically": (
            analysis.marginal_absolute_gains_decline_monotonically
        ),
        "scaling_efficiency_declines_monotonically": (
            analysis.scaling_efficiency_declines_monotonically
        ),
        "mean_batch_duration_increases_monotonically": (
            analysis.mean_batch_duration_increases_monotonically
        ),
        "has_apparent_superlinear_speedup": (
            analysis.has_apparent_superlinear_speedup
        ),
        "measurement_values_are_rounded_report_values": (
            analysis.numeric_measurements_are_rounded_report_values
        ),
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_computational_scaling(
    analysis: ComparativeComputationalScalingAnalysis,
) -> dict[str, object]:
    return {
        "dataset_identifier": analysis.dataset_identifier,
        "calculation_precision": analysis.calculation_precision,
        "hashing": _serialize_computational_workload(analysis.hashing),
        "verification": _serialize_computational_workload(analysis.verification),
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_trend_observation(
    observation: MemoryTrendObservation,
) -> dict[str, object]:
    return {
        "experiment_identifier": observation.experiment_identifier,
        "workload": observation.workload,
        "worker_count": observation.worker_count,
        "batch_number": observation.batch_number,
        "measurement_name": observation.measurement_name,
        "unit": observation.unit,
        "value": _json_decimal(observation.value),
        "measurement_values_are_rounded_report_values": (
            observation.numeric_measurements_are_rounded_report_values
        ),
    }


def _serialize_memory_drift_statistics(
    statistics: MemoryDriftStatistics,
) -> dict[str, object]:
    return {
        "experiment_identifier": statistics.experiment_identifier,
        "workload": statistics.workload,
        "worker_count": statistics.worker_count,
        "measurement_name": statistics.measurement_name,
        "unit": statistics.unit,
        "observation_count": statistics.observation_count,
        "first_batch_number": statistics.first_batch_number,
        "last_batch_number": statistics.last_batch_number,
        "first_value": _json_decimal(statistics.first_value),
        "last_value": _json_decimal(statistics.last_value),
        "signed_net_change": _json_decimal(statistics.signed_net_change),
        "relative_net_change_percentage": _json_decimal(
            statistics.relative_net_change_percentage
        ),
        "minimum": _json_decimal(statistics.minimum),
        "maximum": _json_decimal(statistics.maximum),
        "value_range": _json_decimal(statistics.value_range),
        "mean": _json_decimal(statistics.mean),
        "median": _json_decimal(statistics.median),
        "population_standard_deviation": _json_decimal(
            statistics.population_standard_deviation
        ),
        "regression_slope_per_batch": _json_decimal(
            statistics.regression_slope_per_batch
        ),
        "regression_intercept": _json_decimal(statistics.regression_intercept),
        "sum_squared_errors": _json_decimal(statistics.sum_squared_errors),
        "root_mean_squared_error": _json_decimal(
            statistics.root_mean_squared_error
        ),
        "r_squared": _json_decimal(statistics.r_squared),
        "r_squared_status": statistics.r_squared_status,
        "regression_methodology": statistics.regression_methodology,
        "measurement_values_are_rounded_report_values": (
            statistics.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(
            statistics.interpretation_limitations
        ),
        "observations": [
            _serialize_trend_observation(observation)
            for observation in statistics.observations
        ],
    }


def _serialize_rolling_statistics(
    statistics: RollingMemoryStatistics,
) -> dict[str, object]:
    return {
        "experiment_identifier": statistics.experiment_identifier,
        "workload": statistics.workload,
        "measurement_name": statistics.measurement_name,
        "unit": statistics.unit,
        "observation_count": statistics.observation_count,
        "window_size": statistics.window_size,
        "availability_status": statistics.availability_status,
        "explanation": statistics.explanation,
        "windows": [
            {
                "start_batch_number": window.start_batch_number,
                "end_batch_number": window.end_batch_number,
                "mean": _json_decimal(window.mean),
            }
            for window in statistics.windows
        ],
    }


def _serialize_memory_window_comparison(
    comparison: MemoryWindowComparison,
) -> dict[str, object]:
    return {
        "experiment_identifier": comparison.experiment_identifier,
        "workload": comparison.workload,
        "measurement_name": comparison.measurement_name,
        "unit": comparison.unit,
        "window_size": comparison.window_size,
        "first_window_mean": _json_decimal(comparison.first_window_mean),
        "last_window_mean": _json_decimal(comparison.last_window_mean),
        "signed_difference": _json_decimal(comparison.signed_difference),
        "relative_difference_percentage": _json_decimal(
            comparison.relative_difference_percentage
        ),
        "availability_status": comparison.availability_status,
        "explanation": comparison.explanation,
    }


def _serialize_recovery_analysis(
    recovery: MemoryRecoveryAnalysis,
) -> dict[str, object]:
    return {
        "experiment_identifier": recovery.experiment_identifier,
        "workload": recovery.workload,
        "worker_count": recovery.worker_count,
        "observation_count": recovery.observation_count,
        "batch_numbers": list(recovery.batch_numbers),
        "observed_rss_reductions_mib": [
            _json_decimal(value)
            for value in recovery.observed_rss_reductions_mib
        ],
        "recovery_percentages": [
            _json_decimal(value) for value in recovery.recovery_percentages
        ],
        "minimum_recovery_percentage": _json_decimal(
            recovery.minimum_recovery_percentage
        ),
        "maximum_recovery_percentage": _json_decimal(
            recovery.maximum_recovery_percentage
        ),
        "mean_recovery_percentage": _json_decimal(
            recovery.mean_recovery_percentage
        ),
        "above_100_batch_numbers": list(recovery.above_100_batch_numbers),
        "undefined_batch_numbers": list(recovery.undefined_batch_numbers),
        "measurement_values_are_rounded_report_values": (
            recovery.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(
            recovery.interpretation_limitations
        ),
    }


def _serialize_adjacent_memory_changes(
    analysis: AdjacentMemoryChangeAnalysis,
) -> dict[str, object]:
    def serialize_change(
        change: AdjacentBatchChange | None,
    ) -> dict[str, object] | None:
        if change is None:
            return None
        return {
            "start_batch_number": change.start_batch_number,
            "end_batch_number": change.end_batch_number,
            "signed_change": _json_decimal(change.signed_change),
        }

    return {
        "experiment_identifier": analysis.experiment_identifier,
        "workload": analysis.workload,
        "measurement_name": analysis.measurement_name,
        "unit": analysis.unit,
        "observation_count": analysis.observation_count,
        "changes": [
            {
                "start_batch_number": change.start_batch_number,
                "end_batch_number": change.end_batch_number,
                "signed_change": _json_decimal(change.signed_change),
            }
            for change in analysis.changes
        ],
        "largest_increase": serialize_change(analysis.largest_increase),
        "largest_decrease": serialize_change(analysis.largest_decrease),
    }


def _serialize_anomaly_observation(
    observation: AnomalyObservation,
) -> dict[str, object]:
    return {
        "observation_index": observation.observation_index,
        "observed_value": _json_decimal(observation.observed_value),
        "modified_z_score": _json_decimal(observation.modified_z_score),
        "classification": observation.classification,
        "reason": observation.reason,
        "experiment_identifier": observation.experiment_identifier,
        "workload": observation.workload,
        "measurement_name": observation.measurement_name,
        "unit": observation.unit,
        "batch_number": observation.batch_number,
    }


def _serialize_anomaly_result(
    result: AnomalyDetectionResult,
    *,
    include_details: bool,
) -> dict[str, object]:
    details: dict[str, object] = {
        "included": include_details,
        "omission_reason": None if include_details else "omitted by request",
        "observations": (
            [
                _serialize_anomaly_observation(item)
                for item in result.observations
            ]
            if include_details
            else None
        ),
        "flagged_observations": (
            [
                _serialize_anomaly_observation(item)
                for item in result.flagged_observations
            ]
            if include_details
            else None
        ),
        "zero_mad_deviations": (
            [
                _serialize_anomaly_observation(item)
                for item in result.deviation_observations
            ]
            if include_details
            else None
        ),
    }
    return {
        "method": result.method,
        "threshold": _json_decimal(result.threshold),
        "observation_count": result.observation_count,
        "median": _json_decimal(result.median),
        "median_absolute_deviation": _json_decimal(
            result.median_absolute_deviation
        ),
        "scoring_status": result.scoring_status,
        "flagged_observation_count": result.flagged_observation_count,
        "zero_mad_deviation_count": len(result.deviation_observations),
        "experiment_identifier": result.experiment_identifier,
        "workload": result.workload,
        "measurement_name": result.measurement_name,
        "unit": result.unit,
        "measurement_values_are_rounded_report_values": (
            result.numeric_measurements_are_rounded_report_values
        ),
        "interpretation_limitations": list(result.interpretation_limitations),
        "details": details,
    }


def _serialize_sustained_workload(
    analysis: SustainedWorkloadAnalysis,
) -> dict[str, object]:
    return {
        "experiment_identifier": analysis.experiment_identifier,
        "workload": analysis.workload,
        "worker_count": analysis.worker_count,
        "batch_count": analysis.batch_count,
        "reported_experiment_summary": _serialize_experiment_summary(
            analysis.reported_experiment_summary
        ),
        "measurement_values_are_rounded_report_values": (
            analysis.numeric_measurements_are_rounded_report_values
        ),
        "observations": [
            _serialize_trend_observation(observation)
            for observation in analysis.observations
        ],
        "memory_drift_statistics": [
            _serialize_memory_drift_statistics(statistic)
            for statistic in analysis.memory_drift_statistics
        ],
        "rolling_statistics": [
            _serialize_rolling_statistics(statistic)
            for statistic in analysis.rolling_statistics
        ],
        "early_late_comparisons": [
            _serialize_memory_window_comparison(comparison)
            for comparison in analysis.early_late_comparisons
        ],
        "recovery_analysis": _serialize_recovery_analysis(
            analysis.recovery_analysis
        ),
        "anomaly_screening_result_keys": [
            {
                "measurement_name": result.measurement_name,
                "unit": result.unit,
                "scoring_status": result.scoring_status,
                "flagged_observation_count": (
                    result.flagged_observation_count
                ),
                "zero_mad_deviation_count": len(
                    result.deviation_observations
                ),
            }
            for result in analysis.anomaly_results
        ],
        "adjacent_change_analyses": [
            _serialize_adjacent_memory_changes(item)
            for item in analysis.adjacent_change_analyses
        ],
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_sustained_analysis(
    analysis: ComparativeSustainedMemoryAnalysis,
) -> dict[str, object]:
    return {
        "dataset_identifier": analysis.dataset_identifier,
        "rolling_window_size": analysis.rolling_window_size,
        "anomaly_threshold": _json_decimal(analysis.anomaly_threshold),
        "calculation_precision": analysis.calculation_precision,
        "hashing": _serialize_sustained_workload(analysis.hashing),
        "verification": _serialize_sustained_workload(analysis.verification),
        "methodological_notes": list(analysis.methodological_notes),
    }


def _serialize_experiment_configuration(
    experiment: ValidatedExperiment,
) -> dict[str, object]:
    config = experiment.record.config
    parameters = config.argon2_parameters
    return {
        "experiment_identifier": experiment.experiment_identifier,
        "workload": _normalize_workload(config.workload),
        "run_kind": config.run_kind,
        "worker_count": config.worker_count,
        "configured_batch_count": config.configured_batch_count,
        "argon2_parameters": {
            "algorithm_type": parameters.algorithm_type,
            "time_cost": parameters.time_cost,
            "memory_cost_kib": parameters.memory_cost_kib,
            "parallelism": parameters.parallelism,
            "hash_length_bytes": parameters.hash_length,
            "salt_length_bytes": parameters.salt_length,
        },
        "expected_memory_per_worker_mib": _json_decimal(
            config.expected_memory_per_worker_mib
        ),
        "estimated_memory_per_worker_mib": _json_decimal(
            config.estimated_memory_per_worker_mib
        ),
        "minimum_available_memory_reserve_mib": _json_decimal(
            config.minimum_available_memory_reserve_mib
        ),
        "requested_sampling_interval_seconds": _json_decimal(
            config.requested_sampling_interval_seconds
        ),
        "configured_recovery_interval_seconds": _json_decimal(
            config.configured_recovery_interval_seconds
        ),
        "recovery_interval_note": config.recovery_interval_note,
        "reported_cli_mode": config.reported_cli_mode,
    }


def _serialize_environment(experiment: ValidatedExperiment) -> dict[str, object]:
    environment = experiment.record.environment
    return {
        "experiment_identifier": experiment.experiment_identifier,
        "python_version": environment.python_version,
        "operating_system": environment.operating_system,
        "machine_architecture": environment.machine_architecture,
        "logical_cpu_count": environment.logical_cpu_count,
        "available_cpu_count": environment.available_cpu_count,
        "total_host_memory_mib": _json_decimal(
            environment.total_host_memory_mib
        ),
        "available_host_memory_before_execution_mib": _json_decimal(
            environment.available_host_memory_before_execution_mib
        ),
        "package_versions": [
            {"package": name, "version": version}
            for name, version in environment.package_versions
        ],
        "experiment_start_utc": _json_datetime(
            environment.experiment_start_utc
        ),
        "experiment_completion_utc": _json_datetime(
            environment.experiment_completion_utc
        ),
    }


def _serialize_experiment_provenance(
    experiment: ValidatedExperiment,
) -> dict[str, object]:
    provenance = experiment.record.provenance
    return {
        "experiment_identifier": experiment.experiment_identifier,
        "source_filename": provenance.source_filename,
        "legacy_format_identifier": provenance.legacy_format_identifier,
        "measurement_values_are_rounded_report_values": (
            provenance.numeric_measurements_are_rounded_report_values
        ),
        "experiment_classification_origin": (
            provenance.experiment_classification_origin
        ),
        "assigned_experiment_identifier": experiment.experiment_identifier,
        "source_embedded_experiment_identifier": (
            provenance.experiment_identifier
        ),
        "experiment_identifier_origin": (
            provenance.experiment_identifier_origin
        ),
        "source_path_representation": "source filename only; portable and "
        "independent of the local checkout path",
    }


def _serialize_dataset_inventory(
    dataset: ValidatedExperimentDataset,
) -> dict[str, object]:
    return {
        "dataset_identifier": dataset.dataset_identifier,
        "experiment_count": dataset.experiment_count,
        "concurrent_experiment_count": len(dataset.concurrent_experiments),
        "sustained_experiment_count": len(dataset.sustained_experiments),
        "completed_batch_count": dataset.total_batch_count,
        "completed_operation_count": dataset.total_completed_operations,
        "hashing_operation_count": dataset.total_hashing_operations,
        "verification_operation_count": dataset.total_verification_operations,
        "memory_sample_count": dataset.total_memory_samples,
        "experiments": [
            {
                "experiment_identifier": experiment.experiment_identifier,
                "workload": _normalize_workload(
                    experiment.record.config.workload
                ),
                "run_kind": experiment.record.config.run_kind,
                "worker_count": experiment.record.config.worker_count,
                "configured_batch_count": (
                    experiment.record.config.configured_batch_count
                ),
                "completed_batch_count": (
                    experiment.record.summary.completed_batch_count
                ),
                "completed_operation_count": (
                    experiment.record.summary.completed_operation_count
                ),
                "memory_sample_count": (
                    experiment.record.summary.total_memory_sample_count
                ),
                "source_filename": (
                    experiment.record.provenance.source_filename
                ),
            }
            for experiment in dataset.experiments
        ],
        "validation_warnings": [
            {
                "code": warning.code,
                "message": warning.message,
                "origin": warning.origin,
                "field": warning.field,
                "experiment_identifiers": list(
                    warning.experiment_identifiers
                ),
            }
            for warning in dataset.warnings
        ],
        "evidence_notes": [
            {"origin": note.origin, "message": note.message}
            for note in dataset.evidence_notes
        ],
    }


def _comparative_engineering_observations(
    analysis: ComparativePasswordMemoryAnalysis,
) -> list[str]:
    scaling = analysis.memory_scaling_analysis
    prediction = analysis.memory_prediction_analysis
    sustained = analysis.sustained_memory_analysis
    hashing_incremental = next(
        item
        for item in sustained.hashing.memory_drift_statistics
        if item.measurement_name == "Incremental RSS"
    )
    verification_incremental = next(
        item
        for item in sustained.verification.memory_drift_statistics
        if item.measurement_name == "Incremental RSS"
    )
    return [
        (
            "The combined concurrent OLS is an in-sample descriptive fit "
            f"(slope={_json_decimal(scaling.combined.ordinary_least_squares.slope_mib_per_worker)} "
            f"MiB/worker; intercept={_json_decimal(scaling.combined.ordinary_least_squares.intercept_mib)} "
            "MiB); it does not establish universal linear scaling."
        ),
        (
            "The equally weighted empirical mean-of-ratios coefficient is "
            f"{_json_decimal(prediction.empirical_estimate.coefficient_mib_per_worker)} "
            "MiB/worker; the planning coefficient remains a preliminary "
            "assumption."
        ),
        (
            "Displayed incremental RSS changed from first to last sustained "
            f"batch by {_json_decimal(hashing_incremental.signed_net_change)} "
            f"MiB for {sustained.hashing.experiment_identifier} and "
            f"{_json_decimal(verification_incremental.signed_net_change)} "
            f"MiB for {sustained.verification.experiment_identifier}; "
            "no cause is established."
        ),
        (
            "Apparent superlinear speedup: "
            f"hashing={analysis.computational_scaling_analysis.hashing.has_apparent_superlinear_speedup}; "
            "verification="
            f"{analysis.computational_scaling_analysis.verification.has_apparent_superlinear_speedup}. "
            "These observations are descriptive and do not establish an "
            "optimal concurrency limit."
        ),
        (
            "These experiments establish neither production safety nor "
            "absence of memory leaks."
        ),
    ]


def comparative_analysis_to_dict(
    analysis: ComparativePasswordMemoryAnalysis,
    *,
    include_anomaly_details: bool = True,
) -> dict[str, object]:
    """Serialize a consolidated analysis using the versioned 1.0.0 contract.

    The stable top-level fields cover inventory, configuration, environment,
    provenance, each analysis family, anomaly screening, limitations, and
    engineering observations. Decimal measurements are exact strings; counts
    and booleans retain their JSON types; undefined values are null. Timestamps
    use UTC ISO-8601 strings ending in ``Z``. Source paths are represented by
    portable report filenames, never local absolute paths. Literal status and
    method values are emitted as their stable string values.
    """

    if not isinstance(analysis, ComparativePasswordMemoryAnalysis):
        raise TypeError("analysis must be a ComparativePasswordMemoryAnalysis")
    if type(include_anomaly_details) is not bool:
        raise TypeError("include_anomaly_details must be a boolean")

    dataset = analysis.dataset
    records = tuple(item.record for item in dataset.experiments)
    available_memory_values = tuple(
        record.environment.available_host_memory_before_execution_mib
        for record in records
        if record.environment.available_host_memory_before_execution_mib
        is not None
    )
    available_memory_range = {
        "minimum_mib": _json_decimal(
            min(available_memory_values) if available_memory_values else None
        ),
        "maximum_mib": _json_decimal(
            max(available_memory_values) if available_memory_values else None
        ),
        "available_observation_count": len(available_memory_values),
        "unavailable_observation_count": (
            len(records) - len(available_memory_values)
        ),
    }
    return {
        "schema_version": COMPARATIVE_REPORT_SCHEMA_VERSION,
        "report_type": COMPARATIVE_REPORT_TYPE,
        "dataset_inventory": _serialize_dataset_inventory(dataset),
        "experimental_configuration": {
            "by_experiment": [
                _serialize_experiment_configuration(experiment)
                for experiment in dataset.experiments
            ],
            "theoretical_memory_coefficient_mib_per_worker": _json_decimal(
                analysis.memory_prediction_analysis
                .theoretical_model.coefficient_mib_per_worker
            ),
            "preliminary_planning_coefficient_mib_per_worker": _json_decimal(
                analysis.memory_prediction_analysis
                .planning_model.coefficient_mib_per_worker
            ),
            "planning_coefficient_derivation_method": (
                analysis.memory_prediction_analysis
                .planning_model.coefficient_derivation_method
            ),
        },
        "environment_metadata": {
            "by_experiment": [
                _serialize_environment(experiment)
                for experiment in dataset.experiments
            ],
            "available_host_memory_before_execution_range": (
                available_memory_range
            ),
        },
        "analysis_configuration": {
            "planning_memory_per_worker_mib": _json_decimal(
                analysis.analysis_configuration
                .planning_memory_per_worker_mib
            ),
            "planning_coefficient_derivation_method": (
                analysis.analysis_configuration
                .planning_coefficient_derivation_method
            ),
            "rolling_window_size": (
                analysis.analysis_configuration.rolling_window_size
            ),
            "anomaly_threshold": _json_decimal(
                analysis.analysis_configuration.anomaly_threshold
            ),
            "calculation_precision": (
                analysis.analysis_configuration.calculation_precision
            ),
            "rounding_mode": analysis.analysis_configuration.rounding_mode,
        },
        "experiment_provenance": [
            _serialize_experiment_provenance(experiment)
            for experiment in dataset.experiments
        ],
        "memory_prediction_analysis": _serialize_memory_prediction_analysis(
            analysis.memory_prediction_analysis
        ),
        "regression_and_memory_scaling": _serialize_memory_scaling_analysis(
            analysis.memory_scaling_analysis
        ),
        "workload_comparisons": _serialize_workload_comparisons(
            analysis.workload_comparison_analysis
        ),
        "computational_scaling": _serialize_computational_scaling(
            analysis.computational_scaling_analysis
        ),
        "sustained_memory_analysis": _serialize_sustained_analysis(
            analysis.sustained_memory_analysis
        ),
        "anomaly_screening": [
            _serialize_anomaly_result(
                result,
                include_details=include_anomaly_details,
            )
            for result in analysis.anomaly_screening
        ],
        "evidence_limitations": list(analysis.evidence_limitations),
        "engineering_observations": _comparative_engineering_observations(
            analysis
        ),
    }


def format_comparative_json(
    analysis: ComparativePasswordMemoryAnalysis,
    *,
    include_anomaly_details: bool = True,
    indent: int | None = 2,
) -> str:
    """Return deterministic JSON text without reading or writing files."""

    if indent is not None and (type(indent) is not int or indent < 0):
        raise ValueError("indent must be None or a nonnegative integer")
    payload = comparative_analysis_to_dict(
        analysis,
        include_anomaly_details=include_anomaly_details,
    )
    return json.dumps(
        payload,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        indent=indent,
    )


def _positive_decimal_argument(value: str) -> Decimal:
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise argparse.ArgumentTypeError(
            "must be a finite positive decimal"
        ) from error
    if not parsed.is_finite() or parsed <= 0:
        raise argparse.ArgumentTypeError(
            "must be a finite positive decimal"
        )
    return parsed


def _positive_integer_argument(value: str) -> int:
    try:
        parsed = int(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError("must be a positive integer") from error
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def build_argument_parser() -> argparse.ArgumentParser:
    """Build the CLI for analysis of the ten formal benchmark reports."""

    parser = argparse.ArgumentParser(
        description=(
            "Analyze the ten formal password-memory experiment reports and "
            "emit a human-readable or versioned JSON report."
        ),
        epilog=(
            "The default results directory is the results/ folder adjacent "
            "to this module. Only scenarios declared in the formal dataset "
            "specification are loaded; unrelated reports are ignored."
        ),
        allow_abbrev=False,
    )
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    parser.add_argument(
        "--results-dir",
        type=Path,
        default=DEFAULT_COMPARATIVE_RESULTS_DIRECTORY,
        help=(
            "Directory containing the ten formal reports "
            f"(default: {DEFAULT_COMPARATIVE_RESULTS_DIRECTORY})."
        ),
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help=(
            "Optional UTF-8 output path. Existing files are never overwritten; "
            "parent directories are not created."
        ),
    )
    parser.add_argument(
        "--planning-memory-per-worker-mib",
        type=_positive_decimal_argument,
        default=None,
        metavar="DECIMAL",
        help=(
            "Override the preliminary planning coefficient with a finite "
            "positive Decimal."
        ),
    )
    parser.add_argument(
        "--rolling-window-size",
        type=_positive_integer_argument,
        default=10,
        metavar="INTEGER",
        help="Positive number of batches per rolling window (default: 10).",
    )
    parser.add_argument(
        "--anomaly-threshold",
        type=_positive_decimal_argument,
        default=Decimal("3.5"),
        metavar="DECIMAL",
        help="Positive finite MAD modified-Z threshold (default: 3.5).",
    )
    parser.add_argument(
        "--no-anomaly-details",
        action="store_true",
        help="Omit per-observation anomaly details while retaining counts.",
    )
    return parser


def _validate_cli_paths(
    parser: argparse.ArgumentParser,
    *,
    results_dir: Path,
    output: Path | None,
) -> None:
    if not results_dir.exists() or not results_dir.is_dir():
        parser.error(
            f"--results-dir must be an existing directory: {results_dir}"
        )
    try:
        next(results_dir.iterdir(), None)
    except OSError as error:
        parser.error(f"--results-dir is not accessible: {error}")

    if output is None:
        return
    output = output.expanduser()
    parent = output.parent
    if not parent.exists():
        parser.error(f"--output parent directory does not exist: {parent}")
    if not parent.is_dir():
        parser.error(f"--output parent is not a directory: {parent}")
    try:
        next(parent.iterdir(), None)
    except OSError as error:
        parser.error(f"--output parent directory is not accessible: {error}")
    if output.exists() and output.is_dir():
        parser.error(f"--output must name a file, not a directory: {output}")
    if not os.access(parent, os.W_OK):
        parser.error(f"--output parent directory is not writable: {parent}")


def _formal_report_paths(results_dir: Path) -> tuple[Path, ...]:
    """Resolve only the formally declared scenario files; never glob."""

    return tuple(
        results_dir
        / (
            f"memory-{scenario.run_kind}-{scenario.workload}-"
            f"w{scenario.expected_worker_count:02d}-"
            f"b{scenario.expected_batch_count}.txt"
        )
        for scenario in FORMAL_PASSWORD_MEMORY_DATASET_SPEC.expected_scenarios
    )


def _persist_comparative_report(report: str, output: Path) -> None:
    """Create one UTF-8 report without overwrite or silent parent creation."""

    created = False
    created_identity: tuple[int, int] | None = None
    try:
        with output.open("x", encoding="utf-8", newline="\n") as report_file:
            created = True
            file_stat = os.fstat(report_file.fileno())
            created_identity = (file_stat.st_dev, file_stat.st_ino)
            written = report_file.write(report)
            if written != len(report):
                raise OSError(
                    f"short write: wrote {written} of {len(report)} characters"
                )
            report_file.write("\n")
            report_file.flush()
    except FileExistsError as error:
        raise FileExistsError(f"report already exists: {output}") from error
    except BaseException as error:
        if created:
            try:
                current_stat = output.stat()
                current_identity = (current_stat.st_dev, current_stat.st_ino)
                if current_identity == created_identity:
                    output.unlink()
            except FileNotFoundError:
                pass
            except OSError as cleanup_error:
                raise OSError(
                    f"could not write report to {output}: {error}; "
                    f"also failed to remove incomplete report: "
                    f"{cleanup_error}"
                ) from error
        if isinstance(error, (OSError, UnicodeError)):
            raise OSError(
                f"could not write report to {output}: {error}"
            ) from error
        raise


def main(argv: Sequence[str] | None = None) -> int:
    """Run comparative reporting; return the documented process exit code."""

    parser = build_argument_parser()
    try:
        args = parser.parse_args(argv)
        _validate_cli_paths(
            parser,
            results_dir=args.results_dir,
            output=args.output,
        )
    except SystemExit as error:
        return int(error.code)

    try:
        dataset = load_experiment_dataset(
            _formal_report_paths(args.results_dir),
            FORMAL_PASSWORD_MEMORY_DATASET_SPEC,
        )
        analysis = analyze_comparative_password_memory(
            dataset,
            planning_memory_per_worker_mib=(
                args.planning_memory_per_worker_mib
            ),
            rolling_window_size=args.rolling_window_size,
            anomaly_threshold=args.anomaly_threshold,
        )
        if args.format == "text":
            report = format_comparative_report(
                analysis,
                include_anomaly_details=not args.no_anomaly_details,
            )
        else:
            report = format_comparative_json(
                analysis,
                include_anomaly_details=not args.no_anomaly_details,
            )
        if args.output is None:
            sys.stdout.write(report)
            sys.stdout.write("\n")
        else:
            _persist_comparative_report(report, args.output.expanduser())
        return 0
    except KeyboardInterrupt:
        print("Comparative analysis interrupted.", file=sys.stderr)
        return 130
    except (OSError, ValueError, ArithmeticError) as error:
        print(f"Operational failure: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
