# Expense Tracker — Implementation Learning Journal

This directory documents the incremental development of the Expense Tracker API as part of the Backend Engineering 101 project.

## 1. Development Framework

Each feature follows a repeatable engineering workflow:

**Requirement → Logic → Implementation → Testing → Experimentation → Analysis → Documentation → Commit**

The objective is to translate business requirements into reliable, secure, testable, and maintainable backend implementations.

Engineering decisions are supported by automated tests, experimental measurements, and documented evidence where applicable.

## 2. Implementation Progress

| Feature | Documentation | Status |
|---|---|---|
| 00 | [FastAPI Application Setup](00-fastapi-setup.md) | Complete |
| 01 | [Expense CRUD API](01-create-expense.md) | Complete |
| 02 | [PostgreSQL Integration](02-postgresql-integration.md) | Complete |
| 03.1 | [User Model and Database Migration](03.1-user-model-and-migration.md) | Complete |
| 03.2 | [Password Hashing and Security](03.2-password-security.md) | Password utilities and historical memory/capacity analysis complete; authentication and deployment validation pending |
| 03.3 | [User Registration](03.3-user-registration.md) | Requirements and API contract approved; Pydantic schemas and 281 schema tests complete; conditional documentation acceptance; Git preservation and registration service pending |

## 3. Current Application Capabilities

### 3.1 API and Database

- FastAPI REST API.
- Expense CRUD operations.
- Pydantic request and response validation.
- PostgreSQL persistent storage.
- SQLAlchemy ORM and database session management.
- Alembic database migrations.
- Centralized exception handling.
- Transaction management and rollback.
- Dedicated PostgreSQL test database.
- Automated unit and integration testing.

### 3.2 User Management Foundation

- Persistent user database model.
- Unique user email constraint.
- Password hash storage.
- User account activation status.
- Account creation timestamps.
- User model database migration.
- Automated user model testing.

### 3.3 Password Security

- Argon2id password hashing.
- Cryptographically generated salts.
- Configurable computational and memory costs.
- Secure password verification.
- Password rehash detection.
- Invalid hash handling.
- Corrupted hash exception propagation.
- Dedicated password security unit tests.

### 3.4 Performance Engineering

- Standalone password security benchmarking.
- Concurrent workload execution.
- Warm-up and measurement separation.
- Latency and throughput measurement.
- Percentile-based latency analysis.
- Speedup and scaling efficiency analysis.
- Repeated benchmark experiments.
- Evidence-based preliminary concurrency recommendations.
- Sequential process RSS measurements for hashing and verification.
- Concurrent and sustained memory experiments and comparative statistical analysis.
- Forward memory capacity and reverse infrastructure sizing models.
- Comparative text and JSON report generation.

Authentication endpoints, JWT token management, and production concurrency enforcement are not yet implemented.

## 2.1 Registration Schema Milestone Roadmap

| Milestone | Status |
|---|---|
| REG-01 — Requirements | Complete |
| REG-02 — API and security design | Complete |
| REG-03.1–03.6 — Schema design and implementation | Complete |
| REG-03.7 — Schema testing | Complete |
| REG-03.8.1 — Documentation discovery | Complete |
| REG-03.8.2 — Historical reconciliation | Complete |
| REG-03.8.3 — ADR documentation | Complete |
| REG-03.8.4 — Evidence preservation | Complete in the working tree |
| REG-03.8.5 — Documentation reconciliation | Conditional acceptance complete |
| REG-03.8.6 — Documentation verification | Conditional acceptance and final status reconciliation complete |
| REG-03.8.7 — Git preservation | Pending |
| REG-04 — Registration service | Pending |
| REG-05 — Persistence | Pending |
| REG-06 — Endpoint | Pending |
| REG-07 — Exception handling | Pending |
| REG-08 — Integration testing | Pending |
| REG-09 — Concurrency validation | Pending |
| REG-10 — Feature acceptance | Pending |

## 4. Accepted Historical Results

### 4.1 Automated Testing

