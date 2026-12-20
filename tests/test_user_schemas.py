import pytest
from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
from pydantic import SecretStr, ValidationError
from sqlalchemy import inspect

from models import User
from schemas import UserCreate, UserResponse
from security import hash_password, needs_rehash, verify_password


SYNTHETIC_PASSWORD = "example secure password"


def construct_ascii_email(length):
    local_part = "a" * 64
    domain_length = length - len(local_part) - 1

    label_count = 1
    while (label_count * 63) + (label_count - 1) < domain_length:
        label_count += 1

    labels = []
    remaining = domain_length

    for index in range(label_count):
        remaining_after_dot = remaining
        if index < label_count - 1:
            remaining_after_dot -= 1

        label_length = min(63, remaining_after_dot)
        labels.append("a" * label_length)
        remaining -= label_length

        if index < label_count - 1:
            remaining -= 1

    domain = ".".join(labels)
    test_email = local_part + "@" + domain

    assert len(test_email) == length
    assert len(local_part) <= 64
    assert all(1 <= len(label) <= 63 for label in domain.split("."))

    return test_email


def assert_rejected_email(test_input, expected_error):
    payload = {"password": SYNTHETIC_PASSWORD}
    payload["email"] = test_input

    with pytest.raises(ValidationError) as exc_info:
        UserCreate.model_validate(payload)

    errors = exc_info.value.errors(
        include_input=False,
        include_context=False,
        include_url=False,
    )

    assert len(errors) == 1
    assert errors[0]["loc"] == ("email",)
    assert errors[0]["type"] == expected_error


class TestUserCreateEmail:

    def test_email_001_missing_email(self):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "password": SYNTHETIC_PASSWORD,
            })

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )

        assert len(errors) == 1
        assert errors[0]["loc"] == ("email",)
        assert errors[0]["type"] == "missing"

    @pytest.mark.parametrize(
        ("test_input", "expected_error"),
        [
            pytest.param(None, "null_not_allowed", id="EMAIL-UT-002"),
            pytest.param(123, "invalid_type", id="EMAIL-UT-003"),
            pytest.param(True, "invalid_type", id="EMAIL-UT-004"),
            pytest.param(b"user@example.com", "invalid_type", id="EMAIL-UT-005"),
            pytest.param(["user@example.com"], "invalid_type", id="EMAIL-UT-006"),
            pytest.param({"email": "user@example.com"}, "invalid_type", id="EMAIL-UT-007"),
            pytest.param(1.5, "invalid_type", id="EMAIL-UT-008"),
        ],
    )
    def test_strict_types(self, test_input, expected_error):
        assert_rejected_email(test_input, expected_error)

    @pytest.mark.parametrize(
        ("test_input", "expected_error"),
        [
            pytest.param("", "value_error", id="EMAIL-UT-009"),
            pytest.param("   ", "value_error", id="EMAIL-UT-010"),
            pytest.param("invalid-email", "value_error", id="EMAIL-UT-011"),
            pytest.param("user@", "value_error", id="EMAIL-UT-012"),
            pytest.param("@example.com", "value_error", id="EMAIL-UT-013"),
            pytest.param("user@@example.com", "value_error", id="EMAIL-UT-014"),
            pytest.param("user name@example.com", "value_error", id="EMAIL-UT-015"),
            pytest.param("Example User <user@example.com>", "invalid_email", id="EMAIL-UT-016"),
        ],
    )
    def test_invalid_email_formats(self, test_input, expected_error):
        assert_rejected_email(test_input, expected_error)

    @pytest.mark.parametrize(
        ("test_input", "expected_email"),
        [
            pytest.param("user@example.com", "user@example.com", id="EMAIL-UT-017"),
            pytest.param("USER@example.com", "user@example.com", id="EMAIL-UT-018"),
            pytest.param("user@EXAMPLE.COM", "user@example.com", id="EMAIL-UT-019"),
            pytest.param("USER@EXAMPLE.COM", "user@example.com", id="EMAIL-UT-020"),
            pytest.param("  user@example.com  ", "user@example.com", id="EMAIL-UT-021"),
            pytest.param("  USER@EXAMPLE.COM  ", "user@example.com", id="EMAIL-UT-022"),
            pytest.param("\t\nuser@example.com\r\n", "user@example.com", id="EMAIL-UT-023"),
        ],
    )
    def test_normalized_email(self, test_input, expected_email):
        result = UserCreate.model_validate({
            "email": test_input,
            "password": SYNTHETIC_PASSWORD,
        })

        assert isinstance(result.email, str)
        assert result.email == expected_email

    @pytest.mark.parametrize(
        "length",
        [
            pytest.param(253, id="EMAIL-UT-024"),
            pytest.param(254, id="EMAIL-UT-025"),
        ],
    )
    def test_email_length_boundaries_accepted(self, length):
        test_input = construct_ascii_email(length)

        assert len(test_input) == length

        result = UserCreate.model_validate({
            "email": test_input,
            "password": SYNTHETIC_PASSWORD,
        })

        assert isinstance(result.email, str)
        assert len(result.email) == length
        assert result.email == test_input

    @pytest.mark.parametrize(
        ("length", "expected_error"),
        [
            pytest.param(255, "value_error", id="EMAIL-UT-026"),
            pytest.param(256, "value_error", id="EMAIL-UT-027"),
        ],
    )
    def test_email_length_boundaries_rejected(self, length, expected_error):
        test_input = construct_ascii_email(length)

        assert len(test_input) == length

        assert_rejected_email(test_input, expected_error)

    def test_email_028_trimming_to_254_characters(self):
        normalized_email = construct_ascii_email(254)
        raw_email = "  " + normalized_email + "  "

        assert len(raw_email) == 258
        assert len(normalized_email) == 254

        result = UserCreate.model_validate({
            "email": raw_email,
            "password": SYNTHETIC_PASSWORD,
        })

        assert isinstance(result.email, str)
        assert len(result.email) == 254
        assert result.email == normalized_email

    @pytest.mark.parametrize(
        ("test_input", "expected_email"),
        [
            pytest.param("JOSÉ@example.com", "josé@example.com", id="EMAIL-UT-029"),
            pytest.param("jose\u0301@example.com", "josé@example.com", id="EMAIL-UT-030"),
            pytest.param("user@xn--bcher-kva.de", "user@bücher.de", id="EMAIL-UT-031"),
            pytest.param("user@bücher.de", "user@bücher.de", id="EMAIL-UT-032"),
        ],
    )
    def test_internationalized_email(self, test_input, expected_email):
        result = UserCreate.model_validate({
            "email": test_input,
            "password": SYNTHETIC_PASSWORD,
        })

        assert isinstance(result.email, str)
        assert result.email == expected_email


def assert_rejected_password(test_input, expected_error):
    payload = {
        "email": "user@example.com",
        "password": test_input,
    }

    with pytest.raises(ValidationError) as exc_info:
        UserCreate.model_validate(payload)

    errors = exc_info.value.errors(
        include_input=False,
        include_context=False,
        include_url=False,
    )

    assert len(errors) == 1
    assert errors[0]["loc"] == ("password",)
    assert errors[0]["type"] == expected_error


def assert_accepted_password(test_input):
    result = UserCreate.model_validate({
        "email": "user@example.com",
        "password": test_input,
    })

    assert isinstance(result.password, SecretStr)
    assert result.password.get_secret_value() == test_input
    assert len(result.password.get_secret_value()) == len(test_input)

    return result.password.get_secret_value()


