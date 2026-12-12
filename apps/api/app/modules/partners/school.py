from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter, Request
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.authorization import PermissionContext
from app.modules.core.models import Role, ScopeType
from app.modules.learning.completion_router import attendance
from app.modules.partners.common import (
    Db,
    School,
    Staff,
    conflict,
    event,
    fields,
    missing,
    now,
    partners,
    write,
)
from app.modules.partners.models import Partner, SessionConfirmation
from app.modules.partners.schemas import Decision
from app.modules.scheduling.models import ClassSession, Cohort

router = APIRouter(tags=["school workspace"])


def school_ids(ctx: PermissionContext) -> Select[UUID]:
    ids = [
        a.scope_id
        for a in ctx.assignments
        if a.role == Role.SCHOOL_COORDINATOR and a.scope_type == ScopeType.PARTNER and a.scope_id
    ]
    return select(Partner.id).where(Partner.id.in_(ids), Partner.archived.is_(False))


@router.get("/school/me/cohorts")
def cohorts(context: School, db: Db) -> list[dict[str, Any]]:
    return [
        fields(c, "id", "code", "partner_id", "status", "capacity")
        for c in db.scalars(
            select(Cohort).where(Cohort.partner_id.in_(school_ids(context))).order_by(Cohort.code)
        )
    ]


def listing(db: Session, ids: Select[UUID], delivered: bool = False) -> list[dict[str, Any]]:
    q = (
        select(ClassSession, Cohort, SessionConfirmation)
        .join(Cohort, Cohort.id == ClassSession.cohort_id)
        .outerjoin(SessionConfirmation, SessionConfirmation.session_id == ClassSession.id)
        .where(Cohort.partner_id.in_(ids))
    )
    if delivered:
        q = q.where(ClassSession.status == "delivered")
    else:
        q = q.where(ClassSession.status != "moved")
    return [
        {
            **fields(s, "id", "session_date", "start_at", "end_at", "status", "cohort_id"),
            "code": c.code,
            "partner_id": c.partner_id,
            "confirmation": r.status if r else "pending" if s.status == "delivered" else None,
        }
        for s, c, r in db.execute(q.order_by(ClassSession.start_at.desc()))
    ]


@router.get("/school/me/timetable")
def timetable(context: School, db: Db) -> list[dict[str, Any]]:
    return listing(db, school_ids(context))


@router.get("/school/me/confirmations")
def confirmations(context: School, db: Db) -> list[dict[str, Any]]:
    return listing(db, school_ids(context), True)


@router.get("/session-confirmations")
def queue(context: Staff, db: Db) -> list[dict[str, Any]]:
    return listing(db, partners(context).with_only_columns(Partner.id), True)


def decide(
    key: UUID,
    body: Decision,
    ctx: PermissionContext,
    db: Session,
    request: Request,
    ids: Select[UUID],
    offline: bool,
) -> dict[str, Any]:
    group = select(Cohort.id).where(Cohort.partner_id.in_(ids))
    s = db.scalar(
        select(ClassSession)
        .where(ClassSession.id == key, ClassSession.cohort_id.in_(group))
        .with_for_update()
    )
    if not s:
        raise missing()
    pid = db.get_one(Cohort, s.cohort_id).partner_id
    if not pid or s.status != "delivered":
        raise conflict("Only delivered sessions can be confirmed.")
    if (offline or body.action == "dispute") and not body.reason:
        raise conflict("A reason is required.")
    r = db.get(SessionConfirmation, key)
    state = "confirmed" if body.action == "confirm" else "disputed"
    if r and r.status == state:
        return fields(r, "session_id", "status")
    if r and r.status == "confirmed":
        raise conflict("Already confirmed.")
    r = r or SessionConfirmation(session_id=key, partner_id=pid)
    r.status = state
    r.reason = body.reason
    r.confirmed_at = now()
    r.confirmed_by = ctx.auth.user.id
    db.add(r)
    event(
        db,
        ctx,
        request,
        "session.confirmed_by_staff" if offline and state == "confirmed" else "session." + state,
        key,
        pid,
    )
    db.commit()
    return fields(r, "session_id", "status")


@router.post("/session-confirmations/{key}", dependencies=write)
def offline(key: UUID, body: Decision, context: Staff, db: Db, request: Request) -> dict[str, Any]:
    return decide(
        key, body, context, db, request, partners(context).with_only_columns(Partner.id), True
    )


@router.post("/school/me/confirmations/{key}", dependencies=write)
def online(key: UUID, body: Decision, context: School, db: Db, request: Request) -> dict[str, Any]:
    return decide(key, body, context, db, request, school_ids(context), False)


@router.get("/session-confirmations/billable")
def billable(context: Staff, db: Db) -> list[dict[str, Any]]:
    return [r for r in queue(context, db) if r["confirmation"] == "confirmed"]


@router.get("/school/me/attendance-summary")
def summary(context: School, db: Db) -> list[dict[str, Any]]:
    result = []
    for c in db.scalars(select(Cohort).where(Cohort.partner_id.in_(school_ids(context)))):
        n, d = attendance(db, cohort=c.id, first=date.min, last=date.today())
        result.append(
            {
                "cohort_id": c.id,
                "code": c.code,
                "attended": n,
                "denominator": d,
                "percentage": round(100 * n / d, 2) if d else None,
            }
        )
    return result


@router.get("/school/me/invoices")
def invoices(context: School) -> dict[str, Any]:
    return {"available": False, "module": "M06", "items": []}
