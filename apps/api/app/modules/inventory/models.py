from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Numeric, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.modules.core.models import uuid_pk


class Category(Base):
    __tablename__ = "inventory_category"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    name: Mapped[str]
    type: Mapped[str]
    useful_life_months: Mapped[int | None]


class Item(Base):
    __tablename__ = "stock_item"
    __table_args__ = (UniqueConstraint("organization_id", "sku"),)
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    category_id: Mapped[UUID] = mapped_column(ForeignKey("inventory_category.id"))
    sku: Mapped[str]
    name: Mapped[str]
    tracking: Mapped[str]
    unit: Mapped[str]
    min_stock: Mapped[int]
    default_location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"))
    allow_negative: Mapped[bool] = mapped_column(default=False)


class Asset(Base):
    __tablename__ = "asset"
    __table_args__ = (
        UniqueConstraint("asset_tag"),
        UniqueConstraint("serial_no"),
    )
    id: Mapped[UUID] = uuid_pk()
    stock_item_id: Mapped[UUID] = mapped_column(ForeignKey("stock_item.id"))
    asset_tag: Mapped[str]
    serial_no: Mapped[str | None]
    purchase_date: Mapped[date | None]
    purchase_cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    supplier_party_id: Mapped[UUID | None] = mapped_column(ForeignKey("party.id"))
    warranty_until: Mapped[date | None]
    condition: Mapped[str]
    current_location_id: Mapped[UUID | None] = mapped_column(ForeignKey("location.id"))
    assigned_to_type: Mapped[str | None]
    assigned_to_id: Mapped[UUID | None]


class Kit(Base):
    __tablename__ = "kit_definition"
    __table_args__ = (UniqueConstraint("stock_item_id", "version"),)
    id: Mapped[UUID] = uuid_pk()
    stock_item_id: Mapped[UUID] = mapped_column(ForeignKey("stock_item.id"))
    version: Mapped[int]
    components: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Instance(Base):
    __tablename__ = "kit_instance"
    __table_args__ = (UniqueConstraint("asset_id"),)
    id: Mapped[UUID] = uuid_pk()
    asset_id: Mapped[UUID] = mapped_column(ForeignKey("asset.id"))
    kit_definition_id: Mapped[UUID] = mapped_column(ForeignKey("kit_definition.id"))
    missing_parts: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Movement(Base):
    __tablename__ = "stock_movement"
    __table_args__ = (UniqueConstraint("reverses_movement_id"),)
    id: Mapped[UUID] = uuid_pk()
    item_id: Mapped[UUID] = mapped_column(ForeignKey("stock_item.id"))
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset.id"))
    type: Mapped[str]
    qty: Mapped[int]
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"))
    ref_type: Mapped[str | None]
    ref_id: Mapped[UUID | None]
    reason: Mapped[str]
    reverses_movement_id: Mapped[UUID | None] = mapped_column(ForeignKey("stock_movement.id"))
    posted_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))
    posted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Reservation(Base):
    __tablename__ = "inventory_reservation"
    id: Mapped[UUID] = uuid_pk()
    item_id: Mapped[UUID] = mapped_column(ForeignKey("stock_item.id"))
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset.id"))
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"))
    qty: Mapped[int]
    for_type: Mapped[str]
    for_id: Mapped[UUID]
    start: Mapped[date]
    end: Mapped[date]
    status: Mapped[str]
    requested_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))


class Checkout(Base):
    __tablename__ = "inventory_checkout"
    id: Mapped[UUID] = uuid_pk()
    item_id: Mapped[UUID] = mapped_column(ForeignKey("stock_item.id"))
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset.id"))
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"))
    qty: Mapped[int]
    returned: Mapped[int]
    for_type: Mapped[str]
    for_id: Mapped[UUID]
    acknowledged: Mapped[bool] = mapped_column(default=False)


class Receipt(Base):
    __tablename__ = "purchase_receipt"
    id: Mapped[UUID] = uuid_pk()
    organization_id: Mapped[UUID] = mapped_column(ForeignKey("organization.id"))
    supplier_party_id: Mapped[UUID] = mapped_column(ForeignKey("party.id"))
    supplier_bill_document_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("financial_document.id")
    )
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    received_by: Mapped[UUID] = mapped_column(ForeignKey("user_account.id"))


class Count(Base):
    __tablename__ = "stock_count"
    id: Mapped[UUID] = uuid_pk()
    location_id: Mapped[UUID] = mapped_column(ForeignKey("location.id"))
    status: Mapped[str]
    lines: Mapped[dict[str, Any]] = mapped_column(JSONB)
    counted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Maintenance(Base):
    __tablename__ = "maintenance_record"
    id: Mapped[UUID] = uuid_pk()
    asset_id: Mapped[UUID] = mapped_column(ForeignKey("asset.id"))
    type: Mapped[str]
    scheduled_for: Mapped[date]
    done_at: Mapped[date | None]
    cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    note: Mapped[str]
    document_id: Mapped[UUID | None] = mapped_column(ForeignKey("financial_document.id"))