class TestUserCreatePassword:

    def test_password_001_missing_password(self):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
            })

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )

        assert len(errors) == 1
        assert errors[0]["loc"] == ("password",)
        assert errors[0]["type"] == "missing"

    @pytest.mark.parametrize(
        ("test_input", "expected_error"),
        [
            pytest.param(None, "null_not_allowed", id="PASS-UT-002"),
            pytest.param(123, "invalid_type", id="PASS-UT-003"),
            pytest.param(1.5, "invalid_type", id="PASS-UT-004"),
            pytest.param(True, "invalid_type", id="PASS-UT-005"),
            pytest.param(b"example secure password", "invalid_type", id="PASS-UT-006"),
            pytest.param(bytearray(b"example secure password"), "invalid_type", id="PASS-UT-007"),
            pytest.param(["example secure password"], "invalid_type", id="PASS-UT-008"),
            pytest.param({"password": "example secure password"}, "invalid_type", id="PASS-UT-009"),
            pytest.param(SecretStr("example secure password"), "invalid_type", id="PASS-UT-010"),
        ],
    )
    def test_required_fields_and_strict_types(self, test_input, expected_error):
        assert_rejected_password(test_input, expected_error)

    @pytest.mark.parametrize(
        ("length", "expected_error"),
        [
            pytest.param(0, "too_short", id="PASS-UT-011"),
            pytest.param(1, "too_short", id="PASS-UT-012"),
            pytest.param(14, "too_short", id="PASS-UT-013"),
            pytest.param(129, "too_long", id="PASS-UT-018"),
            pytest.param(256, "too_long", id="PASS-UT-019"),
        ],
    )
    def test_password_length_rejected(self, length, expected_error):
        test_input = "a" * length
        assert len(test_input) == length
        assert_rejected_password(test_input, expected_error)

    @pytest.mark.parametrize(
        "length",
        [
            pytest.param(15, id="PASS-UT-014"),
            pytest.param(16, id="PASS-UT-015"),
            pytest.param(127, id="PASS-UT-016"),
            pytest.param(128, id="PASS-UT-017"),
        ],
    )
    def test_password_length_accepted(self, length):
        test_input = "a" * length
        assert len(test_input) == length
        assert_accepted_password(test_input)

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("MiXeD Case Password", id="PASS-UT-020"),
            pytest.param(" leading space password", id="PASS-UT-021"),
            pytest.param("trailing space password ", id="PASS-UT-022"),
            pytest.param("  both whitespace  ", id="PASS-UT-023"),
            pytest.param("password with internal spaces", id="PASS-UT-024"),
            pytest.param("password\twith\ttabs", id="PASS-UT-025"),
            pytest.param("password\nwith\nnewlines", id="PASS-UT-026"),
            pytest.param("password\rwith\rreturns", id="PASS-UT-027"),
        ],
    )
    def test_password_preservation(self, test_input):
        assert_accepted_password(test_input)

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("\u0627\u0628\u062c\u062f\u0647\u0648\u0632\u062d\u0637\u064a\u0643\u0644\u0645\u0646\u0647", id="PASS-UT-028"),
            pytest.param("\u4f60" * 15, id="PASS-UT-029"),
            pytest.param("caf\u00e9" * 3 + "xyz", id="PASS-UT-030"),
            pytest.param("\U0001f600" * 15, id="PASS-UT-031"),
            pytest.param("caf\u00e9 password text", id="PASS-UT-032"),
            pytest.param("cafe\u0301 password text", id="PASS-UT-033"),
        ],
    )
    def test_unicode_password_preservation(self, test_input):
        assert_accepted_password(test_input)
        test_input.encode("utf-8")
        if test_input == "cafe\u0301 password text":
            assert test_input != "caf\u00e9 password text"

    @pytest.mark.parametrize(
        ("length", "expected_error"),
        [
            pytest.param(14, "too_short", id="PASS-UT-034"),
            pytest.param(129, "too_long", id="PASS-UT-037"),
        ],
    )
    def test_emoji_length_rejected(self, length, expected_error):
        test_input = "\U0001f600" * length
        assert len(test_input) == length
        assert_rejected_password(test_input, expected_error)

    @pytest.mark.parametrize(
        "length",
        [
            pytest.param(15, id="PASS-UT-035"),
            pytest.param(128, id="PASS-UT-036"),
        ],
    )
    def test_emoji_length_accepted(self, length):
        test_input = "\U0001f600" * length
        assert len(test_input) == length
        if length == 128:
            assert len(test_input.encode("utf-8")) == 512
        assert_accepted_password(test_input)

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("a" * 15 + "\ud800", id="PASS-UT-038"),
            pytest.param("a" * 15 + "\udc00", id="PASS-UT-039"),
            pytest.param("a" * 15 + "\ud83d\ude00", id="PASS-UT-040"),
        ],
    )
    def test_malformed_unicode_rejected(self, test_input):
        assert 15 <= len(test_input) <= 128
        assert_rejected_password(test_input, "invalid_value")

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("a" * 15 + "\U0001f600", id="PASS-UT-041"),
        ],
    )
    def test_valid_supplementary_character_accepted(self, test_input):
        assert len(test_input) == 16
        preserved = assert_accepted_password(test_input)
        preserved.encode("utf-8")

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("a" * 15, id="PASS-UT-042"),
            pytest.param("A" * 15, id="PASS-UT-043"),
            pytest.param("1" * 15, id="PASS-UT-044"),
            pytest.param("!" * 15, id="PASS-UT-045"),
            pytest.param(" " * 15, id="PASS-UT-046"),
        ],
    )
    def test_password_composition_policy(self, test_input):
        assert_accepted_password(test_input)

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("representation-marker", id="PASS-UT-047"),
        ],
    )
    def test_secretstr_validated_type(self, test_input):
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        assert isinstance(result.password, SecretStr)
        assert result.password.get_secret_value() == test_input

    def test_password_048_get_secret_value(self):
        test_input = "representation-marker"
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        assert result.password.get_secret_value() == test_input

    def test_password_049_string_representation_is_masked(self):
        test_input = "representation-marker"
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        assert str(result.password) == "**********"
        assert test_input not in str(result.password)

    def test_password_050_object_representation_excludes_plaintext(self):
        test_input = "representation-marker"
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        assert test_input not in repr(result)

    def test_password_051_python_model_dump_remains_secretstr(self):
        test_input = "representation-marker"
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        dumped = result.model_dump()
        assert isinstance(dumped["password"], SecretStr)
        assert dumped["password"].get_secret_value() == test_input

    def test_password_052_json_model_dump_masks_password(self):
        test_input = "representation-marker"
        result = UserCreate.model_validate({
            "email": "user@example.com",
            "password": test_input,
        })
        import json
        serialized = result.model_dump_json()
        dumped = json.loads(serialized)

        assert dumped["password"] == "**********"
        assert test_input not in serialized


def assert_validation_errors(payload, expected_errors):
    with pytest.raises(ValidationError) as exc_info:
        UserCreate.model_validate(payload)

    errors = exc_info.value.errors(
        include_input=False,
        include_context=False,
        include_url=False,
    )

    actual = Counter(
        (tuple(error["loc"]), error["type"])
        for error in errors
    )

    assert len(errors) == len(expected_errors)
    assert actual == Counter(expected_errors)


def assert_accepted_request(payload, expected_email):
    result = UserCreate.model_validate(payload)

    assert set(result.model_dump()) == {"email", "password"}
    assert result.email == expected_email
    assert isinstance(result.password, SecretStr)
    assert result.password.get_secret_value() == payload["password"]


class TestUserCreateInputContract:

    @pytest.mark.parametrize(
        ("payload", "expected_email"),
        [
            pytest.param(
                {
                    "email": "user@example.com",
                    "password": "example secure password",
                },
                "user@example.com",
                id="MASS-UT-001",
            ),
            pytest.param(
                {
                    "password": "example secure password",
                    "email": "user@example.com",
                },
                "user@example.com",
                id="MASS-UT-002",
            ),
            pytest.param(
                {
                    "email": "  USER@EXAMPLE.COM  ",
                    "password": "example secure password",
                },
                "user@example.com",
                id="MASS-UT-003",
            ),
        ],
    )
    def test_valid_request_contract(self, payload, expected_email):
        assert_accepted_request(payload, expected_email)

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("id", 100, id="MASS-UT-004"),
            pytest.param("password_hash", "synthetic-hash", id="MASS-UT-005"),
            pytest.param("is_active", True, id="MASS-UT-006"),
            pytest.param("is_active", False, id="MASS-UT-007"),
            pytest.param("created_at", "2026-12-18T12:00:00Z", id="MASS-UT-008"),
            pytest.param("role", "admin", id="MASS-UT-009"),
            pytest.param("is_admin", True, id="MASS-UT-010"),
            pytest.param("is_superuser", True, id="MASS-UT-011"),
        ],
    )
    def test_protected_account_attributes(self, field, value):
        payload = {
            "email": "user@example.com",
            "password": "example secure password",
        }
        payload[field] = value

        assert_validation_errors(
            payload,
            [((field,), "extra_forbidden")],
        )

    @pytest.mark.parametrize(
        ("field", "value"),
        [
            pytest.param("username", "example-user", id="MASS-UT-012"),
            pytest.param("unknown_field", "example", id="MASS-UT-013"),
            pytest.param("unknown_field", None, id="MASS-UT-014"),
            pytest.param("unknown_field", {"nested": "example"}, id="MASS-UT-015"),
            pytest.param("unknown_field", ["example"], id="MASS-UT-016"),
            pytest.param("Email", "other@example.com", id="MASS-UT-017"),
            pytest.param("Password", "another synthetic password", id="MASS-UT-018"),
        ],
    )
    def test_unexpected_fields(self, field, value):
        payload = {
            "email": "user@example.com",
            "password": "example secure password",
        }
        payload[field] = value

        assert_validation_errors(
            payload,
            [((field,), "extra_forbidden")],
        )

    @pytest.mark.parametrize(
        ("extra_fields", "expected_count"),
        [
            pytest.param(
                {"id": 100, "password_hash": "synthetic-hash"},
                2,
                id="MASS-UT-019",
            ),
            pytest.param(
                {"is_active": True, "created_at": "2026-12-18T12:00:00Z"},
                2,
                id="MASS-UT-020",
            ),
            pytest.param(
                {"role": "admin", "is_admin": True, "is_superuser": True},
                3,
                id="MASS-UT-021",
            ),
            pytest.param(
                {
                    "id": 100,
                    "password_hash": "synthetic-hash",
                    "is_active": True,
                    "created_at": "2026-12-18T12:00:00Z",
                    "role": "admin",
                    "is_admin": True,
                },
                6,
                id="MASS-UT-022",
            ),
        ],
    )
    def test_multiple_unauthorized_fields(self, extra_fields, expected_count):
        payload = {
            "email": "user@example.com",
            "password": "example secure password",
        }
        payload.update(extra_fields)

        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate(payload)

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )

        actual = Counter(
            (tuple(error["loc"]), error["type"])
            for error in errors
        )
        expected = Counter(
            ((field,), "extra_forbidden")
            for field in extra_fields
        )

        assert len(errors) == expected_count
        assert actual == expected

    @pytest.mark.parametrize(
        "payload",
        [
            pytest.param(None, id="MASS-UT-023"),
            pytest.param([], id="MASS-UT-024"),
            pytest.param(["example"], id="MASS-UT-025"),
            pytest.param("example", id="MASS-UT-026"),
            pytest.param(123, id="MASS-UT-027"),
            pytest.param(True, id="MASS-UT-028"),
            pytest.param(b"example", id="MASS-UT-029"),
        ],
    )
    def test_invalid_top_level_request_structures(self, payload):
        assert_validation_errors(
            payload,
            [((), "model_type")],
        )

    @pytest.mark.parametrize(
        ("payload", "expected_errors"),
        [
            pytest.param(
                {},
                [
                    (("email",), "missing"),
                    (("password",), "missing"),
                ],
                id="MASS-UT-030",
            ),
            pytest.param(
                {
                    "email": "invalid-email",
                    "password": "short",
                },
                [
                    (("email",), "value_error"),
                    (("password",), "too_short"),
                ],
                id="MASS-UT-031",
            ),
            pytest.param(
                {
                    "email": "user@example.com",
                    "id": 100,
                },
                [
                    (("password",), "missing"),
                    (("id",), "extra_forbidden"),
                ],
                id="MASS-UT-032",
            ),
            pytest.param(
                {
                    "password": "example secure password",
                    "role": "admin",
                },
                [
                    (("email",), "missing"),
                    (("role",), "extra_forbidden"),
                ],
                id="MASS-UT-033",
            ),
            pytest.param(
                {
                    "email": None,
                    "password": None,
                    "id": 100,
                },
                [
                    (("email",), "null_not_allowed"),
                    (("password",), "null_not_allowed"),
                    (("id",), "extra_forbidden"),
                ],
                id="MASS-UT-034",
            ),
            pytest.param(
                {
                    "email": 123,
                    "password": 456,
                    "role": "admin",
                },
                [
                    (("email",), "invalid_type"),
                    (("password",), "invalid_type"),
                    (("role",), "extra_forbidden"),
                ],
                id="MASS-UT-035",
            ),
        ],
    )
    def test_simultaneous_validation_failures(
        self,
        payload,
        expected_errors,
    ):
        assert_validation_errors(payload, expected_errors)


