from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.core.database import Base
from app.core.errors import AppError
from app.modules.admissions import workflow as w
from app.modules.admissions.models import Application, Child, Enrollment, Household, Offer
from app.modules.catalog.models import (
    DeliveryType,
    FeeModel,
    Offering,
    OfferingLanguage,
    OfferingVisibility,
    Program,
    ProgramCategory,
    ProgramConfirmation,
    ProgramStatus,
)
from app.modules.core.models import Location, Organization, Role, RoleAssignment, ScopeType
from tests.admissions.test_families import CHILD, PREFIX, account, household


def course(db: Session, fee: FeeModel = FeeModel.FREE) -> Offering:
    org = Organization(name="Test organization", created_at=w.now())
    program = Program(
        code=uuid4().hex,
        slug=uuid4().hex,
        name_en="Engineering club",
        name_sq="Klubi",
        category=ProgramCategory.COURSE,
        delivery=DeliveryType.MIXED,
        status=ProgramStatus.CONFIRMED,
        created_at=w.now(),
    )
    db.add_all([org, program])
    db.flush()
    loc = Location(organization_id=org.id, name="Test", type="center", created_at=w.now())
    db.add_all(
        [
            loc,
            ProgramConfirmation(
                program_id=program.id, eligibility_confirmed=True, price_confirmed=True
            ),
        ]
    )
    db.flush()
    row = Offering(
        program_id=program.id,
        location_id=loc.id,
        slug=uuid4().hex,
        title_en="Engineering club",
        age_min=7,
        age_max=10,
        age_reference_date=date(2026, 9, 1),
        start_date=date(2026, 10, 1),
        end_date=date(2026, 12, 20),
        capacity=1,
        waitlist_enabled=True,
        registration_open=True,
        visibility=OfferingVisibility.PUBLISHED,
        session_minutes=60,
        sessions_planned=6,
        fee_model=fee,
        language=OfferingLanguage.EN,
        created_at=w.now(),
    )
    db.add(row)
    db.flush()
    return row


def post(client: TestClient, path: str, body: dict | None = None) -> dict:
    resp = client.post(PREFIX + path, json=body)
    assert resp.is_success, resp.text
    return resp.json()


def application(
    parent: TestClient, staff: TestClient, o: Offering, birth: str = "2017-04-02"
) -> tuple[str, str]:
    child = post(parent, "/me/children", {**CHILD, "date_of_birth": birth})["id"]
    app = post(parent, "/me/applications", {"offering_id": str(o.id), "child_id": child})
    post(parent, f"/me/applications/{app['id']}/submit")
    post(staff, f"/admissions/applications/{app['id']}/review", {"action": "review"})
    return child, app["id"]


def create_offer(staff: TestClient, key: str) -> dict:
    return post(
        staff,
        "/admissions/offers",
        {"application_id": key, "expires_at": (w.now() + timedelta(days=2)).isoformat()},
    )


