# Expense Tracker — Implementation Learning Journal

This directory documents the incremental development of the Expense
Tracker API as part of the Backend Engineering 101 project.

## 1. Development Framework

Each feature follows a repeatable engineering workflow:

**Requirement → Logic → Code → Test → Document → Commit**

The objective is to translate business requirements into reliable,
testable, and maintainable backend implementations.

## 2. Implementation Progress

| Feature | Documentation | Status |
|---|---|---|
| 00 | [FastAPI Application Setup](00-fastapi-setup.md) | Complete |
| 01 | [Expense CRUD API](01-create-expense.md) | Complete |
| 02 | [PostgreSQL Integration](02-postgresql-integration.md) | Complete |

## 3. Current Application Capabilities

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

## 4. Latest Verified Results

| Metric | Result |
|---|---|
| Automated tests | 30 passed |
| Failed tests | 0 |
| Statement coverage | 93% |
| Migration revision | ecb9c0b04c1e |

## 5. Reference Learning Materials

The following documents are supplementary learning resources
from the original Backend Engineering 101 starter kit.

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

## 6. Reusable Resources

- [Implementation Template](TEMPLATE.md)
- [Test Matrix](TEST_MATRIX.md)

## 7. How to Document a New Feature

1. Define functional and nonfunctional requirements.
2. Identify affected application components.
3. Design the implementation logic.
4. Implement the feature.
5. Write and execute automated tests.
6. Record actual results and implementation evidence.
7. Document challenges, decisions, and lessons learned.
8. Commit and push the implementation and documentation.
9. Review and merge the pull request.

## 8. Repository Structure

```text
Expense_Tracker_Backend/
├── main.py
├── database.py
├── models.py
├── schemas.py
├── exceptions.py
├── alembic/
├── tests/
├── docs/
│   ├── implementation/
│   └── images/
├── requirements.txt
├── pytest.ini
├── alembic.ini
├── .env.example
└── README.md