FIXED_CREATED_AT = datetime(
    2026,
    12,
    18,
    12,
    0,
    0,
    tzinfo=timezone.utc,
)


def baseline_response_payload():
    return {
        "id": 100,
        "email": "user@example.com",
        "is_active": True,
        "created_at": FIXED_CREATED_AT,
    }


def assert_response_accepted(payload, expected_id, expected_email, expected_status):
    result = UserResponse.model_validate(payload)

    assert set(result.model_dump()) == {
        "id",
        "email",
        "is_active",
        "created_at",
    }
    assert type(result.id) is int
    assert isinstance(result.email, str)
    assert type(result.is_active) is bool
    assert isinstance(result.created_at, datetime)
    assert result.id == expected_id
    assert result.email == expected_email
    assert result.is_active is expected_status
    assert result.created_at == FIXED_CREATED_AT
    assert result.created_at.tzinfo is not None


def assert_rejected_response(payload, expected_location, expected_error):
    with pytest.raises(ValidationError) as exc_info:
        UserResponse.model_validate(payload)

    errors = exc_info.value.errors(
        include_input=False,
        include_context=False,
        include_url=False,
    )

    assert len(errors) == 1
    assert errors[0]["loc"] == expected_location
    assert errors[0]["type"] == expected_error


class TestUserResponseAttributes:

    @pytest.mark.parametrize(
        ("payload", "expected_id", "expected_email", "expected_status"),
        [
            pytest.param(
                baseline_response_payload(),
                100,
                "user@example.com",
                True,
                id="RESP-UT-001",
            ),
            pytest.param(
                {
                    "created_at": FIXED_CREATED_AT,
                    "is_active": True,
                    "email": "user@example.com",
                    "id": 100,
                },
                100,
                "user@example.com",
                True,
                id="RESP-UT-006",
            ),
            pytest.param(
                {
                    "id": 100,
                    "email": "jos\u00e9@example.com",
                    "is_active": True,
                    "created_at": FIXED_CREATED_AT,
                },
                100,
                "jos\u00e9@example.com",
                True,
                id="RESP-UT-004",
            ),
            pytest.param(
                {
                    "id": 100,
                    "email": "user@b\u00fccher.de",
                    "is_active": True,
                    "created_at": FIXED_CREATED_AT,
                },
                100,
                "user@b\u00fccher.de",
                True,
                id="RESP-UT-005",
            ),
            pytest.param(
                {
                    "id": 100,
                    "email": "user@example.com",
                    "is_active": False,
                    "created_at": FIXED_CREATED_AT,
                },
                100,
                "user@example.com",
                False,
                id="RESP-UT-003",
            ),
        ],
    )
    def test_valid_dictionary_response_attributes(
        self,
        payload,
        expected_id,
        expected_email,
        expected_status,
    ):
        assert_response_accepted(
            payload,
            expected_id,
            expected_email,
            expected_status,
        )

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="RESP-UT-002"),
        ],
    )
    def test_valid_transient_orm_user(self, unused):
        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-hash",
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        assert inspect(user).transient

        assert_response_accepted(
            user,
            100,
            "user@example.com",
            True,
        )

        assert inspect(user).transient

    @pytest.mark.parametrize(
        ("attribute", "expected_error"),
        [
            pytest.param("id", "missing", id="RESP-UT-007"),
            pytest.param("email", "missing", id="RESP-UT-008"),
            pytest.param("is_active", "missing", id="RESP-UT-009"),
            pytest.param("created_at", "missing", id="RESP-UT-010"),
        ],
    )
    def test_required_response_attributes(self, attribute, expected_error):
        payload = baseline_response_payload()
        payload.pop(attribute)
        assert_rejected_response(
            payload,
            (attribute,),
            expected_error,
        )

    @pytest.mark.parametrize(
        ("attribute", "expected_error"),
        [
            pytest.param("id", "int_type", id="RESP-UT-011"),
            pytest.param("email", "value_error", id="RESP-UT-012"),
            pytest.param("is_active", "bool_type", id="RESP-UT-013"),
            pytest.param("created_at", "datetime_type", id="RESP-UT-014"),
        ],
    )
    def test_null_response_attributes(self, attribute, expected_error):
        payload = baseline_response_payload()
        payload[attribute] = None
        assert_rejected_response(
            payload,
            (attribute,),
            expected_error,
        )

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("100", id="RESP-UT-015"),
            pytest.param(100.0, id="RESP-UT-016"),
            pytest.param(True, id="RESP-UT-017"),
            pytest.param(False, id="RESP-UT-018"),
            pytest.param([100], id="RESP-UT-019"),
            pytest.param(b"100", id="RESP-UT-020"),
        ],
    )
    def test_strict_integer_id(self, test_input):
        payload = baseline_response_payload()
        payload["id"] = test_input
        assert_rejected_response(payload, ("id",), "int_type")

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("true", id="RESP-UT-021"),
            pytest.param("false", id="RESP-UT-022"),
            pytest.param(1, id="RESP-UT-023"),
            pytest.param(0, id="RESP-UT-024"),
            pytest.param(1.0, id="RESP-UT-025"),
            pytest.param([], id="RESP-UT-026"),
        ],
    )
    def test_strict_boolean_status(self, test_input):
        payload = baseline_response_payload()
        payload["is_active"] = test_input
        assert_rejected_response(payload, ("is_active",), "bool_type")

    @pytest.mark.parametrize(
        ("test_input",),
        [
            pytest.param("USER@example.com", id="RESP-UT-027"),
            pytest.param("user@EXAMPLE.COM", id="RESP-UT-028"),
            pytest.param(" user@example.com", id="RESP-UT-029"),
            pytest.param("user@example.com ", id="RESP-UT-030"),
            pytest.param("example user <user@example.com>", id="RESP-UT-031"),
            pytest.param("invalid-email", id="RESP-UT-032"),
            pytest.param("", id="RESP-UT-033"),
            pytest.param(b"user@example.com", id="RESP-UT-034"),
            pytest.param(123, id="RESP-UT-035"),
            pytest.param("jose\u0301@example.com", id="RESP-UT-037"),
            pytest.param("user@xn--bcher-kva.de", id="RESP-UT-038"),
        ],
    )
    def test_canonical_email_rejected(self, test_input):
        payload = baseline_response_payload()
        payload["email"] = test_input
        assert_rejected_response(payload, ("email",), "value_error")

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="RESP-UT-036"),
        ],
    )
    def test_response_email_exactly_255_characters(self, unused):
        test_input = construct_ascii_email(255)
        assert len(test_input) == 255

        payload = baseline_response_payload()
        payload["email"] = test_input
        assert_rejected_response(payload, ("email",), "value_error")

    @pytest.mark.parametrize(
        ("attribute", "expected_error"),
        [
            pytest.param("id", "int_type", id="RESP-UT-040"),
            pytest.param("is_active", "bool_type", id="RESP-UT-041"),
            pytest.param("created_at", "datetime_type", id="RESP-UT-042"),
        ],
    )
    def test_incomplete_orm_response_attributes(
        self,
        attribute,
        expected_error,
    ):
        kwargs = {
            "id": 100,
            "email": "user@example.com",
            "password_hash": "synthetic-hash",
            "is_active": True,
            "created_at": FIXED_CREATED_AT,
        }
        kwargs.pop(attribute)

        user = User(**kwargs)

        assert getattr(user, attribute) is None
        assert inspect(user).transient

        assert_rejected_response(
            user,
            (attribute,),
            expected_error,
        )

        assert inspect(user).transient

    @pytest.mark.parametrize(
        ("attribute", "test_input", "expected_error"),
        [
            pytest.param("email", "USER@example.com", "value_error", id="RESP-UT-043"),
            pytest.param("id", "100", "int_type", id="RESP-UT-044"),
            pytest.param("is_active", 1, "bool_type", id="RESP-UT-045"),
        ],
    )
    def test_invalid_orm_attribute_values(
        self,
        attribute,
        test_input,
        expected_error,
    ):
        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-hash",
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )
        setattr(user, attribute, test_input)

        assert getattr(user, attribute) == test_input
        assert inspect(user).transient

        assert_rejected_response(
            user,
            (attribute,),
            expected_error,
        )

        assert getattr(user, attribute) == test_input
        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="RESP-UT-039"),
        ],
    )
    def test_complete_orm_user_inactive(self, unused):
        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-hash",
            is_active=False,
            created_at=FIXED_CREATED_AT,
        )

        assert inspect(user).transient

        assert_response_accepted(
            user,
            100,
            "user@example.com",
            False,
        )

        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="RESP-UT-046"),
        ],
    )
    def test_complete_orm_user_source_integrity(self, unused):
        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-hash",
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        original_attributes = {
            "id": user.id,
            "email": user.email,
            "password_hash": user.password_hash,
            "is_active": user.is_active,
            "created_at": user.created_at,
        }

        assert inspect(user).transient

        response = UserResponse.model_validate(user)

        assert set(response.model_dump()) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }
        assert {
            "id": user.id,
            "email": user.email,
            "password_hash": user.password_hash,
            "is_active": user.is_active,
            "created_at": user.created_at,
        } == original_attributes
        assert inspect(user).transient


