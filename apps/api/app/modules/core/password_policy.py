from collections.abc import Iterable

from app.core.errors import AppError
from app.modules.core.models import Role

GUARDIAN_MIN = 8
OTHER_MIN = 12
PASSWORD_MAX = 128


def validate_new_password(password: str, roles: Iterable[Role]) -> None:
    minimum = GUARDIAN_MIN if set(roles) == {Role.GUARDIAN} else OTHER_MIN
    if not minimum <= len(password) <= PASSWORD_MAX:
        raise AppError(
            "PASSWORD_LENGTH", f"Password must be {minimum} to {PASSWORD_MAX} characters.", 422
        )
