from datetime import date, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import Field, SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.authorization import PermissionContext, require_permission
from app.core.errors import AppError
from app.modules.catalog.models import Program
from app.modules.core.models import FileObject, Organization, Role, ScopeType, User
from app.modules.finance.router import Db, log, write
from app.modules.finance.schemas import Data
from app.modules.scheduling.models import RecurrenceRule
from app.modules.staff.models import (
    Availability,
    PayRate,
    Qualification,
    StaffProfile,
    Unavailability,
)

router = APIRouter(prefix="/staff", tags=["staff administration"])
Admin = Annotated[PermissionContext, Depends(require_permission("staff.manage"))]
Finance = Annotated[PermissionContext, Depends(require_permission("staff.rates"))]


def fail(msg: str) -> AppError:
    return AppError("STAFF_INVALID", msg, 409)


def missing() -> AppError:
    return AppError("STAFF_NOT_FOUND", "Record not found.", 404)


def orgs(ctx: PermissionContext, rates: bool = False) -> list[UUID | None]:
    roles = {Role.OWNER_ADMIN, Role.FINANCE_OFFICER if rates else Role.OPERATIONS_COORDINATOR}
    return [
        a.scope_id
        for a in ctx.assignments
        if a.role in roles and a.scope_type == ScopeType.ORGANIZATION
    ]


def profile(db: Session, ctx: PermissionContext, key: UUID, rates: bool = False) -> StaffProfile:
    row = db.get(StaffProfile, key, with_for_update=True)
    ids = orgs(ctx, rates)
    if not row or (None not in ids and row.organization_id not in ids):
        raise missing()
    return row


def fields(obj: Any, *names: str) -> dict[str, Any]:
    return {k: getattr(obj, k) for k in names}


def public(p: StaffProfile) -> dict[str, Any]:
    return fields(
        p,
        "id",
        "organization_id",
        "user_id",
        "employment_type",
        "start_date",
        "end_date",
        "phone",
        "contract_file_id",
    )


class Details(Data):
    employment_type: Literal["employee", "contractor", "volunteer"]
    start_date: date
    end_date: date | None = None
    phone: Annotated[str, Field(max_length=50)] | None = None
    iban: SecretStr | None = None
    contract_file_id: UUID | None = None


class New(Details):
    organization_id: UUID
    user_id: UUID


def fill(db: Session, p: StaffProfile, b: Details) -> None:
    if b.end_date and b.end_date < b.start_date:
        raise fail("End precedes start.")
    if b.contract_file_id:
        f = db.get(FileObject, b.contract_file_id)
        if (
            not f
            or f.deleted_at
            or f.owner_entity_type != "staff_profile"
            or f.owner_entity_id != p.id
        ):
            raise missing()
    if b.iban is not None:
        import os
        import re

        from cryptography.fernet import Fernet

        value = b.iban.get_secret_value().replace(" ", "").upper()
        if not re.fullmatch("[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}", value):
            raise fail("Invalid IBAN.")
        key = os.getenv("STAFF_IBAN_KEY")
        if not key:
            raise fail("Configure STAFF_IBAN_KEY before storing bank details.")
        p.iban_enc = Fernet(key.encode()).encrypt(value.encode())
    for k in ("employment_type", "start_date", "end_date", "phone", "contract_file_id"):
        setattr(p, k, getattr(b, k))


@router.get("")
def listing(db: Db, ctx: Admin) -> list[dict[str, Any]]:
    ids = orgs(ctx)
    q = select(StaffProfile, User.email).join(User, User.id == StaffProfile.user_id)
    return [
        {**public(p), "label": email}
        for p, email in db.execute(
            q if None in ids else q.where(StaffProfile.organization_id.in_(ids))
        )
    ]


@router.post("", dependencies=write, status_code=201)
def create(body: New, db: Db, ctx: Admin, request: Request) -> dict[str, Any]:
    ids = orgs(ctx)
    if None not in ids and body.organization_id not in ids:
        raise missing()
    if not db.get(Organization, body.organization_id, with_for_update=True) or not db.get(
        User, body.user_id
    ):
        raise missing()
    if db.scalar(
        select(StaffProfile.id).where(
            StaffProfile.organization_id == body.organization_id,
            StaffProfile.user_id == body.user_id,
        )
    ):
        raise fail("Profile exists.")
    from uuid import uuid4

    p = StaffProfile(id=uuid4(), organization_id=body.organization_id, user_id=body.user_id)
    fill(db, p, body)
    db.add(p)
    db.flush()
    log(db, ctx, request, "staff.created", p.id, p.organization_id)
    db.commit()
    return public(p)


