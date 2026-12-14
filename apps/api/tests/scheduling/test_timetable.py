from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.errors import AppError
from app.modules.core.models import AuditEvent, OutboxMessage, Role, RoleAssignment, ScopeType
from app.modules.scheduling.models import ClassSession
from app.modules.scheduling.timetable import instant
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import application, course, create_offer, post
from tests.scheduling.test_cohorts import cohort


def times(day: date, hour: int = 10) -> dict:
    start = datetime.combine(day, time(hour), ZoneInfo("Europe/Belgrade"))
    return {"start_at": start.isoformat(), "end_at": (start + timedelta(hours=1)).isoformat()}


def test_rule_exceptions_history_and_dst(db: Session) -> None:
    _, staff = account(db, Role.OWNER_ADMIN)
    day = date.today() + timedelta(days=1)
    o = course(db)
    o.start_date, o.end_date = day - timedelta(days=8), day + timedelta(days=30)
    key = cohort(staff, o, "A")
    rule = {
        "weekday": day.weekday(),
        "start_time": "10:00",
        "end_time": "11:00",
        "valid_from": str(o.start_date),
        "valid_to": str(o.end_date),
    }
    rid = post(staff, f"/cohorts/{key}/rules", rule)["id"]
    holiday = post(
        staff,
        "/holidays",
        {"day": str(day + timedelta(days=7)), "name_sq": "Pushim", "name_en": "Holiday"},
    )
    url = f"/cohorts/{key}/generate-sessions?from={o.start_date}&to={day + timedelta(days=21)}"
    result = post(staff, url)
    assert (result["created"], result["holidays_skipped"]) == (4, 1)
    assert post(staff, url)["created"] == 0
    rows = list(
        db.scalars(
            select(ClassSession)
            .where(ClassSession.cohort_id == UUID(key))
            .order_by(ClassSession.start_at)
        )
    )
    rows[0].status = "delivered"
    db.commit()
    original = rows[0].start_at
    post(staff, f"/sessions/{rows[1].id}/cancel", {"reason": "Instructor unavailable"})
    moved = post(
        staff,
        f"/sessions/{rows[2].id}/move",
        {**times(rows[2].session_date, 14), "reason": "Later class"},
    )
    assert staff.put(
        f"{PREFIX}/cohorts/{key}/rules/{rid}",
        json={**rule, "start_time": "11:00", "end_time": "12:00"},
    ).is_success
    for row in rows:
        db.refresh(row)
    assert rows[0].start_at == original and rows[0].status == "delivered"
    assert rows[1].status == "cancelled" and rows[2].status == "moved"
    assert db.get_one(ClassSession, UUID(moved["id"])).start_at.hour != rows[3].start_at.hour
    assert post(staff, url)["created"] == 0
    assert staff.delete(PREFIX + "/holidays/" + holiday["id"]).status_code == 204
    outside_window = day + timedelta(days=28)
    assert not db.scalar(
        select(ClassSession.id).where(
            ClassSession.cohort_id == UUID(key), ClassSession.occurrence_date == outside_window
        )
    )
    assert post(staff, url)["created"] == 1
    assert not staff.post(f"{PREFIX}/sessions/{rows[0].id}/cancel", json={"reason": "x"}).is_success
    with pytest.raises(AppError):
        instant(date(2027, 3, 28), time(2, 30), ZoneInfo("Europe/Belgrade"))
    assert instant(date(2027, 10, 31), time(2, 30), ZoneInfo("Europe/Belgrade")) == datetime(
        2027, 10, 31, 0, 30, tzinfo=UTC
    )


