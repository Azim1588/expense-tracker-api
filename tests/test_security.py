"""Unit tests for password security utilities."""

from unittest.mock import patch

import pytest

from argon2 import PasswordHasher, extract_parameters
from argon2.exceptions import (
    HashingError,
    InvalidHashError,
    VerificationError,
)
from argon2.low_level import Type

from security import (
    hash_password,
    verify_password,
    needs_rehash,
)


# =====================================================
# 1. Test Fixtures
# =====================================================

@pytest.fixture
def sample_password():
    """Provide a sample plaintext password."""
    return "Backend101-Demo!"


@pytest.fixture
def sample_password_hash(sample_password):
    """Provide a valid Argon2id password hash."""
    return hash_password(sample_password)


@pytest.fixture
def legacy_password_hash(sample_password):
    """Provide a password hash using legacy Argon2id parameters."""

    legacy_hasher = PasswordHasher(
        time_cost=2,
        memory_cost=32768,
        parallelism=2,
        hash_len=32,
        salt_len=16,
        type=Type.ID,
    )

    return legacy_hasher.hash(sample_password)


# =====================================================
# 2. Password Hashing Tests
# =====================================================

def test_hash_password_returns_string(sample_password):
    """Password hashing should return a string."""

    password_hash = hash_password(sample_password)

    assert isinstance(password_hash, str)


def test_hash_password_differs_from_plaintext(sample_password):
    """The generated hash must differ from the plaintext password."""

    password_hash = hash_password(sample_password)

    assert password_hash != sample_password


def test_hash_password_uses_argon2id(sample_password_hash):
    """Password hashes should use the Argon2id algorithm."""

    assert sample_password_hash.startswith("$argon2id$")


def test_hash_password_generates_unique_hashes(sample_password):
    """Hashing the same password twice should produce different hashes."""

    first_hash = hash_password(sample_password)
    second_hash = hash_password(sample_password)

    assert first_hash != second_hash


def test_hash_password_supports_unicode():
    """Password hashing should support Unicode characters."""

    password = "Secure-مرحبا-密码-🔐"

    password_hash = hash_password(password)

    assert isinstance(password_hash, str)
    assert verify_password(password, password_hash) is True


def test_hash_password_uses_expected_parameters(sample_password_hash):
    """Generated hashes should match the configured security policy."""

    parameters = extract_parameters(sample_password_hash)

    assert parameters.type == Type.ID
    assert parameters.memory_cost == 65536
    assert parameters.time_cost == 3
    assert parameters.parallelism == 4
    assert parameters.salt_len == 16
    assert parameters.hash_len == 32


# =====================================================
# 3. Password Verification Tests
# =====================================================

def test_verify_password_accepts_correct_password(
    sample_password,
    sample_password_hash,
):
    """A correct password should be successfully verified."""

    result = verify_password(
        sample_password,
        sample_password_hash,
    )

    assert result is True


def test_verify_password_rejects_incorrect_password(
    sample_password_hash,
):
    """An incorrect password should be rejected."""

    result = verify_password(
        "IncorrectPassword!",
        sample_password_hash,
    )

    assert result is False


def test_verify_password_is_case_sensitive(
    sample_password,
    sample_password_hash,
):
    """Password verification should be case-sensitive."""

    modified_password = sample_password.lower()

    result = verify_password(
        modified_password,
        sample_password_hash,
    )

    assert result is False


@pytest.mark.parametrize(
    "invalid_hash",
    [
        "",
        "invalid-hash",
        "not-a-password-hash",
    ],
)
def test_verify_password_rejects_invalid_hashes(
    sample_password,
    invalid_hash,
):
    """Invalid stored password hashes should be rejected."""

    result = verify_password(
        sample_password,
        invalid_hash,
    )

    assert result is False


def test_verify_password_accepts_unicode_password():
    """Unicode passwords should be verified correctly."""

    password = "Secure-مرحبا-密码-🔐"

    password_hash = hash_password(password)

    assert verify_password(password, password_hash) is True
    assert verify_password(password + "X", password_hash) is False


def test_verify_password_preserves_whitespace():
    """Password verification must preserve whitespace."""

    password = "  Backend101-Demo!  "

    password_hash = hash_password(password)

    assert verify_password(password, password_hash) is True

    assert verify_password(
        password.strip(),
        password_hash,
    ) is False


# =====================================================
# 4. Password Rehash Detection Tests
# =====================================================

def test_needs_rehash_returns_false_for_current_hash(
    sample_password_hash,
):
    """Hashes using current parameters should not require rehashing."""

    result = needs_rehash(sample_password_hash)

    assert result is False


def test_needs_rehash_returns_true_for_legacy_hash(
    legacy_password_hash,
):
    """Hashes using legacy parameters should require rehashing."""

    result = needs_rehash(legacy_password_hash)

    assert result is True