@router.get("/{key}")
def read(key: UUID, db: Db, ctx: Admin) -> dict[str, Any]:
    return public(profile(db, ctx, key))


@router.get("/directory/options")
def directory(db: Db, ctx: Admin) -> dict[str, Any]:
    ids = orgs(ctx)
    q = select(Organization)
    return {
        "organizations": [
            fields(o, "id", "name")
            for o in db.scalars(q if None in ids else q.where(Organization.id.in_(ids)))
        ],
        "programs": [fields(o, "id", "name_en", "name_sq") for o in db.scalars(select(Program))],
    }


@router.get("/directory/payees")
def payees(db: Db, ctx: Finance) -> list[dict[str, Any]]:
    ids = orgs(ctx, True)
    q = select(StaffProfile, User.email).join(User, User.id == StaffProfile.user_id)
    return [
        {"id": p.id, "label": email, "organization_id": p.organization_id}
        for p, email in db.execute(
            q if None in ids else q.where(StaffProfile.organization_id.in_(ids))
        )
    ]


@router.put("/{key}", dependencies=write)
def edit(key: UUID, body: Details, db: Db, ctx: Admin, request: Request) -> dict[str, Any]:
    p = profile(db, ctx, key)
    fill(db, p, body)
    log(db, ctx, request, "staff.edited", key, p.organization_id)
    db.commit()
    return public(p)


@router.delete("/{key}", dependencies=write)
def end(key: UUID, db: Db, ctx: Admin, request: Request) -> dict[str, Any]:
    p = profile(db, ctx, key)
    if date.today() < p.start_date:
        raise fail("Use the editor to set a valid end date.")
    if not p.end_date or p.end_date > date.today():
        p.end_date = date.today()
        log(db, ctx, request, "staff.ended", key, p.organization_id)
        db.commit()
    return public(p)


class Qual(Data):
    program_id: UUID
    level: Literal["trainee", "qualified", "trainer"]
    certified_at: date


@router.put("/{key}/qualifications", dependencies=write)
def qualify(key: UUID, body: Qual, db: Db, ctx: Admin, request: Request) -> Qual:
    p = profile(db, ctx, key)
    if not db.get(Program, body.program_id):
        raise missing()
    db.merge(Qualification(staff_id=key, **body.model_dump()))
    log(db, ctx, request, "qualification.changed", key, p.organization_id)
    db.commit()
    return body


@router.get("/{key}/qualifications")
def qualifications(key: UUID, db: Db, ctx: Admin) -> list[Qual]:
    profile(db, ctx, key)
    return [
        Qual.model_validate(q)
        for q in db.scalars(select(Qualification).where(Qualification.staff_id == key))
    ]


class Window(Data):
    weekday: Annotated[int, Field(ge=0, le=6)]
    start_time: time
    end_time: time
    valid_from: date
    valid_to: date


class Absence(Data):
    valid_from: date
    valid_to: date
    reason: Annotated[str, Field(min_length=1, max_length=500)]


class Calendar(Data):
    windows: list[Window]
    absences: list[Absence]


@router.put("/{key}/availability", dependencies=write)
def availability(key: UUID, body: Calendar, db: Db, ctx: Admin, request: Request) -> Calendar:
    from sqlalchemy import delete

    p = profile(db, ctx, key)
    for model, items in ((Availability, body.windows), (Unavailability, body.absences)):
        db.execute(delete(model).where(model.staff_id == key))
        for i in items:
            if i.valid_to < i.valid_from or (isinstance(i, Window) and i.end_time <= i.start_time):
                raise fail("Invalid interval.")
            db.add(model(staff_id=key, **i.model_dump()))
    log(db, ctx, request, "availability.changed", key, p.organization_id)
    db.commit()
    return body


