# Feature 03.3 User Registration — Experimental Evidence

## A. Purpose

This evidence directory preserves the accepted controlled-experiment and coverage evidence supporting Feature 03.3 User Registration. It supports ADR-REG-112 through ADR-REG-118 and provides reproducibility context for the implemented Pydantic schemas.

This is evidence preservation, not feature implementation, experimental rerunning, or registration acceptance.

## B. Evidence inventory

| Relative path | Artifact type | Original source | Classification | Associated evidence | Publication limitations |
|---|---|---|---|---|---|
| `original/REG-03.7.10-Experiment-Artifacts.zip` | ZIP archive | Windows Downloads | Historical and superseded | Original COV-EXP-01–10 run | Preserved byte-for-byte |
| `original/experiment_report.md` | Markdown | Original ZIP | Historical and superseded | Original experiment report | Machine-specific wording may remain |
| `original/experiment_results.json` | JSON | Original ZIP | Historical and superseded | Original model and Unicode observations | Historical, not current accepted totals |
| `original/run_experiments.py` | Python source | Original ZIP | Historical and superseded | Original experiment implementation | Contains machine-specific paths and synthetic password text |
| `original/unicode_candidates.json` | JSON | Original ZIP | Historical and superseded | Original Unicode search | Historical methodology |
| `original/coverage_results.json` | JSON | Original ZIP | Historical and superseded evidence; not authoritative for the accepted coverage baseline | Original coverage observations | Historical and superseded |
| `original/dependency_source_evidence.txt` | Text | Original ZIP | Historical and superseded | Dependency excerpts | Limited excerpts only |
| `corrected/REG-03.7.10-Corrected-Experiment-Artifacts.zip` | ZIP archive | Windows Downloads | Corrected methodology | COV-EXP-01–10 corrections | Preserved byte-for-byte |
| `corrected/experiment_report.md` | Markdown | Corrected ZIP | Accepted corrected report | FIND-REG-038–044 corrections | Machine-specific paths may remain |
| `corrected/experiment_results.json` | JSON | Corrected ZIP | Accepted corrected results | 78 model validations | Machine-readable results |
| `corrected/run_experiments.py` | Python source | Corrected ZIP | Accepted corrected source | FIND-REG-038–044 implementation | Machine-specific paths and synthetic password text |
| `corrected/unicode_candidates.json` | JSON | Corrected ZIP | Accepted corrected Unicode statistics | Corrected COV-EXP-03 | No arbitrary-string claim |
| `corrected/coverage_results.json` | JSON | Corrected ZIP | Accepted corrected coverage | Per-case execution evidence | No coverage exclusions |
| `corrected/dependency_source_evidence.txt` | Text | Corrected ZIP | Accepted corrected excerpts | Dependency source evidence | Limited excerpts |
| `final/REG-03.7.10-Final-Evidence-Artifacts.zip` | ZIP archive | Windows Downloads | Accepted final supplementation | COV-EXP-09B plus reconciliation | Preserved byte-for-byte |
| `final/final_reconciliation_report.md` | Markdown | Final ZIP | Accepted final report | FIND-REG-045–047 reconciliation | Historical environment context |
| `final/complete_dependency_source_evidence.txt` | Text | Final ZIP | Accepted source evidence | Complete relevant functions | Limited to inspected functions and local lines |
| `final/acceptance_evidence_matrix.json` | JSON | Final ZIP | Accepted evidence matrix | EXP-COV-AC criteria | Not feature acceptance |
| `final/supplementary_experiment_source.py` | Python source | Final ZIP | Accepted COV-EXP-09B source | IDNA complete-address boundaries | Machine-specific paths and synthetic password text |
| `final/supplementary_experiment_results.json` | JSON | Final ZIP | Accepted supplementary results | COV-EXP-09B | DNS deliverability disabled |
| `final/supplementary_coverage_results.json` | JSON | Final ZIP | Accepted supplementary coverage | COV-EXP-09B per-case coverage | No coverage exclusions |
| `historical/IMPLEMENTATION-PROVENANCE.txt` | Text summary | Git and prior verified export | Historical implementation provenance | FIND-REG-003 closure | No author email or contact data published |

