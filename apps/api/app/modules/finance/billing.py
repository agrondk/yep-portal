from calendar import monthrange
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Query, Request
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.modules.admissions.models import Child, Enrollment, Household
from app.modules.catalog.models import Offering
from app.modules.core.models import Location
from app.modules.finance import schemas as s
from app.modules.finance.models import DocumentLine, FinancialDocument, Party
from app.modules.finance.router import (
    CENT,
    Db,
    Staff,
    check_org,
    log,
    missing,
    organizations,
    post_document,
    problem,
    save_draft,
    write,
)
from app.modules.finance.settlement import ZERO, refresh, require_finance
from app.modules.finance.transactions import (
    BilledSession,
    DiscountRule,
    FamilyCharge,
    FeeSchedule,
    FundingCommitment,
    TaxSetting,
)
from app.modules.partners.models import (
    Agreement,
    AgreementPrice,
    Partner,
    ProposalGroup,
    SessionConfirmation,
)
from app.modules.scheduling.models import ClassSession, Cohort

router = APIRouter(prefix="/finance", tags=["billing"])


@router.get("/setup")
def setup(db: Db, ctx: Staff) -> dict[str, Any]:
    from app.modules.core.models import Organization

    return {
        "organizations": [
            {"id": o.id, "name": o.name}
            for o in db.scalars(select(Organization).where(Organization.id.in_(organizations(ctx))))
        ],
        "offerings": [
            {"id": o.id, "name": o.title_en or o.title_sq or o.slug}
            for o in db.scalars(
                select(Offering)
                .join(Location, Location.id == Offering.location_id)
                .where(Location.organization_id.in_(organizations(ctx)))
            )
        ],
    }


def linked(db: Session, org: UUID, kind: str, ref: UUID, name: str) -> Party:
    db.execute(
        insert(Party)
        .values(organization_id=org, type=kind, ref_id=ref, display_name=name)
        .on_conflict_do_nothing()
    )
    return db.scalars(
        select(Party).where(Party.organization_id == org, Party.type == kind, Party.ref_id == ref)
    ).one()


def offer(db: Session, ctx: Staff, key: UUID) -> tuple[Offering, UUID]:
    o = db.get(Offering, key)
    if not o:
        raise missing()
    org = db.get_one(Location, o.location_id).organization_id
    check_org(db, ctx, org)
    return o, org


class Schedule(s.Data):
    offering_id: UUID
    valid_from: date
    amount: s.Nonnegative
    days: list[Annotated[int, Field(ge=0, le=730)]] = Field(default_factory=list, max_length=36)


@router.post("/fee-schedules", dependencies=write)
def fee(body: Schedule, db: Db, ctx: Staff, request: Request) -> dict[str, UUID]:
    o, org = offer(db, ctx, body.offering_id)
    if sorted(set(body.days)) != body.days:
        raise problem("Installment offsets must increase.")
    key = db.scalar(
        insert(FeeSchedule)
        .values(
            offering_id=o.id,
            valid_from=body.valid_from,
            amount=body.amount,
            fee_model=o.fee_model.value,
            installments_plan=[{"days": d} for d in body.days],
        )
        .on_conflict_do_nothing()
        .returning(FeeSchedule.id)
    )
    if not key:
        raise problem("An effective schedule already exists on that date.")
    log(db, ctx, request, "fee_schedule.created", key, org)
    db.commit()
    return {"id": key}


class Discount(s.Data):
    organization_id: UUID
    code: s.Name
    type: Literal["percent", "fixed", "promo_price"]
    value: s.Nonnegative
    applies_to: UUID | None = None
    valid_from: date
    valid_to: date | None = None
    max_uses: Annotated[int, Field(gt=0)] | None = None
    requires_approval: bool = True


