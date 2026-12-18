# Expense Tracker — manual test matrix

Check off only after running these against your *current* local application. Always use test data and record the database URL target **without printing passwords**.

The notes and category-filter rows are retained as planned/reference checks; the current expense schema and routes do not implement those features.

| Feature | Happy path | Failure / edge case | Database verification | Done? |
|---|---|---|---|---|
| POST create | 201, generated ID | 422 for negative amount | SELECT new record | ☐ |
| GET all | 200, array | Empty table -> [] | Compare SELECT | ☐ |
| GET by ID | 200, matching ID | 404 for missing ID | SELECT by ID | ☐ |
| PUT update | 200, same ID/new values | 404 if missing, 422 invalid | SELECT updated row | ☐ |
| DELETE | 204, no body | 404 on second delete | Row missing | ☐ |
| Notes | 201 with notes, 201 without | >255 chars -> 422 | `\d expenses` & SELECT notes | ☐ |
| Health | 200, healthy JSON | DB unavailable -> still may be 200 | No DB query by design | ☐ |
| Category filter (challenge) | 200, only matches | Unknown category -> [] | Compare WHERE query | ☐ |
| Persistence | Restart FastAPI | Existing records not lost | SELECT after restart | ☐ |
| Migration | `alembic upgrade head` | Don't reapply nonexistent revision | `\d expenses` | ☐ |

## Repeatable manual loop

1. Write down the requirement and expected status/JSON **before testing**.
2. Start Docker PostgreSQL and FastAPI; confirm both are using the *same intended database*.
3. Execute through Swagger UI (`/docs`).
4. Check HTTP status, JSON body, and Uvicorn logs.
5. Verify persisted changes using psql with SELECT.
6. Record **actual** observations in the corresponding feature journal.
7. Clean up only the disposable test rows you created.

## Useful psql commands

```sql
\dt
\d expenses
SELECT id, name, amount, category, date FROM expenses ORDER BY id DESC LIMIT 10;
```

## What a passing test tells you

An HTTP status alone is not proof of persistence. A correct API result plus a database query (and, for writes, a restart check when relevant) gives stronger evidence that your layers work together.

## Feature 03.2 — Password Security

The following 68-test results are the historical initial password security regression baseline. The later accepted full-suite and memory benchmark results are recorded below.

| Test Category | Tests | Status |
|---|---:|---|
| Password hashing | 6 | Passed |
| Password verification | 8 | Passed |
| Password rehash detection | 5 | Passed |
| Malformed and unsupported hashes | 5 | Passed |
| Unexpected exception handling | 4 | Passed |
| **Total** | **28** | **Passed** |

### Final Regression Results

| Metric | Result |
|---|---|
| Total automated tests | 68 |
| Passed | 68 |
| Failed | 0 |
| Regression execution time | 14.33 seconds |
| Overall reported statement coverage | 98% |
| Application statement coverage | 94.29% |
| Security module statement coverage | 100% |

### Supporting Evidence

- [Security Tests](../../tests/test_security.py)
- [Unit Test Results](../images/feature-03/03.2/02-security-unit-tests.png)
- [Regression Results](../images/feature-03/03.2/08-regression-tests.png)
- [Coverage Report](../images/feature-03/03.2/09-coverage-report.png)

## Feature 03.2 — Historical Sequential Password Memory Benchmark

| Quality check | Result |
|---|---:|
| Memory benchmark tests | 84 passed |
| Full project regression tests | 152 passed |
| Memory benchmark module statements | 183 |
| Covered statements | 183 |
| Missing statements | 0 |
| Memory benchmark module statement coverage | 100% |
| Dependency integrity (`pip check`) | No broken requirements |

That historical local full-suite run completed in 16.22 seconds. An earlier supplied result listed 13.30 seconds; execution time varies between runs. Full behavioral correctness and branch coverage are not implied by 100% statement coverage.

The focused tests include model immutability, memory monitoring and thread lifecycle, operation measurements, sequential workload execution, descriptive statistics, analysis, password workload integration, error propagation, console reporting, and startup-timeout simulation. See the [sequential memory benchmark report](../benchmarks/03.2-password-memory-benchmark.md) for experimental results and limitations.

## Feature 03.2 — Later Memory, Comparative and Capacity Verification

These are accepted historical results, not tests or coverage rerun during DOC-04. The selections overlap; do not add their counts.

| Scope | Historical result |
|---|---:|
| Original memory benchmark focused tests | 407 passed |
| Comparative analysis focused tests | 401 passed |
| Full repository tests | 876 passed |
| Focused capacity selection | 83 passed |
| Original benchmark statements | 907/909 covered; 2 missing; 99.78% |
| Original benchmark branch destinations | 257/260 covered; 3 missing; 98.85% |
| Comparative statements | 2745/2823 covered; 78 missing; 97.24% |
| Comparative branch destinations | 758/834 covered; 76 missing; 90.89% |
| Comparative combined statements and branches | 3503/3657 covered; 95.79% |