class TestUserResponseTimestamp:

    @pytest.mark.parametrize(
        ("test_input", "expected"),
        [
            pytest.param(
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-001",
            ),
            pytest.param(
                datetime(2026, 12, 18, 13, 0, tzinfo=timezone(timedelta(hours=1))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-002",
            ),
            pytest.param(
                datetime(2026, 12, 18, 6, 0, tzinfo=timezone(timedelta(hours=-6))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-003",
            ),
            pytest.param(
                datetime(2026, 12, 18, 17, 30, tzinfo=timezone(timedelta(hours=5, minutes=30))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-004",
            ),
            pytest.param(
                datetime(2026, 12, 18, 17, 45, tzinfo=timezone(timedelta(hours=5, minutes=45))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-005",
            ),
            pytest.param(
                datetime(2026, 12, 18, 8, 30, tzinfo=timezone(timedelta(hours=-3, minutes=-30))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-006",
            ),
            pytest.param(
                datetime(2026, 12, 19, 2, 0, tzinfo=timezone(timedelta(hours=14))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-007",
            ),
            pytest.param(
                datetime(2026, 12, 18, 0, 0, tzinfo=timezone(timedelta(hours=-12))),
                datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc),
                id="TIME-UT-008",
            ),
        ],
    )
    def test_timezone_normalization(self, test_input, expected):
        payload = baseline_response_payload()
        payload["created_at"] = test_input
        result = UserResponse.model_validate(payload)

        assert isinstance(result.created_at, datetime)
        assert result.created_at.tzinfo is timezone.utc
        assert result.created_at.utcoffset() == timedelta(0)
        assert result.created_at == expected
        assert result.created_at.microsecond == expected.microsecond

    @pytest.mark.parametrize(
        ("test_input", "expected"),
        [
            pytest.param(
                datetime(2026, 12, 18, 1, 0, tzinfo=timezone(timedelta(hours=3))),
                datetime(2026, 12, 17, 22, 0, tzinfo=timezone.utc),
                id="TIME-UT-009",
            ),
            pytest.param(
                datetime(2026, 12, 18, 23, 0, tzinfo=timezone(timedelta(hours=-3))),
                datetime(2026, 12, 19, 2, 0, tzinfo=timezone.utc),
                id="TIME-UT-010",
            ),
            pytest.param(
                datetime(2026, 12, 1, 1, 0, tzinfo=timezone(timedelta(hours=3))),
                datetime(2026, 11, 30, 22, 0, tzinfo=timezone.utc),
                id="TIME-UT-011",
            ),
            pytest.param(
                datetime(2026, 1, 1, 1, 0, tzinfo=timezone(timedelta(hours=3))),
                datetime(2025, 12, 31, 22, 0, tzinfo=timezone.utc),
                id="TIME-UT-012",
            ),
            pytest.param(
                datetime(2024, 3, 1, 1, 0, tzinfo=timezone(timedelta(hours=3))),
                datetime(2024, 2, 29, 22, 0, tzinfo=timezone.utc),
                id="TIME-UT-013",
            ),
        ],
    )
    def test_calendar_boundary_conversion(self, test_input, expected):
        payload = baseline_response_payload()
        payload["created_at"] = test_input
        result = UserResponse.model_validate(payload)

        assert result.created_at.tzinfo is timezone.utc
        assert result.created_at.year == expected.year
        assert result.created_at.month == expected.month
        assert result.created_at.day == expected.day
        assert result.created_at.hour == expected.hour
        assert result.created_at.minute == expected.minute
        assert result.created_at == expected

    @pytest.mark.parametrize(
        ("test_input", "expected"),
        [
            pytest.param(
                datetime(2026, 12, 18, 12, 0, 0, 123456, tzinfo=timezone.utc),
                datetime(2026, 12, 18, 12, 0, 0, 123456, tzinfo=timezone.utc),
                id="TIME-UT-014",
            ),
            pytest.param(
                datetime(
                    2026,
                    12,
                    18,
                    17,
                    30,
                    0,
                    654321,
                    tzinfo=timezone(timedelta(hours=5, minutes=30)),
                ),
                datetime(2026, 12, 18, 12, 0, 0, 654321, tzinfo=timezone.utc),
                id="TIME-UT-015",
            ),
            pytest.param(
                datetime(2026, 12, 18, 12, 0, 0, 999999, tzinfo=timezone.utc),
                datetime(2026, 12, 18, 12, 0, 0, 999999, tzinfo=timezone.utc),
                id="TIME-UT-016",
            ),
        ],
    )
    def test_timestamp_precision(self, test_input, expected):
        payload = baseline_response_payload()
        payload["created_at"] = test_input
        result = UserResponse.model_validate(payload)

        assert result.created_at.tzinfo is timezone.utc
        assert result.created_at.microsecond == expected.microsecond
        assert result.created_at == expected

    @pytest.mark.parametrize(
        "test_input",
        [
            pytest.param(datetime(2026, 12, 18, 12, 0), id="TIME-UT-017"),
            pytest.param(datetime(2026, 12, 18, 12, 0, tzinfo=None), id="TIME-UT-018"),
            pytest.param(FIXED_CREATED_AT.replace(tzinfo=None), id="TIME-UT-019"),
        ],
    )
    def test_naive_datetime_rejected(self, test_input):
        payload = baseline_response_payload()
        payload["created_at"] = test_input
        assert_rejected_response(
            payload,
            ("created_at",),
            "timezone_aware",
        )

    @pytest.mark.parametrize(
        "test_input",
        [
            pytest.param("2026-12-18T12:00:00Z", id="TIME-UT-020"),
            pytest.param("2026-12-18T06:00:00-06:00", id="TIME-UT-021"),
            pytest.param(1797595200, id="TIME-UT-022"),
            pytest.param(1797595200.5, id="TIME-UT-023"),
            pytest.param(date(2026, 12, 18), id="TIME-UT-024"),
            pytest.param(True, id="TIME-UT-025"),
            pytest.param(b"2026-12-18T12:00:00Z", id="TIME-UT-026"),
        ],
    )
    def test_strict_datetime_types_rejected(self, test_input):
        payload = baseline_response_payload()
        payload["created_at"] = test_input
        assert_rejected_response(
            payload,
            ("created_at",),
            "datetime_type",
        )

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="TIME-UT-027"),
        ],
    )
    def test_utc_json_serialization(self, unused):
        payload = baseline_response_payload()
        result = UserResponse.model_validate(payload)
        dumped = result.model_dump()
        serialized = json.loads(result.model_dump_json())

        assert isinstance(dumped["created_at"], datetime)
        assert isinstance(serialized["created_at"], str)
        assert serialized["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }
        assert set(result.model_dump()) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="TIME-UT-028"),
        ],
    )
    def test_offset_json_serialization(self, unused):
        payload = baseline_response_payload()
        payload["created_at"] = datetime(
            2026,
            12,
            18,
            6,
            0,
            tzinfo=timezone(timedelta(hours=-6)),
        )
        result = UserResponse.model_validate(payload)
        dumped = result.model_dump()
        serialized = json.loads(result.model_dump_json())

        assert isinstance(dumped["created_at"], datetime)
        assert serialized["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }
        assert "-06:00" not in serialized["created_at"]
        assert set(result.model_dump()) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="TIME-UT-029"),
        ],
    )
    def test_microsecond_json_serialization(self, unused):
        payload = baseline_response_payload()
        payload["created_at"] = datetime(
            2026,
            12,
            18,
            17,
            30,
            0,
            123456,
            tzinfo=timezone(timedelta(hours=5, minutes=30)),
        )
        result = UserResponse.model_validate(payload)
        dumped = result.model_dump()
        serialized = json.loads(result.model_dump_json())

        assert isinstance(dumped["created_at"], datetime)
        assert dumped["created_at"].microsecond == 123456
        assert serialized["created_at"] in {
            "2026-12-18T12:00:00.123456Z",
            "2026-12-18T12:00:00.123456+00:00",
        }
        assert set(result.model_dump()) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="TIME-UT-030"),
        ],
    )
    def test_orm_timestamp_source_integrity(self, unused):
        source_timestamp = datetime(
            2026,
            12,
            18,
            6,
            0,
            0,
            tzinfo=timezone(timedelta(hours=-6)),
        )
        original_object = source_timestamp
        original_timezone = source_timestamp.tzinfo
        original_offset = source_timestamp.utcoffset()
        original_wall_components = (
            source_timestamp.year,
            source_timestamp.month,
            source_timestamp.day,
            source_timestamp.hour,
            source_timestamp.minute,
            source_timestamp.second,
        )
        original_microsecond = source_timestamp.microsecond

        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-hash",
            is_active=True,
            created_at=source_timestamp,
        )

        assert inspect(user).transient

        response = UserResponse.model_validate(user)

        assert response.created_at == datetime(
            2026,
            12,
            18,
            12,
            0,
            tzinfo=timezone.utc,
        )
        assert response.created_at.tzinfo is timezone.utc
        assert user.created_at is original_object
        assert user.created_at.tzinfo is original_timezone
        assert user.created_at.utcoffset() == original_offset
        assert (
            user.created_at.year,
            user.created_at.month,
            user.created_at.day,
            user.created_at.hour,
            user.created_at.minute,
            user.created_at.second,
        ) == original_wall_components
        assert user.created_at.microsecond == original_microsecond
        assert inspect(user).transient


