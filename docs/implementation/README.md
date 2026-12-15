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
| 03.2 | [Password Hashing and Security](03.2-password-security.md) | Sequential memory benchmark complete — concurrent capacity analysis pending |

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
- Memory benchmark tests and statement coverage.

Authentication endpoints, JWT token management, and production concurrency enforcement are not yet implemented.

## 4. Latest Verified Results

### 4.1 Automated Testing

| Metric | Result |
|---|---|
| Automated tests | 152 passed |
| Failed tests | 0 |
| Password security tests | 28 passed |
| Sequential memory benchmark tests | 84 passed |
| Memory benchmark module statement coverage | 100% (183/183 statements) |
| Latest local full-suite execution time | 16.22 seconds |
| Latest migration revision | 5bb9ce684d09 |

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
| Concurrent memory analysis | Pending |
| Production capacity validation | Pending |

The preliminary concurrency candidate is based on local experimental measurements and does not represent a validated production limit.

## 5. Performance Engineering Documentation

| Experiment | Documentation | Status |
|---|---|---|
| Password security benchmarking | [Performance Benchmark Report](../benchmarks/03.2-password-security-benchmark.md) | Complete |
| Sequential password memory benchmarking | [Sequential Memory Benchmark Report](../benchmarks/03.2-password-memory-benchmark.md) | Complete |
| Concurrent memory consumption analysis | Planned | Pending |
| Production capacity planning | Planned | Pending |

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
- [Sequential Memory Benchmark Implementation](../../benchmarks/benchmark_password_memory.py)
- [Sequential Memory Benchmark Tests](../../tests/test_password_memory_benchmark.py)
- [Password Security Experiments](../../experiments/password_security/)

### 5.3 Supporting Evidence

- [User Model and Migration Screenshots](../images/feature-03/03.1/)
- [Password Security Screenshots](../images/feature-03/03.2/)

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
│   └── results/
├── experiments/
│   └── password_security/
├── tests/
│   ├── test_security.py
│   └── test_password_memory_benchmark.py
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

The next learning milestone is:

**MEM-04 — Concurrent Password Memory Benchmarking**

Sequential password memory measurement is complete. The next experiment will measure overlapping password operations; **MEM-05 — Infrastructure Capacity Planning** follows after concurrent measurements.

Production capacity decisions will be based on measured evidence rather than assumptions.