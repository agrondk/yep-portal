from datetime import date
from typing import Any
from uuid import UUID

from fastapi import APIRouter

from app.modules.core.models import Organization
from app.modules.finance.router import Db
from app.modules.inventory.router import OPS, Auth, scope
from app.modules.reporting.service import (
    DEFINITIONS,
    OPERATIONS_DEFINITIONS,
    Period,
    delivery,
    operations,
)

router = APIRouter(tags=["management reporting"])


@router.get("/metrics/definitions")
def definitions(org: UUID, db: Db, auth: Auth) -> dict[str, str]:
    scope(db, auth, org, OPS)
    return {**DEFINITIONS, **OPERATIONS_DEFINITIONS}


@router.get("/dashboards/operations")
def operations_dashboard(org: UUID, db: Db, auth: Auth) -> dict[str, Any]:
    scope(db, auth, org, OPS)
    return operations(db, db.get_one(Organization, org))


@router.get("/reports/enrollment-delivery")
def enrollment_delivery(
    org: UUID,
    end: date,
    db: Db,
    auth: Auth,
    period: Period = "MTD",
    start: date | None = None,
    location: UUID | None = None,
    program: UUID | None = None,
    partner: UUID | None = None,
) -> dict[str, Any]:
    scope(db, auth, org, OPS)
    return delivery(
        db, db.get_one(Organization, org), period, end, start, location, program, partner
    )
