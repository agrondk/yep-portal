from datetime import date, timedelta
from uuid import UUID

from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.modules.catalog.models import Offering, Room
from app.modules.core.models import AuditEvent, Role, RoleAssignment, ScopeType
from app.modules.scheduling.models import CohortEnrollment, CohortInstructor
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import application, course, create_offer, post


def cohort(staff: TestClient, offering: Offering, code: str) -> str:
    return post(staff, "/cohorts", {"offering_id": str(offering.id), "code": code, "capacity": 1})[
        "id"
    ]


def test_instructor_isolation_and_revocation(db: Session) -> None:
    _, staff = account(db, Role.OWNER_ADMIN)
    user_a, a = account(db, Role.INSTRUCTOR)
    user_b, b = account(db, Role.INSTRUCTOR)
    guardian, parent = account(db)
    o = course(db)
    first, second = cohort(staff, o, "A"), cohort(staff, o, "B")
    base = PREFIX + "/cohorts"
    assert a.get(base).json() == []
    assert parent.get(base).status_code == 403
    assert (
        staff.post(f"{base}/{first}/instructors", json={"user_id": str(guardian.id)}).status_code
        == 404
    )
    assignment = post(staff, f"/cohorts/{first}/instructors", {"user_id": str(user_a.id)})
    post(staff, f"/cohorts/{second}/instructors", {"user_id": str(user_b.id), "role": "assistant"})
    assert [row["id"] for row in a.get(base).json()] == [first]
    assert b.get(base + "/" + first).status_code == 404
    assert a.get(f"{base}/{second}/learners").status_code == 404
    assert b.get(f"{base}/{first}/instructors").status_code == 404
    assert a.get(f"{base}/{first}/learners").status_code == 200
    assert a.delete(f"{base}/{first}").status_code == 403
    assert a.get(base + "/" + first).json()["allowed_actions"] == []
    dup = staff.post(f"{base}/{first}/instructors", json={"user_id": str(user_a.id)})
    assert dup.status_code == 409
    assert staff.delete(f"{base}/{first}/instructors/{assignment['id']}").status_code == 204
    assert a.get(f"{base}/{first}/learners").status_code == 404
    link = db.get_one(CohortInstructor, UUID(assignment["id"]))
    assert db.get_one(RoleAssignment, link.role_assignment_id).revoked_at
    assert b.get(f"{base}/{second}/learners").status_code == 200
    post(
        staff,
        f"/cohorts/{first}/instructors",
        {"user_id": str(user_a.id), "valid_from": str(date.today() + timedelta(days=1))},
    )
    assert a.get(base).json() == []


def test_scoped_manager_limits_and_lifecycle(db: Session) -> None:
    _, staff = account(db, Role.OWNER_ADMIN)
    coordinator, operations = account(db, Role.OPERATIONS_COORDINATOR)
    o, other = course(db), course(db)
    grant = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == coordinator.id)).one()
    grant.scope_type, grant.scope_id = ScopeType.LOCATION, o.location_id
    wrong_room = Room(
        location_id=other.location_id, name="Elsewhere", capacity=4, created_at=o.created_at
    )
    db.add(wrong_room)
    db.flush()
    base = PREFIX + "/cohorts"
    details = {"offering_id": str(o.id), "code": "A", "capacity": 1}
    assert operations.post(base, json={**details, "room_id": str(wrong_room.id)}).status_code == 404
    assert operations.post(base, json={**details, "capacity": 2}).status_code == 409
    assert operations.post(base, json={**details, "offering_id": str(other.id)}).status_code == 404
    key = cohort(operations, o, "A")
    hidden = cohort(staff, other, "B")
    assert [r["id"] for r in operations.get(base).json()] == [key]
    assert operations.delete(base + "/" + hidden).status_code == 404
    assert operations.put(
        base + "/" + key, json={"code": "III B", "capacity": 1, "equipment_notes": "Lego"}
    ).is_success
    assert (
        post(operations, f"/cohorts/{key}/transitions", {"action": "start"})["status"] == "running"
    )
    assert (
        post(operations, f"/cohorts/{key}/transitions", {"action": "finish"})["allowed_actions"]
        == []
    )
    assert operations.delete(base + "/" + key).status_code == 409
    assert staff.delete(base + "/" + hidden).status_code == 204
    assert staff.get(base + "/" + hidden).json()["status"] == "cancelled"


def test_admission_to_roster_transfer_and_leave(db: Session) -> None:
    _, staff = account(db, Role.OWNER_ADMIN)
    _, parent = account(db)
    household(parent)
    offering = course(db)
    offering.capacity = 2
    a, b = cohort(staff, offering, "A"), cohort(staff, offering, "B")
    api = PREFIX + "/cohorts/"
    enrollments = []
    for key in [a, b]:
        child, application_id = application(parent, staff, offering)
        offer = create_offer(staff, application_id)
        enrollment = post(parent, f"/me/offers/{offer['id']}/accept")["id"]
        body = {"enrollment_id": enrollment}
        assert staff.post(api + key + "/learners", json=body).status_code == 409
        for doc in parent.get(PREFIX + "/me/consents").json()["documents"]:
            if doc["required"]:
                post(
                    parent,
                    "/me/consents",
                    {"child_id": child, "consent_document_id": doc["id"], "accepted": True},
                )
        row = post(staff, f"/cohorts/{key}/learners", body)
        assert row["first_name"] == "Demo" and "support_needs_note" not in row
        enrollments.append(enrollment)
    first, second = enrollments
    dest = {"target_cohort_id": b}
    assert staff.post(api + a + f"/learners/{first}/transfer", json=dest).status_code == 409
    assert staff.get(api + a + "/learners").json()[0]["enrollment_id"] == first
    assert staff.delete(api + b + "/learners/" + second).status_code == 204
    assert staff.post(api + b + "/learners", json={"enrollment_id": first}).status_code == 409
    wrong = cohort(staff, course(db), "Other")
    assert (
        staff.post(
            api + a + f"/learners/{first}/transfer", json={"target_cohort_id": wrong}
        ).status_code
        == 409
    )
    assert post(staff, f"/cohorts/{a}/learners/{first}/transfer", dest)["cohort_id"] == b
    assert staff.get(api + a + "/learners").json() == []
    assert staff.get(api + b + "/learners").json()[0]["enrollment_id"] == first
    assert (
        db.scalar(
            select(CohortEnrollment.left_on).where(
                CohortEnrollment.cohort_id == UUID(a), CohortEnrollment.enrollment_id == UUID(first)
            )
        )
        == date.today()
    )
    assert db.scalar(
        select(AuditEvent.id).where(
            AuditEvent.entity_id == UUID(b), AuditEvent.action == "learner.transferred"
        )
    )
    post(
        staff, f"/admissions/enrollments/{first}", {"action": "cancel", "reason": "Family request"}
    )
    assert (
        db.scalar(
            select(CohortEnrollment.left_on).where(
                CohortEnrollment.cohort_id == UUID(b), CohortEnrollment.enrollment_id == UUID(first)
            )
        )
        == date.today()
    )
    assert staff.delete(api + b).status_code == 204
    assert staff.get(api + b + "/learners").json() == []