@router.post("/discounts", dependencies=write)
def discount(body: Discount, db: Db, ctx: Staff, request: Request) -> dict[str, UUID]:
    check_org(db, ctx, body.organization_id)
    if body.applies_to and offer(db, ctx, body.applies_to)[1] != body.organization_id:
        raise missing()
    if (body.type == "percent" and body.value > 100) or (
        body.valid_to and body.valid_to < body.valid_from
    ):
        raise problem("Invalid discount terms.")
    key = db.scalar(
        insert(DiscountRule)
        .values(**body.model_dump())
        .on_conflict_do_nothing()
        .returning(DiscountRule.id)
    )
    if not key:
        raise problem("Code already exists.")
    log(db, ctx, request, "discount.created", key, body.organization_id)
    db.commit()
    return {"id": key}


@router.get("/discounts")
def discounts(db: Db, ctx: Staff) -> list[dict[str, Any]]:
    return [
        {
            "id": r.id,
            **{k: getattr(r, k) for k in Discount.model_fields},
            "approved": bool(r.approved_by),
        }
        for r in db.scalars(
            select(DiscountRule).where(DiscountRule.organization_id.in_(organizations(ctx)))
        )
    ]


@router.post("/discounts/{key}/approve", dependencies=write)
def approve_discount(key: UUID, db: Db, ctx: Staff, request: Request) -> dict[str, bool]:
    r = db.get(DiscountRule, key, with_for_update=True)
    if not r:
        raise missing()
    check_org(db, ctx, r.organization_id)
    require_finance(ctx, r.organization_id)
    r.approved_by = ctx.auth.user.id
    log(db, ctx, request, "discount.approved", key, r.organization_id)
    db.commit()
    return {"approved": True}


class Tax(s.Data):
    organization_id: UUID
    name: s.Name
    rate: Annotated[Decimal, Field(ge=0, le=100, decimal_places=3)]
    active: bool = False
    confirmed_by_finance: bool = False


@router.get("/tax-settings")
def taxes(db: Db, ctx: Staff) -> list[dict[str, Any]]:
    return [
        {"id": r.id, **Tax.model_validate(r).model_dump(mode="json")}
        for r in db.scalars(
            select(TaxSetting).where(TaxSetting.organization_id.in_(organizations(ctx)))
        )
    ]


@router.post("/tax-settings", dependencies=write)
def tax(body: Tax, db: Db, ctx: Staff, request: Request) -> dict[str, UUID]:
    from app.modules.core.models import Organization

    check_org(db, ctx, body.organization_id)
    require_finance(ctx, body.organization_id)
    db.get_one(Organization, body.organization_id, with_for_update=True)
    if body.active and not body.confirmed_by_finance:
        raise problem("Confirm the rate before activation.")
    for old in db.scalars(
        select(TaxSetting).where(
            TaxSetting.organization_id == body.organization_id, TaxSetting.active
        )
    ):
        old.active = False
    row = TaxSetting(**body.model_dump())
    db.add(row)
    db.flush()
    log(db, ctx, request, "tax_setting.changed", row.id, body.organization_id)
    db.commit()
    return {"id": row.id}


def rate_for(db: Session, org: UUID) -> Decimal:
    return (
        db.scalar(
            select(TaxSetting.rate).where(
                TaxSetting.organization_id == org,
                TaxSetting.active,
                TaxSetting.confirmed_by_finance,
            )
        )
        or ZERO
    )


class Commitment(s.Data):
    sponsor_party_id: UUID
    amount: s.PositiveMoney
    valid_from: date
    valid_to: date
    initiative_id: UUID | None = None


@router.post("/funding-commitments", dependencies=write)
def commitment(body: Commitment, db: Db, ctx: Staff, request: Request) -> dict[str, UUID]:
    p = db.get(Party, body.sponsor_party_id)
    if not p or p.type != "partner" or body.valid_to < body.valid_from:
        raise problem("Invalid sponsor or period.")
    check_org(db, ctx, p.organization_id)
    row = FundingCommitment(**body.model_dump())
    db.add(row)
    db.flush()
    log(db, ctx, request, "funding.committed", row.id, p.organization_id)
    db.commit()
    return {"id": row.id}


