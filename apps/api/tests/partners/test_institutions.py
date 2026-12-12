from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from uuid import UUID

from openpyxl import Workbook
from pypdf import PdfReader
from sqlalchemy import func, select

from app.modules.admissions.models import Child
from app.modules.core.models import Location, Role, RoleAssignment, ScopeType
from app.modules.partners.models import AgreementPrice
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_workflow import course, post


def prepare(db):
    _, client = account(db, Role.OWNER_ADMIN)
    offering = course(db)
    org = str(db.get_one(Location, offering.location_id).organization_id)
    partner = post(
        client,
        "/partners",
        {"name": "Example School", "type": "public_school", "organization_id": org},
    )
    opt = {
        "label": "90 minutes",
        "program_id": str(offering.program_id),
        "session_minutes": 90,
        "sessions_per_week_per_group": 1,
        "weeks_planned": 4,
        "start_date": str(date.today()),
        "regular_price": "60",
        "promo_price": "40",
        "promo_sessions_limit": 26,
        "groups": [{"label": f"I {i}", "grade": "I", "expected_children": 2} for i in range(13)],
    }
    other = {
        **opt,
        "label": "60 minutes",
        "session_minutes": 60,
        "promo_price": "25",
        "groups": opt["groups"][:1],
    }
    body = {
        "title": "Engineering club",
        "partner_id": partner["id"],
        "valid_until": str(date.today() + timedelta(days=10)),
        "options": [opt, other],
    }
    q = post(client, "/proposals", body)
    return client, partner, body, q, str(offering.location_id)


def test_crm_versions_pricing_and_pdfs(db):
    c, p, body, q, _ = prepare(db)
    root = "/partners/" + p["id"]
    contacts = root + "/contacts"
    for name in ["First", "Second"]:
        post(c, contacts, {"name": name, "is_primary": True})
    assert [(x["name"], x["is_primary"]) for x in c.get(PREFIX + contacts).json()] == [
        ("Second", True),
        ("First", False),
    ]
    post(
        c,
        root + "/activities",
        {"type": "meeting", "day": str(date.today()), "summary": "Synthetic planning meeting"},
    )
    assert c.get(PREFIX + root + "/activities").json()[0]["type"] == "meeting"
    assert c.get(PREFIX + "/pipeline").json()["lead"][0]["id"] == p["id"]
    a, b = q["options"]

    def values(t):
        return [
            Decimal(str(t[k]))
            for k in ("weekly", "regular_weekly", "weekly_savings", "projected_total")
        ]

    assert values(a["totals"]) == [520, 780, 260, 2600]
    assert values(post(c, "/proposals/preview", {**body["options"][0], "promo_price": "35"})) == [
        455,
        780,
        325,
        2470,
    ]
    assert Decimal(str(b["totals"]["weekly"])) == 25
    for name, cite in [("Approved reference", True), ("Private reference", False)]:
        post(
            c,
            "/partners",
            {
                "name": name,
                "organization_id": p["organization_id"],
                "type": "ngo",
                "relationship_status": "active",
                "can_be_cited": cite,
            },
        )
    path = "/proposals/" + q["id"]
    for lang, heading in [("en", "Investment"), ("sq", "Investimi")]:
        response = c.get(PREFIX + path + "/pdf", params={"lang": lang})
        assert response.status_code == 200
        content = " ".join(
            page.extract_text() for page in PdfReader(BytesIO(response.content)).pages
        )
        assert all(
            x in content
            for x in [heading, "90 minutes", "60 minutes", "520.00 EUR", "Approved reference"]
        )
        assert "Private reference" not in content
    post(c, path + "/send")
    assert c.put(PREFIX + path, json=body).status_code == 409
    revised = post(c, path + "/new-version")
    assert revised["supersedes_id"] == q["id"] and revised["version"] == 2
    assert c.post(PREFIX + path + "/accept", json={"option_id": a["id"]}).status_code == 409
    path = "/proposals/" + revised["id"]
    post(c, path + "/send")
    post(c, path + "/reject")
    assert c.get(PREFIX + root).json()["relationship_status"] != "active"
    assert c.get(PREFIX + "/agreements").json() == []


def test_direct_agreement_lifecycle(db):
    c, p, body, _, loc = prepare(db)
    terms = {
        "partner_id": p["id"],
        "title": "Direct agreement",
        "option": body["options"][1],
        "language": "en",
    }
    a = post(c, "/agreements", terms)
    path = PREFIX + "/agreements/" + a["id"]
    assert a["proposal_id"] is None
    assert Decimal(str(c.get(path).json()["price"]["regular_price"])) == 60
    assert c.delete(path).status_code == 204
    a = post(c, "/agreements", terms)
    path = "/agreements/" + a["id"]
    post(c, path + "/sign")
    assert c.delete(PREFIX + path).status_code == 409
    assert post(c, path + "/activate", {"location_id": loc, "age_min": 5, "age_max": 12})[
        "offering_id"
    ]
    assert post(c, path + "/end")["status"] == "ended"


