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

## Development Progress

| Feature | Description | Status |
|---|---|---|
| 00 | FastAPI Application Setup | Complete |
| 01 | Expense CRUD API | Complete |
| 02 | PostgreSQL Integration | Complete |
| 03 | User Management and Authentication | Planned |

## Testing Results

![Tests](https://img.shields.io/badge/Tests-30%20Passed-brightgreen)
![Coverage](https://img.shields.io/badge/Coverage-93%25-brightgreen)

- Automated tests: 30 passed.
- Failed tests: 0.
- Overall statement coverage: 93%.
- Dedicated PostgreSQL test database.

## Implementation Documentation

Each feature follows the development workflow:

Requirement → Logic → Code → Test → Document → Commit

[View Implementation Journal](docs/implementation/README.md)
## API Endpoints

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | / | Welcome message |
| GET | /health | Health check |
| POST | /expenses/ | Create expense |
| GET | /expenses/ | Retrieve expenses |
| GET | /expenses/{id} | Retrieve expense by ID |
| PUT | /expenses/{id} | Update expense |
| DELETE | /expenses/{id} | Delete expense |

## Backend Architecture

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