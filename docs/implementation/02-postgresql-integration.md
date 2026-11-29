# Feature 02 — PostgreSQL Integration

![Tests](https://img.shields.io/badge/Tests-30%20Passed-brightgreen)
![Coverage](https://img.shields.io/badge/Coverage-93%25-brightgreen)

## 1. Feature Overview

Feature 02 replaces the in-memory expense storage introduced in Feature 01 with persistent PostgreSQL storage. It introduces SQLAlchemy ORM, Alembic migrations, request-scoped database sessions, transaction management, centralized exception handling, and isolated integration testing.

| Metric | Result |
|---|---|
| Implementation | Complete |
| Automated tests | 30 passed |
| Statement coverage | 93% |
| Test execution time | 12.39 seconds |
| Previous feature | Feature 01 — Expense CRUD API |

## 2. Problem Statement

The previous Python list implementation lost records on application restart, generated IDs manually, and lacked database constraints, transactions, and schema versioning. PostgreSQL provides durable storage and a foundation for future user management and reporting.

## 3. Requirements

### Functional requirements

- Persist expenses and generate primary keys in PostgreSQL.
- Support create, read, update, and delete operations.
- Reject invalid requests and return 404 for missing resources.
- Roll back unsuccessful, uncommitted transactions.

### Nonfunctional requirements

| Requirement | Implementation |
|---|---|
| Reliability | Transactions and rollback |
| Maintainability | Separate database, model, schema, and exception modules |
| Integrity | Pydantic validation and database constraints |
| Security | Environment-based credentials and sanitized errors |
| Testability | Dedicated test database and dependency overrides |
| Reproducibility | Version-controlled Alembic migrations |

## 4. Architecture

Before Feature 02:

```text
Client → FastAPI → Endpoint → Python list
```

After Feature 02:

```mermaid
flowchart TD
    A[Client / Swagger UI] --> B[FastAPI]
    B --> C[Pydantic validation and endpoint]
    C --> D[SQLAlchemy Session]
    D --> E[SQLAlchemy Engine / Psycopg]
    E --> F[(PostgreSQL)]
    G[Alembic] --> F
    C --> H[Exception handlers]
```

| Component | Responsibility |
|---|---|
| FastAPI | Routing and HTTP request processing |
| Pydantic | Validation and serialization |
| SQLAlchemy ORM | Mapping Python objects to database records |
| Engine | Database connectivity and connection pooling |
| Session | ORM operations and transaction management |
| Psycopg | PostgreSQL driver |
| PostgreSQL | Persistent storage |
| Alembic | Schema migration management |
| Pytest / HTTPX | Automated API and database testing |
| pytest-cov | Statement coverage measurement |

## 5. Project Structure

Relevant Feature 02 files are shown below. Code excerpts in this guide illustrate the documented implementation; the repository source is authoritative.

```text
Expense_Tracker_Backend/
├── main.py
├── database.py
├── models.py
├── schemas.py
├── exceptions.py
├── alembic/
│   ├── env.py
│   └── versions/
│       └── ecb9c0b04c1e_create_expenses_table.py
├── tests/
│   ├── conftest.py
│   ├── test_database.py
│   ├── test_integration.py
│   ├── test_expenses.py
│   ├── test_transactions.py
│   └── test_exceptions.py
├── docs/
│   ├── implementation/
│   │   └── 02-postgresql-integration.md
│   └── images/
│       └── feature-02/
├── alembic.ini
├── pytest.ini
├── requirements.txt
├── .env.example
└── .gitignore
```

## 6. PostgreSQL Environment

PostgreSQL runs locally in Docker using the `backend101-postgres` container. Two separate databases support development and testing:

- `expense_db`: development data.
- `expense_test_db`: automated testing data.

```powershell
docker ps
docker exec backend101-postgres pg_isready -U expense_user -d expense_db
docker exec -it backend101-postgres psql -U expense_user -d expense_db
```

## 7. Environment Configuration

Database credentials are loaded from environment variables using python-dotenv. The `.env.example` file documents the required configuration with placeholders:

```dotenv
DATABASE_URL=postgresql+psycopg://USERNAME:PASSWORD@localhost:5432/expense_db
TEST_DATABASE_URL=postgresql+psycopg://USERNAME:PASSWORD@localhost:5432/expense_test_db
```

The actual `.env` file must remain outside version control. The connection URL specifies the dialect, driver, credentials, host, port, and target database.

## 8. Database Engine and Session Management

**Requirement:** Provide database connectivity and manage request-scoped resources.

**Implementation — `database.py`:**

```python
import os
from dotenv import load_dotenv
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

load_dotenv()
DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError("DATABASE_URL is not configured")

engine = create_engine(DATABASE_URL, pool_pre_ping=True, hide_parameters=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

class Base(DeclarativeBase):
    pass

def get_db():
    db = SessionLocal()
    try:
        yield db
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
```

The engine manages connectivity and pooled connections. `pool_pre_ping` checks connections before checkout; `hide_parameters` hides bound parameters in SQLAlchemy logging and error formatting. The session factory creates individual sessions. FastAPI injects a session into each database-backed request through `Depends(get_db)`. Write endpoints explicitly commit; the dependency rolls back on propagated exceptions and closes the session afterward.

## 9. SQLAlchemy ORM Model

**Requirement:** Define the relational schema and map expense objects to rows.

```python
from datetime import date
from decimal import Decimal
from sqlalchemy import CheckConstraint, Date, Integer, Numeric, String
from sqlalchemy.orm import Mapped, mapped_column
from database import Base

class Expense(Base):
    __tablename__ = "expenses"
    __table_args__ = (
        CheckConstraint("amount > 0", name="ck_expenses_amount_positive"),
    )
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    category: Mapped[str] = mapped_column(String(50), nullable=False)
    date: Mapped[date] = mapped_column(Date, nullable=False)
```

| Column | Type | Constraint |
|---|---|---|
| id | Integer | Primary key |
| name | VARCHAR(100) | NOT NULL |
| amount | NUMERIC(12,2) | NOT NULL, positive |
| category | VARCHAR(50) | NOT NULL |
| date | DATE | NOT NULL |

Decimal-based storage avoids binary floating-point representation issues for monetary values. Identical expense details are allowed because separate transactions can have identical values.

## 10. Database Migrations

**Requirement:** Manage schema changes through version-controlled revisions.

Alembic imports the model metadata in `alembic/env.py`:

```python
from database import Base, engine
import models

target_metadata = Base.metadata
```

The migration workflow used during development was:

```powershell
python -m alembic init alembic
python -m alembic revision --autogenerate -m "create expenses table"
python -m alembic upgrade head --sql
python -m alembic upgrade head
python -m alembic current
python -m alembic check
```

Initial revision: `ecb9c0b04c1e_create_expenses_table.py`.

The initial migration was applied successfully; `alembic current` reported `ecb9c0b04c1e (head)`. Run `python -m alembic check` before merging to verify model/schema consistency. Alembic's comparison does not detect every possible schema difference. Existing installations should apply the committed migrations rather than initialize Alembic again.

## 11. Pydantic Schemas

**Requirement:** Validate incoming requests and serialize ORM objects.

```python
from datetime import date
from decimal import Decimal
from pydantic import BaseModel, ConfigDict, Field

class ExpenseBase(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=12, decimal_places=2)
    category: str = Field(min_length=1, max_length=50)
    date: date

class ExpenseCreate(ExpenseBase):
    pass

class ExpenseUpdate(ExpenseBase):
    pass

class ExpenseResponse(ExpenseBase):
    id: int
    model_config = ConfigDict(from_attributes=True)
```

Request schemas define accepted data; the ORM model defines persistence; the response schema controls serialization. `from_attributes=True` enables serialization of ORM objects. PUT requires a complete expense payload.

## 12. Database-Backed CRUD

| Method | Endpoint | Success status |
|---|---|---|
| POST | `/expenses/` | 201 |
| GET | `/expenses/` | 200 |
| GET | `/expenses/{expense_id}` | 200 |
| PUT | `/expenses/{expense_id}` | 200 |
| DELETE | `/expenses/{expense_id}` | 204 |
| GET | `/health` | 200 |

### Create

Validate input, construct an ORM object, add it to the session, commit, refresh, and return it.

```python
@app.post("/expenses/", response_model=ExpenseResponse, status_code=201)
def create_expense(expense: ExpenseCreate, db: Session = Depends(get_db)):
    new_expense = Expense(**expense.model_dump())
    db.add(new_expense)
    db.commit()
    db.refresh(new_expense)
    return new_expense
```

### Read all and read one

```python
@app.get("/expenses/", response_model=list[ExpenseResponse], status_code=200)
def get_expenses(db: Session = Depends(get_db)):
    return db.scalars(select(Expense).order_by(Expense.id)).all()

@app.get("/expenses/{expense_id}", response_model=ExpenseResponse, status_code=200)
def get_expense(expense_id: int, db: Session = Depends(get_db)):
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    return expense
```

### Update

```python
@app.put("/expenses/{expense_id}", response_model=ExpenseResponse, status_code=200)
def update_expense(expense_id: int, updated_data: ExpenseUpdate, db: Session = Depends(get_db)):
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    expense.name = updated_data.name
    expense.amount = updated_data.amount
    expense.category = updated_data.category
    expense.date = updated_data.date
    db.commit()
    db.refresh(expense)
    return expense
```

### Delete and health check

```python
@app.delete("/expenses/{expense_id}", status_code=204)
def delete_expense(expense_id: int, db: Session = Depends(get_db)):
    expense = db.get(Expense, expense_id)
    if expense is None:
        raise HTTPException(status_code=404, detail="Expense not found")
    db.delete(expense)
    db.commit()
    return Response(status_code=204)

@app.get("/health", status_code=200)
def health_check():
    return {"status": "ok"}
```

The health endpoint checks application responsiveness, not database readiness.

## 13. Transaction Management

| Operation | Purpose |
|---|---|
| add | Register an object with the session |
| flush | Send pending changes without committing |
| commit | Flush and commit the transaction |
| refresh | Reload object attributes from the database |
| rollback | Reverse uncommitted changes |
| close | Release session resources |

A manual rollback experiment inserted a valid expense using `flush()`, then attempted to commit an invalid expense in the same transaction. PostgreSQL rejected the invalid amount and rollback removed the uncommitted valid expense as well.

```text
Valid expense flushed successfully
Database constraint violation detected
Transaction rolled back successfully
Database session closed
Persisted test expenses: 0
Rollback test passed
```

This demonstrates atomicity. Rollback cannot undo changes that have already been committed.

## 14. Centralized Exception Handling

`exceptions.py` registers application-wide handlers using `@app.exception_handler(...)`. The handlers log sanitized messages and return JSON responses. Registration occurs after application initialization:

```python
from exceptions import register_exception_handlers
register_exception_handlers(app)
```

| Exception | HTTP status | Response detail |
|---|---|---|
| IntegrityError | 409 | Database integrity conflict |
| OperationalError | 503 | Database temporarily unavailable |
| TimeoutError | 503 | Database temporarily unavailable |
| SQLAlchemyError | 500 | Internal database error |
| HTTPException for missing expense | 404 | Expense not found |
| Request validation error | 422 | Validation details |

The session dependency handles rollback; the exception handlers translate failures into HTTP responses. These are separate responsibilities.

During manual outage testing, stopping the PostgreSQL container produced HTTP 503 on `GET /expenses/`. After restarting the container, subsequent requests returned HTTP 200. Automated exception tests simulate these error classes without stopping the database.

## 15. Testing Architecture

```mermaid
flowchart TD
    A[Pytest] --> B[FastAPI TestClient]
    B --> C[Dependency override]
    C --> D[Test session]
    D --> E[(expense_test_db)]
    F[Normal API client] --> G[Original get_db]
    G --> H[(expense_db)]
```

The test database uses the same Alembic-managed schema as development. Test fixtures verify the target database name before destructive cleanup.

| Fixture | Scope | Responsibility |
|---|---|---|
| test_engine | Session | Manage test engine |
| clean_database | Function | Clear test records before and after each test |
| db_session | Function | Independent database verification |
| client | Function | TestClient with overridden dependency |
| sample_expense | Function | Fresh valid request payload |

Cleanup uses `TRUNCATE TABLE expenses RESTART IDENTITY` only in the dedicated test database. The dependency override is registered and removed for each test:

```python
app.dependency_overrides[get_db] = override_get_db
# Execute test
app.dependency_overrides.pop(get_db, None)
```

Tests follow Arrange, Act, Assert and verify both HTTP responses and actual database state.

## 16. Automated Test Results

| Category | Tests | Passed |
|---|---:|---:|
| Database infrastructure | 3 | 3 |
| CRUD and validation | 16 | 16 |
| API integration | 3 | 3 |
| Transactions | 3 | 3 |
| Exceptions and health | 5 | 5 |
| **Total** | **30** | **30** |

CRUD tests cover creation, empty and populated collections, retrieval, updates, deletion, missing resources, negative and zero amounts, empty names, invalid dates, excessive decimal precision, missing fields, and invalid updates. Transaction tests cover database constraints, atomicity, and session recovery. Exception tests verify all four database error mappings and the health endpoint.

## 17. Regression Testing and Coverage

```ini
[pytest]
testpaths = tests
python_files = test_*.py
python_functions = test_*
addopts = -ra
```

```powershell
python -m pytest -v
python -m pytest --cov=main --cov=database --cov=models --cov=schemas --cov=exceptions --cov-report=term-missing -v
```

Verified output:

```text
Name            Stmts   Miss  Cover   Missing
---------------------------------------------
database.py        20      8    60%   17, 57-75
exceptions.py      22      0   100%
main.py            50      0   100%
models.py          13      0   100%
schemas.py         13      0   100%
---------------------------------------------
TOTAL             118      8    93%
30 passed in 12.39s
```

Overall statement coverage exceeded the initial 80% target. The original `get_db()` lifecycle is not fully exercised because integration tests override it. Statement coverage does not guarantee exhaustive behavioral coverage.

## 18. Implementation Challenges

| Challenge | Resolution |
|---|---|
| Incorrect Docker container name | Identified the existing container |
| Existing table without migration history | Recreated the local table using the initial migration |
| Incorrect test connection URL | Corrected the target database name |
| Missing exception module or fixture | Completed and saved the relevant modules |
| Database outage | Centralized HTTP 503 handling and verified recovery |
| Committed test records | Introduced dedicated database cleanup fixtures |
| Partial database coverage | Documented the original dependency coverage gap |

## 19. Running the Application

Activate the virtual environment, install dependencies, and configure `.env` using `.env.example` if a local configuration does not already exist.

```powershell
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
docker start backend101-postgres
python -m alembic upgrade head
python -m uvicorn main:app --reload
```

Swagger UI: `http://127.0.0.1:8000/docs`.

Example POST payload:

```json
{
  "name": "Groceries",
  "amount": "75.50",
  "category": "Food",
  "date": "2026-11-26"
}
```

Before running tests, create `expense_test_db` if it does not exist, configure `TEST_DATABASE_URL`, and apply migrations to that database. In PowerShell, temporarily select the test database for Alembic and restore the previous environment afterward:

```powershell
$previousUrl = $env:DATABASE_URL
try {
    $env:DATABASE_URL = python -c "from dotenv import dotenv_values; print(dotenv_values('.env')['TEST_DATABASE_URL'])"
    python -c "from database import engine; assert engine.url.database == 'expense_test_db'"
    if ($LASTEXITCODE -ne 0) { throw 'Incorrect test database' }
    python -m alembic upgrade head
    if ($LASTEXITCODE -ne 0) { throw 'Test migration failed' }
} finally {
    if ($null -eq $previousUrl) { Remove-Item Env:DATABASE_URL -ErrorAction SilentlyContinue }
    else { $env:DATABASE_URL = $previousUrl }
}
python -m pytest -v
```

## 20. Testing Evidence

### 20.1 PostgreSQL Connection

Running container, PostgreSQL readiness, and development database connectivity.

![PostgreSQL Connection](../images/feature-02/postgresql-connection.png)

### 20.2 PostgreSQL Schema

Expense table columns, primary key, and database constraints.

![PostgreSQL Schema](../images/feature-02/postgresql-schema.png)

### 20.3 Alembic Migration

Migration revision and database migration status.

![Alembic Migration](../images/feature-02/alembic-migration.png)

### 20.4 Create Expense Through Swagger

Verification of the database-backed POST endpoint through Swagger UI.

![Create Expense](../images/feature-02/swagger-create-expense.png)

### 20.5 PostgreSQL Persistent Records

Expense records stored in the PostgreSQL development database.

![PostgreSQL Records](../images/feature-02/postgresql-records.png)

### 20.6 Transaction Rollback

Tests for constraints, transaction atomicity, and session recovery.

![Transaction Rollback](../images/feature-02/transaction-rollback.png)

### 20.7 Test Database Isolation

Separate development and test database configuration.

![Test Database Isolation](../images/feature-02/test-database-isolation.png)

### 20.8 Code Coverage

Verified regression results: 30 passing tests and 93% statement coverage. The latest reported run took 12.39 seconds; execution time can vary between runs.

![Coverage Report](../images/feature-02/coverage-report.png)

## 21. Lessons Learned

- Persistent storage separates application state from process memory.
- Engines manage connectivity; sessions manage ORM objects and transactions.
- ORM models, Pydantic schemas, and migration files have different responsibilities.
- Flush is not commit; rollback reverses uncommitted changes.
- Centralized exception handling separates HTTP error translation from business operations.
- Dependency injection and fixtures make infrastructure replaceable during testing.
- Integration tests should verify database state, not only HTTP status codes.
- Regression tests and coverage reports help identify unintended changes and testing gaps.

## 22. Limitations and Future Improvements

Authentication, authorization, user-specific ownership, pagination, filtering, and idempotency are deferred. The project retains a flat module structure. Development and test databases share a PostgreSQL server, and cleanup assumes sequential execution. Automated exception tests simulate failures, and the original session dependency is not fully covered. The health endpoint does not check database readiness. Exception mappings are simplified, and a failure after commit cannot be reversed by rollback.

Future features may introduce user management, password hashing, JWT authentication, reporting, caching, background tasks, Docker Compose, CI/CD, and cloud deployment.

## 23. Definition of Done

- [x] PostgreSQL persistence and ORM model implemented.
- [x] Initial Alembic migration applied.
- [x] Database-backed CRUD and Pydantic schemas implemented.
- [x] Transaction rollback and centralized exception handling implemented.
- [x] Dedicated test database, fixtures, and dependency overrides implemented.
- [x] All 30 automated tests passed.
- [x] Achieved 93% statement coverage.
- [x] Dependencies updated and pip consistency verified.
- [ ] Final migration consistency and Git credential checks verified.
- [x] Eight screenshot filenames confirmed in Git.
- [ ] Verify all eight images render in Markdown preview.
- [x] Application implementation, tests, and screenshots committed and pushed.
- [ ] Final documentation committed and pushed.
- [ ] Pull request reviewed and merged into `main`.

## 24. Conclusion

Feature 02 establishes persistent relational storage, reliable transaction handling, version-controlled schema evolution, and repeatable database integration testing. The verified results provide a foundation for Feature 03 — User Management and Authentication.
