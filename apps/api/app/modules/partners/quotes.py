from datetime import date, timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi import APIRouter, Request, Response
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.modules.catalog.models import (
    FeeModel,
    Offering,
    OfferingLanguage,
    OfferingVisibility,
    Program,
)
from app.modules.core.models import FileObject, Location
from app.modules.partners import schemas as s
from app.modules.partners.common import (
    Db,
    Staff,
    conflict,
    event,
    fields,
    missing,
    now,
    parent,
    partners,
    write,
)
from app.modules.partners.models import (
    Agreement,
    AgreementPrice,
    Partner,
    Proposal,
    ProposalGroup,
    ProposalOption,
    ProposalSection,
)
from app.modules.scheduling.models import Cohort

router = APIRouter(tags=["partner proposals"])
SECTIONS = {
    "intro": (
        "Ju paraqesim propozimin për bashkëpunim.",
        "Please find our partnership proposal below.",
    ),
    "about_us": ("Young Engineers Prishtina", "Young Engineers Prishtina"),
    "program": (
        "Programi sipas opsionit të zgjedhur.",
        "Program as specified in the selected option.",
    ),
    "session_flow": (
        "Përgatitje, aktivitet praktik dhe reflektim.",
        "Preparation, hands-on activity and reflection.",
    ),
    "schedule": (
        "Orari përfundimtar përcaktohet me marrëveshje.",
        "The final timetable is agreed with the partner.",
    ),
    "responsibilities": (
        "Përgjegjësitë dakordohen para fillimit.",
        "Responsibilities are agreed before the start.",
    ),
    "investment": ("Çmimet janë në euro.", "Prices are in euro."),
    "terms": ("Faturimi sipas marrëveshjes.", "Billing is subject to the agreement."),
    "next_steps": (
        "Zgjidhni opsionin për hartimin e marrëveshjes.",
        "Choose an option to prepare the agreement.",
    ),
}