| Metric | Result |
|---|---|
| Full repository suite | 876 passed |
| Original memory benchmark suite | 407 passed |
| Comparative analysis suite | 401 passed |
| Focused capacity selection | 83 passed |
| Comparative statements | 2745/2823 (97.24%) |
| Comparative branches | 758/834 (90.89%) |
| Earlier sequential-milestone focused / full suite | 84 / 152 passed |
| Earlier sequential-milestone statement coverage | 183/183 (100% of that historical benchmark version) |
| User migration revision file | 5bb9ce684d09 |

These are historical accepted results, not tests run during documentation updates; selections overlap and must not be added. Coverage is scoped to the indicated benchmark module, not the repository. See the [test matrix](TEST_MATRIX.md) for original benchmark coverage and testing limitations.

### 4.2 Password Security Benchmarking

| Metric | Result |
|---|---|
| Independent benchmark runs | 3 |
| Benchmark workloads | 3 |
| Worker configurations | 1, 2, 4, 8 |
| Total measured scenarios | 36 |
| Total measured operations | 3,600 |
| Benchmark engine validation | Passed |
| Preliminary concurrency candidate | 4 workers |
| Sequential memory benchmarking | Complete; [report](../benchmarks/03.2-password-memory-benchmark.md) |
| Formal concurrent and sustained memory analysis | Complete with limitations |
| Comparative statistical and mathematical capacity analysis | Complete with limitations |
| Production capacity validation | Pending |

The preliminary concurrency candidate is based on local experimental measurements and does not represent a validated production limit.

## 5. Performance Engineering Documentation

