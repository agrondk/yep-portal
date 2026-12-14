"""Admission state changes. Seat writers must hold the offering lock until commit."""

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.errors import AppError
from app.modules.admissions.models import (
    Application,
    ApplicationActivity,
    Child,
    ConsentAcceptance,
    ConsentDocument,
    Enrollment,
    Household,
    Offer,
    OfferingRequirements,
    WaitlistEntry,
)
from app.modules.catalog.models import FeeModel, Offering
from app.modules.core.models import User


def now() -> datetime:
    return datetime.now(UTC)


def require(ok: object, message: str, status: int = 409) -> None:
    if not ok:
        raise AppError(
            "ADMISSIONS_CONFLICT" if status == 409 else "ADMISSIONS_INVALID", message, status
        )


def lock_offering(db: Session, key: UUID) -> Offering:
    row = db.scalar(
        select(Offering)
        .where(Offering.id == key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not row:
        raise AppError("NOT_FOUND", "Offering not found.", 404)
    return row


def eligibility(child: Child, offering: Offering) -> dict[str, Any]:
    ref, birth = offering.age_reference_date, child.date_of_birth
    age = ref.year - birth.year - int((ref.month, ref.day) < (birth.month, birth.day))
    return {
        "age": age,
        "reference_date": ref.isoformat(),
        "minimum": offering.age_min,
        "maximum": offering.age_max,
        "eligible": offering.age_min <= age <= offering.age_max,
    }


def activity(
    db: Session,
    app: Application,
    actor: UUID | None,
    action: str,
    message: str | None = None,
    internal: bool = False,
    entity: UUID | None = None,
) -> None:
    child = db.get_one(Child, app.child_id)
    db.add(
        ApplicationActivity(
            application_id=app.id,
            action=action,
            message=message,
            internal=internal,
            created_at=now(),
        )
    )
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            actor_id=actor,
            actor_type="user" if actor else "system",
            entity_type=action.split(".")[0],
            entity_id=entity or app.id,
            scope_refs={"household": str(child.household_id), "offering": str(app.offering_id)},
            reason=message if action == "eligibility.overridden" else None,
        ),
    )


def notify(db: Session, app: Application, key: str, identity: UUID) -> None:
    child = db.get_one(Child, app.child_id)
    user = db.get_one(User, db.get_one(Household, child.household_id).primary_contact_user_id)
    from app.modules.comms.service import notify as send

    send(db, key, user, identity, {"application_id": str(app.id)})


def available(db: Session, offering: Offering, exclude: UUID | None = None) -> int:
    seats = (
        db.scalar(
            select(func.count())
            .select_from(Enrollment)
            .where(
                Enrollment.offering_id == offering.id,
                Enrollment.status.in_(["pending_requirements", "confirmed", "active"]),
            )
        )
        or 0
    )
    query = (
        select(func.count())
        .select_from(Offer)
        .join(Application)
        .where(
            Application.offering_id == offering.id,
            Offer.status == "open",
            Offer.reserves_seat,
            Offer.expires_at > now(),
        )
    )
    if exclude:
        query = query.where(Offer.id != exclude)
    return offering.capacity - seats - (db.scalar(query) or 0)


def queue(db: Session, offering: Offering) -> list[WaitlistEntry]:
    return list(
        db.scalars(
            select(WaitlistEntry)
            .where(WaitlistEntry.offering_id == offering.id, WaitlistEntry.status == "waiting")
            .order_by(WaitlistEntry.priority.desc(), WaitlistEntry.created_at, WaitlistEntry.id)
        )
    )


def positions(db: Session, offering: Offering) -> None:
    for i, entry in enumerate(queue(db, offering), 1):
        entry.position_snapshot = i


def make_offer(
    db: Session,
    app: Application,
    offering: Offering,
    actor: UUID | None,
    expires: datetime,
    reserve: bool,
) -> Offer:
    require(app.status in {"under_review", "waitlisted"}, "Application is not ready for an offer.")
    child = db.get_one(Child, app.child_id)
    require(not child.archived_at, "Child is archived.")
    app.eligibility_result = eligibility(child, offering)
    require(
        app.eligibility_result["eligible"] or app.override_reason, "Eligibility override required."
    )
    require(expires > now(), "Expiry must be in the future.", 422)
    require(not reserve or available(db, offering) > 0, "No seats available.")
    row = Offer(
        application_id=app.id,
        offered_by=actor,
        expires_at=expires,
        reserves_seat=reserve,
        status="open",
        created_at=now(),
    )
    db.add(row)
    db.flush()
    if app.status == "waitlisted":
        waiting = queue(db, offering)
        require(
            waiting and waiting[0].application_id == app.id,
            "Promote the first waiting application.",
        )
        waiting[0].status = "promoted"
        activity(db, app, actor, "waitlist.promoted", entity=waiting[0].id)
        positions(db, offering)
    app.status = "offered"
    activity(db, app, actor, "offer.created", entity=row.id)
    notify(db, app, "offer.created", row.id)
    return row