def totals(o: s.Option) -> dict[str, Any]:
    """Quote projection uses evenly spaced planned days; monthly basis counts calendar months."""
    n = len(o.groups)
    per = o.sessions_per_week_per_group
    weeks = o.weeks_planned
    first_week_units = n * per
    if o.price_basis == "per_group_session":
        units = first_week_units * weeks
        cutoff = (o.promo_valid_until - o.start_date).days if o.promo_valid_until else 7 * weeks
        eligible = n * sum(w * 7 + i * 7 // per <= cutoff for w in range(weeks) for i in range(per))
    elif o.price_basis == "per_child_month":
        children = sum(g.expected_children for g in o.groups)
        days = [o.start_date + timedelta(days=k) for k in range(weeks * 7)]
        months = {(d.year, d.month) for d in days}
        units = len(months) * children
        eligible = children * len(
            {(d.year, d.month) for d in days if not o.promo_valid_until or d <= o.promo_valid_until}
        )
    else:
        units = 1
        eligible = int(not o.promo_valid_until or o.start_date <= o.promo_valid_until)
    used = min(eligible, o.promo_sessions_limit or units) if o.promo_price is not None else 0
    discount = o.regular_price - (o.promo_price if o.promo_price is not None else o.regular_price)
    regular = o.regular_price * units
    wr = o.regular_price * first_week_units if o.price_basis == "per_group_session" else None
    return {
        "groups_count": n,
        "units": units,
        "promo_units": used,
        "regular_total": regular,
        "projected_total": regular - discount * used,
        "savings": discount * used,
        "regular_weekly": wr,
        "weekly": wr - discount * min(used, first_week_units) if wr is not None else None,
        "weekly_savings": discount * min(used, first_week_units) if wr is not None else None,
    }


@router.post("/proposals/preview")
def preview(body: s.Option, context: Staff) -> dict[str, Any]:
    return totals(body)


def options(db: Session, key: UUID) -> list[ProposalOption]:
    return list(
        db.scalars(
            select(ProposalOption)
            .where(ProposalOption.proposal_id == key)
            .order_by(ProposalOption.position)
        )
    )


def option_data(db: Session, o: ProposalOption) -> s.Option:
    groups = [
        s.Group.model_validate(g)
        for g in db.scalars(
            select(ProposalGroup)
            .where(ProposalGroup.option_id == o.id)
            .order_by(ProposalGroup.label)
        )
    ]
    return s.Option(
        **fields(o, *(k for k in s.Option.model_fields if k != "groups")), groups=groups
    )


def sections(db: Session, key: UUID) -> list[s.Section]:
    return [
        s.Section.model_validate(r)
        for r in db.scalars(
            select(ProposalSection)
            .where(ProposalSection.proposal_id == key)
            .order_by(ProposalSection.position)
        )
    ]


def quote(db: Session, ctx: Staff, key: UUID, lock: bool = False) -> Proposal:
    q = select(Proposal).where(
        Proposal.id == key, Proposal.partner_id.in_(partners(ctx).with_only_columns(Partner.id))
    )
    row = db.scalar(q.with_for_update() if lock else q)
    if not row:
        raise missing()
    return row


def overview(row: Proposal) -> dict[str, Any]:
    return fields(
        row,
        "id",
        "number",
        "partner_id",
        "title",
        "language",
        "status",
        "valid_until",
        "version",
        "supersedes_id",
        "sent_at",
        "decided_at",
    )


def view(db: Session, row: Proposal) -> dict[str, Any]:
    return {
        **overview(row),
        "options": [
            {**body.model_dump(), "id": o.id, "chosen": o.chosen, "totals": totals(body)}
            for o in options(db, row.id)
            for body in [option_data(db, o)]
        ],
        "sections": sections(db, row.id),
    }


def save_items(db: Session, row: Proposal, body: s.Quote) -> None:
    for i, opt in enumerate(body.options):
        if not db.get(Program, opt.program_id):
            raise missing()
        o = ProposalOption(**opt.model_dump(exclude={"groups"}), proposal_id=row.id, position=i)
        db.add(o)
        db.flush()
        db.add_all([ProposalGroup(**g.model_dump(), option_id=o.id) for g in opt.groups])
    changes: dict[str, s.Section] = {sec.key: sec for sec in body.sections}
    for idx, (key, (sq, en)) in enumerate(SECTIONS.items()):
        db.add(
            ProposalSection(
                proposal_id=row.id,
                position=idx,
                key=key,
                body_sq=changes[key].body_sq if key in changes else sq,
                body_en=changes[key].body_en if key in changes else en,
            )
        )


def new(db: Session, ctx: Staff, body: s.Quote, previous: Proposal | None = None) -> Proposal:
    row = Proposal(
        **body.model_dump(exclude={"options", "sections"}),
        status="draft",
        prepared_by=ctx.auth.user.id,
        version=previous.version + 1 if previous else 1,
        supersedes_id=previous.id if previous else None,
        number="Q-" + uuid4().hex[:16].upper(),
    )
    db.add(row)
    db.flush()
    save_items(db, row, body)
    return row


@router.get("/proposals")
def proposals(context: Staff, db: Db, partner_id: UUID | None = None) -> list[dict[str, Any]]:
    q = select(Proposal).where(
        Proposal.partner_id.in_(partners(context).with_only_columns(Partner.id))
    )
    if partner_id:
        q = q.where(Proposal.partner_id == partner_id)
    return [overview(r) for r in db.scalars(q.order_by(Proposal.title, Proposal.version.desc()))]


@router.get("/proposals/{key}")
def get_quote(key: UUID, context: Staff, db: Db) -> dict[str, Any]:
    return view(db, quote(db, context, key))


@router.post("/proposals", dependencies=write, status_code=201)
def create(body: s.Quote, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    parent(db, context, body.partner_id, True)
    row = new(db, context, body)
    event(db, context, request, "proposal.created", row.id, row.partner_id)
    db.commit()
    return view(db, row)


@router.put("/proposals/{key}", dependencies=write)
def edit(key: UUID, body: s.Quote, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    row = quote(db, context, key, True)
    if row.status != "draft" or row.partner_id != body.partner_id:
        raise conflict("Only drafts may be edited; the partner cannot change.")
    db.execute(delete(ProposalOption).where(ProposalOption.proposal_id == key))
    db.execute(delete(ProposalSection).where(ProposalSection.proposal_id == key))
    row.title, row.language, row.valid_until = body.title, body.language, body.valid_until
    save_items(db, row, body)
    event(db, context, request, "proposal.edited", key, row.partner_id)
    db.commit()
    return view(db, row)


@router.delete("/proposals/{key}", dependencies=write, status_code=204)
def discard(key: UUID, context: Staff, db: Db, request: Request) -> Response:
    row = quote(db, context, key, True)
    if row.status != "draft" or row.supersedes_id:
        raise conflict("Only an unversioned draft can be deleted.")
    event(db, context, request, "proposal.deleted", key, row.partner_id)
    db.delete(row)
    db.commit()
    return Response(status_code=204)


@router.post("/proposals/{key}/new-version", dependencies=write)
def version(key: UUID, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    old = quote(db, context, key, True)
    if old.status in {"accepted", "superseded"}:
        raise conflict("This version cannot be revised.")
    data = s.Quote(
        **fields(old, "partner_id", "title", "language", "valid_until"),
        options=[option_data(db, o) for o in options(db, key)],
        sections=sections(db, key),
    )
    row = new(db, context, data, old)
    old.status = "superseded"
    event(db, context, request, "proposal.versioned", row.id, row.partner_id)
    db.commit()
    return view(db, row)


@router.post("/proposals/{key}/send", dependencies=write)
def send(key: UUID, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    row = quote(db, context, key, True)
    if row.status != "draft" or row.valid_until < date.today():
        raise conflict("Only an unexpired draft may be marked sent.")
    row.status = "sent"
    row.sent_at = now()
    p = parent(db, context, row.partner_id, True)
    if p.relationship_status in {"lead", "contacted"}:
        p.relationship_status = "proposal_sent"
        event(db, context, request, "partner.status_changed", p.id, p.id)
    event(db, context, request, "proposal.sent", key, row.partner_id)
    from app.modules.comms.service import partners as notify_school

    notify_school(db, row.partner_id, "proposal.sent", key)
    db.commit()
    return view(db, row)


@router.post("/proposals/{key}/reject", dependencies=write)
def reject(key: UUID, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    row = quote(db, context, key, True)
    if row.status != "sent":
        raise conflict("Only sent proposals can be rejected.")
    row.status = "rejected"
    row.decided_at = now()
    event(db, context, request, "proposal.rejected", key, row.partner_id)
    db.commit()
    return view(db, row)


@router.post("/proposals/{key}/accept", dependencies=write)
def accept(key: UUID, body: s.Accept, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    row = quote(db, context, key, True)
    o = db.get(ProposalOption, body.option_id)
    if not o or o.proposal_id != key:
        raise missing()
    if row.status == "accepted" and o.chosen:
        return view(db, row)
    if row.status != "sent":
        raise conflict("Only a sent proposal can be accepted.")
    if row.valid_until < date.today():
        row.status = "expired"
        db.commit()
        raise conflict("The proposal has expired.")
    row.status = "accepted"
    row.decided_at = now()
    o.chosen = True
    a = Agreement(
        partner_id=row.partner_id,
        proposal_id=key,
        option_id=o.id,
        number="A-" + uuid4().hex[:16].upper(),
        status="draft",
        start_date=o.start_date,
        end_date=o.start_date + timedelta(weeks=o.weeks_planned, days=-1),
        payment_terms_days=30,
    )
    db.add(a)
    db.flush()
    db.add(
        AgreementPrice(
            agreement_id=a.id,
            **fields(
                o,
                "program_id",
                "price_basis",
                "regular_price",
                "promo_price",
                "promo_valid_until",
                "promo_sessions_limit",
                "vat_mode",
            ),
        )
    )
    event(db, context, request, "agreement.created", a.id, row.partner_id)
    event(db, context, request, "proposal.accepted", key, row.partner_id)
    db.commit()
    return view(db, row)


def agreement(db: Session, ctx: Staff, key: UUID) -> Agreement:
    row = db.scalar(
        select(Agreement)
        .where(
            Agreement.id == key,
            Agreement.partner_id.in_(partners(ctx).with_only_columns(Partner.id)),
        )
        .with_for_update()
    )
    if not row:
        raise missing()
    return row


def agreement_view(row: Agreement) -> dict[str, Any]:
    return fields(
        row,
        "id",
        "partner_id",
        "proposal_id",
        "number",
        "status",
        "start_date",
        "end_date",
        "payment_terms_days",
        "billing_cycle",
        "signed_at",
        "file_id",
        "offering_id",
    )


@router.get("/agreements")
def agreements(context: Staff, db: Db) -> list[dict[str, Any]]:
    return [
        agreement_view(a)
        for a in db.scalars(
            select(Agreement).where(
                Agreement.partner_id.in_(partners(context).with_only_columns(Partner.id))
            )
        )
    ]


@router.post("/agreements", dependencies=write, status_code=201)
def direct_agreement(
    body: s.DirectAgreement, context: Staff, db: Db, request: Request
) -> dict[str, Any]:
    parent(db, context, body.partner_id, True)
    opt = body.option
    if not db.get(Program, opt.program_id):
        raise missing()
    a = Agreement(
        partner_id=body.partner_id,
        number="A-" + uuid4().hex[:16].upper(),
        status="draft",
        start_date=opt.start_date,
        end_date=opt.start_date + timedelta(weeks=opt.weeks_planned, days=-1),
        payment_terms_days=30,
        standalone=body.model_dump(mode="json"),
    )
    db.add(a)
    db.flush()
    db.add(
        AgreementPrice(
            agreement_id=a.id,
            **opt.model_dump(
                include={
                    "program_id",
                    "price_basis",
                    "regular_price",
                    "promo_price",
                    "promo_valid_until",
                    "promo_sessions_limit",
                    "vat_mode",
                }
            ),
        )
    )
    event(db, context, request, "agreement.created", a.id, a.partner_id)
    db.commit()
    return agreement_view(a)


@router.get("/agreements/{key}")
def agreement_detail(key: UUID, context: Staff, db: Db) -> dict[str, Any]:
    a = agreement(db, context, key)
    price = db.get_one(AgreementPrice, a.id)
    return {
        **agreement_view(a),
        "price": fields(
            price,
            "program_id",
            "price_basis",
            "regular_price",
            "promo_price",
            "promo_sessions_limit",
            "promo_valid_until",
            "vat_mode",
        ),
    }


@router.delete("/agreements/{key}", dependencies=write, status_code=204)
def discard_agreement(key: UUID, context: Staff, db: Db, request: Request) -> Response:
    a = agreement(db, context, key)
    if a.status != "draft" or a.proposal_id:
        raise conflict("Only independent unsigned drafts can be deleted.")
    event(db, context, request, "agreement.discarded", key, a.partner_id)
    db.delete(db.get_one(AgreementPrice, key))
    db.flush()
    db.delete(a)
    db.commit()
    return Response(status_code=204)


@router.put("/agreements/{key}", dependencies=write)
def edit_agreement(
    key: UUID, body: s.AgreementEdit, context: Staff, db: Db, request: Request
) -> dict[str, Any]:
    a = agreement(db, context, key)
    if a.status != "draft" or body.end_date < body.start_date:
        raise conflict("Invalid dates or agreement is no longer a draft.")
    if body.file_id:
        f = db.get(FileObject, body.file_id)
        if (
            not f
            or f.deleted_at
            or f.owner_entity_type != "agreement"
            or f.owner_entity_id != key
            or f.uploaded_by != context.auth.user.id
        ):
            raise missing()
    for k, v in body.model_dump().items():
        setattr(a, k, v)
    event(db, context, request, "agreement.edited", key, a.partner_id)
    db.commit()
    return agreement_view(a)


@router.post("/agreements/{key}/sign", dependencies=write)
def sign(key: UUID, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    a = agreement(db, context, key)
    if a.status != "draft":
        raise conflict("Only a draft can be signed.")
    a.status = "signed"
    a.signed_at = now()
    event(db, context, request, "agreement.signed", key, a.partner_id)
    db.commit()
    return agreement_view(a)


@router.post("/agreements/{key}/activate", dependencies=write)
def activate(
    key: UUID, body: s.Activate, context: Staff, db: Db, request: Request
) -> dict[str, Any]:
    a = agreement(db, context, key)
    if a.status == "active":
        return agreement_view(a)
    if a.status != "signed":
        raise conflict("Sign the agreement first.")
    p = parent(db, context, a.partner_id, True)
    loc = db.get(Location, body.location_id)
    if not loc or loc.organization_id != p.organization_id or not loc.active:
        raise missing()
    if body.age_min > body.age_max:
        raise conflict("Invalid age range.")
    language: str
    if a.standalone:
        terms = s.DirectAgreement.model_validate(a.standalone)
        opt, title, language = terms.option, terms.title, terms.language
    else:
        assert a.option_id and a.proposal_id
        opt = option_data(db, db.get_one(ProposalOption, a.option_id))
        prop = db.get_one(Proposal, a.proposal_id)
        title, language = prop.title, prop.language
    offering = Offering(
        slug="agreement-" + a.id.hex,
        partner_id=p.id,
        program_id=opt.program_id,
        location_id=loc.id,
        title_sq=title,
        title_en=title,
        language=OfferingLanguage(language),
        age_min=body.age_min,
        age_max=body.age_max,
        age_reference_date=a.start_date,
        start_date=a.start_date,
        end_date=a.end_date,
        session_minutes=opt.session_minutes,
        sessions_planned=opt.weeks_planned * opt.sessions_per_week_per_group,
        capacity=sum(g.expected_children for g in opt.groups),
        fee_model=FeeModel.GROUP_PER_SESSION,
        list_price=opt.regular_price if opt.price_basis == "per_group_session" else None,
        visibility=OfferingVisibility.INTERNAL,
        registration_open=False,
        created_at=now(),
    )
    db.add(offering)
    db.flush()
    db.add_all(
        [
            Cohort(
                code=g.label,
                offering_id=offering.id,
                partner_id=p.id,
                location_id=loc.id,
                capacity=g.expected_children,
                status="planned",
                created_at=now(),
            )
            for g in opt.groups
        ]
    )
    a.offering_id = offering.id
    a.status = "active"
    if p.relationship_status != "active":
        p.relationship_status = "active"
        event(db, context, request, "partner.status_changed", p.id, p.id)
    event(db, context, request, "agreement.activated", key, p.id)
    db.commit()
    return agreement_view(a)


@router.post("/agreements/{key}/end", dependencies=write)
def end(key: UUID, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    a = agreement(db, context, key)
    if a.status != "active":
        raise conflict("Only active agreements can end.")
    a.status = "ended"
    event(db, context, request, "agreement.ended", key, a.partner_id)
    db.commit()
    return agreement_view(a)