## C. Evidence hierarchy

1. Original evidence is historical and superseded. It is preserved for provenance only.
2. Corrected evidence resolves identified methodology and branch-counting issues.
3. Final evidence supplements the corrected evidence and establishes the accepted final cumulative baseline.
4. Historical implementation evidence supports `UserCreate` and `UserResponse` provenance. It does not establish HTTP or persistence behavior.

Superseded original measurements must not be added to corrected or final totals.

## D. Experimental methodology

The corrected investigation used ten COV-EXP experiment groups plus COV-EXP-09B. Candidate discovery and model validation are distinct:

- Unicode candidate discovery evaluated individual scalars, explicit canonical decomposition mappings, and combining-character sequences.
- Email counterexamples required actual email dependency and `UserCreate` validation.
- COV-EXP-09B targeted 253, 254, 255, and 256-byte IDNA-expanded complete-address boundaries.
- Per-model coverage used the imported `schemas.py` module and was not artificially manipulated.
- Direct dependency observations were kept separate from actual Pydantic/`UserCreate` validation.
- DNS deliverability checks were disabled.

The original and corrected archive procedures and source files are preserved for independent review. This task did not rerun or modify them.

## E. Reproduction instructions

Reproduction is not demonstrated anew in this preservation task. The original commands are preserved in the evidence source and reports, and no historical experiment or regression suite was executed while this correction was prepared.

### Verified source prerequisites

The scripts import the repository's live `schemas.py` module and synthetic password value:

- `original/run_experiments.py`
  - `REPO = C:\Users\ABAIS\Expense_Tracker_Backend`
  - `WORK = C:\Temp\REG-03.7.10-experiments`
  - Imports `UserCreate` from `schemas.py`.
  - Uses `coverage.Coverage(branch=True, source=[REPO])`.
  - Writes `experiment_results.json`, `unicode_candidates.json`, `coverage_results.json`, `dependency_source_evidence.txt`, and `experiment_report.md`.
- `corrected/run_experiments.py`
  - `REPO = C:\Users\ABAIS\Expense_Tracker_Backend`
  - `WORK = C:\Temp\REG-03.7.10-Corrected`
  - Imports `UserCreate` from `schemas.py`.
  - Uses `coverage.Coverage(branch=True, include=[SCHEMAS_PATH])`.
  - Reads no input file dependencies.
  - Writes all six corrected artifact names under `WORK`.
- `final/supplementary_experiment_source.py`
  - `REPO = C:\Users\ABAIS\Expense_Tracker_Backend`
  - `WORK = C:\Temp\REG-03.7.10-Final`
  - `CORRECTED = C:\Temp\REG-03.7.10-Corrected`
  - Imports `UserCreate` from `schemas.py`.
  - Reads `experiment_results.json` from `CORRECTED` and reuses the accepted corrected 78-case baseline.
  - Writes `supplementary_experiment_results.json`, `supplementary_coverage_results.json`, `complete_dependency_source_evidence.txt`, `acceptance_evidence_matrix.json`, and `final_reconciliation_report.md`.

No script requires API keys, database URLs, network deliverability checks, credentials, or environment variables. All scripts use a synthetic password and set `check_deliverability=False`.

### Future reproduction sequence

