from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.modules.core.models import Location, Role
from app.modules.finance.transactions import Payment
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course


def test_borrowing_split_revision_reversal_and_scope(db):
    org = str(db.get_one(Location, course(db).location_id).organization_id)
    _, fin = account(db, Role.FINANCE_OFFICER)
    _, guardian = account(db)

    def post(path, body, key=None):
        r = fin.post(PREFIX + path, json=body, headers={"Idempotency-Key": key or str(uuid4())})
        assert r.is_success, r.text
        return r.json()

    bank = post(
        "/finance/accounts",
        dict(
            organization_id=org,
            name="Synthetic bank",
            type="bank",
            currency="EUR",
            opening_date="2024-01-01",
            opening_balance="0",
        ),
    )
    lender = post(
        "/finance/parties",
        dict(organization_id=org, type="lender", display_name="Synthetic lender"),
    )
    loan = post(
        "/loans",
        dict(
            lender_party_id=lender["id"],
            reference="Synthetic loan",
            principal="1000",
            disbursement_date="2024-01-01",
            maturity_date="2028-01-01",
        ),
    )
    url = "/loans/" + loan["id"]
    assert guardian.get(PREFIX + url).status_code == 404
    due = dict(due_date="2025-01-01", principal_due="100", interest_due="3", fees_due="2")
    for i in (1, 2):
        assert (
            post(url + "/schedules", dict(effective_from="2024-01-01", installments=[due]))[
                "version"
            ]
            == i
        )
    base = dict(day="2024-01-03", cash_account_id=bank["id"], kind="disbursement", principal="1000")
    draw = post(url + "/transactions", base)
    body = dict(base, kind="repayment", principal="100", interest="3", fee="2")
    key = str(uuid4())
    pay = post(url + "/transactions", body, key)
    assert post(url + "/transactions", body, key) == pay
    data = fin.get(PREFIX + url).json()
    assert len(data["versions"]) == 2 and len(data["transactions"]) == 4
    assert data["actual"]["outstanding_principal"] == "900.00"
    assert data["remaining_installments"][0]["principal_repayment"] == "0.00"
    assert data["actual"]["interest"] == "3.00" and data["actual"]["fee"] == "2.00"
    payments = db.scalars(select(Payment).where(Payment.party_id == lender["id"])).all()
    assert sum(p.amount if p.direction == "in" else -p.amount for p in payments) == Decimal(895)
    correction = dict(day="2024-01-04", reason="Correct synthetic entry")
    assert (
        fin.post(
            PREFIX + url + "/transactions/" + draw["payment_id"] + "/reverse",
            json=correction,
            headers={"Idempotency-Key": str(uuid4())},
        ).status_code
        == 409
    )
    post(url + "/transactions/" + pay["payment_id"] + "/reverse", correction)
    data = fin.get(PREFIX + url).json()
    assert len(data["transactions"]) == 7 and data["actual"]["outstanding_principal"] == "1000.00"
    assert data["actual"]["interest"] == "0.00"
    assert data["remaining_installments"][0]["principal_repayment"] == "100.00"