SYNTHETIC_SECRET_MARKER = "SyntheticSecretMarker2026!"
SYNTHETIC_HASH_MARKER = "SyntheticHashMarker2026"
SYNTHETIC_TOKEN_MARKER = "SyntheticTokenMarker2026"
SYNTHETIC_ROLE_MARKER = "SyntheticRoleMarker2026"
SYNTHETIC_FIELD_MARKER = "SyntheticFieldMarker2026"
INVALID_PASSWORD_MARKER = "ShortSecret!"

EXPECTED_PUBLIC_FIELDS = {
    "id",
    "email",
    "is_active",
    "created_at",
}


assert len(INVALID_PASSWORD_MARKER) < 15


def assert_exact_public_response(response):
    python_dump = response.model_dump()
    json_dump = response.model_dump(mode="json")
    serialized = response.model_dump_json()
    parsed = json.loads(serialized)

    assert set(python_dump) == EXPECTED_PUBLIC_FIELDS
    assert set(json_dump) == EXPECTED_PUBLIC_FIELDS
    assert set(parsed) == EXPECTED_PUBLIC_FIELDS
    assert type(python_dump["id"]) is int
    assert python_dump["id"] == 100
    assert type(python_dump["email"]) is str
    assert python_dump["email"] == "user@example.com"
    assert type(python_dump["is_active"]) is bool
    assert python_dump["is_active"] is True
    assert isinstance(python_dump["created_at"], datetime)
    assert python_dump["created_at"] == FIXED_CREATED_AT
    assert python_dump["created_at"].tzinfo is timezone.utc
    assert isinstance(json_dump["created_at"], str)
    assert json_dump["created_at"] in {
        "2026-12-18T12:00:00Z",
        "2026-12-18T12:00:00+00:00",
    }
    assert isinstance(parsed["created_at"], str)
    assert parsed["created_at"] in {
        "2026-12-18T12:00:00Z",
        "2026-12-18T12:00:00+00:00",
    }
    assert json_dump["id"] == 100
    assert type(json_dump["id"]) is int
    assert json_dump["email"] == "user@example.com"
    assert type(json_dump["email"]) is str
    assert json_dump["is_active"] is True
    assert type(json_dump["is_active"]) is bool
    assert parsed["id"] == 100
    assert type(parsed["id"]) is int
    assert parsed["email"] == "user@example.com"
    assert type(parsed["email"]) is str
    assert parsed["is_active"] is True
    assert type(parsed["is_active"]) is bool

    return python_dump, json_dump, parsed, serialized


