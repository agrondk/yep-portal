"""Movement-based inventory: an item lock serializes availability checks and postings."""

import csv
from datetime import UTC, date, datetime
from decimal import Decimal
from io import StringIO
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.authorization import PermissionContext, current_assignments
from app.modules.core.auth_dependencies import AuthContext, current_auth
from app.modules.core.models import Location, Organization, Role, ScopeType
from app.modules.finance.models import FinancialDocument, Party
from app.modules.finance.portal import pdf_bytes, pdf_response
from app.modules.finance.router import Db, log, missing, problem, write
from app.modules.finance.schemas import Data
from app.modules.inventory.models import (
    Asset,
    Category,
    Checkout,
    Count,
    Instance,
    Item,
    Kit,
    Maintenance,
    Movement,
    Receipt,
    Reservation,
)
from app.modules.scheduling.models import Cohort

router = APIRouter(tags=["inventory"])
Auth = Annotated[AuthContext, Depends(current_auth)]
OPS = {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR}
FIN = {Role.OWNER_ADMIN, Role.FINANCE_OFFICER}
TEACH = {Role.INSTRUCTOR}


@router.get("/operations/organizations")
def organizations(auth: Auth, db: Db) -> list[dict[str, Any]]:
    assignments = current_assignments(db, auth.user.id)
    allowed = [
        a
        for a in assignments
        if a.role in OPS | FIN | TEACH and a.scope_type == ScopeType.ORGANIZATION
    ]
    ids = [a.scope_id for a in allowed]
    query = select(Organization).order_by(Organization.name)
    return [
        {
            "id": o.id,
            "name": o.name,
            "roles": [a.role.value for a in allowed if a.scope_id in (None, o.id)],
        }
        for o in db.scalars(query if None in ids else query.where(Organization.id.in_(ids)))
    ]


def scope(db: Session, auth: AuthContext, org: UUID, roles: set[Role]) -> PermissionContext:
    ctx = PermissionContext(auth, current_assignments(db, auth.user.id))
    if not any(
        a.role in roles and a.scope_type == ScopeType.ORGANIZATION and a.scope_id in (None, org)
        for a in ctx.assignments
    ):
        raise missing()
    if not db.get(Organization, org):
        raise missing()
    return ctx


def view(obj: Any, *omit: str) -> dict[str, Any]:
    return {c.key: getattr(obj, c.key) for c in obj.__mapper__.column_attrs if c.key not in omit}


def loc(db: Session, org: UUID, key: UUID | None) -> UUID:
    location = db.get(Location, key) if key else None
    if not location or location.organization_id != org:
        raise missing()
    return location.id


def locked(db: Session, key: UUID | None) -> Item:
    i = db.get(Item, key, with_for_update=True) if key else None
    if not i:
        raise missing()
    return i


def stock(db: Session, i: Item, location: UUID, a: UUID | None = None) -> int:
    q = select(func.coalesce(func.sum(Movement.qty), 0)).where(
        Movement.item_id == i.id, Movement.location_id == location
    )
    return int(db.scalar(q.where(Movement.asset_id == a) if a else q) or 0)


def held(
    db: Session, i: Item, location: UUID, start: date, end: date, a: UUID | None = None
) -> int:
    q = select(Reservation).where(
        Reservation.item_id == i.id,
        Reservation.location_id == location,
        Reservation.start <= end,
        Reservation.end >= start,
        Reservation.status == "reserved",
    )
    rows = list(db.scalars(q.where(Reservation.asset_id == a) if a else q))
    return max(
        (
            sum(r.qty for r in rows if r.start <= d <= r.end)
            for d in [start, *[r.start for r in rows if r.start >= start]]
        ),
        default=0,
    )


def asset(db: Session, i: Item, key: UUID | None) -> Asset | None:
    a = db.get(Asset, key, with_for_update=True) if key else None
    if key and not a:
        raise missing()
    if (i.tracking == "serialized" and not a) or (
        a and (a.stock_item_id != i.id or i.tracking != "serialized")
    ):
        raise problem("Select an asset belonging to this item.")
    return a


