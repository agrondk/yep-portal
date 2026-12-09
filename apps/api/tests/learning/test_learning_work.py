from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.catalog.models import Offering
from app.modules.core.models import AuditEvent, Role, RoleAssignment, ScopeType
from app.modules.scheduling.models import Cohort
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import course, post
from tests.learning.test_attendance import classroom as classroom
from tests.learning.test_attendance import schedule


def test_curriculum_progress_and_scope(db, classroom):
    staff, teacher, parent, key, child, day = classroom
    offering = db.get_one(Offering, db.get_one(Cohort, UUID(key)).offering_id)
    program = str(offering.program_id)
    objective = {
        "program_id": program,
        "code": "GEAR",
        "text_en": "Build a gear",
        "text_sq": "Ndërto ingranazhin",
    }
    obj = post(staff, "/objectives", objective)["id"]
    assert staff.post(PREFIX + "/objectives", json=objective).status_code == 409
    assert teacher.post(PREFIX + "/objectives", json={**objective, "code": "X"}).status_code == 403
    assert staff.put(
        f"{PREFIX}/objectives/{obj}", json={**objective, "text_en": "Build gears"}
    ).is_success
    payload = {
        "program_id": program,
        "sequence": 1,
        "title_sq": "Ingranazhet",
        "title_en": "Gears",
        "objective_ids": [obj],
    }
    plan = post(staff, "/lesson-plans", payload)
    assert plan["objective_ids"] == [obj]
    assert teacher.get(PREFIX + "/lesson-plans", params={"program_id": program}).json() == [plan]
    other = course(db)
    wrong = post(staff, "/objectives", {**objective, "program_id": str(other.program_id)})["id"]
    assert (
        staff.put(
            f"{PREFIX}/lesson-plans/{plan['id']}", json={**payload, "objective_ids": [wrong]}
        ).status_code
        == 404
    )
    learner = {"child_id": child, "cohort_id": key}
    progress = {**learner, "objective_id": obj, "level": "achieved", "note": "Internal assessment"}
    session = schedule(staff, key, day - timedelta(days=1))
    result = post(teacher, "/progress", {**progress, "session_id": session})
    assert teacher.get(PREFIX + "/progress", params={"cohort_id": key}).json() == [result]
    assert (
        teacher.post(PREFIX + "/progress", json={**progress, "objective_id": wrong}).status_code
        == 404
    )
    assert (
        teacher.post(PREFIX + "/progress", json={**progress, "child_id": str(uuid4())}).status_code
        == 404
    )
    outsider, other_teacher = account(db, Role.INSTRUCTOR)
    assert other_teacher.get(PREFIX + "/progress", params={"cohort_id": key}).status_code == 404
    assert other_teacher.post(PREFIX + "/progress", json=progress).status_code == 404
    u, limited = account(db, Role.OPERATIONS_COORDINATOR)
    grant = db.scalar(select(RoleAssignment).where(RoleAssignment.user_id == u.id))
    grant.scope_type, grant.scope_id = ScopeType.LOCATION, offering.location_id
    db.commit()
    assert limited.get(PREFIX + "/objectives", params={"program_id": program}).is_success
    assert limited.put(f"{PREFIX}/objectives/{obj}", json=objective).status_code == 404
    assert (
        teacher.post(
            PREFIX + "/follow-ups",
            json={**learner, "reason": "Call", "assigned_to": str(outsider.id)},
        ).status_code
        == 404
    )
    flag = post(teacher, "/follow-ups", {**learner, "reason": "Check next week"})
    assert flag["status"] == "open"
    assert post(staff, f"/follow-ups/{flag['id']}/resolve")["status"] == "resolved"
    assert parent.get(PREFIX + "/follow-ups", params={"cohort_id": key}).status_code == 403