class TestUserSchemaSecurity:

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-001")])
    def test_sec_001_usercreate_str_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        represented = str(user_create)
        assert SYNTHETIC_SECRET_MARKER not in represented
        assert "********" in represented

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-002")])
    def test_sec_002_usercreate_repr_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        represented = repr(user_create)
        assert SYNTHETIC_SECRET_MARKER not in represented
        assert "********" in represented

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-003")])
    def test_sec_003_usercreate_f_string_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        represented = f"{user_create}"
        assert SYNTHETIC_SECRET_MARKER not in represented
        assert "********" in represented

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-004")])
    def test_sec_004_usercreate_python_dump_preserves_secretstr(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        dumped = user_create.model_dump()
        assert isinstance(dumped["password"], SecretStr)
        assert dumped["password"].get_secret_value() == SYNTHETIC_SECRET_MARKER

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-005")])
    def test_sec_005_usercreate_dump_repr_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        represented = repr(user_create.model_dump())
        assert SYNTHETIC_SECRET_MARKER not in represented
        assert "********" in represented

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-006")])
    def test_sec_006_usercreate_json_dump_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        dumped = user_create.model_dump(mode="json")
        assert dumped["password"] == "**********"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-007")])
    def test_sec_007_usercreate_complete_json_masked(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        serialized = user_create.model_dump_json()
        parsed = json.loads(serialized)

        assert parsed["password"] == "**********"
        assert SYNTHETIC_SECRET_MARKER not in serialized

    @pytest.mark.parametrize("unused", [pytest.param(None, id="SEC-UT-008")])
    def test_sec_008_usercreate_secret_value_preserved(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": SYNTHETIC_SECRET_MARKER,
        })

        assert user_create.password.get_secret_value() == SYNTHETIC_SECRET_MARKER

    @pytest.mark.parametrize(
        ("extra_attributes", "sensitive_markers"),
        [
            pytest.param({"password": SYNTHETIC_SECRET_MARKER}, {SYNTHETIC_SECRET_MARKER}, id="SEC-UT-009"),
            pytest.param({"password_hash": SYNTHETIC_HASH_MARKER}, {SYNTHETIC_HASH_MARKER}, id="SEC-UT-010"),
            pytest.param(
                {
                    "password": SYNTHETIC_SECRET_MARKER,
                    "password_hash": SYNTHETIC_HASH_MARKER,
                },
                {SYNTHETIC_SECRET_MARKER, SYNTHETIC_HASH_MARKER},
                id="SEC-UT-011",
            ),
            pytest.param({"role": SYNTHETIC_ROLE_MARKER}, {SYNTHETIC_ROLE_MARKER}, id="SEC-UT-012"),
            pytest.param({"is_admin": True}, set(), id="SEC-UT-013"),
            pytest.param({"is_superuser": True}, set(), id="SEC-UT-014"),
            pytest.param({"internal_token": SYNTHETIC_TOKEN_MARKER}, {SYNTHETIC_TOKEN_MARKER}, id="SEC-UT-015"),
            pytest.param(
                {
                    "password": SYNTHETIC_SECRET_MARKER,
                    "password_hash": SYNTHETIC_HASH_MARKER,
                    "role": SYNTHETIC_ROLE_MARKER,
                    "is_admin": True,
                    "is_superuser": True,
                    "internal_token": SYNTHETIC_TOKEN_MARKER,
                },
                {
                    SYNTHETIC_SECRET_MARKER,
                    SYNTHETIC_HASH_MARKER,
                    SYNTHETIC_ROLE_MARKER,
                    SYNTHETIC_TOKEN_MARKER,
                },
                id="SEC-UT-016",
            ),
        ],
    )
    def test_response_dictionary_sensitive_attributes_excluded(
        self,
        extra_attributes,
        sensitive_markers,
    ):
        payload = baseline_response_payload()
        payload.update(extra_attributes)

        response = UserResponse.model_validate(payload)
        python_dump, json_dump, parsed, serialized = assert_exact_public_response(response)

        assert python_dump["id"] == 100
        assert python_dump["email"] == "user@example.com"
        assert python_dump["is_active"] is True
        assert isinstance(python_dump["created_at"], datetime)
        assert json_dump["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }
        assert parsed["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }
        assert set(python_dump) == EXPECTED_PUBLIC_FIELDS

        for marker in sensitive_markers:
            assert marker not in serialized
        for field in extra_attributes:
            assert field not in serialized

    @pytest.mark.parametrize(
        ("extra_attributes", "sensitive_markers"),
        [
            pytest.param({}, set(), id="SEC-UT-017"),
            pytest.param({"password": SYNTHETIC_SECRET_MARKER}, {SYNTHETIC_SECRET_MARKER}, id="SEC-UT-018"),
            pytest.param({"role": SYNTHETIC_ROLE_MARKER}, {SYNTHETIC_ROLE_MARKER}, id="SEC-UT-019"),
            pytest.param(
                {
                    "password": SYNTHETIC_SECRET_MARKER,
                    "role": SYNTHETIC_ROLE_MARKER,
                    "is_admin": True,
                    "is_superuser": True,
                    "internal_token": SYNTHETIC_TOKEN_MARKER,
                },
                {
                    SYNTHETIC_SECRET_MARKER,
                    SYNTHETIC_ROLE_MARKER,
                    SYNTHETIC_TOKEN_MARKER,
                },
                id="SEC-UT-020",
            ),
        ],
    )
    def test_orm_response_sensitive_attributes_excluded(
        self,
        extra_attributes,
        sensitive_markers,
    ):
        user = User(
            id=100,
            email="user@example.com",
            password_hash=SYNTHETIC_HASH_MARKER,
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        for field, value in extra_attributes.items():
            setattr(user, field, value)

        if extra_attributes:
            for field, value in extra_attributes.items():
                assert getattr(user, field) == value

        original_mapped = {
            "id": user.id,
            "email": user.email,
            "password_hash": user.password_hash,
            "is_active": user.is_active,
            "created_at": user.created_at,
        }
        assert inspect(user).transient

        response = UserResponse.model_validate(user)
        python_dump, json_dump, parsed, serialized = assert_exact_public_response(response)

        assert python_dump["id"] == 100
        assert python_dump["email"] == "user@example.com"
        assert python_dump["is_active"] is True
        assert SYNTHETIC_HASH_MARKER not in serialized
        for marker in sensitive_markers:
            assert marker not in serialized

        assert {
            "id": user.id,
            "email": user.email,
            "password_hash": user.password_hash,
            "is_active": user.is_active,
            "created_at": user.created_at,
        } == original_mapped
        for field, value in extra_attributes.items():
            assert getattr(user, field) == value
        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-021"),
        ],
    )
    def test_response_python_dump_security(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        dumped = response.model_dump()
        assert set(dumped) == EXPECTED_PUBLIC_FIELDS
        assert type(dumped["id"]) is int
        assert isinstance(dumped["created_at"], datetime)
        assert dumped["created_at"] == FIXED_CREATED_AT
        assert dumped["created_at"].tzinfo is timezone.utc
        assert dumped["id"] == 100
        assert type(dumped["email"]) is str
        assert dumped["email"] == "user@example.com"
        assert type(dumped["is_active"]) is bool
        assert dumped["is_active"] is True

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-022"),
        ],
    )
    def test_response_json_dump_security(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        dumped = response.model_dump(mode="json")
        assert set(dumped) == EXPECTED_PUBLIC_FIELDS
        assert type(dumped["id"]) is int
        assert dumped["id"] == 100
        assert type(dumped["email"]) is str
        assert dumped["email"] == "user@example.com"
        assert type(dumped["is_active"]) is bool
        assert dumped["is_active"] is True
        assert isinstance(dumped["created_at"], str)
        assert dumped["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-023"),
        ],
    )
    def test_response_parsed_json_security(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        parsed = json.loads(response.model_dump_json())
        assert set(parsed) == EXPECTED_PUBLIC_FIELDS
        assert type(parsed["id"]) is int
        assert parsed["id"] == 100
        assert type(parsed["email"]) is str
        assert parsed["email"] == "user@example.com"
        assert type(parsed["is_active"]) is bool
        assert parsed["is_active"] is True
        assert isinstance(parsed["created_at"], str)
        assert parsed["created_at"] in {
            "2026-12-18T12:00:00Z",
            "2026-12-18T12:00:00+00:00",
        }

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-024"),
        ],
    )
    def test_response_str_excludes_sensitive_markers(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        represented = str(response)
        for marker in (
            SYNTHETIC_SECRET_MARKER,
            SYNTHETIC_HASH_MARKER,
            SYNTHETIC_ROLE_MARKER,
            SYNTHETIC_TOKEN_MARKER,
        ):
            assert marker not in represented

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-025"),
        ],
    )
    def test_response_repr_excludes_sensitive_markers(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        represented = repr(response)
        for marker in (
            SYNTHETIC_SECRET_MARKER,
            SYNTHETIC_HASH_MARKER,
            SYNTHETIC_ROLE_MARKER,
            SYNTHETIC_TOKEN_MARKER,
        ):
            assert marker not in represented

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-026"),
        ],
    )
    def test_response_complete_json_excludes_sensitive_markers(self, unused):
        payload = baseline_response_payload()
        payload.update({
            "password": SYNTHETIC_SECRET_MARKER,
            "password_hash": SYNTHETIC_HASH_MARKER,
            "role": SYNTHETIC_ROLE_MARKER,
            "is_admin": True,
            "is_superuser": True,
            "internal_token": SYNTHETIC_TOKEN_MARKER,
        })
        response = UserResponse.model_validate(payload)

        serialized = response.model_dump_json()
        parsed = json.loads(serialized)
        assert set(parsed) == EXPECTED_PUBLIC_FIELDS
        for marker in (
            SYNTHETIC_SECRET_MARKER,
            SYNTHETIC_HASH_MARKER,
            SYNTHETIC_ROLE_MARKER,
            SYNTHETIC_TOKEN_MARKER,
        ):
            assert marker not in serialized

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-027"),
        ],
    )
    def test_formatted_validation_error_masked(self, unused):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
                "password": INVALID_PASSWORD_MARKER,
            })

        assert INVALID_PASSWORD_MARKER not in str(exc_info.value)
        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )
        assert len(errors) == 1
        assert errors[0]["loc"] == ("password",)
        assert errors[0]["type"] == "too_short"

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-028"),
        ],
    )
    def test_validation_error_representation_masked(self, unused):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
                "password": INVALID_PASSWORD_MARKER,
            })

        assert INVALID_PASSWORD_MARKER not in repr(exc_info.value)

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )
        assert len(errors) == 1
        assert errors[0]["loc"] == ("password",)
        assert errors[0]["type"] == "too_short"

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-029"),
        ],
    )
    def test_default_structured_error_exposes_input(self, unused):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
                "password": INVALID_PASSWORD_MARKER,
            })

        errors = exc_info.value.errors()
        assert len(errors) == 1
        assert errors[0]["loc"] == ("password",)
        assert errors[0]["type"] == "too_short"
        assert errors[0]["input"] == INVALID_PASSWORD_MARKER

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-030"),
        ],
    )
    def test_default_error_json_exposes_input(self, unused):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
                "password": INVALID_PASSWORD_MARKER,
            })

        parsed = json.loads(exc_info.value.json())
        assert len(parsed) == 1
        assert tuple(parsed[0]["loc"]) == ("password",)
        assert parsed[0]["type"] == "too_short"
        assert parsed[0]["input"] == INVALID_PASSWORD_MARKER

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-031"),
        ],
    )
    def test_filtered_structured_errors_exclude_input(self, unused):
        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate({
                "email": "user@example.com",
                "password": INVALID_PASSWORD_MARKER,
            })

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )
        assert len(errors) == 1
        assert errors[0]["loc"] == ("password",)
        assert errors[0]["type"] == "too_short"
        assert "input" not in errors[0]
        assert "ctx" not in errors[0]
        assert "url" not in errors[0]
        assert INVALID_PASSWORD_MARKER not in repr(errors)

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="SEC-UT-032"),
        ],
    )
    def test_unexpected_field_location_exposure(self, unused):
        payload = {
            "email": "user@example.com",
            "password": "example secure password",
            SYNTHETIC_FIELD_MARKER: "separate-synthetic-value",
        }

        with pytest.raises(ValidationError) as exc_info:
            UserCreate.model_validate(payload)

        errors = exc_info.value.errors(
            include_input=False,
            include_context=False,
            include_url=False,
        )
        assert len(errors) == 1
        assert errors[0]["loc"] == (SYNTHETIC_FIELD_MARKER,)
        assert errors[0]["type"] == "extra_forbidden"
        assert SYNTHETIC_FIELD_MARKER in repr(errors)


def snapshot_compatibility_orm(user):
    return {
        "id": user.id,
        "email": user.email,
        "password_hash": user.password_hash,
        "is_active": user.is_active,
        "created_at": user.created_at,
    }


