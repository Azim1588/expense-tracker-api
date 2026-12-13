"""Temporary experiment for malformed password hash behavior."""

from argon2 import PasswordHasher

from security import hash_password, verify_password


password = "Backend101-Demo!"

hasher = PasswordHasher()

valid_hash = hash_password(password)

test_cases = {
    "Valid hash": valid_hash,
    "Empty hash": "",
    "Plain invalid string": "invalid-hash",
    "Algorithm identifier only": "$argon2id$",
    "Missing hash components": "$argon2id$v=19",
    "Invalid salt and hash": (
        "$argon2id$v=19$m=65536,t=3,p=4$invalid$invalid"
    ),
    "Truncated valid hash": valid_hash[:40],
    "Unsupported algorithm": valid_hash.replace(
        "$argon2id$",
        "$unknown$",
    ),
}


for name, stored_hash in test_cases.items():

    print("=" * 60)
    print(f"Test case: {name}")

    # Experiment 1: Direct Argon2 behavior
    try:
        result = hasher.verify(stored_hash, password)
        print(f"Argon2 result: {result}")

    except Exception as error:
        print(f"Argon2 exception: {type(error).__name__}")
        print(f"Exception message: {error}")

    # Experiment 2: Security module behavior
    try:
        result = verify_password(password, stored_hash)
        print(f"Security module result: {result}")

    except Exception as error:
        print(f"Security module exception: {type(error).__name__}")
        print(f"Exception message: {error}")