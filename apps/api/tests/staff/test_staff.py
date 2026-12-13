from datetime import date, time
from uuid import UUID

from app.modules.core.models import Location, Role
from app.modules.scheduling.models import RecurrenceRule
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_workflow import course, post
from tests.scheduling.test_cohorts import cohort


def test_assignment_warnings_and_rate_privacy(db):
    _, owner = account(db, Role.OWNER_ADMIN)
    _, ops = account(db, Role.OPERATIONS_COORDINATOR)
    user, teacher = account(db, Role.INSTRUCTOR)
    o = course(db)
    key = cohort(owner, o, "M07 demo")
    day = date.today()
    org = db.get_one(Location, o.location_id).organization_id
    p = post(
        owner,
        "/staff",
        {
            "user_id": str(user.id),
            "organization_id": str(org),
            "employment_type": "contractor",
            "start_date": str(day),
        },
    )
    base = PREFIX + "/staff/" + p["id"]
    assert ops.get(base).is_success and teacher.get(base).status_code == 403
    assert owner.put(
        base + "/qualifications",
        json={"program_id": str(o.program_id), "level": "qualified", "certified_at": str(day)},
    ).is_success
    assert owner.put(
        base + "/availability",
        json={
            "windows": [],
            "absences": [{"valid_from": str(day), "valid_to": str(day), "reason": "Test"}],
        },
    ).is_success
    db.add(
        RecurrenceRule(
            cohort_id=UUID(key),
            weekday=day.weekday(),
            start_time=time(9),
            end_time=time(10),
            timezone="Europe/Belgrade",
            valid_from=day,
            valid_to=day,
        )
    )
    db.commit()
    result = post(owner, f"/cohorts/{key}/instructors", {"user_id": str(user.id)})
    assert result["warnings"] == ["outside_availability"]
    rate = {"basis": "per_hour", "amount": "22.50", "valid_from": str(day)}
    assert owner.post(base + "/rates", json=rate).is_success
    assert owner.post(base + "/rates", json=rate).status_code == 409
    assert ops.get(base + "/rates").status_code == teacher.get(base + "/rates").status_code == 403
    assert owner.delete(base).json()["end_date"] == str(day)
