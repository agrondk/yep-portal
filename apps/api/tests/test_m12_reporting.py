from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select

from app.modules.admissions.models import Application, Child, Enrollment, Offer
from app.modules.core.models import Location, Organization, Role, RoleAssignment
from app.modules.reporting.service import bounds
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course


def test_reporting_year(db):
    org = db.get_one(Location, course(db).location_id).organization_id
    db.get_one(Organization, org).reporting_year_start_month = 9
    _, owner = account(db, Role.OWNER_ADMIN)
    _, guardian = account(db)
    path = f"{PREFIX}/reports/enrollment-delivery?org={org}&period=YTD&end=2026-04-30"
    result = owner.get(path)
    assert result.status_code == 200, result.text
    assert result.json()["start"] == "2025-09-01"
    assert result.json()["metrics"] == {
        "confirmed_children": 0,
        "new_enrollments": 0,
        "delivered_sessions": 0,
    }
    assert guardian.get(path).status_code == 404
    assert bounds("MTD", date(2026, 4, 30), None, 9)[0] == date(2026, 4, 1)


def test_delivery_deduplicates_across_programs_and_honors_local_midnight(db):
    first, second = course(db), course(db)
    second.location_id = first.location_id
    org = db.get_one(Location, first.location_id).organization_id
    db.get_one(Organization, org).timezone = "Europe/Belgrade"
    # April 1 locally, still March 31 in UTC.
    confirmed = datetime(2026, 3, 31, 22, 30, tzinfo=UTC)
    child = Child(
        first_name="Test", last_name="Only", date_of_birth=date(2017, 1, 1), created_at=confirmed
    )
    db.add(child)
    db.flush()
    for offering in (first, second):
        db.add(
            Enrollment(
                offering_id=offering.id,
                child_id=child.id,
                status="confirmed",
                confirmed_at=confirmed,
                pending_reasons=[],
                documents_received=[],
                funding="family",
                created_at=confirmed,
            )
        )
    db.commit()
    _, owner = account(db, Role.OWNER_ADMIN)
    path = f"{PREFIX}/reports/enrollment-delivery?org={org}&period=MTD"
    totals = owner.get(path + "&end=2026-04-01").json()["metrics"]
    assert totals["confirmed_children"] == 1 and totals["new_enrollments"] == 2
    assert owner.get(path + "&end=2026-03-31").json()["metrics"]["new_enrollments"] == 0
    assert (
        owner.get(path + f"&end=2026-04-01&program={second.program_id}").json()["metrics"][
            "new_enrollments"
        ]
        == 1
    )


def test_operations_live_queue_is_org_scoped(db):
    offering, outside = course(db), course(db)
    org = db.get_one(Location, offering.location_id).organization_id
    other_org = db.get_one(Location, outside.location_id).organization_id
    user, ops = account(db, Role.OPERATIONS_COORDINATOR)
    db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == user.id)).one().scope_id = org
    now = datetime.now(UTC)
    for o in (offering, outside):
        child = Child(
            first_name="Test", last_name="Only", date_of_birth=date(2017, 1, 1), created_at=now
        )
        db.add(child)
        db.flush()
        app = Application(
            child_id=child.id,
            offering_id=o.id,
            submitted_by=user.id,
            status="under_review",
            source="test",
            eligibility_result={},
            created_at=now,
        )
        db.add(app)
        db.flush()
        db.add(
            Offer(
                application_id=app.id,
                status="open",
                expires_at=now + timedelta(hours=2),
                reserves_seat=True,
                created_at=now,
            )
        )
        db.add(
            Enrollment(
                offering_id=o.id,
                child_id=child.id,
                status="pending_requirements",
                pending_reasons=["documents", "consent"],
                documents_received=[],
                funding="family",
                created_at=now,
            )
        )
    db.commit()
    path = PREFIX + "/dashboards/operations?org="
    reply = ops.get(path + str(org))
    assert reply.status_code == 200, reply.text
    q = reply.json()
    assert q["metrics"] == dict(
        applications_to_review=1,
        pending_enrollments=1,
        expiring_offers=1,
        school_confirmations=0,
        renewals=0,
        low_stock=0,
        over_capacity=1,
        room_conflicts=0,
    )
    assert q["pending_reasons"] == {"documents": 1, "consent": 1}
    assert ops.get(path + str(other_org)).status_code == 404
    for role in (Role.GUARDIAN, Role.SPONSOR):
        _, denied = account(db, role)
        assert denied.get(path + str(org)).status_code == 404
