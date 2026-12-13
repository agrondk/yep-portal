from datetime import UTC, datetime
from typing import Annotated, Any
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy import Select, select, true
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.database import get_db
from app.core.errors import AppError
from app.modules.core.auth_dependencies import require_csrf
from app.modules.core.models import Organization, Role, ScopeType
from app.modules.partners.models import Partner

Db = Annotated[Session, Depends(get_db)]
Staff = Annotated[PermissionContext, Depends(require_permission("partners.crm"))]
School = Annotated[PermissionContext, Depends(require_permission("partners.school"))]
write = [Depends(require_csrf)]
staff_roles = {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}


def now() -> datetime:
    return datetime.now(UTC)


def missing() -> AppError:
    return AppError("PARTNER_NOT_FOUND", "Record not found.", 404)


def conflict(message: str) -> AppError:
    return AppError("PARTNER_CONFLICT", message, 409)


def orgs(ctx: PermissionContext) -> ColumnElement[bool]:
    ids = [
        a.scope_id
        for a in ctx.assignments
        if a.role in staff_roles and a.scope_type == ScopeType.ORGANIZATION
    ]
    return true() if None in ids else Organization.id.in_([i for i in ids if i])


def partners(ctx: PermissionContext) -> Select[Partner]:
    from sqlalchemy import or_

    ids = [
        a.scope_id
        for a in ctx.assignments
        if a.role in staff_roles and a.scope_type == ScopeType.PARTNER and a.scope_id
    ]
    return select(Partner).where(
        Partner.archived.is_(False),
        or_(
            Partner.id.in_(ids),
            Partner.organization_id.in_(select(Organization.id).where(orgs(ctx))),
        ),
    )


def parent(db: Session, ctx: PermissionContext, key: UUID, lock: bool = False) -> Partner:
    q = partners(ctx).where(Partner.id == key)
    row = db.scalar(q.with_for_update() if lock else q)
    if not row:
        raise missing()
    return row


def event(
    db: Session, ctx: PermissionContext, req: Request, action: str, key: UUID, partner: UUID
) -> None:
    audit.record(
        db,
        audit.AuditInput(
            action=action,
            entity_id=key,
            entity_type=action.split(".")[0],
            actor_id=ctx.auth.user.id,
            scope_refs={"partner": str(partner)},
            correlation_id=UUID(req.state.request_id),
        ),
    )


def fields(row: Any, *names: str) -> dict[str, Any]:
    return {name: getattr(row, name) for name in names}