1. Obtain the matching historical repository source and verify HEAD `87d2ebc7b44ea69af96a21d584e6964df6a5f6d4`.
2. Verify this evidence manifest and the three archive checksums before using payloads.
3. Create a dedicated temporary directory outside the repository.
4. Use the repository virtual environment at `.venv\Scripts\python.exe`.
5. Verify or install the historical dependency versions listed below; do not modify dependencies as part of reproduction.
6. Copy `original/run_experiments.py` to an isolated temporary reproduction file.
7. In that temporary copy, replace `REPO` with the actual checkout path and `WORK` with the temporary output directory.
8. Run the original script only when independently evaluating superseded methodology.
9. Copy `corrected/run_experiments.py` to a separate temporary reproduction file.
10. Adapt `REPO` and `WORK` in the temporary copy.
11. Run the corrected script to produce COV-EXP-01 through COV-EXP-10 evidence.
12. Copy `final/supplementary_experiment_source.py` to a separate temporary reproduction file.
13. Adapt `REPO`, `WORK`, and `CORRECTED` to point at the actual corrected workspace and temporary final output directory.
14. Run the corrected script before the supplementary script. COV-EXP-09B reuses the corrected `experiment_results.json` and does not independently run the Unicode search or the prior ten groups.
15. Compare candidate counts, model-validation totals, coverage failures, branch executions, and COV-EXP-09B 253/254/255/256-byte outcomes against the accepted historical measurements below.

Temporary path adaptations create reproduction derivatives, not original historical artifacts.

### Documented execution commands

```powershell
& .\.venv\Scripts\python.exe C:\Temporary-Reproduction\run_original_experiment.py
& .\.venv\Scripts\python.exe C:\Temporary-Reproduction\run_corrected_experiment.py
& .\.venv\Scripts\python.exe C:\Temporary-Reproduction\supplementary_experiment_source.py
```

These commands are documentation-derived reproduction templates. They were not executed during REG-03.8.4-C01.

Prerequisite versions:

| Component | Version |
|---|---|
| Python | 3.14.4 |
| Pydantic | 2.14.4 |
| pydantic-core | 2.50.5 |
| email-validator | 2.4.0 |
| idna | 3.20 |
| dnspython | 2.9.2 |
| Unicode database | 16.0.0 |

Interpretation:

- Candidate evaluations are not email model validations.
- Zero candidate violations do not prove universal Unicode-string unreachability.
- Dependency source behavior is specific to the inspected versions.
- Coverage gaps are intentional limitations, not coverage-exclusion failures.

## F. Accepted results

### Experimental baseline

| Metric | Accepted result |
|---|---:|
| Coverage-investigation experiment groups | 11 |
| Candidate evaluations | 1,126,251 |
| Unique candidates | 1,125,200 |
| Model validations | 82 |
| Accepted validations | 69 |
| Rejected validations | 13 |
| Observed invariant violations | 0 |
| Valid email counterexamples | 0 |
| Coverage collection failures | 0 |
| Defensive branch executions | 0 |

The 82 model validations comprise the accepted 78 corrected validations and four COV-EXP-09B validations.

### Coverage baseline

| Metric | Accepted result |
|---|---|
| Covered statements | 74/76 |
| Statement coverage | 97.37% |
| Covered branch destinations | 24/26 |
| Branch coverage | 92.31% |
| Combined coverage | 98/102 |
| Combined percentage | 96.08% |

Missing statements:

- 106
- 112

Missing branch destinations:

- `[105,106]`
- `[111,112]`

## G. Limitations

- The lowercase invariant has bounded empirical evidence, not universal reachability proof.
- The maximum-length invariant is supported by inspected dependency source behavior and is dependency-specific.
- No DNS deliverability checks were performed.
- Candidate evaluations are not complete email validations.
- Original evidence is superseded and remains historical.
- Permanent TST-REG-001–015 definitions, original ADR-REG-042–111 definitions, and some missing original artifacts remain unrecovered.
- Schema evidence does not establish HTTP, persistence, concurrency, logging, or feature-level acceptance.
- Archives and scripts contain synthetic password text and machine-specific Windows paths.
- Third-party source excerpts are limited and should be reassessed after dependency upgrades.

## H. Integrity verification

### Original archive checksum reconciliation

The previously specified original archive checksum differs from the independently calculated checksum:

