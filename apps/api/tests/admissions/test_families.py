"""Run against the migrated Compose postgres-test service."""

import os
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.main import app
from app.modules.admissions.models import HouseholdInvitation
from app.modules.core.auth_service import create_session
from app.modules.core.models import (
    AuditEvent,
    FileObject,
    OutboxMessage,
    Role,
    RoleAssignment,
    ScopeType,
    User,
    UserStatus,
)

PREFIX = "/api/v1"
CHILD = {"first_name": "Demo", "last_name": "Example", "date_of_birth": "2017-04-02"}


@pytest.fixture
def db() -> Iterator[Session]:
    engine = create_engine(
        os.environ.get(
            "YEP_TEST_DATABASE_URL",
            "postgresql+psycopg://yep:yep_test_password@127.0.0.1:5433/yep_test",
        )
    )
    with engine.connect() as conn, conn.begin() as outer:
        with Session(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            app.dependency_overrides[get_db] = lambda: session
            try:
                yield session
            finally:
                app.dependency_overrides.pop(get_db)
        outer.rollback()
    engine.dispose()


def account(db: Session, role: Role = Role.GUARDIAN) -> tuple[User, TestClient]:
    now = datetime.now(UTC)
    user = User(
        email=f"demo-{uuid4()}@example.org",
        locale="en",
        status=UserStatus.ACTIVE,
        email_verified_at=now,
        created_at=now,
    )
    db.add(user)
    db.flush()
    db.add(
        RoleAssignment(
            user_id=user.id,
            role=role,
            scope_type=ScopeType.ORGANIZATION,
            valid_from=date.today(),
            granted_by=user.id,
            created_at=now,
        )
    )
    _, token = create_session(db, user)
    db.commit()
    client = TestClient(app)
    client.cookies.update({"yep_session": token, "yep_csrf": "test-csrf"})
    client.headers.update({"X-CSRF-Token": "test-csrf"})
    return user, client


def household(client: TestClient) -> str:
    result = client.post(PREFIX + "/me/household", json={"name": "Demo family"})
    assert result.status_code == 201, result.text
    return result.json()["id"]


def test_family_records_are_private(db: Session) -> None:
    actor, first = account(db)
    _, other = account(db)
    _, staff = account(db, Role.OWNER_ADMIN)
    family = household(first)
    household(other)
    children = PREFIX + "/me/children"
    child = first.post(children, json=CHILD).json()["id"]
    assert first.post(children, json={**CHILD, "first_name": "Second"}).status_code == 201
    assert len(first.get(children).json()) == 2
    assert other.get(children).json() == []
    path = f"{children}/{child}"
    assert other.get(path).status_code == other.put(path, json=CHILD).status_code == 404
    assert other.delete(path).status_code == 404
    care = f"{PREFIX}/admissions/households/{family}/children/{child}/care"
    assert (
        staff.put(care, json={"support_needs_note": "Synthetic restricted note"}).status_code == 200
    )
    assert first.get(care).status_code == 403
    assert "support_needs_note" not in first.get(path).json()
    assert other.get(PREFIX + "/admin/audit-events").status_code == 403
    from uuid import UUID

    file = FileObject(
        bucket="test",
        object_key=str(uuid4()),
        original_name="demo.pdf",
        mime="application/pdf",
        size=1,
        sha256="0" * 64,
        owner_entity_type="child",
        owner_entity_id=UUID(child),
        uploaded_by=actor.id,
        scope_refs={},
        created_at=datetime.now(UTC),
    )
    db.add(file)
    db.commit()
    assert other.get(f"{PREFIX}/files/{file.id}/url").status_code == 403
    assert (
        other.post(
            f"{PREFIX}/files",
            data={"owner_entity_type": "child", "owner_entity_id": child},
            files={"file": ("demo.pdf", b"test", "application/pdf")},
        ).status_code
        == 403
    )
    assert first.put(path, json={**CHILD, "grade": "3"}).json()["grade"] == "3"
    assert first.delete(path).status_code == 204
    assert first.get(path).status_code == 404
    assert len(first.get(children).json()) == 1
    assert db.scalar(select(AuditEvent).where(AuditEvent.action == "child.archived")) is not None


def test_link_requires_unexpired_email_bound_invitation(db: Session) -> None:
    _, first = account(db)
    recipient, second = account(db)
    _, stranger = account(db)
    family = household(first)
    path = PREFIX + "/me/household/invitations"

    def invitation() -> tuple[HouseholdInvitation, str]:
        result = first.post(path, json={"email": recipient.email})
        assert result.status_code == 201
        from uuid import UUID

        row = db.get(HouseholdInvitation, UUID(result.json()["id"]))
        assert row is not None
        mail = db.scalars(
            select(OutboxMessage).where(OutboxMessage.dedupe_key == f"household-invite:{row.id}")
        ).one()
        return row, mail.payload["invitation_code"]

    row, code = invitation()
    assert row.token_hash != code
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert second.post(path + "/accept", json={"token": code}).status_code == 400
    _, code = invitation()
    assert stranger.post(path + "/accept", json={"token": code}).status_code == 400
    assert second.get(PREFIX + "/me/household").status_code == 404
    assert second.post(path + "/accept", json={"token": code}).json()["id"] == family
    assert second.post(path + "/accept", json={"token": code}).status_code == 400
    assert second.post(PREFIX + "/me/household", json={"name": "Other"}).status_code == 409
    assert first.delete(f"{PREFIX}/me/household/guardians/{recipient.id}").status_code == 204
    assert second.get(PREFIX + "/me/children").status_code == 404
