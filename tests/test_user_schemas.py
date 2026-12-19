import pytest
from collections import Counter
from pydantic import SecretStr, ValidationError

from schemas import UserCreate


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