def test_verify_password_accepts_legacy_hash(
    sample_password,
    legacy_password_hash,
):
    """Legacy password hashes should remain verifiable."""

    result = verify_password(
        sample_password,
        legacy_password_hash,
    )

    assert result is True


def test_needs_rehash_raises_error_for_invalid_hash():
    """Invalid hashes should raise InvalidHashError."""

    with pytest.raises(InvalidHashError):
        needs_rehash("invalid-hash")


def test_password_hash_upgrade_workflow(
    sample_password,
    legacy_password_hash,
):
    """A legacy password hash should be successfully upgraded."""

    # Arrange
    assert verify_password(
        sample_password,
        legacy_password_hash,
    ) is True

    assert needs_rehash(legacy_password_hash) is True

    # Act
    upgraded_hash = hash_password(sample_password)

    # Assert
    assert upgraded_hash != legacy_password_hash

    assert needs_rehash(upgraded_hash) is False

    assert verify_password(
        sample_password,
        upgraded_hash,
    ) is True

    assert verify_password(
        "IncorrectPassword!",
        upgraded_hash,
    ) is False


# =====================================================
# 5. Malformed Password Hash Tests
# =====================================================

@pytest.mark.parametrize(
    "malformed_hash",
    [
        "$argon2id$",
        "$argon2id$v=19",
        "$argon2id$v=19$m=65536,t=3,p=4$invalid$invalid",
    ],
    ids=[
        "algorithm-only",
        "missing-components",
        "invalid-salt-and-hash",
    ],
)
def test_verify_password_propagates_malformed_hash_error(
    sample_password,
    malformed_hash,
):
    """Recognizable but corrupted hashes should raise VerificationError."""

    with pytest.raises(VerificationError) as exc_info:
        verify_password(
            sample_password,
            malformed_hash,
        )

    assert type(exc_info.value) is VerificationError


def test_verify_password_propagates_truncated_hash_error(
    sample_password,
    sample_password_hash,
):
    """A truncated Argon2 hash should raise VerificationError."""

    truncated_hash = sample_password_hash[:40]

    with pytest.raises(VerificationError) as exc_info:
        verify_password(
            sample_password,
            truncated_hash,
        )

    assert type(exc_info.value) is VerificationError


def test_verify_password_rejects_unsupported_algorithm(
    sample_password,
    sample_password_hash,
):
    """An unrecognized hashing algorithm should be rejected."""

    unsupported_hash = sample_password_hash.replace(
        "$argon2id$",
        "$unknown$",
    )

    result = verify_password(
        sample_password,
        unsupported_hash,
    )

    assert result is False


# =====================================================
# 6. Dependency Failure Simulation Tests
# =====================================================

def test_hash_password_propagates_hashing_error(
    sample_password,
):
    """Unexpected hashing failures should propagate."""

    with patch("security._password_hasher") as mock_hasher:

        mock_hasher.hash.side_effect = HashingError(
            "Simulated hashing failure"
        )

        with pytest.raises(HashingError):
            hash_password(sample_password)

        mock_hasher.hash.assert_called_once_with(
            sample_password
        )


def test_verify_password_propagates_verification_error(
    sample_password,
    sample_password_hash,
):
    """Unexpected verification failures should propagate."""

    with patch("security._password_hasher") as mock_hasher:

        mock_hasher.verify.side_effect = VerificationError(
            "Simulated verification failure"
        )

        with pytest.raises(VerificationError):
            verify_password(
                sample_password,
                sample_password_hash,
            )

        mock_hasher.verify.assert_called_once_with(
            sample_password_hash,
            sample_password,
        )


def test_verify_password_propagates_runtime_error(
    sample_password,
    sample_password_hash,
):
    """Unexpected runtime failures should not be swallowed."""

    with patch("security._password_hasher") as mock_hasher:

        mock_hasher.verify.side_effect = RuntimeError(
            "Simulated unexpected runtime failure"
        )

        with pytest.raises(RuntimeError):
            verify_password(
                sample_password,
                sample_password_hash,
            )

        mock_hasher.verify.assert_called_once_with(
            sample_password_hash,
            sample_password,
        )


def test_needs_rehash_propagates_runtime_error(
    sample_password_hash,
):
    """Unexpected rehash detection failures should propagate."""

    with patch("security._password_hasher") as mock_hasher:

        mock_hasher.check_needs_rehash.side_effect = RuntimeError(
            "Simulated rehash detection failure"
        )

        with pytest.raises(RuntimeError):
            needs_rehash(sample_password_hash)

        mock_hasher.check_needs_rehash.assert_called_once_with(
            sample_password_hash
        )