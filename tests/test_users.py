import pytest

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from models import User


# =====================================================
# 1. VERIFY USERS TABLE EXISTS
# =====================================================

def test_users_table_exists(db_session):

    result = db_session.execute(
        text("SELECT to_regclass('public.users')")
    ).scalar_one()

    assert result == "users"


# =====================================================
# 2. CREATE USER
# =====================================================

def test_create_user(db_session, sample_user):

    user = User(**sample_user)

    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    assert user.id is not None
    assert user.email == sample_user["email"]
    assert user.password_hash == sample_user["password_hash"]


# =====================================================
# 3. RETRIEVE USER
# =====================================================

def test_retrieve_user(db_session, sample_user):

    user = User(**sample_user)

    db_session.add(user)
    db_session.commit()

    user_id = user.id

    db_session.expunge_all()

    retrieved_user = db_session.get(User, user_id)

    assert retrieved_user is not None
    assert retrieved_user.email == sample_user["email"]


# =====================================================
# 4. VERIFY DEFAULT VALUES
# =====================================================

def test_user_default_values(db_session, sample_user):

    user = User(**sample_user)

    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    assert user.id is not None
    assert user.is_active is True
    assert user.created_at is not None
    assert user.created_at.utcoffset() is not None


# =====================================================
# 5. DUPLICATE EMAIL CONSTRAINT
# =====================================================

def test_duplicate_email_rejected(db_session, sample_user):

    first_user = User(**sample_user)

    db_session.add(first_user)
    db_session.commit()

    duplicate_user = User(**sample_user)

    db_session.add(duplicate_user)

    with pytest.raises(IntegrityError):
        db_session.commit()

    db_session.rollback()

    users = db_session.scalars(
        select(User)
    ).all()

    assert len(users) == 1


# =====================================================
# 6. REQUIRED FIELD CONSTRAINTS
# =====================================================

@pytest.mark.parametrize(
    "field",
    ["email", "password_hash"]
)
def test_required_user_fields(
    db_session,
    sample_user,
    field
):

    sample_user[field] = None

    user = User(**sample_user)

    db_session.add(user)

    with pytest.raises(IntegrityError):
        db_session.commit()

    db_session.rollback()

    users = db_session.scalars(
        select(User)
    ).all()

    assert len(users) == 0


# =====================================================
# 7. INACTIVE USER
# =====================================================

def test_create_inactive_user(db_session, sample_user):

    user = User(
        **sample_user,
        is_active=False
    )

    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    assert user.is_active is False


# =====================================================
# 8. TRANSACTION ROLLBACK
# =====================================================

def test_user_transaction_rollback(
    db_session,
    sample_user
):

    user = User(**sample_user)

    db_session.add(user)
    db_session.flush()

    assert user.id is not None

    db_session.rollback()

    users = db_session.scalars(
        select(User)
    ).all()

    assert len(users) == 0


# =====================================================
# 9. TEST DATABASE ISOLATION
# =====================================================

def test_users_table_is_empty(db_session):

    users = db_session.scalars(
        select(User)
    ).all()

    assert len(users) == 0