| Experiment | Documentation | Status |
|---|---|---|
| Password security benchmarking | [Performance Benchmark Report](../benchmarks/03.2-password-security-benchmark.md) | Complete |
| Sequential, concurrent and sustained memory benchmarking | [Memory Benchmark Report](../benchmarks/03.2-password-memory-benchmark.md) | Historical experiments complete |
| Comparative statistical analysis | [Text report](../../benchmarks/results/password-memory-comparative-report.txt) / [JSON report](../../benchmarks/results/password-memory-comparative-report.json) | Complete with limitations |
| Mathematical production capacity analysis | [Capacity analysis](../benchmarks/03.2-password-memory-benchmark.md#25-forward-and-reverse-capacity-planning) | Illustrative analysis complete; deployment validation pending |
| Documentation QA, final acceptance and Git preservation | Complete with documented limitations | Benchmark implementation and evidence preserved in accepted commit `f8fd63c1cd59e78babc2a1bd34e449058137604a` |

### 5.1 Raw Benchmark Evidence

- [Concurrent Benchmark Run 01](../../benchmarks/results/concurrent-run-01.txt)
- [Concurrent Benchmark Run 02](../../benchmarks/results/concurrent-run-02.txt)
- [Concurrent Benchmark Run 03](../../benchmarks/results/concurrent-run-03.txt)

### 5.1.1 Sequential Memory Evidence

- [Hashing, 10 operations](../../benchmarks/results/memory-sequential-hashing-10.txt)
- [Verification, 10 operations](../../benchmarks/results/memory-sequential-verification-10.txt)
- [Hashing, 100 operations](../../benchmarks/results/memory-sequential-hashing-100.txt)
- [Verification, 100 operations](../../benchmarks/results/memory-sequential-verification-100.txt)
- [Instrumentation control, 100 operations](../../benchmarks/results/memory-sequential-control-100.txt)

### 5.2 Experimental Implementation

- [Password Security Module](../../security.py)
- [Password Security Tests](../../tests/test_security.py)
- [Benchmark Implementation](../../benchmarks/benchmark_password_security.py)
- [Memory Benchmark Implementation](../../benchmarks/benchmark_password_memory.py)
- [Memory Benchmark Tests](../../tests/test_password_memory_benchmark.py)
- [Comparative Analysis Module](../../benchmarks/comparative_password_memory.py)
- [Comparative Analysis Tests](../../tests/test_comparative_password_memory.py)
- [Password Security Experiments](../../experiments/password_security/)

### 5.3 Supporting Evidence

- [User Model and Migration Screenshots](../images/feature-03/03.1/)
- [Password Security Screenshots](../images/feature-03/03.2/)

### 5.4 Formal Memory Evidence

The formal dataset has 10 experiments, 1,400 operations, 360 batches and 5,487 samples. The original FM-03 shell exit code was not captured.

- FM-01–04 hashing: [1 worker](../../benchmarks/results/memory-concurrent-hashing-w01-b20.txt), [2 workers](../../benchmarks/results/memory-concurrent-hashing-w02-b20.txt), [4 workers](../../benchmarks/results/memory-concurrent-hashing-w04-b20.txt), [8 workers](../../benchmarks/results/memory-concurrent-hashing-w08-b20.txt).
- FM-05–08 verification: [1 worker](../../benchmarks/results/memory-concurrent-verification-w01-b20.txt), [2 workers](../../benchmarks/results/memory-concurrent-verification-w02-b20.txt), [4 workers](../../benchmarks/results/memory-concurrent-verification-w04-b20.txt), [8 workers](../../benchmarks/results/memory-concurrent-verification-w08-b20.txt).
- FM-09–10 sustained: [hashing](../../benchmarks/results/memory-sustained-hashing-w04-b100.txt), [verification](../../benchmarks/results/memory-sustained-verification-w04-b100.txt).

The comparative source and tests, these ten inputs, and the two comparative reports are tracked in the accepted benchmark implementation commit `f8fd63c1cd59e78babc2a1bd34e449058137604a`.

## 6. Reference Learning Materials

The following documents are supplementary learning resources from the original Backend Engineering 101 starter kit.

They are not independent completed feature implementations.

| Topic | Reference |
|---|---|
| List expenses | [GET /expenses/](02-list-expenses.md) |
| Retrieve expense | [GET by ID](03-get-expense-by-id.md) |
| Update expense | [PUT endpoint](04-update-expense.md) |
| Delete expense | [DELETE endpoint](05-delete-expense.md) |
| Optional notes | [Notes and migrations](06-add-notes.md) |
| Validation | [Validation and errors](07-validation-and-errors.md) |
| Health check | [Health endpoint](08-health-check.md) |
| Filtering | [Category filtering challenge](09-category-filter-challenge.md) |

## 7. Reusable Resources

- [Implementation Template](TEMPLATE.md)
- [Test Matrix](TEST_MATRIX.md)

## 8. How to Document a New Feature

1. Define functional and nonfunctional requirements.
2. Identify affected application components.
3. Design and understand the implementation logic.
4. Implement the feature.
5. Write and execute automated tests.
6. Design controlled experiments where applicable.
7. Collect and preserve experimental evidence.
8. Analyze results and identify limitations.
9. Document engineering decisions and lessons learned.
10. Capture supporting implementation evidence.
11. Execute regression and coverage testing.
12. Review implementation and documentation changes.
13. Commit and push the implementation and documentation.
14. Review and merge the pull request.

## 9. Repository Structure

```text
Expense_Tracker_Backend/
├── main.py
├── database.py
├── models.py
├── schemas.py
├── exceptions.py
├── security.py
├── alembic/
├── benchmarks/
│   ├── benchmark_password_security.py
│   ├── benchmark_password_memory.py
│   ├── comparative_password_memory.py
│   └── results/
├── experiments/
│   └── password_security/
├── tests/
│   ├── test_security.py
│   ├── test_password_memory_benchmark.py
│   └── test_comparative_password_memory.py
├── docs/
│   ├── implementation/
│   ├── benchmarks/
│   └── images/
├── requirements.txt
├── pytest.ini
├── alembic.ini
├── .env.example
└── README.md
```

## 10. Upcoming Development

Feature 03.2 password utilities and historical analyses are accepted with documented limitations. The formal benchmark evidence is preserved in commit `f8fd63c1cd59e78babc2a1bd34e449058137604a`; documentation closure and remote preservation are complete. Feature 03.3 — User Registration has approved requirements, an approved API contract and security design, 41 architectural decisions, 13 preliminary security risks, and 72 planned acceptance criteria. Application implementation remains pending, and selected technical implementation decisions remain unresolved. Production readiness has not been established. REG-03 — Pydantic Schemas and Validation is the next implementation milestone after documentation acceptance and Git preservation. Login, JWT management, password policy validation, automatic login-time rehashing, authentication resource controls, rate limiting, authentication observability and deployment-specific capacity validation remain future work. The completed mathematical scenarios do not establish an operational concurrency limit.