- Previously specified checksum: `764E254FF2D1AFF2262C8528765E317B1C1274A7EE196E949FEA2F35F93E1F70`
- Actual calculated checksum: `764E254FF2D1AFF2262C8528765E317B1C1274A7EE196E949FE6A8CE8EB07599`

The original Downloads and repository archive copies are:

- Both 18,784 bytes.
- Byte-for-byte identical.
- Independently calculated with SHA-256 as `764E254FF2D1AFF2262C8528765E317B1C1274A7EE196E949FE6A8CE8EB07599`.
- Verified to contain the same six original archive entries.
- Verified to match their extracted artifact copies at the entry level.

Available repository evidence contains only the actual calculated checksum in the evidence manifest and verification reports. No independently preserved historical artifact or report was found that establishes the previously specified value as the original archive's intended checksum. The discrepancy can therefore not be conclusively explained.

This is recorded as an unresolved historical provenance limitation, not a confirmed transcription error. The original archive remains historical and superseded regardless of the checksum reconciliation outcome.

The archive and extracted-payload checksums are recorded in `SHA256SUMS.txt`.

Examples:

```powershell
Get-FileHash .\original\REG-03.7.10-Experiment-Artifacts.zip -Algorithm SHA256
Get-FileHash .\corrected\REG-03.7.10-Corrected-Experiment-Artifacts.zip -Algorithm SHA256
Get-FileHash .\final\REG-03.7.10-Final-Evidence-Artifacts.zip -Algorithm SHA256
Get-FileHash .\SHA256SUMS.txt -Algorithm SHA256
```

To verify all payloads on Windows:

```powershell
Get-Content .\SHA256SUMS.txt | ForEach-Object {
    $fields = $_ -split '\s+', 2
    $actual = (Get-FileHash (Join-Path (Get-Location) $fields[1]) -Algorithm SHA256).Hash.ToLower()
    if ($actual -ne $fields[0]) { throw "Checksum mismatch: $($fields[1])" }
}
```

Text artifacts may be normalized by Git line-ending controls after checkout. Their byte-level SHA-256 values apply to the preserved repository bytes; archive bytes remain byte-identical. No global Git line-ending configuration was changed.

## I. Related documentation

- [Registration implementation](../../implementation/03.3-user-registration.md)
- [Architectural decision register](../../implementation/decisions/03.3-registration-decisions.md)
- [Permanent schema tests](../../../tests/test_user_schemas.py)
- [Production schemas](../../../schemas.py)
- [UserCreate implementation commit](https://github.com/Azim1588/expense-tracker-api/commit/d1900fbc498156fcedc5533a0a94cace2feec0c3)
- [UserResponse implementation commit](https://github.com/Azim1588/expense-tracker-api/commit/012abd4aab963327108ff5b7621ab63c83566495)

## J. Scoped Git integrity policy

The evidence directory contains a scoped `.gitattributes` file:

```text
* -text
```

This rule disables automatic text normalization within `docs/evidence/03.3-user-registration/` so byte-level SHA-256 values are less likely to be invalidated by working-tree line-ending conversion. It is narrower than repository-wide configuration and does not affect production source files or unrelated documentation.

Previous verification established:

- Effective `text` values for representative ZIP, Python, JSON, Markdown, text, and manifest files are `unset`.
- `eol`, `filter`, and `working-tree-encoding` remain unspecified or unset.
- Raw and filtered `git hash-object` values matched for the previously verified evidence payloads.
- Production files outside the evidence directory remain unaffected.

These checks establish raw/filter consistency in the current worktree only. They do not demonstrate post-staging or post-checkout byte preservation.

REG-03.8.7 must:

1. Verify the working-tree manifest.
2. Stage only authorized evidence files.
3. Verify staged Git blob bytes against the manifest.
4. Verify the manifest itself against its pre-stage checksum.
5. Verify committed blob bytes.
6. Verify a controlled checkout or equivalent isolated checkout representation.
7. Confirm every evidence checksum remains valid.

No staging or checkout preservation step was executed during REG-03.8.5.