def move(
    db: Session,
    i: Item,
    location: UUID,
    q: int,
    kind: str,
    ctx: PermissionContext,
    req: Request,
    a: Asset | None = None,
    ref: UUID | None = None,
    reason: str = "",
    reverse: UUID | None = None,
) -> Movement:
    if not q:
        raise problem("Quantity must not be zero.")
    if a and q < 0 and held(db, i, location, date.today(), date.max, a.id):
        raise problem("This asset is reserved.")
    loc(db, i.organization_id, location)
    if a and (
        abs(q) != 1
        or (q < 0 and a.current_location_id != location)
        or (q > 0 and a.current_location_id)
    ):
        raise problem("Serialized asset location or quantity conflicts.")
    if (
        q < 0
        and not i.allow_negative
        and stock(db, i, location) + q < held(db, i, location, date.today(), date.max)
    ):
        raise problem("Insufficient available stock.")
    if a:
        a.current_location_id = location if q > 0 else None
    m = Movement(
        item_id=i.id,
        asset_id=a.id if a else None,
        location_id=location,
        qty=q,
        type=kind,
        ref_id=ref,
        ref_type=kind,
        reason=reason,
        reverses_movement_id=reverse,
        posted_by=ctx.auth.user.id,
        posted_at=datetime.now(UTC),
    )
    db.add(m)
    db.flush()
    log(
        db, ctx, req, "movement.reversed" if reverse else "movement.posted", m.id, i.organization_id
    )
    return m


Name = Annotated[str, Field(min_length=1, max_length=180)]
Positive = Annotated[int, Field(gt=0, le=10000000)]


class CategoryIn(Data):
    name: Name
    type: Literal["kit", "electronics", "furniture", "consumable", "other"]
    useful_life_months: Positive | None = None


class ItemIn(Data):
    category_id: UUID
    sku: Name
    name: Name
    tracking: Literal["quantity", "serialized"] = "quantity"
    unit: Name = "each"
    min_stock: Annotated[int, Field(ge=0)] = 0
    default_location_id: UUID


class AssetIn(Data):
    item_id: UUID
    asset_tag: Name
    serial_no: Name | None = None
    purchase_date: date | None = None
    purchase_cost: Annotated[Decimal, Field(ge=0, decimal_places=2, max_digits=12)] | None = None
    supplier_party_id: UUID | None = None
    warranty_until: date | None = None


class Action(Data):
    item_id: UUID
    asset_id: UUID | None = None
    location_id: UUID
    qty: Positive = 1
    reason: Annotated[str, Field(max_length=500)] = ""


class Posting(Action):
    type: Literal["opening", "consume", "adjust", "dispose"]
    decrease: bool = False


class Transfer(Action):
    destination_id: UUID


class Target(Action):
    for_type: Literal["cohort", "staff", "event"]
    for_id: UUID


class Reserve(Target):
    start: date
    end: date


class Issue(Target):
    reservation_id: UUID | None = None


class Return(Data):
    location_id: UUID
    qty: Positive = 1
    missing_parts: dict[UUID, Positive] = Field(default_factory=dict)


class Goods(Data):
    supplier_party_id: UUID
    supplier_bill_document_id: UUID | None = None
    lines: Annotated[list[Action], Field(min_length=1, max_length=200)]


class Design(Data):
    item_id: UUID
    version: Positive
    components: dict[UUID, Positive]


class Assembly(Action):
    kit_definition_id: UUID


class CountIn(Data):
    location_id: UUID
    # Quantity stock only; serialized discrepancies need explicit asset IDs.
    counts: dict[UUID, Annotated[int, Field(ge=0)]]


class Service(Data):
    asset_id: UUID
    type: Literal["inspection", "repair", "warranty"]
    scheduled_for: date
    done_at: date | None = None
    condition: Literal["new", "good", "worn", "damaged", "lost"] | None = None
    note: str = ""
    cost: Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)] | None = None
    document_id: UUID | None = None


def done(
    db: Session, ctx: PermissionContext, req: Request, obj: Any, org: UUID, event: str
) -> dict[str, Any]:
    db.add(obj)
    db.flush()
    log(db, ctx, req, event, obj.id, org)
    out = view(obj)
    db.commit()
    return out


