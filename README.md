# Expense Tracker API

A RESTful backend API built with Python, FastAPI,
SQLAlchemy, and PostgreSQL.

This project is part of my Backend Engineering 101
learning journey.

## Project Overview

The Expense Tracker API allows users to create,
retrieve, update, and delete expense records.

The project demonstrates backend API development,
request validation, relational database integration,
and database migrations.

## Technology Stack

- Python
- FastAPI
- Uvicorn
- Pydantic
- SQLAlchemy
- PostgreSQL
- Psycopg
- Alembic
- Docker

## Features

- Create, retrieve, update, and delete expenses.
- Persistent PostgreSQL database storage.
- SQLAlchemy ORM integration.
- Pydantic request and response validation.
- Alembic database migrations.
- Request-scoped database sessions.
- Database transaction management and rollback.
- Centralized exception handling.
- Dedicated test database isolation.
- Automated unit and integration testing.
- User model and Argon2id password hashing, verification and rehash-detection utilities.
- Standalone password performance and memory benchmarking and capacity modeling.

Registration, login, JWT authentication and production authentication resource controls are not yet implemented.

Feature 03.3 — User Registration requirements, API contract, and security design are approved, while application implementation remains pending. The contract documents `POST /users/`, the four-field success response, structured safe errors, 41 architectural decisions, and 13 preliminary security risks. Technical implementation decisions remain unresolved, and production readiness has not been established. See the [registration requirements and API contract](docs/implementation/03.3-user-registration.md).

## Development Progress

| Feature | Description | Status |
|---|---|---|
| 00 | FastAPI Application Setup | Complete |
| 01 | Expense CRUD API | Complete |
| 02 | PostgreSQL Integration | Complete |
| 03 | User Management and Authentication | In progress: user model and password utilities implemented; authentication endpoints pending |
| 03.3 | User Registration | Requirements and API contract approved; implementation pending |

## Testing Results

Accepted historical results: 876 full-repository tests, 407 original memory benchmark tests, 401 comparative tests and an overlapping 83-test capacity selection passed. These were not rerun for the documentation update and must not be added together.

Comparative-module coverage was 2745/2823 statements (97.24%) and 758/834 branch destinations (90.89%); these are not overall repository coverage. Database-using tests require an isolated PostgreSQL test database. See the [test matrix](docs/implementation/TEST_MATRIX.md) for scope and limitations.

## Implementation Documentation

Each feature follows the development workflow:

Requirement → Logic → Code → Test → Document → Commit

[View Implementation Journal](docs/implementation/README.md)

Benchmark evidence: [password performance](docs/benchmarks/03.2-password-security-benchmark.md), [memory and capacity analysis](docs/benchmarks/03.2-password-memory-benchmark.md), [comparative text report](benchmarks/results/password-memory-comparative-report.txt) and [comparative JSON report](benchmarks/results/password-memory-comparative-report.json). The comparative source, tests, ten formal input reports and two comparative reports are tracked in the accepted benchmark implementation commit `f8fd63c1cd59e78babc2a1bd34e449058137604a`.

Formal design, concurrent and sustained experiments, comparative analysis and mathematical capacity scenarios are complete with limitations. Password utility acceptance, documentation closure and remote preservation are complete. Production deployment validation remains pending; these historical results do not establish production authentication capacity.

## API Endpoints

Application-defined routes are listed below; FastAPI also provides its default documentation and OpenAPI endpoints.

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | /health | Health check |
| POST | /expenses/ | Create expense |
| GET | /expenses/ | Retrieve expenses |
| GET | /expenses/{expense_id} | Retrieve expense by ID |
| PUT | /expenses/{expense_id} | Update expense |
| DELETE | /expenses/{expense_id} | Delete expense |

The health endpoint checks that the application responds; it does not check database connectivity. No application `GET /` route is defined.

## Backend Architecture

```text
Client
  |
Uvicorn
  |
FastAPI
  |
Pydantic
  |
SQLAlchemy
  |
Psycopg
  |
PostgreSQL
```

The [application entry point](main.py) registers database exception handlers from [exceptions.py](exceptions.py); [database.py](database.py) reads its database URL from environment configuration and manages request-scoped sessions. The [User model](models.py) and [user migration](alembic/versions/5bb9ce684d09_create_users_table.py) provide the data foundation; [security.py](security.py) provides synchronous password utilities, not authentication routes.

## Repository Structure

- [Application entry point](main.py), [models](models.py), [schemas](schemas.py), [database](database.py), [exceptions](exceptions.py) and [security utilities](security.py).
- [Migrations](alembic/versions/), [benchmarks and reports](benchmarks/), [tests](tests/) and [documentation](docs/).
- [Comparative analysis](benchmarks/comparative_password_memory.py) and [its tests](tests/test_comparative_password_memory.py) are tracked in the accepted benchmark implementation commit `f8fd63c1cd59e78babc2a1bd34e449058137604a`.

## Implementation Practice

I document each backend feature using the workflow:

**Requirement → Logic → Code → Test**

Each feature's documentation explains:

1. What problem the feature solves.
2. What functionality is required.
3. How the implementation logic is designed.
4. How the code is implemented.
5. How the feature is tested and verified.

[View Implementation Documentation](docs/implementation/README.md)

## Learning Progress

- [x] Session 1: FastAPI Fundamentals
- [x] Session 2: PostgreSQL and SQLAlchemy
- [x] Session 3: CRUD, Transactions, and Alembic
- [ ] Independent Implementation Practice
- [ ] Session 4: Layered Backend Architecture