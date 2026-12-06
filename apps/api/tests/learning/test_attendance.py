from datetime import date, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.modules.core.models import Role, RoleAssignment, ScopeType
from app.modules.learning.models import Attendance, AttendanceCorrection, SessionDelivery
from app.modules.scheduling.models import ClassSession
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import application, course, create_offer, post
from tests.scheduling.test_cohorts import cohort


@pytest.fixture
def classroom(db: Session) -> tuple[TestClient, TestClient, TestClient, str, str, date]:
    _, staff = account(db, Role.OWNER_ADMIN)
    teacher, instructor = account(db, Role.INSTRUCTOR)
    _, parent = account(db)
    household(parent)
    today = datetime.now(ZoneInfo(get_settings().organization_timezone)).date()
    start = today - timedelta(days=9)
    db.scalars(
        select(RoleAssignment).where(RoleAssignment.user_id == teacher.id)
    ).one().valid_from = start
    o = course(db)
    o.start_date = start
    o.end_date = today + timedelta(days=2)
    key = cohort(staff, o, "Bricks")
    post(
        staff, f"/cohorts/{key}/instructors", {"user_id": str(teacher.id), "valid_from": str(start)}
    )
    child, app = application(parent, staff, o)
    offer = create_offer(staff, app)
    en = post(parent, f"/me/offers/{offer['id']}/accept")["id"]
    for doc in parent.get(PREFIX + "/me/consents").json()["documents"]:
        if doc["required"]:
            post(
                parent,
                "/me/consents",
                {"child_id": child, "consent_document_id": doc["id"], "accepted": True},
            )
    post(
        staff,
        f"/cohorts/{key}/learners",
        {"enrollment_id": en, "joined_on": str(today - timedelta(days=5))},
    )
    return staff, instructor, parent, key, child, today


def schedule(staff: TestClient, key: str, day: date) -> str:
    start = datetime.combine(day, time(10), ZoneInfo(get_settings().organization_timezone))
    return post(
        staff,
        f"/cohorts/{key}/sessions",
        {"start_at": start.isoformat(), "end_at": (start + timedelta(minutes=45)).isoformat()},
    )["id"]


def mark(client: TestClient, key: str, child: str, status: str):
    return client.put(
        f"{PREFIX}/sessions/{key}/attendance",
        json={"marks": [{"child_id": child, "status": status}]},
    )


def test_rate_and_visibility(db: Session, classroom, monkeypatch: pytest.MonkeyPatch) -> None:
    staff, teacher, parent, key, child, today = classroom
    _, other = account(db)
    household(other)
    _, other_teacher = account(db, Role.INSTRUCTOR)
    for days, status in [
        (7, None),
        (5, "present"),
        (4, "late"),
        (3, "excused"),
        (2, None),
        (1, "absent"),
    ]:
        session = schedule(staff, key, today - timedelta(days=days))
        path = f"{PREFIX}/sessions/{session}"
        assert other_teacher.get(path + "/roster").status_code == 404
        assert mark(other_teacher, session, child, "present").status_code == 404
        assert parent.get(path + "/roster").status_code == 403
        assert staff.get(path + "/roster").status_code == 403
        if days == 7:
            assert teacher.get(path + "/roster").json() == []
            assert mark(teacher, session, child, "present").status_code == 404
        if status:
            assert mark(teacher, session, child, status).is_success
        body = {
            "topic": "Bridge",
            "activities": "Building",
            "observations": "Private instructor notes",
        }
        assert other_teacher.put(path + "/delivery", json=body).status_code == 404
        assert teacher.put(path + "/delivery", json=body).is_success
        assert teacher.put(path + "/delivery", json=body).is_success
        assert (
            teacher.put(path + "/delivery", json={**body, "topic": "Different"}).status_code == 409
        )
    pending = schedule(staff, key, today)
    assert [s["id"] for s in teacher.get(PREFIX + "/my/sessions/today").json()] == [pending]
    assert other_teacher.get(PREFIX + "/my/sessions/today").json() == []
    assert db.scalar(select(func.count()).select_from(SessionDelivery)) == 6
    path = f"{PREFIX}/me/children/{child}/attendance"
    assert other.get(path).status_code == 404
    result = parent.get(path)
    assert "observations" not in result.text and "Private instructor" not in result.text
    assert (
        result.json()["attended"],
        result.json()["denominator"],
        result.json()["percentage"],
    ) == (2, 4, 50)
    assert len(result.json()["sessions"]) == 5
    monkeypatch.setattr(get_settings(), "attendance_exclude_excused", False)
    assert parent.get(path).json()["percentage"] == 40


