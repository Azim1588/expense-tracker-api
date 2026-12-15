# Expense Tracker — manual test matrix

Check off only after running these against your *current* local application. Always use test data and record the database URL target **without printing passwords**.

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
SELECT id, name, amount, category, notes FROM expenses ORDER BY id DESC LIMIT 10;
```

## What a passing test tells you

An HTTP status alone is not proof of persistence. A correct API result plus a database query (and, for writes, a restart check when relevant) gives stronger evidence that your layers work together.
## Feature 03.2 — Password Security

The following 68-test results are the historical initial password security regression baseline. The current full-suite and sequential memory benchmark results are recorded in the next section.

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

## Feature 03.2 — Sequential Password Memory Benchmark

| Quality check | Result |
|---|---:|
| Memory benchmark tests | 84 passed |
| Full project regression tests | 152 passed |
| Memory benchmark module statements | 183 |
| Covered statements | 183 |
| Missing statements | 0 |
| Memory benchmark module statement coverage | 100% |
| Dependency integrity (`pip check`) | No broken requirements |

The latest local full-suite run completed in 16.22 seconds. An earlier supplied result listed 13.30 seconds; execution time varies between runs. Full behavioral correctness and branch coverage are not implied by 100% statement coverage.

The focused tests include model immutability, memory monitoring and thread lifecycle, operation measurements, sequential workload execution, descriptive statistics, analysis, password workload integration, error propagation, console reporting, and startup-timeout simulation. See the [sequential memory benchmark report](../benchmarks/03.2-password-memory-benchmark.md) for experimental results and limitations.
