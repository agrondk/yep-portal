from datetime import timedelta
from io import BytesIO
from uuid import UUID

from pypdf import PdfReader
from sqlalchemy import select

from app.modules.admissions.models import Enrollment
from app.modules.catalog.models import Offering
from app.modules.core.models import AuditEvent, Role, RoleAssignment, ScopeType
from app.modules.scheduling.models import Cohort
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import post
from tests.learning.test_attendance import classroom as classroom
from tests.learning.test_attendance import mark, schedule


def test_issue_verify_household_and_revoke(db, classroom):
    staff, teacher, parent, key, child, today = classroom
    _, other = account(db)
    household(other)
    o = db.get_one(Offering, db.get_one(Cohort, UUID(key)).offering_id)
    en = db.scalars(select(Enrollment).where(Enrollment.child_id == UUID(child))).one()
    role_user, restricted = account(db, Role.OPERATIONS_COORDINATOR)
    grant = db.scalar(select(RoleAssignment).where(RoleAssignment.user_id == role_user.id))
    grant.scope_type, grant.scope_id = ScopeType.LOCATION, role_user.id
    db.commit()
    obj = post(
        staff,
        "/objectives",
        {
            "program_id": str(o.program_id),
            "code": "GR",
            "text_en": "Gears",
            "text_sq": "Ingranazhet",
        },
    )
    rule = {
        "min_attendance_pct": 100,
        "wording_sq": "Për përfundimin e programit.",
        "wording_en": "For completing the course.",
        "required_objectives": [obj["id"]],
    }
    path = f"{PREFIX}/completion-rules/{o.id}"
    assert restricted.put(path, json=rule).status_code == 404
    assert teacher.put(path, json=rule).status_code == 403
    assert staff.put(path, json=rule).json() == rule
    payload = {"enrollment_id": str(en.id)}
    assert staff.post(PREFIX + "/certificates", json=payload).status_code == 409
    en.status = "completed"
    db.commit()
    assert staff.post(PREFIX + "/certificates", json=payload).status_code == 409
    sid = schedule(staff, key, today - timedelta(days=1))
    assert mark(teacher, sid, child, "late").is_success
    assert teacher.put(
        f"{PREFIX}/sessions/{sid}/delivery", json={"topic": "Gears", "activities": "Built gears"}
    ).is_success
    assert staff.post(PREFIX + "/certificates", json=payload).status_code == 409
    post(
        teacher,
        "/progress",
        {"objective_id": obj["id"], "child_id": child, "cohort_id": key, "level": "achieved"},
    )
    item = post(staff, "/certificates", payload)
    assert post(staff, "/certificates", payload)["id"] == item["id"]
    assert teacher.post(PREFIX + "/certificates", json=payload).status_code == 403
    assert restricted.get(PREFIX + "/certificates").json() == []
    assert parent.get(PREFIX + "/me/certificates").json() == [item]
    assert other.get(PREFIX + "/me/certificates").json() == []
    private = f"{PREFIX}/me/certificates/{item['id']}/pdf"
    assert other.get(private).status_code == 404
    assert staff.put(path, json={**rule, "wording_en": "Changed wording"}).is_success
    response = parent.get(private + "?locale=en")
    assert response.headers["content-type"] == "application/pdf"
    text = PdfReader(BytesIO(response.content)).pages[0].extract_text()
    assert rule["wording_en"] in text and item["verification_code"] in text
    public = f"{PREFIX}/public/certificates/verify/{item['verification_code']}"
    verify = other.get(public).json()
    assert (
        set(verify) == {"initials", "program", "status", "issue_date"}
        and verify["status"] == "valid"
    )
    assert (
        restricted.post(
            f"{PREFIX}/certificates/{item['id']}/revoke", json={"reason": "Correction"}
        ).status_code
        == 404
    )
    post(staff, f"/certificates/{item['id']}/revoke", {"reason": "Correction"})
    assert (
        other.get(public).json()["status"] == "revoked" and parent.get(private).status_code == 409
    )
    actions = list(
        db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == UUID(item["id"])))
    )
    assert sorted(actions) == ["certificate.issued", "certificate.revoked"]


def test_report_period_and_privacy(db, classroom):
    staff, teacher, parent, key, child, today = classroom
    day = today - timedelta(days=1)
    sid = schedule(staff, key, day)
    assert mark(teacher, sid, child, "present").is_success
    marks = staff.get(f"{PREFIX}/cohorts/{key}/recorded-marks?month={day:%Y-%m}").json()
    assert len(marks) == 1 and marks[0]["status"] == "present"
    assert teacher.put(
        f"{PREFIX}/sessions/{sid}/delivery",
        json={
            "topic": "Bridge",
            "activities": "Built a bridge",
            "observations": "Confidential note",
        },
    ).is_success
    path = f"{PREFIX}/cohorts/{key}/monthly-report?month={day:%Y-%m}"
    assert parent.get(path).status_code == 403 and teacher.get(path).status_code == 403
    result = staff.get(path)
    assert result.headers["content-type"] == "application/pdf"
    text = PdfReader(BytesIO(result.content)).pages[0].extract_text()
    assert all(s in text for s in ["Raport mujor", "Built a bridge", "100.0%"])
    assert "Confidential note" not in text
    assert not staff.get(f"{PREFIX}/cohorts/{key}/monthly-report?month=2026-22").is_success