def assert_compatibility_public_response(response, expected_email, expected_status):
    python_dump = response.model_dump()
    parsed = json.loads(response.model_dump_json())

    assert set(python_dump) == EXPECTED_PUBLIC_FIELDS
    assert set(parsed) == EXPECTED_PUBLIC_FIELDS

    assert type(python_dump["id"]) is int
    assert python_dump["id"] == 100
    assert type(python_dump["email"]) is str
    assert python_dump["email"] == expected_email
    assert type(python_dump["is_active"]) is bool
    assert python_dump["is_active"] is expected_status
    assert isinstance(python_dump["created_at"], datetime)
    assert python_dump["created_at"] == FIXED_CREATED_AT
    assert python_dump["created_at"].tzinfo is timezone.utc

    assert type(parsed["id"]) is int
    assert parsed["id"] == 100
    assert type(parsed["email"]) is str
    assert parsed["email"] == expected_email
    assert type(parsed["is_active"]) is bool
    assert parsed["is_active"] is expected_status
    assert isinstance(parsed["created_at"], str)
    assert parsed["created_at"] in {
        "2026-12-18T12:00:00Z",
        "2026-12-18T12:00:00+00:00",
    }


class TestUserSchemaCompatibility:

    @pytest.mark.parametrize(
        ("raw_email", "expected_email"),
        [
            pytest.param("user@example.com", "user@example.com", id="COMP-UT-001"),
            pytest.param("USER@example.com", "user@example.com", id="COMP-UT-002"),
            pytest.param("USER@EXAMPLE.COM", "user@example.com", id="COMP-UT-003"),
            pytest.param("  user@example.com  ", "user@example.com", id="COMP-UT-004"),
            pytest.param("jos\u00e9@example.com", "jos\u00e9@example.com", id="COMP-UT-005"),
            pytest.param("jose\u0301@example.com", "jos\u00e9@example.com", id="COMP-UT-006"),
            pytest.param("user@xn--bcher-kva.de", "user@b\u00fccher.de", id="COMP-UT-007"),
        ],
    )
    def test_email_create_to_response_compatibility(self, raw_email, expected_email):
        user_create = UserCreate.model_validate({
            "email": raw_email,
            "password": "example secure password",
        })

        assert user_create.email == expected_email

        payload = {
            "id": 100,
            "email": user_create.email,
            "is_active": True,
            "created_at": FIXED_CREATED_AT,
        }
        response = UserResponse.model_validate(payload)
        parsed = json.loads(response.model_dump_json())

        assert response.email == expected_email
        assert set(parsed) == EXPECTED_PUBLIC_FIELDS
        assert parsed["email"] == expected_email

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="COMP-UT-008"),
        ],
    )
    def test_maximum_email_create_to_response_compatibility(self, unused):
        raw_email = construct_ascii_email(254)
        assert len(raw_email) == 254
        assert len(raw_email.split("@")[0]) <= 64
        assert all(1 <= len(label) <= 63 for label in raw_email.split("@")[1].split("."))

        user_create = UserCreate.model_validate({
            "email": raw_email,
            "password": "example secure password",
        })
        assert user_create.email == raw_email
        assert len(user_create.email) == 254
        assert len(user_create.email) <= User.__table__.c.email.type.length

        payload = {
            "id": 100,
            "email": user_create.email,
            "is_active": True,
            "created_at": FIXED_CREATED_AT,
        }
        response = UserResponse.model_validate(payload)

        assert response.email == raw_email
        assert len(response.email) == 254
        assert set(json.loads(response.model_dump_json())) == EXPECTED_PUBLIC_FIELDS

    @pytest.mark.parametrize(
        ("password_fixture", "expected_length"),
        [
            pytest.param("a" * 15, 15, id="COMP-UT-009"),
            pytest.param("a" * 128, 128, id="COMP-UT-010"),
            pytest.param("MixedCASEPassword2026!", 22, id="COMP-UT-011"),
            pytest.param("  SyntheticPassword2026!  ", 26, id="COMP-UT-012"),
            pytest.param("Synthetic\u5bc6\u7801Password\U0001F5102026", 24, id="COMP-UT-013"),
            pytest.param("\U0001F600" * 128, 128, id="COMP-UT-014"),
            pytest.param("Cafe\u0301Password2026!", 18, id="COMP-UT-015"),
            pytest.param(" " * 15, 15, id="COMP-UT-016"),
        ],
    )
    def test_password_security_compatibility(self, password_fixture, expected_length):
        assert len(password_fixture) == expected_length

        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": password_fixture,
        })
        original = user_create.password.get_secret_value()
        assert original == password_fixture
        assert len(original) == expected_length
        assert len(original) >= 15
        assert len(original) <= 128

        if password_fixture == "\U0001F600" * 128:
            assert len(original) == 128
            assert len(original.encode("utf-8")) == 512

        if password_fixture == "Cafe\u0301Password2026!":
            assert original == "Cafe\u0301Password2026!"
            assert original != "Caf\u00e9Password2026!"

        if password_fixture == " " * 15:
            assert original == " " * 15

        generated_hash = hash_password(original)
        hash_column_length = User.__table__.c.password_hash.type.length

        assert isinstance(generated_hash, str)
        assert generated_hash != original
        assert generated_hash.startswith("$argon2id$")
        assert verify_password(original, generated_hash) is True
        assert needs_rehash(generated_hash) is False
        assert hash_column_length is not None
        assert len(generated_hash) <= hash_column_length

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="COMP-UT-017"),
        ],
    )
    def test_canonical_email_orm_response_compatibility(self, unused):
        user_create = UserCreate.model_validate({
            "email": "USER@example.com",
            "password": "example secure password",
        })
        user = User(
            id=100,
            email=user_create.email,
            password_hash="synthetic-placeholder-hash",
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        assert inspect(user).transient
        original_attributes = snapshot_compatibility_orm(user)
        response = UserResponse.model_validate(user)

        assert_compatibility_public_response(response, "user@example.com", True)
        assert snapshot_compatibility_orm(user) == original_attributes
        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="COMP-UT-018"),
        ],
    )
    def test_unicode_email_orm_response_compatibility(self, unused):
        user_create = UserCreate.model_validate({
            "email": "jose\u0301@example.com",
            "password": "example secure password",
        })
        user = User(
            id=100,
            email=user_create.email,
            password_hash="synthetic-placeholder-hash",
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        assert inspect(user).transient
        original_attributes = snapshot_compatibility_orm(user)

        response = UserResponse.model_validate(user)

        assert_compatibility_public_response(response, "jos\u00e9@example.com", True)
        assert snapshot_compatibility_orm(user) == original_attributes
        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="COMP-UT-019"),
        ],
    )
    def test_generated_hash_orm_response_credential_exclusion(self, unused):
        user_create = UserCreate.model_validate({
            "email": "user@example.com",
            "password": "SyntheticPassword2026!",
        })
        original = user_create.password.get_secret_value()
        generated_hash = hash_password(original)

        assert isinstance(generated_hash, str)
        assert generated_hash != original
        assert generated_hash.startswith("$argon2id$")
        assert verify_password(original, generated_hash) is True
        assert needs_rehash(generated_hash) is False
        hash_column_length = User.__table__.c.password_hash.type.length
        assert hash_column_length is not None
        assert len(generated_hash) <= hash_column_length

        user = User(
            id=100,
            email=user_create.email,
            password_hash=generated_hash,
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )
        assert inspect(user).transient
        original_attributes = snapshot_compatibility_orm(user)

        response = UserResponse.model_validate(user)
        serialized = response.model_dump_json()
        parsed = json.loads(serialized)

        assert set(parsed) == EXPECTED_PUBLIC_FIELDS
        assert original not in serialized
        assert generated_hash not in serialized
        assert "password" not in parsed
        assert "password_hash" not in parsed
        for value in parsed.values():
            if isinstance(value, str):
                assert original not in value
                assert generated_hash not in value
        assert_compatibility_public_response(response, "user@example.com", True)
        assert snapshot_compatibility_orm(user) == original_attributes
        assert inspect(user).transient

    @pytest.mark.parametrize(
        "unused",
        [
            pytest.param(None, id="COMP-UT-020"),
        ],
    )
    def test_inactive_user_orm_response_compatibility(self, unused):
        user = User(
            id=100,
            email="user@example.com",
            password_hash="synthetic-placeholder-hash",
            is_active=False,
            created_at=FIXED_CREATED_AT,
        )
        original_status = user.is_active
        original_attributes = snapshot_compatibility_orm(user)

        assert inspect(user).transient
        response = UserResponse.model_validate(user)
        assert_compatibility_public_response(response, "user@example.com", False)
        parsed = json.loads(response.model_dump_json())

        assert response.is_active is False
        assert parsed["is_active"] is False
        assert set(parsed) == EXPECTED_PUBLIC_FIELDS
        assert user.is_active is original_status
        assert snapshot_compatibility_orm(user) == original_attributes
        assert inspect(user).transient

    @pytest.mark.parametrize(
        ("raw_email", "password_fixture", "expected_email"),
        [
            pytest.param(
                "user@example.com",
                "SyntheticPassword2026!",
                "user@example.com",
                id="COMP-UT-021",
            ),
            pytest.param(
                "  USER@EXAMPLE.COM  ",
                "MixedCASEPassword2026!",
                "user@example.com",
                id="COMP-UT-022",
            ),
            pytest.param(
                "jose\u0301@example.com",
                "Synthetic\u5bc6\u7801Password\U0001F5102026",
                "jos\u00e9@example.com",
                id="COMP-UT-023",
            ),
            pytest.param(
                construct_ascii_email(254),
                "a" * 128,
                construct_ascii_email(254),
                id="COMP-UT-024",
            ),
        ],
    )
    def test_complete_component_sequence(
        self,
        raw_email,
        password_fixture,
        expected_email,
    ):
        if expected_email == construct_ascii_email(254):
            assert len(raw_email) == 254
            assert len(password_fixture) == 128
            assert len(raw_email) <= User.__table__.c.email.type.length
            email_column_length = User.__table__.c.email.type.length
            assert email_column_length is not None

        user_create = UserCreate.model_validate({
            "email": raw_email,
            "password": password_fixture,
        })
        original_password = user_create.password.get_secret_value()

        assert user_create.email == expected_email
        assert original_password == password_fixture
        assert len(original_password) >= 15
        assert len(original_password) <= 128
        if expected_email == construct_ascii_email(254):
            assert len(user_create.email) == 254
            assert len(original_password) == 128

        generated_hash = hash_password(original_password)
        hash_column_length = User.__table__.c.password_hash.type.length

        assert isinstance(generated_hash, str)
        assert generated_hash != original_password
        assert generated_hash.startswith("$argon2id$")
        assert verify_password(original_password, generated_hash) is True
        assert needs_rehash(generated_hash) is False
        assert hash_column_length is not None
        assert len(generated_hash) <= hash_column_length

        user = User(
            id=100,
            email=user_create.email,
            password_hash=generated_hash,
            is_active=True,
            created_at=FIXED_CREATED_AT,
        )

        assert inspect(user).transient
        assert user.id == 100
        assert user.email == expected_email
        assert user.password_hash == generated_hash
        assert user.is_active is True
        assert user.created_at == FIXED_CREATED_AT

        original_attributes = snapshot_compatibility_orm(user)

        response = UserResponse.model_validate(user)
        serialized = response.model_dump_json()
        parsed = json.loads(serialized)

        assert_compatibility_public_response(response, expected_email, True)
        assert "password" not in parsed
        assert "password_hash" not in parsed
        assert original_password not in serialized
        assert generated_hash not in serialized
        for value in parsed.values():
            if isinstance(value, str):
                assert original_password not in value
                assert generated_hash not in value

        if expected_email == construct_ascii_email(254):
            assert len(response.email) == 254
        assert snapshot_compatibility_orm(user) == original_attributes
        assert inspect(user).transient