@router.get("/{key}/availability")
def calendar(key: UUID, db: Db, ctx: Admin) -> Calendar:
    profile(db, ctx, key)
    return Calendar(
        windows=[
            Window.model_validate(x)
            for x in db.scalars(select(Availability).where(Availability.staff_id == key))
        ],
        absences=[
            Absence.model_validate(x)
            for x in db.scalars(select(Unavailability).where(Unavailability.staff_id == key))
        ],
    )


class Rate(Data):
    program_id: UUID | None = None
    basis: Literal["per_session", "per_hour", "monthly_fixed"]
    amount: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
    currency: Annotated[str, Field(pattern="^[A-Z]{3}$")] = "EUR"
    valid_from: date
    valid_to: date | None = None


@router.post("/{key}/rates", dependencies=write)
def rate(key: UUID, body: Rate, db: Db, ctx: Finance, request: Request) -> Rate:
    p = profile(db, ctx, key, True)
    return save_rate(key, p.organization_id, body, db, ctx, request)


@router.post("/organizations/{org}/rates", dependencies=write)
def default_rate(org: UUID, body: Rate, db: Db, ctx: Finance, request: Request) -> Rate:
    ids = orgs(ctx, True)
    if (None not in ids and org not in ids) or not db.get(Organization, org, with_for_update=True):
        raise missing()
    return save_rate(None, org, body, db, ctx, request)


def save_rate(
    key: UUID | None, org: UUID, body: Rate, db: Session, ctx: PermissionContext, request: Request
) -> Rate:
    if body.program_id and not db.get(Program, body.program_id):
        raise missing()
    if body.valid_to and body.valid_to < body.valid_from:
        raise fail("Invalid rate period.")
    q = select(PayRate.id).where(
        PayRate.organization_id == org,
        PayRate.staff_id == key,
        PayRate.program_id == body.program_id,
        PayRate.valid_to.is_(None) | (PayRate.valid_to >= body.valid_from),
    )
    if body.valid_to:
        q = q.where(PayRate.valid_from <= body.valid_to)
    if db.scalar(q.limit(1)):
        raise fail("Overlapping rate for this staff/program.")
    db.add(PayRate(staff_id=key, organization_id=org, **body.model_dump()))
    log(db, ctx, request, "rate.changed", key or org, org)
    db.commit()
    return body


@router.get("/{key}/rates")
def rates(key: UUID, db: Db, ctx: Finance) -> list[Rate]:
    profile(db, ctx, key, True)
    return [
        Rate.model_validate(x) for x in db.scalars(select(PayRate).where(PayRate.staff_id == key))
    ]


def advisories(
    db: Session, org: UUID, user: UUID, program: UUID, cohort: UUID, start: date, end: date | None
) -> list[str]:
    p = db.scalar(
        select(StaffProfile).where(
            StaffProfile.organization_id == org, StaffProfile.user_id == user
        )
    )
    if not p:
        return ["staff_profile_missing"]
    flags = set()
    qual = db.get(Qualification, (p.id, program))
    if not qual or qual.level == "trainee" or qual.certified_at > start:
        flags.add("not_qualified")
    if start < p.start_date or (p.end_date and (not end or end > p.end_date)):
        flags.add("outside_employment")
    windows = list(db.scalars(select(Availability).where(Availability.staff_id == p.id)))
    absences = list(db.scalars(select(Unavailability).where(Unavailability.staff_id == p.id)))
    for rule in db.scalars(select(RecurrenceRule).where(RecurrenceRule.cohort_id == cohort)):
        day = max(start, rule.valid_from)
        last = min(end or rule.valid_to, rule.valid_to)
        day += timedelta(days=(rule.weekday - day.weekday()) % 7)
        while day <= last:
            if any(a.valid_from <= day <= a.valid_to for a in absences) or (
                windows
                and not any(
                    w.weekday == day.weekday()
                    and w.valid_from <= day <= w.valid_to
                    and w.start_time <= rule.start_time
                    and w.end_time >= rule.end_time
                    for w in windows
                )
            ):
                flags.add("outside_availability")
                break
            if (last - day).days < 7:
                break
            day += timedelta(days=7)
    return sorted(flags)