class FamilyBill(s.Data):
    enrollment_id: UUID
    issue_date: date
    discount_id: UUID | None = None
    commitment_id: UUID | None = None


@router.post("/family-invoices", dependencies=write)
def family_bill(body: FamilyBill, db: Db, ctx: Staff, request: Request) -> dict[str, Any]:
    en = db.get(Enrollment, body.enrollment_id, with_for_update=True)
    if not en:
        raise missing()
    o, org = offer(db, ctx, en.offering_id)
    if en.funding == "free":
        return {"outcome": "free", "guardian_debt": "0.00"}
    if en.funding not in ("paid", "sponsored") or en.status in (
        "cancelled",
        "withdrawn",
        "transferred",
    ):
        raise problem("Enrollment is not billable.")
    day = body.issue_date
    period = day.strftime("%Y-%m") if o.fee_model.value == "per_child_month" else "term"
    if period != "term" and (
        period < o.start_date.strftime("%Y-%m") or period > o.end_date.strftime("%Y-%m")
    ):
        raise problem("Month outside offering dates.")
    prior = db.get(FamilyCharge, (en.id, period))
    if prior:
        return {"document_id": prior.document_id, "outcome": "already billed"}
    schedule = db.scalar(
        select(FeeSchedule)
        .where(FeeSchedule.offering_id == o.id, FeeSchedule.valid_from <= day)
        .order_by(FeeSchedule.valid_from.desc())
        .limit(1)
    )
    price = schedule.amount if schedule else o.list_price
    if price is None:
        raise problem("Configure a fee schedule first.")
    qty = Decimal(o.sessions_planned if o.fee_model.value == "per_session" else 1)
    gross = price * qty
    reduction = ZERO
    if body.discount_id:
        rule = db.get(DiscountRule, body.discount_id, with_for_update=True)
        if (
            not rule
            or rule.organization_id != org
            or rule.applies_to not in (None, o.id)
            or rule.valid_from > day
            or (rule.valid_to and rule.valid_to < day)
            or (rule.requires_approval and not rule.approved_by)
            or (rule.max_uses and rule.used >= rule.max_uses)
        ):
            raise problem("Discount is not eligible.")
        reduction = min(
            gross,
            rule.value
            if rule.type == "fixed"
            else gross * rule.value / 100
            if rule.type == "percent"
            else max(ZERO, gross - rule.value * qty),
        ).quantize(CENT, rounding=ROUND_HALF_UP)
        rule.used += 1
        log(db, ctx, request, "discount.applied", rule.id, org)
    tax_rate = rate_for(db, org)
    tax_amount = ((gross - reduction) * tax_rate / 100).quantize(CENT, rounding=ROUND_HALF_UP)
    total = gross - reduction + tax_amount
    if en.funding == "sponsored":
        fund = (
            db.get(FundingCommitment, body.commitment_id, with_for_update=True)
            if body.commitment_id
            else None
        )
        if (
            not fund
            or not fund.valid_from <= day <= fund.valid_to
            or fund.committed + total > fund.amount
            or (fund.initiative_id and fund.initiative_id != en.sponsor_initiative_id)
        ):
            raise problem("An eligible funded commitment is required; no family charge was made.")
        party = db.get_one(Party, fund.sponsor_party_id)
        if party.organization_id != org or o.currency != "EUR":
            raise problem("Sponsor organization or currency mismatch.")
        fund.committed += total
    else:
        if body.commitment_id:
            raise problem("Commitments apply only to sponsored seats.")
        child = db.get_one(Child, en.child_id)
        if not child.household_id:
            raise problem("No family billing contact.")
        h = db.get_one(Household, child.household_id)
        party = linked(db, org, "household", h.id, h.name)
    dates = (
        [day + timedelta(days=x["days"]) for x in schedule.installments_plan] if schedule else []
    )
    draft = s.InvoiceDraft(
        party_id=party.id,
        currency=o.currency,
        issue_date=day,
        due_date=dates[-1] if dates else day + timedelta(days=30),
        lines=[
            s.DraftLine(
                description=o.title_en or o.title_sq or "Enrollment",
                quantity=qty,
                unit_price=price,
                discount_amount=reduction,
            )
        ],
    )
    v = save_draft(draft, db, ctx, request, commit=False)
    d = db.get_one(FinancialDocument, v.id)
    d.source_type = "enrollment"
    d.source_id = en.id
    d.total = total
    line = db.scalars(select(DocumentLine).where(DocumentLine.document_id == d.id)).one()
    line.location_id, line.program_id, line.enrollment_id = o.location_id, o.program_id, en.id
    line.tax_rate, line.tax_amount, line.line_total = tax_rate, tax_amount, total
    line.price_snapshot = {
        **line.price_snapshot,
        "schedule": str(schedule.id) if schedule else None,
        "discount": str(body.discount_id) if body.discount_id else None,
    }
    from app.modules.finance.models import Installment

    if dates and total:
        cents = int(total * 100)
        if cents < len(dates):
            raise problem("Too many installments for this amount.")
        for i, due in enumerate(dates):
            amt = Decimal(cents // len(dates) + int(i < cents % len(dates))) / 100
            db.add(Installment(document_id=d.id, sequence=i + 1, amount=amt, due_date=due))
    db.add(
        FamilyCharge(
            enrollment_id=en.id, period=period, document_id=d.id, commitment_id=body.commitment_id
        )
    )
    db.flush()
    post_document(db, ctx, request, d, "INV")
    refresh(db, d)
    db.commit()
    return {
        "document_id": d.id,
        "outcome": "issued",
        "guardian_debt": str(total if en.funding == "paid" else ZERO),
    }


@router.post("/institutional-invoices/run", dependencies=write)
def institutional(
    month: Annotated[str, Query(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")],
    db: Db,
    ctx: Staff,
    request: Request,
    commit: bool = False,
) -> dict[str, Any]:
    try:
        first = date.fromisoformat(month + "-01")
    except ValueError as e:
        raise problem("Invalid calendar month.") from e
    last = first.replace(day=monthrange(first.year, first.month)[1])
    runs: list[dict[str, Any]] = []
    query = (
        select(Agreement)
        .join(Partner, Partner.id == Agreement.partner_id)
        .where(
            Partner.organization_id.in_(organizations(ctx)),
            Agreement.status == "active",
            Agreement.start_date <= last,
            Agreement.end_date >= first,
        )
        .order_by(Agreement.id)
    )
    for ag in db.scalars(query.with_for_update(of=Agreement) if commit else query):
        partner = db.get_one(Partner, ag.partner_id)
        rows = db.execute(
            select(ClassSession, Cohort)
            .join(Cohort, Cohort.id == ClassSession.cohort_id)
            .join(SessionConfirmation, SessionConfirmation.session_id == ClassSession.id)
            .where(
                SessionConfirmation.status == "confirmed",
                SessionConfirmation.partner_id == partner.id,
                Cohort.partner_id == partner.id,
                Cohort.offering_id == ag.offering_id,
                ClassSession.status == "delivered",
                ClassSession.session_date.between(
                    max(first, ag.start_date), min(last, ag.end_date)
                ),
                ~ClassSession.id.in_(select(BilledSession.session_id)),
            )
            .order_by(ClassSession.start_at, ClassSession.id)
        ).all()
        if not rows:
            continue
        price = db.get_one(AgreementPrice, ag.id)
        if price.price_basis != "per_group_session":
            runs.append(
                {
                    "agreement": str(ag.id),
                    "skipped": "Contract is not priced per confirmed group session.",
                }
            )
            continue
        used = (
            db.scalar(
                select(func.count())
                .select_from(BilledSession)
                .where(BilledSession.agreement_id == ag.id, BilledSession.promotional)
            )
            or 0
        )
        grades = (
            {g["label"]: g["grade"] for g in ag.standalone["option"]["groups"]}
            if ag.standalone
            else dict(
                db.execute(
                    select(ProposalGroup.label, ProposalGroup.grade).where(
                        ProposalGroup.option_id == ag.option_id
                    )
                )
                .tuples()
                .all()
            )
        )
        buckets: dict[tuple[str, Decimal, bool], list[UUID]] = {}
        for sess, cohort in rows:
            promo = (
                price.promo_price is not None
                and (not price.promo_valid_until or sess.session_date <= price.promo_valid_until)
                and (not price.promo_sessions_limit or used < price.promo_sessions_limit)
            )
            unit = (
                price.promo_price
                if promo and price.promo_price is not None
                else price.regular_price
            )
            used += int(promo)
            buckets.setdefault((grades.get(cohort.code, cohort.code), unit, promo), []).append(
                sess.id
            )
        rate = rate_for(db, partner.organization_id) if price.vat_mode != "not_applicable" else ZERO
        lines = []
        taxes_by_line = []
        totals = []
        for (grade, unit, _), ids in buckets.items():
            gross = unit * len(ids)
            tax = (
                (gross * rate / (100 + rate))
                if price.vat_mode == "included"
                else gross * rate / 100
            ).quantize(CENT, rounding=ROUND_HALF_UP)
            taxes_by_line.append(tax)
            totals.append(gross + (ZERO if price.vat_mode == "included" else tax))
            lines.append(
                s.DraftLine(
                    description=f"{month} / {grade}", quantity=Decimal(len(ids)), unit_price=unit
                )
            )
        result = {
            "agreement": str(ag.id),
            "partner": partner.name,
            "sessions": len(rows),
            "total": str(sum(totals, ZERO)),
            "currency": "EUR",
            "lines": [
                {
                    "description": item.description,
                    "quantity": str(item.quantity),
                    "unit_price": str(item.unit_price),
                    "total": str(t),
                }
                for item, t in zip(lines, totals, strict=True)
            ],
        }
        if commit:
            party = linked(db, partner.organization_id, "partner", partner.id, partner.name)
            v = save_draft(
                s.InvoiceDraft(
                    party_id=party.id,
                    issue_date=last,
                    due_date=last + timedelta(days=ag.payment_terms_days),
                    lines=lines,
                ),
                db,
                ctx,
                request,
                commit=False,
            )
            d = db.get_one(FinancialDocument, v.id)
            d.source_type = "agreement"
            d.source_id = ag.id
            d.total = sum(totals, ZERO)
            for item, ((_, _, promo), ids), tx, ttl in zip(
                db.scalars(
                    select(DocumentLine)
                    .where(DocumentLine.document_id == d.id)
                    .order_by(DocumentLine.position)
                ),
                buckets.items(),
                taxes_by_line,
                totals,
                strict=True,
            ):
                item.program_id = price.program_id
                item.partner_id = partner.id
                item.session_ids = ids
                item.tax_rate = rate
                item.tax_amount = tx
                item.line_total = ttl
                item.price_snapshot = {
                    **item.price_snapshot,
                    "promo": promo,
                    "vat_mode": price.vat_mode,
                    "agreement": str(ag.id),
                }
                db.add_all(
                    [
                        BilledSession(
                            session_id=k, line_id=item.id, agreement_id=ag.id, promotional=promo
                        )
                        for k in ids
                    ]
                )
            db.flush()
            post_document(db, ctx, request, d, "INV")
            result["document_id"] = str(d.id)
        log(
            db,
            ctx,
            request,
            "institutional_billing.committed" if commit else "institutional_billing.previewed",
            ag.id,
            partner.organization_id,
        )
        runs.append(result)
    db.commit()
    return {"month": month, "committed": commit, "agreements": runs}
