"""Password security utilities for user authentication."""

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from argon2.low_level import Type


_password_hasher = PasswordHasher(
    time_cost=3,
    memory_cost=65536,
    parallelism=4,
    hash_len=32,
    salt_len=16,
    type=Type.ID,
)


def hash_password(password: str) -> str:
    """Generate a securely salted Argon2id password hash."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored password hash.

    Returns:
        True if the password matches the stored hash.
        False if the password does not match or the hash is unrecognized.

    Raises:
        VerificationError: If another verification failure occurs,
            including certain malformed or corrupted Argon2 hashes.
        Other unexpected library exceptions may also propagate.
    """
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def needs_rehash(password_hash: str) -> bool:
    """Check whether a password hash uses outdated hashing parameters."""
    return _password_hasher.check_needs_rehash(password_hash)