def test_corrections_scope_lock_and_atomicity(
    db: Session, classroom, monkeypatch: pytest.MonkeyPatch
) -> None:
    staff, teacher, parent, key, child, today = classroom
    session = schedule(staff, key, today - timedelta(days=1))
    monkeypatch.setattr(get_settings(), "attendance_lock_hours", 240)
    path = f"{PREFIX}/sessions/{session}/attendance"
    bad = teacher.put(
        path,
        json={
            "marks": [
                {"child_id": child, "status": "absent"},
                {"child_id": str(uuid4()), "status": "late"},
            ]
        },
    )
    assert bad.status_code == 404 and not db.scalar(select(Attendance.id))
    result = mark(teacher, session, child, "absent")
    assert result.is_success
    mid = result.json()[0]["attendance_id"]
    assert mark(teacher, session, child, "late").is_success
    monkeypatch.setattr(get_settings(), "attendance_lock_hours", 0)
    assert mark(teacher, session, child, "late").is_success
    assert mark(teacher, session, child, "present").status_code == 409
    change = {
        "attendance_id": mid,
        "old_status": "late",
        "new_status": "present",
        "reason": "Arrival confirmed",
    }
    correct = PREFIX + "/attendance/corrections"
    assert parent.post(correct, json=change).status_code == 403
    assert teacher.post(correct, json=change).status_code == 403
    u, local = account(db, Role.OPERATIONS_COORDINATOR)
    grant = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == u.id)).one()
    grant.scope_type, grant.scope_id = ScopeType.LOCATION, uuid4()
    assert local.post(correct, json=change).status_code == 404
    assert staff.post(correct, json={**change, "reason": " "}).status_code == 422
    assert staff.post(correct, json=change).status_code == 201
    assert staff.post(correct, json=change).status_code == 409
    assert local.get(correct).json() == []
    history = staff.get(correct, params={"session_id": session}).json()
    assert [(r["old_status"], r["new_status"]) for r in history] == [
        ("late", "present"),
        ("absent", "late"),
    ]
    assert history[0]["reason"] == "Arrival confirmed"
    assert db.get_one(Attendance, UUID(mid)).status == "absent"
    assert db.scalar(select(func.count()).select_from(AttendanceCorrection)) == 2
    assert teacher.get(f"{PREFIX}/sessions/{session}/roster").json()[0]["status"] == "present"


def test_session_guards(db: Session, classroom) -> None:
    staff, teacher, parent, key, child, today = classroom
    day = today + timedelta(days=1)
    session = schedule(staff, key, day)
    assert mark(teacher, session, child, "present").status_code == 409
    start = datetime.combine(day, time(10, 15), ZoneInfo(get_settings().organization_timezone))
    payload = {"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()}
    endpoint = f"{PREFIX}/cohorts/{key}/sessions"
    assert staff.post(endpoint, json=payload).status_code == 409
    assert teacher.post(endpoint, json=payload).status_code == 403
    old = schedule(staff, key, today - timedelta(days=1))
    row = db.get_one(ClassSession, UUID(old))
    row.status = "cancelled"
    db.commit()
    assert mark(teacher, old, child, "present").status_code == 409
    assert (
        teacher.put(
            f"{PREFIX}/sessions/{old}/delivery", json={"topic": "x", "activities": "y"}
        ).status_code
        == 409
    )
    assert parent.get(f"{PREFIX}/me/children/{child}/attendance").json()["percentage"] is None