def test_conflicts_and_scoped_holidays(db: Session) -> None:
    _, owner = account(db, Role.OWNER_ADMIN)
    user, ops = account(db, Role.OPERATIONS_COORDINATOR)
    teacher, _ = account(db, Role.INSTRUCTOR)
    day = date.today() + timedelta(days=1)
    o = course(db)
    o.start_date = o.end_date = day
    a, b = cohort(owner, o, "A"), cohort(owner, o, "B")
    for key in [a, b]:
        post(owner, f"/cohorts/{key}/instructors", {"user_id": str(teacher.id)})
    post(owner, f"/cohorts/{a}/sessions", times(day))
    endpoint = f"{PREFIX}/cohorts/{b}/sessions"
    assert owner.post(endpoint, json=times(day)).status_code == 409
    assert (
        ops.post(endpoint, json={**times(day), "override_reason": "not an owner"}).status_code
        == 409
    )
    assert (
        owner.post(
            endpoint, json={**times(day), "override_reason": "Approved joint workshop"}
        ).status_code
        == 201
    )
    assert (
        db.scalar(select(AuditEvent.reason).where(AuditEvent.action == "conflict.overridden"))
        == "Approved joint workshop"
    )
    h = post(owner, "/holidays", {"day": str(day), "name_sq": "Pushim", "name_en": "Holiday"})
    g = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == user.id)).one()
    g.scope_type, g.scope_id = ScopeType.LOCATION, o.location_id
    db.commit()
    assert ops.delete(PREFIX + "/holidays/" + h["id"]).status_code == 404
    assert (
        ops.post(
            PREFIX + "/holidays", json={"day": str(day), "name_sq": "a", "name_en": "b"}
        ).status_code
        == 404
    )


def test_calendars_and_exactly_once_move_notifications(db: Session) -> None:
    _, owner = account(db, Role.OWNER_ADMIN)
    person, parent = account(db)
    _, outside = account(db)
    household(parent)
    household(outside)
    school, coordinator = account(db, Role.SCHOOL_COORDINATOR)
    teacher, instructor = account(db, Role.INSTRUCTOR)
    day = date.today() + timedelta(days=1)
    o = course(db)
    o.start_date, o.end_date = day, day + timedelta(days=20)
    partner = uuid4()
    o.partner_id = partner
    grant = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == school.id)).one()
    grant.scope_type, grant.scope_id = ScopeType.PARTNER, partner
    key = cohort(owner, o, "Visible")
    post(owner, f"/cohorts/{key}/instructors", {"user_id": str(teacher.id)})
    child, app = application(parent, owner, o)
    offer = create_offer(owner, app)
    enrollment = post(parent, f"/me/offers/{offer['id']}/accept")["id"]
    for doc in parent.get(PREFIX + "/me/consents").json()["documents"]:
        if doc["required"]:
            post(
                parent,
                "/me/consents",
                {"child_id": child, "consent_document_id": doc["id"], "accepted": True},
            )
    post(owner, f"/cohorts/{key}/learners", {"enrollment_id": enrollment})
    sid = post(owner, f"/cohorts/{key}/sessions", times(day))["id"]
    assert set(
        db.scalars(
            select(OutboxMessage.recipient_user_id).where(
                OutboxMessage.template_key == "schedule.scheduled"
            )
        )
    ) == {person.id, school.id}
    another = course(db)
    another.start_date = another.end_date = day
    hidden = cohort(owner, another, "Hidden")
    post(owner, f"/cohorts/{hidden}/sessions", times(day))
    path = f"{PREFIX}/calendar?from={day}&to={day}&view="
    for client, view in [(parent, "family"), (coordinator, "school"), (instructor, "instructor")]:
        response = client.get(path + view)
        assert response.is_success, response.text
        assert [x["id"] for x in response.json()] == [sid]
    assert outside.get(path + "family").json() == []
    assert parent.get(path + "location").status_code == 403
    assert len(owner.get(path + "location").json()) == 2
    change = {**times(day, 14), "reason": "Room change"}
    new = post(owner, f"/sessions/{sid}/move", change)
    assert post(owner, f"/sessions/{sid}/move", change)["id"] == new["id"]
    assert [x["id"] for x in parent.get(path + "family").json()] == [new["id"]]
    messages = list(
        db.scalars(
            select(OutboxMessage).where(
                OutboxMessage.template_key == "schedule.moved", OutboxMessage.channel == "email"
            )
        )
    )
    assert len(messages) == 2 and {m.recipient_user_id for m in messages} == {person.id, school.id}
    far = post(owner, f"/cohorts/{key}/sessions", times(day + timedelta(days=14)))
    post(owner, f"/sessions/{far['id']}/cancel", {"reason": "Closed"})
    assert not db.scalar(
        select(func.count())
        .select_from(OutboxMessage)
        .where(OutboxMessage.template_key == "schedule.cancelled")
    )
