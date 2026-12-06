import pytest
from pydantic import ValidationError

from app.core.errors import AppError
from app.modules.core.auth_schemas import RegisterRequest
from app.modules.core.models import Role
from app.modules.core.password_policy import validate_new_password


def test_guardian_registration_boundary() -> None:
    RegisterRequest(email="family@example.org", password="a" * 8)
    validate_new_password("a" * 8, [Role.GUARDIAN])
    with pytest.raises(ValidationError):
        RegisterRequest(email="family@example.org", password="a" * 7)


@pytest.mark.parametrize("roles", [[], [Role.OWNER_ADMIN], [Role.GUARDIAN, Role.OWNER_ADMIN]])
def test_other_accounts_keep_longer_minimum(roles: list[Role]) -> None:
    with pytest.raises(AppError):
        validate_new_password("a" * 11, roles)
    validate_new_password("a" * 12, roles)
