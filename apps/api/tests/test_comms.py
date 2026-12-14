from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select

from app.modules.comms.models import Announcement, Attempt
from app.modules.comms.router import scheduled
from app.modules.comms.service import deliver, notify, now
from app.modules.core.models import Location, OutboxMessage, Role, RoleAssignment, ScopeType
from app.modules.partners.models import Partner
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course, post


def test_consent_localization_dedupe_and_retries(db):
    _, owner = account(db, Role.OWNER_ADMIN)
    user, one = account(db)
    household(one)
    other, two = account(db)
    household(two)
    user.locale = "sq"
    db.commit()
    marketing = {
        "audience_type": "all_guardians",
        "category": "marketing",
        "title_en": "Workshop",
        "title_sq": "Punëtori",
        "body_en": "New",
        "body_sq": "E re",
    }
    post(one, "/me/marketing-consent", {"granted": True})
    assert (
        post(
            owner,
            "/comms/announcements/preview",
            {"audience_type": "all_guardians", "category": "marketing"},
        )["recipients"]
        == 1
    )
    a = post(owner, "/comms/announcements", marketing)
    for _ in range(2):
        post(owner, "/comms/announcements/" + a["id"] + "/send")
    assert [r["subject"] for r in one.get(PREFIX + "/me/notifications").json()] == ["Punëtori"]
    assert two.get(PREFIX + "/me/notifications").json() == []
    r = db.scalars(
        select(OutboxMessage).where(
            OutboxMessage.channel == "email", OutboxMessage.recipient_user_id == user.id
        )
    ).one()
    post(one, "/me/marketing-consent", {"granted": False})
    deliver(db, r, None)
    db.commit()
    assert r.status == "suppressed"
    assert (
        one.put(
            PREFIX + "/me/preferences",
            json={"category": "essential", "channel": "email", "enabled": False},
        ).status_code
        == 409
    )
    ref = uuid4()
    assert notify(db, "application.submitted", other, ref) == 2
    assert notify(db, "application.submitted", other, ref) == 0
    db.commit()
    r = db.scalars(
        select(OutboxMessage).where(
            OutboxMessage.channel == "email", OutboxMessage.recipient_user_id == other.id
        )
    ).one()

    class Broken:
        def send(self, row):
            raise OSError("test")

    for state in ["queued", "queued", "failed"]:
        deliver(db, r, Broken())
        db.commit()
        assert r.status == state
    post(owner, "/comms/deliveries/" + str(r.id) + "/retry")
    deliver(db, r, None)
    db.commit()
    assert (
        r.status == "dev_captured"
        and r.sent_at is None
        and len(list(db.scalars(select(Attempt).where(Attempt.outbox_id == r.id)))) == 4
    )
    assert one.get(PREFIX + "/comms/deliveries").status_code == 404
    news = post(
        owner,
        "/comms/announcements",
        {
            **marketing,
            "category": "essential",
            "scheduled_for": (now() + timedelta(hours=1)).isoformat(),
        },
    )
    from uuid import UUID

    db.get_one(Announcement, UUID(news["id"])).scheduled_for = now() - timedelta(minutes=1)
    db.commit()
    assert scheduled(db) == 1
    db.commit()
    assert scheduled(db) == 0
    assert two.get(PREFIX + "/me/notifications").json()[0]["subject"] == "Workshop"


def test_private_threads(db):
    owner, staff = account(db, Role.OWNER_ADMIN)
    _, first = account(db)
    hid = household(first)
    v, second = account(db)
    household(second)
    student, child = account(db, Role.STUDENT)
    for recipient in [v.id, student.id]:
        assert (
            first.post(
                PREFIX + "/conversations",
                json={"recipient_id": str(recipient), "subject": "Hi", "household_id": hid},
            ).status_code
            == 404
        )
    c = post(
        first,
        "/conversations",
        {"recipient_id": str(owner.id), "subject": "Progress", "household_id": hid},
    )
    path = "/conversations/" + c["id"]
    post(first, path + "/messages", {"body": "Private note"})
    assert staff.get(PREFIX + path + "/messages").json()[0]["body"] == "Private note"
    for client in (second, child):
        assert client.get(PREFIX + path + "/messages").status_code == 404
    post(staff, path + "/read")
    assert str(owner.id) in first.get(PREFIX + path + "/messages").json()[0]["read_by"]
    post(staff, path + "/close")
    assert first.post(PREFIX + path + "/messages", json={"body": "Late"}).status_code == 409
    school, coord = account(db, Role.SCHOOL_COORDINATOR)
    other, different = account(db, Role.SCHOOL_COORDINATOR)
    org = db.get_one(Location, course(db).location_id).organization_id
    partners = [
        Partner(
            organization_id=org,
            name=n,
            type="school",
            relationship_status="active",
            can_be_cited=False,
        )
        for n in ["A", "B"]
    ]
    db.add_all(partners)
    db.flush()
    for person, p in zip([school, other], partners, strict=True):
        grant = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == person.id)).one()
        grant.scope_type = ScopeType.PARTNER
        grant.scope_id = p.id
    db.commit()
    b = {"recipient_id": str(owner.id), "subject": "School", "partner_id": str(partners[0].id)}
    c = post(coord, "/conversations", b)
    assert different.post(PREFIX + "/conversations", json=b).status_code == 404
    assert different.get(PREFIX + "/conversations/" + c["id"] + "/messages").status_code == 404