def promote(db: Session, offering: Offering) -> None:
    for entry in queue(db, offering):
        if available(db, offering) <= 0:
            break
        app = db.get_one(Application, entry.application_id)
        child = db.get_one(Child, app.child_id)
        if child.archived_at or not (
            eligibility(child, offering)["eligible"] or app.override_reason
        ):
            entry.status = "needs_review"
            app.status = "under_review"
            activity(db, app, None, "application.under_review")
            positions(db, offering)
            continue
        make_offer(db, app, offering, None, now() + timedelta(days=2), True)


def close_offer(db: Session, row: Offer, actor: UUID | None, status: str) -> None:
    app = db.get_one(Application, row.application_id)
    row.status = status
    row.decided_at = now()
    app.status = "withdrawn" if status == "withdrawn" else "closed"
    activity(db, app, actor, "offer." + status, entity=row.id)


def expire_due(db: Session) -> int:
    from datetime import timedelta

    for offer in db.scalars(
        select(Offer).where(
            Offer.status == "open",
            Offer.expires_at > now(),
            Offer.expires_at <= now() + timedelta(days=1),
        )
    ):
        notify(db, db.get_one(Application, offer.application_id), "offer.expiring", offer.id)
    count = 0
    ids = list(
        db.scalars(
            select(Application.offering_id)
            .join(Offer)
            .where(Offer.status == "open", Offer.expires_at <= now())
            .distinct()
            .order_by(Application.offering_id)
        )
    )
    for key in ids:
        offering = lock_offering(db, key)
        for row in db.scalars(
            select(Offer)
            .join(Application)
            .where(
                Application.offering_id == key, Offer.status == "open", Offer.expires_at <= now()
            )
        ):
            close_offer(db, row, None, "expired")
            count += 1
        promote(db, offering)
    return count


def current_documents(db: Session) -> list[ConsentDocument]:
    versions = (
        select(ConsentDocument.key, func.max(ConsentDocument.version).label("version"))
        .where(ConsentDocument.effective_from <= now())
        .group_by(ConsentDocument.key)
        .subquery()
    )
    return list(
        db.scalars(
            select(ConsentDocument)
            .join(
                versions,
                (ConsentDocument.key == versions.c.key)
                & (ConsentDocument.version == versions.c.version),
            )
            .order_by(ConsentDocument.key)
        )
    )


def payment_satisfied(db: Session, enrollment: Enrollment) -> bool:
    from app.modules.finance.billing_hooks import is_payment_requirement_satisfied

    return is_payment_requirement_satisfied(db, enrollment.id)


def recompute_current(db: Session, actor: UUID | None) -> None:
    for en in db.scalars(
        select(Enrollment)
        .where(Enrollment.status.in_(["confirmed", "pending_requirements"]))
        .order_by(Enrollment.id)
        .with_for_update()
    ):
        refresh_requirements(db, en, actor)


def refresh_requirements(db: Session, row: Enrollment, actor: UUID | None) -> None:
    if row.status not in {"pending_requirements", "confirmed"}:
        return
    pending = []
    docs = current_documents(db)
    for doc in docs:
        if doc.key == "photo_video" or not doc.required:
            continue
        latest = db.scalar(
            select(ConsentAcceptance.accepted)
            .where(
                ConsentAcceptance.child_id == row.child_id,
                ConsentAcceptance.consent_document_id == doc.id,
            )
            .order_by(ConsentAcceptance.accepted_at.desc(), ConsentAcceptance.id.desc())
            .limit(1)
        )
        if not latest:
            pending.append("consent:" + doc.key)
    config = db.get(OfferingRequirements, row.offering_id)
    pending.extend(
        "document:" + d
        for d in (config.documents if config else [])
        if d not in row.documents_received
    )
    if not payment_satisfied(db, row):
        pending.append("payment")
    row.pending_reasons = pending
    state = "pending_requirements" if pending else "confirmed"
    if row.status != state:
        row.status = state
        row.confirmed_at = now() if not pending else None
        app = db.get_one(Application, db.get_one(Offer, row.offer_id).application_id)
        activity(db, app, actor, "enrollment." + state, entity=row.id)
        if state == "confirmed":
            notify(db, app, "enrollment.confirmed", row.id)


def accept(
    db: Session, offer: Offer, app: Application, offering: Offering, actor: UUID
) -> Enrollment:
    if offer.status == "accepted":
        return db.scalars(select(Enrollment).where(Enrollment.offer_id == offer.id)).one()
    require(offer.status == "open" and offer.expires_at > now(), "Offer is no longer open.")
    require(not db.get_one(Child, app.child_id).archived_at, "Child is archived.")
    require(available(db, offering, offer.id) > 0, "No seats available.")
    db.execute(select(Child.id).where(Child.id == app.child_id).with_for_update())
    offer.status = "accepted"
    offer.decided_at = now()
    app.status = "enrolled"
    funding = (
        offering.fee_model.value
        if offering.fee_model in (FeeModel.FREE, FeeModel.SPONSORED)
        else "paid"
    )
    row = Enrollment(
        child_id=app.child_id,
        offering_id=offering.id,
        offer_id=offer.id,
        funding=funding,
        status="pending_requirements",
        pending_reasons=[],
        documents_received=[],
        created_at=now(),
    )
    db.add(row)
    db.flush()
    activity(db, app, actor, "offer.accepted", entity=offer.id)
    activity(db, app, actor, "enrollment.created", entity=row.id)
    refresh_requirements(db, row, actor)
    return row