def test_activation_rosters_school_isolation_and_billing(db):
    c, p, _, q, loc = prepare(db)
    path = "/proposals/" + q["id"]
    post(c, path + "/send")
    chosen = {"option_id": q["options"][1]["id"]}
    for _ in range(2):
        post(c, path + "/accept", chosen)
    (a,) = c.get(PREFIX + "/agreements").json()
    assert (
        db.scalar(
            select(AgreementPrice).where(AgreementPrice.agreement_id == UUID(a["id"]))
        ).promo_price
        == 25
    )
    ag = "/agreements/" + a["id"]
    activation = {"location_id": loc, "age_min": 5, "age_max": 12}
    assert c.post(PREFIX + ag + "/activate", json=activation).status_code == 409
    post(c, ag + "/sign")
    oid = post(c, ag + "/activate", activation)["offering_id"]
    assert post(c, ag + "/activate", activation)["offering_id"] == oid
    (cohort,) = db.scalars(select(Cohort).where(Cohort.offering_id == UUID(oid)))
    assert cohort.capacity == 2
    root = PREFIX + f"/cohorts/{cohort.id}/roster-import"
    header = "external_id,first_name,last_name,date_of_birth,grade"

    def upload(payload, filename="demo.csv"):
        r = c.post(root, files={"file": (filename, payload)})
        assert r.status_code == 200, r.text
        return r.json()

    invalid = upload((header + "\n0004,Demo,Learner,not-date,I").encode())
    assert not invalid["can_confirm"]
    assert c.post(root + "/" + invalid["id"] + "/confirm").status_code == 409
    wb = Workbook()
    wb.active.append(header.split(","))
    wb.active.append(["0004", "Demo", "Learner", date(2017, 4, 1), "I"])
    buf = BytesIO()
    wb.save(buf)
    pending = upload(buf.getvalue(), "demo.xlsx")
    assert pending["can_confirm"] and pending["rows"][0]["values"]["external_id"] == "0004"
    assert db.scalar(select(func.count()).select_from(CohortEnrollment)) == 0
    for _ in range(2):
        assert c.post(root + "/" + pending["id"] + "/confirm").json() == {"imported": 1}
    assert db.scalar(select(Child)).household_id is None
    dupe = upload((header + "\n0004,Other,Learner,2017-04-01,I").encode())
    assert not dupe["can_confirm"]
    uncertain = upload((header + "\n0005,Demo,Learner,2017-04-01,I").encode())
    assert uncertain["can_confirm"] and uncertain["rows"][0]["warnings"]
    over = upload((header + "\n0006,A,Learner,2017-04-01,I\n0007,B,Learner,2017-04-01,I").encode())
    assert not over["can_confirm"]
    now = datetime.now(UTC)
    sessions = []
    for i, state in enumerate(["scheduled", "delivered", "delivered"]):
        start = now + timedelta(hours=i)
        session = ClassSession(
            cohort_id=cohort.id,
            session_date=start.date(),
            start_at=start,
            end_at=start + timedelta(minutes=45),
            status=state,
        )
        db.add(session)
        sessions.append(session)
    db.commit()
    other = post(
        c,
        "/partners",
        {"type": "public_school", "organization_id": p["organization_id"], "name": "Other School"},
    )

    def school(pid):
        u, sc = account(db, Role.SCHOOL_COORDINATOR)
        role = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == u.id)).one()
        role.scope_type, role.scope_id = ScopeType.PARTNER, UUID(pid)
        db.commit()
        return sc

    first, second = school(p["id"]), school(other["id"])
    base = PREFIX + "/school/me"
    for section in ["cohorts", "timetable", "attendance-summary", "confirmations"]:
        visible = first.get(base + "/" + section)
        assert visible.is_success and visible.json() and "Learner" not in visible.text
        assert second.get(base + "/" + section).json() == []
    assert first.get(PREFIX + "/partners").status_code == 403
    assert first.get(PREFIX + "/me/children").status_code == 403
    decisions = base + "/confirmations/"
    scheduled, delivered, offline = [str(s.id) for s in sessions]
    assert second.post(decisions + delivered, json={"action": "confirm"}).status_code == 404
    assert first.post(decisions + scheduled, json={"action": "confirm"}).status_code == 409
    billable = PREFIX + "/session-confirmations/billable"
    assert c.get(billable).json() == []
    assert first.post(
        decisions + delivered, json={"action": "dispute", "reason": "Checking dates"}
    ).is_success
    assert c.get(billable).json() == []
    assert first.post(decisions + delivered, json={"action": "confirm"}).is_success
    staff = PREFIX + "/session-confirmations/" + offline
    assert c.post(staff, json={"action": "confirm"}).status_code == 409
    assert c.post(
        staff, json={"action": "confirm", "reason": "Confirmed by school office"}
    ).is_success
    assert {r["id"] for r in c.get(billable).json()} == {delivered, offline}
