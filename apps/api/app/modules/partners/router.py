from typing import Any, get_args
from uuid import UUID

from fastapi import APIRouter, Request, Response
from sqlalchemy import select, update

from app.modules.catalog.models import Program
from app.modules.core.models import Location, Organization
from app.modules.partners import schemas as s
from app.modules.partners.common import (
    Db,
    Staff,
    conflict,
    event,
    fields,
    missing,
    orgs,
    parent,
    partners,
    write,
)
from app.modules.partners.models import (
    Agreement,
    Partner,
    PartnerActivity,
    PartnerContact,
    Proposal,
)

router = APIRouter(tags=["partners"])


@router.get("/partners/{key}/cohorts")
def partner_groups(key: UUID, context: Staff, db: Db) -> list[dict[str, Any]]:
    from app.modules.scheduling.models import Cohort

    parent(db, context, key)
    return [
        fields(c, "id", "code", "capacity", "status")
        for c in db.scalars(select(Cohort).where(Cohort.partner_id == key).order_by(Cohort.code))
    ]


@router.get("/partners/setup")
def setup(context: Staff, db: Db) -> dict[str, Any]:
    permitted = select(Organization.id).where(orgs(context))
    # Partner-scoped staff may choose locations only within their assigned partner's organization.
    assigned = partners(context).with_only_columns(Partner.organization_id)
    return {
        "organizations": [
            fields(x, "id", "name")
            for x in db.scalars(select(Organization).where(Organization.id.in_(permitted)))
        ],
        "locations": [
            fields(x, "id", "name", "organization_id")
            for x in db.scalars(
                select(Location).where(
                    Location.active.is_(True),
                    (
                        Location.organization_id.in_(permitted)
                        | Location.organization_id.in_(assigned)
                    ),
                )
            )
        ],
        "programs": [fields(x, "id", "name_en", "name_sq") for x in db.scalars(select(Program))]
        if db.scalar(permitted.limit(1)) or db.scalar(assigned.limit(1))
        else [],
    }


@router.get("/partners", response_model=list[s.PartnerView])
def listing(context: Staff, db: Db) -> list[Partner]:
    return list(db.scalars(partners(context).order_by(Partner.name, Partner.id)))


@router.get("/pipeline")
def pipeline(context: Staff, db: Db) -> dict[str, list[dict[str, Any]]]:
    board: dict[str, list[dict[str, Any]]] = {k: [] for k in get_args(s.Stage)}
    for p in listing(context, db):
        board[p.relationship_status].append(fields(p, "id", "name", "type"))
    return board


@router.get("/partners/{key}", response_model=s.PartnerView)
def detail(key: UUID, context: Staff, db: Db) -> Partner:
    return parent(db, context, key)


@router.post("/partners", dependencies=write, status_code=201, response_model=s.PartnerView)
def create(body: s.NewPartner, context: Staff, db: Db, request: Request) -> Partner:
    if not db.scalar(
        select(Organization.id).where(Organization.id == body.organization_id, orgs(context))
    ):
        raise missing()
    p = Partner(
        **body.model_dump(exclude={"website"}), website=str(body.website) if body.website else None
    )
    db.add(p)
    db.flush()
    event(db, context, request, "partner.created", p.id, p.id)
    db.commit()
    return p


@router.put("/partners/{key}", dependencies=write, response_model=s.PartnerView)
def edit(key: UUID, body: s.PartnerFields, context: Staff, db: Db, request: Request) -> Partner:
    p = parent(db, context, key, True)
    action = (
        "partner.status_changed"
        if p.relationship_status != body.relationship_status
        else "partner.updated"
    )
    for k, v in body.model_dump(exclude={"website"}).items():
        setattr(p, k, v)
    p.website = str(body.website) if body.website else None
    event(db, context, request, action, key, key)
    db.commit()
    return p


@router.delete("/partners/{key}", dependencies=write, status_code=204)
def archive(key: UUID, context: Staff, db: Db, request: Request) -> Response:
    p = parent(db, context, key, True)
    if db.scalar(
        select(Agreement.id)
        .where(Agreement.partner_id == key, Agreement.status != "ended")
        .limit(1)
    ) or db.scalar(
        select(Proposal.id)
        .where(Proposal.partner_id == key, Proposal.status.in_(["sent", "draft"]))
        .limit(1)
    ):
        raise conflict("Close outstanding proposals and agreements before archiving.")
    p.archived = True
    event(db, context, request, "partner.archived", key, key)
    db.commit()
    return Response(status_code=204)


@router.get("/partners/{key}/contacts")
def contacts(key: UUID, context: Staff, db: Db) -> list[dict[str, Any]]:
    parent(db, context, key)
    return [
        fields(c, "id", *s.Contact.model_fields)
        for c in db.scalars(
            select(PartnerContact)
            .where(PartnerContact.partner_id == key)
            .order_by(PartnerContact.is_primary.desc(), PartnerContact.name)
        )
    ]


@router.post("/partners/{key}/contacts", dependencies=write, status_code=201)
@router.put("/partners/{key}/contacts/{contact_id}", dependencies=write)
def save_contact(
    key: UUID,
    body: s.Contact,
    context: Staff,
    db: Db,
    request: Request,
    contact_id: UUID | None = None,
) -> dict[str, Any]:
    parent(db, context, key, True)
    c = db.get(PartnerContact, contact_id) if contact_id else PartnerContact(partner_id=key)
    if not c or c.partner_id != key:
        raise missing()
    if body.is_primary:
        db.execute(
            update(PartnerContact).where(PartnerContact.partner_id == key).values(is_primary=False)
        )
    for k, v in body.model_dump().items():
        setattr(c, k, v)
    db.add(c)
    db.flush()
    event(db, context, request, "partner.contact_saved", c.id, key)
    db.commit()
    return fields(c, "id", *s.Contact.model_fields)


@router.delete("/partners/{key}/contacts/{cid}", dependencies=write, status_code=204)
def remove_contact(key: UUID, cid: UUID, context: Staff, db: Db, request: Request) -> Response:
    parent(db, context, key, True)
    c = db.get(PartnerContact, cid)
    if not c or c.partner_id != key:
        raise missing()
    db.delete(c)
    event(db, context, request, "partner.contact_removed", cid, key)
    db.commit()
    return Response(status_code=204)


@router.get("/partners/{key}/activities")
def activities(key: UUID, context: Staff, db: Db) -> list[dict[str, Any]]:
    parent(db, context, key)
    return [
        fields(a, "id", "owner_id", *s.Activity.model_fields)
        for a in db.scalars(
            select(PartnerActivity)
            .where(PartnerActivity.partner_id == key)
            .order_by(PartnerActivity.day.desc())
        )
    ]


@router.post("/partners/{key}/activities", dependencies=write, status_code=201)
def record(key: UUID, body: s.Activity, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    parent(db, context, key, True)
    if body.next_step_date and (not body.next_step or body.next_step_date < body.day):
        raise conflict("Specify a valid follow-up step and date.")
    a = PartnerActivity(**body.model_dump(), partner_id=key, owner_id=context.auth.user.id)
    db.add(a)
    db.flush()
    event(db, context, request, "partner.activity_logged", a.id, key)
    db.commit()
    return fields(a, "id", "owner_id", *s.Activity.model_fields)
