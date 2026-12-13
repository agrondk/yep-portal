from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from app.modules.core.models import Location, Role
from app.modules.learning.models import SessionDelivery
from app.modules.scheduling.models import ClassSession
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_workflow import course, post
from tests.scheduling.test_cohorts import cohort


def test_delivered_sessions_through_settlement(db):
    _, owner = account(db, Role.OWNER_ADMIN)
    _, ops = account(db, Role.OPERATIONS_COORDINATOR)
    teacher, mine = account(db, Role.INSTRUCTOR)
    other, stranger = account(db, Role.INSTRUCTOR)
    a, b = course(db), course(db)
    b.location_id = a.location_id
    db.commit()
    org = str(db.get_one(Location, a.location_id).organization_id)
    day = date.today()
    month = day.strftime("%Y-%m")
    person = post(
        owner,
        "/staff",
        {
            "employment_type": "employee",
            "start_date": str(day),
            "user_id": str(teacher.id),
            "organization_id": org,
        },
    )["id"]
    for idx, o in enumerate([a, b]):
        cid = cohort(owner, o, "Payroll" + str(idx))
        post(
            owner,
            "/cohorts/" + cid + "/instructors",
            {"user_id": str(other.id), "valid_from": str(day)},
        )
        post(
            owner,
            "/staff/" + person + "/rates",
            {
                "basis": "per_session",
                "amount": str(10 + idx * 10),
                "program_id": str(o.program_id),
                "valid_from": str(day),
            },
        )
        for h in range(10):
            start = datetime.combine(day, time(h), tzinfo=UTC)
            s = ClassSession(
                cohort_id=UUID(cid),
                session_date=day,
                start_at=start,
                end_at=start + timedelta(hours=1),
                status="delivered",
            )
            db.add(s)
            db.flush()
            db.add(
                SessionDelivery(
                    session_id=s.id,
                    delivered_by=teacher.id,
                    delivered_at=start,
                    topic="Example",
                    activities="Example",
                )
            )
        db.commit()
    for _ in range(2):
        post(owner, f"/staff/{person}/sync-hours?month={month}")
    entries = mine.get(PREFIX + "/my/timesheet").json()
    assert len(entries) == 20 and all(e["type"] == "substitution" for e in entries)
    for e in entries:
        post(ops, f"/timesheets/{e['id']}/approve")
    gen = f"/pay-statements/generate?month={month}&staff_id={person}"
    assert post(owner, gen)[0]["minutes"] == 1200
    assert owner.get(PREFIX + "/pay-statements").json() == []
    stmt = post(owner, gen + "&commit=true")[0]
    assert float(stmt["total"]) == 300
    assert post(owner, gen + "&commit=true")[0]["id"] == stmt["id"]
    path = "/pay-statements/" + stmt["id"]
    post(owner, path + "/submit")
    assert "total" not in post(ops, path + "/approve")
    doc = post(owner, path + "/approve")["financial_document_id"]
    assert doc and mine.get(PREFIX + "/my/pay-statements").json()[0]["financial_document_id"] == doc
    assert stranger.get(PREFIX + "/my/pay-statements").json() == []
    assert stranger.get(PREFIX + "/pay-statements").json() == []
    act = post(
        owner,
        "/finance/accounts",
        {"name": "Payroll", "organization_id": org, "type": "cash", "opening_date": str(day)},
    )
    payment = "/finance" + path + "/pay"
    body = {"cash_account_id": act["id"], "reference": "accounting record"}
    result = post(owner, payment, body)
    assert (
        result["status"] == "paid"
        and result["payment_id"] == post(owner, payment, body)["payment_id"]
    )
    assert stmt["id"] in owner.get(PREFIX + "/payroll/export?month=" + month).text


def test_self_approval_blocked(db):
    user, owner = account(db, Role.OWNER_ADMIN)
    day = date.today()
    org = db.get_one(Location, course(db).location_id).organization_id
    pid = post(
        owner,
        "/staff",
        {
            "user_id": str(user.id),
            "organization_id": str(org),
            "employment_type": "contractor",
            "start_date": str(day),
        },
    )["id"]
    post(
        owner,
        "/staff/" + pid + "/rates",
        {"basis": "per_hour", "amount": "15", "valid_from": str(day)},
    )
    eid = post(
        owner, "/timesheets", {"day": str(day), "minutes": 30, "type": "prep", "staff_id": pid}
    )["id"]
    for action in ("submit", "approve"):
        post(owner, "/timesheets/" + eid + "/" + action)
    stmt = post(owner, "/pay-statements/generate?commit=true&month=" + day.strftime("%Y-%m"))[0]
    assert float(stmt["total"]) == 7.5
    path = "/pay-statements/" + stmt["id"]
    post(owner, path + "/submit")
    assert owner.post(PREFIX + path + "/approve").status_code == 409