The original branch figure counts covered branch destinations, not source lines or partially covered `if` statements. Comparative combined coverage combines its own statement and branch destinations; it is not overall repository coverage. Statement coverage tracks executed statements; branch coverage tracks possible control-flow destinations. High coverage does not prove correctness, security or production readiness.

| Area | Verification categories |
|---|---|
| Original memory benchmark | Monitoring and cleanup; sequential, concurrent and sustained workloads; measurement statistics; memory prediction; forward capacity and reverse sizing; CLI dispatch and output persistence. |
| Comparative analysis | Legacy parsing, immutable models, dataset validation and formal integration; prediction errors, regression, workload comparison and computational scaling; sustained drift and MAD screening; text, JSON, CLI validation and existing-file protection. |
| Capacity contracts | Forward reference scenarios, feasibility boundaries and invalid inputs; reverse sizing, exact rational boundaries, sufficiency and whole-MiB minimality; zero concurrency and forward/reverse consistency. |

Formal integration tests may skip when the historical inputs are missing. Subprocess execution is exercised separately but its coverage has separate instrumentation limitations; some defensive branches remain uncovered. A branch shown unreachable under a particular supported-domain analysis is not proven universally unreachable. BUG-ENV-001, a Windows pytest temporary-directory cleanup concern, was not reproduced in later runs using unique temporary directories; that workaround is not a confirmed root-cause fix.

Tests require an isolated test database: the test configuration requires `TEST_DATABASE_URL` to name `expense_test_db` and checks the actual database connection for database-using tests. Never use development or production data. See the [benchmark documentation](../benchmarks/03.2-password-memory-benchmark.md#29-reproduction-instructions) for reproduction precautions, the [original tests](../../tests/test_password_memory_benchmark.py), and the [comparative tests](../../tests/test_comparative_password_memory.py). The comparative source, tests, ten formal inputs and generated reports are tracked in the accepted benchmark implementation commit `f8fd63c1cd59e78babc2a1bd34e449058137604a`.

Documentation QA, final acceptance and remote preservation are complete with documented limitations. The completed analytical work is not production deployment validation.

## Feature 03.3 — User Registration

Feature 03.3 requirements are approved and implementation is pending. The complete requirements, acceptance criteria, and traceability matrix are in [03.3-user-registration.md](03.3-user-registration.md).

All registration tests listed below are planned or not executed. No registration test status may be marked passed before implementation and execution.

| Registration area | Planned verification | AC identifiers | Status |
|---|---|---|---|
| Success and database persistence | HTTP 201 integration test; row count and generated fields | AC-REG-001–007 | Planned |
| Email validation and normalization | Missing, null, empty, format, length, whitespace, and case tests | AC-REG-008–015 | Planned |
| Password validation and preservation | Missing, null, Unicode, boundary, type, and whitespace tests | AC-REG-016–026 | Planned |
| Duplicate identity and concurrency | Duplicate, case, whitespace, distinct-email, and concurrency tests | AC-REG-027–033, 059 | Planned |
| Unknown and server-owned fields | Extra-field and unexpected-field tests | AC-REG-034–038 | Planned |
| Credential confidentiality | Persistence, response, error, log, and salt verification tests | AC-REG-039–045 | Planned |
| Hashing and database failures | Injected hashing, availability, timeout, integrity, rollback, and session tests | AC-REG-046–053 | Planned |
| Regression compatibility | Full existing pytest suite | AC-REG-054 | Planned |
| Performance and capacity | Latency, throughput, peak memory, sustained memory, and saturation measurements | AC-REG-055–058, 060 | Planned |
| Approved API contract | Public POST route, no Location/JWT, exact success fields, UTC serialization, and OpenAPI verification | AC-REG-061–064, 072 | Planned |
| Structured errors and security | Stable error shape/codes, safe unknown-field/body handling, and expense compatibility | AC-REG-065–067, 070 | Planned |
| Unique and transaction outcomes | Confirmed uniqueness-only conflicts, rollback, committed persistence, and uncertain commits | AC-REG-068–069 | Planned |
| Contract documentation | OpenAPI verification of the approved public registration contract | AC-REG-071 | Planned |

The traceability matrix in the registration requirements document connects all 72 acceptance criteria to FR-REG-01–10, NFR-REG-01–12, and approved ADR/API-contract mappings. No registration capability is currently implemented or verified.

### Feature 03.3 — Approved API Contract Verification

REG-02 contract verification remains planned. Future tests must cover `POST /users/`, the `UserCreate` and `UserResponse` shapes, HTTP 201/422/409/500/503 outcomes, safe structured errors, normalized email behavior, credential exclusion, no JWT issuance, no Location header, UTC timestamps, and existing expense endpoint compatibility. The approved API contract is covered by AC-REG-061 through AC-REG-072 and remains unexecuted.