@pytest.mark.parametrize("fee", [FeeModel.FREE, FeeModel.SPONSORED, FeeModel.PER_CHILD_TERM])
def test_journey_and_isolation(db: Session, fee: FeeModel) -> None:
    _, parent = account(db)
    _, other = account(db)
    _, staff = account(db, Role.OWNER_ADMIN)
    household(parent)
    household(other)
    o = course(db, fee)
    child, key = application(parent, staff, o)
    review = f"/admissions/applications/{key}/review"
    post(staff, review, {"action": "note", "message": "Private reviewer note"})
    post(staff, review, {"action": "request_info", "message": "Which day?"})
    post(parent, f"/me/applications/{key}/respond", {"message": "Monday"})
    assert "Private reviewer note" not in parent.get(PREFIX + "/me/applications").text
    assert other.get(PREFIX + "/me/applications").json() == []
    assert other.post(PREFIX + f"/me/applications/{key}/withdraw").status_code == 404
    assert (
        parent.post(
            PREFIX + "/me/applications", json={"offering_id": str(o.id), "child_id": child}
        ).status_code
        == 409
    )
    offer = create_offer(staff, key)
    accept = "/me/offers/" + offer["id"] + "/accept"
    assert other.post(PREFIX + accept).status_code == 404
    row = post(parent, accept)
    assert post(parent, accept)["id"] == row["id"]
    assert row["status"] == "pending_requirements"
    doclist = parent.get(PREFIX + "/me/consents").json()["documents"]
    assert len(doclist) == 3
    for d in doclist:
        if d["required"]:
            decision = {"child_id": child, "consent_document_id": d["id"], "accepted": True}
            assert other.post(PREFIX + "/me/consents", json=decision).status_code == 404
            post(parent, "/me/consents", decision)
    current = parent.get(PREFIX + "/me/enrollments").json()[0]
    if fee == FeeModel.PER_CHILD_TERM:
        assert current["pending_reasons"] == ["payment"]
    else:
        assert current["status"] == "confirmed" and current["pending_reasons"] == []
        next_course = course(db)
        renewal = post(
            staff,
            "/admissions/renewals",
            {
                "enrollment_id": row["id"],
                "target_offering_id": str(next_course.id),
                "expires_at": (w.now() + timedelta(days=1)).isoformat(),
            },
        )
        assert post(parent, "/me/renewals/" + renewal["id"] + "/accept")["status"] == "draft"
        post(parent, "/me/consents", {**decision, "accepted": False})
        assert parent.get(PREFIX + "/me/enrollments").json()[0]["status"] == "pending_requirements"
    assert other.get(PREFIX + "/me/enrollments").json() == []
    assert parent.get(PREFIX + "/admissions/applications/export").status_code == 403


def test_expiry_promotes_highest_priority(db: Session) -> None:
    _, parent = account(db)
    _, staff = account(db, Role.OWNER_ADMIN)
    household(parent)
    o = course(db)
    _, first = application(parent, staff, o, "2022-01-01")
    body = {"application_id": first, "expires_at": (w.now() + timedelta(days=1)).isoformat()}
    assert staff.post(PREFIX + "/admissions/offers", json=body).status_code == 409
    post(
        staff,
        f"/admissions/applications/{first}/review",
        {"action": "override", "message": "Approved assessment"},
    )
    offer = create_offer(staff, first)
    keys = []
    for priority in [0, 2, 2]:
        _, key = application(parent, staff, o)
        post(
            staff,
            f"/admissions/applications/{key}/review",
            {"action": "waitlist", "priority": priority},
        )
        keys.append(key)
    row = db.get_one(Offer, UUID(offer["id"]))
    row.expires_at = w.now() - timedelta(minutes=1)
    db.flush()
    assert w.expire_due(db) == 1
    assert row.status == "expired"
    newest = db.scalars(
        select(Offer).where(
            Offer.status == "open", Offer.application_id.in_([UUID(k) for k in keys])
        )
    ).one()
    assert str(newest.application_id) == keys[1]
    assert w.expire_due(db) == 0
    assert [
        x["position_snapshot"] for x in staff.get(PREFIX + f"/admissions/waitlists/{o.id}").json()
    ] == [1, 2]