def party(db: Session, key: UUID, org: UUID) -> Party:
    p = db.get(Party, key)
    if not p or p.type != "supplier" or p.organization_id != org:
        raise missing()
    return p


@router.post("/inventory/categories", dependencies=write)
def category(org: UUID, b: CategoryIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    return done(
        db,
        scope(db, auth, org, OPS),
        request,
        Category(organization_id=org, **b.model_dump()),
        org,
        "inventory.category_created",
    )


@router.post("/inventory/items", dependencies=write)
def item(org: UUID, b: ItemIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, OPS)
    loc(db, org, b.default_location_id)
    c = db.get(Category, b.category_id)
    if not c or c.organization_id != org:
        raise missing()
    if db.scalar(select(Item.id).where(Item.organization_id == org, Item.sku == b.sku)):
        raise problem("SKU already exists.")
    return done(
        db, ctx, request, Item(organization_id=org, **b.model_dump()), org, "inventory.item_created"
    )


@router.put("/inventory/items/{key}", dependencies=write)
def edit_item(key: UUID, b: ItemIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, key)
    ctx = scope(db, auth, i.organization_id, OPS)
    loc(db, i.organization_id, b.default_location_id)
    cat = db.get(Category, b.category_id)
    if not cat or cat.organization_id != i.organization_id:
        raise missing()
    if i.tracking != b.tracking or i.unit != b.unit:
        raise problem("Tracking and unit cannot change on an existing SKU.")
    if db.scalar(
        select(Item.id).where(
            Item.organization_id == i.organization_id, Item.sku == b.sku, Item.id != key
        )
    ):
        raise problem("SKU already exists.")
    for field, value in b.model_dump().items():
        setattr(i, field, value)
    return done(db, ctx, request, i, i.organization_id, "inventory.item_edited")


@router.post("/inventory/items/{key}/negative-stock", dependencies=write)
def exception(key: UUID, enabled: bool, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, key)
    ctx = scope(db, auth, i.organization_id, {Role.OWNER_ADMIN})
    i.allow_negative = enabled
    return done(
        db,
        ctx,
        request,
        i,
        i.organization_id,
        "stock_exception.enabled" if enabled else "stock_exception.disabled",
    )


@router.post("/inventory/assets", dependencies=write)
def register(b: AssetIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    if b.purchase_cost is not None:
        scope(db, auth, i.organization_id, FIN)
    if i.tracking != "serialized":
        raise problem("Serialized item required.")
    if b.supplier_party_id:
        party(db, b.supplier_party_id, i.organization_id)
    if db.scalar(select(Asset.id).where(Asset.asset_tag == b.asset_tag)) or (
        b.serial_no and db.scalar(select(Asset.id).where(Asset.serial_no == b.serial_no))
    ):
        raise problem("Duplicate asset tag or serial.")
    return done(
        db,
        ctx,
        request,
        Asset(stock_item_id=i.id, condition="new", **b.model_dump(exclude={"item_id"})),
        i.organization_id,
        "asset.registered",
    )


@router.post("/inventory/movements", dependencies=write)
def posting(b: Posting, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    a = asset(db, i, b.asset_id)
    if b.type in ("adjust", "dispose") and not b.reason.strip():
        raise problem("Reason required.")
    if a and (a.assigned_to_id or a.condition == "disposed"):
        raise problem("Asset unavailable.")
    m = move(
        db,
        i,
        b.location_id,
        -b.qty
        if b.type in ("consume", "dispose") or (b.type == "adjust" and b.decrease)
        else b.qty,
        b.type,
        ctx,
        request,
        a,
        reason=b.reason,
    )
    if a and b.type == "dispose":
        a.condition = "disposed"
        log(db, ctx, request, "asset.disposed", a.id, i.organization_id)
    out = view(m)
    db.commit()
    return out


@router.post("/inventory/movements/{key}/reverse", dependencies=write)
def reversal(key: UUID, reason: Name, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    m = db.get(Movement, key)
    if not m:
        raise missing()
    i = locked(db, m.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    if m.type not in ("opening", "consume", "adjust") or db.scalar(
        select(Movement.id).where(Movement.reverses_movement_id == key)
    ):
        raise problem("Use a compensating workflow for linked movements; cannot reverse twice.")
    a = asset(db, i, m.asset_id)
    if a and a.assigned_to_id:
        raise problem("Return assigned asset first.")
    r = move(db, i, m.location_id, -m.qty, "reversal", ctx, request, a, reason=reason, reverse=m.id)
    out = view(r)
    db.commit()
    return out


@router.post("/inventory/transfers", dependencies=write)
def transfer(b: Transfer, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    a = asset(db, i, b.asset_id)
    ref = uuid4()
    if b.destination_id == b.location_id:
        raise problem("Choose a different destination.")
    for location, q, k in [
        (b.location_id, -b.qty, "transfer_out"),
        (b.destination_id, b.qty, "transfer_in"),
    ]:
        move(db, i, location, q, k, ctx, request, a, ref)
    log(db, ctx, request, "transfer.posted", ref, i.organization_id)
    db.commit()
    return {"id": ref}


@router.post("/inventory/receipts", dependencies=write)
def receipt(org: UUID, b: Goods, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    ctx = scope(db, auth, org, OPS)
    party(db, b.supplier_party_id, org)
    if b.supplier_bill_document_id:
        d = db.get(FinancialDocument, b.supplier_bill_document_id)
        if not d or d.type != "supplier_bill" or d.party_id != b.supplier_party_id:
            raise missing()
    r = Receipt(
        id=uuid4(),
        organization_id=org,
        received_at=datetime.now(UTC),
        received_by=auth.user.id,
        **b.model_dump(exclude={"lines"}),
    )
    db.add(r)
    for line in sorted(b.lines, key=lambda x: x.item_id):
        i = locked(db, line.item_id)
        if i.organization_id != org:
            raise missing()
        a = asset(db, i, line.asset_id)
        if a and (a.assigned_to_id or a.condition == "disposed"):
            raise problem("Asset unavailable.")
        move(db, i, line.location_id, line.qty, "receipt", ctx, request, a, r.id)
    return done(db, ctx, request, r, org, "receipt.posted")


def target(db: Session, i: Item, b: Target) -> None:
    if b.for_type == "cohort":
        c = db.get(Cohort, b.for_id)
        if not c:
            raise missing()
        loc(db, i.organization_id, c.location_id)
    if b.for_type == "staff":
        from app.modules.staff.models import StaffProfile

        if not db.scalar(
            select(StaffProfile.id).where(
                StaffProfile.organization_id == i.organization_id, StaffProfile.user_id == b.for_id
            )
        ):
            raise missing()


@router.post("/inventory/reservations", dependencies=write)
def reserve(b: Reserve, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS | TEACH)
    a = asset(db, i, b.asset_id)
    loc(db, i.organization_id, b.location_id)
    target(db, i, b)
    if b.for_type != "staff" or b.for_id != auth.user.id:
        scope(db, auth, i.organization_id, OPS)
    if (
        b.end < b.start
        or b.end < date.today()
        or (a and b.qty != 1)
        or stock(db, i, b.location_id, b.asset_id)
        - held(db, i, b.location_id, b.start, b.end, b.asset_id)
        < b.qty
    ):
        raise problem("Stock or reservation period unavailable.")
    return done(
        db,
        ctx,
        request,
        Reservation(
            requested_by=auth.user.id, status="reserved", **b.model_dump(exclude={"reason"})
        ),
        i.organization_id,
        "reservation.created",
    )


@router.post("/inventory/reservations/{key}/cancel", dependencies=write)
def cancel(key: UUID, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    r = db.get(Reservation, key, with_for_update=True)
    if not r:
        raise missing()
    i = locked(db, r.item_id)
    ctx = scope(db, auth, i.organization_id, OPS | TEACH if r.requested_by == auth.user.id else OPS)
    if r.status != "reserved":
        raise problem("Reservation not active.")
    r.status = "cancelled"
    return done(db, ctx, request, r, i.organization_id, "reservation.cancelled")


@router.post("/inventory/checkouts", dependencies=write)
def issue(b: Issue, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    a = asset(db, i, b.asset_id)
    target(db, i, b)
    if b.reservation_id:
        r = db.get(Reservation, b.reservation_id, with_for_update=True)
        if (
            not r
            or r.status != "reserved"
            or not r.start <= date.today() <= r.end
            or any(
                getattr(r, k) != getattr(b, k)
                for k in ("item_id", "asset_id", "qty", "location_id", "for_id", "for_type")
            )
        ):
            raise problem("Reservation does not match checkout.")
        r.status = "issued"
        db.flush()
    c = Checkout(id=uuid4(), returned=0, **b.model_dump(exclude={"reason", "reservation_id"}))
    move(db, i, b.location_id, -b.qty, "issue", ctx, request, a, c.id)
    if a:
        a.assigned_to_type = b.for_type
        a.assigned_to_id = b.for_id
    return done(db, ctx, request, c, i.organization_id, "checkout.issued")


@router.post("/inventory/checkouts/{key}/return", dependencies=write)
def give_back(key: UUID, b: Return, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    c = db.get(Checkout, key, with_for_update=True)
    if not c:
        raise missing()
    i = locked(db, c.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    a = asset(db, i, c.asset_id)
    if c.returned + b.qty > c.qty:
        raise problem("Return exceeds checkout.")
    if b.missing_parts:
        ki = db.scalar(select(Instance).where(Instance.asset_id == c.asset_id))
        if not ki:
            raise problem("Missing parts require an assembled kit.")
        definition = db.get_one(Kit, ki.kit_definition_id)
        parts = dict(ki.missing_parts)
        for k, v in b.missing_parts.items():
            parts[str(k)] = parts.get(str(k), 0) + v
            if parts[str(k)] > definition.components.get(str(k), 0):
                raise problem("Missing count exceeds contents.")
        ki.missing_parts = parts
    move(db, i, b.location_id, b.qty, "return", ctx, request, a, c.id)
    c.returned += b.qty
    if a:
        a.assigned_to_type = None
        a.assigned_to_id = None
    return done(
        db,
        ctx,
        request,
        c,
        i.organization_id,
        "checkout.returned" if c.returned == c.qty else "checkout.partial",
    )


@router.post("/my/equipment/{key}/acknowledge", dependencies=write)
def acknowledge(key: UUID, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    c = db.get(Checkout, key, with_for_update=True)
    if not c or c.for_type != "staff" or c.for_id != auth.user.id:
        raise missing()
    i = locked(db, c.item_id)
    ctx = scope(db, auth, i.organization_id, TEACH | OPS)
    c.acknowledged = True
    return done(db, ctx, request, c, i.organization_id, "checkout.acknowledged")


@router.get("/my/equipment")
def mine(auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [
        view(c)
        for c in db.scalars(
            select(Checkout).where(Checkout.for_type == "staff", Checkout.for_id == auth.user.id)
        )
    ]


@router.post("/inventory/kits", dependencies=write)
def kit(b: Design, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    if i.tracking != "serialized" or not b.components:
        raise problem("Kits require serialized tracking and components.")
    for k in sorted(b.components):
        part = locked(db, k)
        if part.organization_id != i.organization_id or part.tracking != "quantity" or k == i.id:
            raise problem("Invalid component.")
    if db.scalar(select(Kit.id).where(Kit.stock_item_id == i.id, Kit.version == b.version)):
        raise problem("Kit version exists.")
    return done(
        db,
        ctx,
        request,
        Kit(
            stock_item_id=i.id,
            version=b.version,
            components={str(k): v for k, v in b.components.items()},
        ),
        i.organization_id,
        "kit.defined",
    )


@router.post("/inventory/kits/{action}", dependencies=write)
def assemble(
    action: Literal["assemble", "disassemble"], b: Assembly, auth: Auth, db: Db, request: Request
) -> dict[str, Any]:
    i = locked(db, b.item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    a = asset(db, i, b.asset_id)
    k = db.get(Kit, b.kit_definition_id)
    if (
        not a
        or not k
        or k.stock_item_id != i.id
        or a.assigned_to_id
        or a.condition == "disposed"
        or b.qty != 1
    ):
        raise problem("Invalid kit.")
    inst = db.scalar(select(Instance).where(Instance.asset_id == a.id))
    if action == "assemble":
        if inst:
            raise problem("Kit already assembled.")
        inst = Instance(asset_id=a.id, kit_definition_id=k.id, missing_parts={})
        db.add(inst)
    elif not inst or inst.kit_definition_id != k.id:
        raise problem("Kit is not assembled.")
    for key, units in sorted(k.components.items()):
        q = -units if action == "assemble" else units - inst.missing_parts.get(key, 0)
        if q:
            move(db, locked(db, UUID(key)), b.location_id, q, action, ctx, request, ref=a.id)
    move(db, i, b.location_id, 1 if action == "assemble" else -1, action, ctx, request, a, k.id)
    if action == "disassemble":
        db.delete(inst)
    db.commit()
    return {"asset_id": a.id, "action": action}


@router.post("/inventory/counts", dependencies=write)
def count(b: CountIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    location = db.get(Location, b.location_id)
    if not location or not b.counts:
        raise missing()
    ctx = scope(db, auth, location.organization_id, OPS)
    lines = {}
    for key, n in sorted(b.counts.items()):
        i = locked(db, key)
        if i.organization_id != location.organization_id or i.tracking != "quantity":
            raise problem("Invalid count item.")
        lines[str(key)] = {"expected": stock(db, i, location.id), "counted": n}
    return done(
        db,
        ctx,
        request,
        Count(location_id=location.id, lines=lines, status="open", counted_at=datetime.now(UTC)),
        location.organization_id,
        "count.opened",
    )


@router.post("/inventory/counts/{key}/post", dependencies=write)
def post_count(key: UUID, reason: Name, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    c = db.get(Count, key, with_for_update=True)
    if not c or c.status != "open":
        raise problem("Count is not open.")
    location = db.get_one(Location, c.location_id)
    ctx = scope(db, auth, location.organization_id, OPS)
    lines = {}
    for keytext, row in sorted(c.lines.items()):
        i = locked(db, UUID(keytext))
        q = row["counted"] - row["expected"]
        lines[keytext] = dict(row)
        if stock(db, i, location.id) != row["expected"]:
            raise problem("Stock changed; recount before posting.")
        if q:
            lines[keytext]["movement_id"] = str(
                move(db, i, location.id, q, "adjust", ctx, request, ref=c.id, reason=reason).id
            )
    c.lines = lines
    c.status = "posted"
    return done(db, ctx, request, c, location.organization_id, "count.posted")


@router.post("/inventory/maintenance", dependencies=write)
def maintain(b: Service, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    a = db.get(Asset, b.asset_id, with_for_update=True)
    if not a:
        raise missing()
    i = locked(db, a.stock_item_id)
    ctx = scope(db, auth, i.organization_id, OPS)
    if b.cost is not None:
        scope(db, auth, i.organization_id, FIN)
    if b.document_id:
        d = db.get(FinancialDocument, b.document_id)
        if not d or db.get_one(Party, d.party_id).organization_id != i.organization_id:
            raise missing()
    if b.condition:
        a.condition = b.condition
        log(db, ctx, request, "asset.condition_changed", a.id, i.organization_id)
    return done(
        db,
        ctx,
        request,
        Maintenance(**b.model_dump(exclude={"condition"})),
        i.organization_id,
        "maintenance.recorded",
    )


@router.get("/inventory/workspace")
def workspace(org: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    ctx = scope(db, auth, org, OPS | FIN | TEACH)
    roles = {
        a.role
        for a in ctx.assignments
        if a.scope_type == ScopeType.ORGANIZATION and a.scope_id in (None, org)
    }
    items = list(db.scalars(select(Item).where(Item.organization_id == org)))
    ids = [i.id for i in items]
    locations = list(db.scalars(select(Location).where(Location.organization_id == org)))
    out: dict[str, Any] = {
        "locations": [view(location) for location in locations],
        "items": [
            dict(
                view(i),
                balances={str(location.id): stock(db, i, location.id) for location in locations},
            )
            for i in items
        ],
        "assets": [
            view(a, *(() if roles & FIN else ("purchase_cost",)))
            for a in db.scalars(select(Asset).where(Asset.stock_item_id.in_(ids)))
        ],
    }
    if roles & (OPS | FIN):
        assets = [a["id"] for a in out["assets"]]
        out.update(
            receipts=[
                view(r) for r in db.scalars(select(Receipt).where(Receipt.organization_id == org))
            ],
            categories=[
                view(c) for c in db.scalars(select(Category).where(Category.organization_id == org))
            ],
            kits=[view(k) for k in db.scalars(select(Kit).where(Kit.stock_item_id.in_(ids)))],
            instances=[
                view(x) for x in db.scalars(select(Instance).where(Instance.asset_id.in_(assets)))
            ],
            maintenance=[
                view(m, *(() if roles & FIN else ("cost",)))
                for m in db.scalars(select(Maintenance).where(Maintenance.asset_id.in_(assets)))
            ],
            movements=[
                view(m)
                for m in db.scalars(
                    select(Movement)
                    .where(Movement.item_id.in_(ids))
                    .order_by(Movement.posted_at.desc())
                )
            ],
            checkouts=[
                view(c) for c in db.scalars(select(Checkout).where(Checkout.item_id.in_(ids)))
            ],
            reservations=[
                view(r) for r in db.scalars(select(Reservation).where(Reservation.item_id.in_(ids)))
            ],
            counts=[
                view(c)
                for c in db.scalars(
                    select(Count).where(
                        Count.location_id.in_([location.id for location in locations])
                    )
                )
            ],
        )
    else:
        out["assets"] = [
            {
                "id": a["id"],
                "stock_item_id": a["stock_item_id"],
                "asset_tag": a["asset_tag"],
                "condition": a["condition"],
            }
            for a in out["assets"]
            if a["current_location_id"] or a["assigned_to_id"] == auth.user.id
        ]
    return out


def register_collection(collection: str) -> None:
    @router.get("/inventory/" + collection, name="list_inventory_" + collection)
    def read_collection(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
        data = workspace(org, auth, db)
        if collection not in data:
            raise missing()
        rows: list[dict[str, Any]] = data[collection]
        return rows


for collection in (
    "categories",
    "items",
    "assets",
    "kits",
    "movements",
    "receipts",
    "reservations",
    "checkouts",
    "counts",
    "maintenance",
):
    register_collection(collection)


@router.get("/inventory/alerts")
def alerts(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, OPS | FIN)
    return [
        {
            "item_id": i.id,
            "name": i.name,
            "location_id": i.default_location_id,
            "on_hand": stock(db, i, i.default_location_id),
            "minimum": i.min_stock,
        }
        for i in db.scalars(select(Item).where(Item.organization_id == org))
        if stock(db, i, i.default_location_id) < i.min_stock
    ]


@router.get("/inventory/register.{fmt}")
def register_export(
    fmt: Literal["pdf", "csv"], org: UUID, auth: Auth, db: Db, request: Request
) -> Response:
    ctx = scope(db, auth, org, OPS | FIN)
    data = workspace(org, auth, db)
    items = {i["id"]: i for i in data["items"]}
    locations = {location["id"]: location["name"] for location in data["locations"]}
    rows = [
        [
            a["asset_tag"],
            items[a["stock_item_id"]]["name"],
            locations.get(a["current_location_id"], "Off site"),
            a["condition"],
        ]
        for a in data["assets"]
    ]
    log(db, ctx, request, "register.exported", org, org)
    db.commit()
    if fmt == "pdf":
        return pdf_response(
            pdf_bytes(
                "Asset register",
                [str(date.today())],
                [(r[0] + " / " + r[1], r[2] + " / " + r[3]) for r in rows],
                f"{len(rows)} assets",
            )
        )
    buf = StringIO()
    w = csv.writer(buf)
    w.writerow(["Tag", "Item", "Location", "Condition"])
    for row in rows:
        w.writerow(["'" + v if v.lstrip().startswith(("=", "+", "-", "@")) else v for v in row])
    return Response(
        buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=asset-register.csv"},
    )
