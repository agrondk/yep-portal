import argparse
import getpass
from datetime import UTC, date, datetime

from sqlalchemy import select, update

from app.core import audit
from app.core.config import get_settings
from app.core.database import SessionLocal, engine
from app.core.errors import AppError
from app.core.security import hash_password
from app.modules.core.auth_service import (
    active_roles,
    begin_mfa_setup,
    normalize_email,
    revoke_all_sessions,
    verify_totp,
)
from app.modules.core.models import (
    Organization,
    Role,
    RoleAssignment,
    ScopeType,
    User,
    UserStatus,
    VerificationToken,
)
from app.modules.core.password_policy import validate_new_password


def admin_create(email: str | None) -> None:
    address = normalize_email(email or input("Administrator email: "))
    password = getpass.getpass("Password (minimum 12 characters): ")
    if len(password) < 12:
        raise SystemExit("Password must contain at least 12 characters.")
    now = datetime.now(UTC)
    with SessionLocal.begin() as db:
        if db.scalar(select(User.id).where(User.email == address)) is not None:
            raise SystemExit("A user with this email already exists.")
        organization = db.scalar(select(Organization))
        if organization is None:
            organization = Organization(
                name="Young Engineers Prishtina",
                timezone="Europe/Belgrade",
                default_locale="sq",
                reporting_year_start_month=1,
                created_at=now,
            )
            db.add(organization)
            db.flush()
        user = User(
            email=address,
            password_hash=hash_password(password),
            locale="sq",
            status=UserStatus.ACTIVE,
            mfa_enabled=False,
            email_verified_at=now,
            created_at=now,
        )
        if get_settings().app_env == "production":
            secret, _ = begin_mfa_setup(user)
            print("Enroll this key in your authenticator on this private terminal:", secret)
            if not verify_totp(user, getpass.getpass("Authenticator code: ")):
                raise SystemExit("Code did not match; no administrator was created.")
            user.mfa_enabled = True
        db.add(user)
        db.flush()
        db.add(
            RoleAssignment(
                user_id=user.id,
                role=Role.OWNER_ADMIN,
                scope_type=ScopeType.ORGANIZATION,
                scope_id=None,
                valid_from=date.today(),
                granted_by=user.id,
                created_at=now,
            )
        )
    print(f"Administrator created: {address}")


def local_password_reset(email: str) -> None:
    if (
        get_settings().app_env != "development"
        or engine.url.host not in {"localhost", "127.0.0.1"}
        or engine.url.database != "yep"
    ):
        raise SystemExit(
            "This recovery command is only available on the local development database."
        )
    password = getpass.getpass("New password (parents: 8+ characters; other accounts: 12+): ")
    if password != getpass.getpass("Confirm new password: "):
        raise SystemExit("Confirmation did not match. Nothing changed.")
    with SessionLocal.begin() as db:
        user = db.scalar(select(User).where(User.email == normalize_email(email)).with_for_update())
        if user is None or user.status != UserStatus.ACTIVE or not user.email_verified_at:
            raise SystemExit("No active verified account with that email.")
        try:
            validate_new_password(password, active_roles(db, user.id))
        except AppError as exc:
            raise SystemExit(exc.message) from exc
        user.password_hash = hash_password(password)
        revoke_all_sessions(db, user.id)
        db.execute(
            update(VerificationToken)
            .where(
                VerificationToken.user_id == user.id,
                VerificationToken.purpose == "password_reset",
                VerificationToken.used_at.is_(None),
            )
            .values(used_at=datetime.now(UTC))
        )
        audit.record(
            db,
            audit.AuditInput(
                action="auth.password_reset_local",
                actor_type="system",
                entity_type="user_account",
                entity_id=user.id,
                reason="Local operator recovery",
            ),
        )
    print("Password changed. Sign in with the new password.")


def seed_demo() -> None:
    print("Demo seed skeleton ready. Business-module demo records are added by their modules.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="yep-portal")
    subcommands = parser.add_subparsers(dest="command", required=True)
    admin = subcommands.add_parser("admin-create")
    admin.add_argument("--email")
    reset = subcommands.add_parser("local-password-reset")
    reset.add_argument("--email", required=True)
    subcommands.add_parser("seed-demo")
    args = parser.parse_args()
    if args.command == "admin-create":
        admin_create(args.email)
    elif args.command == "local-password-reset":
        local_password_reset(args.email)
    else:
        seed_demo()


if __name__ == "__main__":
    main()
