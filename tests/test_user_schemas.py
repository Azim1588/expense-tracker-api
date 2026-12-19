import pytest
from pydantic import ValidationError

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