def test_publish_withdraw_and_privacy(db, classroom):
    staff, teacher, parent, key, child, _ = classroom
    _, other = account(db)
    household(other)
    learner = {"child_id": child, "cohort_id": key}
    secret = "Confidential staff observation"
    post(teacher, "/staff-notes", {**learner, "text": secret})
    draft = post(
        teacher, "/feedback", {**learner, "text_sq": "Përparim", "text_en": "Good progress"}
    )
    url = f"{PREFIX}/me/children/{child}/feedback"
    assert parent.get(url).json() == []
    assert parent.get(PREFIX + "/staff-notes", params={"cohort_id": key}).status_code == 403
    assert staff.get(PREFIX + "/staff-notes", params={"cohort_id": key}).json()[0]["text"] == secret
    assert parent.post(f"{PREFIX}/feedback/{draft['id']}/publish").status_code == 403
    for _ in range(2):
        assert post(teacher, f"/feedback/{draft['id']}/publish")["status"] == "published"
    assert len(parent.get(url).json()) == 1
    assert set(parent.get(url).json()[0]) == {
        "id",
        "cohort_id",
        "text_sq",
        "text_en",
        "published_at",
    }
    assert secret not in parent.get(url).text and other.get(url).status_code == 404
    post(staff, f"/feedback/{draft['id']}/withdraw")
    assert parent.get(url).json() == []
    assert teacher.post(f"{PREFIX}/feedback/{draft['id']}/publish").status_code == 409
    actions = list(
        db.scalars(select(AuditEvent.action).where(AuditEvent.entity_id == UUID(draft["id"])))
    )
    assert sorted(actions) == ["feedback.drafted", "feedback.published", "feedback.withdrawn"]


def test_project_files_use_project_and_family_scope(db, classroom, monkeypatch):
    staff, teacher, parent, key, child, _ = classroom
    _, other = account(db)
    household(other)
    _, outsider = account(db, Role.INSTRUCTOR)
    payload = {
        "cohort_id": key,
        "child_id": child,
        "title": "Bridge",
        "description": "Model bridge",
    }
    private = post(teacher, "/projects", payload)["id"]
    shared = post(teacher, "/projects", {**payload, "visibility": "guardian"})["id"]

    objects = {}

    class Storage:
        def put_object(self, **kwargs):
            objects[kwargs["Key"]] = kwargs["Body"]

        def generate_presigned_url(self, method, Params, ExpiresIn):
            assert Params["Key"] in objects and ExpiresIn > 0
            return "https://storage.invalid/private-download"

    monkeypatch.setattr("app.core.files.client", Storage)
    files = {"file": ("bridge.pdf", b"%PDF-1.4", "application/pdf")}
    file_url = f"{PREFIX}/projects/{shared}/files"
    assert outsider.post(file_url, files=files).status_code == 404
    assert parent.post(file_url, files=files).status_code == 403
    result = teacher.post(file_url, files=files)
    assert result.status_code == 201, result.text
    fid = result.json()["id"]
    assert (
        teacher.post(file_url, files={"file": ("page.html", b"hi", "text/html")}).status_code == 415
    )
    own = f"{PREFIX}/me/children/{child}/projects"
    assert [r["id"] for r in parent.get(own).json()] == [shared]
    assert parent.get(own).json()[0]["files"] == [{"id": fid, "filename": "bridge.pdf"}]
    download = f"{own}/{shared}/files/{fid}/url"
    assert parent.get(download).is_success and other.get(download).status_code == 404
    assert parent.get(f"{PREFIX}/files/{fid}/url").status_code == 404
    assert teacher.get(f"{PREFIX}/projects/{private}/files/{fid}/url").status_code == 404
    assert (
        parent.post(
            PREFIX + "/files",
            files=files,
            data={"owner_entity_type": "learning_project", "owner_entity_id": shared},
        ).status_code
        == 400
    )
    assert staff.put(
        f"{PREFIX}/projects/{shared}/visibility", json={"visibility": "staff"}
    ).is_success
    assert parent.get(download).status_code == 404 and parent.get(own).json() == []