def test_two_connections_one_seat(db: Session) -> None:
    # Independent commits are essential here. A disposable schema in the test DB
    # keeps committed fixtures isolated from other tests and all development data.
    url = db.get_bind().engine.url
    assert url.database == "yep_test"
    schema = "m02_race_" + uuid4().hex
    engine = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
    with engine.begin() as conn:
        conn.execute(CreateSchema(schema))
        Base.metadata.create_all(conn, checkfirst=False)
    try:
        with Session(engine, expire_on_commit=False) as setup:
            actor, _ = account(setup)
            o = course(setup)
            family = Household(name="Test", primary_contact_user_id=actor.id, created_at=w.now())
            setup.add(family)
            setup.flush()
            ids = []
            for _ in range(2):
                child = Child(
                    household_id=family.id,
                    first_name="Race",
                    last_name="Test",
                    date_of_birth=date(2017, 1, 1),
                    created_at=w.now(),
                )
                setup.add(child)
                setup.flush()
                a = Application(
                    child_id=child.id,
                    offering_id=o.id,
                    source="guardian",
                    submitted_by=actor.id,
                    status="under_review",
                    eligibility_result={},
                    created_at=w.now(),
                )
                setup.add(a)
                setup.flush()
                offer = w.make_offer(setup, a, o, actor.id, w.now() + timedelta(days=1), False)
                ids.append(offer.id)
            setup.commit()
            oid, uid = o.id, actor.id
        barrier = Barrier(2)

        def compete(key: UUID) -> str:
            with Session(engine) as tx:
                barrier.wait(timeout=10)
                offering = w.lock_offering(tx, oid)
                offer = tx.get_one(Offer, key)
                try:
                    w.accept(
                        tx, offer, tx.get_one(Application, offer.application_id), offering, uid
                    )
                    tx.commit()
                    return "accepted"
                except AppError as exc:
                    assert exc.message == "No seats available."
                    return "full"

        with ThreadPoolExecutor(2) as pool:
            assert sorted(pool.map(compete, ids)) == ["accepted", "full"]
        with Session(engine) as tx:
            assert tx.scalar(select(func.count()).select_from(Enrollment)) == 1
    finally:
        with engine.begin() as conn:
            conn.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def test_scoped_search_assistance_exports_and_checklists(db: Session) -> None:
    _, owner = account(db, Role.OWNER_ADMIN)
    coordinator, staff = account(db, Role.OPERATIONS_COORDINATOR)
    _, parent = account(db)
    household(parent)
    local, other = course(db), course(db)
    assignment = db.scalars(
        select(RoleAssignment).where(RoleAssignment.user_id == coordinator.id)
    ).one()
    assignment.scope_type = ScopeType.LOCATION
    assignment.scope_id = local.location_id
    first, key = application(parent, owner, local)
    second, hidden = application(parent, owner, other)
    assert [x["id"] for x in staff.get(PREFIX + "/admissions/applications").json()] == [key]
    assert [x["id"] for x in staff.get(PREFIX + "/admissions/children?q=Demo").json()] == [first]
    assert (
        staff.post(
            PREFIX + f"/admissions/applications/{hidden}/review",
            json={"action": "note", "message": "Private"},
        ).status_code
        == 404
    )
    assert staff.get(PREFIX + "/admissions/applications/export").status_code == 403
    assert key in owner.get(PREFIX + "/admissions/applications/export").text
    post(staff, "/admissions/views", {"name": "Waiting", "status": "waitlisted"})
    assert owner.get(PREFIX + "/admissions/views").json() == []
    assert (
        staff.post(
            PREFIX + "/admissions/assisted-applications",
            json={"offering_id": str(local.id), "child_id": second},
        ).status_code
        == 404
    )
    assisted = post(
        owner,
        "/admissions/assisted-applications",
        {"offering_id": str(local.id), "child_id": second},
    )
    assert assisted["source"] == "staff_assisted" and assisted["status"] == "submitted"
    assert owner.put(
        PREFIX + f"/admissions/requirements/{local.id}", json={"documents": ["Registration form"]}
    ).is_success
    offer = create_offer(owner, key)
    row = post(parent, f"/me/offers/{offer['id']}/accept")
    assert "document:Registration form" in row["pending_reasons"]
    register = f"/admissions/enrollments/{row['id']}"
    assert owner.post(PREFIX + register, json={"action": "activate"}).status_code == 409
    post(owner, register, {"action": "document_received", "reason": "Registration form"})
    docs = parent.get(PREFIX + "/me/consents").json()["documents"]
    for d in docs:
        post(
            parent,
            "/me/consents",
            {"child_id": first, "consent_document_id": d["id"], "accepted": True},
        )
    assert parent.get(PREFIX + f"/me/children/{first}").json()["photo_consent_status"] == "granted"
    assert post(owner, register, {"action": "activate"})["status"] == "active"
    assert post(owner, register, {"action": "complete"})["status"] == "completed"