class TestUserSchemaContract:

    @staticmethod
    def user_create_validation_schema():
        return UserCreate.model_json_schema(mode="validation")

    @staticmethod
    def user_create_serialization_schema():
        return UserCreate.model_json_schema(mode="serialization")

    @staticmethod
    def user_response_validation_schema():
        return UserResponse.model_json_schema(mode="validation")

    @staticmethod
    def user_response_serialization_schema():
        return UserResponse.model_json_schema(mode="serialization")

    @staticmethod
    def assert_non_nullable_scalar(property_schema, expected_type):
        assert property_schema["type"] == expected_type
        assert expected_type != "null"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-001")])
    def test_usercreate_root_is_object(self, unused):
        assert self.user_create_validation_schema()["type"] == "object"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-002")])
    def test_usercreate_exact_properties(self, unused):
        assert set(self.user_create_validation_schema()["properties"]) == {
            "email",
            "password",
        }

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-003")])
    def test_usercreate_required_fields(self, unused):
        assert set(self.user_create_validation_schema()["required"]) == {
            "email",
            "password",
        }

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-004")])
    def test_usercreate_additional_properties_false(self, unused):
        assert self.user_create_validation_schema()["additionalProperties"] is False

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-005")])
    def test_usercreate_email_type(self, unused):
        assert self.user_create_validation_schema()["properties"]["email"]["type"] == "string"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-006")])
    def test_usercreate_email_format(self, unused):
        assert self.user_create_validation_schema()["properties"]["email"]["format"] == "email"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-007")])
    def test_usercreate_password_type(self, unused):
        assert self.user_create_validation_schema()["properties"]["password"]["type"] == "string"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-008")])
    def test_usercreate_password_min_length(self, unused):
        assert self.user_create_validation_schema()["properties"]["password"]["minLength"] == 15

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-009")])
    def test_usercreate_password_max_length(self, unused):
        assert self.user_create_validation_schema()["properties"]["password"]["maxLength"] == 128

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-010")])
    def test_usercreate_password_write_only(self, unused):
        assert self.user_create_validation_schema()["properties"]["password"]["writeOnly"] is True

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-011")])
    def test_usercreate_password_format(self, unused):
        assert self.user_create_validation_schema()["properties"]["password"]["format"] == "password"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-012")])
    def test_usercreate_properties_are_non_nullable(self, unused):
        properties = self.user_create_validation_schema()["properties"]
        self.assert_non_nullable_scalar(properties["email"], "string")
        self.assert_non_nullable_scalar(properties["password"], "string")

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-013")])
    def test_usercreate_server_properties_excluded(self, unused):
        properties = set(self.user_create_validation_schema()["properties"])
        protected = {
            "id",
            "password_hash",
            "is_active",
            "created_at",
            "role",
            "is_admin",
            "is_superuser",
            "token",
        }
        assert properties.isdisjoint(protected)

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-014")])
    def test_usercreate_has_no_property_defaults(self, unused):
        properties = self.user_create_validation_schema()["properties"]
        assert "default" not in properties["email"]
        assert "default" not in properties["password"]

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-015")])
    def test_userresponse_root_is_object(self, unused):
        assert self.user_response_serialization_schema()["type"] == "object"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-016")])
    def test_userresponse_exact_properties(self, unused):
        assert set(self.user_response_serialization_schema()["properties"]) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-017")])
    def test_userresponse_required_fields(self, unused):
        assert set(self.user_response_serialization_schema()["required"]) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-018")])
    def test_userresponse_id_type(self, unused):
        assert self.user_response_serialization_schema()["properties"]["id"]["type"] == "integer"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-019")])
    def test_userresponse_email_type(self, unused):
        assert self.user_response_serialization_schema()["properties"]["email"]["type"] == "string"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-020")])
    def test_userresponse_email_format(self, unused):
        assert self.user_response_serialization_schema()["properties"]["email"]["format"] == "email"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-021")])
    def test_userresponse_status_type(self, unused):
        assert self.user_response_serialization_schema()["properties"]["is_active"]["type"] == "boolean"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-022")])
    def test_userresponse_timestamp_type(self, unused):
        assert self.user_response_serialization_schema()["properties"]["created_at"]["type"] == "string"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-023")])
    def test_userresponse_timestamp_format(self, unused):
        assert self.user_response_serialization_schema()["properties"]["created_at"]["format"] == "date-time"

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-024")])
    def test_userresponse_properties_are_non_nullable(self, unused):
        properties = self.user_response_serialization_schema()["properties"]
        expected_types = {
            "id": "integer",
            "email": "string",
            "is_active": "boolean",
            "created_at": "string",
        }
        for name, expected_type in expected_types.items():
            self.assert_non_nullable_scalar(
                properties[name],
                expected_type,
            )

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-025")])
    def test_userresponse_credentials_excluded(self, unused):
        properties = set(self.user_response_serialization_schema()["properties"])
        assert "password" not in properties
        assert "password_hash" not in properties

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-026")])
    def test_userresponse_privilege_properties_excluded(self, unused):
        properties = set(self.user_response_serialization_schema()["properties"])
        assert properties.isdisjoint({"role", "is_admin", "is_superuser", "token"})

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-027")])
    def test_usercreate_validation_mode_contract(self, unused):
        schema = self.user_create_validation_schema()
        assert schema["type"] == "object"
        assert set(schema["required"]) == {"email", "password"}
        assert set(schema["properties"]) == {"email", "password"}
        assert schema["additionalProperties"] is False

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-028")])
    def test_usercreate_serialization_mode_metadata(self, unused):
        schema = self.user_create_serialization_schema()
        password = schema["properties"]["password"]
        assert password["type"] == "string"
        assert password["format"] == "password"
        assert password["minLength"] == 15
        assert password["maxLength"] == 128
        assert password["writeOnly"] is True

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-029")])
    def test_userresponse_validation_mode_inventory(self, unused):
        schema = self.user_response_validation_schema()
        assert set(schema["properties"]) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }
        assert set(schema["required"]) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }

    @pytest.mark.parametrize("unused", [pytest.param(None, id="JSC-UT-030")])
    def test_userresponse_serialization_mode_inventory(self, unused):
        schema = self.user_response_serialization_schema()
        assert set(schema["properties"]) == {
            "id",
            "email",
            "is_active",
            "created_at",
        }
        assert "password" not in schema["properties"]
        assert "password_hash" not in schema["properties"]
