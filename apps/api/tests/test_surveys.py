from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select

from app.core.config import get_settings
from app.modules.admissions.models import Enrollment
from app.modules.comms.models import Consent
from app.modules.core.models import Location, OutboxMessage, Role
from app.modules.surveys.models import Invitation
from tests.admissions.test_families import CHILD, PREFIX, account, household
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course


def test_versioned_guardian_campaign(db, monkeypatch):
    o = course(db)
    foreign = course(db)
    org = db.get_one(Location, o.location_id).organization_id
    _, owner = account(db, Role.OPERATIONS_COORDINATOR)
    user, guardian = account(db)
    household(guardian)
    now = datetime.now(UTC)
    for name in ("One", "Two"):
        kid = guardian.post(PREFIX + "/me/children", json={**CHILD, "first_name": name}).json()[
            "id"
        ]
        db.add(
            Enrollment(
                child_id=UUID(kid),
                offering_id=o.id,
                status="confirmed",
                confirmed_at=now,
                created_at=now,
                funding="family",
                pending_reasons=[],
                documents_received=[],
            )
        )
    db.add(Consent(user_id=user.id, granted=True, source="synthetic", at=now))
    db.commit()
    base = PREFIX + "/surveys"
    scope = f"?org={org}"
    sample = owner.get(base + "/starters" + scope).json()[0]
    assert guardian.post(base + "/templates" + scope, json=sample).status_code == 404
    invalid = {**sample, "questions": [{**sample["questions"][0], "type": "text"}]}
    assert owner.post(base + "/templates" + scope, json=invalid).status_code == 409
    old = owner.post(base + "/templates" + scope, json=sample).json()
    assert old["version"] == 1

    def activate(v):
        return owner.post(base + "/templates/" + v["id"] + "/activate")

    assert activate(old).is_success
    params = dict(
        template_id=old["id"],
        target_id=str(o.id),
        open_from=(now - timedelta(hours=1)).isoformat(),
        open_until=(now + timedelta(days=2)).isoformat(),
    )
    assert (
        owner.post(
            base + "/campaigns" + scope, json={**params, "target_id": str(foreign.id)}
        ).status_code
        == 404
    )
    c = owner.post(base + "/campaigns" + scope, json=params).json()
    assert c["invitation_count"] == 2
    next_version = owner.post(
        base + "/templates" + scope, json={**sample, "title_en": "Revision"}
    ).json()
    assert next_version["version"] == 2 and activate(next_version).is_success
    assert owner.post(base + "/campaigns" + scope, json=params).status_code == 409
    opening = base + "/campaigns/" + c["id"] + "/open"
    monkeypatch.setattr(get_settings(), "survey_response_origin", "")
    assert owner.post(opening).status_code == 409
    monkeypatch.setattr(
        get_settings(), "survey_response_origin", "https://collector.example.invalid"
    )
    assert guardian.post(opening).status_code == 404
    assert owner.post(opening).is_success
    assert owner.post(opening).is_success
    invites = list(db.scalars(select(Invitation).where(Invitation.campaign_id == UUID(c["id"]))))
    assert len({(i.child_id, i.token_hash) for i in invites}) == 2 and all(
        i.sent_at for i in invites
    )
    assert (
        db.scalar(
            select(func.count())
            .select_from(OutboxMessage)
            .where(
                OutboxMessage.recipient_user_id == user.id,
                OutboxMessage.template_key == "survey_invitation",
            )
        )
        == 4
    )
