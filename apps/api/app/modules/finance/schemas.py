from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

Money = Annotated[Decimal, Field(max_digits=12, decimal_places=2)]
PositiveMoney = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
Nonnegative = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Name = Annotated[str, Field(min_length=1, max_length=180)]
Currency = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
PartyType = Literal["household", "partner", "supplier", "staff", "lender", "franchisor"]


class Data(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True, str_strip_whitespace=True)


class NewAccount(Data):
    organization_id: UUID
    name: Annotated[str, Field(min_length=1, max_length=150)]
    type: Literal["cash", "bank"]
    currency: Currency = "EUR"
    iban: Annotated[str, Field(pattern=r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{11,30}$")] | None = None
    opening_balance: Money = Decimal("0.00")
    opening_date: date

    @model_validator(mode="after")
    def bank_details(self) -> "NewAccount":
        if self.type == "cash" and self.iban:
            raise ValueError("Cash accounts cannot have an IBAN.")
        return self


class AccountView(NewAccount):
    id: UUID
    active: bool


class NewParty(Data):
    organization_id: UUID
    type: PartyType
    ref_id: UUID | None = None
    display_name: Name
    billing_email: EmailStr | None = None
    tax_no: Annotated[str, Field(max_length=50)] | None = None


class PartyView(NewParty):
    id: UUID


class DraftLine(Data):
    description: Annotated[str, Field(min_length=1, max_length=1000)]
    quantity: Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=3)]
    unit_price: Nonnegative
    discount_amount: Nonnegative = Decimal("0.00")
    account_category: Name = "tuition"


class LineView(DraftLine):
    id: UUID
    line_total: Decimal
    tax_rate: Decimal
    tax_amount: Decimal


class PaymentTerm(Data):
    due_date: date
    amount: PositiveMoney


class InvoiceDraft(Data):
    party_id: UUID
    issue_date: date
    due_date: date
    currency: Currency = "EUR"
    notes: Annotated[str, Field(max_length=2000)] | None = None
    lines: list[DraftLine] = Field(min_length=1, max_length=200)
    installments: list[PaymentTerm] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def dates(self) -> "InvoiceDraft":
        dates = [i.due_date for i in self.installments]
        if self.due_date < self.issue_date or (
            dates
            and (dates != sorted(dates) or dates[0] < self.issue_date or dates[-1] != self.due_date)
        ):
            raise ValueError("Order installments by date and end on the invoice due date.")
        return self


class DocumentSummary(Data):
    id: UUID
    type: str
    party_id: UUID
    issue_date: date
    due_date: date
    currency: str
    status: str
    number: str | None
    total: Decimal
    notes: str | None
    issued_at: datetime | None


class DocumentView(DocumentSummary):
    lines: list[LineView]
    installments: list[PaymentTerm]
