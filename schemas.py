from datetime import date, datetime, timezone
from decimal import Decimal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    ValidatorFunctionWrapHandler,
    field_validator,
)

from pydantic_core import PydanticCustomError


class ExpenseBase(BaseModel):

    name: str = Field(
        min_length=1,
        max_length=100
    )

    amount: Decimal = Field(
        gt=0,
        max_digits=12,
        decimal_places=2
    )

    category: str = Field(
        min_length=1,
        max_length=50
    )

    date: date


class ExpenseCreate(ExpenseBase):
    pass


class ExpenseUpdate(ExpenseBase):
    pass


class ExpenseResponse(ExpenseBase):

    id: int

    model_config = ConfigDict(
        from_attributes=True
    )


class UserCreate(BaseModel):
    """Validate and normalize user registration input."""

    model_config = ConfigDict(
        extra="forbid",
        hide_input_in_errors=True,
    )

    email: EmailStr

    password: SecretStr = Field(
        min_length=15,
        max_length=128,
    )

    @field_validator("email", mode="before")
    @classmethod
    def normalize_email(cls, value: object) -> str:
        """Enforce email input type and normalize its value."""

        if value is None:
            raise PydanticCustomError(
                "null_not_allowed",
                "Email cannot be null.",
            )

        if not isinstance(value, str):
            raise PydanticCustomError(
                "invalid_type",
                "Email must be a string.",
            )

        value = value.strip()

        if "<" in value or ">" in value:
            raise PydanticCustomError(
                "invalid_email",
                "Display-name format is not allowed.",
            )

        return value.lower()

    @field_validator("email", mode="after")
    @classmethod
    def validate_normalized_email(cls, value: str) -> str:
        """Enforce canonical email constraints."""

        if value != value.lower():
            raise PydanticCustomError(
                "invalid_email",
                "Email is not normalized.",
            )

        if len(value) > 254:
            raise PydanticCustomError(
                "email_too_long",
                "Email exceeds maximum length.",
            )

        return value

    @field_validator("password", mode="before")
    @classmethod
    def validate_password_type(cls, value: object) -> str:
        """Require a non-null password string without coercion."""

        if value is None:
            raise PydanticCustomError(
                "null_not_allowed",
                "Password cannot be null.",
            )

        if not isinstance(value, str):
            raise PydanticCustomError(
                "invalid_type",
                "Password must be a string.",
            )

        return value

    @field_validator("password", mode="after")
    @classmethod
    def validate_password_encoding(
        cls,
        value: SecretStr,
    ) -> SecretStr:
        """Ensure compatibility with UTF-8 password hashing."""

        try:
            value.get_secret_value().encode("utf-8")

        except UnicodeEncodeError:
            raise PydanticCustomError(
                "invalid_value",
                "Password contains invalid Unicode characters.",
            ) from None

        return value


class UserResponse(BaseModel):
    """Validate and serialize public user information."""

    model_config = ConfigDict(
        from_attributes=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    id: StrictInt
    email: EmailStr
    is_active: StrictBool
    created_at: AwareDatetime = Field(strict=True)

    @field_validator("email", mode="wrap")
    @classmethod
    def validate_canonical_email(
        cls,
        value: object,
        handler: ValidatorFunctionWrapHandler,
    ) -> str:
        if not isinstance(value, str):
            raise ValueError("Email must be a string.")

        if value != value.strip():
            raise ValueError(
                "Email contains surrounding whitespace."
            )

        if value != value.lower():
            raise ValueError("Email is not lowercase.")

        if "<" in value or ">" in value:
            raise ValueError(
                "Display-name format is not allowed."
            )

        if len(value) > 254:
            raise ValueError(
                "Email exceeds maximum length."
            )

        validated = handler(value)

        if validated != value:
            raise ValueError("Email is not canonical.")

        return validated

    @field_validator("created_at", mode="after")
    @classmethod
    def normalize_created_at(
        cls,
        value: datetime,
    ) -> datetime:
        return value.astimezone(timezone.utc)
